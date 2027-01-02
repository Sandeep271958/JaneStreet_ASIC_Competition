#!/usr/bin/env python3
"""
`pe_trace` 2 KB RLE CAPTURE Dumper & PulseView / VCD Exporter (`tools/trace_dump.py`).

Decodes 32-bit `u_sram_trace` RLE records written by `src/pe_trace.sv:478`:
    word[31:30] = trig_src (2'b00 = edge/trig, 2'b01 = Core 0 @TRACE,
                            2'b10 = Core 1 @TRACE, 2'b11 = delta overflow)
    word[29:16] = delta    (14-bit hold cycles since previous record)
    word[15:0]  = trace_bus ({uo_out[7:2], ui_in_sync1[5:4], uio_in_sync1[7:0]})

Exports:
  - IEEE 1364 VCD (`export_vcd`, `$timescale 1ps`, exact rational 60 MHz timestamps,
    16 1-bit probes + 2-bit `trace_mark` bus for `@TRACE` markers).
  - Standard PulseView / sigrok `srzip` v2 archive (`export_sr`, `version="2"`,
    INI `metadata`, chunked little-endian `uint16` `logic-1-1`, 4 MiB chunk cap).
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

DEFAULT_PROBE_NAMES: Tuple[str, ...] = (
    "uio_0",
    "uio_1",
    "uio_2",
    "uio_3",
    "uio_4",
    "uio_5",
    "uio_6",
    "uio_7",
    "proto_in_0",
    "proto_in_1",
    "uo_2",
    "uo_3",
    "uo_4",
    "uo_5",
    "uo_6",
    "uo_7",
)

SR_CHUNK_BYTES = 4 * 1024 * 1024  # 4 MiB chunk cap (2M uint16 samples)


def decode_rle_word(word: int) -> Tuple[int, int, int]:
    """Decode one 32-bit `pe_trace` record into `(trig_src, delta, trace_bus)`."""
    w = int(word) & 0xFFFF_FFFF
    return ((w >> 30) & 0x3, (w >> 16) & 0x3FFF, w & 0xFFFF)


def unwrap_rle_records(
    raw_words: Sequence[int],
    wr_ptr: int,
    wrapped: bool,
    full: bool,
) -> List[Tuple[int, int, int]]:
    """
    Return chronological `(trig_src, delta, trace_bus)` tuples from raw SRAM contents.

    - If `wrapped` is False: records sit in `[0 .. count-1]` where `count = len(raw_words)`
      if `full and wr_ptr == 0` else `wr_ptr`.
    - If `wrapped` is True: circular wrap — oldest entry is at `wr_ptr % n`,
      newest entry is at `(wr_ptr - 1) % n`.
    """
    n = len(raw_words)
    if n == 0:
        return []
    ptr = int(wr_ptr) % n
    if wrapped:
        ordered = [raw_words[(ptr + i) % n] for i in range(n)]
    else:
        count = n if (full and ptr == 0) else min(ptr, n)
        ordered = list(raw_words[:count])
    return [decode_rle_word(w) for w in ordered]


def expand_rle_to_samples(
    records: Sequence[Tuple[int, int, int]],
    tail_cycles: int = 16,
) -> Tuple[List[int], List[int]]:
    """
    Expand RLE `(trig_src, delta, trace_bus)` records into dense per-cycle samples.

    Timing rule (matching `src/pe_trace.sv:478-508`):
      - `record[0]` appears at `t = 0`.
      - For each `i >= 1`, `val_{i-1}` holds for `delta_i` additional cycles
        (total hold `delta_i + 1` cycles), then `val_i` is emitted.
      - Append `tail_cycles` samples of the final `trace_bus` value so decoders
        (e.g., sigrok-cli `i2c`) observe stable final bus levels.

    Returns `(bus_samples, mark_samples)`.
    """
    if not records:
        return [], []
    bus_samples: List[int] = []
    mark_samples: List[int] = []

    prev_src, _prev_delta, prev_val = records[0]
    bus_samples.append(prev_val & 0xFFFF)
    mark_samples.append(prev_src & 0x3)

    for src, delta, val in records[1:]:
        if delta > 0:
            bus_samples.extend([prev_val & 0xFFFF] * int(delta))
            mark_samples.extend([0] * int(delta))
        bus_samples.append(val & 0xFFFF)
        mark_samples.append(src & 0x3)
        prev_val = val

    if tail_cycles > 0:
        bus_samples.extend([prev_val & 0xFFFF] * int(tail_cycles))
        mark_samples.extend([0] * int(tail_cycles))

    return bus_samples, mark_samples


def _resolve_probe_names(probe_names: Optional[Sequence[str] | Dict[int, str]]) -> List[str]:
    names = list(DEFAULT_PROBE_NAMES)
    if probe_names is None:
        return names
    if isinstance(probe_names, dict):
        for idx, name in probe_names.items():
            if 0 <= int(idx) < 16:
                names[int(idx)] = str(name)
        return names
    for idx, name in enumerate(probe_names[:16]):
        names[idx] = str(name)
    return names


def _format_samplerate(clk_hz: int) -> str:
    if clk_hz % 1_000_000 == 0:
        return f"{clk_hz // 1_000_000} MHz"
    if clk_hz % 1_000 == 0:
        return f"{clk_hz // 1_000} kHz"
    return f"{clk_hz} Hz"


def _cycle_to_ps(cycle: int, clk_hz: int) -> int:
    """Exact rational conversion from clock cycle index to picoseconds (round-nearest)."""
    return (cycle * 1_000_000_000_000 + (clk_hz // 2)) // clk_hz


def export_vcd(
    records: Sequence[Tuple[int, int, int]],
    out_path: str | Path,
    *,
    clk_hz: int = 60_000_000,
    probe_names: Optional[Sequence[str] | Dict[int, str]] = None,
    tail_cycles: int = 16,
) -> Path:
    """Export decoded RLE records to IEEE 1364 VCD (`$timescale 1ps`)."""
    names = _resolve_probe_names(probe_names)
    bus_samples, mark_samples = expand_rle_to_samples(records, tail_cycles=tail_cycles)
    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    # Single-char printable ASCII identifiers '!' .. '0' for 16 probes, 'M' for 2-bit trace_mark
    ids = [chr(33 + i) for i in range(16)]
    mark_id = "M"

    lines: List[str] = [
        "$version U-PLSE pe_trace dump $end",
        "$timescale 1ps $end",
        "$scope module uplse_trace $end",
    ]
    for i in range(16):
        lines.append(f"$var wire 1 {ids[i]} {names[i]} $end")
    lines.append(f"$var wire 2 {mark_id} trace_mark $end")
    lines.append("$upscope $end")
    lines.append("$enddefinitions $end")

    if bus_samples:
        lines.append("#0")
        lines.append("$dumpvars")
        v0 = bus_samples[0]
        m0 = mark_samples[0]
        for i in range(16):
            lines.append(f"{(v0 >> i) & 1}{ids[i]}")
        lines.append(f"b{m0:02b} {mark_id}")
        lines.append("$end")
        prev_v = v0
        prev_m = m0
        for cyc in range(1, len(bus_samples)):
            v = bus_samples[cyc]
            m = mark_samples[cyc]
            if v == prev_v and m == prev_m:
                continue
            lines.append(f"#{_cycle_to_ps(cyc, clk_hz)}")
            diff = v ^ prev_v
            for i in range(16):
                if (diff >> i) & 1:
                    lines.append(f"{(v >> i) & 1}{ids[i]}")
            if m != prev_m:
                lines.append(f"b{m:02b} {mark_id}")
            prev_v = v
            prev_m = m
        lines.append(f"#{_cycle_to_ps(len(bus_samples), clk_hz)}")

    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return dest


def export_sr(
    records: Sequence[Tuple[int, int, int]],
    out_path: str | Path,
    *,
    clk_hz: int = 60_000_000,
    probe_names: Optional[Sequence[str] | Dict[int, str]] = None,
    tail_cycles: int = 16,
) -> Path:
    """Export decoded RLE records to a standard PulseView / sigrok `srzip` v2 archive."""
    names = _resolve_probe_names(probe_names)
    bus_samples, _mark_samples = expand_rle_to_samples(records, tail_cycles=tail_cycles)
    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    meta_lines = [
        "[global]",
        "sigrok version=0.5.2",
        "",
        "[device 1]",
        "capturefile=logic-1",
        "total probes=16",
        f"samplerate={_format_samplerate(clk_hz)}",
        "total analog=0",
    ]
    for i, nm in enumerate(names, start=1):
        meta_lines.append(f"probe{i}={nm}")
    meta_lines.append("unitsize=2")
    metadata_text = "\n".join(meta_lines) + "\n"

    raw = bytearray()
    for v in bus_samples:
        vv = v & 0xFFFF
        raw.append(vv & 0xFF)
        raw.append((vv >> 8) & 0xFF)

    with zipfile.ZipFile(dest, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("version", "2")
        zf.writestr("metadata", metadata_text)
        if not raw:
            zf.writestr("logic-1-1", b"")
        else:
            chunk_idx = 1
            for off in range(0, len(raw), SR_CHUNK_BYTES):
                zf.writestr(f"logic-1-{chunk_idx}", bytes(raw[off : off + SR_CHUNK_BYTES]))
                chunk_idx += 1
    return dest


def _load_capture_json(path: Path) -> Tuple[List[int], int, bool, bool, int, Optional[Dict[int, str]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    words = [int(w, 0) if isinstance(w, str) else int(w) for w in data["words"]]
    wr_ptr = int(data.get("wr_ptr", len(words)))
    wrapped = bool(data.get("wrapped", False))
    full = bool(data.get("full", False))
    clk_hz = int(data.get("clk_hz", 60_000_000))
    pnames_raw = data.get("probe_names")
    pnames = {int(k): str(v) for k, v in pnames_raw.items()} if isinstance(pnames_raw, dict) else None
    return words, wr_ptr, wrapped, full, clk_hz, pnames


def main() -> int:
    ap = argparse.ArgumentParser(description="Export U-PLSE pe_trace 2 KB RLE dumps to VCD / PulseView .sr")
    ap.add_argument("input", type=Path, help="JSON dump ({words, wr_ptr, wrapped, full[, clk_hz, probe_names]})")
    ap.add_argument("--vcd", type=Path, default=None, help="Output VCD path")
    ap.add_argument("--sr", type=Path, default=None, help="Output PulseView .sr (srzip v2) path")
    ap.add_argument("--clk-hz", type=int, default=None, help="Override samplerate in Hz (default 60 MHz)")
    ap.add_argument("--tail-cycles", type=int, default=16, help="Stable tail cycles appended after final record")
    args = ap.parse_args()

    if args.vcd is None and args.sr is None:
        print("Error: specify at least one of --vcd or --sr", file=sys.stderr)
        return 2

    words, wr_ptr, wrapped, full, clk_hz_file, pnames = _load_capture_json(args.input)
    clk_hz = args.clk_hz if args.clk_hz is not None else clk_hz_file
    records = unwrap_rle_records(words, wr_ptr, wrapped, full)

    if args.vcd is not None:
        export_vcd(records, args.vcd, clk_hz=clk_hz, probe_names=pnames, tail_cycles=args.tail_cycles)
        print(f"[trace_dump] Wrote VCD: {args.vcd} ({len(records)} RLE records)")
    if args.sr is not None:
        export_sr(records, args.sr, clk_hz=clk_hz, probe_names=pnames, tail_cycles=args.tail_cycles)
        print(f"[trace_dump] Wrote SR : {args.sr} ({len(records)} RLE records)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
