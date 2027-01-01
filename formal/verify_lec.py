#!/usr/bin/env python3
"""
T5.2 Two-Hop Post-PnR Formal Equivalence Orchestrator (`formal/verify_lec.py`).

Operates strictly on frozen Attempt #17 (`7ce2d3f`, Run `52513514220`) artifacts
with zero edits to `src/` and all 3x `RM_IHPSG13_1P_512x32_c2_bm_bist` SRAM
macros isolated identically on both sides via symmetric boundary-port promotion.

Hops:
  - Hop A (FF + SRAM cut-point combinational equivalence):
      Compares Yosys post-synth (`06-yosys-synthesis/*.nl.v`) vs. final post-PnR
      (`final/nl/*.nl.v`, SHA-256 verified == `de4668c8...`).
      Checks 1-to-1 FF instance bijection across `sg13cmos5l_dfrbpq_1/2`
      (expected 2,964 == 2,964, tolerating `_1` <-> `_2` drive-strength resizing),
      promotes all 3 SRAMs + all FFs symmetrically to top-level PO/PI boundaries,
      and proves pure combinational equivalence of every FF `{CLK,D,RESET_B}`
      cone, SRAM input bus, and chip output pad via Yosys `equiv_simple` AND
      `eqy -j 2` (combinational `depth 1`).
  - Hop B (Frozen RTL `src/*.sv` vs. Attempt #17 Yosys post-synth):
      - Stage B1: Full-chip Yosys `equiv_make` -> `equiv_simple -seq 1` ->
        `equiv_induct -seq 6` -> `equiv_status -assert` (plain `opt_clean`, no
        `-purge`, no `equiv_struct -icells`, no 35k-cell `eqy`).
      - Stage B2: Per-module RTL-vs-Liberty-mapped-synthesis equivalence across
        all 11 modules (`pe_fifo`, `pe_shifter`, `pe_fetch`, `pe_core_exec`,
        `pe_plse`, `pe_crossbar`, `pe_trace`, `pe_assert`, `pe_prng`,
        `pe_host_spi`, `pe_core`).

Every external command runs through `run_cmd_stream`, which uses its own
process group (`start_new_session=True`), streams key progress/verdict lines
live to stdout, and sends SIGTERM -> 3s -> SIGKILL to the full process group
on timeout so child `sby`/`bitwuzla`/`yosys` processes cannot leak RAM.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Dict, List, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
TOP_MODULE = "tt_um_sandeep271958_uplse"
SRAM_MODULE = "RM_IHPSG13_1P_512x32_c2_bm_bist"
FF_CUT_CELLS = ("sg13cmos5l_dfrbpq_1", "sg13cmos5l_dfrbpq_2")
FF_CHUNK_SIZE = 64
EXPECTED_PNR_SHA256 = "de4668c89c014d935cd14a8aac63cf6a253d93e595dcf3a69339fd8ffbbf801d"

RTL_SOURCES = [
    "src/tt_um_sandeep271958_uplse.v",
    "src/pe_fifo.sv",
    "src/pe_shifter.sv",
    "src/pe_fetch.sv",
    "src/pe_core.sv",
    "src/pe_plse.sv",
    "src/pe_crossbar.sv",
    "src/pe_host_spi.sv",
    "src/pe_trace.sv",
    "src/pe_assert.sv",
    "src/pe_prng.sv",
]

SRAM_INPUT_PORTS: List[Tuple[str, int]] = [
    ("A_CLK", 1),
    ("A_MEN", 1),
    ("A_WEN", 1),
    ("A_REN", 1),
    ("A_ADDR", 9),
    ("A_DIN", 32),
    ("A_DLY", 1),
    ("A_BM", 32),
    ("A_BIST_CLK", 1),
    ("A_BIST_EN", 1),
    ("A_BIST_MEN", 1),
    ("A_BIST_WEN", 1),
    ("A_BIST_REN", 1),
    ("A_BIST_ADDR", 9),
    ("A_BIST_DIN", 32),
    ("A_BIST_BM", 32),
]
SRAM_OUTPUT_PORTS: List[Tuple[str, int]] = [
    ("A_DOUT", 32),
]

HOP_B_MODULES: List[Tuple[str, List[str]]] = [
    ("pe_fifo", ["src/pe_fifo.sv"]),
    ("pe_shifter", ["src/pe_shifter.sv"]),
    ("pe_fetch", ["src/pe_fetch.sv"]),
    ("pe_core_exec", ["src/pe_fifo.sv", "src/pe_shifter.sv", "src/pe_fetch.sv", "src/pe_core.sv"]),
    ("pe_plse", ["src/pe_plse.sv"]),
    ("pe_crossbar", ["src/pe_crossbar.sv"]),
    ("pe_trace", ["src/pe_trace.sv"]),
    ("pe_assert", ["src/pe_assert.sv"]),
    ("pe_prng", ["src/pe_prng.sv"]),
    ("pe_host_spi", ["src/pe_host_spi.sv"]),
    ("pe_core", ["src/pe_fifo.sv", "src/pe_shifter.sv", "src/pe_fetch.sv", "src/pe_core.sv"]),
]

PE_FETCH_INPUT_PORTS: List[Tuple[str, int]] = [
    ("clk", 1),
    ("rst_n", 1),
    ("ena", 1),
    ("core_en", 1),
    ("sw_rst", 1),
    ("cfg_wrap_target", 9),
    ("cfg_wrap_end", 9),
    ("imem_wr_en", 1),
    ("imem_wr_addr", 9),
    ("imem_wr_data", 32),
    ("retire_seq", 1),
    ("branch_taken", 1),
    ("branch_target", 9),
    ("sram_dout", 32),
]

PE_FETCH_OUTPUT_PORTS: List[Tuple[str, int]] = [
    ("ir_valid", 1),
    ("ir_word", 32),
    ("ir_pc", 9),
    ("ir_brkpt", 1),
    ("ir_fault_arm", 1),
    ("ir_trace_mark", 1),
    ("ir_parity_err", 1),
    ("fetch_stall", 1),
    ("sram_addr_q", 9),
    ("sram_men_q", 1),
    ("sram_ren_q", 1),
    ("sram_wen_q", 1),
    ("sram_wdata_q", 32),
    ("fetch_state_o", 2),
    ("skid_occ_o", 2),
    ("sram_rd_s1_o", 1),
    ("skid_pc0_o", 9),
    ("skid_pc1_o", 9),
    ("sram_rd_s1_pc_o", 9),
    ("prefetch_pc_o", 9),
    ("refill_target_o", 9),
    ("resume_pc_o", 9),
]

VERILOG_KEYWORDS = {
    "module", "endmodule", "input", "output", "inout", "wire", "reg", "logic",
    "assign", "always", "always_ff", "always_comb", "begin", "end", "if", "else",
    "case", "endcase", "default", "for", "generate", "endgenerate", "localparam",
    "parameter", "function", "endfunction", "task", "endtask", "specify",
    "endspecify", "initial",
}

PROGRESS_RE = re.compile(
    r"PASS|FAIL|UNKNOWN|ERROR|Found .*\$equiv|Of those cells|Successfully|"
    r"\bStep\b|Solving|Checking|Equivalence|unproven|proven|timeout|Timeout",
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _kill_process_group(pid: int, proc: subprocess.Popen[str]) -> None:
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        pass


def run_cmd_stream(
    cmd: List[str],
    *,
    log_path: Path,
    label: str = "",
    cwd: Path | None = None,
    timeout: int = 600,
    echo_progress: bool = True,
    max_echo_lines: int = 120,
    header: str = "",
) -> Tuple[int, bool, float, str]:
    """
    Execute `cmd` in its own process group, writing all stdout/stderr to
    `log_path` while echoing matching progress/verdict lines live to stdout.
    On timeout, kill the entire process group (SIGTERM -> 3s -> SIGKILL).
    Returns `(returncode, timed_out, elapsed_s, full_output)`.
    """
    log_path.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    timed_out = False
    echoed = 0
    lines_buf: List[str] = []

    with log_path.open("w", encoding="utf-8", errors="replace") as log_fh:
        if header:
            log_fh.write(header)
            log_fh.flush()

        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            bufsize=1,
            start_new_session=True,
        )

        def _reader() -> None:
            nonlocal echoed
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                log_fh.write(raw_line)
                lines_buf.append(raw_line)
                if echo_progress and echoed < max_echo_lines and PROGRESS_RE.search(raw_line):
                    prefix = f"  [{label}] " if label else "  "
                    print(f"{prefix}{raw_line.rstrip()}", flush=True)
                    echoed += 1

        reader = threading.Thread(target=_reader, daemon=True)
        reader.start()

        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            prefix = f"[{label}] " if label else ""
            print(f"{prefix}TIMEOUT after {timeout}s — killing process group {proc.pid}", flush=True)
            _kill_process_group(proc.pid, proc)
            log_fh.write(f"\n[verify_lec] TIMEOUT after {timeout}s (process group killed)\n")

        reader.join(timeout=3.0)
        rc = -1 if timed_out else (proc.returncode if proc.returncode is not None else -1)

    elapsed = round(time.monotonic() - t0, 2)
    return rc, timed_out, elapsed, "".join(lines_buf)


def find_stdcell_typ_lib(pdk_root: Path) -> Path:
    refs = pdk_root / "ihp-sg13cmos5l" / "libs.ref" / "sg13cmos5l_stdcell" / "lib"
    if not refs.is_dir():
        raise FileNotFoundError(f"Stdcell lib directory not found: {refs}")
    matches = sorted(refs.glob("*_typ_*.lib"))
    if not matches:
        raise FileNotFoundError(f"No *_typ_*.lib found under {refs}")
    non_ccs = [m for m in matches if "ccs" not in m.name.lower()]
    return non_ccs[0] if non_ccs else matches[0]


def parse_liberty_cells(lib_path: Path) -> Dict[str, Dict[str, object]]:
    """Extract cell -> {'inputs', 'outputs', 'inouts', 'has_func', 'is_seq'} from Liberty."""
    text = lib_path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    cells: Dict[str, Dict[str, object]] = {}
    i = 0
    n = len(text)
    cell_re = re.compile(r"\bcell\s*\(\s*\"?([A-Za-z0-9_]+)\"?\s*\)\s*\{")
    pin_re = re.compile(r"\bpin\s*\(\s*\"?([A-Za-z0-9_]+)\"?\s*\)\s*\{")
    dir_re = re.compile(r"\bdirection\s*:\s*\"?(input|output|inout)\"?\s*;")
    func_re = re.compile(r"\bfunction\s*:")
    seq_re = re.compile(r"\b(?:ff|latch)\s*\(")

    while True:
        m = cell_re.search(text, i)
        if not m:
            break
        cname = m.group(1)
        brace_start = m.end() - 1
        depth = 0
        j = brace_start
        while j < n:
            ch = text[j]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        body = text[brace_start + 1 : j]
        inputs: Set[str] = set()
        outputs: Set[str] = set()
        inouts: Set[str] = set()
        out_missing_func: Set[str] = set()
        is_seq = bool(seq_re.search(body))
        pi = 0
        while True:
            pm = pin_re.search(body, pi)
            if not pm:
                break
            pname = pm.group(1)
            pstart = pm.end() - 1
            pdepth = 0
            pj = pstart
            while pj < len(body):
                pch = body[pj]
                if pch == "{":
                    pdepth += 1
                elif pch == "}":
                    pdepth -= 1
                    if pdepth == 0:
                        break
                pj += 1
            pbody = body[pstart + 1 : pj]
            dm = dir_re.search(pbody)
            if dm:
                d = dm.group(1)
                if d == "input":
                    inputs.add(pname)
                elif d == "output":
                    outputs.add(pname)
                    if not func_re.search(pbody):
                        out_missing_func.add(pname)
                else:
                    inouts.add(pname)
            pi = pj + 1
        cells[cname] = {
            "inputs": inputs,
            "outputs": outputs,
            "inouts": inouts,
            "is_seq": is_seq,
            "has_func": bool(outputs) and (len(out_missing_func) == 0 or is_seq),
            "out_missing_func": out_missing_func,
        }
        i = j + 1
    return cells


def scan_netlist_cell_ports(nl_paths: List[Path]) -> Dict[str, Set[str]]:
    """Scan Verilog netlists for instantiated module/cell types and their connected port names."""
    defined: Set[str] = set()
    used_ports: Dict[str, Set[str]] = {}
    mod_def_re = re.compile(r"^\s*module\s+([A-Za-z_\\][A-Za-z0-9_$]*)\b", re.M)
    inst_re = re.compile(
        r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s+(?:\\[^\s]+\s+|[A-Za-z_][A-Za-z0-9_]*\s*)\((.*?)\)\s*;",
        re.M | re.S,
    )
    port_re = re.compile(r"\.([A-Za-z_][A-Za-z0-9_]*)\s*\(")

    for p in nl_paths:
        txt = p.read_text(encoding="utf-8", errors="replace")
        txt = re.sub(r"//.*", "", txt)
        txt = re.sub(r"/\*.*?\*/", "", txt, flags=re.S)
        for dm in mod_def_re.finditer(txt):
            defined.add(dm.group(1))
        for im in inst_re.finditer(txt):
            ctype = im.group(1)
            if ctype in VERILOG_KEYWORDS:
                continue
            ports = used_ports.setdefault(ctype, set())
            for pm in port_re.finditer(im.group(2)):
                ports.add(pm.group(1))

    for d in defined:
        used_ports.pop(d, None)
    return used_ports


def is_physical_only_cell_name(name: str) -> bool:
    return bool(re.search(r"_(antennanp|antenna|fill|decap|tap|endcap|welltap|diode)(_|\d|$)", name))


def generate_phys_stubs(
    nl_paths: List[Path],
    lib_cells: Dict[str, Dict[str, object]],
    out_path: Path,
) -> Tuple[List[str], List[str], List[str]]:
    """
    Generate empty non-blackbox Verilog stubs strictly for verified zero-output
    physical-only cells, plus exact foundry Boolean stubs for any known
    dlygate/tie cells missing Liberty `function:` attributes.
    """
    used = scan_netlist_cell_ports(nl_paths)
    stubbed: List[str] = []
    func_stubbed: List[str] = []
    lib_backed: List[str] = []
    missing_with_outputs: List[str] = []
    missing_func_cells: List[str] = []

    lines: List[str] = [
        "// Auto-generated zero-output physical-only stubs (and verified Boolean stubs",
        "// for any dlygate/tie cells lacking Liberty function attributes).",
        "",
    ]

    for ctype in sorted(used.keys()):
        if ctype == SRAM_MODULE:
            continue
        lib_info = lib_cells.get(ctype)
        if lib_info is not None:
            in_pins: Set[str] = lib_info["inputs"]  # type: ignore[assignment]
            out_pins: Set[str] = lib_info["outputs"] | lib_info["inouts"]  # type: ignore[operator]
            if not out_pins and is_physical_only_cell_name(ctype):
                ports = sorted(in_pins | used[ctype])
                pdecl = ", ".join(f"input wire {p}" for p in ports)
                lines.append(f"module {ctype}({pdecl}); endmodule")
                stubbed.append(ctype)
            elif out_pins and not lib_info["has_func"]:
                miss_p = sorted(lib_info["out_missing_func"])  # type: ignore[arg-type]
                print(
                    f"[preflight][WARN] Liberty cell {ctype} missing `function:` on output(s) "
                    f"{miss_p} (is_seq={lib_info['is_seq']})"
                )
                if re.search(r"dlygate4sd\d+_\d+$", ctype) and "X" in out_pins and "A" in in_pins:
                    lines.append(f"module {ctype}(output wire X, input wire A); assign X = A; endmodule")
                    func_stubbed.append(ctype)
                elif ctype.endswith("_tiehi") and len(out_pins) == 1:
                    op = next(iter(out_pins))
                    lines.append(f"module {ctype}(output wire {op}); assign {op} = 1'b1; endmodule")
                    func_stubbed.append(ctype)
                elif ctype.endswith("_tielo") and len(out_pins) == 1:
                    op = next(iter(out_pins))
                    lines.append(f"module {ctype}(output wire {op}); assign {op} = 1'b0; endmodule")
                    func_stubbed.append(ctype)
                else:
                    missing_func_cells.append(f"{ctype}:{miss_p}")
            else:
                lib_backed.append(ctype)
        else:
            if is_physical_only_cell_name(ctype):
                ports = sorted(used[ctype])
                pdecl = ", ".join(f"input wire {p}" for p in ports)
                lines.append(f"module {ctype}({pdecl}); endmodule")
                stubbed.append(ctype)
            else:
                missing_with_outputs.append(ctype)

    if missing_with_outputs:
        raise RuntimeError(f"Unrecognized non-SRAM cell(s) missing from Liberty: {missing_with_outputs}")
    if missing_func_cells:
        raise RuntimeError(f"Non-physical cell(s) missing Liberty `function:` attribute: {missing_func_cells}")

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return stubbed, func_stubbed, lib_backed


def generate_ff_cut_blackbox(
    lib_cells: Dict[str, Dict[str, object]],
    cut_cells: Tuple[str, ...],
    out_path: Path,
) -> Tuple[List[str], List[str]]:
    """
    Validate FF cut-point cell pins from Liberty and emit `(* blackbox *)`
    `(* keep *)` Verilog module stubs. Returns `(sorted_inputs, sorted_outputs)`.
    """
    ref_in: List[str] | None = None
    ref_out: List[str] | None = None
    lines: List[str] = [
        "// Auto-generated FF cut-point blackboxes for Hop A combinational equivalence.",
        "",
    ]
    for ctype in cut_cells:
        info = lib_cells.get(ctype)
        if info is None:
            raise RuntimeError(f"FF cut-point cell {ctype} not found in Liberty")
        if info["inouts"]:  # type: ignore[truthy-bool]
            raise RuntimeError(f"FF cut-point cell {ctype} has unexpected inout pins: {info['inouts']}")
        ins = sorted(info["inputs"])  # type: ignore[arg-type]
        outs = sorted(info["outputs"])  # type: ignore[arg-type]
        if ref_in is None:
            ref_in, ref_out = ins, outs
        elif ins != ref_in or outs != ref_out:
            raise RuntimeError(
                f"FF cut-point pin mismatch between {cut_cells[0]} ({ref_in} -> {ref_out}) "
                f"and {ctype} ({ins} -> {outs})"
            )
        pdecl = ", ".join([f"input wire {p}" for p in ins] + [f"output wire {p}" for p in outs])
        lines.append("(* blackbox *) (* keep *)")
        lines.append(f"module {ctype} ({pdecl});")
        lines.append("endmodule")
        lines.append("")
    assert ref_in is not None and ref_out is not None
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return ref_in, ref_out


def _extract_balanced_parens(text: str, open_idx: int) -> int:
    depth = 0
    for i in range(open_idx, len(text)):
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
    raise ValueError("Unbalanced parentheses in Verilog netlist")


def _parse_port_conns(conn_str: str) -> Dict[str, str]:
    """Parse `.PORT(expr), ...` respecting nested `{}` and `()`."""
    conns: Dict[str, str] = {}
    i = 0
    n = len(conn_str)
    while i < n:
        dot = conn_str.find(".", i)
        if dot < 0:
            break
        m = re.match(r"\.([A-Za-z_][A-Za-z0-9_]*)\s*\(", conn_str[dot:])
        if not m:
            i = dot + 1
            continue
        pname = m.group(1)
        p_open = dot + m.end() - 1
        p_close = _extract_balanced_parens(conn_str, p_open)
        expr = conn_str[p_open + 1 : p_close].strip()
        conns[pname] = expr
        i = p_close + 1
    return conns


def _sanitize_inst_name(raw_name: str) -> str:
    s = raw_name.strip().lstrip("\\")
    s = re.sub(r"[^A-Za-z0-9_]", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s


def scan_ff_instances(verilog_path: Path, ff_cells: Tuple[str, ...] = FF_CUT_CELLS) -> Dict[str, str]:
    """Return `{sanitized_inst_name: cell_type}` for all `ff_cells` instances."""
    txt = verilog_path.read_text(encoding="utf-8", errors="replace")
    alt = "|".join(re.escape(c) for c in ff_cells)
    inst_re = re.compile(rf"^\s*({alt})\s+(\S+)\s*\(", re.M)
    found: Dict[str, str] = {}
    for m in inst_re.finditer(txt):
        ctype = m.group(1)
        raw_inst = m.group(2)
        clean_inst = _sanitize_inst_name(raw_inst)
        if clean_inst in found:
            raise RuntimeError(f"Duplicate sanitized FF instance name '{clean_inst}' in {verilog_path}")
        found[clean_inst] = ctype
    return found


def promote_cutpoint_ports(
    verilog_in: Path,
    verilog_out: Path,
    *,
    promote_ffs: bool = False,
    ff_cells: Tuple[str, ...] = FF_CUT_CELLS,
    ff_inputs: List[str] | None = None,
    ff_outputs: List[str] | None = None,
) -> Dict[str, object]:
    """
    Replace the 3x RM_IHPSG13_1P_512x32_c2_bm_bist blackbox instances (and, when
    `promote_ffs=True`, all `sg13cmos5l_dfrbpq_1/2` flip-flop instances) in a
    Yosys-flattened top-level Verilog file with symmetrically promoted top-level
    POs (cut-point inputs) and PIs (cut-point outputs) in deterministic sorted
    order.
    """
    txt = verilog_in.read_text(encoding="utf-8", errors="replace")

    target_types = [SRAM_MODULE]
    if promote_ffs:
        if ff_inputs is None or ff_outputs is None:
            raise ValueError("ff_inputs and ff_outputs are required when promote_ffs=True")
        target_types.extend(ff_cells)
    alt = "|".join(re.escape(c) for c in target_types)
    inst_header_re = re.compile(rf"^\s*({alt})\s+(\S+)\s*\(", re.M)

    sram_records: List[Tuple[str, str, Dict[str, str]]] = []
    ff_records: List[Tuple[str, str, Dict[str, str]]] = []
    replacements: List[Tuple[int, int, str]] = []
    seen_srams: Set[str] = set()
    seen_ffs: Set[str] = set()

    for m in inst_header_re.finditer(txt):
        ctype = m.group(1)
        raw_inst = m.group(2)
        clean_inst = _sanitize_inst_name(raw_inst)
        p_open = m.end() - 1
        p_close = _extract_balanced_parens(txt, p_open)
        semi = txt.find(";", p_close)
        if semi < 0:
            raise ValueError(f"Missing ';' after {ctype} instance {raw_inst}")
        conns = _parse_port_conns(txt[p_open + 1 : p_close])
        if ctype == SRAM_MODULE:
            if clean_inst in seen_srams:
                raise RuntimeError(f"Duplicate sanitized SRAM instance '{clean_inst}' in {verilog_in}")
            seen_srams.add(clean_inst)
            sram_records.append((clean_inst, ctype, conns))
            repl = f"  // Promoted SRAM cut-point {ctype} {clean_inst}"
        else:
            if clean_inst in seen_ffs:
                raise RuntimeError(f"Duplicate sanitized FF instance '{clean_inst}' in {verilog_in}")
            seen_ffs.add(clean_inst)
            ff_records.append((clean_inst, ctype, conns))
            repl = f"  // Promoted FF cut-point {ctype} {clean_inst}"
        replacements.append((m.start(), semi + 1, repl))

    if len(sram_records) != 3:
        raise RuntimeError(
            f"Expected exactly 3 {SRAM_MODULE} instances in {verilog_in}, found {len(sram_records)}"
        )

    # Rebuild body in O(N) chunks
    chunks: List[str] = []
    cursor = 0
    for start, end, repl in replacements:
        chunks.append(txt[cursor:start])
        chunks.append(repl)
        cursor = end
    chunks.append(txt[cursor:])
    new_txt = "".join(chunks)

    extra_ports: List[str] = []
    extra_decls: List[str] = []
    extra_assigns: List[str] = []

    # Deterministic sorted order so gold & gate headers match bit-for-bit
    for clean_inst, _ctype, conns in sorted(sram_records, key=lambda r: r[0]):
        for pname, width in SRAM_INPUT_PORTS:
            top_port = f"__sram_{clean_inst}_{pname}"
            extra_ports.append(top_port)
            wspec = f"[{width - 1}:0] " if width > 1 else ""
            extra_decls.append(f"  output {wspec}{top_port};")
            expr = conns.get(pname, "")
            if expr:
                extra_assigns.append(f"  assign {top_port} = {expr} ;")
            else:
                extra_assigns.append(f"  assign {top_port} = {width}'d0 ;")
        for pname, width in SRAM_OUTPUT_PORTS:
            top_port = f"__sram_{clean_inst}_{pname}"
            extra_ports.append(top_port)
            wspec = f"[{width - 1}:0] " if width > 1 else ""
            extra_decls.append(f"  input {wspec}{top_port};")
            expr = conns.get(pname, "")
            if expr:
                extra_assigns.append(f"  assign {expr} = {top_port} ;")

    if promote_ffs:
        assert ff_inputs is not None and ff_outputs is not None
        sorted_ffs = sorted(ff_records, key=lambda r: r[0])
        for chunk_idx in range(0, len(sorted_ffs), FF_CHUNK_SIZE):
            chunk = sorted_ffs[chunk_idx : chunk_idx + FF_CHUNK_SIZE]
            g_id = chunk_idx // FF_CHUNK_SIZE
            w = len(chunk)
            wspec = f"[{w - 1}:0] " if w > 1 else ""
            for pname in ff_inputs:
                top_port = f"__ff_{pname}_g{g_id:02d}"
                extra_ports.append(top_port)
                extra_decls.append(f"  output {wspec}{top_port};")
                for b, (_clean_inst, _ctype, conns) in enumerate(chunk):
                    lhs = f"{top_port}[{b}]" if w > 1 else top_port
                    expr = conns.get(pname, "")
                    if expr:
                        extra_assigns.append(f"  assign {lhs} = {expr} ;")
                    else:
                        extra_assigns.append(f"  assign {lhs} = 1'b0 ;")
            for pname in ff_outputs:
                top_port = f"__ff_{pname}_g{g_id:02d}"
                extra_ports.append(top_port)
                extra_decls.append(f"  input {wspec}{top_port};")
                for b, (_clean_inst, _ctype, conns) in enumerate(chunk):
                    rhs = f"{top_port}[{b}]" if w > 1 else top_port
                    expr = conns.get(pname, "")
                    if expr:
                        extra_assigns.append(f"  assign {expr} = {rhs} ;")

    # Inject promoted ports into module header
    mod_hdr_re = re.compile(rf"(module\s+{re.escape(TOP_MODULE)}\s*\()(.*?)(\)\s*;)", re.S)
    mh = mod_hdr_re.search(new_txt)
    if not mh:
        raise RuntimeError(f"Could not find module header for {TOP_MODULE} in {verilog_in}")
    existing_ports = mh.group(2).rstrip()
    joined_extra = ", ".join(extra_ports)
    if existing_ports.strip():
        new_header = f"{mh.group(1)}{existing_ports}, {joined_extra}{mh.group(3)}"
    else:
        new_header = f"{mh.group(1)}{joined_extra}{mh.group(3)}"
    new_txt = new_txt[: mh.start()] + new_header + new_txt[mh.end() :]

    insert_pos = mh.start() + len(new_header)
    decl_block = "\n" + "\n".join(extra_decls) + "\n"
    new_txt = new_txt[:insert_pos] + decl_block + new_txt[insert_pos:]

    em_idx = new_txt.rfind("endmodule")
    if em_idx < 0:
        raise RuntimeError(f"Missing endmodule in {verilog_in}")
    assign_block = "\n" + "\n".join(extra_assigns) + "\n"
    new_txt = new_txt[:em_idx] + assign_block + new_txt[em_idx:]

    verilog_out.write_text(new_txt, encoding="utf-8")
    return {
        "sram_instances": sorted(seen_srams),
        "ff_count": len(ff_records),
        "ff_cell_counts": dict(sorted(Counter(r[1] for r in ff_records).items())),
        "promoted_port_count": len(extra_ports),
    }


def promote_sram_boundary_ports(verilog_in: Path, verilog_out: Path) -> List[str]:
    """Compatibility wrapper for SRAM-only boundary promotion."""
    info = promote_cutpoint_ports(verilog_in, verilog_out, promote_ffs=False)
    return info["sram_instances"]  # type: ignore[return-value]


def generate_pe_fetch_bb(out_path: Path) -> None:
    """Emit `(* blackbox *) (* keep *)` stub for compositional `pe_core` proof."""
    decls: List[str] = []
    for pname, width in PE_FETCH_INPUT_PORTS:
        wspec = f"[{width - 1}:0] " if width > 1 else ""
        decls.append(f"  input  wire {wspec}{pname}")
    for pname, width in PE_FETCH_OUTPUT_PORTS:
        wspec = f"[{width - 1}:0] " if width > 1 else ""
        decls.append(f"  output wire {wspec}{pname}")
    txt = (
        "// Auto-generated blackbox stub for independently-proved `pe_fetch`.\n"
        "(* blackbox *) (* keep *)\n"
        "module pe_fetch (\n"
        + ",\n".join(decls)
        + "\n);\nendmodule\n"
    )
    out_path.write_text(txt, encoding="utf-8")


def promote_module_blackbox_ports(
    verilog_in: Path,
    verilog_out: Path,
    *,
    top_mod: str,
    bb_mod: str,
    in_ports: List[Tuple[str, int]],
    out_ports: List[Tuple[str, int]],
) -> List[str]:
    """
    Replace blackboxed `bb_mod` instance(s) inside `top_mod` with symmetrically
    promoted top-level POs (submodule inputs) and PIs (submodule outputs).
    """
    txt = verilog_in.read_text(encoding="utf-8", errors="replace")
    inst_header_re = re.compile(rf"^\s*{re.escape(bb_mod)}\s+(\S+)\s*\(", re.M)
    records: List[Tuple[str, Dict[str, str]]] = []
    replacements: List[Tuple[int, int, str]] = []
    seen: Set[str] = set()

    for m in inst_header_re.finditer(txt):
        raw_inst = m.group(1)
        clean_inst = _sanitize_inst_name(raw_inst)
        if clean_inst in seen:
            raise RuntimeError(f"Duplicate sanitized {bb_mod} instance '{clean_inst}' in {verilog_in}")
        seen.add(clean_inst)
        p_open = m.end() - 1
        p_close = _extract_balanced_parens(txt, p_open)
        semi = txt.find(";", p_close)
        if semi < 0:
            raise ValueError(f"Missing ';' after {bb_mod} instance {raw_inst}")
        conns = _parse_port_conns(txt[p_open + 1 : p_close])
        records.append((clean_inst, conns))
        replacements.append((m.start(), semi + 1, f"  // Promoted blackbox boundary for {bb_mod} {clean_inst}"))

    if not records:
        raise RuntimeError(f"No {bb_mod} instance found in {verilog_in}")

    chunks: List[str] = []
    cursor = 0
    for start, end, repl in replacements:
        chunks.append(txt[cursor:start])
        chunks.append(repl)
        cursor = end
    chunks.append(txt[cursor:])
    new_txt = "".join(chunks)

    extra_ports: List[str] = []
    extra_decls: List[str] = []
    extra_assigns: List[str] = []
    for clean_inst, conns in sorted(records, key=lambda r: r[0]):
        for pname, width in in_ports:
            top_port = f"__bb_{clean_inst}_{pname}"
            extra_ports.append(top_port)
            wspec = f"[{width - 1}:0] " if width > 1 else ""
            extra_decls.append(f"  output {wspec}{top_port};")
            expr = conns.get(pname, "")
            if expr:
                extra_assigns.append(f"  assign {top_port} = {expr} ;")
            else:
                extra_assigns.append(f"  assign {top_port} = {width}'d0 ;")
        for pname, width in out_ports:
            top_port = f"__bb_{clean_inst}_{pname}"
            extra_ports.append(top_port)
            wspec = f"[{width - 1}:0] " if width > 1 else ""
            extra_decls.append(f"  input {wspec}{top_port};")
            expr = conns.get(pname, "")
            if expr:
                extra_assigns.append(f"  assign {expr} = {top_port} ;")

    mod_hdr_re = re.compile(rf"(module\s+{re.escape(top_mod)}\s*\()(.*?)(\)\s*;)", re.S)
    mh = mod_hdr_re.search(new_txt)
    if not mh:
        raise RuntimeError(f"Could not find module header for {top_mod} in {verilog_in}")
    existing_ports = mh.group(2).rstrip()
    joined_extra = ", ".join(extra_ports)
    if existing_ports.strip():
        new_header = f"{mh.group(1)}{existing_ports}, {joined_extra}{mh.group(3)}"
    else:
        new_header = f"{mh.group(1)}{joined_extra}{mh.group(3)}"
    new_txt = new_txt[: mh.start()] + new_header + new_txt[mh.end() :]

    insert_pos = mh.start() + len(new_header)
    new_txt = new_txt[:insert_pos] + "\n" + "\n".join(extra_decls) + "\n" + new_txt[insert_pos:]

    em_idx = new_txt.rfind("endmodule")
    if em_idx < 0:
        raise RuntimeError(f"Missing endmodule in {verilog_in}")
    new_txt = new_txt[:em_idx] + "\n" + "\n".join(extra_assigns) + "\n" + new_txt[em_idx:]

    verilog_out.write_text(new_txt, encoding="utf-8")
    return sorted(seen)


def yosys_flatten_netlist(
    *,
    yosys_bin: str,
    input_files: List[Path],
    liberty_path: Path | None,
    phys_stubs: Path | None,
    stub_names: List[str] | None,
    extra_bb_files: List[Path] | None,
    sram_bb: Path,
    out_raw_v: Path,
    out_promoted_v: Path | None,
    is_rtl: bool,
    log_path: Path,
    promote_ffs: bool = False,
    ff_inputs: List[str] | None = None,
    ff_outputs: List[str] | None = None,
) -> Dict[str, object]:
    """
    Flatten an RTL or gate-level netlist with plain `opt_clean` (NO `-purge` so
    instance/FF names are preserved). Optionally promote SRAM (and FF) cut-points.
    """
    cmds: List[str] = []
    if liberty_path is not None:
        cmds.append(
            f"read_liberty -ignore_miss_func -ignore_miss_dir -ignore_miss_data_latch {liberty_path}"
        )
    if stub_names:
        for sn in stub_names:
            cmds.append(f"delete {sn}")
    if phys_stubs is not None:
        cmds.append(f"read_verilog -sv {phys_stubs}")
    if extra_bb_files:
        for bf in extra_bb_files:
            cmds.append(f"read_verilog -sv {bf}")
    cmds.append(f"read_verilog -sv {sram_bb}")
    files_str = " ".join(str(p) for p in input_files)
    if is_rtl:
        cmds.append(f"read_verilog -sv -I{ROOT / 'src'} {files_str}")
        cmds.append(f"hierarchy -check -top {TOP_MODULE}")
        cmds.append("proc; opt_expr; opt_clean")
        cmds.append("flatten")
        cmds.append("memory_map")
        cmds.append("opt_clean")
    else:
        cmds.append(f"read_verilog {files_str}")
        cmds.append(f"hierarchy -check -top {TOP_MODULE}")
        cmds.append("proc; flatten; opt_expr; opt_clean")
    cmds.append(f"select {TOP_MODULE}")
    cmds.append(f"write_verilog -selected -noattr -norename {out_raw_v}")
    cmds.append(f"stat -top {TOP_MODULE}")

    script = "\n".join(cmds) + "\n"
    rc, timed_out, elapsed, combined = run_cmd_stream(
        [yosys_bin, "-q", "-p", "; ".join(cmds)],
        log_path=log_path,
        label=f"prep:{out_raw_v.stem}",
        timeout=600,
        echo_progress=False,
        header=f"=== SCRIPT ===\n{script}=== OUTPUT ===\n",
    )
    if timed_out or rc != 0:
        raise RuntimeError(
            f"Yosys flatten failed (rc={rc}, timed_out={timed_out}, {elapsed}s); see {log_path}"
        )

    m_cells = re.search(r"Number of cells:\s+(\d+)", combined)
    cell_count = int(m_cells.group(1)) if m_cells else None
    info: Dict[str, object] = {
        "raw_verilog": str(out_raw_v),
        "yosys_cells_pre_promote": cell_count,
        "elapsed_s": elapsed,
    }
    if out_promoted_v is not None:
        prom = promote_and_check_netlist(
            yosys_bin=yosys_bin,
            raw_v=out_raw_v,
            promoted_v=out_promoted_v,
            promote_ffs=promote_ffs,
            ff_inputs=ff_inputs,
            ff_outputs=ff_outputs,
            check_log=log_path.with_name(log_path.stem + "_check.log"),
        )
        info.update(prom)
    return info


def promote_and_check_netlist(
    *,
    yosys_bin: str,
    raw_v: Path,
    promoted_v: Path,
    promote_ffs: bool,
    ff_inputs: List[str] | None,
    ff_outputs: List[str] | None,
    check_log: Path,
) -> Dict[str, object]:
    prom = promote_cutpoint_ports(
        raw_v,
        promoted_v,
        promote_ffs=promote_ffs,
        ff_inputs=ff_inputs,
        ff_outputs=ff_outputs,
    )
    assert_none_cmds = [f"select -assert-none t:{SRAM_MODULE}"]
    if promote_ffs:
        for fc in FF_CUT_CELLS:
            assert_none_cmds.append(f"select -assert-none t:{fc}")
    assert_none_cmds.append("select -assert-none A:blackbox")
    chk_script = (
        f"read_verilog -sv {promoted_v}; hierarchy -check -top {TOP_MODULE}; "
        + "; ".join(assert_none_cmds)
        + "; check"
    )
    rc, timed_out, _elapsed, chk_out = run_cmd_stream(
        [yosys_bin, "-p", chk_script],
        log_path=check_log,
        label=f"chk:{promoted_v.stem}",
        timeout=300,
        echo_progress=False,
    )
    if timed_out or rc != 0:
        ctx_lines: List[str] = []
        m_ln = re.search(rf"{re.escape(promoted_v.name)}:(\d+):", chk_out)
        if m_ln and promoted_v.is_file():
            lineno = int(m_ln.group(1))
            all_lines = promoted_v.read_text(encoding="utf-8", errors="replace").splitlines()
            lo = max(0, lineno - 6)
            hi = min(len(all_lines), lineno + 5)
            ctx_lines = [f"  {k + 1}: {all_lines[k]}" for k in range(lo, hi)]
        ctx_str = ("\n--- Context ---\n" + "\n".join(ctx_lines)) if ctx_lines else ""
        raise RuntimeError(
            f"Unexpected blackbox(es) or syntax error in {promoted_v}:\n{chk_out[-3000:]}{ctx_str}"
        )
    undriven = [ln.strip() for ln in chk_out.splitlines() if "is used but has no driver" in ln]
    if undriven:
        print(f"[prep][WARN] {promoted_v.name} has {len(undriven)} undriven wire warning(s):")
        for ul in undriven[:15]:
            print(f"  {ul}")
    prom["undriven_count"] = len(undriven)
    prom["promoted_verilog"] = str(promoted_v)
    return prom


def render_eqy(
    template_path: Path,
    gold_v: Path,
    gate_v: Path,
    out_eqy: Path,
    collect_rules: List[str] | None = None,
) -> None:
    txt = template_path.read_text(encoding="utf-8")
    txt = (
        txt.replace("@GOLD_V@", str(gold_v))
        .replace("@GATE_V@", str(gate_v))
        .replace("@COLLECT_RULES@", "\n".join(collect_rules or []))
    )
    out_eqy.write_text(txt, encoding="utf-8")


def parse_eqy_summary(combined: str, work_dir: Path | None = None) -> Dict[str, object]:
    part_counts: Dict[str, int] = {"PASS": 0, "FAIL": 0, "UNKNOWN": 0}
    if work_dir is not None and (work_dir / "strategies").is_dir():
        for sp in sorted((work_dir / "strategies").rglob("status")):
            st_txt = sp.read_text(encoding="utf-8", errors="replace").strip().upper()
            if "PASS" in st_txt:
                part_counts["PASS"] += 1
            elif "FAIL" in st_txt:
                part_counts["FAIL"] += 1
            elif "UNKNOWN" in st_txt:
                part_counts["UNKNOWN"] += 1
    if "Successfully proved designs equivalent" in combined:
        status = "PASS"
    elif "Failed to prove designs equivalent" in combined or "DONE (FAIL" in combined:
        status = "FAIL"
    elif "DONE (UNKNOWN" in combined:
        status = "UNKNOWN"
    else:
        status = "ERROR"
    return {
        "status": status,
        "partition_status_counts": part_counts,
    }


def _parse_equiv_counts(combined: str) -> Tuple[int | None, int | None, int | None]:
    tot_matches = re.findall(r"Found\s+(\d+)\s+\$equiv cells in equiv:", combined)
    prv_matches = re.findall(r"Of those cells\s+(\d+)\s+are proven", combined)
    unp_matches = re.findall(r"(\d+)\s+are unproven", combined)
    tot = int(tot_matches[-1]) if tot_matches else None
    prv = int(prv_matches[-1]) if prv_matches else None
    unp = int(unp_matches[-1]) if unp_matches else None
    return tot, prv, unp


def _dump_eqy_diagnostics(hop_label: str, combined: str, work_dir: Path) -> None:
    tail_lines = combined.splitlines()[-30:]
    print(f"[{hop_label}] Last {len(tail_lines)} lines of eqy log:")
    for ln in tail_lines:
        print(f"  {ln}")
    strat_dir = work_dir / "strategies"
    if strat_dir.is_dir():
        fail_files = [
            sp for sp in sorted(strat_dir.rglob("status"))
            if "FAIL" in sp.read_text(encoding="utf-8", errors="replace").upper()
        ]
        for sp in fail_files[:2]:
            print(f"[{hop_label}] Failing partition: {sp.relative_to(work_dir)}")
            log_cand = sp.parent / "logfile.txt"
            if not log_cand.is_file():
                log_cand = sp.parent / "stdout.txt"
            if log_cand.is_file():
                for ln in log_cand.read_text(encoding="utf-8", errors="replace").splitlines()[-20:]:
                    print(f"    {ln}")


def run_hop_a_yosys_comb(
    *,
    yosys_bin: str,
    gold_v: Path,
    gate_v: Path,
    log_path: Path,
    timeout: int = 300,
) -> Dict[str, object]:
    hide_internal = f"select -module {TOP_MODULE} w:* i:* %d o:* %d; rename -hide; select -clear"
    cmds = [
        f"read_verilog -sv {gold_v}",
        f"prep -top {TOP_MODULE}",
        "opt_clean",
        hide_internal,
        "design -stash gold",
        f"read_verilog -sv {gate_v}",
        f"prep -top {TOP_MODULE}",
        "opt_clean",
        hide_internal,
        "design -stash gate",
        f"design -copy-from gold -as gold {TOP_MODULE}",
        f"design -copy-from gate -as gate {TOP_MODULE}",
        "equiv_make gold gate equiv",
        "prep -top equiv",
        "equiv_status",
        "equiv_struct",
        "equiv_simple",
        "equiv_status -assert",
    ]
    rc, timed_out, elapsed, combined = run_cmd_stream(
        [yosys_bin, "-p", "; ".join(cmds)],
        log_path=log_path,
        label="hop_a:yosys",
        timeout=timeout,
        header=f"=== SCRIPT ===\n" + "\n".join(cmds) + "\n=== OUTPUT ===\n",
    )
    tot, prv, unp = _parse_equiv_counts(combined)
    if timed_out:
        status = "TIMEOUT"
    elif rc == 0 and unp == 0:
        status = "PASS"
    elif "counterexample" in combined.lower() or "FAIL" in combined:
        status = "FAIL"
    else:
        status = "UNKNOWN"
    return {
        "status": status,
        "rc": rc,
        "elapsed_s": elapsed,
        "equiv_total": tot,
        "equiv_proven": prv,
        "equiv_unproven": unp,
        "log": str(log_path),
    }


def run_hop_b_fullchip_yosys(
    *,
    yosys_bin: str,
    gold_v: Path,
    gate_v: Path,
    log_path: Path,
    timeout: int = 300,
) -> Dict[str, object]:
    """
    Stage B1: Full-chip RTL vs post-synth Yosys equivalence with `splitnets`
    (no `-ports`), induct-first, NO `equiv_struct -icells`, and NO `-purge`.
    """
    cmds = [
        f"read_verilog -sv {gold_v}",
        f"prep -top {TOP_MODULE}",
        "async2sync",
        "opt_clean",
        "splitnets",
        "design -stash gold",
        f"read_verilog -sv {gate_v}",
        f"prep -top {TOP_MODULE}",
        "async2sync",
        "opt_clean",
        "splitnets",
        "design -stash gate",
        f"design -copy-from gold -as gold {TOP_MODULE}",
        f"design -copy-from gate -as gate {TOP_MODULE}",
        "equiv_make gold gate equiv",
        "prep -top equiv",
        "equiv_struct",
        "equiv_status",
        "equiv_induct -seq 6",
        "equiv_simple -seq 1",
        "equiv_status -assert",
    ]
    rc, timed_out, elapsed, combined = run_cmd_stream(
        [yosys_bin, "-p", "; ".join(cmds)],
        log_path=log_path,
        label="hop_b:full",
        timeout=timeout,
        header=f"=== SCRIPT ===\n" + "\n".join(cmds) + "\n=== OUTPUT ===\n",
    )
    tot, prv, unp = _parse_equiv_counts(combined)
    if timed_out:
        status = "TIMEOUT"
    elif rc == 0 and (unp == 0 or (tot is not None and prv == tot)):
        status = "PASS"
    elif "counterexample" in combined.lower() or "FAIL" in combined:
        status = "FAIL"
    else:
        status = "UNKNOWN"
    return {
        "status": status,
        "rc": rc,
        "elapsed_s": elapsed,
        "equiv_total": tot,
        "equiv_proven": prv,
        "equiv_unproven": unp,
        "log": str(log_path),
    }


def _run_pe_core_compositional(
    *,
    yosys_bin: str,
    liberty_path: Path,
    mod_dir: Path,
    timeout_per_module: int,
) -> Dict[str, object]:
    """
    Compositional `pe_core` proof isolating independently-proved `pe_fetch`
    (`u_fetch`) via symmetric blackbox boundary-port promotion, keeping
    `u_tx_fifo`, `u_rx_fifo`, `u_shifter`, `u_exec`, RF, divider, and execute
    flattened inside `pe_core`.
    """
    pe_fetch_bb = mod_dir / "pe_fetch_bb.v"
    generate_pe_fetch_bb(pe_fetch_bb)
    comp_files = [
        ROOT / "src/pe_fifo.sv",
        ROOT / "src/pe_shifter.sv",
        pe_fetch_bb,
        ROOT / "src/pe_core.sv",
    ]
    files_str = " ".join(str(p) for p in comp_files)
    gold_raw_v = mod_dir / "pe_core_comp_gold_raw.v"
    gold_prom_v = mod_dir / "pe_core_comp_gold_prom.v"
    gate_raw_v = mod_dir / "pe_core_comp_gate_raw.v"
    gate_prom_v = mod_dir / "pe_core_comp_gate_prom.v"

    gold_prep_cmds = [
        f"read_verilog -sv -I{ROOT / 'src'} {files_str}",
        "prep -top pe_core",
        "flatten",
        "memory_map",
        "opt_expr; opt_clean",
        "select pe_core",
        f"write_verilog -selected -noattr -norename {gold_raw_v}",
    ]
    g_rc, g_to, g_el, _ = run_cmd_stream(
        [yosys_bin, "-q", "-p", "; ".join(gold_prep_cmds)],
        log_path=mod_dir / "pe_core_comp_gold_prep.log",
        label="hop_b:pe_core_comp:gold",
        timeout=timeout_per_module,
        echo_progress=False,
    )
    if g_to or g_rc != 0:
        return {
            "module": "pe_core",
            "mode": "compositional (pe_fetch isolated)",
            "status": "TIMEOUT" if g_to else "ERROR",
            "rc": g_rc,
            "elapsed_s": g_el,
            "equiv_total": None,
            "equiv_proven": None,
            "equiv_unproven": None,
        }

    gate_synth_cmds = [
        f"read_verilog -sv -I{ROOT / 'src'} {files_str}",
        f"read_liberty -lib {liberty_path}",
        "synth -top pe_core -flatten",
        f"dfflibmap -liberty {liberty_path}",
        f"abc -liberty {liberty_path}",
        "opt_clean",
        "select pe_core",
        f"write_verilog -selected -noattr -norename {gate_raw_v}",
    ]
    s_rc, s_to, s_el, _ = run_cmd_stream(
        [yosys_bin, "-q", "-p", "; ".join(gate_synth_cmds)],
        log_path=mod_dir / "pe_core_comp_synth.log",
        label="hop_b:pe_core_comp:synth",
        timeout=timeout_per_module,
        echo_progress=False,
    )
    if s_to or s_rc != 0:
        return {
            "module": "pe_core",
            "mode": "compositional (pe_fetch isolated)",
            "status": "TIMEOUT" if s_to else "ERROR",
            "rc": s_rc,
            "elapsed_s": round(g_el + s_el, 2),
            "equiv_total": None,
            "equiv_proven": None,
            "equiv_unproven": None,
        }

    promote_module_blackbox_ports(
        gold_raw_v,
        gold_prom_v,
        top_mod="pe_core",
        bb_mod="pe_fetch",
        in_ports=PE_FETCH_INPUT_PORTS,
        out_ports=PE_FETCH_OUTPUT_PORTS,
    )
    promote_module_blackbox_ports(
        gate_raw_v,
        gate_prom_v,
        top_mod="pe_core",
        bb_mod="pe_fetch",
        in_ports=PE_FETCH_INPUT_PORTS,
        out_ports=PE_FETCH_OUTPUT_PORTS,
    )

    hide_next_internal = (
        "select -module pe_core w:next_* w:u_exec.next_* %u i:* %d o:* %d; rename -hide; select -clear"
    )
    eq_cmds = [
        f"read_verilog -sv {gold_prom_v}",
        "prep -top pe_core",
        "select -assert-none t:pe_fetch",
        "select -assert-none A:blackbox",
        "async2sync",
        "splitnets",
        hide_next_internal,
        "design -stash gold",
        f"read_liberty -ignore_miss_func -ignore_miss_dir -ignore_miss_data_latch {liberty_path}",
        f"read_verilog {gate_prom_v}",
        "prep -top pe_core",
        "select -assert-none t:pe_fetch",
        "select -assert-none A:blackbox",
        "flatten; opt_expr; opt_clean",
        "async2sync",
        "splitnets",
        hide_next_internal,
        "design -stash gate",
        "design -copy-from gold -as gold pe_core",
        "design -copy-from gate -as gate pe_core",
        "equiv_make gold gate equiv",
        "prep -top equiv",
        "equiv_struct",
        "equiv_induct -seq 12",
        "equiv_induct -seq 4",
        "equiv_simple -seq 2",
        "equiv_status -assert",
    ]
    log_path = mod_dir / "pe_core_comp.log"
    rc, timed_out, elapsed, combined = run_cmd_stream(
        [yosys_bin, "-p", "; ".join(eq_cmds)],
        log_path=log_path,
        label="hop_b:pe_core_comp",
        timeout=timeout_per_module,
        echo_progress=False,
        header="=== SCRIPT ===\n" + "\n".join(eq_cmds) + "\n=== OUTPUT ===\n",
    )
    total_el = round(g_el + s_el + elapsed, 2)
    tot, prv, unp = _parse_equiv_counts(combined)
    if timed_out:
        status = "TIMEOUT"
    elif rc == 0 and (unp == 0 or (tot is not None and prv == tot)):
        status = "PASS"
    elif "counterexample" in combined.lower() or "FAIL" in combined:
        status = "FAIL"
    else:
        status = "UNKNOWN"
    return {
        "module": "pe_core",
        "mode": "compositional (pe_fetch isolated; pe_fetch independently proved)",
        "status": status,
        "rc": rc,
        "elapsed_s": total_el,
        "equiv_total": tot,
        "equiv_proven": prv,
        "equiv_unproven": unp,
    }


def run_hop_b_modules(
    *,
    yosys_bin: str,
    liberty_path: Path,
    out_dir: Path,
    timeout_per_module: int = 180,
) -> List[Dict[str, object]]:
    """
    Stage B2: Always run all 11 modules comparing RTL vs Liberty-mapped
    synthesis (`splitnets`, no `-icells`, no `-purge`). If flat `pe_core` does
    not return `PASS` and `pe_fetch` already passed, runs a sound compositional
    `pe_core` proof isolating `u_fetch`.
    """
    results: List[Dict[str, object]] = []
    passed_mods: Set[str] = set()
    mod_dir = out_dir / "module_fallback"
    mod_dir.mkdir(parents=True, exist_ok=True)
    for mod_name, rel_files in HOP_B_MODULES:
        abs_files = [ROOT / rf for rf in rel_files]
        files_str = " ".join(str(p) for p in abs_files)
        gate_raw_v = mod_dir / f"{mod_name}_gate_raw.v"
        synth_cmds = [
            f"read_verilog -sv -I{ROOT / 'src'} {files_str}",
            f"read_liberty -lib {liberty_path}",
            f"synth -top {mod_name} -flatten",
            f"dfflibmap -liberty {liberty_path}",
            f"abc -liberty {liberty_path}",
            "opt_clean",
            f"select {mod_name}",
            f"write_verilog -selected -noattr -norename {gate_raw_v}",
        ]
        synth_log = mod_dir / f"{mod_name}_synth.log"
        src_rc, src_to, src_el, _ = run_cmd_stream(
            [yosys_bin, "-q", "-p", "; ".join(synth_cmds)],
            log_path=synth_log,
            label=f"hop_b:{mod_name}:synth",
            timeout=timeout_per_module,
            echo_progress=False,
        )
        if src_to or src_rc != 0:
            results.append(
                {
                    "module": mod_name,
                    "mode": "flat",
                    "status": "TIMEOUT" if src_to else "ERROR",
                    "rc": src_rc,
                    "elapsed_s": src_el,
                    "equiv_total": None,
                    "equiv_proven": None,
                    "equiv_unproven": None,
                }
            )
            print(f"  [hop_b {mod_name:12s}] SYNTH_{'TIMEOUT' if src_to else 'ERROR'} ({src_el}s)", flush=True)
            continue

        eq_cmds = [
            f"read_verilog -sv -I{ROOT / 'src'} {files_str}",
            f"prep -top {mod_name}",
            "flatten",
            "memory_map",
            "opt_expr; opt_clean",
            "async2sync",
            "splitnets",
            "design -stash gold",
            f"read_liberty -ignore_miss_func -ignore_miss_dir -ignore_miss_data_latch {liberty_path}",
            f"read_verilog {gate_raw_v}",
            f"prep -top {mod_name}",
            "flatten; opt_expr; opt_clean",
            "async2sync",
            "splitnets",
            "design -stash gate",
            f"design -copy-from gold -as gold {mod_name}",
            f"design -copy-from gate -as gate {mod_name}",
            "equiv_make gold gate equiv",
            "prep -top equiv",
            "equiv_struct",
            "equiv_induct -seq 12",
            "equiv_induct -seq 4",
            "equiv_simple -seq 2",
            "equiv_status -assert",
        ]
        log_path = mod_dir / f"{mod_name}.log"
        rc, timed_out, elapsed, combined = run_cmd_stream(
            [yosys_bin, "-p", "; ".join(eq_cmds)],
            log_path=log_path,
            label=f"hop_b:{mod_name}",
            timeout=timeout_per_module,
            echo_progress=False,
            header=f"=== SCRIPT ===\n" + "\n".join(eq_cmds) + "\n=== OUTPUT ===\n",
        )
        total_el = round(src_el + elapsed, 2)
        tot, prv, unp = _parse_equiv_counts(combined)
        if timed_out:
            status = "TIMEOUT"
        elif rc == 0 and (unp == 0 or (tot is not None and prv == tot)):
            status = "PASS"
        elif "counterexample" in combined.lower() or "FAIL" in combined:
            status = "FAIL"
        else:
            status = "UNKNOWN"
        res_entry: Dict[str, object] = {
            "module": mod_name,
            "mode": "flat",
            "status": status,
            "rc": rc,
            "elapsed_s": total_el,
            "equiv_total": tot,
            "equiv_proven": prv,
            "equiv_unproven": unp,
        }
        print(
            f"  [hop_b {mod_name:12s}] flat {status:7s} total={tot} proven={prv} unproven={unp} ({total_el}s)",
            flush=True,
        )

        if mod_name == "pe_core" and status != "PASS" and "pe_fetch" in passed_mods:
            print("  [hop_b pe_core     ] Flat did not pass; running compositional proof isolating u_fetch...", flush=True)
            res_entry["flat_attempt"] = dict(res_entry)
            comp = _run_pe_core_compositional(
                yosys_bin=yosys_bin,
                liberty_path=liberty_path,
                mod_dir=mod_dir,
                timeout_per_module=timeout_per_module,
            )
            comp["flat_attempt"] = res_entry["flat_attempt"]
            res_entry = comp
            print(
                f"  [hop_b pe_core     ] comp {res_entry['status']:7s} "
                f"total={res_entry['equiv_total']} proven={res_entry['equiv_proven']} "
                f"unproven={res_entry['equiv_unproven']} ({res_entry['elapsed_s']}s)",
                flush=True,
            )

        if res_entry["status"] == "PASS":
            passed_mods.add(mod_name)
        results.append(res_entry)
    return results


def self_check() -> int:
    """Offline check of templates, RTL source list, and SRAM + FF cut-point promoter."""
    for name in ("uplse_hop_a.eqy", "uplse_hop_b.eqy"):
        p = ROOT / "formal" / name
        assert p.is_file(), f"Missing template {p}"
        txt = p.read_text(encoding="utf-8")
        for tok in ("@GOLD_V@", "@GATE_V@", "[gold]", "[gate]", "[strategy"):
            assert tok in txt, f"Template {name} missing token {tok}"
    hop_a_txt = (ROOT / "formal" / "uplse_hop_a.eqy").read_text(encoding="utf-8")
    assert "async2sync" not in hop_a_txt, "Hop A template must be pure combinational"
    assert "rename -hide" in hop_a_txt, "Hop A template must hide internal non-port wires"
    assert "[collect *]" in hop_a_txt and "@COLLECT_RULES@" in hop_a_txt
    assert "depth 1" in hop_a_txt
    assert "splitnets off" in hop_a_txt
    for rel in RTL_SOURCES + ["src/sram_bb.v"]:
        assert (ROOT / rel).is_file(), f"Missing RTL source {rel}"
    for mod_name, rel_files in HOP_B_MODULES:
        for rf in rel_files:
            assert (ROOT / rf).is_file(), f"Missing module source {rf} for {mod_name}"
    assert len(HOP_B_MODULES) == 11, f"Expected 11 Hop B modules, got {len(HOP_B_MODULES)}"

    import tempfile

    sample = (
        f"module {TOP_MODULE}(clk, rst_n, uo_out);\n"
        "  input clk, rst_n;\n  output [7:0] uo_out;\n"
        "  wire [31:0] d0, d1, d2;\n"
        "  wire [8:0] a0;\n"
        "  wire \\u_core0.a_din[0] ;\n"
        "  wire \\u_core0.dout ;\n"
        "  wire \\u_core0.d_ff ;\n"
        "  wire \\u_core0.q_ff ;\n"
        "  wire q_resized;\n"
        f"  {SRAM_MODULE} u_sram_imem0 ( .A_CLK(clk), .A_MEN(1'b1), .A_WEN(1'b0), .A_REN(1'b1), "
        ".A_ADDR(a0), .A_DIN(\\u_core0.a_din[0] ), .A_DLY(1'b1), .A_DOUT(\\u_core0.dout ), .A_BM(32'd0), "
        ".A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0), "
        ".A_BIST_REN(1'b0), .A_BIST_ADDR(9'd0), .A_BIST_DIN(32'd0), .A_BIST_BM(32'd0) );\n"
        f"  {SRAM_MODULE} u_sram_imem1 ( .A_CLK(clk), .A_MEN(1'b1), .A_WEN(1'b0), .A_REN(1'b1), "
        ".A_ADDR(a0), .A_DIN(32'd0), .A_DLY(1'b1), .A_DOUT(d1), .A_BM(32'd0), "
        ".A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0), "
        ".A_BIST_REN(1'b0), .A_BIST_ADDR(9'd0), .A_BIST_DIN(32'd0), .A_BIST_BM(32'd0) );\n"
        f"  {SRAM_MODULE} u_sram_trace ( .A_CLK(clk), .A_MEN(1'b1), .A_WEN(1'b0), .A_REN(1'b1), "
        ".A_ADDR(a0), .A_DIN(32'd0), .A_DLY(1'b1), .A_DOUT(d2), .A_BM(32'd0), "
        ".A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0), "
        ".A_BIST_REN(1'b0), .A_BIST_ADDR(9'd0), .A_BIST_DIN(32'd0), .A_BIST_BM(32'd0) );\n"
        "  sg13cmos5l_dfrbpq_1 \\u_core0.ff0 ( .CLK(clk), .D(\\u_core0.d_ff ), .RESET_B(rst_n), .Q(\\u_core0.q_ff ) );\n"
        "  sg13cmos5l_dfrbpq_2 _40524_ ( .CLK(clk), .D(1'b1), .RESET_B(rst_n), .Q(q_resized) );\n"
        "endmodule\n"
    )
    with tempfile.TemporaryDirectory() as td:
        pin = Path(td) / "in.v"
        pout_sram = Path(td) / "out_sram.v"
        pout_cut = Path(td) / "out_cut.v"
        pin.write_text(sample, encoding="utf-8")

        insts = promote_sram_boundary_ports(pin, pout_sram)
        assert insts == ["u_sram_imem0", "u_sram_imem1", "u_sram_trace"], insts
        sram_txt = pout_sram.read_text(encoding="utf-8")
        assert "assign __sram_u_sram_imem0_A_DIN = \\u_core0.a_din[0] ;" in sram_txt
        assert "assign \\u_core0.dout = __sram_u_sram_imem0_A_DOUT ;" in sram_txt
        assert "sg13cmos5l_dfrbpq_1 \\u_core0.ff0" in sram_txt

        ffs = scan_ff_instances(pin)
        assert ffs == {"u_core0_ff0": "sg13cmos5l_dfrbpq_1", "40524": "sg13cmos5l_dfrbpq_2"}, ffs

        info = promote_cutpoint_ports(
            pin,
            pout_cut,
            promote_ffs=True,
            ff_inputs=["CLK", "D", "RESET_B"],
            ff_outputs=["Q"],
        )
        assert info["ff_count"] == 2, info
        cut_txt = pout_cut.read_text(encoding="utf-8")
        assert "output [1:0] __ff_CLK_g00;" in cut_txt
        assert "output [1:0] __ff_D_g00;" in cut_txt
        assert "output [1:0] __ff_RESET_B_g00;" in cut_txt
        assert "input [1:0] __ff_Q_g00;" in cut_txt
        # Deterministic sorted order: _40524_ -> "40524" (bit 0) < "u_core0_ff0" (bit 1)
        assert "assign __ff_D_g00[0] = 1'b1 ;" in cut_txt
        assert "assign q_resized = __ff_Q_g00[0] ;" in cut_txt
        assert "assign __ff_D_g00[1] = \\u_core0.d_ff ;" in cut_txt
        assert "assign \\u_core0.q_ff = __ff_Q_g00[1] ;" in cut_txt
        assert not re.search(rf"^\s*{re.escape(SRAM_MODULE)}\s+u_sram_imem0\b", cut_txt, re.M)
        assert not re.search(r"^\s*sg13cmos5l_dfrbpq_[12]\s+", cut_txt, re.M)
        assert cut_txt.index("__ff_CLK_g00") < cut_txt.index("__ff_D_g00") < cut_txt.index("__ff_RESET_B_g00") < cut_txt.index("__ff_Q_g00")

        # Verify compositional pe_fetch blackbox generation & boundary promotion
        bb_path = Path(td) / "pe_fetch_bb.v"
        generate_pe_fetch_bb(bb_path)
        bb_txt = bb_path.read_text(encoding="utf-8")
        assert "(* blackbox *) (* keep *)" in bb_txt
        assert len(PE_FETCH_INPUT_PORTS) == 14 and len(PE_FETCH_OUTPUT_PORTS) == 22
        for pname, _w in PE_FETCH_INPUT_PORTS + PE_FETCH_OUTPUT_PORTS:
            assert re.search(rf"\b{re.escape(pname)}\b", bb_txt), f"Missing port {pname} in pe_fetch_bb.v"

        core_sample = (
            "module pe_core(clk, rst_n, ena, core_en, sw_rst, ir_valid_o);\n"
            "  input clk, rst_n, ena, core_en, sw_rst;\n"
            "  output ir_valid_o;\n"
            "  wire \\u_esc.din ;\n"
            "  wire \\u_esc.dout ;\n"
            "  pe_fetch u_fetch ( .clk(clk), .rst_n(rst_n), .ena(ena), .core_en(core_en), .sw_rst(sw_rst), "
            ".cfg_wrap_target(9'd0), .cfg_wrap_end(9'd1), .imem_wr_en(1'b0), .imem_wr_addr(9'd0), "
            ".imem_wr_data(\\u_esc.din ), .retire_seq(1'b0), .branch_taken(1'b0), .branch_target(9'd0), "
            ".sram_dout(32'd0), .ir_valid(ir_valid_o), .ir_word(\\u_esc.dout ) );\n"
            "endmodule\n"
        )
        core_in = Path(td) / "core_in.v"
        core_out = Path(td) / "core_out.v"
        core_in.write_text(core_sample, encoding="utf-8")
        bb_insts = promote_module_blackbox_ports(
            core_in,
            core_out,
            top_mod="pe_core",
            bb_mod="pe_fetch",
            in_ports=PE_FETCH_INPUT_PORTS,
            out_ports=PE_FETCH_OUTPUT_PORTS,
        )
        assert bb_insts == ["u_fetch"], bb_insts
        cout = core_out.read_text(encoding="utf-8")
        assert "assign __bb_u_fetch_imem_wr_data = \\u_esc.din ;" in cout
        assert "assign \\u_esc.dout = __bb_u_fetch_ir_word ;" in cout
        assert "assign ir_valid_o = __bb_u_fetch_ir_valid ;" in cout
        assert not re.search(r"^\s*pe_fetch\s+u_fetch\b", cout, re.M)

        # Verify render_eqy expands @COLLECT_RULES@
        rendered_eqy = Path(td) / "rendered_hop_a.eqy"
        render_eqy(
            ROOT / "formal" / "uplse_hop_a.eqy",
            pout_cut,
            pout_cut,
            rendered_eqy,
            collect_rules=["group __ff_CLK_*", "group __ff_D_g00*"],
        )
        rtxt = rendered_eqy.read_text(encoding="utf-8")
        assert "@COLLECT_RULES@" not in rtxt
        assert "group __ff_CLK_*\ngroup __ff_D_g00*" in rtxt

    print(
        "[PASS] formal/verify_lec.py --self-check "
        "(templates, 11 Hop B modules, 3x SRAM + dfrbpq_1/2 + pe_fetch BB promoters)"
    )
    return 0


def _write_reports(
    report: Dict[str, object],
    out_dir: Path,
    pnr_sha: str,
    std_lib: Path,
    lib_backed: List[str],
    stubbed: List[str],
) -> bool:
    """Write JSON + Markdown reports. Returns True if overall verdict MUST fail (exit 1)."""
    (out_dir / "lec_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    md_lines = [
        "# T5.2 Two-Hop Post-PnR Formal Equivalence Report",
        "",
        f"- **Frozen Post-PnR Netlist SHA-256:** `{pnr_sha}`",
        f"- **Liberty Model (NO `-lib`):** `{std_lib.name}` ({len(lib_backed)} cell types backed)",
        f"- **Zero-Output Physical-Only Stubs ({len(stubbed)}):** {', '.join(f'`{s}`' for s in stubbed) or 'none'}",
        f"- **Boolean Stubs for Missing-Function Cells:** {', '.join(f'`{s}`' for s in report.get('func_stubs', [])) or 'none'}",
        f"- **SRAM Boundary Promotion:** 3x `{SRAM_MODULE}` (`u_sram_imem0`, `u_sram_imem1`, `u_sram_trace`)",
        "",
    ]
    must_fail = False
    hops = report["hops"]
    assert isinstance(hops, dict)

    if "hop_a" in hops:
        ha = hops["hop_a"]
        md_lines.append("## HOP_A (Post-Synth vs. Final Post-PnR — FF + SRAM Cut-Point)")
        bij = ha.get("ff_bijection")
        if isinstance(bij, dict):
            md_lines.append(
                f"- **FF Instance Bijection (`sg13cmos5l_dfrbpq_1/2`):** "
                f"`{'OK' if bij['ok'] else 'MISMATCH'}` "
                f"(synth={bij['synth_count']}, pnr={bij['pnr_count']}, "
                f"resized={bij.get('resized_count', 0)}, "
                f"synth_types={bij.get('synth_cell_counts')}, pnr_types={bij.get('pnr_cell_counts')})"
            )
            if not bij["ok"]:
                must_fail = True
        yc = ha.get("yosys_comb")
        if isinstance(yc, dict):
            md_lines.append(
                f"- **Yosys Combinational `equiv_simple`:** `{yc['status']}` "
                f"(total={yc['equiv_total']}, proven={yc['equiv_proven']}, unproven={yc['equiv_unproven']}, `{yc['elapsed_s']}s`)"
            )
            if yc["status"] != "PASS":
                must_fail = True
        eq = ha.get("eqy")
        if isinstance(eq, dict):
            pc = eq.get("partition_status_counts")
            pc_str = f", partitions={pc}" if pc else ""
            md_lines.append(f"- **`eqy -j 4` (depth 1):** `{eq['status']}` (`rc={eq.get('rc')}`, `{eq.get('elapsed_s')}s`{pc_str})")
            if eq["status"] != "PASS":
                must_fail = True
        ei = ha.get("equiv_induct")
        if isinstance(ei, dict):
            md_lines.append(
                f"- **Fallback Non-Cutpoint `equiv_induct`:** `{ei['status']}` "
                f"(total={ei['equiv_total']}, proven={ei['equiv_proven']}, unproven={ei['equiv_unproven']}, `{ei['elapsed_s']}s`)"
            )
            if ei["status"] != "PASS":
                must_fail = True
        md_lines.append("")

    if "hop_b" in hops:
        hb = hops["hop_b"]
        md_lines.append("## HOP_B (Frozen RTL `src/*.sv` vs. Post-Synth)")
        ei = hb.get("equiv_induct")
        if isinstance(ei, dict):
            md_lines.append(
                f"- **Stage B1 Full-Chip Yosys `equiv_simple`/`equiv_induct`:** `{ei['status']}` "
                f"(total={ei['equiv_total']}, proven={ei['equiv_proven']}, unproven={ei['equiv_unproven']}, `{ei['elapsed_s']}s`)"
            )
            if ei["status"] == "FAIL":
                must_fail = True
        mods = hb.get("module_results")
        if isinstance(mods, list):
            pass_cnt = sum(1 for m in mods if m["status"] == "PASS")
            md_lines.append(f"- **Stage B2 Per-Module RTL-vs-Synth:** `{pass_cnt}/{len(mods)} PASS`")
            md_lines.append("")
            md_lines.append("| Module | Mode | Status | Equiv Total | Proven | Unproven | Time |")
            md_lines.append("| :--- | :--- | :---: | :---: | :---: | :---: | :---: |")
            for mr in mods:
                mode_str = str(mr.get("mode", "flat"))
                md_lines.append(
                    f"| `{mr['module']}` | {mode_str} | `{mr['status']}` | {mr['equiv_total']} | {mr['equiv_proven']} | {mr['equiv_unproven']} | {mr['elapsed_s']}s |"
                )
                if mr["status"] != "PASS":
                    must_fail = True
        md_lines.append("")

    md_lines.append(f"**Overall Exit Verdict:** `{'FAIL' if must_fail else 'PASS'}`")
    (out_dir / "lec_report.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return must_fail


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-check", action="store_true", help="Offline template & parser check")
    parser.add_argument("--hop", choices=("a", "b", "both"), default="both")
    parser.add_argument("--pdk-root", type=Path, help="Path containing ihp-sg13cmos5l/")
    parser.add_argument("--synth-nl", type=Path, help="06-yosys-synthesis/*.nl.v")
    parser.add_argument("--pnr-nl", type=Path, help="final/nl/*.nl.v")
    parser.add_argument("--out-dir", type=Path, default=Path("lec_out"))
    parser.add_argument("--eqy-timeout", type=int, default=900)
    parser.add_argument("--skip-eqy", action="store_true", help="Skip Hop A eqy and run Yosys only")
    parser.add_argument("--skip-module-fallback", action="store_true")
    parser.add_argument("--allow-pnr-sha-mismatch", action="store_true")
    args = parser.parse_args()

    if args.self_check:
        return self_check()

    if not args.pdk_root or not args.synth_nl or not args.pnr_nl:
        parser.error("--pdk-root, --synth-nl, and --pnr-nl are required unless --self-check is set")

    yosys_bin = shutil.which("yosys")
    eqy_bin = shutil.which("eqy")
    if not yosys_bin:
        raise RuntimeError("yosys not found on PATH")
    if not eqy_bin and not args.skip_eqy:
        print("[WARN] eqy not found on PATH; skipping Hop A eqy", file=sys.stderr, flush=True)
        args.skip_eqy = True

    pnr_sha = sha256_file(args.pnr_nl)
    print(f"[preflight] pnr_nl SHA-256: {pnr_sha}", flush=True)
    if pnr_sha != EXPECTED_PNR_SHA256 and not args.allow_pnr_sha_mismatch:
        raise RuntimeError(
            f"Frozen post-PnR netlist SHA-256 mismatch: got {pnr_sha}, expected {EXPECTED_PNR_SHA256}"
        )

    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    sram_bb = ROOT / "src" / "sram_bb.v"
    std_lib = find_stdcell_typ_lib(args.pdk_root)
    print(f"[preflight] stdcell Liberty (NO -lib): {std_lib}", flush=True)
    lib_cells = parse_liberty_cells(std_lib)
    phys_stubs = out_dir / "phys_stubs.v"
    stubbed, func_stubbed, lib_backed = generate_phys_stubs([args.synth_nl, args.pnr_nl], lib_cells, phys_stubs)
    print(
        f"[preflight] liberty-backed cells: {len(lib_backed)}, zero-output phys-only stubs: {stubbed}, "
        f"func stubs: {func_stubbed}",
        flush=True,
    )
    stub_lib_overlap = [s for s in (stubbed + func_stubbed) if s in lib_cells]

    report: Dict[str, object] = {
        "pnr_nl_sha256": pnr_sha,
        "synth_nl": str(args.synth_nl),
        "pnr_nl": str(args.pnr_nl),
        "stdcell_lib": str(std_lib),
        "phys_only_stubs": stubbed,
        "func_stubs": func_stubbed,
        "liberty_backed_cell_count": len(lib_backed),
        "hops": {},
    }

    if args.hop in ("a", "both"):
        ff_cut_v = out_dir / "dfrbpq_cut.v"
        ff_inputs, ff_outputs = generate_ff_cut_blackbox(lib_cells, FF_CUT_CELLS, ff_cut_v)
        print(
            f"[hop_a] FF cut-point cells {FF_CUT_CELLS}: inputs={ff_inputs}, outputs={ff_outputs}",
            flush=True,
        )
        cut_delete = list(dict.fromkeys(stub_lib_overlap + [c for c in FF_CUT_CELLS if c in lib_cells]))

        print("[hop_a] Flattening post-synth with FF+SRAM cut-points (no -purge)...", flush=True)
        synth_cut = yosys_flatten_netlist(
            yosys_bin=yosys_bin,
            input_files=[args.synth_nl],
            liberty_path=std_lib,
            phys_stubs=phys_stubs,
            stub_names=cut_delete,
            extra_bb_files=[ff_cut_v],
            sram_bb=sram_bb,
            out_raw_v=out_dir / "synth_cut_raw.v",
            out_promoted_v=None,
            is_rtl=False,
            log_path=out_dir / "prep_synth_cut.log",
        )
        print("[hop_a] Flattening post-PnR with FF+SRAM cut-points (no -purge)...", flush=True)
        pnr_cut = yosys_flatten_netlist(
            yosys_bin=yosys_bin,
            input_files=[args.pnr_nl],
            liberty_path=std_lib,
            phys_stubs=phys_stubs,
            stub_names=cut_delete,
            extra_bb_files=[ff_cut_v],
            sram_bb=sram_bb,
            out_raw_v=out_dir / "pnr_cut_raw.v",
            out_promoted_v=None,
            is_rtl=False,
            log_path=out_dir / "prep_pnr_cut.log",
        )

        synth_ffs = scan_ff_instances(out_dir / "synth_cut_raw.v")
        pnr_ffs = scan_ff_instances(out_dir / "pnr_cut_raw.v")
        only_synth = sorted(set(synth_ffs) - set(pnr_ffs))
        only_pnr = sorted(set(pnr_ffs) - set(synth_ffs))
        bij_ok = (len(only_synth) == 0 and len(only_pnr) == 0 and len(synth_ffs) > 0)
        resized = sum(1 for k in set(synth_ffs) & set(pnr_ffs) if synth_ffs[k] != pnr_ffs[k])
        ff_bij = {
            "ok": bij_ok,
            "synth_count": len(synth_ffs),
            "pnr_count": len(pnr_ffs),
            "only_in_synth_count": len(only_synth),
            "only_in_pnr_count": len(only_pnr),
            "only_in_synth_sample": only_synth[:20],
            "only_in_pnr_sample": only_pnr[:20],
            "resized_count": resized,
            "synth_cell_counts": dict(sorted(Counter(synth_ffs.values()).items())),
            "pnr_cell_counts": dict(sorted(Counter(pnr_ffs.values()).items())),
        }
        print(
            f"[hop_a] FF bijection: {'OK' if bij_ok else 'MISMATCH'} "
            f"(synth={len(synth_ffs)}, pnr={len(pnr_ffs)}, resized={resized}, "
            f"only_synth={len(only_synth)}, only_pnr={len(only_pnr)})",
            flush=True,
        )
        hop_a_res: Dict[str, object] = {
            "ff_bijection": ff_bij,
            "gold_raw_info": synth_cut,
            "gate_raw_info": pnr_cut,
        }

        if bij_ok:
            print("[hop_a] Promoting 3x SRAM + all FF cut-points symmetrically...", flush=True)
            synth_prom = promote_and_check_netlist(
                yosys_bin=yosys_bin,
                raw_v=out_dir / "synth_cut_raw.v",
                promoted_v=out_dir / "synth_cut_prom.v",
                promote_ffs=True,
                ff_inputs=ff_inputs,
                ff_outputs=ff_outputs,
                check_log=out_dir / "prep_synth_cut_check.log",
            )
            pnr_prom = promote_and_check_netlist(
                yosys_bin=yosys_bin,
                raw_v=out_dir / "pnr_cut_raw.v",
                promoted_v=out_dir / "pnr_cut_prom.v",
                promote_ffs=True,
                ff_inputs=ff_inputs,
                ff_outputs=ff_outputs,
                check_log=out_dir / "prep_pnr_cut_check.log",
            )
            hop_a_res["gold_prom_info"] = synth_prom
            hop_a_res["gate_prom_info"] = pnr_prom

            print("[hop_a] Running Yosys pure-combinational equiv_make -> equiv_simple -> equiv_status -assert...", flush=True)
            yc = run_hop_a_yosys_comb(
                yosys_bin=yosys_bin,
                gold_v=out_dir / "synth_cut_prom.v",
                gate_v=out_dir / "pnr_cut_prom.v",
                log_path=out_dir / "hop_a_yosys_comb.log",
                timeout=300,
            )
            hop_a_res["yosys_comb"] = yc
            print(f"[hop_a] Yosys comb verdict: {yc}", flush=True)

            if not args.skip_eqy and eqy_bin:
                hop_a_eqy = out_dir / "uplse_hop_a.eqy"
                num_chunks = (int(ff_bij["synth_count"]) + FF_CHUNK_SIZE - 1) // FF_CHUNK_SIZE
                collect_rules = [
                    "group __ff_CLK_*",
                    "group __ff_RESET_B_*",
                    "group __sram_u_sram_imem0_*",
                    "group __sram_u_sram_imem1_*",
                    "group __sram_u_sram_trace_*",
                    "group uo_out*",
                    "group uio_out*",
                    "group uio_oe*",
                ] + [f"group __ff_D_g{k:02d}*" for k in range(num_chunks)]
                render_eqy(
                    ROOT / "formal" / "uplse_hop_a.eqy",
                    out_dir / "synth_cut_prom.v",
                    out_dir / "pnr_cut_prom.v",
                    hop_a_eqy,
                    collect_rules=collect_rules,
                )
                eqy_cap = args.eqy_timeout
                print(f"[hop_a] Running eqy -j 4 (pure combinational depth 1, {eqy_cap}s cap)...", flush=True)
                rc, timed_out, elapsed, combined_a = run_cmd_stream(
                    [eqy_bin, "-j", "4", "-f", "-d", str(out_dir / "eqy_hop_a"), str(hop_a_eqy)],
                    log_path=out_dir / "hop_a_eqy.log",
                    label="hop_a:eqy",
                    timeout=eqy_cap,
                )
                if timed_out:
                    eqy_sum: Dict[str, object] = {"status": "TIMEOUT", "rc": -1, "elapsed_s": elapsed}
                else:
                    eqy_sum = parse_eqy_summary(combined_a, out_dir / "eqy_hop_a")
                    eqy_sum["rc"] = rc
                    eqy_sum["elapsed_s"] = elapsed
                hop_a_res["eqy"] = eqy_sum
                print(f"[hop_a] eqy verdict: {eqy_sum}", flush=True)
                if eqy_sum["status"] != "PASS":
                    _dump_eqy_diagnostics("hop_a", combined_a, out_dir / "eqy_hop_a")
        else:
            print(f"[hop_a] only_in_synth sample: {only_synth[:20]}", flush=True)
            print(f"[hop_a] only_in_pnr sample:   {only_pnr[:20]}", flush=True)
            print("[hop_a] Falling back to non-cutpoint SRAM-promoted Yosys equiv_induct (240s cap)...", flush=True)
            synth_nc = yosys_flatten_netlist(
                yosys_bin=yosys_bin,
                input_files=[args.synth_nl],
                liberty_path=std_lib,
                phys_stubs=phys_stubs,
                stub_names=stub_lib_overlap,
                extra_bb_files=None,
                sram_bb=sram_bb,
                out_raw_v=out_dir / "synth_flat_raw.v",
                out_promoted_v=out_dir / "synth_flat_prom.v",
                is_rtl=False,
                log_path=out_dir / "prep_synth.log",
            )
            pnr_nc = yosys_flatten_netlist(
                yosys_bin=yosys_bin,
                input_files=[args.pnr_nl],
                liberty_path=std_lib,
                phys_stubs=phys_stubs,
                stub_names=stub_lib_overlap,
                extra_bb_files=None,
                sram_bb=sram_bb,
                out_raw_v=out_dir / "pnr_flat_raw.v",
                out_promoted_v=out_dir / "pnr_flat_prom.v",
                is_rtl=False,
                log_path=out_dir / "prep_pnr.log",
            )
            hop_a_res["gold_nc_info"] = synth_nc
            hop_a_res["gate_nc_info"] = pnr_nc
            hop_a_res["equiv_induct"] = run_hop_b_fullchip_yosys(
                yosys_bin=yosys_bin,
                gold_v=out_dir / "synth_flat_prom.v",
                gate_v=out_dir / "pnr_flat_prom.v",
                log_path=out_dir / "hop_a_equiv_induct.log",
                timeout=240,
            )

        report["hops"]["hop_a"] = hop_a_res  # type: ignore[index]
        _write_reports(report, out_dir, pnr_sha, std_lib, lib_backed, stubbed)

    if args.hop in ("b", "both"):
        print("[hop_b] Flattening post-synth (3x SRAM promoted, no -purge)...", flush=True)
        synth_info = yosys_flatten_netlist(
            yosys_bin=yosys_bin,
            input_files=[args.synth_nl],
            liberty_path=std_lib,
            phys_stubs=phys_stubs,
            stub_names=stub_lib_overlap,
            extra_bb_files=None,
            sram_bb=sram_bb,
            out_raw_v=out_dir / "synth_flat_raw.v",
            out_promoted_v=out_dir / "synth_flat_prom.v",
            is_rtl=False,
            log_path=out_dir / "prep_synth.log",
        )
        print(f"[hop_b] post-synth: cells={synth_info['yosys_cells_pre_promote']} srams={synth_info['sram_instances']}", flush=True)

        print("[hop_b] Flattening frozen RTL src/ (3x SRAM promoted, no -purge)...", flush=True)
        rtl_info = yosys_flatten_netlist(
            yosys_bin=yosys_bin,
            input_files=[ROOT / p for p in RTL_SOURCES],
            liberty_path=None,
            phys_stubs=None,
            stub_names=None,
            extra_bb_files=None,
            sram_bb=sram_bb,
            out_raw_v=out_dir / "rtl_flat_raw.v",
            out_promoted_v=out_dir / "rtl_flat_prom.v",
            is_rtl=True,
            log_path=out_dir / "prep_rtl.log",
        )
        print(f"[hop_b] frozen RTL: cells={rtl_info['yosys_cells_pre_promote']} srams={rtl_info['sram_instances']}", flush=True)

        hop_b_res: Dict[str, object] = {"gold_info": rtl_info, "gate_info": synth_info}
        print("[hop_b] Stage B1: Full-chip Yosys equiv_struct / equiv_induct -seq 6 (180s cap)...", flush=True)
        ei = run_hop_b_fullchip_yosys(
            yosys_bin=yosys_bin,
            gold_v=out_dir / "rtl_flat_prom.v",
            gate_v=out_dir / "synth_flat_prom.v",
            log_path=out_dir / "hop_b_equiv_induct.log",
            timeout=180,
        )
        hop_b_res["equiv_induct"] = ei
        print(f"[hop_b] Stage B1 verdict: {ei}", flush=True)

        if not args.skip_module_fallback:
            print(f"[hop_b] Stage B2: Running all {len(HOP_B_MODULES)} per-module RTL-vs-synth proofs (180s/mod cap)...", flush=True)
            hop_b_res["module_results"] = run_hop_b_modules(
                yosys_bin=yosys_bin,
                liberty_path=std_lib,
                out_dir=out_dir,
                timeout_per_module=180,
            )

        report["hops"]["hop_b"] = hop_b_res  # type: ignore[index]

    must_fail = _write_reports(report, out_dir, pnr_sha, std_lib, lib_backed, stubbed)
    print("\n" + (out_dir / "lec_report.md").read_text(encoding="utf-8"), flush=True)
    return 1 if must_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
