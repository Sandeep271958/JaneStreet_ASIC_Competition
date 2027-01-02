#!/usr/bin/env python3
"""
Two-Pass Assembler & Static Bubble Analyzer for U-PLSE Protocol Emulator ASIC (32-bit ISA v3.1).

Instruction Word Format (32 bits, stored in 512x32 IHP SRAM):
  [31]    PARITY     : Odd parity over bits [30:0] (1 if popcount([30:0]) is even)
  [30:27] RSV        : 4'b0000
  [26]    TRACE_MARK : Pulse 60 MHz pe_trace marker on execution (@TRACE)
  [25]    FAULT_ARM  : Arm U-PLSE fault injector trigger (@FAULT)
  [24]    BRKPT      : Hardware breakpoint halt prior to execution (@BRKPT)
  [23:21] SIDE-SET   : 3 bits {SS_PIN_A, SS_PIN_B, SS_OE}
  [20:16] DELAY      : 5 bits (0..31 core ticks after instruction execution)
  [15:12] OPCODE     : 4 bits (13 opcodes + NOP alias)
  [11:0]  OPERAND    : 12 bits (opcode-specific; 9-bit PC addresses 0..511)

Supports:
  - Labels, integer/hex/binary expressions, .define macros
  - Directives: .program, .origin, .wrap_target, .wrap, .define, .word, .side_set
  - Inline modifiers in any order: [delay], SIDE <val>, @BRKPT, @FAULT, @TRACE
  - Static 2-cycle SRAM fetch bubble analyzer (--check-bubbles, --div-int)
  - Disassembly and JSON / HEX / MEMH output formats
"""

from __future__ import annotations

import argparse
import ast
import json
import operator
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple


MAX_PROGRAM_WORDS = 512

OPCODES = {
    "JMP": 0b0000,
    "WAIT": 0b0001,
    "IN": 0b0010,
    "OUT": 0b0011,
    "PUSH": 0b0100,
    "PULL": 0b0100,
    "MOV": 0b0101,
    "NOP": 0b0101,
    "SET": 0b0110,
    "IRQ": 0b0111,
    "ALU": 0b1000,
    "TIME": 0b1001,
    "CDR_SYNC": 0b1010,
    "INJ_CTRL": 0b1011,
    "TRACE_TRIG": 0b1100,
}

JMP_CONDS = {
    "": 0b000,
    "!X": 0b001,
    "X--": 0b010,
    "!Y": 0b011,
    "Y--": 0b100,
    "X!=Y": 0b101,
    "PIN": 0b110,
    "!OSRE": 0b111,
}

WAIT_SRCS = {
    "GPIO": 0b000,
    "PIN": 0b001,
    "IRQ": 0b010,
    "EXT_TRIG": 0b011,
    "PAT_MATCH": 0b100,
}

IN_SRCS = {
    "PINS": 0b000,
    "X": 0b001,
    "Y": 0b010,
    "NULL": 0b011,
    "ISR": 0b100,
    "OSR": 0b101,
    "STATUS": 0b110,
    "CRC": 0b111,
}

OUT_DSTS = {
    "PINS": 0b000,
    "X": 0b001,
    "Y": 0b010,
    "NULL": 0b011,
    "PINDIRS": 0b100,
    "PC": 0b101,
    "ISR": 0b110,
    "EXEC": 0b111,
}

MOV_DSTS = {
    "PINS": 0b000,
    "X": 0b001,
    "Y": 0b010,
    "EXEC": 0b011,
    "PC": 0b100,
    "ISR": 0b101,
    "OSR": 0b110,
}

MOV_SRCS = {
    "PINS": 0b0000,
    "X": 0b0001,
    "Y": 0b0010,
    "NULL": 0b0011,
    "STATUS": 0b0100,
    "ISR": 0b0101,
    "OSR": 0b0110,
    "CRC": 0b0111,
    "CRC_HI": 0b1000,
    "TIMESTAMP": 0b1001,
    "PRNG_LO": 0b1010,
    "PRNG": 0b1010,
}

SET_DSTS = {
    "PINS": 0b000,
    "X": 0b001,
    "Y": 0b010,
    "PINDIRS": 0b100,
    "XBAR_OD_LSB": 0b110,
    "PLSE": 0b111,
}

ALU_OPS = {
    "ADD": 0b000,
    "SUB": 0b001,
    "AND": 0b010,
    "OR": 0b011,
    "XOR": 0b100,
    "SHL1": 0b101,
    "SHR1": 0b110,
    "CMP_EQ": 0b111,
}

ALU_DSTS = {
    "X": 0b000,
    "Y": 0b001,
    "OSR": 0b010,
    "ISR": 0b011,
    "NONE": 0b100,
}

ALU_SRCA = {
    "X": 0b000,
    "Y": 0b001,
    "OSR": 0b010,
    "ISR": 0b011,
    "ZERO": 0b100,
    "NULL": 0b100,
    "0": 0b100,
    "#0": 0b100,
    "CRC": 0b101,
    "STATUS": 0b110,
    "TIMESTAMP": 0b111,
}

ALU_SRCB = {
    "X": 0b000,
    "Y": 0b001,
    "OSR": 0b010,
    "ISR": 0b011,
    "1": 0b100,
    "#1": 0b100,
    "2": 0b101,
    "#2": 0b101,
    "4": 0b110,
    "#4": 0b110,
    "8": 0b111,
    "#8": 0b111,
}

INJ_CMDS = {
    "DISARM": 0,
    "NONE": 0,
    "ARM": 1,
    "ARM_1SHOT": 1,
    "RSV": 2,
    "FLIP_NEXT_BIT": 3,
    "FLIP": 3,
}

TRACE_TRIG_CMDS = {
    "EMIT_MARKER": 0,
    "MARKER": 0,
    "MARK": 0,
    "START": 0,
    "ARM_LA": 1,
    "ARM": 1,
    "TRIGGER_NOW": 2,
    "TRIG": 2,
    "NOW": 2,
    "STOP_LA": 3,
    "STOP": 3,
}

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.LShift: operator.lshift,
    ast.RShift: operator.rshift,
    ast.BitOr: operator.or_,
    ast.BitXor: operator.xor,
    ast.BitAnd: operator.and_,
}

