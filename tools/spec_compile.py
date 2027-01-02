#!/usr/bin/env python3
"""
Declarative Protocol Spec Compiler (`tools/spec_compile.py`).

Compiles a concise YAML or JSON protocol specification into a complete,
self-contained U-PLSE v3.6 execution bundle with ZERO RTL edits:
  1. Z3-verified 1..4-state TX/RX Mealy LUTs (`tools/linecode_verify.py`).
  2. Static frozen-silicon physics & turnaround check (`pasm.verify_timing`).
  3. Auto-packed `0x00..0x3F` CSR bundle (hiding `WRAP_TARGET[15]`,
     `WRAP_END[15:9]`, `SHIFT_CTRL[15]`, and `PLSE_CRC_CTRL[2:0]`).
  4. Automatic RX CRC verification path selection across all 1..32b CRCs:
       - `none`:       no CRC configured
       - `hw_lut`:     expected RX residue matches 5-entry `PLSE_CRC_CTRL[2:0]` LUT
                       (`0x0`, `0x6`, `0xB001`, `0xF0B8`, `0xDEBB20E3`)
       - `rx_crc_inv`: `xor_out == all-ones` reduces residue to `0x0` via `SET PLSE[4]`
       - `fw_4op`:     arbitrary custom residue outside the 5-entry LUT — emits the
                       4-op firmware CRC residue check (`PULL` / `MOV` / `ALU CMP_EQ` / `PUSH`)
  5. Odd-parity-verified 32-bit IMEM images for TX and RX cores (unrolled
     `ticks_per_bit = 6` -> 0 branch refill bubbles, 0 extra bit-time gaps).

Uses PyYAML when installed, with a built-in zero-dependency YAML-subset fallback
for bare local Python environments.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "tools"))

import pasm
from linecode_verify import LineCodeSpec, TxEntry, verify_line_code

try:
    import yaml  # type: ignore

    HAS_PYYAML = True
except ImportError:
    HAS_PYYAML = False


# 5-entry hardware RX residue preset LUT in `src/pe_plse.sv` (`PLSE_CRC_CTRL[2:0]`, BUG-42)
HW_RESIDUE_LUT: Dict[int, int] = {
    0x0000_0000: 0,
    0x0000_0006: 1,
    0x0000_B001: 2,
    0x0000_F0B8: 3,
    0xDEBB_20E3: 4,
}


class SpecCompileError(Exception):
    """Base error for declarative protocol spec compilation rejections."""


class LineCodeRejectError(SpecCompileError):
    """Raised when a line code fails Z3/product-automaton invertibility."""


class TimingRejectError(SpecCompileError):
    """Raised when a protocol spec violates frozen silicon physics/timing limits."""


# ---------------------------------------------------------------------------
# Lightweight YAML/JSON Loader (PyYAML preferred, pure-Python subset fallback)
# ---------------------------------------------------------------------------
def _parse_scalar(text: str) -> Any:
    s = text.strip()
    if s in ("true", "True"):
        return True
    if s in ("false", "False"):
        return False
    if s in ("null", "None", "~"):
        return None
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        return s[1:-1]
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(tok) for tok in inner.split(",")]
    try:
        return int(s, 0)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        return s


def _simple_yaml_load(text: str) -> Dict[str, Any]:
    """Minimal indentation-based YAML-subset parser (dicts, lists of scalars/lists, scalars)."""
    lines = []
    for raw in text.splitlines():
        if "#" in raw:
            # Strip comments outside quotes
            in_q = False
            qc = ""
            out = []
            for ch in raw:
                if ch in ('"', "'") and not in_q:
                    in_q = True
                    qc = ch
                elif in_q and ch == qc:
                    in_q = False
                elif ch == "#" and not in_q:
                    break
                out.append(ch)
            raw = "".join(out)
        if raw.strip():
            lines.append((len(raw) - len(raw.lstrip(" ")), raw.strip()))

    root: Dict[str, Any] = {}
    stack: List[Tuple[int, Any]] = [(-1, root)]
    i = 0
    while i < len(lines):
        indent, content = lines[i]
        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        if content.startswith("- "):
            val = _parse_scalar(content[2:])
            if not isinstance(parent, list):
                raise SpecCompileError(f"YAML parse error: list item outside list: {content}")
            parent.append(val)
        elif ":" in content:
            k, v = content.split(":", 1)
            key = k.strip()
            v_str = v.strip()
            if not v_str:
                # Peek next line to decide dict vs list
                if i + 1 < len(lines) and lines[i + 1][0] > indent and lines[i + 1][1].startswith("- "):
                    container: Any = []
                else:
                    container = {}
                parent[key] = container
                stack.append((indent, container))
            else:
                parent[key] = _parse_scalar(v_str)
        i += 1
    return root


def load_spec_file(path: str | Path) -> Dict[str, Any]:
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    if p.suffix.lower() == ".json":
        return json.loads(text)
    if HAS_PYYAML:
        return yaml.safe_load(text)
    return _simple_yaml_load(text)


# ---------------------------------------------------------------------------
# Pure CRC Helpers (Host-Aligned 1..32b matching U-PLSE `pe_plse.sv`)
# ---------------------------------------------------------------------------
def _bitrev(val: int, width: int) -> int:
    out = 0
    for i in range(width):
        if (val >> i) & 1:
            out |= 1 << (width - 1 - i)
    return out


def host_align_crc_params(poly: int, init: int, width: int, reflect: bool) -> Tuple[int, int]:
    mask = (1 << width) - 1
    if reflect:
        return _bitrev(poly & mask, width), _bitrev(init & mask, width)
    shift = 32 - width
    return (poly & mask) << shift, (init & mask) << shift


def compute_expected_rx_residue(
    width: int,
    poly: int,
    init: int,
    reflect: bool,
    xor_out: int,
    *,
    rx_crc_inv: bool = False,
) -> int:
    """Compute exact 32-bit host-aligned hardware RX CRC register residue after valid msg+FCS."""
    mask = (1 << width) - 1
    poly_a, init_a = host_align_crc_params(poly, init, width, reflect)
    # Use a fixed deterministic 16-bit test message (residue is message-independent for linear CRCs!)
    msg_bits = [(0xA55A >> i) & 1 for i in range(16)]

    def _step(reg: int, bit: int) -> int:
        if reflect:
            fb = (reg & 1) ^ (bit & 1)
            reg = (reg >> 1) & 0xFFFF_FFFF
            if fb:
                reg ^= poly_a
        else:
            fb = ((reg >> 31) & 1) ^ (bit & 1)
            reg = (reg << 1) & 0xFFFF_FFFF
            if fb:
                reg ^= poly_a
        return reg

    reg = init_a
    for b in msg_bits:
        reg = _step(reg, b)
    raw_fcs = reg if reflect else ((reg >> (32 - width)) & mask)
    tx_fcs = (raw_fcs ^ (xor_out & mask)) & mask
    fcs_bits = [(tx_fcs >> i) & 1 for i in range(width)] if reflect else [(tx_fcs >> (width - 1 - i)) & 1 for i in range(width)]
    for b in fcs_bits:
        reg = _step(reg, (b ^ 1) if rx_crc_inv else b)
    return reg & 0xFFFF_FFFF


def compute_tx_fcs(
    msg_bits: Sequence[int], width: int, poly: int, init: int, reflect: bool, xor_out: int
) -> int:
    mask = (1 << width) - 1
    poly_a, init_a = host_align_crc_params(poly, init, width, reflect)
    reg = init_a
    for b in msg_bits:
        if reflect:
            fb = (reg & 1) ^ (b & 1)
            reg = (reg >> 1) & 0xFFFF_FFFF
            if fb:
                reg ^= poly_a
        else:
            fb = ((reg >> 31) & 1) ^ (b & 1)
            reg = (reg << 1) & 0xFFFF_FFFF
            if fb:
                reg ^= poly_a
    raw = reg if reflect else ((reg >> (32 - width)) & mask)
    return (raw ^ (xor_out & mask)) & mask


def _pack_plse_cfg(
    tx_fsm_en: bool = False,
    stuff_n: int = 0,
    stuff_pol: int = 0,
    diff_out: bool = False,
    rx_fsm_en: bool = False,
    half_bit_en: bool = False,
    init_state: int = 0,
    cdr_edge_mode: int = 0,
    rx_init_st: int = 0,
) -> int:
    return (
        ((rx_init_st & 0x3) << 12)
        | ((cdr_edge_mode & 0x3) << 10)
        | ((init_state & 0x3) << 8)
        | ((1 if half_bit_en else 0) << 7)
        | ((1 if rx_fsm_en else 0) << 6)
        | ((1 if diff_out else 0) << 5)
        | ((stuff_pol & 0x1) << 4)
        | ((stuff_n & 0x7) << 1)
        | (1 if tx_fsm_en else 0)
    )


def _pack_crc_ctrl(
    en: bool = False,
    reflect: bool = False,
    reset: bool = False,
    direction: int = 0,
    xorout_inv: bool = False,
    residue_sel: int = 0,
) -> int:
    return (
        ((direction & 0x1) << 7)
        | ((1 if reset else 0) << 6)
        | ((1 if reflect else 0) << 5)
        | ((1 if en else 0) << 4)
        | ((1 if xorout_inv else 0) << 3)
        | (residue_sel & 0x7)
    )


# ---------------------------------------------------------------------------
# Compiler Core
# ---------------------------------------------------------------------------
@dataclass
class CompiledBundle:
    name: str
    spec: Dict[str, Any]
    crc_check_mode: str          # "none" | "hw_lut" | "rx_crc_inv" | "fw_4op"
    crc_residue_sel: int
    expected_rx_residue: int
    tx_xorout_mode: str          # "none" | "hw_inv" | "custom_xor"
    tx_xorout_lo: int
    tx_xorout_hi: int
    z3_status: str
    tx_lut_packed: List[int]
    rx_lut_packed: List[int]
    tx_pasm: str
    rx_pasm: str
    tx_words: List[int]
    rx_words: List[int]
    tx_csrs: Dict[str, int]
    rx_csrs: Dict[str, int]
    div_int: int
    bit_clks: int
    ticks_per_bit: int
    total_payload_bits: int
    total_fcs_bits: int
    timing_ok: bool
    assert_rules: List[Dict[str, Any]]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "crc_check_mode": self.crc_check_mode,
            "crc_residue_sel": self.crc_residue_sel,
            "expected_rx_residue": f"0x{self.expected_rx_residue:08X}",
            "tx_xorout_mode": self.tx_xorout_mode,
            "z3_status": self.z3_status,
            "div_int": self.div_int,
            "bit_clks": self.bit_clks,
            "ticks_per_bit": self.ticks_per_bit,
            "tx_lut_hex": [f"0x{w:02X}" for w in self.tx_lut_packed],
            "rx_lut_hex": [f"0x{w:02X}" for w in self.rx_lut_packed],
            "tx_words_hex": [f"0x{w:08X}" for w in self.tx_words],
            "rx_words_hex": [f"0x{w:08X}" for w in self.rx_words],
            "tx_csrs": self.tx_csrs,
            "rx_csrs": self.rx_csrs,
            "timing_ok": self.timing_ok,
            "assert_rules": self.assert_rules,
            "tx_pasm": self.tx_pasm,
            "rx_pasm": self.rx_pasm,
        }


def _build_line_code_spec(spec: Dict[str, Any]) -> LineCodeSpec:
    raw_lut = spec.get("tx_lut")
    if not raw_lut or len(raw_lut) != 8:
        raise SpecCompileError("Spec must provide 8-entry 'tx_lut' list of [next_state, sym_h1, sym_h2].")
    entries = tuple(TxEntry(int(e[0]), int(e[1]), int(e[2])) for e in raw_lut)
    return LineCodeSpec(
        name=str(spec.get("name", "custom")),
        description=str(spec.get("description", "Compiled protocol")),
        init_state=int(spec.get("init_state", 0)),
        half_bit_en=bool(spec.get("half_bit_en", False)),
        diff_out=bool(spec.get("diff_out", False)),
        binary_rx_invertible=True,
        tx_lut=entries,
        default_stuff_n=int(spec.get("stuff_n", 0)),
        default_stuff_pol=int(spec.get("stuff_pol", 0)),
    )


def _generate_tx_pasm(
    payload_words: int,
    fcs_width: int,
    reflect: bool,
    tx_xorout_mode: str,
    ticks_per_bit: int,
    has_crc: bool,
) -> str:
    """Generate exact-cadence unrolled TX .pasm (0 branch bubbles, 0 gaps)."""
    dly_full = ticks_per_bit - 1
    assert dly_full >= 5, "TX generator expects ticks_per_bit >= 6"

    lines = [
        ".origin 0",
        "    NOP  [24]",
        "    PULL BLOCK",
    ]
    if has_crc:
        lines.append("    SET  PLSE, 0b00011")
    else:
        lines.append("    SET  PLSE, 0b00000")
    lines.append("    SET  PINS, 1")

    # Emit payload words (16 bits per word)
    for w_idx in range(payload_words):
        for b_idx in range(16):
            is_last_of_word = b_idx == 15
            is_last_payload = (w_idx == payload_words - 1) and is_last_of_word
            if not is_last_of_word:
                lines.append(f"    OUT  PINS, 1 [{dly_full}]")
            elif not is_last_payload:
                lines.append("    OUT  PINS, 1")
                lines.append("    PULL BLOCK")
                rem = dly_full - 2
                lines.append(f"    NOP  [{rem}]")
            else:
                # Last payload bit!
                if not has_crc:
                    lines.append(f"    OUT  PINS, 1 [{dly_full}]")
                elif tx_xorout_mode in ("none", "hw_inv"):
                    lines.append("    OUT  PINS, 1")
                    lines.append("    SET  PLSE, 0b00000")
                    src = "CRC" if reflect else "CRC_HI"
                    lines.append(f"    MOV  OSR, {src}")
                    rem = dly_full - 3
                    lines.append(f"    NOP  [{rem}]")
                else:
                    # Custom xor_out: HW CRC -> XOR w/ host-supplied aligned mask in TX FIFO
                    lines.append("    OUT  PINS, 1")
                    lines.append("    SET  PLSE, 0b00000")
                    src = "CRC" if reflect else "CRC_HI"
                    lines.append(f"    MOV  X, {src}")
                    lines.append("    PULL BLOCK")
                    lines.append("    ALU  XOR, OSR, X, OSR")
                    rem = dly_full - 4
                    if rem > 0:
                        lines.append(f"    NOP  [{rem - 1}]")

    # Emit FCS bits (1..32 bits)
    if has_crc and fcs_width > 0:
        first_chunk = min(16, fcs_width)
        rem_chunk = fcs_width - first_chunk
        for b_idx in range(first_chunk):
            is_last_first = b_idx == first_chunk - 1
            if not is_last_first or rem_chunk == 0:
                lines.append(f"    OUT  PINS, 1 [{dly_full}]")
            else:
                # Transition to second half of 17..32-bit CRC
                src2 = "CRC_HI" if reflect else "CRC"
                if tx_xorout_mode in ("none", "hw_inv"):
                    lines.append("    OUT  PINS, 1")
                    lines.append(f"    MOV  OSR, {src2}")
                    lines.append(f"    NOP  [{dly_full - 2}]")
                else:
                    lines.append("    OUT  PINS, 1")
                    lines.append(f"    MOV  X, {src2}")
                    lines.append("    PULL BLOCK")
                    lines.append("    ALU  XOR, OSR, X, OSR")
                    rem = dly_full - 3
                    if rem > 0:
                        lines.append(f"    NOP  [{rem - 1}]")
        for _ in range(rem_chunk):
            lines.append(f"    OUT  PINS, 1 [{dly_full}]")

    # Hold safe idle marker at frame end
    lines.append("done:")
    lines.append("    JMP  done")
    return "\n".join(lines) + "\n"


def _generate_rx_pasm(
    total_payload_bits: int,
    fcs_width: int,
    reflect: bool,
    crc_check_mode: str,
    ticks_per_bit: int,
    has_crc: bool,
    *,
    unroll_wire_bits: Optional[int] = None,
    unroll_pay_wire_end: Optional[int] = None,
) -> str:
    """Generate exact-cadence EXT_TRIG-locked RX .pasm matching TX bit-for-bit."""
    dly_full = ticks_per_bit - 1
    assert dly_full >= 5, "RX generator expects ticks_per_bit >= 6"

    lines = [
        ".origin 0",
        "    SET  PINS, 1",        # Beacon high on uo_out[2] (SET_BASE=10)
        "    WAIT 1 EXT_TRIG",     # Stalls until ext_trig_sync == 1 at tick_en
        "    SET  PINS, 0",        # Drop beacon at exact T_wake (div_cnt == 0)
        "    NOP  [1]",            # +1, +2 (2*div_int >= 2 clks even at div_int == 1)
        "    SET  PLSE, 0b01000",  # +3: reset RX FSM, destuffer, phase=0, errs=0
    ]
    if has_crc:
        lines.append("    SET  PLSE, 0b00011")  # +4: reset & enable HW CRC (dir=1)
    else:
        lines.append("    SET  PLSE, 0b00000")  # +4

    if unroll_wire_bits is not None:
        # Unrolled zero-bubble RX for div_int < 3 (100% immune to pe_fetch branch refill stalls)
        # +5..+8 NOP[3] -> first IN lands at +9 (exact 6 ticks after SET PLSE 0b01000)
        lines.append("    NOP  [3]")
        if crc_check_mode == "rx_crc_inv":
            p_end = unroll_pay_wire_end if unroll_pay_wire_end is not None else total_payload_bits
            fcs_len = unroll_wire_bits - p_end
            for _ in range(max(0, p_end - 1)):
                lines.append(f"    IN   PINS, 1 [{dly_full}]")
            lines.append(f"    IN   PINS, 1 [{dly_full - 1}]")
            lines.append("    SET  PLSE, 0b10010")
            for _ in range(max(0, fcs_len)):
                lines.append(f"    IN   PINS, 1 [{dly_full}]")
            lines.append("    SET  PLSE, 0b00000")
        else:
            for _ in range(unroll_wire_bits):
                lines.append(f"    IN   PINS, 1 [{dly_full}]")
            if has_crc:
                lines.append("    SET  PLSE, 0b00000")
            if crc_check_mode == "fw_4op":
                if fcs_width <= 16:
                    src = "CRC" if reflect else "CRC_HI"
                    lines.extend([
                        "    PULL BLOCK",
                        f"    MOV  X, {src}",
                        "    ALU  CMP_EQ, ISR, X, OSR",
                        "    PUSH NOBLOCK",
                    ])
                else:
                    lines.extend([
                        "    PULL BLOCK",
                        "    MOV  X, CRC",
                        "    ALU  CMP_EQ, Y, X, OSR",
                        "    PULL BLOCK",
                        "    MOV  X, CRC_HI",
                        "    ALU  CMP_EQ, X, X, OSR",
                        "    ALU  AND, ISR, X, Y",
                        "    PUSH NOBLOCK",
                    ])
        lines.append("done:")
        lines.append("    JMP  done")
        return "\n".join(lines) + "\n"

    if crc_check_mode == "rx_crc_inv":
        # Pre-pull both counts before pay_rx so payload -> FCS transition has zero phase drift!
        # +5 PULL, +6 MOV X, +7 PULL, +8 MOV Y, +9 pay_rx: IN (exact 6 ticks after SET PLSE 0b01000)
        lines.extend([
            "    PULL BLOCK",
            "    MOV  X, OSR",
            "    PULL BLOCK",
            "    MOV  Y, OSR",
            "pay_rx:",
            f"    IN   PINS, 1 [{dly_full - 1}]",
            "    JMP  X--, pay_rx",
            # Final payload bit: 5 ticks still rx_crc_inv=0 + 1 tick SET PLSE 0b10010 = exact 6 ticks
            f"    IN   PINS, 1 [{dly_full - 1}]",
            "    SET  PLSE, 0b10010",
            "fcs_rx:",
            f"    IN   PINS, 1 [{dly_full - 1}]",
            "    JMP  Y--, fcs_rx",
            "    SET  PLSE, 0b00000",
        ])
    else:
        # +5 PULL, +6 MOV Y, +7..+8 NOP[1], +9 rx_loop: IN (exact 6 ticks after SET PLSE 0b01000)
        lines.extend([
            "    PULL BLOCK",
            "    MOV  Y, OSR",
            "    NOP  [1]",
            "rx_loop:",
            f"    IN   PINS, 1 [{dly_full - 1}]",
            "    JMP  Y--, rx_loop",
        ])
        if has_crc:
            lines.append("    SET  PLSE, 0b00000")
        if crc_check_mode == "fw_4op":
            # 4-op firmware CRC residue check for residues outside 5-entry HW LUT (autopush=0!)
            if fcs_width <= 16:
                src = "CRC" if reflect else "CRC_HI"
                lines.extend([
                    "    PULL BLOCK",            # Load expected host-aligned residue word
                    f"    MOV  X, {src}",
                    "    ALU  CMP_EQ, ISR, X, OSR",
                    "    PUSH NOBLOCK",          # 1=PASS, 0=FAIL (strictly RX_FIFO[0])
                ])
            else:
                lines.extend([
                    "    PULL BLOCK",            # exp_lo
                    "    MOV  X, CRC",
                    "    ALU  CMP_EQ, Y, X, OSR",
                    "    PULL BLOCK",            # exp_hi
                    "    MOV  X, CRC_HI",
                    "    ALU  CMP_EQ, X, X, OSR",
                    "    ALU  AND, ISR, X, Y",
                    "    PUSH NOBLOCK",          # 1=PASS, 0=FAIL (strictly RX_FIFO[0])
                ])
    lines.append("done:")
    lines.append("    JMP  done")
    return "\n".join(lines) + "\n"


def compile_spec(
    spec: Dict[str, Any],
    *,
    use_z3: bool = False,
    clk_mhz: float = 60.0,
    rx_wire_bits: Optional[int] = None,
    rx_pay_wire_end: Optional[int] = None,
) -> CompiledBundle:
    name = str(spec.get("name", "unnamed"))
    lc_spec = _build_line_code_spec(spec)
    rep = verify_line_code(
        lc_spec,
        stuff_n=int(spec.get("stuff_n", 0)),
        stuff_pol=int(spec.get("stuff_pol", 0)),
        use_z3=use_z3,
    )
    if not rep.invertible or rep.rx_packed is None:
        raise LineCodeRejectError(f"[{name}] Non-invertible line code: {rep.failure_reason}")

    bit_clks = int(spec.get("bit_clks", 12))
    half_bit_en = bool(spec.get("half_bit_en", False))
    diff_out = bool(spec.get("diff_out", False))
    open_drain = bool(spec.get("open_drain", False)) and not diff_out
    stuff_n = int(spec.get("stuff_n", 0))
    stuff_pol = int(spec.get("stuff_pol", 0))
    payload_bytes = int(spec.get("payload_bytes", 2))
    assert payload_bytes % 2 == 0 and 2 <= payload_bytes <= 8, f"payload_bytes must be even 2..8 (got {payload_bytes})"
    payload_words = payload_bytes // 2
    total_payload_bits = payload_bytes * 8
    role = str(spec.get("role", "tx")).lower()
    target_rate_hz = float(spec.get("target_rate_hz", (clk_mhz * 1e6) / max(1, bit_clks)))

    # Validate timing gate even before code emission (catches >5.6M sync_slave, >5.0M I3C read, half_bit < 4)
    dummy_prog = pasm.assemble("NOP\n")
    pre_trep = pasm.verify_timing(
        dummy_prog,
        div_int=max(1, bit_clks // 6),
        clk_mhz=clk_mhz,
        role=role,
        target_rate_hz=target_rate_hz,
        half_bit_en=half_bit_en,
        bit_clks=bit_clks,
        tlow_ns=spec.get("tlow_ns"),
        thigh_ns=spec.get("thigh_ns"),
    )
    if not pre_trep.ok:
        raise TimingRejectError(f"[{name}] Timing reject: {'; '.join(pre_trep.errors)}")

    if bit_clks < 6 or (bit_clks % 6) != 0:
        raise TimingRejectError(
            f"[{name}] Spec compiler requires bit_clks >= 6 and divisible by 6 (got {bit_clks}) for 6-tick/bit zero-gap framing."
        )
    ticks_per_bit = 6
    div_int = bit_clks // ticks_per_bit

    # CRC analysis & path selection (`none` | `hw_lut` | `rx_crc_inv` | `fw_4op`)
    crc_cfg = spec.get("crc")
    if crc_cfg and int(crc_cfg.get("width", 0)) > 0:
        has_crc = True
        w = int(crc_cfg["width"])
        poly = int(crc_cfg["poly"])
        init = int(crc_cfg.get("init", 0))
        reflect = bool(crc_cfg.get("reflect", False))
        xor_out = int(crc_cfg.get("xor_out", 0))
        mask = (1 << w) - 1
        xor_out &= mask
        poly_a, init_a = host_align_crc_params(poly, init, w, reflect)
        exp_res = compute_expected_rx_residue(w, poly, init, reflect, xor_out, rx_crc_inv=False)

        if xor_out == 0:
            tx_xorout_mode = "none"
            tx_xorout_lo, tx_xorout_hi = 0, 0
        elif xor_out == mask:
            tx_xorout_mode = "hw_inv"
            tx_xorout_lo, tx_xorout_hi = 0, 0
        else:
            tx_xorout_mode = "custom_xor"
            xor_aligned = xor_out if reflect else (xor_out << (32 - w))
            tx_xorout_lo = xor_aligned & 0xFFFF
            tx_xorout_hi = (xor_aligned >> 16) & 0xFFFF

        if exp_res in HW_RESIDUE_LUT:
            crc_check_mode = "hw_lut"
            crc_residue_sel = HW_RESIDUE_LUT[exp_res]
        else:
            exp_res_inv = compute_expected_rx_residue(w, poly, init, reflect, xor_out, rx_crc_inv=True)
            if xor_out == mask and exp_res_inv == 0:
                crc_check_mode = "rx_crc_inv"
                crc_residue_sel = 0
                exp_res = 0
            else:
                crc_check_mode = "fw_4op"
                crc_residue_sel = 0
    else:
        has_crc = False
        w, poly_a, init_a, reflect, xor_out = 0, 0, 0, False, 0
        exp_res = 0
        crc_check_mode = "none"
        crc_residue_sel = 0
        tx_xorout_mode = "none"
        tx_xorout_lo, tx_xorout_hi = 0, 0

    msb_first = not reflect if has_crc else bool(spec.get("msb_first", True))
    out_shiftdir = 0 if msb_first else 1
    in_shiftdir = 0 if msb_first else 1

    unroll_wb: Optional[int] = None
    unroll_pe: Optional[int] = None
    if div_int < 3:
        if rx_wire_bits is not None:
            unroll_wb = int(rx_wire_bits)
            unroll_pe = int(rx_pay_wire_end) if rx_pay_wire_end is not None else total_payload_bits
        elif stuff_n == 0:
            unroll_wb = total_payload_bits + w
            unroll_pe = total_payload_bits
    tx_pasm = _generate_tx_pasm(payload_words, w, reflect, tx_xorout_mode, ticks_per_bit, has_crc)
    rx_pasm = _generate_rx_pasm(
        total_payload_bits,
        w,
        reflect,
        crc_check_mode,
        ticks_per_bit,
        has_crc,
        unroll_wire_bits=unroll_wb,
        unroll_pay_wire_end=unroll_pe,
    )
    tx_prog = pasm.assemble(tx_pasm, filename=f"{name}_tx.pasm")
    rx_prog = pasm.assemble(rx_pasm, filename=f"{name}_rx.pasm")

    for prog_lbl, prog_obj in (("TX", tx_prog), ("RX", rx_prog)):
        for addr, word in prog_obj.addr_map.items():
            if not pasm.verify_odd_parity(word):
                raise SpecCompileError(f"[{name}] {prog_lbl} odd-parity check failed at PC={addr}")

    tx_trep = pasm.verify_timing(
        tx_prog, div_int=div_int, clk_mhz=clk_mhz, role="tx", target_rate_hz=target_rate_hz, half_bit_en=half_bit_en, bit_clks=bit_clks
    )
    rx_trep = pasm.verify_timing(
        rx_prog, div_int=div_int, clk_mhz=clk_mhz, role="rx", target_rate_hz=target_rate_hz, half_bit_en=half_bit_en, bit_clks=bit_clks
    )
    if not tx_trep.ok or not rx_trep.ok:
        raise TimingRejectError(f"[{name}] Compiled timing check failed: {tx_trep.errors + rx_trep.errors}")

    tx_csrs: Dict[str, int] = {
        "DIV_INT": div_int,
        "BIT_CLKS": bit_clks,
        "WRAP_TARGET": tx_prog.wrap_target & 0x1FF,
        "WRAP_END": tx_prog.wrap_end & 0x1FF,
        "SHIFT_CTRL": ((out_shiftdir & 1) << 12) | 16,
        "PIN_BASE": (0 << 10) | (10 << 5) | 4,
        "PIN_WIDTH": 0x21 if diff_out else 0x11,
        "PLSE_CFG": _pack_plse_cfg(
            tx_fsm_en=True,
            stuff_n=stuff_n,
            stuff_pol=stuff_pol,
            diff_out=diff_out,
            half_bit_en=half_bit_en,
            init_state=lc_spec.init_state,
        ),
        "PLSE_CRC_POLY": poly_a,
        "PLSE_CRC_INIT": init_a,
        "PLSE_CRC_CTRL": _pack_crc_ctrl(
            en=False,
            reflect=reflect,
            reset=True,
            direction=0,
            xorout_inv=(tx_xorout_mode == "hw_inv"),
            residue_sel=0,
        ),
        "XBAR_OD_MASK": 0x10 if open_drain else 0x00,
    }
    rx_csrs: Dict[str, int] = {
        "DIV_INT": div_int,
        "BIT_CLKS": bit_clks,
        "WRAP_TARGET": rx_prog.wrap_target & 0x1FF,
        "WRAP_END": rx_prog.wrap_end & 0x1FF,
        "SHIFT_CTRL": (
            ((1 if stuff_n else 0) << 15)
            | ((in_shiftdir & 1) << 13)
            | ((0 if crc_check_mode == "fw_4op" else 1) << 11)
            | (16 << 5)
            | 16
        ),
        "PIN_BASE": (0 << 10) | (10 << 5) | 6,
        "PIN_WIDTH": 0x11,
        "PLSE_CFG": _pack_plse_cfg(
            tx_fsm_en=False,
            stuff_n=stuff_n,
            stuff_pol=stuff_pol,
            rx_fsm_en=True,
            half_bit_en=half_bit_en,
            rx_init_st=lc_spec.init_state,
        ),
        "PLSE_CRC_POLY": poly_a,
        "PLSE_CRC_INIT": init_a,
        "PLSE_CRC_CTRL": _pack_crc_ctrl(
            en=False,
            reflect=reflect,
            reset=True,
            direction=1,
            residue_sel=crc_residue_sel,
        ),
        "PLSE_FILT": 0x00,
    }

    assert_rules: List[Dict[str, Any]] = []
    for r in spec.get("assert_rules", []):
        assert_rules.append(dict(r))

    return CompiledBundle(
        name=name,
        spec=spec,
        crc_check_mode=crc_check_mode,
        crc_residue_sel=crc_residue_sel,
        expected_rx_residue=exp_res,
        tx_xorout_mode=tx_xorout_mode,
        tx_xorout_lo=tx_xorout_lo,
        tx_xorout_hi=tx_xorout_hi,
        z3_status=rep.z3_status,
        tx_lut_packed=list(rep.tx_packed),
        rx_lut_packed=list(rep.rx_packed),
        tx_pasm=tx_pasm,
        rx_pasm=rx_pasm,
        tx_words=tx_prog.to_contiguous_words(),
        rx_words=rx_prog.to_contiguous_words(),
        tx_csrs=tx_csrs,
        rx_csrs=rx_csrs,
        div_int=div_int,
        bit_clks=bit_clks,
        ticks_per_bit=ticks_per_bit,
        total_payload_bits=total_payload_bits,
        total_fcs_bits=w,
        timing_ok=True,
        assert_rules=assert_rules,
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="Compile a YAML/JSON protocol spec into a U-PLSE bundle")
    ap.add_argument("spec", type=Path, help="Input YAML or JSON protocol spec file")
    ap.add_argument("-o", "--output", type=Path, default=None, help="Output JSON bundle path")
    ap.add_argument("--z3", action="store_true", help="Cross-verify line code with Z3")
    ap.add_argument("--clk-mhz", type=float, default=60.0)
    args = ap.parse_args()
    spec = load_spec_file(args.spec)
    try:
        bundle = compile_spec(spec, use_z3=args.z3, clk_mhz=args.clk_mhz)
    except SpecCompileError as exc:
        print(f"[spec_compile] REJECT: {exc}", file=sys.stderr)
        return 2
    out_text = json.dumps(bundle.to_dict(), indent=2) + "\n"
    if args.output:
        args.output.write_text(out_text, encoding="utf-8")
    else:
        sys.stdout.write(out_text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
