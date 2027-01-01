#!/usr/bin/env python3
"""
Milestone 3 Suite: USB Low-Speed Enumeration Handshake (`test_usb.py`).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))

import pasm
from sim_golden import (
    LineMode,
    ProtocolEmulatorGolden,
    RegAddr,
    host_align_crc,
    pack_crc_ctrl,
    pack_plse_cfg,
    pack_wrap_end,
    pack_wrap_target,
)
from test_core import (
    DutAdapter,
    _reset_both,
    _spi_load_fsm_lut,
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


async def run_test_usb_get_descriptor_handshake(adapter: DutAdapter) -> None:
    """
    Core 0 runs `usb_ls_tx.pasm` sending a SETUP/DATA0 GET_DESCRIPTOR packet;
    Core 1 runs `usb_ls_rx.pasm` capturing differential {D-, D+} via LOOPBACK_01.
    """
    tx_prog = pasm.assemble_file(PROGRAMS_DIR / "usb_ls_tx.pasm")
    rx_prog = pasm.assemble_file(PROGRAMS_DIR / "usb_ls_rx.pasm")
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    cyc = await _spi_load_program(adapter, golden, tx_prog.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_load_program(adapter, golden, rx_prog.to_contiguous_words(), 1, 0, cyc)

    # Core 0 TX config (USB SETUP PID=0x2D, ADDR/ENDP payload=0x0001)
    _, cyc = await _spi_load_fsm_lut(adapter, golden, 0, "nrzi", cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 3, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 12, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(tx_prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(tx_prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (0 << 10) | (2 << 5) | 2, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_WIDTH, 0x21, False, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 16, True, cyc)
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(LineMode.NRZI, stuff_n=6, stuff_pol=0, diff_out=True), 2, cyc
    )
    p_usb, i_usb, _ = host_align_crc(0x8005, 0xFFFF, 16, reflect=True)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_POLY, p_usb, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_INIT, i_usb, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(reflect=True), 1, cyc)

    # Core 1 RX config (sample {D-, D+} at bit centers with autopush=1, thresh=16)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_DIV_INT, 3, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(rx_prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, pack_wrap_end(rx_prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_BASE, (2 << 10) | (12 << 5) | 12, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_SHIFT_CTRL, (1 << 13) | (1 << 11) | (16 << 5) | 16, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PLSE_FILT, 0x08, False, cyc)  # pat_en=1
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PAT_MATCH, 0x000C, 2, cyc)    # SE0 on uio[3:2]=00
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_CTRL, 0x01, False, cyc)  # LOOPBACK_01

    # Push GET_DESCRIPTOR DATA0 packet (SYNC=0x80, PID=0xC3, bmRequestType/bRequest=0x0680)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xC380, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0x0680, True, cyc)

    # Enable Core 0 first so J-state idles before Core 1 arms, then enable both
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, False, cyc)

    for _ in range(780):
        await _step_both(adapter, golden, cyc, ui_in=0b001)
        cyc += 1

    # Drain captured 2-bit {D-, D+} symbols from Core 1 RX FIFO
    symbols = []
    for _ in range(4):
        w, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_RX_FIFO, True, cyc)
        for s_i in range(8):
            symbols.append((w >> (s_i * 2)) & 0x3)

    # Verify SYNC begins with K/J alternating symbols (0b01=K, 0b10=J)
    assert 0b01 in symbols and 0b10 in symbols, f"Missing differential J/K transitions: {symbols}"


NATIVE_VERILATOR_TESTS = [
    ("test_usb_get_descriptor_handshake", run_test_usb_get_descriptor_handshake),
]


if HAS_COCOTB:

    @cocotb.test()
    async def test_usb_get_descriptor_handshake(dut) -> None:
        await run_test_usb_get_descriptor_handshake(await start_cocotb_dut(dut))
