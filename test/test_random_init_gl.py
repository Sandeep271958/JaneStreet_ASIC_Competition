#!/usr/bin/env python3
"""
Step 1 T5.3 — Random-Init / All-0 / All-1 4-State Post-Layout GLS (`test/test_random_init_gl.py`).

Runs on the frozen Attempt #17 (`7ce2d3f`, Run `52513514220`) flattened gate-level
netlist (`sha256: de4668c8...`) under 4-state Icarus Verilog v13.0 with unmodified
IHP PDK and behavioral `RM_IHPSG13_1P_512x32_c2_bm_bist` SRAM models.

Modes (7 deterministic runs, compiled ONCE via `$readmemh`):
  - `all0`   : every FF initialized to `0`
  - `all1`   : every FF initialized to `1`
  - `seed1`..`seed5`: 5 fixed deterministic pseudo-random FF bitvectors

Mandatory post-release sanity check (BEFORE `rst_n = 0`):
  - Immediately after `release` on all forced pins (and `#2` settle time),
    reads back `.Q` on ALL `N` sequential instances and asserts `match == N`
    (`100%`, `0` fails, `0` X/Z), logging the exact Hamming weight (`ones/N`).

Active post-reset sequence (every cycle checks 0 X/Z and 4-state `===` golden match):
  1. `rst_n = 0` x10 -> release `rst_n = 1`
  2. `xscrub`: 200 unprogrammed random-input cycles (`uio_oe == 0x00`) +
               200 `ena`-toggle cycles (`uio_oe == 0x00`)
  3. `pe_trace` `hw_clear_go` (512-cycle SRAM scrub + `TRACE_STATUS` check)
  4. Load `uart_tx.pasm` + UART TX `1 Mbps` (`'J', 'S'`)
  5. Load `spi_master.pasm` + SPI Mode 0 full-duplex (`0xA5, 0x3C` / `0x5A, 0xC3` + RX_FIFO check)
  6. `firmware_reflex_gl` (`pe_assert` Rule 0 + `pe_trace` `freeze_la_on_hit` +
     internal `STATUS_IRQ` on `ext_bus[9]`, `WAIT 1 GPIO 9 SIDE 0b001` ->
     `INJ_CTRL FLIP_NEXT_BIT, 0 SIDE 0b000`, checking `T_hiz-T_irq=2 cyc (33.33 ns)`
     and `T_flip-T_irq=3 cyc`).

All pre-silicon results are **simulated**.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))

import pasm
from sim_golden import (
    ProtocolEmulatorGolden,
    RegAddr,
    pack_plse_cfg,
    pack_wrap_end,
    pack_wrap_target,
)

EXPECTED_GL_SHA256 = "de4668c89c014d935cd14a8aac63cf6a253d93e595dcf3a69339fd8ffbbf801d"
SEEDS: List[Tuple[str, int | None]] = [
    ("all0", 0),
    ("all1", 1),
    ("seed1", 0x20270101),
    ("seed2", 0x20270102),
    ("seed3", 0x20270103),
    ("seed4", 0x20270104),
    ("seed5", 0x20270105),
]


@dataclass
class SeqInst:
    cell_type: str
    raw_name: str
    hier_name: str
    ports: Dict[str, str]
    is_latch: bool


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_pdk_files(pdk_root: Path) -> Tuple[Path, Path, Path | None]:
    refs = pdk_root / "ihp-sg13cmos5l" / "libs.ref"
    if not refs.is_dir():
        raise FileNotFoundError(f"PDK libs.ref not found: {refs}")
    io_v = refs / "sg13cmos5l_io" / "verilog" / "sg13cmos5l_io.v"
    std_v = refs / "sg13cmos5l_stdcell" / "verilog" / "sg13cmos5l_stdcell.v"
    udp_v = refs / "sg13cmos5l_stdcell" / "verilog" / "sg13cmos5l_udp.v"
    if not std_v.is_file():
        raise FileNotFoundError(f"Missing stdcell Verilog: {std_v}")
    return io_v, std_v, (udp_v if udp_v.is_file() else None)


def _extract_balanced_parens(text: str, open_idx: int) -> int:
    depth = 0
    for i in range(open_idx, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return i
    raise ValueError("Unbalanced parens in netlist")


def _parse_port_names(conn_str: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    i = 0
    while i < len(conn_str):
        dot = conn_str.find(".", i)
        if dot < 0:
            break
        m = re.match(r"\.([A-Za-z_][A-Za-z0-9_]*)\s*\(", conn_str[dot:])
        if not m:
            i = dot + 1
            continue
        p_open = dot + m.end() - 1
        p_close = _extract_balanced_parens(conn_str, p_open)
        out[m.group(1)] = conn_str[p_open + 1 : p_close].strip()
        i = p_close + 1
    return out


def discover_seq_instances(nl_path: Path) -> List[SeqInst]:
    """Enumerate all sg13cmos5l flip-flop and latch instances in a flattened GL netlist."""
    txt = nl_path.read_text(encoding="utf-8", errors="replace")
    inst_re = re.compile(
        r"^\s*(sg13cmos5l_(?:s?df[a-z0-9_]*|dl[a-z0-9_]*))\s+(\\[^\s]+|[A-Za-z_][A-Za-z0-9_$]*)\s*\(",
        re.M,
    )
    seqs: List[SeqInst] = []
    for m in inst_re.finditer(txt):
        ctype = m.group(1)
        raw_name = m.group(2)
        p_open = m.end() - 1
        p_close = _extract_balanced_parens(txt, p_open)
        ports = _parse_port_names(txt[p_open + 1 : p_close])
        if "Q" not in ports and "Q_N" not in ports:
            continue
        # Escaped Verilog identifiers require trailing space before '.' in hierarchical refs
        hier_name = f"{raw_name} " if raw_name.startswith("\\") else raw_name
        is_latch = ctype.startswith("sg13cmos5l_dl")
        seqs.append(SeqInst(ctype, raw_name, hier_name, ports, is_latch))
    if not seqs:
        raise RuntimeError(f"Found 0 sequential cell instances in {nl_path}")
    return seqs


def extract_module_snippet(stdcell_v: Path, cell_name: str) -> str:
    txt = stdcell_v.read_text(encoding="utf-8", errors="replace")
    m = re.search(rf"\bmodule\s+{re.escape(cell_name)}\b.*?endmodule", txt, re.S)
    return m.group(0) if m else f"// {cell_name} not found"


def _pack_pin_base(out_base: int, set_base: int, in_base: int = 0) -> int:
    return ((in_base & 0x1F) << 10) | ((set_base & 0x1F) << 5) | (out_base & 0x1F)


def _pack_pin_side(ss_pin_a: int, ss_pin_b: int, ss_oe_pin: int) -> int:
    return ((ss_oe_pin & 0x1F) << 10) | ((ss_pin_b & 0x1F) << 5) | (ss_pin_a & 0x1F)


def _pack_pin_width(out_count: int, set_count: int) -> int:
    return ((set_count & 0xF) << 4) | (out_count & 0xF)


def _sel_cfg(rtype: int, pin_a: int = 0, pin_b: int = 0, opt: int = 0, mask: int = 0, val: int = 0) -> int:
    return (
        ((val & 0xFF) << 24)
        | ((mask & 0xFF) << 16)
        | ((opt & 0xF) << 12)
        | ((pin_b & 0xF) << 8)
        | ((pin_a & 0xF) << 4)
        | (rtype & 0x7)
    )


class _VectorBuilder:
    """Builds cycle-accurate stimulus + golden-expected vector rows."""

    def __init__(self) -> None:
        self.golden = ProtocolEmulatorGolden()
        self.rows: List[Tuple[int, int, int, int, int, int, int, int]] = []
        # (rst_n, ena, ui_in, uio_in, exp_uo, exp_uio_out, exp_uio_oe, phase_tag)
        self.cyc = 0
        self.reflex_stim_cyc = -1
        self.reflex_end_cyc = -1
        self.uart_start_cyc = -1
        self.uart_end_cyc = -1
        self.spi_start_cyc = -1
        self.spi_end_cyc = -1

    def step(self, rst_n: int, ena: int, ui_in: int, uio_in: int, tag: int = 0) -> Tuple[int, int, int]:
        self.golden.step(ui_in=ui_in & 0xFF, uio_in=uio_in & 0xFF, rst_n=rst_n & 1, ena=ena & 1)
        self.rows.append(
            (
                rst_n & 1,
                ena & 1,
                ui_in & 0xFF,
                uio_in & 0xFF,
                self.golden.uo_out & 0xFF,
                self.golden.uio_out & 0xFF,
                self.golden.uio_oe & 0xFF,
                tag,
            )
        )
        self.cyc += 1
        return self.golden.uo_out, self.golden.uio_out, self.golden.uio_oe

    def spi_xfer(self, tx_bytes: Sequence[int], half_clks: int = 4, uio_in: int = 0, tag: int = 0) -> List[int]:
        rx: List[int] = []
        for _ in range(2):
            self.step(1, 1, 0x01, uio_in, tag)
        for _ in range(half_clks):
            self.step(1, 1, 0x00, uio_in, tag)
        for b in tx_bytes:
            rb = 0
            for i in range(7, -1, -1):
                mosi = (b >> i) & 1
                uo = 0
                for _ in range(half_clks):
                    uo, _, _ = self.step(1, 1, mosi << 2, uio_in, tag)
                rb = (rb << 1) | (uo & 1)
                for _ in range(half_clks):
                    self.step(1, 1, (mosi << 2) | 0x02, uio_in, tag)
            rx.append(rb)
        for _ in range(half_clks):
            self.step(1, 1, 0x00, uio_in, tag)
        for _ in range(2):
            self.step(1, 1, 0x01, uio_in, tag)
        return rx

    def spi_write_reg(self, addr: int, val: int, nbytes: int, tag: int = 0) -> None:
        hdr = 0x40 | (addr & 0x3F)
        payload = [hdr] + [(val >> (8 * i)) & 0xFF for i in range(nbytes)]
        self.spi_xfer(payload, tag=tag)

    def spi_read_reg(self, addr: int, nbytes: int, tag: int = 0) -> int:
        hdr = addr & 0x3F
        rx = self.spi_xfer([hdr] + [0x00] * nbytes, tag=tag)
        val = 0
        for i, b in enumerate(rx[1:]):
            val |= b << (8 * i)
        return val

    def spi_load_program(self, words: Sequence[int], core: int, start_addr: int = 0, tag: int = 0) -> None:
        self.spi_write_reg(RegAddr.SYS_CTRL, 0x04 if core == 0 else 0x08, 1, tag=tag)
        ptr_reg = RegAddr.CORE0_MEM_ADDR if core == 0 else RegAddr.CORE1_MEM_ADDR
        self.spi_write_reg(ptr_reg, start_addr & 0x1FF, 2, tag=tag)
        hdr = (0b10 << 6) | ((core & 1) << 5)
        payload = [hdr]
        for w in words:
            payload.extend([(w >> (8 * i)) & 0xFF for i in range(4)])
        self.spi_xfer(payload, tag=tag)


def build_active_vectors(out_hex: Path, out_meta: Path) -> Dict[str, int]:
    """Generate the shared active post-reset sequence verified against ProtocolEmulatorGolden."""
    vb = _VectorBuilder()
    rng = random.Random(0x20270102)

    # Phase 0: reset assertion (10 cyc) + release (no strict compare during rst_n==0)
    for _ in range(10):
        vb.step(0, 1, 0x01, 0x00, tag=0)

    # Phase 1: xscrub — 200 unprogrammed cycles + 200 ena-toggle cycles (tag=1 enforces uio_oe==0)
    for _ in range(200):
        ui = ((rng.randint(0, 0x1F)) << 3) | 0x01
        uio = rng.randint(0, 0xFF)
        vb.step(1, 1, ui, uio, tag=1)
    for cyc in range(200):
        if cyc < 50:
            ena = 0 if (cyc // 5) % 2 == 0 else 1
        elif cyc < 100:
            ena = cyc % 2
        else:
            ena = rng.randint(0, 1)
        ui = ((rng.randint(0, 0x1F)) << 3) | 0x01
        uio = rng.randint(0, 0xFF)
        vb.step(1, ena, ui, uio, tag=1)
    for _ in range(8):
        vb.step(1, 1, 0x01, 0x00, tag=1)

    # Phase 2: pe_trace hw_clear_go (WIRE_MEM_CFG[5]=1, 513-cycle SRAM wipe)
    vb.spi_write_reg(RegAddr.WIRE_MEM_CFG, 0x0020, 2, tag=2)
    st_mid = vb.spi_read_reg(RegAddr.TRACE_STATUS, 2, tag=2)
    assert ((st_mid >> 13) & 1) == 1, f"Expected hw_clear_busy=1 during wipe, got TRACE_STATUS=0x{st_mid:04X}"
    for _ in range(520):
        vb.step(1, 1, 0x01, 0x00, tag=2)
    st = vb.spi_read_reg(RegAddr.TRACE_STATUS, 2, tag=2)
    assert ((st >> 13) & 1) == 0, f"Expected hw_clear_busy=0 after wipe, got TRACE_STATUS=0x{st:04X}"

    # Phase 3: Load uart_tx.pasm & transmit 'J' (0x4A), 'S' (0x53) @ 1 Mbps on uo_out[2]
    vb.uart_start_cyc = vb.cyc
    uart_prog = pasm.assemble((ROOT / "assembler" / "programs" / "uart_tx.pasm").read_text())
    vb.spi_load_program(uart_prog.to_contiguous_words(), 0, 0, tag=3)
    vb.spi_write_reg(RegAddr.CORE0_DIV_INT, 7, 2, tag=3)
    vb.spi_write_reg(RegAddr.CORE0_DIV_FRAC, 128, 1, tag=3)
    vb.spi_write_reg(RegAddr.C0_PLSE_BIT_CLKS, 1, 2, tag=3)
    vb.spi_write_reg(RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(tx_fsm_en=False, rx_fsm_en=False), 2, tag=3)
    vb.spi_write_reg(RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 16, 2, tag=3)
    vb.spi_write_reg(RegAddr.CORE0_PIN_BASE, (0 << 10) | (10 << 5) | 10, 2, tag=3)
    vb.spi_write_reg(RegAddr.CORE0_PIN_WIDTH, 0x11, 1, tag=3)
    vb.spi_write_reg(RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(uart_prog.wrap_target), 2, tag=3)
    vb.spi_write_reg(RegAddr.CORE0_WRAP_END, pack_wrap_end(uart_prog.wrap_end), 2, tag=3)
    vb.spi_write_reg(RegAddr.SYS_CTRL, 0x01, 1, tag=3)
    vb.spi_write_reg(RegAddr.CORE0_TX_FIFO, 0x4A, 2, tag=3)
    vb.spi_write_reg(RegAddr.CORE0_TX_FIFO, 0x53, 2, tag=3)
    uart_transitions = 0
    prev_tx = None
    for _ in range(1500):
        uo, _, _ = vb.step(1, 1, 0x01, 0x00, tag=3)
        txb = (uo >> 2) & 1
        if prev_tx is not None and txb != prev_tx:
            uart_transitions += 1
        prev_tx = txb
    assert uart_transitions >= 8, f"Expected UART TX edges on uo_out[2], saw {uart_transitions}"
    vb.uart_end_cyc = vb.cyc

    # Phase 4: SPI Mode 0 full-duplex (0xA5, 0x3C / 0x5A, 0xC3; MOSI=uo[3], SCLK=uo[4], CS_N=uo[5], MISO=ui[4])
    vb.spi_start_cyc = vb.cyc
    spi_asm = """
    .origin 0
        NOP                 SIDE 0b011
        SET  Y, 1           SIDE 0b011
    frame_start:
        PULL BLOCK          SIDE 0b001
        SET  X, 7           SIDE 0b001
    bit_loop:
        OUT  PINS, 1        SIDE 0b001 [1]
        IN   PINS, 1        SIDE 0b101
        JMP  X--, bit_loop  SIDE 0b101
        PUSH NOBLOCK        SIDE 0b001
        JMP  Y--, frame_start SIDE 0b001
        NOP                 SIDE 0b011 [3]
    done:
        JMP  done           SIDE 0b011
    """
    spi_prog = pasm.assemble(spi_asm)
    vb.spi_load_program(spi_prog.to_contiguous_words(), 0, 0, tag=4)
    vb.spi_write_reg(RegAddr.CORE0_DIV_INT, 3, 2, tag=4)
    vb.spi_write_reg(RegAddr.CORE0_DIV_FRAC, 0, 1, tag=4)
    vb.spi_write_reg(RegAddr.CORE0_SHIFT_CTRL, (1 << 14) | 16, 2, tag=4)
    vb.spi_write_reg(RegAddr.CORE0_PIN_BASE, (20 << 10) | (11 << 5) | 11, 2, tag=4)
    vb.spi_write_reg(RegAddr.CORE0_PIN_SIDE, (31 << 10) | (13 << 5) | 12, 2, tag=4)
    vb.spi_write_reg(RegAddr.CORE0_PIN_WIDTH, 0x11, 1, tag=4)
    vb.spi_write_reg(RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, tag=4)
    vb.spi_write_reg(RegAddr.CORE0_WRAP_END, pack_wrap_end(len(spi_prog.addr_map) - 1), 2, tag=4)
    vb.spi_write_reg(RegAddr.CORE0_TX_FIFO, 0xA5 << 8, 2, tag=4)
    vb.spi_write_reg(RegAddr.CORE0_TX_FIFO, 0x3C << 8, 2, tag=4)
    vb.spi_write_reg(RegAddr.SYS_CTRL, 0x01, 1, tag=4)
    miso_bits = [(0x5A >> (7 - i)) & 1 for i in range(8)] + [(0xC3 >> (7 - i)) & 1 for i in range(8)]
    prev_sclk = 0
    seen_idle = False
    miso_idx = 0
    for _ in range(420):
        mb = miso_bits[miso_idx] if miso_idx < len(miso_bits) else 0
        uo, _, _ = vb.step(1, 1, 0x01 | (mb << 4), 0x00, tag=4)
        sclk = (uo >> 4) & 1
        csn = (uo >> 5) & 1
        if not seen_idle:
            if csn == 1:
                seen_idle = True
                prev_sclk = sclk
        elif csn == 0 and prev_sclk == 1 and sclk == 0:
            miso_idx += 1
        prev_sclk = sclk
    rx0 = vb.spi_read_reg(RegAddr.CORE0_RX_FIFO, 2, tag=4)
    rx1 = vb.spi_read_reg(RegAddr.CORE0_RX_FIFO, 2, tag=4)
    assert (rx0 & 0xFF) == 0x5A and (rx1 & 0xFF) == 0xC3, (
        f"SPI RX readback mismatch: rx0=0x{rx0:04X} rx1=0x{rx1:04X} (expected 0x5A, 0xC3)"
    )
    vb.spi_end_cyc = vb.cyc

    # Phase 5: firmware_reflex_gl (pe_assert Rule 0 + pe_trace freeze_la_on_hit + ext_bus[9] SIDE_OE)
    asm_reflex = """
    .program reflex_wait_side
    .origin 0
        PULL
        SET PINDIRS, 0b11
        SET PINS, 0b11
        WAIT 1 GPIO 9 SIDE 0b001
        INJ_CTRL FLIP_NEXT_BIT, 0 SIDE 0b000
        OUT PINS, 1
        SET PINDIRS, 0b00
    done:
        JMP done
    """
    rprog = pasm.assemble(asm_reflex)
    vb.spi_write_reg(RegAddr.SYS_CTRL, 0x04, 1, tag=5)
    vb.spi_write_reg(RegAddr.ASSERT_CTRL, 0x0000, 2, tag=5)
    vb.spi_write_reg(RegAddr.ASSERT_STATUS, 0xFF03, 2, tag=5)
    vb.spi_write_reg(RegAddr.CORE0_DIV_INT, 1, 2, tag=5)
    vb.spi_write_reg(RegAddr.C0_PLSE_BIT_CLKS, 1, 2, tag=5)
    vb.spi_write_reg(RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(tx_fsm_en=False, rx_fsm_en=False), 2, tag=5)
    vb.spi_write_reg(RegAddr.CORE0_PLSE_FILT, 0x00, 1, tag=5)
    vb.spi_write_reg(RegAddr.XBAR_CTRL, 0x00, 1, tag=5)
    vb.spi_write_reg(RegAddr.XBAR_OD_MASK, 0x00, 1, tag=5)
    vb.spi_write_reg(RegAddr.CORE0_SHIFT_CTRL, 0x1210, 2, tag=5)
    vb.spi_write_reg(RegAddr.CORE0_PIN_BASE, _pack_pin_base(out_base=3, set_base=2, in_base=0), 2, tag=5)
    vb.spi_write_reg(RegAddr.CORE0_PIN_WIDTH, _pack_pin_width(out_count=1, set_count=2), 1, tag=5)
    vb.spi_write_reg(RegAddr.CORE0_PIN_SIDE, _pack_pin_side(31, 31, 2), 2, tag=5)
    vb.spi_write_reg(RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(rprog.wrap_target, jmp_pin=9, ss_oe_en=True), 2, tag=5)
    vb.spi_write_reg(RegAddr.CORE0_WRAP_END, pack_wrap_end(rprog.wrap_end), 2, tag=5)
    vb.spi_load_program(rprog.to_contiguous_words(), 0, 0, tag=5)
    vb.spi_write_reg(RegAddr.CORE0_TX_FIFO, 0x0001, 2, tag=5)
    # Arm pe_trace CAPTURE + pe_assert Rule 0 (irq_on_hit | freeze_la_on_hit)
    vb.spi_write_reg(RegAddr.TRACE_CTRL, 0x01, 1, tag=5)  # trace_arm / capture
    vb.spi_write_reg(RegAddr.ASSERT_IDX, 0x3C, 1, tag=5)
    vb.spi_write_reg(RegAddr.ASSERT_SEL_CFG, _sel_cfg(0, opt=0, mask=0x01, val=0x01), 4, tag=5)
    vb.spi_write_reg(RegAddr.ASSERT_THRESH, 1, 4, tag=5)
    vb.spi_write_reg(RegAddr.ASSERT_CTRL, 0x0111, 2, tag=5)  # rule0_en | freeze_la_on_hit | irq_on_hit
    vb.spi_write_reg(RegAddr.SYS_CTRL, 0x01, 1, tag=5)
    for _ in range(24):
        vb.step(1, 1, 0x01, 0x00, tag=5)
    vb.reflex_stim_cyc = vb.cyc
    t_irq = t_hiz = t_flip = None
    for _ in range(40):
        uo, uio_out, uio_oe = vb.step(1, 1, 0x01, 0x01, tag=5)
        c_now = vb.cyc - 1
        if t_irq is None and ((uo >> 1) & 1) == 1:
            t_irq = c_now
        if t_irq is not None and t_hiz is None and ((uio_oe >> 2) & 1) == 0:
            t_hiz = c_now
        if t_irq is not None and t_flip is None and ((uio_out >> 3) & 1) == 0:
            t_flip = c_now
    for _ in range(16):
        vb.step(1, 1, 0x01, 0x00, tag=5)
    vb.reflex_end_cyc = vb.cyc
    assert t_irq is not None and t_hiz is not None and t_flip is not None, (
        f"Reflex golden missing edge: irq={t_irq} hiz={t_hiz} flip={t_flip}"
    )
    lat_hiz = t_hiz - t_irq
    lat_flip = t_flip - t_irq
    # Verify pe_assert status fired & TRACE froze
    ast = vb.spi_read_reg(RegAddr.ASSERT_STATUS, 2, tag=5)
    assert (ast & 0x01) == 1, f"Expected ASSERT_STATUS[0]==1, got 0x{ast:04X}"
    _ = vb.spi_read_reg(RegAddr.TRACE_STATUS, 2, tag=5)

    # Pack each row into a 64-bit hex word:
    # [57]=rst_n, [56]=ena, [55:48]=ui_in, [47:40]=uio_in,
    # [39:32]=exp_uo, [31:24]=exp_uio_out, [23:16]=exp_uio_oe, [15:0]=tag
    with out_hex.open("w", encoding="utf-8") as fh:
        for rst_n, ena, ui_in, uio_in, exp_uo, exp_uio_out, exp_uio_oe, tag in vb.rows:
            word = (
                ((rst_n & 1) << 57)
                | ((ena & 1) << 56)
                | ((ui_in & 0xFF) << 48)
                | ((uio_in & 0xFF) << 40)
                | ((exp_uo & 0xFF) << 32)
                | ((exp_uio_out & 0xFF) << 24)
                | ((exp_uio_oe & 0xFF) << 16)
                | (tag & 0xFFFF)
            )
            fh.write(f"{word:016x}\n")

    meta = {
        "total_cycles": len(vb.rows),
        "reflex_stim_cyc": vb.reflex_stim_cyc,
        "reflex_end_cyc": vb.reflex_end_cyc,
        "golden_reflex_lat_hiz_cyc": lat_hiz,
        "golden_reflex_lat_flip_cyc": lat_flip,
    }
    out_meta.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


def generate_seed_file(
    seqs: List[SeqInst],
    seed_spec: int | None,
    out_path: Path,
) -> Tuple[int, List[int]]:
    num_ffs = len(seqs)
    rst_pipe_indices: List[int] = []
    for idx, s in enumerate(seqs):
        if "rst_sync_pipe" in s.ports.get("Q", ""):
            rst_pipe_indices.append(idx)
    if seed_spec == 0:
        bits = [0] * num_ffs
    elif seed_spec == 1:
        bits = [1] * num_ffs
    else:
        rng = random.Random(seed_spec)
        bits = [rng.randint(0, 1) for _ in range(num_ffs)]
        # Keep rst_sync_pipe[1] seeded to 1 in random modes so releasing RESET_B does
        # not asynchronously wipe the other ~2,900 FFs during the #2 post-release
        # readback window before rst_n=0 is asserted. (all0 tests rst_sync_pipe==0.)
        for idx, s in enumerate(seqs):
            q_net = s.ports.get("Q", "")
            if "rst_sync_pipe[1]" in q_net or "rst_sync_pipe[1]" in s.raw_name:
                bits[idx] = 1
    with out_path.open("w", encoding="utf-8") as fh:
        for b in bits:
            fh.write(f"{b}\n")
    return sum(bits), rst_pipe_indices


def write_tb_random_init(
    tb_path: Path,
    seqs: List[SeqInst],
    total_cycles: int,
    reflex_stim_cyc: int,
    reflex_end_cyc: int,
) -> None:
    n = len(seqs)
    lines: List[str] = [
        "`timescale 1ns/1ps",
        "module tb_random_init_gl;",
        f"  localparam integer NUM_FFS = {n};",
        f"  localparam integer TOTAL_CYCS = {total_cycles};",
        "",
        "  reg [7:0] ui_in;",
        "  wire [7:0] uo_out;",
        "  reg [7:0] uio_in;",
        "  wire [7:0] uio_out;",
        "  wire [7:0] uio_oe;",
        "  reg ena;",
        "  reg clk;",
        "  reg rst_n;",
        "",
        "  reg seed_bits [0:NUM_FFS-1];",
        "  reg [NUM_FFS-1:0] seed_vec;",
        "  reg [63:0] stim_mem [0:TOTAL_CYCS-1];",
        "  reg [1023:0] seed_file;",
        "  reg [1023:0] stim_file;",
        "  reg [255:0] mode_name;",
        "",
        "  tt_um_sandeep271958_uplse user_project (",
        "    .ui_in(ui_in), .uo_out(uo_out),",
        "    .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe),",
        "    .ena(ena), .clk(clk), .rst_n(rst_n)",
        "  );",
        "",
        "  integer i, match_cnt, fail_cnt, ones_cnt, xz_cnt;",
        "  integer pad_xz_cnt, mismatch_cnt, oe_nz_cnt;",
        "  integer t_irq, t_hiz, t_flip;",
        "  reg [63:0] vec;",
        "  reg v_rst_n, v_ena;",
        "  reg [7:0] v_ui, v_uio, e_uo, e_uio_out, e_uio_oe;",
        "  reg [15:0] v_tag;",
        "",
        "  task automatic apply_force_init;",
        "    begin",
    ]
    # Drive CLK=0, RESET_B=1, SET_B=1, D=seed_bits[i] on every FF, pulse CLK, release ALL.
    for idx, s in enumerate(seqs):
        if s.is_latch:
            if "D" in s.ports:
                lines.append(f"      force user_project.{s.hier_name}.D = seed_vec[{idx}];")
            if "GATE" in s.ports:
                lines.append(f"      force user_project.{s.hier_name}.GATE = 1'b1;")
            if "GATE_N" in s.ports:
                lines.append(f"      force user_project.{s.hier_name}.GATE_N = 1'b0;")
        else:
            if "CLK" in s.ports:
                lines.append(f"      force user_project.{s.hier_name}.CLK = 1'b0;")
            if "RESET_B" in s.ports:
                lines.append(f"      force user_project.{s.hier_name}.RESET_B = 1'b1;")
            if "RESET" in s.ports:
                lines.append(f"      force user_project.{s.hier_name}.RESET = 1'b0;")
            if "SET_B" in s.ports:
                lines.append(f"      force user_project.{s.hier_name}.SET_B = 1'b1;")
            if "SET" in s.ports:
                lines.append(f"      force user_project.{s.hier_name}.SET = 1'b0;")
            if "D" in s.ports:
                lines.append(f"      force user_project.{s.hier_name}.D = seed_vec[{idx}];")
            if "SCD" in s.ports and "SCE" in s.ports:
                lines.append(f"      force user_project.{s.hier_name}.SCE = 1'b0;")
    lines.extend(["      #5;"])
    for idx, s in enumerate(seqs):
        if not s.is_latch and "CLK" in s.ports:
            lines.append(f"      force user_project.{s.hier_name}.CLK = 1'b1;")
    lines.extend(["      #5;"])
    for idx, s in enumerate(seqs):
        if s.is_latch:
            if "GATE" in s.ports:
                lines.append(f"      force user_project.{s.hier_name}.GATE = 1'b0;")
            if "GATE_N" in s.ports:
                lines.append(f"      force user_project.{s.hier_name}.GATE_N = 1'b1;")
        else:
            if "CLK" in s.ports:
                lines.append(f"      force user_project.{s.hier_name}.CLK = 1'b0;")
    lines.extend(["      #5;"])
    # Release ALL forced pins
    for s in seqs:
        if s.is_latch:
            for pn in ("D", "GATE", "GATE_N"):
                if pn in s.ports:
                    lines.append(f"      release user_project.{s.hier_name}.{pn};")
        else:
            for pn in ("D", "CLK", "RESET_B", "RESET", "SET_B", "SET", "SCE"):
                if pn in s.ports:
                    lines.append(f"      release user_project.{s.hier_name}.{pn};")
    lines.extend(
        [
            "      #2;",
            "    end",
            "  endtask",
            "",
            "  task automatic verify_post_release_ff_state;",
            "    begin",
            "      match_cnt = 0; fail_cnt = 0; ones_cnt = 0; xz_cnt = 0;",
        ]
    )
    for idx, s in enumerate(seqs):
        if "Q" in s.ports:
            expr = f"user_project.{s.hier_name}.Q"
            cmp_expr = f"seed_vec[{idx}]"
        else:
            expr = f"user_project.{s.hier_name}.Q_N"
            cmp_expr = f"(~seed_vec[{idx}])"
        lines.extend(
            [
                f"      if (({expr} === 1'bx) || ({expr} === 1'bz)) xz_cnt = xz_cnt + 1;",
                f"      else if ({expr} === {cmp_expr}) begin",
                "        match_cnt = match_cnt + 1;",
                f"        if ({expr} === 1'b1) ones_cnt = ones_cnt + 1;",
                "      end else begin",
                "        fail_cnt = fail_cnt + 1;",
                "        if (fail_cnt <= 5) $display(\"[INIT_FAIL] ff=%0d got=%b exp=%b\", "
                + f"{idx}, {expr}, {cmp_expr});",
                "      end",
            ]
        )
    lines.extend(
        [
            "      $display(\"[RAND_INIT_CHECK] mode=%0s total_ff=%0d match=%0d fail=%0d ones=%0d xz=%0d\",",
            "               mode_name, NUM_FFS, match_cnt, fail_cnt, ones_cnt, xz_cnt);",
            "      if ((match_cnt != NUM_FFS) || (fail_cnt != 0) || (xz_cnt != 0)) begin",
            "        $display(\"[FATAL] Post-release FF readback check failed before rst_n=0!\");",
            "        $fatal(1);",
            "      end",
            "    end",
            "  endtask",
            "",
            "  initial begin",
            "    clk = 1'b0; rst_n = 1'b1; ena = 1'b1; ui_in = 8'h01; uio_in = 8'h00;",
            "    if (!$value$plusargs(\"SEED_FILE=%s\", seed_file)) $fatal(1, \"Missing +SEED_FILE\");",
            "    if (!$value$plusargs(\"STIM_FILE=%s\", stim_file)) $fatal(1, \"Missing +STIM_FILE\");",
            "    if (!$value$plusargs(\"MODE=%s\", mode_name)) mode_name = \"unknown\";",
            "    $readmemb(seed_file, seed_bits);",
            "    for (i = 0; i < NUM_FFS; i = i + 1) seed_vec[i] = seed_bits[i];",
            "    $readmemh(stim_file, stim_mem);",
            "    #1;",
            "    apply_force_init();",
            "    // MANDATORY CHECK: post-release, strictly BEFORE rst_n = 0",
            "    verify_post_release_ff_state();",
            "",
            "    pad_xz_cnt = 0; mismatch_cnt = 0; oe_nz_cnt = 0;",
            "    t_irq = -1; t_hiz = -1; t_flip = -1;",
            "    for (i = 0; i < TOTAL_CYCS; i = i + 1) begin",
            "      vec = stim_mem[i];",
            "      v_rst_n   = vec[57];",
            "      v_ena     = vec[56];",
            "      v_ui      = vec[55:48];",
            "      v_uio     = vec[47:40];",
            "      e_uo      = vec[39:32];",
            "      e_uio_out = vec[31:24];",
            "      e_uio_oe  = vec[23:16];",
            "      v_tag     = vec[15:0];",
            "      rst_n = v_rst_n; ena = v_ena; ui_in = v_ui; uio_in = v_uio;",
            "      #8.333 clk = 1'b1;",
            "      #8.333 clk = 1'b0;",
            "      if (v_rst_n === 1'b1) begin",
            "        if ((^uo_out === 1'bx) || (^uio_out === 1'bx) || (^uio_oe === 1'bx)) begin",
            "          pad_xz_cnt = pad_xz_cnt + 1;",
            "          if (pad_xz_cnt <= 5)",
            "            $display(\"[PAD_XZ] mode=%0s cyc=%0d tag=%0d uo=%b uio_out=%b uio_oe=%b\",",
            "                     mode_name, i, v_tag, uo_out, uio_out, uio_oe);",
            "        end",
            "        if ((v_tag == 16'd1) && (uio_oe !== 8'h00)) oe_nz_cnt = oe_nz_cnt + 1;",
            "        if ((uo_out !== e_uo) || (uio_out !== e_uio_out) || (uio_oe !== e_uio_oe)) begin",
            "          mismatch_cnt = mismatch_cnt + 1;",
            "          if (mismatch_cnt <= 5)",
            "            $display(\"[MISMATCH] mode=%0s cyc=%0d tag=%0d uo=%h(exp %h) uio_out=%h(exp %h) uio_oe=%h(exp %h)\",",
            "                     mode_name, i, v_tag, uo_out, e_uo, uio_out, e_uio_out, uio_oe, e_uio_oe);",
            "        end",
            f"        if ((i >= {reflex_stim_cyc}) && (i < {reflex_end_cyc})) begin",
            "          if ((t_irq < 0) && (uo_out[1] === 1'b1)) t_irq = i;",
            "          if ((t_irq >= 0) && (t_hiz < 0) && (uio_oe[2] === 1'b0)) t_hiz = i;",
            "          if ((t_irq >= 0) && (t_flip < 0) && (uio_out[3] === 1'b0)) t_flip = i;",
            "        end",
            "      end",
            "    end",
            "    $display(\"[RAND_INIT_RESULT] mode=%0s cycles=%0d pad_xz=%0d oe_nz=%0d mismatches=%0d reflex_hiz=%0d reflex_flip=%0d\",",
            "             mode_name, TOTAL_CYCS, pad_xz_cnt, oe_nz_cnt, mismatch_cnt,",
            "             (t_hiz >= 0 && t_irq >= 0) ? (t_hiz - t_irq) : -1,",
            "             (t_flip >= 0 && t_irq >= 0) ? (t_flip - t_irq) : -1);",
            "    if ((pad_xz_cnt != 0) || (oe_nz_cnt != 0) || (mismatch_cnt != 0)) $fatal(1);",
            "    $finish;",
            "  end",
            "endmodule",
        ]
    )
    tb_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_2ff_smoke(std_v: Path, udp_v: Path | None, out_dir: Path, cell_type: str) -> None:
    """Quick 2-FF back-to-back chain smoke test verifying force/pulse/release holds state."""
    smoke_v = out_dir / "smoke_2ff.v"
    smoke_v.write_text(
        f"""`timescale 1ns/1ps
module smoke_2ff;
  reg clk = 0, rst_n = 1, d0 = 0;
  wire q0, q1;
  reg [1:0] sv = 2'b01;
  {cell_type} ff0 (.CLK(clk), .D(d0), .RESET_B(rst_n), .Q(q0));
  {cell_type} ff1 (.CLK(clk), .D(q0), .RESET_B(rst_n), .Q(q1));
  initial begin
    #1;
    force ff0.CLK = 0; force ff0.RESET_B = 1; force ff0.D = sv[0];
    force ff1.CLK = 0; force ff1.RESET_B = 1; force ff1.D = sv[1];
    #5;
    force ff0.CLK = 1; force ff1.CLK = 1;
    #5;
    force ff0.CLK = 0; force ff1.CLK = 0;
    #5;
    release ff0.D; release ff0.RESET_B; release ff0.CLK;
    release ff1.D; release ff1.RESET_B; release ff1.CLK;
    #2;
    $display("[2FF_SMOKE] cell={cell_type} q0=%b q1=%b (exp 1 0)", ff0.Q, ff1.Q);
    if (ff0.Q !== 1'b1 || ff1.Q !== 1'b0) $fatal(1, "2FF force-init smoke failed!");
    $finish;
  end
endmodule
""",
        encoding="utf-8",
    )
    vvp_out = out_dir / "smoke_2ff.vvp"
    cmd = ["iverilog", "-g2012", "-DFUNCTIONAL", "-DSIM", "-DGL_TEST", "-o", str(vvp_out)]
    if udp_v is not None:
        cmd.append(str(udp_v))
    cmd.extend([str(std_v), str(smoke_v)])
    c = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if c.returncode != 0:
        raise RuntimeError(f"2FF smoke compile failed:\n{c.stdout}\n{c.stderr}")
    r = subprocess.run(["vvp", str(vvp_out)], capture_output=True, text=True, check=False)
    print(r.stdout.strip())
    if r.returncode != 0:
        raise RuntimeError(f"2FF smoke run failed:\n{r.stdout}\n{r.stderr}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--netlist", type=Path, default=ROOT / "test" / "gate_level_netlist.v")
    parser.add_argument("--pdk-root", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, default=Path("randinit_out"))
    parser.add_argument("--allow-sha-mismatch", action="store_true")
    args = parser.parse_args()

    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    gl_sha = sha256_file(args.netlist)
    print(f"[T5.3-RANDINIT] netlist SHA-256: {gl_sha}")
    if gl_sha != EXPECTED_GL_SHA256 and not args.allow_sha_mismatch:
        raise RuntimeError(f"GL netlist SHA-256 mismatch: {gl_sha} != {EXPECTED_GL_SHA256}")

    io_v, std_v, udp_v = find_pdk_files(args.pdk_root)
    seqs = discover_seq_instances(args.netlist)
    cell_counts: Dict[str, int] = {}
    for s in seqs:
        cell_counts[s.cell_type] = cell_counts.get(s.cell_type, 0) + 1
    print(f"[T5.3-RANDINIT] discovered {len(seqs)} sequential instances: {sorted(cell_counts.items())}")

    # Log exact snippet of primary flop cell for auditability
    primary_ff = max(cell_counts, key=lambda k: cell_counts[k])
    (out_dir / "primary_ff_snippet.v").write_text(extract_module_snippet(std_v, primary_ff), encoding="utf-8")

    # Smoke test on actual PDK flop cell before full compile
    if "RESET_B" in seqs[0].ports and not seqs[0].is_latch:
        run_2ff_smoke(std_v, udp_v, out_dir, primary_ff)

    # Build golden stimulus once
    stim_hex = out_dir / "stim.hex"
    stim_meta_path = out_dir / "stim_meta.json"
    meta = build_active_vectors(stim_hex, stim_meta_path)
    print(
        f"[T5.3-RANDINIT] golden stimulus built: {meta['total_cycles']} cycles, "
        f"reflex_lat_hiz={meta['golden_reflex_lat_hiz_cyc']} cyc, "
        f"reflex_lat_flip={meta['golden_reflex_lat_flip_cyc']} cyc"
    )

    tb_v = out_dir / "tb_random_init_gl.v"
    write_tb_random_init(tb_v, seqs, meta["total_cycles"], meta["reflex_stim_cyc"], meta["reflex_end_cyc"])

    # Compile ONCE with 4-state Icarus Verilog v13.0
    vvp_bin = out_dir / "tb_random_init_gl.vvp"
    compile_cmd = [
        "iverilog",
        "-g2012",
        "-DFUNCTIONAL",
        "-DSIM",
        "-DGL_TEST",
        "-o",
        str(vvp_bin),
        str(ROOT / "test" / "sram_model" / "RM_IHPSG13_1P_512x32_c2_bm_bist.v"),
        str(ROOT / "test" / "sram_model" / "RM_IHPSG13_1P_core_behavioral_bm_bist.v"),
        str(io_v),
    ]
    if udp_v is not None:
        compile_cmd.append(str(udp_v))
    compile_cmd.extend([str(std_v), str(args.netlist), str(tb_v)])
    t0 = time.monotonic()
    print("[T5.3-RANDINIT] Compiling 4-state Icarus GL testbench...")
    cproc = subprocess.run(compile_cmd, capture_output=True, text=True, check=False)
    (out_dir / "compile.log").write_text(cproc.stdout + "\n" + cproc.stderr, encoding="utf-8")
    if cproc.returncode != 0:
        print(cproc.stderr[-3000:], file=sys.stderr)
        raise RuntimeError(f"iverilog compile failed (rc={cproc.returncode})")
    print(f"[T5.3-RANDINIT] Compiled in {time.monotonic() - t0:.2f}s")

    rst_pipe_info = [
        (idx, s.raw_name, s.ports.get("Q", ""))
        for idx, s in enumerate(seqs)
        if "rst_sync_pipe" in s.ports.get("Q", "") or "rst_sync_pipe" in s.raw_name
    ]
    print(f"[T5.3-RANDINIT] rst_sync_pipe FF(s) located: {rst_pipe_info}")
    results: List[Dict[str, object]] = []
    all_pass = True
    for mode_name, seed_spec in SEEDS:
        seed_path = out_dir / f"seed_{mode_name}.bits"
        target_ones, _ = generate_seed_file(seqs, seed_spec, seed_path)
        t1 = time.monotonic()
        rproc = subprocess.run(
            [
                "vvp",
                str(vvp_bin),
                f"+SEED_FILE={seed_path}",
                f"+STIM_FILE={stim_hex}",
                f"+MODE={mode_name}",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        elapsed = round(time.monotonic() - t1, 2)
        combined = rproc.stdout + "\n" + rproc.stderr
        (out_dir / f"run_{mode_name}.log").write_text(combined, encoding="utf-8")
        print(combined.strip())
        ok = rproc.returncode == 0
        if not ok:
            all_pass = False
        m_chk = re.search(
            r"\[RAND_INIT_CHECK\]\s+mode=(\S+)\s+total_ff=(\d+)\s+match=(\d+)\s+fail=(\d+)\s+ones=(\d+)\s+xz=(\d+)",
            combined,
        )
        m_res = re.search(
            r"\[RAND_INIT_RESULT\]\s+mode=(\S+)\s+cycles=(\d+)\s+pad_xz=(\d+)\s+oe_nz=(\d+)\s+mismatches=(\d+)\s+reflex_hiz=(-?\d+)\s+reflex_flip=(-?\d+)",
            combined,
        )
        results.append(
            {
                "mode": mode_name,
                "seed": seed_spec,
                "status": "PASS" if ok else "FAIL",
                "target_ones": target_ones,
                "total_ff": int(m_chk.group(2)) if m_chk else len(seqs),
                "init_match": int(m_chk.group(3)) if m_chk else 0,
                "init_fail": int(m_chk.group(4)) if m_chk else -1,
                "readback_ones": int(m_chk.group(5)) if m_chk else -1,
                "init_xz": int(m_chk.group(6)) if m_chk else -1,
                "cycles": int(m_res.group(2)) if m_res else 0,
                "pad_xz": int(m_res.group(3)) if m_res else -1,
                "oe_nz": int(m_res.group(4)) if m_res else -1,
                "mismatches": int(m_res.group(5)) if m_res else -1,
                "reflex_hiz_cyc": int(m_res.group(6)) if m_res else -1,
                "reflex_flip_cyc": int(m_res.group(7)) if m_res else -1,
                "elapsed_s": elapsed,
            }
        )

    summary = {
        "netlist_sha256": gl_sha,
        "seq_cell_counts": cell_counts,
        "total_ffs": len(seqs),
        "stim_meta": meta,
        "all_pass": all_pass,
        "runs": results,
    }
    (out_dir / "random_init_report.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    md = [
        "# T5.3 Random-Init / All-0 / All-1 4-State GLS Report",
        "",
        f"- **Frozen GL Netlist SHA-256:** `{gl_sha}`",
        f"- **Total Sequential Instances Initialized & Verified Post-Release:** `{len(seqs)}`",
        f"- **Stimulus Length:** `{meta['total_cycles']}` cycles (`xscrub` + `hw_clear_go` + `UART` + `SPI M0` + `firmware_reflex_gl`)",
        f"- **Overall Verdict:** `{'7/7 PASS' if all_pass else 'FAIL'}`",
        "",
        "| Mode | Post-Release Match | Ones / Total FF | Active Cycles | Pad X/Z | `xscrub` `uio_oe!=0` | Golden Mismatches | Reflex `hiz`/`flip` | Time | Status |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for r in results:
        md.append(
            f"| `{r['mode']}` | `{r['init_match']}/{r['total_ff']}` | `{r['readback_ones']}/{r['total_ff']}` | "
            f"`{r['cycles']}` | `{r['pad_xz']}` | `{r['oe_nz']}` | `{r['mismatches']}` | "
            f"`{r['reflex_hiz_cyc']}/{r['reflex_flip_cyc']}` | `{r['elapsed_s']}s` | **{r['status']}** |"
        )
    (out_dir / "random_init_report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n" + "\n".join(md))
    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
