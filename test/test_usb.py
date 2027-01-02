#!/usr/bin/env python3
"""
Milestone 3 Suite: USB Low-Speed Enumeration Handshake (`test_usb.py`).

Core 0 runs `usb_ls_tx.pasm` (NRZI TX LUT + N=6 stuffing + HW CRC-16 + SE0 EOP);
Core 1 runs upgraded `usb_ls_rx.pasm` (NRZI RX LUT + N=6 destuffer + HW CRC-16
checking 0xB001 residue + generic PLSE_PAT_MATCH SE0 EOP detection) via LOOPBACK_01.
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
    compute_crc_reference,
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
    _spi_transfer_both,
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
    Core 0 runs `usb_ls_tx.pasm` sending a DATA0 GET_DESCRIPTOR packet;
    Core 1 runs `usb_ls_rx.pasm` using real `pe_plse` RX NRZI LUT, N=6 destuffer,
    HW CRC-16 (0xB001 residue), and `PLSE_PAT_MATCH` SE0 detection via LOOPBACK_01.
    """
    tx_prog = pasm.assemble_file(PROGRAMS_DIR / "usb_ls_tx.pasm")
    rx_prog = pasm.assemble_file(PROGRAMS_DIR / "usb_ls_rx.pasm")
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    cyc = await _spi_load_program(adapter, golden, tx_prog.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_load_program(adapter, golden, rx_prog.to_contiguous_words(), 1, 0, cyc)

    pid = 0xC3
    payload_word = 0x0680
    payload_bits = [(payload_word >> i) & 1 for i in range(16)]
    exp_fcs = compute_crc_reference(payload_bits, 0x8005, 0xFFFF, 16, reflect=True, xor_out=0xFFFF)

    # Core 0 TX config (SYNC=0x80, PID=0xC3, payload=0x0680, HW CRC-16 appended)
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

    # Core 1 RX config: real pe_plse NRZI RX LUT + N=6 destuffer + HW CRC-16 (0xB001) + SE0 PAT_MATCH
    _, cyc = await _spi_load_fsm_lut(adapter, golden, 1, "nrzi", cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_DIV_INT, 3, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.C1_PLSE_BIT_CLKS, 12, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(rx_prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, pack_wrap_end(rx_prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_BASE, (2 << 10) | (12 << 5) | 12, True, cyc)
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE1_SHIFT_CTRL, (1 << 15) | (1 << 13) | (1 << 11) | (16 << 5) | 16, True, cyc
    )
    cyc = await _spi_write_reg(
        adapter,
        golden,
        RegAddr.CORE1_PLSE_CFG,
        pack_plse_cfg(tx_fsm_en=False, stuff_n=6, stuff_pol=0, rx_fsm_en=True, half_bit_en=False, rx_init_st=1),
        2,
        cyc,
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PLSE_POLY, p_usb, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PLSE_INIT, i_usb, 4, cyc)
    cyc = await _spi_write_reg(
        adapter,
        golden,
        RegAddr.CORE1_PLSE_CTRL,
        pack_crc_ctrl(en=False, reflect=True, reset=True, direction=1, residue_sel=2),  # 0x0000_B001
        1,
        cyc,
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PLSE_FILT, (2 << 4) | 0x08, False, cyc)  # rx_pin_sel=2 (D+), pat_en=1
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PAT_MATCH, 0x000C, 2, cyc)  # SE0 on uio[3:2]==00
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_CTRL, 0x01, False, cyc)  # LOOPBACK_01

    # Enable Core 0 (TX idles J-state with empty FIFO), arm Core 1 RX, then stream both words back-to-back
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, False, cyc)
    for _ in range(24):
        await _step_both(adapter, golden, cyc, ui_in=0b001)
        cyc += 1
    w0 = (pid << 8) | 0x80
    w1 = payload_word
    _, cyc = await _spi_transfer_both(
        adapter,
        golden,
        [0xC0, w0 & 0xFF, (w0 >> 8) & 0xFF, w1 & 0xFF, (w1 >> 8) & 0xFF],
        cyc,
    )

    for _ in range(780):
        await _step_both(adapter, golden, cyc, ui_in=0b001)
        cyc += 1

    rx_pid, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_RX_FIFO, True, cyc)
    rx_pay, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_RX_FIFO, True, cyc)
    rx_fcs, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_RX_FIFO, True, cyc)
    crc_val, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_CRC_VAL, 4, cyc)
    dbg1, cyc = await _spi_read_reg(adapter, golden, RegAddr.C1_DBG_STATUS, 2, cyc)

    assert rx_pid == pid, f"USB-LS RX PID mismatch: got 0x{rx_pid:04X}, exp 0x{pid:04X}"
    assert rx_pay == payload_word, f"USB-LS RX payload mismatch: got 0x{rx_pay:04X}, exp 0x{payload_word:04X}"
    assert rx_fcs == exp_fcs, f"USB-LS RX FCS mismatch: got 0x{rx_fcs:04X}, exp 0x{exp_fcs:04X}"
    assert crc_val == 0x0000_B001, f"USB-LS RX CRC-16 residue mismatch: got 0x{crc_val:08X}, exp 0x0000B001"
    assert ((dbg1 >> 15) & 1) == 0, f"USB-LS RX unexpected crc_mismatch=1: C1_DBG=0x{dbg1:04X}"
    assert ((dbg1 >> 11) & 1) == 0, f"USB-LS RX unexpected line_err=1: C1_DBG=0x{dbg1:04X}"
    assert ((dbg1 >> 10) & 1) == 0, f"USB-LS RX unexpected stuff_err=1: C1_DBG=0x{dbg1:04X}"


NATIVE_VERILATOR_TESTS = [
    ("test_usb_get_descriptor_handshake", run_test_usb_get_descriptor_handshake),
]


if HAS_COCOTB:

    @cocotb.test()
    async def test_usb_get_descriptor_handshake(dut) -> None:
        await run_test_usb_get_descriptor_handshake(await start_cocotb_dut(dut))
