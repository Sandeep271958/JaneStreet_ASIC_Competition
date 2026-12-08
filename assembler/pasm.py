#!/usr/bin/env python3
"""
Two-Pass Assembler for the U-PLSE Protocol Emulator ASIC (18-bit ISA v2.0).

Instruction Word Format (18 bits):
  [17:15] SIDE-SET (3 bits): bit 17 = SS_PIN_A, bit 16 = SS_PIN_B, bit 15 = SS_OE
  [14:11] DELAY    (4 bits): 0..15 additional cycles after instruction execution
  [10:8]  OPCODE   (3 bits): 0=JMP, 1=WAIT, 2=IN, 3=OUT, 4=PUSH/PULL, 5=MOV, 6=SET, 7=IRQ
  [7:0]   OPERAND  (8 bits): opcode-specific encoding

Supports:
  - Labels, integer/hex/binary/char expressions, .define macros
  - Directives: .program, .origin, .wrap_target, .wrap, .define, .word
  - Inline [delay] and SIDE <val> modifiers in any order after the instruction
  - Disassembly and JSON/HEX output formats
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


MAX_PROGRAM_WORDS = 32

OPCODES = {
    "JMP": 0b000,
    "WAIT": 0b001,
    "IN": 0b010,
    "OUT": 0b011,
    "PUSH": 0b100,
    "PULL": 0b100,
    "MOV": 0b101,
    "NOP": 0b101,
    "SET": 0b110,
    "IRQ": 0b111,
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
    "GPIO": 0b00,
    "PIN": 0b01,
    "IRQ": 0b10,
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
    "PINS": 0b000,
    "X": 0b001,
    "Y": 0b010,
    "NULL": 0b011,
    "STATUS": 0b100,
    "ISR": 0b101,
    "OSR": 0b110,
    "CRC": 0b111,
}

SET_DSTS = {
    "PINS": 0b000,
    "X": 0b001,
    "Y": 0b010,
    "PINDIRS": 0b100,
    "PLSE": 0b111,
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

    def to_image(self, size: int = MAX_PROGRAM_WORDS) -> List[int]:
        """Return a fixed-size instruction memory image (0-padded)."""
        image = [0] * size
        for addr, word in self.addr_map.items():
            if 0 <= addr < size:
                image[addr] = word
        return image

    def to_contiguous_words(self) -> List[int]:
        """Return instructions ordered from lowest to highest used address."""
        if not self.addr_map:
            return []
        min_addr = min(self.addr_map)
        max_addr = max(self.addr_map)
        return [self.addr_map.get(a, 0) for a in range(min_addr, max_addr + 1)]

    def to_dict(self) -> dict:
        """Serialize program metadata and machine code words."""
        return {
            "name": self.name,
            "wrap_target": self.wrap_target,
            "wrap_end": self.wrap_end,
            "labels": self.labels,
            "defines": self.defines,
            "addr_map": {str(k): v for k, v in sorted(self.addr_map.items())},
            "words": [self.addr_map[k] for k in sorted(self.addr_map)],
        }

    def format_disassembly(self) -> str:
        """Return an annotated disassembly listing."""
        lines = [
            f"Program: {self.name} (wrap_target={self.wrap_target}, wrap_end={self.wrap_end})",
            "PC |  HEX  | SIDE | DLY |  OP |  OPERAND | SOURCE",
            "---+-------+------+-----+-----+----------+----------------------------------------",
        ]
        inv_labels: Dict[int, List[str]] = {}
        for lbl, addr in self.labels.items():
            inv_labels.setdefault(addr, []).append(lbl)

        for addr in sorted(self.addr_map):
            word = self.addr_map[addr]
            side = (word >> 15) & 0x7
            dly = (word >> 11) & 0xF
            op = (word >> 8) & 0x7
            opnd = word & 0xFF
            lbl_prefix = f"{','.join(inv_labels[addr])}: " if addr in inv_labels else ""
            src = self.source_lines.get(addr, "")
            lines.append(
                f"{addr:2d} | {word:05X} |  {side:03b} | {dly:2d}  | {op:03b} | {opnd:08b} | {lbl_prefix}{src}"
            )
        return "\n".join(lines)


def _strip_comment(line: str) -> str:
    """Remove ';' and '//' comments from a source line."""
    # Find earliest unquoted comment marker
    for marker in (";", "//"):
        idx = line.find(marker)
        if idx != -1:
            line = line[:idx]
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
            # Case-insensitive fallback for symbols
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
) -> Tuple[str, int, int]:
    """Extract optional SIDE <expr> and [delay] modifiers from an instruction line."""
    side = 0
    delay = 0

    # Extract [delay]
    delay_matches = list(re.finditer(r"\[([^\[\]]+)\]", text))
    if len(delay_matches) > 1:
        raise AssemblyError("Multiple delay modifiers '[...]' on a single instruction", line_no, filename)
    if delay_matches:
        m = delay_matches[0]
        delay = _eval_expr(m.group(1), symbols, line_no, filename)
        if not (0 <= delay <= 15):
            raise AssemblyError(f"Delay {delay} out of range (must be 0..15)", line_no, filename)
        text = (text[: m.start()] + " " + text[m.end() :]).strip()

    # Extract SIDE <expr> (case-insensitive keyword as separate token; [delay] already stripped)
    side_matches = list(re.finditer(r"\bSIDE\b\s+(.+)$", text, re.IGNORECASE))
    if len(side_matches) > 1:
        raise AssemblyError("Multiple SIDE modifiers on a single instruction", line_no, filename)
    if side_matches:
        m = side_matches[0]
        side = _eval_expr(m.group(1), symbols, line_no, filename)
        if not (0 <= side <= 7):
            raise AssemblyError(f"Side-set value {side} out of range (must be 0..7)", line_no, filename)
        text = (text[: m.start()] + " " + text[m.end() :]).strip()

    return text.strip(), side, delay


def _split_tokens(operand_str: str) -> List[str]:
    """Split instruction operands by commas or whitespace cleanly."""
    if not operand_str.strip():
        return []
    return [tok for tok in re.split(r"[\s,]+", operand_str.strip()) if tok]


def _encode_shift_count(count: int, line_no: int, filename: str) -> int:
    """Encode IN/OUT shift bit count: 1..31 encode directly, 32 encodes as 0."""
    if count == 32:
        return 0
    if 1 <= count <= 31:
        return count
    raise AssemblyError(f"Shift bit count {count} out of range (must be 1..32)", line_no, filename)


def _encode_instruction(
    instr_text: str, symbols: Dict[str, int], line_no: int, filename: str
) -> int:
    """Encode a single instruction string into an 18-bit integer word."""
    core_text, side, delay = _extract_modifiers(instr_text, symbols, line_no, filename)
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
        # Encoded as MOV Y, Y
        operand = (MOV_DSTS["Y"] << 5) | (0b00 << 3) | MOV_SRCS["Y"]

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
            raise AssemblyError(f"JMP target {addr} out of range (0..31)", line_no, filename)
        operand = (JMP_CONDS[cond_str] << 5) | addr

    elif mnemonic == "WAIT":
        tokens = _split_tokens(rest)
        if len(tokens) != 3:
            raise AssemblyError("WAIT syntax: WAIT <pol> <GPIO|PIN|IRQ> <idx>", line_no, filename)
        pol = _eval_expr(tokens[0], symbols, line_no, filename)
        if pol not in (0, 1):
            raise AssemblyError(f"WAIT polarity {pol} must be 0 or 1", line_no, filename)
        src_str = tokens[1].upper()
        if src_str not in WAIT_SRCS:
            raise AssemblyError(f"Unknown WAIT source '{tokens[1]}'", line_no, filename)
        idx = _eval_expr(tokens[2], symbols, line_no, filename)
        if not (0 <= idx <= 31):
            raise AssemblyError(f"WAIT index {idx} out of range (0..31)", line_no, filename)
        operand = (pol << 7) | (WAIT_SRCS[src_str] << 5) | idx

    elif mnemonic == "IN":
        tokens = _split_tokens(rest)
        if len(tokens) != 2:
            raise AssemblyError("IN syntax: IN <src>, <count>", line_no, filename)
        src_str = tokens[0].upper()
        if src_str not in IN_SRCS:
            raise AssemblyError(f"Unknown IN source '{tokens[0]}'", line_no, filename)
        count = _eval_expr(tokens[1], symbols, line_no, filename)
        operand = (IN_SRCS[src_str] << 5) | _encode_shift_count(count, line_no, filename)

    elif mnemonic == "OUT":
        tokens = _split_tokens(rest)
        if len(tokens) != 2:
            raise AssemblyError("OUT syntax: OUT <dst>, <count>", line_no, filename)
        dst_str = tokens[0].upper()
        if dst_str not in OUT_DSTS:
            raise AssemblyError(f"Unknown OUT destination '{tokens[0]}'", line_no, filename)
        count = _eval_expr(tokens[1], symbols, line_no, filename)
        operand = (OUT_DSTS[dst_str] << 5) | _encode_shift_count(count, line_no, filename)

    elif mnemonic in ("PUSH", "PULL"):
        direction = 0 if mnemonic == "PUSH" else 1
        cond_bit = 0
        # Default blocking behavior is BLOCK (0); NOBLOCK sets bit 5 = 1
        noblock = 0
        seen_blk = False
        for tok in _split_tokens(rest):
            up = tok.upper()
            if (mnemonic == "PUSH" and up == "IFFULL") or (mnemonic == "PULL" and up == "IFEMPTY"):
                cond_bit = 1
            elif up == "BLOCK":
                if seen_blk:
                    raise AssemblyError(f"Conflicting/duplicate blocking flag '{tok}'", line_no, filename)
                noblock = 0
                seen_blk = True
            elif up == "NOBLOCK":
                if seen_blk:
                    raise AssemblyError(f"Conflicting/duplicate blocking flag '{tok}'", line_no, filename)
                noblock = 1
                seen_blk = True
            else:
                raise AssemblyError(f"Invalid {mnemonic} modifier '{tok}'", line_no, filename)
        operand = (direction << 7) | (cond_bit << 6) | (noblock << 5)

    elif mnemonic == "MOV":
        # Support MOV dst, src | MOV dst, ~src | MOV dst, ::src
        if "," not in rest:
            raise AssemblyError("MOV syntax: MOV <dst>, [~|::]<src>", line_no, filename)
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
        else:
            # Also support trailing keyword INV / REV for convenience
            sub = src_clean.split()
            if len(sub) == 2 and sub[1].upper() in ("INV", "INVERT"):
                op = 0b01
                src_clean = sub[0]
            elif len(sub) == 2 and sub[1].upper() in ("REV", "REVERSE"):
                op = 0b10
                src_clean = sub[0]

        src_str = src_clean.upper()
        if src_str not in MOV_SRCS:
            raise AssemblyError(f"Unknown MOV source '{src_part}'", line_no, filename)
        operand = (MOV_DSTS[dst_str] << 5) | (op << 3) | MOV_SRCS[src_str]

    elif mnemonic == "SET":
        tokens = _split_tokens(rest)
        if len(tokens) < 2:
            raise AssemblyError("SET syntax: SET <dst>, <data>", line_no, filename)
        dst_str = tokens[0].upper()
        if dst_str not in SET_DSTS:
            raise AssemblyError(f"Unknown SET destination '{tokens[0]}'", line_no, filename)
        # Rejoin expression after first comma or token so arithmetic expressions work
        if "," in rest:
            data_expr = rest.split(",", 1)[1]
        else:
            data_expr = rest.split(None, 1)[1]
        data = _eval_expr(data_expr, symbols, line_no, filename)
        if not (0 <= data <= 31):
            raise AssemblyError(f"SET immediate {data} out of range (0..31)", line_no, filename)
        operand = (SET_DSTS[dst_str] << 5) | data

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
        if not (0 <= idx <= 31):
            raise AssemblyError(f"IRQ index {idx} out of range (0..31)", line_no, filename)
        operand = (wait_bit << 7) | (clr_bit << 6) | idx

    word = ((side & 0x7) << 15) | ((delay & 0xF) << 11) | ((opcode & 0x7) << 8) | (operand & 0xFF)
    return word


def assemble(source: str, filename: str = "<input>") -> AssembledProgram:
    """Two-pass assembly of .pasm source into an AssembledProgram."""
    prog_name = Path(filename).stem if filename != "<input>" else "program"
    defines: Dict[str, int] = {}
    labels: Dict[str, int] = {}
    items: List[Tuple[int, int, str, str]] = []  # (line_no, pc, kind, payload)

    pc = 0
    wrap_target = 0
    wrap_end: Optional[int] = None

    # ------------------------------------------------------------------
    # Pass 1: Directives, .define macros, label collection, PC allocation
    # ------------------------------------------------------------------
    for line_no, raw_line in enumerate(source.splitlines(), start=1):
        clean = _strip_comment(raw_line)
        if not clean:
            continue

        # Handle one or more labels on a line (e.g., "loop: OUT PINS, 1")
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

        # Handle directives starting with '.'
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
                    raise AssemblyError(f".origin address {pc} out of range (0..31)", line_no, filename)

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
                # Optional informational directive; side-set is always 3-bit [17:15] in ISA v2.0
                pass

            else:
                raise AssemblyError(f"Unknown directive '{directive}'", line_no, filename)
            continue

        # Regular instruction
        if pc >= MAX_PROGRAM_WORDS:
            raise AssemblyError(
                f"Program exceeds {MAX_PROGRAM_WORDS}-instruction capacity (at PC={pc})", line_no, filename
            )
        items.append((line_no, pc, "INSTR", clean))
        pc += 1

    # ------------------------------------------------------------------
    # Pass 2: Expression resolution & 18-bit machine code emission
    # ------------------------------------------------------------------
    symbols = {**defines, **labels}
    addr_map: Dict[int, int] = {}
    source_lines: Dict[int, str] = {}

    for line_no, addr, kind, payload in items:
        if addr in addr_map:
            raise AssemblyError(f"Instruction address collision at PC={addr}", line_no, filename)
        if kind == "WORD":
            word = _eval_expr(payload, symbols, line_no, filename)
            if not (0 <= word < (1 << 18)):
                raise AssemblyError(f".word value 0x{word:X} exceeds 18 bits", line_no, filename)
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
    )


def assemble_file(path: str | Path) -> AssembledProgram:
    """Assemble a .pasm file from disk."""
    p = Path(path)
    return assemble(p.read_text(encoding="utf-8"), filename=str(p))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Assemble 18-bit ISA v2.0 .pasm microcode")
    parser.add_argument("input", type=Path, help="Input .pasm source file")
    parser.add_argument("-o", "--output", type=Path, default=None, help="Output file path")
    parser.add_argument(
        "--format",
        choices=("hex", "json", "memh"),
        default="hex",
        help="Output format (default: hex)",
    )
    parser.add_argument("--disasm", action="store_true", help="Print annotated disassembly")
    args = parser.parse_args(argv)

    try:
        prog = assemble_file(args.input)
    except (OSError, AssemblyError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.disasm:
        print(prog.format_disassembly())

    if args.format == "json":
        rendered = json.dumps(prog.to_dict(), indent=2) + "\n"
    elif args.format == "memh":
        rendered = "\n".join(f"{w:05X}" for w in prog.to_image()) + "\n"
    else:
        rendered = "\n".join(f"{w:05X}" for w in prog.to_contiguous_words()) + "\n"

    if args.output is not None:
        args.output.write_text(rendered, encoding="utf-8")
    elif not args.disasm:
        sys.stdout.write(rendered)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