_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Invert: operator.invert,
}


class AssemblyError(Exception):
    """Raised when assembly source contains a syntax or semantic error."""

    def __init__(self, message: str, line_no: Optional[int] = None, filename: str = "<input>"):
        loc = f"{filename}:{line_no}: " if line_no is not None else f"{filename}: "
        super().__init__(f"{loc}{message}")
        self.line_no = line_no
        self.filename = filename


@dataclass(frozen=True)
class BubbleWarning:
    """Static 2-cycle SRAM taken-branch refill bubble diagnostic."""

    pc: int
    kind: str
    div_int: int
    delay: int
    bubble_clks: int
    source: str
    message: str


@dataclass(frozen=True)
class TimingReport:
    """Static frozen-silicon physics & turnaround timing gate report (`--verify-timing`)."""

    ok: bool
    role: Optional[str]
    clk_mhz: float
    target_rate_hz: Optional[float]
    max_allowed_hz: Optional[float]
    div_int: int
    div_frac: int
    bit_clks: Optional[int]
    half_bit_en: bool
    errors: Tuple[str, ...]
    warnings: Tuple[str, ...]
    bubble_count: int


def parse_timing_annotations(source: str) -> Dict[str, str]:
    """Extract optional `; @timing key=val ...` header metadata from .pasm comments."""
    meta: Dict[str, str] = {}
    for line in source.splitlines():
        m = re.search(r"(?:;|//)\s*@timing\b(.*)$", line, re.IGNORECASE)
        if not m:
            continue
        for tok in m.group(1).strip().split():
            if "=" in tok:
                k, v = tok.split("=", 1)
                meta[k.strip().lower()] = v.strip()
    return meta


def verify_timing(
    prog: "AssembledProgram",
    *,
    div_int: int = 1,
    div_frac: int = 0,
    clk_mhz: float = 60.0,
    role: Optional[str] = None,
    target_rate_hz: Optional[float] = None,
    half_bit_en: bool = False,
    bit_clks: Optional[int] = None,
    tlow_ns: Optional[float] = None,
    thigh_ns: Optional[float] = None,
    source_meta: Optional[Dict[str, str]] = None,
) -> TimingReport:
    """
    Validate a compiled program against frozen `v3.6-silicon-freeze` physical limits:
      - `sync_slave`: <= 5.6 MHz * (clk_mhz / 60.0) (~93.3 ns pad-to-pad turnaround)
      - `i3c_read`:   <= 5.0 MHz * (clk_mhz / 60.0) and tLOW >= 65.3 ns T-bit budget
      - `i3c_write`:  <= 12.0 MHz * (clk_mhz / 60.0) and tHIGH < 50.0 ns spike-filter spec
      - `half_bit_en`: BIT_CLKS >= 4 (RX) or >= 2 (TX); BIT_CLKS >= 1
      - `TIME WAIT/ADD`: imm10 <= 1023 (wrap-safe << 32,767 clks)
      - Taken-branch refill bubbles via `prog.analyze_bubbles(div_int)`
    """
    meta = source_meta or {}
    eff_role = (role or meta.get("role") or "tx").lower()
    if target_rate_hz is None:
        raw_rate = meta.get("target_rate_hz") or meta.get("max_rate_hz")
        if raw_rate is not None:
            try:
                target_rate_hz = float(raw_rate)
            except ValueError:
                target_rate_hz = None
    if div_int == 1 and "div_int" in meta and meta["div_int"].isdigit():
        div_int = max(1, int(meta["div_int"]))
    if bit_clks is None and "bit_clks" in meta and meta["bit_clks"].isdigit():
        bit_clks = int(meta["bit_clks"])
    if not half_bit_en and meta.get("half_bit_en") in ("1", "true", "True"):
        half_bit_en = True

    scale = clk_mhz / 60.0
    errors: List[str] = []
    warnings: List[str] = []
    max_allowed_hz: Optional[float] = None

    if clk_mhz <= 0:
        errors.append(f"clk_mhz must be positive (got {clk_mhz})")
    if div_int < 1 or div_int > 65535:
        errors.append(f"div_int={div_int} out of hardware range 1..65535")
    if not (0 <= div_frac <= 255):
        errors.append(f"div_frac={div_frac} out of hardware range 0..255")

    if bit_clks is not None:
        if bit_clks < 1 or bit_clks > 65535:
            errors.append(f"bit_clks={bit_clks} out of hardware range 1..65535")
        elif half_bit_en:
            min_hb = 4 if eff_role in ("rx", "sync_slave", "i3c_read") else 2
            if bit_clks < min_hb:
                errors.append(
                    f"half_bit_en=1 with role={eff_role} requires bit_clks >= {min_hb} (got {bit_clks})"
                )

    if eff_role == "sync_slave":
        max_allowed_hz = 5_600_000.0 * scale
        if target_rate_hz is not None and target_rate_hz > max_allowed_hz:
            errors.append(
                f"sync_slave rate {target_rate_hz/1e6:.3f} MHz exceeds ~93.3 ns turnaround ceiling "
                f"{max_allowed_hz/1e6:.3f} MHz at {clk_mhz:.1f} MHz"
            )
    elif eff_role == "i3c_read":
        max_allowed_hz = 5_000_000.0 * scale
        if target_rate_hz is not None and target_rate_hz > max_allowed_hz:
            errors.append(
                f"i3c_read rate {target_rate_hz/1e6:.3f} MHz exceeds ~65.3 ns T-bit turnaround ceiling "
                f"{max_allowed_hz/1e6:.3f} MHz at {clk_mhz:.1f} MHz"
            )
        if tlow_ns is not None and tlow_ns < 65.3:
            errors.append(f"i3c_read tLOW={tlow_ns:.2f} ns < 65.3 ns T-bit turnaround budget")
    elif eff_role == "i3c_write":
        max_allowed_hz = 12_000_000.0 * scale
        if target_rate_hz is not None and target_rate_hz > max_allowed_hz:
            errors.append(
                f"i3c_write rate {target_rate_hz/1e6:.3f} MHz exceeds controller ceiling "
                f"{max_allowed_hz/1e6:.3f} MHz at {clk_mhz:.1f} MHz"
            )
        if thigh_ns is not None and thigh_ns >= 50.0:
            errors.append(f"i3c_write tHIGH={thigh_ns:.2f} ns >= 50.0 ns I2C spike-filter limit")
    elif eff_role in ("tx", "rx", "open_drain"):
        max_allowed_hz = (clk_mhz * 1e6) / (4.0 if half_bit_en else 1.0)
        if target_rate_hz is not None and target_rate_hz > max_allowed_hz:
            errors.append(
                f"{eff_role} rate {target_rate_hz/1e6:.3f} MHz exceeds clock ceiling "
                f"{max_allowed_hz/1e6:.3f} MHz at {clk_mhz:.1f} MHz"
            )

    # Check TIME imm10 wrap-safety (10-bit imm << 32,767 half-period)
    for addr, word in prog.addr_map.items():
        if addr in prog.raw_word_addrs:
            continue
        if ((word >> 12) & 0xF) == OPCODES["TIME"]:
            mode = (word >> 10) & 0x3
            imm10 = word & 0x3FF
            if mode in (0b10, 0b11) and imm10 > 1023:
                errors.append(f"PC {addr}: TIME immediate {imm10} exceeds 10-bit limit")

    bubbles = prog.analyze_bubbles(div_int=div_int)
    for bw in bubbles:
        warnings.append(bw.message)

    return TimingReport(
        ok=len(errors) == 0,
        role=eff_role,
        clk_mhz=clk_mhz,
        target_rate_hz=target_rate_hz,
        max_allowed_hz=max_allowed_hz,
        div_int=div_int,
        div_frac=div_frac,
        bit_clks=bit_clks,
        half_bit_en=half_bit_en,
        errors=tuple(errors),
        warnings=tuple(warnings),
        bubble_count=len(bubbles),
    )


