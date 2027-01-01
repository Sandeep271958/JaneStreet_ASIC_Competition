#!/usr/bin/env python3
"""
Phase 2 T4.3 — Unmodified `sigrok-cli` VCD Protocol Oracle (`test_sigrok.py`).

Exports IEEE 1364 VCD pin waveforms with exact rational timestamps
(`ts = round(cyc * 1000 / 60 / timescale_ns)`, zero cumulative drift) and pipes
them into unmodified `sigrok-cli` (`libsigrokdecode`) decoders:

  RTL (Native Verilator, `python3 test/test_sigrok.py`):
    1. `uart` (`uart_tx.pasm`, 115,200 baud fractional divider)
    2. `spi` (Modes 0 & 3, 5.0 MHz SCLK, 3-byte full-duplex + Core 0 RX_FIFO check)
    3. `i2c` (Open-drain ~400 kHz Ctrl: START + 0x50 W + ACK + 0x42 + ACK + 0xA5 + ACK + STOP)
    4. `can` (ISO 11898-1 byte-aligned Std 11-bit CAN 2.0B, 1.000 Mbps, 5-bit stuff, HW CRC-15, ACK)
    5. `usb_signalling` + `usb_packet` (`usb_ls_tx.pasm`, 1.500 Mbps, NRZI LUT, stuff_n=6, HW CRC-16)
    6. `onewire_link` + `onewire_network` (Open-drain 1-Wire Reset/Presence + Match ROM + 64b ROM + CRC-8)

  Frozen Post-PnR Gate-Level Netlist (Cocotb 4-state Icarus, `GATES=yes SIM=icarus MODULE=test_sigrok`):
    1. `test_sigrok_uart_gl` (1.000 Mbps, 2 bytes "JS", zero X/Z check)
    2. `test_sigrok_spi_gl` (Mode 0, 2 bytes full-duplex, zero X/Z check + RX_FIFO check)

Note: Upstream `sigrok-cli` does NOT decode CAN-FD or MIPI I3C; this suite covers
only upstream-supported decoders. Missing `sigrok-cli` raises an error (never skips).
All pre-silicon results are **simulated**.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))
sys.path.insert(0, str(ROOT / "tools"))

import pasm
from linecode_verify import PRESETS
from sim_golden import (
    LineMode,
    PIN_UNMAPPED,
    RegAddr,
    compute_crc_reference,
    host_align_crc,
    pack_crc_ctrl,
    pack_plse_cfg,
    pack_wrap_end,
    pack_wrap_target,
)

try:
    import cocotb
    from cocotb.clock import Clock
    from cocotb.triggers import FallingEdge, RisingEdge

    HAS_COCOTB = True
except ImportError:
    HAS_COCOTB = False

PROGRAMS_DIR = ROOT / "assembler" / "programs"
SYS_CLK_HZ = 60_000_000


# ---------------------------------------------------------------------------
# Exact-Rational IEEE 1364 VCD Recorder & Unmodified `sigrok-cli` Runner
# ---------------------------------------------------------------------------
class VcdPinRecorder:
    """Records digital pin traces into compact IEEE 1364 VCD with zero drift."""

    def __init__(self, signal_names: Sequence[str], timescale_ns: int = 10) -> None:
        if timescale_ns not in (1, 10, 100, 1000):
            raise ValueError(f"Unsupported power-of-10 timescale_ns: {timescale_ns}")
        self.signal_names = list(signal_names)
        self.timescale_ns = timescale_ns
        self._syms = [chr(ord("!") + i) for i in range(len(self.signal_names))]
        self._cyc = 0
        self._events: List[Tuple[int, Tuple[int, ...]]] = []
        self._last_emitted: Optional[Tuple[int, ...]] = None
        self._pending_ts: Optional[int] = None
        self._pending_vals: Optional[Tuple[int, ...]] = None

    def _cyc_to_ts(self, cyc: int) -> int:
        # Exact rounding of cyc * (1000 / 60) / timescale_ns (no float drift)
        num = cyc * 1000 + 30 * self.timescale_ns
        den = 60 * self.timescale_ns
        return num // den

    def record(self, values: Sequence[int]) -> None:
        vals = tuple(int(v) & 1 for v in values)
        ts = self._cyc_to_ts(self._cyc)
        self._cyc += 1
        if self._pending_ts is None:
            self._pending_ts = ts
            self._pending_vals = vals
            return
        if ts == self._pending_ts:
            self._pending_vals = vals
            return
        assert self._pending_vals is not None
        if self._last_emitted is None or self._pending_vals != self._last_emitted:
            self._events.append((self._pending_ts, self._pending_vals))
            self._last_emitted = self._pending_vals
        self._pending_ts = ts
        self._pending_vals = vals

    def write(self, path: Path) -> Path:
        if self._pending_ts is not None and self._pending_vals is not None:
            if self._last_emitted is None or self._pending_vals != self._last_emitted:
                self._events.append((self._pending_ts, self._pending_vals))
                self._last_emitted = self._pending_vals
        end_ts = self._cyc_to_ts(self._cyc)

        lines: List[str] = [
            "$version U-PLSE test_sigrok.py $end",
            f"$timescale {self.timescale_ns}ns $end",
            "$scope module top $end",
        ]
        for sym, name in zip(self._syms, self.signal_names):
            lines.append(f"$var wire 1 {sym} {name} $end")
        lines.extend(["$upscope $end", "$enddefinitions $end"])

        if not self._events:
            zero = tuple(0 for _ in self.signal_names)
            self._events.append((0, zero))

        prev: Optional[Tuple[int, ...]] = None
        for ts, vals in self._events:
            if prev is None:
                lines.append(f"#{ts}")
                lines.append("$dumpvars")
                for sym, v in zip(self._syms, vals):
                    lines.append(f"{v}{sym}")
                lines.append("$end")
            else:
                lines.append(f"#{ts}")
                for sym, ov, nv in zip(self._syms, prev, vals):
                    if ov != nv:
                        lines.append(f"{nv}{sym}")
            prev = vals

        if end_ts > self._events[-1][0]:
            lines.append(f"#{end_ts}")

        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path


def run_sigrok_cli(
    vcd_path: Path,
    decoders: str,
    annotations: Optional[str] = None,
) -> str:
    """Invoke unmodified `sigrok-cli` on a VCD file; fail loudly if unavailable or error."""
    exe = shutil.which("sigrok-cli")
    if not exe:
        raise RuntimeError(
            "sigrok-cli is required for T4.3 external oracle verification but was not found on PATH."
        )
    cmd = [exe, "-I", "vcd", "-i", str(vcd_path), "-P", decoders]
    if annotations:
        cmd.extend(["-A", annotations])
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"sigrok-cli failed (rc={proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc.stdout


def _probe_no_errors(stdout: str, forbidden: Sequence[str], label: str) -> None:
    low = stdout.lower()
    for term in forbidden:
        if term.lower() in low:
            raise AssertionError(f"[{label}] Unexpected sigrok-cli error '{term}':\n{stdout}")


# ---------------------------------------------------------------------------
# Lightweight Standalone DUT Adapters (RTL Verilator & 4-State Cocotb GL)
# ---------------------------------------------------------------------------
class _BaseDut:
    async def step(self, rst_n: int, ena: int, ui_in: int, uio_in: int) -> Tuple[int, int, int]:
        raise NotImplementedError


class _VerilatorAdapter(_BaseDut):
    def __init__(self, dut) -> None:
        self._dut = dut

    async def step(self, rst_n: int, ena: int, ui_in: int, uio_in: int) -> Tuple[int, int, int]:
        self._dut.rst_n = rst_n & 1
        self._dut.ena = ena & 1
        self._dut.ui_in = ui_in & 0xFF
        self._dut.uio_in = uio_in & 0xFF
        await self._dut.step()
        return self._dut.read_outputs()


if HAS_COCOTB:

    class _CocotbGlAdapter(_BaseDut):
        """4-state-safe Cocotb adapter asserting zero X/Z on all chip outputs."""

        def __init__(self, dut, check_xz: bool = True) -> None:
            self._dut = dut
            self._check_xz = check_xz

        async def step(self, rst_n: int, ena: int, ui_in: int, uio_in: int) -> Tuple[int, int, int]:
            self._dut.rst_n.value = rst_n & 1
            self._dut.ena.value = ena & 1
            self._dut.ui_in.value = ui_in & 0xFF
            self._dut.uio_in.value = uio_in & 0xFF
            await RisingEdge(self._dut.clk)
            await FallingEdge(self._dut.clk)
            uo_s = str(self._dut.uo_out.value)
            uio_out_s = str(self._dut.uio_out.value)
            uio_oe_s = str(self._dut.uio_oe.value)
            if self._check_xz and rst_n:
                for nm, sv in (("uo_out", uo_s), ("uio_out", uio_out_s), ("uio_oe", uio_oe_s)):
                    if any(ch in "xXzZ" for ch in sv):
                        raise AssertionError(f"GL output {nm} contains X/Z: {sv}")
            if not rst_n and any(any(ch in "xXzZ" for ch in sv) for sv in (uo_s, uio_out_s, uio_oe_s)):
                return 0, 0, 0
            return int(uo_s, 2), int(uio_out_s, 2), int(uio_oe_s, 2)


async def _reset_dut(dut: _BaseDut, cycles: int = 8) -> None:
    for _ in range(cycles):
        await dut.step(0, 1, 0x01, 0x00)
    for _ in range(4):
        await dut.step(1, 1, 0x01, 0x00)


async def _spi_xfer(
    dut: _BaseDut,
    tx_bytes: Sequence[int],
    *,
    clks_per_half: int = 6,
    uio_in: int = 0x00,
    proto_ui_in: int = 0x00,
) -> List[int]:
    rx_bytes: List[int] = []
    extra = proto_ui_in & 0xF8
    for _ in range(clks_per_half):
        await dut.step(1, 1, 0x00 | extra, uio_in)
    for b in tx_bytes:
        rx_b = 0
        for bit_i in range(7, -1, -1):
            mosi = (b >> bit_i) & 1
            uo = 0
            for _ in range(clks_per_half):
                uo, _, _ = await dut.step(1, 1, (mosi << 2) | extra, uio_in)
            rx_b = (rx_b << 1) | (uo & 1)
            for _ in range(clks_per_half):
                await dut.step(1, 1, (mosi << 2) | 0b010 | extra, uio_in)
        rx_bytes.append(rx_b)
    for _ in range(clks_per_half):
        await dut.step(1, 1, 0x01 | extra, uio_in)
    return rx_bytes


async def _spi_write(
    dut: _BaseDut,
    addr: int,
    val: int,
    nbytes: int,
    *,
    clks_per_half: int = 6,
    uio_in: int = 0x00,
) -> None:
    payload = [0x40 | (addr & 0x3F)] + [(val >> (8 * i)) & 0xFF for i in range(nbytes)]
    await _spi_xfer(dut, payload, clks_per_half=clks_per_half, uio_in=uio_in)


async def _spi_read(
    dut: _BaseDut,
    addr: int,
    nbytes: int,
    *,
    clks_per_half: int = 6,
    uio_in: int = 0x00,
) -> int:
    rx = await _spi_xfer(dut, [addr & 0x3F] + [0x00] * nbytes, clks_per_half=clks_per_half, uio_in=uio_in)
    out = 0
    for i in range(nbytes):
        out |= rx[1 + i] << (8 * i)
    return out


async def _spi_load_prog(
    dut: _BaseDut,
    words: Sequence[int],
    core_id: int = 0,
    origin: int = 0,
    *,
    clks_per_half: int = 6,
) -> None:
    addr_reg = RegAddr.CORE0_MEM_ADDR if (core_id & 1) == 0 else RegAddr.CORE1_MEM_ADDR
    await _spi_write(dut, addr_reg, origin & 0x1FF, 2, clks_per_half=clks_per_half)
    payload = [(0b10 << 6) | ((core_id & 1) << 5)]
    for w in words:
        payload.extend([w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0xFF, (w >> 24) & 0xFF])
    await _spi_xfer(dut, payload, clks_per_half=clks_per_half)


async def _spi_load_lut(
    dut: _BaseDut,
    core_id: int,
    preset_name: str,
    *,
    clks_per_half: int = 6,
) -> object:
    spec = PRESETS[preset_name]
    mem_reg = RegAddr.CORE0_MEM_ADDR if (core_id & 1) == 0 else RegAddr.CORE1_MEM_ADDR
    fsm_reg = RegAddr.CORE0_FSM_PORT if (core_id & 1) == 0 else RegAddr.CORE1_FSM_PORT
    tx_words = [e.pack() for e in spec.tx_lut]
    await _spi_write(dut, mem_reg, 0, 2, clks_per_half=clks_per_half)
    for w in tx_words:
        await _spi_write(dut, fsm_reg, w, 2, clks_per_half=clks_per_half)
    return spec


# ---------------------------------------------------------------------------
# Protocol Helpers
# ---------------------------------------------------------------------------
def _stuff_bits_can(bits: Sequence[int]) -> List[int]:
    out: List[int] = []
    cnt = 0
    last = 0
    for b in bits:
        b &= 1
        out.append(b)
        if cnt == 0 or b != last:
            cnt = 1
            last = b
        else:
            cnt += 1
            if cnt == 5:
                sb = b ^ 1
                out.append(sb)
                last = sb
                cnt = 1
    return out


def _maxim_crc8(data: Sequence[int]) -> int:
    """Standard Maxim/Dallas 1-Wire CRC-8 (poly x^8 + x^5 + x^4 + 1 -> 0x8C reflected)."""
    crc = 0
    for byte in data:
        crc ^= byte & 0xFF
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0x8C
            else:
                crc >>= 1
    return crc & 0xFF


# ---------------------------------------------------------------------------
# 1. UART (`uart_tx.pasm` @ 115,200 baud fractional divider OR 1.000 Mbps GL)
# ---------------------------------------------------------------------------
async def run_sigrok_uart(
    dut: _BaseDut,
    *,
    div_int: int = 65,
    div_frac: int = 27,
    baudrate: int = 115200,
    payload: Sequence[int] = (0x4A, 0x53, 0x36, 0xA5),
    clks_per_half: int = 6,
    label: str = "UART_RTL",
) -> List[str]:
    prog = pasm.assemble_file(PROGRAMS_DIR / "uart_tx.pasm")
    await _reset_dut(dut)
    await _spi_load_prog(dut, prog.to_contiguous_words(), 0, 0, clks_per_half=clks_per_half)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, div_int, 2, clks_per_half=clks_per_half)
    await _spi_write(dut, RegAddr.CORE0_DIV_FRAC, div_frac, 1, clks_per_half=clks_per_half)
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target), 2, clks_per_half=clks_per_half)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2, clks_per_half=clks_per_half)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, (0 << 10) | (10 << 5) | 10, 2, clks_per_half=clks_per_half)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x11, 1, clks_per_half=clks_per_half)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 16, 2, clks_per_half=clks_per_half)

    # Enable Core 0 with empty TX FIFO so TX idles HIGH cleanly
    await _spi_write(dut, RegAddr.SYS_CTRL, 0x01, 1, clks_per_half=clks_per_half)

    bit_clks = (div_int + div_frac / 256.0) * 8.0
    rec = VcdPinRecorder(["tx"], timescale_ns=10 if baudrate >= 500_000 else 100)
    # Idle high for 2 bit-times
    for _ in range(int(round(bit_clks * 2))):
        uo, _, _ = await dut.step(1, 1, 0x01, 0x00)
        rec.record([(uo >> 2) & 1])

    # Load bytes while recording (FIFO depth is 4; works for <=4 bytes back-to-back)
    assert len(payload) <= 4
    for b in payload:
        hdr = [0x40 | RegAddr.CORE0_TX_FIFO, b & 0xFF, 0x00]
        for _ in range(clks_per_half):
            uo, _, _ = await dut.step(1, 1, 0x00, 0x00)
            rec.record([(uo >> 2) & 1])
        for byte in hdr:
            for bit_i in range(7, -1, -1):
                mosi = (byte >> bit_i) & 1
                for _ in range(clks_per_half):
                    uo, _, _ = await dut.step(1, 1, mosi << 2, 0x00)
                    rec.record([(uo >> 2) & 1])
                for _ in range(clks_per_half):
                    uo, _, _ = await dut.step(1, 1, (mosi << 2) | 0b010, 0x00)
                    rec.record([(uo >> 2) & 1])
        for _ in range(clks_per_half):
            uo, _, _ = await dut.step(1, 1, 0x01, 0x00)
            rec.record([(uo >> 2) & 1])

    run_clks = int(round(bit_clks * (11 * len(payload) + 4)))
    for _ in range(run_clks):
        uo, _, _ = await dut.step(1, 1, 0x01, 0x00)
        rec.record([(uo >> 2) & 1])

    with tempfile.TemporaryDirectory() as td:
        vcd = rec.write(Path(td) / "uart.vcd")
        out = run_sigrok_cli(vcd, f"uart:rx=tx:baudrate={baudrate}:format=hex")
        _probe_no_errors(out, ["frame error", "parity error", "invalid"], label)
        # Parse `uart-1: 4A` lines (exclude bit/start/stop annotations using -A uart=rx-data)
        data_out = run_sigrok_cli(vcd, f"uart:rx=tx:baudrate={baudrate}:format=hex", annotations="uart=rx-data")
        got = [m.upper() for m in re.findall(r"uart-1:\s*([0-9A-Fa-f]{2})\b", data_out)]
        exp = [f"{b:02X}" for b in payload]
        assert got == exp, f"[{label}] sigrok-cli UART mismatch: got={got}, exp={exp}\nFULL:\n{out}\nDATA:\n{data_out}"
        print(f"[PASS] sigrok-cli {label} ({baudrate} baud): decoded={got}")
        return got


# ---------------------------------------------------------------------------
# 2. SPI Full-Duplex (Modes 0 & 3, 5.0 MHz SCLK @ 60.0 MHz)
# ---------------------------------------------------------------------------
async def run_sigrok_spi(
    dut: _BaseDut,
    *,
    cpol: int = 0,
    cpha: int = 0,
    mosi_bytes: Sequence[int] = (0x9F, 0xA5, 0x3C),
    miso_bytes: Sequence[int] = (0xFF, 0xC2, 0x20),
    clks_per_half: int = 6,
    label: str = "SPI_M0_RTL",
) -> Tuple[List[str], List[str]]:
    assert len(mosi_bytes) == len(miso_bytes) and 1 <= len(mosi_bytes) <= 4
    n_bytes = len(mosi_bytes)
    idle_side = (cpol << 2) | 0b011   # SCLK=CPOL, CS_N=1
    act0_side = (cpol << 2) | 0b001   # SCLK=CPOL, CS_N=0
    act1_side = ((cpol ^ 1) << 2) | 0b001  # SCLK=!CPOL, CS_N=0

    # Keep CS_N asserted low across all n_bytes for clean multi-byte SPI framing
    if cpha == 0:
        asm_src = f"""
        .origin 0
            NOP                SIDE {idle_side}
            SET  Y, {n_bytes - 1} SIDE {idle_side}
        frame_start:
            PULL BLOCK         SIDE {act0_side}
            SET  X, 7          SIDE {act0_side}
        bit_loop:
            OUT  PINS, 1       SIDE {act0_side} [1]
            IN   PINS, 1       SIDE {act1_side}
            JMP  X--, bit_loop SIDE {act1_side}
            PUSH NOBLOCK       SIDE {act0_side}
            JMP  Y--, frame_start SIDE {act0_side}
            NOP                SIDE {idle_side} [3]
        done:
            JMP  done          SIDE {idle_side}
        """
    else:
        asm_src = f"""
        .origin 0
            NOP                SIDE {idle_side}
            SET  Y, {n_bytes - 1} SIDE {idle_side}
        frame_start:
            PULL BLOCK         SIDE {act0_side}
            SET  X, 7          SIDE {act0_side}
        bit_loop:
            OUT  PINS, 1       SIDE {act1_side} [1]
            IN   PINS, 1       SIDE {act0_side}
            JMP  X--, bit_loop SIDE {act0_side}
            PUSH NOBLOCK       SIDE {act0_side}
            JMP  Y--, frame_start SIDE {act0_side}
            NOP                SIDE {idle_side} [3]
        done:
            JMP  done          SIDE {idle_side}
        """

    prog = pasm.assemble(asm_src)
    await _reset_dut(dut)
    await _spi_load_prog(dut, prog.to_contiguous_words(), 0, 0, clks_per_half=clks_per_half)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, 3, 2, clks_per_half=clks_per_half)  # 5.0 MHz SCLK @ 60 MHz
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, clks_per_half=clks_per_half)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(prog.addr_map) - 1), 2, clks_per_half=clks_per_half)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, (20 << 10) | (11 << 5) | 11, 2, clks_per_half=clks_per_half)
    await _spi_write(dut, RegAddr.CORE0_PIN_SIDE, (PIN_UNMAPPED << 10) | (13 << 5) | 12, 2, clks_per_half=clks_per_half)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x11, 1, clks_per_half=clks_per_half)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, (1 << 14) | 16, 2, clks_per_half=clks_per_half)
    for b in mosi_bytes:
        await _spi_write(dut, RegAddr.CORE0_TX_FIFO, b << 8, 2, clks_per_half=clks_per_half)

    # Full-duplex external responder state
    miso_bits = [(b >> i) & 1 for b in miso_bytes for i in range(7, -1, -1)]
    bit_idx = 0 if cpha == 0 else -1
    prev_sclk = cpol
    seen_idle = False
    rec = VcdPinRecorder(["sclk", "mosi", "miso", "cs_n"], timescale_ns=10)

    def current_miso() -> int:
        return miso_bits[bit_idx] if 0 <= bit_idx < len(miso_bits) else 0

    def update_slave(uo: int) -> None:
        nonlocal prev_sclk, bit_idx, seen_idle
        sclk = (uo >> 4) & 1
        csn = (uo >> 5) & 1
        if not seen_idle:
            if csn == 1:
                seen_idle = True
                prev_sclk = sclk
            return
        shift_edge = (prev_sclk != cpol and sclk == cpol) if cpha == 0 else (prev_sclk == cpol and sclk != cpol)
        if csn == 0 and shift_edge:
            bit_idx += 1
        prev_sclk = sclk

    # Assert SYS_CTRL=0x01 while sampling external MISO and recording VCD
    hdr = [0x40 | RegAddr.SYS_CTRL, 0x01]
    for _ in range(clks_per_half):
        mb = current_miso()
        uo, _, _ = await dut.step(1, 1, 0x00 | (mb << 4), 0x00)
        update_slave(uo)
        rec.record([(uo >> 4) & 1, (uo >> 3) & 1, mb, (uo >> 5) & 1])
    for byte in hdr:
        for bi in range(7, -1, -1):
            mosi = (byte >> bi) & 1
            for clk_hi in (0, 2):
                for _ in range(clks_per_half):
                    mb = current_miso()
                    uo, _, _ = await dut.step(1, 1, (mosi << 2) | clk_hi | (mb << 4), 0x00)
                    update_slave(uo)
                    rec.record([(uo >> 4) & 1, (uo >> 3) & 1, mb, (uo >> 5) & 1])
    for _ in range(clks_per_half):
        mb = current_miso()
        uo, _, _ = await dut.step(1, 1, 0x01 | (mb << 4), 0x00)
        update_slave(uo)
        rec.record([(uo >> 4) & 1, (uo >> 3) & 1, mb, (uo >> 5) & 1])

    for _ in range(n_bytes * 140 + 80):
        mb = current_miso()
        uo, _, _ = await dut.step(1, 1, 0x01 | (mb << 4), 0x00)
        update_slave(uo)
        rec.record([(uo >> 4) & 1, (uo >> 3) & 1, mb, (uo >> 5) & 1])

    # Cross-check Core 0 RX_FIFO captured exact MISO bytes too
    rx_dut = [await _spi_read(dut, RegAddr.CORE0_RX_FIFO, 2, clks_per_half=clks_per_half) for _ in range(n_bytes)]
    assert rx_dut == list(miso_bytes), f"[{label}] DUT RX_FIFO mismatch: got={[hex(x) for x in rx_dut]}, exp={[hex(x) for x in miso_bytes]}"

    with tempfile.TemporaryDirectory() as td:
        vcd = rec.write(Path(td) / "spi.vcd")
        dec = f"spi:clk=sclk:mosi=mosi:miso=miso:cs=cs_n:cpol={cpol}:cpha={cpha}"
        mosi_out = run_sigrok_cli(vcd, dec, annotations="spi=mosi-data")
        miso_out = run_sigrok_cli(vcd, dec, annotations="spi=miso-data")
        got_mosi = [m.upper() for m in re.findall(r"spi-1:\s*([0-9A-Fa-f]{2})\b", mosi_out)]
        got_miso = [m.upper() for m in re.findall(r"spi-1:\s*([0-9A-Fa-f]{2})\b", miso_out)]
        exp_mosi = [f"{b:02X}" for b in mosi_bytes]
        exp_miso = [f"{b:02X}" for b in miso_bytes]
        assert got_mosi == exp_mosi, f"[{label}] sigrok-cli MOSI mismatch: got={got_mosi}, exp={exp_mosi}\n{mosi_out}"
        assert got_miso == exp_miso, f"[{label}] sigrok-cli MISO mismatch: got={got_miso}, exp={exp_miso}\n{miso_out}"
        print(f"[PASS] sigrok-cli {label} (CPOL={cpol}, CPHA={cpha}): MOSI={got_mosi}, MISO={got_miso}")
        return got_mosi, got_miso


# ---------------------------------------------------------------------------
# 3. I2C Open-Drain Controller (~400 kHz, Multi-Byte + ACK + START/STOP)
# ---------------------------------------------------------------------------
async def run_sigrok_i2c(dut: _BaseDut) -> None:
    tx_bytes = [0xA0, 0x42, 0xA5]  # Addr 0x50 Write, Data 0x42, Data 0xA5
    asm_src = f"""
    .origin 0
        SET  PINS, 1        SIDE 0b100      ; Idle SCL=1, SDA=1 (Hi-Z)
        SET  Y, {len(tx_bytes) - 1} SIDE 0b100
        PULL BLOCK          SIDE 0b100
        SET  PINS, 0        SIDE 0b101  [3] ; START: SDA falls while SCL=1
        SET  X, 7           SIDE 0b001  [3] ; SCL=0
    byte_loop:
        OUT  PINS, 1        SIDE 0b001  [3] ; Drive SDA bit while SCL=0
        NOP                 SIDE 0b101  [1] ; Release SCL=1
        WAIT 1 PIN 1        SIDE 0b101      ; Clock-stretch guard
        NOP                 SIDE 0b101  [1]
        JMP  X--, byte_loop SIDE 0b001  [1] ; Drop SCL=0
        NOP                 SIDE 0b000  [3] ; 9th bit: release SDA for ACK
        NOP                 SIDE 0b100  [1] ; SCL=1
        WAIT 1 PIN 1        SIDE 0b100
        IN   PINS, 1        SIDE 0b100  [1] ; Sample ACK (0)
        PUSH NOBLOCK        SIDE 0b000  [1] ; SCL=0
        JMP  Y--, next_byte SIDE 0b000  [1]
        SET  PINS, 0        SIDE 0b001  [3] ; STOP: SDA=0 while SCL=0
        NOP                 SIDE 0b101  [3] ; SCL=1
        SET  PINS, 1        SIDE 0b100  [3] ; SDA=1 while SCL=1
    done:
        JMP  done           SIDE 0b100
    next_byte:
        PULL BLOCK          SIDE 0b000
        SET  X, 7           SIDE 0b001  [1]
        JMP  byte_loop      SIDE 0b001
    """
    prog = pasm.assemble(asm_src)
    await _reset_dut(dut)
    await _spi_load_prog(dut, prog.to_contiguous_words(), 0, 0)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, 15, 2)  # ~400 kHz SCL @ 60 MHz
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0, ss_oe_en=True), 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(prog.addr_map) - 1), 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, 0, 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_SIDE, (0 << 10) | (PIN_UNMAPPED << 5) | 1, 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x11, 1)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, (1 << 14) | 16, 2)
    await _spi_write(dut, RegAddr.XBAR_OD_MASK, 0x03, 1)  # Open-drain uio[1:0]
    # Enable Core 0 with empty TX FIFO first so I2C idles (SCL=1, SDA=1) cleanly at PULL BLOCK
    await _spi_write(dut, RegAddr.SYS_CTRL, 0x01, 1)

    # Open-drain I2C target responder: pulls SDA low on every 9th clock cycle (ACK)
    rec = VcdPinRecorder(["scl", "sda"], timescale_ns=100)
    prev_scl, prev_sda = 1, 1
    in_frame = False
    scl_cnt = 0
    slave_sda_low = 0
    uio_in = 0x03

    async def _i2c_step(ui_val: int) -> None:
        nonlocal prev_scl, prev_sda, in_frame, scl_cnt, slave_sda_low, uio_in
        _, uio_out, uio_oe = await dut.step(1, 1, ui_val, uio_in)
        dut_scl_low = ((uio_oe >> 1) & 1) and (((uio_out >> 1) & 1) == 0)
        dut_sda_low = ((uio_oe >> 0) & 1) and (((uio_out >> 0) & 1) == 0)
        bus_scl = 0 if dut_scl_low else 1
        bus_sda = 0 if (dut_sda_low or slave_sda_low) else 1
        rec.record([bus_scl, bus_sda])
        if prev_scl == 1 and bus_scl == 1 and prev_sda == 1 and bus_sda == 0:
            in_frame = True
            scl_cnt = 0
            slave_sda_low = 0
        elif prev_scl == 1 and bus_scl == 1 and prev_sda == 0 and bus_sda == 1:
            in_frame = False
            slave_sda_low = 0
        elif in_frame:
            if prev_scl == 1 and bus_scl == 0:
                scl_cnt += 1
                if scl_cnt == 9:
                    slave_sda_low = 1
                elif scl_cnt == 10:
                    slave_sda_low = 0
                    scl_cnt = 1
        prev_scl, prev_sda = bus_scl, bus_sda
        uio_in = (bus_scl << 1) | bus_sda

    # Record clean idle preamble (SCL=1, SDA=1)
    for _ in range(120):
        await _i2c_step(0x01)

    # Stream TX bytes while continuing to record resolved open-drain bus
    for b in tx_bytes:
        hdr = [0x40 | RegAddr.CORE0_TX_FIFO, 0x00, b & 0xFF]
        for _ in range(6):
            await _i2c_step(0x00)
        for byte in hdr:
            for bi in range(7, -1, -1):
                mosi = (byte >> bi) & 1
                for _ in range(6):
                    await _i2c_step(mosi << 2)
                for _ in range(6):
                    await _i2c_step((mosi << 2) | 0b010)
        for _ in range(6):
            await _i2c_step(0x01)

    for _ in range(5200):
        await _i2c_step(0x01)

    # Confirm Core 0 sampled ACK=0 on all 3 bytes
    acks = [await _spi_read(dut, RegAddr.CORE0_RX_FIFO, 2) for _ in range(len(tx_bytes))]
    assert acks == [0, 0, 0], f"[I2C_RTL] Expected ACKs [0,0,0], got {acks}"

    with tempfile.TemporaryDirectory() as td:
        vcd = rec.write(Path(td) / "i2c.vcd")
        out = run_sigrok_cli(vcd, "i2c:scl=scl:sda=sda")
        for needle in ["Start", "Address write: 50", "ACK", "Data write: 42", "Data write: A5", "Stop"]:
            assert needle in out, f"[I2C_RTL] Missing '{needle}' in sigrok-cli output:\n{out}"
        assert "NACK" not in out, f"[I2C_RTL] Unexpected NACK:\n{out}"
        print("[PASS] sigrok-cli I2C_RTL (~400 kHz): Start, Address write: 50, ACK, Data write: 42, ACK, Data write: A5, ACK, Stop")


# ---------------------------------------------------------------------------
# 4. CAN 2.0B (ISO 11898-1 Byte-Aligned Std 11-bit Frame @ 1.000 Mbps)
# ---------------------------------------------------------------------------
async def run_sigrok_can(dut: _BaseDut) -> None:
    can_id = 0x123
    dlc = 4
    data_bytes = [0x00, 0xFF, 0x55, 0xA5]  # Forces both 00000[1] and 11111[0] bit-stuffing

    # Build exact 51-bit ISO 11898-1 unstuffed field: SOF + ID[10:0] + RTR + IDE + r0 + DLC[3:0] + Data[31:0]
    raw_bits: List[int] = [0]  # SOF
    raw_bits.extend([(can_id >> i) & 1 for i in range(10, -1, -1)])
    raw_bits.extend([0, 0, 0])  # RTR=0, IDE=0, r0=0
    raw_bits.extend([(dlc >> i) & 1 for i in range(3, -1, -1)])
    for b in data_bytes:
        raw_bits.extend([(b >> i) & 1 for i in range(7, -1, -1)])
    assert len(raw_bits) == 51

    exp_crc15 = compute_crc_reference(raw_bits, 0x4599, 0x0000, 15, reflect=False, xor_out=0)
    crc_bits = [(exp_crc15 >> i) & 1 for i in range(14, -1, -1)]
    stuffed_len = len(_stuff_bits_can(raw_bits + crc_bits))

    # Pack 51 bits MSB-first into 4 x 16-bit TX FIFO words (last word has 3 bits in [15:13])
    padded = raw_bits + [0] * (64 - len(raw_bits))
    tx_words = [int("".join(str(x) for x in padded[i : i + 16]), 2) for i in range(0, 64, 16)]

    asm_src = """
    .origin 0
        SET  PINS, 1
        PULL BLOCK
        SET  PLSE, 0b00011      ; Reset & enable HW CRC-15
        SET  X, 14
    w0_loop:
        OUT  PINS, 1        [2]
        JMP  X--, w0_loop
        OUT  PINS, 1            ; bit 15
        PULL BLOCK
        NOP
        SET  X, 14
    w1_loop:
        OUT  PINS, 1        [2]
        JMP  X--, w1_loop
        OUT  PINS, 1            ; bit 31
        PULL BLOCK
        NOP
        SET  X, 14
    w2_loop:
        OUT  PINS, 1        [2]
        JMP  X--, w2_loop
        OUT  PINS, 1            ; bit 47
        PULL BLOCK
        NOP
        SET  X, 1
    w3_loop:
        OUT  PINS, 1        [2]
        JMP  X--, w3_loop
        OUT  PINS, 1            ; bit 50 (final data bit -> finalizes CRC-15 in [31:17])
        MOV  OSR, CRC_HI        ; CRC-15 in OSR[15:1]
        SET  PLSE, 0b00000      ; Freeze CRC-15
        SET  X, 13
    crc_loop:
        OUT  PINS, 1        [2] ; CRC bits 0..13 (HW 5-identical-bit stuffing)
        JMP  X--, crc_loop
        OUT  PINS, 1        [3] ; CRC bit 14
        SET  PINS, 1        [15] ; CRC Delim + ACK + ACK Delim + EOF (12 bit-times recessive)
        NOP                 [15]
        NOP                 [15]
    done:
        JMP  done
    """
    prog = pasm.assemble(asm_src)
    await _reset_dut(dut)
    await _spi_load_prog(dut, prog.to_contiguous_words(), 0, 0)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, 15, 2)      # 4 ticks/bit * 15 = 60 clks/bit = 1.000 Mbps
    await _spi_write(dut, RegAddr.C0_PLSE_BIT_CLKS, 60, 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(prog.addr_map) - 1), 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, (0 << 10) | (4 << 5) | 4, 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x11, 1)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, 16, 2)   # MSB-first
    await _spi_write(dut, RegAddr.XBAR_OD_MASK, 0x10, 1)     # Open-drain uio[4]
    await _spi_write(dut, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(LineMode.DIRECT, stuff_n=5, stuff_pol=1), 2)
    p_can, i_can, _ = host_align_crc(0x4599, 0x0000, 15, reflect=False)
    await _spi_write(dut, RegAddr.CORE0_PLSE_POLY, p_can, 4)
    await _spi_write(dut, RegAddr.CORE0_PLSE_INIT, i_can, 4)
    await _spi_write(dut, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(reflect=False, reset=True, direction=0), 1)
    # Enable Core 0 with empty TX FIFO first so CAN bus idles recessive (1) at PULL BLOCK
    await _spi_write(dut, RegAddr.SYS_CTRL, 0x01, 1)

    rec = VcdPinRecorder(["can_rx"], timescale_ns=10)
    sof_cyc: Optional[int] = None
    ack_start: Optional[int] = None
    ack_end: Optional[int] = None
    prev_bus = 1
    c = 0

    async def _can_step(ui_val: int) -> None:
        nonlocal sof_cyc, ack_start, ack_end, prev_bus, c
        # Black-box external ACK=0 responder triggered strictly off observed SOF falling edge + bit time
        ext_ack_low = (ack_start is not None and ack_end is not None and ack_start <= c < ack_end)
        _, uio_out, uio_oe = await dut.step(1, 1, ui_val, 0x00 if ext_ack_low else 0x10)
        dut_low = ((uio_oe >> 4) & 1) and (((uio_out >> 4) & 1) == 0)
        bus = 0 if (dut_low or ext_ack_low) else 1
        rec.record([bus])
        if sof_cyc is None and prev_bus == 1 and bus == 0:
            sof_cyc = c
            ack_start = sof_cyc + (stuffed_len + 1) * 60
            ack_end = ack_start + 60
        prev_bus = bus
        c += 1

    # Record clean recessive idle preamble (3 CAN bit-times = 180 clks)
    for _ in range(180):
        await _can_step(0x01)

    # Stream 4 TX FIFO words while continuously recording the CAN bus
    for w in tx_words:
        hdr = [0x40 | RegAddr.CORE0_TX_FIFO, w & 0xFF, (w >> 8) & 0xFF]
        for _ in range(6):
            await _can_step(0x00)
        for byte in hdr:
            for bi in range(7, -1, -1):
                mosi = (byte >> bi) & 1
                for _ in range(6):
                    await _can_step(mosi << 2)
                for _ in range(6):
                    await _can_step((mosi << 2) | 0b010)
        for _ in range(6):
            await _can_step(0x01)

    for _ in range((stuffed_len + 20) * 60 + 200):
        await _can_step(0x01)

    assert sof_cyc is not None, "[CAN_RTL] SOF edge never observed on uio[4]"
    with tempfile.TemporaryDirectory() as td:
        vcd = rec.write(Path(td) / "can.vcd")
        dec = "can:can_rx=can_rx:nominal_bitrate=1000000:sample_point=75"
        out = run_sigrok_cli(vcd, dec)
        warn_out = run_sigrok_cli(vcd, dec, annotations="can=warnings")
        assert warn_out.strip() == "", f"[CAN_RTL] Unexpected sigrok-cli CAN warnings:\n{warn_out}"
        low = out.lower()
        required = [
            f"identifier: {can_id} (0x{can_id:x})",
            f"data length code: {dlc}",
            *(f"data byte {idx}: 0x{b:02x}" for idx, b in enumerate(data_bytes)),
            f"crc-15 sequence: 0x{exp_crc15:04x}",
            "crc delimiter: 1",
            "ack slot: ack",
            "ack delimiter: 1",
            "end of frame",
        ]
        for needle in required:
            assert needle in low, f"[CAN_RTL] Missing '{needle}' in sigrok-cli output:\n{out}"
        print(
            f"[PASS] sigrok-cli CAN_RTL (1.000 Mbps): ID=0x{can_id:03X} DLC={dlc} "
            f"DATA={[f'0x{b:02X}' for b in data_bytes]} CRC15=0x{exp_crc15:04X} stuffed_bits={stuffed_len}"
        )


# ---------------------------------------------------------------------------
# 5. USB Low-Speed (`usb_ls_tx.pasm`, 1.500 Mbps, NRZI LUT, stuff_n=6, CRC-16)
# ---------------------------------------------------------------------------
async def run_sigrok_usb_ls(dut: _BaseDut) -> None:
    prog = pasm.assemble_file(PROGRAMS_DIR / "usb_ls_tx.pasm")
    payload_word = 0xFF3F  # Bytes [0x3F, 0xFF] LSB-first -> 14 consecutive 1s (forces 2 bit-stuffs!)
    payload_bytes = [payload_word & 0xFF, (payload_word >> 8) & 0xFF]
    payload_bits = [(payload_word >> i) & 1 for i in range(16)]
    exp_crc16 = compute_crc_reference(payload_bits, 0x8005, 0xFFFF, 16, reflect=True, xor_out=0xFFFF)

    await _reset_dut(dut)
    await _spi_load_prog(dut, prog.to_contiguous_words(), 0, 0)
    await _spi_load_lut(dut, 0, "nrzi")
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, 10, 2)      # 4 ticks/bit * 10 = 40 clks/bit = 1.500 Mbps
    await _spi_write(dut, RegAddr.C0_PLSE_BIT_CLKS, 40, 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target), 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, (0 << 10) | (2 << 5) | 2, 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x21, 1)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 16, 2)
    await _spi_write(
        dut, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(LineMode.NRZI, stuff_n=6, stuff_pol=0, diff_out=True), 2
    )
    p_usb, i_usb, _ = host_align_crc(0x8005, 0xFFFF, 16, reflect=True)
    await _spi_write(dut, RegAddr.CORE0_PLSE_POLY, p_usb, 4)
    await _spi_write(dut, RegAddr.CORE0_PLSE_INIT, i_usb, 4)
    await _spi_write(dut, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(reflect=True), 1)
    # Enable Core 0 with empty TX FIFO first so usb_ls_tx.pasm idles in J-state (D+=0, D-=1)
    await _spi_write(dut, RegAddr.SYS_CTRL, 0x01, 1)

    rec = VcdPinRecorder(["dp", "dm"], timescale_ns=10)

    async def _usb_step(ui_val: int) -> None:
        _, uio_out, _ = await dut.step(1, 1, ui_val, 0x00)
        rec.record([(uio_out >> 2) & 1, (uio_out >> 3) & 1])

    # Record 4 USB-LS bit-times of clean idle J-state (160 clks)
    for _ in range(160):
        await _usb_step(0x01)

    # Stream {PID=0xC3, SYNC=0x80} and payload_word while recording differential (dp, dm)
    for w in (0xC380, payload_word):
        hdr = [0x40 | RegAddr.CORE0_TX_FIFO, w & 0xFF, (w >> 8) & 0xFF]
        for _ in range(6):
            await _usb_step(0x00)
        for byte in hdr:
            for bi in range(7, -1, -1):
                mosi = (byte >> bi) & 1
                for _ in range(6):
                    await _usb_step(mosi << 2)
                for _ in range(6):
                    await _usb_step((mosi << 2) | 0b010)
        for _ in range(6):
            await _usb_step(0x01)

    for _ in range(3000):
        await _usb_step(0x01)

    with tempfile.TemporaryDirectory() as td:
        vcd = rec.write(Path(td) / "usb_ls.vcd")
        pkt_out = run_sigrok_cli(vcd, "usb_signalling:dp=dp:dm=dm:signalling=low-speed,usb_packet")
        _probe_no_errors(pkt_out, ["crc16 error", "crc5 error", "sync error", "invalid"], "USB_LS_PKT")
        pkt_low = pkt_out.lower()
        for needle in ["sync: 00000001", "pid: data0", "data0 [ 3f ff ]", f"crc16: 0x{exp_crc16:04x}"]:
            assert needle in pkt_low, f"[USB_LS_PKT] Missing '{needle}' in sigrok-cli output:\n{pkt_out}"

        sig_out = run_sigrok_cli(vcd, "usb_signalling:dp=dp:dm=dm:signalling=low-speed")
        _probe_no_errors(sig_out, ["bit stuff error", "eop error"], "USB_LS_SIG")
        sig_low = sig_out.lower()
        assert "sop" in sig_low, f"[USB_LS_SIG] Missing 'SOP' in sigrok-cli output:\n{sig_out}"
        assert "eop" in sig_low, f"[USB_LS_SIG] Missing 'EOP' in sigrok-cli output:\n{sig_out}"
        stuff_count = sig_low.count("stuff bit: 0")
        assert stuff_count == 4, f"[USB_LS_SIG] Expected 4 stuff bits, got {stuff_count}:\n{sig_out}"
        print(
            f"[PASS] sigrok-cli USB_LS_RTL (1.500 Mbps): SYNC, DATA0, DATA={[f'0x{b:02X}' for b in payload_bytes]}, "
            f"CRC16=0x{exp_crc16:04X}, stuff_bits={stuff_count}, EOP"
        )


# ---------------------------------------------------------------------------
# 6. 1-Wire Standard-Speed Controller (Reset/Presence + Match ROM + 64b ROM)
# ---------------------------------------------------------------------------
async def run_sigrok_onewire(dut: _BaseDut) -> None:
    rom_body = [0x28, 0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF]
    rom_crc8 = _maxim_crc8(rom_body)
    rom64 = rom_body + [rom_crc8]
    tx_bytes = [0x55] + rom64  # Match ROM (0x55) + 8-byte DS18B20 ROM (9 bytes = 72 bits LSB-first)
    bits_lsb = [(b >> i) & 1 for b in tx_bytes for i in range(8)]
    assert len(bits_lsb) == 72

    # Pack 72 bits LSB-first into 5 x 16-bit words (last word holds bits 64..71 in [7:0])
    padded = bits_lsb + [0] * (80 - len(bits_lsb))
    tx_words = [sum(padded[i + j] << j for j in range(16)) for i in range(0, 80, 16)]

    # DIV_INT = 120 @ 60.0 MHz -> EXACT 2.000 us per core tick!
    #   Reset LOW: 25 * 10 ticks = 250 ticks = 500 us
    #   Presence wait HIGH: 24 * 10 ticks = 240 ticks = 480 us
    #   Write-0: 31 ticks LOW (62 us) + 5 ticks HIGH (10 us)
    #   Write-1: 3 ticks LOW (6 us) + 33 ticks HIGH (66 us)
    # Note: SET immediate is 5 bits (0..31), so 72 bits = 32 + 32 + 8 bits via Y (X holds current bit).
    asm_src = """
    .origin 0
        SET  PINS, 1            ; Idle high (Hi-Z under XBAR_OD_MASK=0x01)
        SET  PINDIRS, 1         ; Enable open-drain OE (uio_oe[0]=1; drives low only when out=0)
        NOP                 [19]
        SET  PINS, 0            ; Reset pulse LOW (500 us)
        SET  X, 24
    rst_lo:
        NOP                 [8]
        JMP  X--, rst_lo
        SET  PINS, 1            ; Release HIGH for Presence (480 us)
        SET  X, 23
    rst_hi:
        NOP                 [8]
        JMP  X--, rst_hi
        SET  Y, 31              ; Chunk 0: 32 bits
    c0_loop:
        OUT  X, 1
        JMP  !X, c0_w0
        SET  PINS, 0        [2] ; 6 us LOW
        SET  PINS, 1        [31]; 64 us HIGH
        JMP  Y--, c0_loop   [1] ; +2 us HIGH = 66 us
        JMP  c1_init
    c0_w0:
        SET  PINS, 0        [30]; 62 us LOW
        SET  PINS, 1        [3] ; 8 us HIGH
        JMP  Y--, c0_loop   [1] ; +2 us HIGH = 10 us
    c1_init:
        SET  Y, 31              ; Chunk 1: 32 bits
    c1_loop:
        OUT  X, 1
        JMP  !X, c1_w0
        SET  PINS, 0        [2]
        SET  PINS, 1        [31]
        JMP  Y--, c1_loop   [1]
        JMP  c2_init
    c1_w0:
        SET  PINS, 0        [30]
        SET  PINS, 1        [3]
        JMP  Y--, c1_loop   [1]
    c2_init:
        SET  Y, 7               ; Chunk 2: 8 bits (32+32+8 = 72 bits = 9 bytes)
    c2_loop:
        OUT  X, 1
        JMP  !X, c2_w0
        SET  PINS, 0        [2]
        SET  PINS, 1        [31]
        JMP  Y--, c2_loop   [1]
        JMP  done
    c2_w0:
        SET  PINS, 0        [30]
        SET  PINS, 1        [3]
        JMP  Y--, c2_loop   [1]
    done:
        SET  PINS, 1        [31]
    hold:
        JMP  hold
    """
    prog = pasm.assemble(asm_src)
    await _reset_dut(dut)
    await _spi_load_prog(dut, prog.to_contiguous_words(), 0, 0)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, 120, 2)  # 2.000 us / tick @ 60.0 MHz
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(prog.addr_map) - 1), 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, 0, 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x11, 1)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | (1 << 10) | 16, 2)  # LSB-first, autopull=16
    await _spi_write(dut, RegAddr.XBAR_OD_MASK, 0x01, 1)  # Open-drain uio[0]
    for w in tx_words[:4]:
        await _spi_write(dut, RegAddr.CORE0_TX_FIFO, w, 2)
    await _spi_write(dut, RegAddr.SYS_CTRL, 0x01, 1)

    # Record at 100 ns timescale (10 MHz virtual sample rate; 60 MHz exact rational timestamps)
    rec = VcdPinRecorder(["owr"], timescale_ns=100)
    pushed_w4 = False
    reset_low_seen = False
    reset_release_cyc: Optional[int] = None
    total_clks = int(7.2e-3 * SYS_CLK_HZ)  # 7.2 ms = 432,000 cycles

    # Push 5th word safely after first 16 bits have shifted out (~2.2 ms)
    w4_push_cyc = int(2.6e-3 * SYS_CLK_HZ)
    c = 0
    while c < total_clks:
        if (not pushed_w4) and c >= w4_push_cyc:
            pushed_w4 = True
            hdr = [0x40 | RegAddr.CORE0_TX_FIFO, tx_words[4] & 0xFF, (tx_words[4] >> 8) & 0xFF]
            for _ in range(6):
                _, uio_out, uio_oe = await dut.step(1, 1, 0x00, 0x01)
                rec.record([0 if ((uio_oe & 1) and ((uio_out & 1) == 0)) else 1])
                c += 1
            for byte in hdr:
                for bi in range(7, -1, -1):
                    mosi = (byte >> bi) & 1
                    for clk_hi in (0, 2):
                        for _ in range(6):
                            _, uio_out, uio_oe = await dut.step(1, 1, (mosi << 2) | clk_hi, 0x01)
                            rec.record([0 if ((uio_oe & 1) and ((uio_out & 1) == 0)) else 1])
                            c += 1
            for _ in range(6):
                _, uio_out, uio_oe = await dut.step(1, 1, 0x01, 0x01)
                rec.record([0 if ((uio_oe & 1) and ((uio_out & 1) == 0)) else 1])
                c += 1
            continue

        # External 1-Wire slave drives 120 us Presence LOW starting +30 us after reset release
        slave_low = False
        if reset_release_cyc is not None:
            dt = c - reset_release_cyc
            if 1800 <= dt < 9000:  # 30 us .. 150 us @ 60 MHz
                slave_low = True

        _, uio_out, uio_oe = await dut.step(1, 1, 0x01, 0x00 if slave_low else 0x01)
        dut_low = ((uio_oe & 1) != 0) and ((uio_out & 1) == 0)
        bus = 0 if (dut_low or slave_low) else 1
        rec.record([bus])
        if dut_low and not reset_low_seen:
            reset_low_seen = True
        elif reset_low_seen and not dut_low and reset_release_cyc is None:
            reset_release_cyc = c
        c += 1

    # sigrok onewire_network displays 64-bit ROM in MSB->LSB order: CRC..family
    rom_hex_msb = "".join(f"{b:02x}" for b in reversed(rom64))
    with tempfile.TemporaryDirectory() as td:
        vcd = rec.write(Path(td) / "onewire.vcd")
        out = run_sigrok_cli(vcd, "onewire_link:owr=owr,onewire_network")
        low = out.lower()
        assert "reset/presence: true" in low, f"[1WIRE_RTL] Missing 'Reset/presence: true':\n{out}"
        assert "rom command: 0x55 'match rom'" in low, f"[1WIRE_RTL] Missing Match ROM command:\n{out}"
        assert f"rom: 0x{rom_hex_msb}" in low, f"[1WIRE_RTL] Missing 64-bit ROM 0x{rom_hex_msb}:\n{out}"
        warn_out = run_sigrok_cli(vcd, "onewire_link:owr=owr", annotations="onewire_link=warnings")
        assert warn_out.strip() == "", f"[1WIRE_RTL] Unexpected sigrok-cli 1-Wire warnings:\n{warn_out}"
        print(f"[PASS] sigrok-cli 1WIRE_RTL: Reset/presence: true, Match ROM (0x55), ROM=0x{rom_hex_msb.upper()}")


# ---------------------------------------------------------------------------
# Frozen Post-PnR Gate-Level Netlist Cocotb Entrypoints (GATES=yes SIM=icarus)
# ---------------------------------------------------------------------------
if HAS_COCOTB:

    @cocotb.test()
    async def test_sigrok_uart_gl(dut) -> None:
        cocotb.start_soon(Clock(dut.clk, 16667, unit="ps").start())
        await run_sigrok_uart(
            _CocotbGlAdapter(dut, check_xz=True),
            div_int=7,
            div_frac=128,
            baudrate=1_000_000,
            payload=(0x4A, 0x53),
            clks_per_half=8,
            label="UART_GL_7ce2d3f",
        )

    @cocotb.test()
    async def test_sigrok_spi_gl(dut) -> None:
        cocotb.start_soon(Clock(dut.clk, 16667, unit="ps").start())
        await run_sigrok_spi(
            _CocotbGlAdapter(dut, check_xz=True),
            cpol=0,
            cpha=0,
            mosi_bytes=(0xA5, 0x3C),
            miso_bytes=(0x5A, 0xC3),
            clks_per_half=8,
            label="SPI_M0_GL_7ce2d3f",
        )


# ---------------------------------------------------------------------------
# Standalone Native Verilator RTL Runner (`python3 test/test_sigrok.py`)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import verilator_harness

    lib_path = verilator_harness.build_verilator_shared_lib()

    async def _run_all() -> None:
        suite = [
            ("uart_115200", lambda a: run_sigrok_uart(a)),
            ("spi_mode0", lambda a: run_sigrok_spi(a, cpol=0, cpha=0, label="SPI_M0_RTL")),
            ("spi_mode3", lambda a: run_sigrok_spi(a, cpol=1, cpha=1, mosi_bytes=(0x3C, 0xA5, 0x5A), miso_bytes=(0x99, 0x66, 0xF0), label="SPI_M3_RTL")),
            ("i2c_400khz", run_sigrok_i2c),
            ("can_20b_1mbps", run_sigrok_can),
            ("usb_ls_1p5mbps", run_sigrok_usb_ls),
            ("onewire_match_rom", run_sigrok_onewire),
        ]
        for _name, fn in suite:
            vdut = verilator_harness.VerilatorDut(lib_path)
            try:
                await fn(_VerilatorAdapter(vdut))
            finally:
                vdut.close()
        print(f"\nT4.3 sigrok-cli RTL Summary: TESTS={len(suite)} PASS={len(suite)} FAIL=0")

    verilator_harness.run_coroutine_sync(_run_all())
