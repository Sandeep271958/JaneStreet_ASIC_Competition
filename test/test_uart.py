#!/usr/bin/env python3
"""
Milestone 3 Suite: UART Multi-Baud Loopback & Framing Error Tolerance (`test_uart.py`).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))

import pasm
from sim_golden import ProtocolEmulatorGolden, RegAddr, pack_wrap_end, pack_wrap_target, render_ascii_waveform
from test_core import (
    DutAdapter,
    _reset_both,
    _spi_load_program,
    _spi_read_reg,
    _spi_write_reg,
    _step_both,
)

try:
    import cocotb
    from test_core import start_cocotb_dut

    HAS_COCOTB = True
except ImportError:
    HAS_COCOTB = False

PROGRAMS_DIR = ROOT / "assembler" / "programs"


async def run_test_uart_dual_core_loopback_multi_baud(adapter: DutAdapter) -> None:
    """
    Core 0 runs `uart_tx.pasm`, Core 1 runs `uart_rx.pasm` via internal LOOPBACK_01.
    Tests two baud rates back-to-back: fractional divider (115200-scaled) and integer (1 Mbaud-scaled).
    """
    tx_prog = pasm.assemble_file(PROGRAMS_DIR / "uart_tx.pasm")
    rx_prog = pasm.assemble_file(PROGRAMS_DIR / "uart_rx.pasm")

    for div_int, div_frac, payload in [
        (3, 128, [0x4A, 0x53, 0xA5]),   # Fractional 3.5 clks/tick
        (2, 0,   [0x55, 0xF0, 0x0F]),   # Exact integer 2 clks/tick
    ]:
        golden = ProtocolEmulatorGolden()
        cyc = await _reset_both(adapter, golden)

        cyc = await _spi_load_program(adapter, golden, tx_prog.to_contiguous_words(), 0, 0, cyc)
        cyc = await _spi_load_program(adapter, golden, rx_prog.to_contiguous_words(), 1, 0, cyc)

        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, div_int, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_FRAC, div_frac, False, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_DIV_INT, div_int, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_DIV_FRAC, div_frac, False, cyc)

        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(tx_prog.wrap_target), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(tx_prog.wrap_end), 2, cyc)
        cyc = await _spi_write_reg(
            adapter, golden, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(rx_prog.wrap_target, jmp_pin=10), 2, cyc
        )
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, pack_wrap_end(rx_prog.wrap_end), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_BASE, (10 << 10) | (12 << 5) | 12, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_SHIFT_CTRL, (1 << 13) | (1 << 12) | 16, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_CTRL, 0x01, False, cyc)  # LOOPBACK_01

        # Enable both cores with TX FIFO empty first (uart_tx idles high before uart_rx arms), then stream bytes
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, False, cyc)
        for _ in range(12):
            await _step_both(adapter, golden, cyc, ui_in=0b001)
            cyc += 1
        for b in payload:
            cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, b, True, cyc)

        trace_tx = []
        run_clks = int((div_int + div_frac / 256.0) * 8 * 12 * len(payload))
        for _ in range(run_clks):
            uo, _, _ = await _step_both(adapter, golden, cyc, ui_in=0b001)
            trace_tx.append((uo >> 2) & 1)
            cyc += 1

        received = []
        for _ in payload:
            w, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_RX_FIFO, True, cyc)
            received.append(w & 0xFF)

        assert received == payload, f"UART loopback mismatch (div={div_int}.{div_frac}): got {received}, exp {payload}"
        if div_frac > 0:
            print("\n=== UART Fractional-Baud Dual-Core Loopback Waveform ===\n" +
                  render_ascii_waveform({"UART_TX": trace_tx[:240]}, step=4))


async def run_test_uart_framing_error_rejection(adapter: DutAdapter) -> None:
    """Inject a corrupted frame (Stop bit = 0) followed by a valid frame; verify only valid byte is pushed."""
    rx_prog = pasm.assemble_file(PROGRAMS_DIR / "uart_rx.pasm")
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    cyc = await _spi_load_program(adapter, golden, rx_prog.to_contiguous_words(), 1, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_DIV_INT, 3, True, cyc)
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(rx_prog.wrap_target, jmp_pin=20), 2, cyc
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, pack_wrap_end(rx_prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_BASE, (20 << 10) | (12 << 5) | 12, True, cyc)  # EXT_IN0=20
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_SHIFT_CTRL, (1 << 13) | (1 << 12) | 16, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x02, False, cyc)

    def make_8n1_bits(val: int, stop_bit: int) -> list[int]:
        return [0] + [(val >> b) & 1 for b in range(8)] + [stop_bit]

    # Idle high, then broken frame (0x33 with stop=0), recovery high, then valid frame (0xA5 with stop=1)
    wire_bits = [1, 1] + make_8n1_bits(0x33, stop_bit=0) + [0, 1, 1] + make_8n1_bits(0xA5, stop_bit=1) + [1, 1]
    for bit in wire_bits:
        for _ in range(24):
            await _step_both(adapter, golden, cyc, ui_in=0b001 | (bit << 4))
            cyc += 1

    rx_word, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_RX_FIFO, True, cyc)
    assert rx_word == 0xA5, f"Expected valid byte 0xA5 after framing error, got 0x{rx_word:X}"


NATIVE_VERILATOR_TESTS = [
    ("test_uart_dual_core_loopback_multi_baud", run_test_uart_dual_core_loopback_multi_baud),
    ("test_uart_framing_error_rejection", run_test_uart_framing_error_rejection),
]


if HAS_COCOTB:

    @cocotb.test()
    async def test_uart_dual_core_loopback_multi_baud(dut) -> None:
        await run_test_uart_dual_core_loopback_multi_baud(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_uart_framing_error_rejection(dut) -> None:
        await run_test_uart_framing_error_rejection(await start_cocotb_dut(dut))