def compute_odd_parity(word31: int) -> int:
    """Return bit [31] such that the 32-bit word has odd parity over [31:0]."""
    w31 = word31 & 0x7FFF_FFFF
    bit31 = 1 if (w31.bit_count() % 2 == 0) else 0
    return (bit31 << 31) | w31


def verify_odd_parity(word32: int) -> bool:
    """Return True iff the 32-bit instruction word has valid odd parity."""
    return ((word32 & 0xFFFF_FFFF).bit_count() % 2) == 1


@dataclass
class AssembledProgram:
    """Output artifact produced by assembling a .pasm program."""

    name: str
    addr_map: Dict[int, int] = field(default_factory=dict)
    labels: Dict[str, int] = field(default_factory=dict)
    defines: Dict[str, int] = field(default_factory=dict)
    wrap_target: int = 0
    wrap_end: int = MAX_PROGRAM_WORDS - 1
    source_lines: Dict[int, str] = field(default_factory=dict)
    raw_word_addrs: set[int] = field(default_factory=set)

    def to_image(self, size: int = MAX_PROGRAM_WORDS) -> List[int]:
        """Return a fixed-size instruction memory image (odd-parity NOP padded)."""
        nop = compute_odd_parity((OPCODES["MOV"] << 12) | (MOV_DSTS["Y"] << 9) | MOV_SRCS["Y"])
        image = [nop] * size
        for addr, word in self.addr_map.items():
            if 0 <= addr < size:
                image[addr] = word & 0xFFFF_FFFF
        return image

    def to_contiguous_words(self) -> List[int]:
        """Return instructions ordered from lowest to highest used address."""
        if not self.addr_map:
            return []
        min_addr = min(self.addr_map)
        max_addr = max(self.addr_map)
        nop = compute_odd_parity((OPCODES["MOV"] << 12) | (MOV_DSTS["Y"] << 9) | MOV_SRCS["Y"])
        return [self.addr_map.get(a, nop) for a in range(min_addr, max_addr + 1)]

    def to_dict(self) -> dict:
        """Serialize program metadata and 32-bit machine code words."""
        return {
            "name": self.name,
            "isa": "v3.1",
            "max_words": MAX_PROGRAM_WORDS,
            "wrap_target": self.wrap_target,
            "wrap_end": self.wrap_end,
            "labels": self.labels,
            "defines": self.defines,
            "addr_map": {str(k): v for k, v in sorted(self.addr_map.items())},
            "words": [self.addr_map[k] for k in sorted(self.addr_map)],
        }

    def analyze_bubbles(self, div_int: int = 1) -> List[BubbleWarning]:
        """
        Compute taken-branch 2-cycle SRAM refill bubbles at the given integer divider.

        Sequential / .wrap instructions always sustain 0 bubbles (60 MIPS).
        Taken branches (JMP, OUT PC, MOV PC) spend 2 extra sys_clk cycles refilling
        the 2-stage SRAM pipeline (`REFILL1` + `REFILL2`), yielding:
            bubble_sys_clks = max(0, 3 - (delay + 1) * max(1, div_int))
        """
        d = max(1, int(div_int))
        warnings: List[BubbleWarning] = []
        for addr in sorted(self.addr_map):
            if addr in self.raw_word_addrs:
                continue
            word = self.addr_map[addr]
            op = (word >> 12) & 0xF
            opnd = word & 0xFFF
            delay = (word >> 16) & 0x1F

            kind: Optional[str] = None
            if op == OPCODES["JMP"]:
                kind = "JMP"
            elif op == OPCODES["OUT"] and ((opnd >> 9) & 0x7) == OUT_DSTS["PC"]:
                kind = "OUT PC"
            elif op == OPCODES["MOV"] and ((opnd >> 9) & 0x7) == MOV_DSTS["PC"]:
                kind = "MOV PC"

            if kind is None:
                continue

            avail = (delay + 1) * d
            bubble = max(0, 3 - avail)
            if bubble > 0:
                src = self.source_lines.get(addr, "")
                warnings.append(
                    BubbleWarning(
                        pc=addr,
                        kind=kind,
                        div_int=d,
                        delay=delay,
                        bubble_clks=bubble,
                        source=src,
                        message=(
                            f"PC {addr:3d} ({kind}, DIV_INT={d}, delay={delay}): "
                            f"+{bubble} sys_clk taken-branch refill bubble (use DIV_INT>=3, "
                            f"inline [delay] >= {(2 // d)}, or prefer .wrap loop for 0 bubbles)"
                        ),
                    )
                )
        return warnings

    def format_disassembly(self) -> str:
        """Return an annotated 32-bit ISA v3.1 disassembly listing."""
        lines = [
            f"Program: {self.name} (wrap_target={self.wrap_target}, wrap_end={self.wrap_end}, words={len(self.addr_map)})",
            " PC |   HEX    | P BFT | SIDE | DLY |  OP  |   OPERAND    | SOURCE",
            "----+----------+-------+------+-----+------+--------------+----------------------------------------",
        ]
        inv_labels: Dict[int, List[str]] = {}
        for lbl, addr in self.labels.items():
            inv_labels.setdefault(addr, []).append(lbl)

        for addr in sorted(self.addr_map):
            word = self.addr_map[addr]
            par = (word >> 31) & 1
            tmark = (word >> 26) & 1
            fault = (word >> 25) & 1
            brk = (word >> 24) & 1
            side = (word >> 21) & 0x7
            dly = (word >> 16) & 0x1F
            op = (word >> 12) & 0xF
            opnd = word & 0xFFF
            lbl_prefix = f"{','.join(inv_labels[addr])}: " if addr in inv_labels else ""
            src = self.source_lines.get(addr, "")
            tags = f"{par} {brk}{fault}{tmark}"
            lines.append(
                f"{addr:3d} | {word:08X} | {tags} |  {side:03b} | {dly:2d}  | {op:04b} | {opnd:012b} | {lbl_prefix}{src}"
            )
        return "\n".join(lines)


