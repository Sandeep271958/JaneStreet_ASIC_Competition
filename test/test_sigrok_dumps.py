#!/usr/bin/env python3
"""
Phase 2 T4.3 — Real-Hardware `sigrok-dumps` RX Replay Suite (`test_sigrok_dumps.py`).

Replays genuine, unmodified public-domain real-hardware captures from
`sigrokproject/sigrok-dumps` (see `test/fixtures/sigrok_dumps/ATTRIBUTION.md`)
directly into U-PLSE's physical RX pins (`uio_in`), passing through:
  - real 2-FF pad synchronizer (`uio_in_sync1_q`)
  - real hardware deglitcher (`PLSE_FILT = 0x01`, 2-stage filter)
  - real hardware signed-trim edge-resync RX CDR (`cdr_en=1` for UART)

Every test decodes the exact same committed `.sr` fixture live using unmodified
`sigrok-cli` to obtain ground truth (zero hardcoded shortcuts; missing `sigrok-cli`
fails loudly). All pre-silicon results are **simulated**.

Tests:
  1. `test_replay_real_spi_flash`:
       Macronix MX25L1605D JEDEC RDID `0x9F` (`25 MHz` LA capture replayed at
       `1/10x` = `2.5 MHz` / `24` `60 MHz` clks per sample) -> dual-core concurrent
       MOSI (Core 0) + MISO (Core 1) passive RX matching `sigrok-cli` (`[0x9F, 0xFF, 0xFF, 0xFF]`
       and `[0x00, 0xC2, 0x20, 0x15]`).
  2. `test_replay_real_i2c_bus`:
       Dallas DS1307 RTC (`200 kHz` LA capture, **1:1 real-time** = `300` `60 MHz`
       clks/sample) -> passive I2C RX sniffer capturing 2 complete Write (`2 B`) +
       Repeated-Start Read (`8 B`) transactions (w/ ACKs and trailing NACKs =
       **20 real bytes**) matching `sigrok-cli`.
  3. `test_replay_real_uart_cdr`:
       Olimex STM32-H103 `115,200` baud 8N1 (`1 MHz` LA capture, **1:1 real-time** =
       `60` `60 MHz` clks/sample) -> UART RX with `PLSE_FILT=0x01` + `cdr_en=1`
       recovering all **42 real-world bytes** (`b"Hello World!\\r\\n" * 3`) matching `sigrok-cli`.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))

import pasm
import verilator_harness
from sim_golden import RegAddr, pack_plse_cfg, pack_wrap_end, pack_wrap_target

FIXTURES_DIR = ROOT / "test" / "fixtures" / "sigrok_dumps"
SYS_CLK_HZ = 60_000_000


# ---------------------------------------------------------------------------
# Pure-Python `.sr` Parser & Unmodified `sigrok-cli` Ground-Truth Decoder
# ---------------------------------------------------------------------------
def load_sr_fixture(path: Path) -> Tuple[int, Dict[str, int], bytes]:
    """Read a sigrok `.sr` ZIP file returning (samplerate_hz, {probe_name: bit_idx}, raw_samples)."""
    with zipfile.ZipFile(path) as z:
        meta_txt = z.read("metadata").decode("utf-8", errors="replace")
        sr_hz = 0
        unitsize = 1
        probes: Dict[str, int] = {}
        for line in meta_txt.splitlines():
            line = line.strip()
            if "=" not in line:
                continue
            k, v = (part.strip() for part in line.split("=", 1))
            if k == "samplerate":
                m = re.match(r"(\d+(?:\.\d+)?)\s*(hz|khz|mhz|ghz)?", v, re.IGNORECASE)
                assert m, f"Unrecognized samplerate: {v}"
                mult = {"": 1, "hz": 1, "khz": 1_000, "mhz": 1_000_000, "ghz": 1_000_000_000}
                sr_hz = int(round(float(m.group(1)) * mult[(m.group(2) or "").lower()]))
            elif k == "unitsize":
                unitsize = int(v)
            elif k.startswith("probe"):
                idx_s = k[5:]
                if idx_s.isdigit():
                    probes[v] = int(idx_s) - 1
        assert unitsize == 1, f"Expected unitsize=1 in {path.name}, got {unitsize}"
        # Support both sigrok 0.2.0 (`logic-1`) and 0.4+/0.5+ (`logic-1-1`, `logic-1-2`, ...)
        logic_names = sorted(
            [n for n in z.namelist() if re.match(r"^logic-1(-\d+)?$", n)],
            key=lambda s: int(s.split("-")[-1]) if s.count("-") == 2 else 0,
        )
        assert logic_names, f"No logic-* data stream in {path.name}: {z.namelist()}"
        raw = b"".join(z.read(n) for n in logic_names)
    return sr_hz, probes, raw


def run_sigrok_sr(sr_path: Path, decoders: str, annotations: str | None = None) -> str:
    exe = shutil.which("sigrok-cli")
    if not exe:
        raise RuntimeError(
            "sigrok-cli is required for T4.3 real-hardware sigrok-dumps verification but was not found on PATH."
        )
    cmd = [exe, "-i", str(sr_path), "-P", decoders]
    if annotations:
        cmd.extend(["-A", annotations])
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"sigrok-cli failed (rc={proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc.stdout


# ---------------------------------------------------------------------------
# Lightweight Native Verilator Helpers
# ---------------------------------------------------------------------------
def _step(dut: verilator_harness.VerilatorDut, rst_n: int, ena: int, ui_in: int, uio_in: int) -> Tuple[int, int, int]:
    dut.rst_n = rst_n & 1
    dut.ena = ena & 1
    dut.ui_in = ui_in & 0xFF
    dut.uio_in = uio_in & 0xFF
    dut._lib.sim_step_clock(dut._handle, dut.rst_n, dut.ena, dut.ui_in, dut.uio_in)
    return dut.read_outputs()


def _reset(dut: verilator_harness.VerilatorDut) -> None:
    for _ in range(8):
        _step(dut, 0, 1, 0x01, 0x00)
    for _ in range(4):
        _step(dut, 1, 1, 0x01, 0x00)


def _spi_xfer(
    dut: verilator_harness.VerilatorDut,
    tx_bytes: Sequence[int],
    uio_fn,
    clks_per_half: int = 4,
) -> List[int]:
    rx: List[int] = []
    for _ in range(clks_per_half):
        _step(dut, 1, 1, 0x00, uio_fn())
    for b in tx_bytes:
        rb = 0
        for bi in range(7, -1, -1):
            mosi = (b >> bi) & 1
            uo = 0
            for _ in range(clks_per_half):
                uo, _, _ = _step(dut, 1, 1, mosi << 2, uio_fn())
            rb = (rb << 1) | (uo & 1)
            for _ in range(clks_per_half):
                _step(dut, 1, 1, (mosi << 2) | 0b010, uio_fn())
        rx.append(rb)
    for _ in range(clks_per_half):
        _step(dut, 1, 1, 0x01, uio_fn())
    return rx


def _spi_write(dut: verilator_harness.VerilatorDut, addr: int, val: int, nbytes: int, uio_val: int = 0x00) -> None:
    _spi_xfer(dut, [0x40 | (addr & 0x3F)] + [(val >> (8 * i)) & 0xFF for i in range(nbytes)], lambda: uio_val)


def _spi_read(dut: verilator_harness.VerilatorDut, addr: int, nbytes: int, uio_fn=None) -> int:
    fn = uio_fn if uio_fn is not None else (lambda: 0x00)
    rx = _spi_xfer(dut, [addr & 0x3F] + [0x00] * nbytes, fn)
    out = 0
    for i in range(nbytes):
        out |= rx[1 + i] << (8 * i)
    return out


def _spi_load_prog(dut: verilator_harness.VerilatorDut, words: Sequence[int], core_id: int, uio_val: int = 0x00) -> None:
    addr_reg = RegAddr.CORE0_MEM_ADDR if core_id == 0 else RegAddr.CORE1_MEM_ADDR
    _spi_write(dut, addr_reg, 0, 2, uio_val=uio_val)
    payload = [(0b10 << 6) | ((core_id & 1) << 5)]
    for w in words:
        payload.extend([w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0xFF, (w >> 24) & 0xFF])
    _spi_xfer(dut, payload, lambda: uio_val)


# ---------------------------------------------------------------------------
# 1. Real-Hardware SPI Flash Replay (Macronix MX25L1605D JEDEC RDID 0x9F)
# ---------------------------------------------------------------------------
def test_replay_real_spi_flash(lib_path: Path) -> None:
    sr_path = FIXTURES_DIR / "spi_mx25l1605d_0x9f.sr"
    sr_hz, probes, raw = load_sr_fixture(sr_path)
    assert sr_hz == 25_000_000, f"Unexpected SPI samplerate: {sr_hz}"

    # Ground truth directly from unmodified sigrok-cli on the real capture
    gt_mosi_txt = run_sigrok_sr(sr_path, "spi:cs=CS#:miso=MISO:clk=CLK:mosi=MOSI", annotations="spi=mosi-data")
    gt_miso_txt = run_sigrok_sr(sr_path, "spi:cs=CS#:miso=MISO:clk=CLK:mosi=MOSI", annotations="spi=miso-data")
    gt_mosi = [int(x, 16) for x in re.findall(r"spi-1:\s*([0-9A-Fa-f]{2})\b", gt_mosi_txt)]
    gt_miso = [int(x, 16) for x in re.findall(r"spi-1:\s*([0-9A-Fa-f]{2})\b", gt_miso_txt)]
    assert gt_mosi == [0x9F, 0xFF, 0xFF, 0xFF], f"Unexpected real SPI MOSI GT: {[hex(x) for x in gt_mosi]}"
    assert gt_miso == [0x00, 0xC2, 0x20, 0x15], f"Unexpected real SPI MISO GT: {[hex(x) for x in gt_miso]}"

    b_cs, b_miso, b_clk, b_mosi = probes["CS#"], probes["MISO"], probes["CLK"], probes["MOSI"]
    # Pack onto U-PLSE uio_in[3:0]: [0]=MOSI, [1]=SCLK, [2]=CS#, [3]=MISO
    def map_uio(sample: int) -> int:
        cs = (sample >> b_cs) & 1
        mi = (sample >> b_miso) & 1
        ck = (sample >> b_clk) & 1
        mo = (sample >> b_mosi) & 1
        return (mi << 3) | (cs << 2) | (ck << 1) | mo

    # Core 0 sniffs MOSI (uio[0]), Core 1 sniffs MISO (uio[3]); both gate on absolute GPIO 2 (CS#==0)
    # & rising absolute GPIO 1 (SCLK) because WAIT PIN offsets by IN_BASE while WAIT GPIO does not.
    # Push 16-bit words (2 bytes/word) -> 4 bytes = 2 words, zero FIFO overflow!
    asm_mosi = """
    .origin 0
        WAIT 0 GPIO 2           ; CS# active low (uio[2])
    .wrap_target
        WAIT 0 GPIO 1           ; SCLK low (uio[1])
        WAIT 1 GPIO 1           ; SCLK rising edge (uio[1])
        IN   PINS, 1            ; Sample MOSI (IN_BASE=0 -> uio[0])
    .wrap
    """
    asm_miso = """
    .origin 0
        WAIT 0 GPIO 2           ; CS# active low (uio[2])
    .wrap_target
        WAIT 0 GPIO 1           ; SCLK low (uio[1])
        WAIT 1 GPIO 1           ; SCLK rising edge (uio[1])
        IN   PINS, 1            ; Sample MISO (IN_BASE=3 -> uio[3])
    .wrap
    """
    prog0 = pasm.assemble(asm_mosi)
    prog1 = pasm.assemble(asm_miso)

    dut = verilator_harness.VerilatorDut(lib_path)
    try:
        idle_uio = map_uio(raw[0])
        _reset(dut)
        _spi_load_prog(dut, prog0.to_contiguous_words(), 0, uio_val=idle_uio)
        _spi_load_prog(dut, prog1.to_contiguous_words(), 1, uio_val=idle_uio)

        # Core 0: IN_BASE=0 (uio[0]=MOSI), MSB-first, autopush=16, 2-stage deglitcher PLSE_FILT=0x01
        _spi_write(dut, RegAddr.CORE0_DIV_INT, 1, 2, uio_val=idle_uio)
        _spi_write(dut, RegAddr.CORE0_PIN_BASE, (0 << 10) | (10 << 5) | 10, 2, uio_val=idle_uio)
        _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog0.wrap_target), 2, uio_val=idle_uio)
        _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog0.wrap_end), 2, uio_val=idle_uio)
        _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, (1 << 11) | (16 << 5) | 16, 2, uio_val=idle_uio)
        _spi_write(dut, RegAddr.CORE0_PLSE_FILT, 0x01, 1, uio_val=idle_uio)  # 2-stage deglitcher ON

        # Core 1: IN_BASE=3 (uio[3]=MISO), MSB-first, autopush=16, 2-stage deglitcher PLSE_FILT=0x01
        _spi_write(dut, RegAddr.CORE1_DIV_INT, 1, 2, uio_val=idle_uio)
        _spi_write(dut, RegAddr.CORE1_PIN_BASE, (3 << 10) | (12 << 5) | 12, 2, uio_val=idle_uio)
        _spi_write(dut, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(prog1.wrap_target), 2, uio_val=idle_uio)
        _spi_write(dut, RegAddr.CORE1_WRAP_END, pack_wrap_end(prog1.wrap_end), 2, uio_val=idle_uio)
        _spi_write(dut, RegAddr.CORE1_SHIFT_CTRL, (1 << 11) | (16 << 5) | 16, 2, uio_val=idle_uio)
        _spi_write(dut, RegAddr.CORE1_PLSE_FILT, 0x01, 1, uio_val=idle_uio)  # 2-stage deglitcher ON

        _spi_write(dut, RegAddr.SYS_CTRL, 0x03, 1, uio_val=idle_uio)  # Enable both cores concurrently
        for _ in range(12):
            _step(dut, 1, 1, 0x01, idle_uio)

        # Replay at 1/10th wall-clock rate (2.5 MHz sample replay = 24 60 MHz clks per 25 MHz sample)
        clks_per_sample = 24
        for s in raw:
            u = map_uio(s)
            for _ in range(clks_per_sample):
                _step(dut, 1, 1, 0x01, u)
        for _ in range(30):
            _step(dut, 1, 1, 0x01, idle_uio)

        w0_a = _spi_read(dut, RegAddr.CORE0_RX_FIFO, 2)
        w0_b = _spi_read(dut, RegAddr.CORE0_RX_FIFO, 2)
        w1_a = _spi_read(dut, RegAddr.CORE1_RX_FIFO, 2)
        w1_b = _spi_read(dut, RegAddr.CORE1_RX_FIFO, 2)
        got_mosi = [(w0_a >> 8) & 0xFF, w0_a & 0xFF, (w0_b >> 8) & 0xFF, w0_b & 0xFF]
        got_miso = [(w1_a >> 8) & 0xFF, w1_a & 0xFF, (w1_b >> 8) & 0xFF, w1_b & 0xFF]
        assert got_mosi == gt_mosi, f"Real SPI MOSI mismatch: got={[hex(x) for x in got_mosi]}, gt={[hex(x) for x in gt_mosi]}"
        assert got_miso == gt_miso, f"Real SPI MISO mismatch: got={[hex(x) for x in got_miso]}, gt={[hex(x) for x in gt_miso]}"
        print(
            f"[PASS] sigrok-dumps SPI MX25L1605D (dual-core, 2-FF+deglitch, 2.5 MHz replay): "
            f"MOSI={[f'0x{x:02X}' for x in got_mosi]}, MISO={[f'0x{x:02X}' for x in got_miso]}"
        )
    finally:
        dut.close()


# ---------------------------------------------------------------------------
# 2. Real-Hardware I2C RTC Replay (Dallas DS1307, 1:1 Real-Time @ 200 kHz)
# ---------------------------------------------------------------------------
def _parse_sigrok_i2c_txns(txt: str) -> List[List[Tuple[int, int]]]:
    """Parse sigrok-cli `i2c` output into per-segment list of (byte, ack_bit) tuples (0=ACK, 1=NACK)."""
    segments: List[List[Tuple[int, int]]] = []
    cur: List[Tuple[int, int]] = []
    pending_byte: int | None = None
    for line in txt.splitlines():
        if "Start repeat" in line:
            if cur:
                segments.append(cur)
                cur = []
            pending_byte = None
        elif re.search(r"\bStart\b", line):
            if cur:
                segments.append(cur)
                cur = []
            pending_byte = None
        elif re.search(r"\bStop\b", line):
            if cur:
                segments.append(cur)
                cur = []
            pending_byte = None
        else:
            m_addr = re.search(r"Address (write|read):\s*([0-9A-Fa-f]{2})", line)
            if m_addr:
                rw = 0 if m_addr.group(1) == "write" else 1
                pending_byte = ((int(m_addr.group(2), 16) << 1) | rw) & 0xFF
            else:
                m_data = re.search(r"Data (?:write|read):\s*([0-9A-Fa-f]{2})", line)
                if m_data:
                    pending_byte = int(m_data.group(1), 16)
                elif "NACK" in line and pending_byte is not None:
                    cur.append((pending_byte, 1))
                    pending_byte = None
                elif "ACK" in line and pending_byte is not None:
                    cur.append((pending_byte, 0))
                    pending_byte = None
    if cur:
        segments.append(cur)
    return segments


def _replay_i2c_segment(
    dut: verilator_harness.VerilatorDut,
    prog_words: Sequence[int],
    wrap_t: int,
    wrap_e: int,
    samples: Sequence[int],
    b_scl: int,
    b_sda: int,
    expected: Sequence[Tuple[int, int]],
    clks_per_sample: int,
) -> List[Tuple[int, int]]:
    def map_uio(s: int) -> int:
        return (((s >> b_scl) & 1) << 1) | ((s >> b_sda) & 1)

    _reset(dut)
    _spi_load_prog(dut, prog_words, 0, uio_val=0x03)
    _spi_write(dut, RegAddr.CORE0_DIV_INT, 1, 2, uio_val=0x03)
    _spi_write(dut, RegAddr.CORE0_PIN_BASE, (0 << 10) | (10 << 5) | 10, 2, uio_val=0x03)  # IN_BASE=0 (SDA)
    _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(wrap_t), 2, uio_val=0x03)
    _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(wrap_e), 2, uio_val=0x03)
    _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, 16, 2, uio_val=0x03)  # MSB-first, manual PUSH
    _spi_write(dut, RegAddr.CORE0_PLSE_FILT, 0x01, 1, uio_val=0x03)  # 2-stage deglitcher ON
    _spi_write(dut, RegAddr.SYS_CTRL, 0x01, 1, uio_val=0x03)

    # Idle (SCL=1, SDA=1) so core settles cleanly onto WAIT 0 PIN 0 (START)
    for _ in range(20):
        _step(dut, 1, 1, 0x01, 0x03)

    captured: List[Tuple[int, int]] = []
    # Stream exact 1:1 real-time samples (300 clks/sample @ 200 kHz -> 60 MHz), draining RX_FIFO when ready
    total_clks = len(samples) * clks_per_sample
    c = 0

    def next_uio() -> int:
        nonlocal c
        s_idx = min(c // clks_per_sample, len(samples) - 1)
        c += 1
        return map_uio(samples[s_idx])

    next_poll = 1500
    while c < total_clks:
        if len(captured) < len(expected) and c >= next_poll:
            st = _spi_read(dut, RegAddr.SYS_STATUS, 2, uio_fn=next_uio)
            if ((st >> 6) & 1) == 0:
                w = _spi_read(dut, RegAddr.CORE0_RX_FIFO, 2, uio_fn=next_uio)
                captured.append(((w >> 1) & 0xFF, w & 1))
            next_poll = c + 1500
            continue
        _step(dut, 1, 1, 0x01, next_uio())

    # Drain any remaining words in Core 0 RX FIFO
    while len(captured) < len(expected):
        st = _spi_read(dut, RegAddr.SYS_STATUS, 2)
        if ((st >> 6) & 1) != 0:
            break
        w = _spi_read(dut, RegAddr.CORE0_RX_FIFO, 2)
        captured.append(((w >> 1) & 0xFF, w & 1))
    return captured


def test_replay_real_i2c_bus(lib_path: Path) -> None:
    sr_path = FIXTURES_DIR / "i2c_ds1307_200khz.sr"
    sr_hz, probes, raw = load_sr_fixture(sr_path)
    assert sr_hz == 200_000, f"Unexpected I2C samplerate: {sr_hz}"
    clks_per_sample = SYS_CLK_HZ // sr_hz  # Exact 300 clks/sample (1:1 real-time!)

    gt_txt = run_sigrok_sr(sr_path, "i2c:scl=SCL:sda=SDA")
    segs = _parse_sigrok_i2c_txns(gt_txt)
    assert len(segs) == 14, f"Expected 14 I2C segments (7 complete W+Sr+R txns) from DS1307, got {len(segs)}:\n{gt_txt[:1000]}"
    gt_tx1_w, gt_tx1_r, gt_tx2_w, gt_tx2_r = segs[0], segs[1], segs[2], segs[3]
    assert [len(x) for x in segs[:4]] == [2, 8, 2, 8], (
        f"Unexpected segment lengths: {[len(x) for x in segs[:4]]}"
    )

    asm_i2c = """
    .origin 0
        WAIT 1 PIN 1            ; Ensure SCL=1
        WAIT 0 PIN 0            ; START / Sr (SDA falls while SCL=1)
    .wrap_target
        SET  X, 8               ; 8 data bits + 1 ACK/NACK bit
    bit_loop:
        WAIT 0 PIN 1            ; Wait SCL low
        WAIT 1 PIN 1            ; Rising SCL edge
        IN   PINS, 1            ; Sample SDA (2-FF synced + deglitched)
        JMP  X--, bit_loop
        PUSH BLOCK              ; Push 9-bit {byte[7:0], ack}
    .wrap
    """
    prog = pasm.assemble(asm_i2c)
    words = prog.to_contiguous_words()
    b_scl, b_sda = probes["SCL"], probes["SDA"]

    dut = verilator_harness.VerilatorDut(lib_path)
    try:
        # Sample 0 begins mid-transaction (`trigger2=0`), so replay the first 2 complete
        # Write (2 B) + Repeated-Start Read (8 B) transactions = 20 real-world bytes @ 1:1 200 kHz.
        got_tx1_w = _replay_i2c_segment(dut, words, prog.wrap_target, prog.wrap_end, raw[250:323], b_scl, b_sda, gt_tx1_w, clks_per_sample)
        assert got_tx1_w == gt_tx1_w, f"I2C DS1307 Tx1 W mismatch:\n  got={got_tx1_w}\n  gt ={gt_tx1_w}"

        got_tx1_r = _replay_i2c_segment(dut, words, prog.wrap_target, prog.wrap_end, raw[321:475], b_scl, b_sda, gt_tx1_r, clks_per_sample)
        assert got_tx1_r == gt_tx1_r, f"I2C DS1307 Tx1 R mismatch:\n  got={got_tx1_r}\n  gt ={gt_tx1_r}"

        got_tx2_w = _replay_i2c_segment(dut, words, prog.wrap_target, prog.wrap_end, raw[3545:3608], b_scl, b_sda, gt_tx2_w, clks_per_sample)
        assert got_tx2_w == gt_tx2_w, f"I2C DS1307 Tx2 W mismatch:\n  got={got_tx2_w}\n  gt ={gt_tx2_w}"

        got_tx2_r = _replay_i2c_segment(dut, words, prog.wrap_target, prog.wrap_end, raw[3606:3760], b_scl, b_sda, gt_tx2_r, clks_per_sample)
        assert got_tx2_r == gt_tx2_r, f"I2C DS1307 Tx2 R mismatch:\n  got={got_tx2_r}\n  gt ={gt_tx2_r}"

        fmt = lambda seq: " ".join(f"0x{b:02X}/{'N' if a else 'A'}" for b, a in seq)
        print("[PASS] sigrok-dumps I2C DS1307 (1:1 200 kHz, 2-FF+deglitch, 20/20 bytes):")
        print(f"       Tx1 : {fmt(got_tx1_w)}  Sr  {fmt(got_tx1_r)}")
        print(f"       Tx2 : {fmt(got_tx2_w)}  Sr  {fmt(got_tx2_r)}")
    finally:
        dut.close()


# ---------------------------------------------------------------------------
# 3. Real-Hardware UART Replay (STM32-H103 @ 115,200 baud, 1:1 + Deglitch + CDR)
# ---------------------------------------------------------------------------
def test_replay_real_uart_cdr(lib_path: Path) -> None:
    sr_path = FIXTURES_DIR / "uart_stm32_115200.sr"
    sr_hz, probes, raw = load_sr_fixture(sr_path)
    assert sr_hz == 1_000_000, f"Unexpected UART samplerate: {sr_hz}"
    clks_per_sample = SYS_CLK_HZ // sr_hz  # Exact 60 clks/sample (1:1 real-time!)

    gt_txt = run_sigrok_sr(sr_path, "uart:rx=TX:baudrate=115200:format=hex", annotations="uart=rx-data")
    gt_bytes = [int(x, 16) for x in re.findall(r"uart-1:\s*([0-9A-Fa-f]{2})\b", gt_txt)]
    assert bytes(gt_bytes) == b"Hello World!\r\n" * 3, f"Unexpected real UART GT: {bytes(gt_bytes)!r}"

    asm_uart_rx = """
    .origin 0
        WAIT 1 PIN 0            ; Idle HIGH
    .wrap_target
    start:
        WAIT 0 PIN 0            ; Start bit falling edge
        IN   PINS, 1
        IN   PINS, 1
        IN   PINS, 1
        IN   PINS, 1
        IN   PINS, 1
        IN   PINS, 1
        IN   PINS, 1
        IN   PINS, 1
        JMP  PIN, start         ; Stop bit check
    .wrap
    """
    prog = pasm.assemble(asm_uart_rx)
    b_tx = probes["TX"]
    bit_clks = int(round(SYS_CLK_HZ / 115200))  # 521 clks/bit (115,163 baud, +0.032% error)

    dut = verilator_harness.VerilatorDut(lib_path)
    try:
        _reset(dut)
        _spi_load_prog(dut, prog.to_contiguous_words(), 0, uio_val=0x01)
        _spi_write(dut, RegAddr.CORE0_DIV_INT, 520, 2, uio_val=0x01)
        _spi_write(dut, RegAddr.CORE0_DIV_FRAC, 213, 1, uio_val=0x01)  # 520.832 clks/bit = 115,200.3 baud
        _spi_write(dut, RegAddr.C0_PLSE_BIT_CLKS, bit_clks, 2, uio_val=0x01)
        _spi_write(dut, RegAddr.CORE0_PIN_BASE, (0 << 10) | (10 << 5) | 10, 2, uio_val=0x01)
        _spi_write(
            dut,
            RegAddr.CORE0_WRAP_TARGET,
            pack_wrap_target(prog.wrap_target, jmp_pin=0, cdr_en=True),
            2,
            uio_val=0x01,
        )
        _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end, 0), 2, uio_val=0x01)
        _spi_write(
            dut,
            RegAddr.CORE0_SHIFT_CTRL,
            (1 << 13) | (1 << 11) | (8 << 5) | 16,  # LSB-first, autopush=8
            2,
            uio_val=0x01,
        )
        _spi_write(dut, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(tx_fsm_en=False, rx_fsm_en=False, cdr_edge_mode=0), 2, uio_val=0x01)
        _spi_write(dut, RegAddr.CORE0_PLSE_FILT, 0x01, 1, uio_val=0x01)  # 2-stage deglitcher ON
        _spi_write(dut, RegAddr.SYS_CTRL, 0x01, 1, uio_val=0x01)

        # Idle high so core parks cleanly on WAIT 0 PIN 0
        for _ in range(1200):
            _step(dut, 1, 1, 0x01, 0x01)

        got_bytes: List[int] = []
        total_clks = len(raw) * clks_per_sample + 2000
        c = 0

        def next_pin() -> int:
            nonlocal c
            idx = c // clks_per_sample
            c += 1
            return ((raw[idx] >> b_tx) & 1) if idx < len(raw) else 1

        next_poll = 2400
        while c < total_clks:
            if c >= next_poll:
                st = _spi_read(dut, RegAddr.SYS_STATUS, 2, uio_fn=next_pin)
                if ((st >> 6) & 1) == 0:
                    w = _spi_read(dut, RegAddr.CORE0_RX_FIFO, 2, uio_fn=next_pin)
                    got_bytes.append((w >> 8) & 0xFF)
                next_poll = c + 2400
                continue
            _step(dut, 1, 1, 0x01, next_pin())

        # Drain trailing bytes
        while True:
            st = _spi_read(dut, RegAddr.SYS_STATUS, 2, uio_fn=lambda: 1)
            if ((st >> 6) & 1) != 0:
                break
            w = _spi_read(dut, RegAddr.CORE0_RX_FIFO, 2, uio_fn=lambda: 1)
            got_bytes.append((w >> 8) & 0xFF)

        assert got_bytes == gt_bytes, (
            f"Real UART STM32 mismatch:\n  got={bytes(got_bytes)!r} ({len(got_bytes)} B)\n"
            f"  gt ={bytes(gt_bytes)!r} ({len(gt_bytes)} B)"
        )
        print(
            f"[PASS] sigrok-dumps UART STM32-H103 (1:1 1 MHz, 2-FF+deglitch+CDR, {len(got_bytes)}/{len(gt_bytes)} B): "
            f"{bytes(got_bytes)!r}"
        )
    finally:
        dut.close()


def run_all() -> None:
    lib_path = verilator_harness.build_verilator_shared_lib()
    test_replay_real_spi_flash(lib_path)
    test_replay_real_i2c_bus(lib_path)
    test_replay_real_uart_cdr(lib_path)
    print("\nT4.3 sigrok-dumps Real-HW Replay Summary: TESTS=3 PASS=3 FAIL=0")


if __name__ == "__main__":
    run_all()