def _strip_comment(line: str) -> str:
    """Remove ';' and '//' comments from a source line."""
    earliest: Optional[int] = None
    for marker in (";", "//"):
        idx = line.find(marker)
        if idx != -1 and (earliest is None or idx < earliest):
            earliest = idx
    if earliest is not None:
        line = line[:earliest]
    return line.strip()


def _eval_expr(expr: str, symbols: Dict[str, int], line_no: int, filename: str) -> int:
    """Safely evaluate an integer arithmetic expression using defined symbols."""
    expr_str = expr.strip()
    if not expr_str:
        raise AssemblyError("Empty expression", line_no, filename)

    try:
        node = ast.parse(expr_str, mode="eval").body
    except SyntaxError as exc:
        raise AssemblyError(f"Invalid expression '{expr_str}': {exc.msg}", line_no, filename) from exc

    def _eval_node(n: ast.AST) -> int:
        if isinstance(n, ast.Constant) and isinstance(n.value, int) and not isinstance(n.value, bool):
            return int(n.value)
        if isinstance(n, ast.Name):
            if n.id in symbols:
                return symbols[n.id]
            upper_map = {k.upper(): v for k, v in symbols.items()}
            if n.id.upper() in upper_map:
                return upper_map[n.id.upper()]
            raise AssemblyError(f"Undefined symbol '{n.id}'", line_no, filename)
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN_OPS:
            left = _eval_node(n.left)
            right = _eval_node(n.right)
            if isinstance(n.op, (ast.FloorDiv, ast.Mod)) and right == 0:
                raise AssemblyError("Division by zero in expression", line_no, filename)
            return int(_BIN_OPS[type(n.op)](left, right))
        if isinstance(n, ast.UnaryOp) and type(n.op) in _UNARY_OPS:
            return int(_UNARY_OPS[type(n.op)](_eval_node(n.operand)))
        raise AssemblyError(f"Unsupported syntax in expression '{expr_str}'", line_no, filename)

    return _eval_node(node)


def _extract_modifiers(
    text: str, symbols: Dict[str, int], line_no: int, filename: str
) -> Tuple[str, int, int, int, int, int]:
    """
    Extract optional @BRKPT/@FAULT/@TRACE tags, [delay], and SIDE <expr> modifiers.
    Returns (core_text, side, delay, brkpt, fault_arm, trace_mark).
    """
    side = 0
    delay = 0
    brkpt = 0
    fault_arm = 0
    trace_mark = 0

    tag_pattern = re.compile(
        r"(?:@\s*(BRKPT|FAULT_ARM|FAULT|TRACE_MARK|TRACE)\b|\b(BRKPT|FAULT_ARM|TRACE_MARK)\b)",
        re.IGNORECASE,
    )
    for m in tag_pattern.finditer(text):
        tok = (m.group(1) or m.group(2) or "").upper()
        if tok == "BRKPT":
            brkpt = 1
        elif tok in ("FAULT", "FAULT_ARM"):
            fault_arm = 1
        elif tok in ("TRACE", "TRACE_MARK"):
            trace_mark = 1
    text = tag_pattern.sub(" ", text).strip()

    # Extract [delay] (0..31)
    delay_matches = list(re.finditer(r"\[([^\[\]]+)\]", text))
    if len(delay_matches) > 1:
        raise AssemblyError("Multiple delay modifiers '[...]' on a single instruction", line_no, filename)
    if delay_matches:
        m = delay_matches[0]
        delay = _eval_expr(m.group(1), symbols, line_no, filename)
        if not (0 <= delay <= 31):
            raise AssemblyError(f"Delay {delay} out of range (must be 0..31)", line_no, filename)
        text = (text[: m.start()] + " " + text[m.end() :]).strip()

    # Extract SIDE <expr> (0..7)
    side_matches = list(re.finditer(r"\bSIDE\b\s+(.+)$", text, re.IGNORECASE))
    if len(side_matches) > 1:
        raise AssemblyError("Multiple SIDE modifiers on a single instruction", line_no, filename)
    if side_matches:
        m = side_matches[0]
        side = _eval_expr(m.group(1), symbols, line_no, filename)
        if not (0 <= side <= 7):
            raise AssemblyError(f"Side-set value {side} out of range (must be 0..7)", line_no, filename)
        text = (text[: m.start()] + " " + text[m.end() :]).strip()

    return re.sub(r"\s+", " ", text).strip(), side, delay, brkpt, fault_arm, trace_mark


def _split_tokens(operand_str: str) -> List[str]:
    """Split instruction operands by commas or whitespace cleanly."""
    if not operand_str.strip():
        return []
    return [tok for tok in re.split(r"[\s,]+", operand_str.strip()) if tok]


def _encode_shift_count(count: int, line_no: int, filename: str) -> int:
    """Encode IN/OUT shift bit count: 1..15 encode directly, 16 encodes as 0 (5-bit field)."""
    if count == 16:
        return 0
    if 1 <= count <= 15:
        return count
    raise AssemblyError(f"Shift bit count {count} out of range (must be 1..16)", line_no, filename)


def _encode_instruction(
    instr_text: str, symbols: Dict[str, int], line_no: int, filename: str
) -> int:
    """Encode a single instruction string into a 32-bit ISA v3.1 word with odd parity."""
    core_text, side, delay, brkpt, fault_arm, trace_mark = _extract_modifiers(
        instr_text, symbols, line_no, filename
    )
    if not core_text:
        raise AssemblyError("Modifiers without instruction mnemonic", line_no, filename)

    parts = core_text.split(None, 1)
    mnemonic = parts[0].upper()
    rest = parts[1].strip() if len(parts) > 1 else ""

    if mnemonic not in OPCODES:
        raise AssemblyError(f"Unknown instruction mnemonic '{mnemonic}'", line_no, filename)

    opcode = OPCODES[mnemonic]
    operand = 0

    if mnemonic == "NOP":
        if rest:
            raise AssemblyError("NOP does not accept operands", line_no, filename)
        operand = (MOV_DSTS["Y"] << 9) | (0b00 << 7) | MOV_SRCS["Y"]

    elif mnemonic == "JMP":
        tokens = _split_tokens(rest)
        if len(tokens) == 1:
            cond_str = ""
            target_str = tokens[0]
        elif len(tokens) == 2:
            cond_str = tokens[0].upper()
            target_str = tokens[1]
        else:
            raise AssemblyError("JMP syntax: JMP [cond] <addr>", line_no, filename)
        if cond_str not in JMP_CONDS:
            raise AssemblyError(f"Unknown JMP condition '{tokens[0]}'", line_no, filename)
        addr = _eval_expr(target_str, symbols, line_no, filename)
        if not (0 <= addr < MAX_PROGRAM_WORDS):
            raise AssemblyError(f"JMP target {addr} out of range (0..511)", line_no, filename)
        operand = (JMP_CONDS[cond_str] << 9) | addr

    elif mnemonic == "WAIT":
        tokens = _split_tokens(rest)
        edge_bit = 0
        filtered: List[str] = []
        for tok in tokens:
            if tok.upper() == "EDGE":
                if edge_bit:
                    raise AssemblyError("Duplicate EDGE modifier in WAIT", line_no, filename)
                edge_bit = 1
            else:
                filtered.append(tok)

        if len(filtered) not in (2, 3):
            raise AssemblyError(
                "WAIT syntax: WAIT [EDGE] <pol> <GPIO|PIN|IRQ|EXT_TRIG|PAT_MATCH> [idx]",
                line_no,
                filename,
            )
        pol = _eval_expr(filtered[0], symbols, line_no, filename)
        if pol not in (0, 1):
            raise AssemblyError(f"WAIT polarity {pol} must be 0 or 1", line_no, filename)
        src_str = filtered[1].upper()
        if src_str not in WAIT_SRCS:
            raise AssemblyError(f"Unknown WAIT source '{filtered[1]}'", line_no, filename)
        if len(filtered) == 2:
            if src_str not in ("EXT_TRIG", "PAT_MATCH"):
                raise AssemblyError(f"WAIT source '{src_str}' requires <idx>", line_no, filename)
            idx = 0
        else:
            idx = _eval_expr(filtered[2], symbols, line_no, filename)
            if not (0 <= idx <= 31):
                raise AssemblyError(f"WAIT index {idx} out of range (0..31)", line_no, filename)
        operand = (pol << 11) | (WAIT_SRCS[src_str] << 8) | (edge_bit << 7) | idx

    elif mnemonic == "IN":
        tokens = _split_tokens(rest)
        if len(tokens) != 2:
            raise AssemblyError("IN syntax: IN <src>, <count>", line_no, filename)
        src_str = tokens[0].upper()
        if src_str not in IN_SRCS:
            raise AssemblyError(f"Unknown IN source '{tokens[0]}'", line_no, filename)
        count = _eval_expr(tokens[1], symbols, line_no, filename)
        operand = (IN_SRCS[src_str] << 9) | _encode_shift_count(count, line_no, filename)

    elif mnemonic == "OUT":
        tokens = _split_tokens(rest)
        if len(tokens) != 2:
            raise AssemblyError("OUT syntax: OUT <dst>, <count>", line_no, filename)
        dst_str = tokens[0].upper()
        if dst_str not in OUT_DSTS:
            raise AssemblyError(f"Unknown OUT destination '{tokens[0]}'", line_no, filename)
        count = _eval_expr(tokens[1], symbols, line_no, filename)
        operand = (OUT_DSTS[dst_str] << 9) | _encode_shift_count(count, line_no, filename)

    elif mnemonic in ("PUSH", "PULL"):
        direction = 0 if mnemonic == "PUSH" else 1
        cond_bit = 0
        # v3.1 operand[9] = blk (1=BLOCK default, 0=NOBLOCK)
        blk = 1
        chain_bit = 0
        seen_blk = False
        for tok in _split_tokens(rest):
            up = tok.upper()
            if (mnemonic == "PUSH" and up == "IFFULL") or (mnemonic == "PULL" and up == "IFEMPTY"):
                cond_bit = 1
            elif up == "BLOCK":
                if seen_blk:
                    raise AssemblyError(f"Conflicting/duplicate blocking flag '{tok}'", line_no, filename)
                blk = 1
                seen_blk = True
            elif up == "NOBLOCK":
                if seen_blk:
                    raise AssemblyError(f"Conflicting/duplicate blocking flag '{tok}'", line_no, filename)
                blk = 0
                seen_blk = True
            elif mnemonic == "PUSH" and up == "CHAIN":
                chain_bit = 1
            else:
                raise AssemblyError(f"Invalid {mnemonic} modifier '{tok}'", line_no, filename)
        operand = (direction << 11) | (cond_bit << 10) | (blk << 9) | (chain_bit << 8)

    elif mnemonic == "MOV":
        if "," not in rest:
            raise AssemblyError("MOV syntax: MOV <dst>, [~|::|<>]<src>", line_no, filename)
        dst_part, src_part = [p.strip() for p in rest.split(",", 1)]
        dst_str = dst_part.upper()
        if dst_str not in MOV_DSTS:
            raise AssemblyError(f"Unknown MOV destination '{dst_part}'", line_no, filename)

        op = 0b00
        src_clean = src_part.strip()
        if src_clean.startswith("~") or src_clean.startswith("!"):
            op = 0b01
            src_clean = src_clean[1:].strip()
        elif src_clean.startswith("::"):
            op = 0b10
            src_clean = src_clean[2:].strip()
        elif src_clean.startswith("<>"):
            op = 0b11
            src_clean = src_clean[2:].strip()
        else:
            sub = src_clean.split()
            if len(sub) == 2 and sub[1].upper() in ("INV", "INVERT"):
                op = 0b01
                src_clean = sub[0]
            elif len(sub) == 2 and sub[1].upper() in ("REV", "REVERSE"):
                op = 0b10
                src_clean = sub[0]
            elif len(sub) == 2 and sub[1].upper() in ("BSWAP", "BYTESWAP"):
                op = 0b11
                src_clean = sub[0]

        src_str = src_clean.upper()
        if src_str not in MOV_SRCS:
            raise AssemblyError(f"Unknown MOV source '{src_part}'", line_no, filename)
        operand = (MOV_DSTS[dst_str] << 9) | (op << 7) | MOV_SRCS[src_str]

    elif mnemonic == "SET":
        tokens = _split_tokens(rest)
        if len(tokens) < 2:
            raise AssemblyError("SET syntax: SET <dst>, <data>", line_no, filename)
        dst_str = tokens[0].upper()
        if dst_str not in SET_DSTS:
            raise AssemblyError(f"Unknown SET destination '{tokens[0]}'", line_no, filename)
        if "," in rest:
            data_expr = rest.split(",", 1)[1]
        else:
            data_expr = rest.split(None, 1)[1]
        data = _eval_expr(data_expr, symbols, line_no, filename)
        if not (0 <= data <= 31):
            raise AssemblyError(f"SET immediate {data} out of range (0..31)", line_no, filename)
        operand = (SET_DSTS[dst_str] << 9) | data

    elif mnemonic == "IRQ":
        tokens = _split_tokens(rest)
        if not tokens:
            raise AssemblyError("IRQ syntax: IRQ [SET|WAIT|CLEAR|NOWAIT] <idx>", line_no, filename)
        wait_bit = 0
        clr_bit = 0
        idx_tok = tokens[-1]
        for mod in tokens[:-1]:
            up = mod.upper()
            if up == "WAIT":
                wait_bit = 1
            elif up in ("CLEAR", "CLR"):
                clr_bit = 1
            elif up in ("SET", "NOWAIT"):
                pass
            else:
                raise AssemblyError(f"Unknown IRQ modifier '{mod}'", line_no, filename)
        idx = _eval_expr(idx_tok, symbols, line_no, filename)
        if not (0 <= idx <= 7):
            raise AssemblyError(f"IRQ index {idx} out of range (0..7)", line_no, filename)
        operand = (wait_bit << 11) | (clr_bit << 10) | idx

    elif mnemonic == "ALU":
        tokens = _split_tokens(rest)
        if len(tokens) not in (3, 4):
            raise AssemblyError("ALU syntax: ALU <op>, <dst>, <srcA>[, <srcB>]", line_no, filename)
        alu_op_str = tokens[0].upper()
        dst_str = tokens[1].upper()
        srca_str = tokens[2].upper()
        if alu_op_str not in ALU_OPS:
            raise AssemblyError(f"Unknown ALU op '{tokens[0]}'", line_no, filename)
        if dst_str not in ALU_DSTS:
            raise AssemblyError(f"Unknown ALU dst '{tokens[1]}'", line_no, filename)
        if srca_str not in ALU_SRCA:
            raise AssemblyError(f"Unknown ALU srcA '{tokens[2]}'", line_no, filename)
        if len(tokens) == 3:
            if alu_op_str not in ("SHL1", "SHR1"):
                raise AssemblyError(f"ALU op '{alu_op_str}' requires <srcB>", line_no, filename)
            srcb_code = 0
        else:
            srcb_str = tokens[3].upper()
            if srcb_str not in ALU_SRCB:
                raise AssemblyError(f"Unknown ALU srcB '{tokens[3]}'", line_no, filename)
            srcb_code = ALU_SRCB[srcb_str]
        operand = (ALU_OPS[alu_op_str] << 9) | (ALU_DSTS[dst_str] << 6) | (ALU_SRCA[srca_str] << 3) | srcb_code

    elif mnemonic == "TIME":
        tokens = _split_tokens(rest)
        if not tokens:
            raise AssemblyError("TIME syntax: TIME <STAMP | WAIT X | WAIT imm10 | ADD imm10>", line_no, filename)
        sub = tokens[0].upper()
        if sub == "STAMP":
            if len(tokens) != 1:
                raise AssemblyError("TIME STAMP takes no extra operands", line_no, filename)
            mode, imm10 = 0b00, 0
        elif sub == "WAIT":
            if len(tokens) != 2:
                raise AssemblyError("TIME WAIT syntax: TIME WAIT <X | imm10>", line_no, filename)
            if tokens[1].upper() == "X":
                mode, imm10 = 0b01, 0
            else:
                imm10 = _eval_expr(tokens[1], symbols, line_no, filename)
                if not (0 <= imm10 <= 1023):
                    raise AssemblyError(f"TIME WAIT immediate {imm10} out of range (0..1023)", line_no, filename)
                mode = 0b10
        elif sub == "ADD":
            if len(tokens) != 2:
                raise AssemblyError("TIME ADD syntax: TIME ADD <imm10>", line_no, filename)
            imm10 = _eval_expr(tokens[1], symbols, line_no, filename)
            if not (0 <= imm10 <= 1023):
                raise AssemblyError(f"TIME ADD immediate {imm10} out of range (0..1023)", line_no, filename)
            mode = 0b11
        else:
            raise AssemblyError(f"Unknown TIME subcommand '{tokens[0]}'", line_no, filename)
        operand = (mode << 10) | (imm10 & 0x3FF)

    elif mnemonic == "CDR_SYNC":
        tokens = _split_tokens(rest)
        if len(tokens) != 2:
            raise AssemblyError("CDR_SYNC syntax: CDR_SYNC <0|1|ANY> <pin>", line_no, filename)
        edge_tok = tokens[0].upper()
        if edge_tok in ("ANY", "BOTH"):
            pol, any_edge = 0, 1
        else:
            pol = _eval_expr(tokens[0], symbols, line_no, filename)
            if pol not in (0, 1):
                raise AssemblyError(f"CDR_SYNC polarity {pol} must be 0, 1, or ANY", line_no, filename)
            any_edge = 0
        pin = _eval_expr(tokens[1], symbols, line_no, filename)
        if not (0 <= pin <= 31):
            raise AssemblyError(f"CDR_SYNC pin {pin} out of range (0..31)", line_no, filename)
        operand = (pol << 11) | (any_edge << 10) | pin

    elif mnemonic == "INJ_CTRL":
        tokens = _split_tokens(rest)
        if len(tokens) not in (1, 2):
            raise AssemblyError("INJ_CTRL syntax: INJ_CTRL <cmd>[, <arg9>]", line_no, filename)
        cmd_tok = tokens[0].upper()
        cmd = INJ_CMDS[cmd_tok] if cmd_tok in INJ_CMDS else _eval_expr(tokens[0], symbols, line_no, filename)
        if not (0 <= cmd <= 7):
            raise AssemblyError(f"INJ_CTRL cmd {cmd} out of range (0..7)", line_no, filename)
        arg9 = _eval_expr(tokens[1], symbols, line_no, filename) if len(tokens) == 2 else 0
        if not (0 <= arg9 <= 511):
            raise AssemblyError(f"INJ_CTRL arg {arg9} out of range (0..511)", line_no, filename)
        operand = (cmd << 9) | arg9

    elif mnemonic == "TRACE_TRIG":
        tokens = _split_tokens(rest)
        if len(tokens) != 1:
            raise AssemblyError(
                "TRACE_TRIG syntax: TRACE_TRIG <EMIT_MARKER|ARM_LA|TRIGGER_NOW|STOP_LA|0..3>",
                line_no,
                filename,
            )
        cmd_tok = tokens[0].upper()
        cmd = (
            TRACE_TRIG_CMDS[cmd_tok]
            if cmd_tok in TRACE_TRIG_CMDS
            else _eval_expr(tokens[0], symbols, line_no, filename)
        )
        if not (0 <= cmd <= 3):
            raise AssemblyError(f"TRACE_TRIG cmd {cmd} out of range (0..3)", line_no, filename)
        operand = cmd << 10

    word31 = (
        ((trace_mark & 1) << 26)
        | ((fault_arm & 1) << 25)
        | ((brkpt & 1) << 24)
        | ((side & 0x7) << 21)
        | ((delay & 0x1F) << 16)
        | ((opcode & 0xF) << 12)
        | (operand & 0xFFF)
    )
    return compute_odd_parity(word31)


def assemble(source: str, filename: str = "<input>") -> AssembledProgram:
    """Two-pass assembly of .pasm source into a 32-bit ISA v3.1 AssembledProgram."""
    prog_name = Path(filename).stem if filename != "<input>" else "program"
    defines: Dict[str, int] = {}
    labels: Dict[str, int] = {}
    items: List[Tuple[int, int, str, str]] = []  # (line_no, pc, kind, payload)

    pc = 0
    wrap_target = 0
    wrap_end: Optional[int] = None

    # Pass 1: Directives, .define macros, label collection, PC allocation
    for line_no, raw_line in enumerate(source.splitlines(), start=1):
        clean = _strip_comment(raw_line)
        if not clean:
            continue

        while True:
            m_lbl = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:(.*)$", clean)
            if not m_lbl:
                break
            lbl_name = m_lbl.group(1)
            if lbl_name in labels or lbl_name in defines:
                raise AssemblyError(f"Duplicate symbol '{lbl_name}'", line_no, filename)
            labels[lbl_name] = pc
            clean = m_lbl.group(2).strip()
            if not clean:
                break

        if not clean:
            continue

        if clean.startswith("."):
            parts = clean.split(None, 1)
            directive = parts[0].lower()
            arg = parts[1].strip() if len(parts) > 1 else ""

            if directive == ".program":
                if not arg:
                    raise AssemblyError(".program requires a program name", line_no, filename)
                prog_name = arg.split()[0]

            elif directive == ".origin":
                if not arg:
                    raise AssemblyError(".origin requires an address", line_no, filename)
                pc = _eval_expr(arg, {**defines, **labels}, line_no, filename)
                if not (0 <= pc < MAX_PROGRAM_WORDS):
                    raise AssemblyError(f".origin address {pc} out of range (0..511)", line_no, filename)

            elif directive == ".define":
                m_def = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s+(.+)$", arg)
                if not m_def:
                    raise AssemblyError(".define syntax: .define <NAME> <expr>", line_no, filename)
                sym_name, sym_expr = m_def.group(1), m_def.group(2)
                if sym_name in defines or sym_name in labels:
                    raise AssemblyError(f"Duplicate symbol '{sym_name}'", line_no, filename)
                defines[sym_name] = _eval_expr(sym_expr, {**defines, **labels}, line_no, filename)

            elif directive == ".wrap_target":
                wrap_target = pc

            elif directive == ".wrap":
                if pc == 0:
                    raise AssemblyError(".wrap placed before any instruction", line_no, filename)
                wrap_end = pc - 1

            elif directive == ".word":
                if pc >= MAX_PROGRAM_WORDS:
                    raise AssemblyError(
                        f"Program exceeds {MAX_PROGRAM_WORDS}-instruction capacity", line_no, filename
                    )
                items.append((line_no, pc, "WORD", arg))
                pc += 1

            elif directive in (".side_set",):
                pass

            else:
                raise AssemblyError(f"Unknown directive '{directive}'", line_no, filename)
            continue

        if pc >= MAX_PROGRAM_WORDS:
            raise AssemblyError(
                f"Program exceeds {MAX_PROGRAM_WORDS}-instruction capacity (at PC={pc})", line_no, filename
            )
        items.append((line_no, pc, "INSTR", clean))
        pc += 1

    # Pass 2: Expression resolution & 32-bit machine code emission
    symbols = {**defines, **labels}
    addr_map: Dict[int, int] = {}
    source_lines: Dict[int, str] = {}
    raw_word_addrs: set[int] = set()

    for line_no, addr, kind, payload in items:
        if addr in addr_map:
            raise AssemblyError(f"Instruction address collision at PC={addr}", line_no, filename)
        if kind == "WORD":
            word = _eval_expr(payload, symbols, line_no, filename)
            if not (0 <= word < (1 << 32)):
                raise AssemblyError(f".word value 0x{word:X} exceeds 32 bits", line_no, filename)
            raw_word_addrs.add(addr)
        else:
            word = _encode_instruction(payload, symbols, line_no, filename)
        addr_map[addr] = word
        source_lines[addr] = payload

    if wrap_end is None:
        wrap_end = MAX_PROGRAM_WORDS - 1

    return AssembledProgram(
        name=prog_name,
        addr_map=addr_map,
        labels=labels,
        defines=defines,
        wrap_target=wrap_target,
        wrap_end=wrap_end,
        source_lines=source_lines,
        raw_word_addrs=raw_word_addrs,
    )


def assemble_file(path: str | Path) -> AssembledProgram:
    """Assemble a .pasm file from disk."""
    p = Path(path)
    return assemble(p.read_text(encoding="utf-8"), filename=str(p))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Assemble 32-bit ISA v3.1 .pasm microcode")
    parser.add_argument("input", type=Path, help="Input .pasm source file")
    parser.add_argument("-o", "--output", type=Path, default=None, help="Output file path")
    parser.add_argument(
        "--format",
        choices=("hex", "json", "memh"),
        default="hex",
        help="Output format (default: hex)",
    )
    parser.add_argument("--disasm", action="store_true", help="Print annotated disassembly")
    parser.add_argument("--check-bubbles", action="store_true", help="Run static SRAM taken-branch bubble analysis")
    parser.add_argument("--verify-timing", action="store_true", help="Enforce frozen silicon physics & turnaround limits")
    parser.add_argument("--div-int", type=int, default=1, help="Target DIV_INT for --check-bubbles/--verify-timing (default: 1)")
    parser.add_argument("--div-frac", type=int, default=0, help="Target DIV_FRAC (0..255) for --verify-timing")
    parser.add_argument("--clk-mhz", type=float, default=60.0, help="System clock in MHz (default: 60.0)")
    parser.add_argument(
        "--role",
        choices=("tx", "rx", "sync_slave", "i3c_write", "i3c_read", "open_drain"),
        default=None,
        help="Timing role for --verify-timing",
    )
    parser.add_argument("--target-rate-hz", type=float, default=None, help="Target wire bit rate in Hz for --verify-timing")
    parser.add_argument("--bit-clks", type=int, default=None, help="C*_PLSE_BIT_CLKS value for --verify-timing")
    parser.add_argument("--half-bit-en", action="store_true", help="Half-bit line code enabled for --verify-timing")
    args = parser.parse_args(argv)

    try:
        src_text = args.input.read_text(encoding="utf-8")
        prog = assemble(src_text, filename=str(args.input))
        src_meta = parse_timing_annotations(src_text)
    except (OSError, AssemblyError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.disasm:
        print(prog.format_disassembly())

    if args.check_bubbles:
        warnings = prog.analyze_bubbles(div_int=args.div_int)
        if not warnings:
            print(f"[bubble-check] {prog.name}: 0 taken-branch refill bubbles at DIV_INT={args.div_int}.")
        else:
            print(
                f"[bubble-check] {prog.name}: {len(warnings)} taken-branch refill warning(s) at DIV_INT={args.div_int}:",
                file=sys.stderr,
            )
            for w in warnings:
                print(f"  WARN: {w.message}", file=sys.stderr)

    if args.verify_timing:
        trep = verify_timing(
            prog,
            div_int=args.div_int,
            div_frac=args.div_frac,
            clk_mhz=args.clk_mhz,
            role=args.role,
            target_rate_hz=args.target_rate_hz,
            half_bit_en=args.half_bit_en,
            bit_clks=args.bit_clks,
            source_meta=src_meta,
        )
        if not trep.ok:
            print(f"[timing-gate] REJECT {prog.name} (role={trep.role}):", file=sys.stderr)
            for err in trep.errors:
                print(f"  ERROR: {err}", file=sys.stderr)
            return 2
        rate_str = f"{trep.target_rate_hz/1e6:.3f} MHz" if trep.target_rate_hz is not None else "n/a"
        cap_str = f"{trep.max_allowed_hz/1e6:.3f} MHz" if trep.max_allowed_hz is not None else "n/a"
        print(
            f"[timing-gate] PASS {prog.name} (role={trep.role}, rate={rate_str}, "
            f"limit={cap_str}, bubbles={trep.bubble_count})"
        )

    if args.format == "json":
        rendered = json.dumps(prog.to_dict(), indent=2) + "\n"
    elif args.format == "memh":
        rendered = "\n".join(f"{w:08X}" for w in prog.to_image()) + "\n"
    else:
        rendered = "\n".join(f"{w:08X}" for w in prog.to_contiguous_words()) + "\n"

    if args.output is not None:
        args.output.write_text(rendered, encoding="utf-8")
    elif not args.disasm and not args.check_bubbles and not args.verify_timing:
        sys.stdout.write(rendered)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
