#!/usr/bin/env python3
"""
Milestone 3 Suite: Runtime Protocol Switching, SWD Turnaround & Dual-Core Self-Test (`test_protocols.py`).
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
    PIN_UNMAPPED,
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


async def run_test_runtime_protocol_switching(adapter: DutAdapter) -> None:
    """
    Reprogram a single ASIC continuously across UART -> SPI -> I2C -> USB
    without toggling hardware rst_n, proving post-fabrication flexibility.
    """
    uart_prog = pasm.assemble_file(PROGRAMS_DIR / "uart_tx.pasm")
    spi_prog = pasm.assemble_file(PROGRAMS_DIR / "spi_master.pasm")
    usb_prog = pasm.assemble_file(PROGRAMS_DIR / "usb_ls_tx.pasm")

    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # Session 1: UART TX
    cyc = await _spi_load_program(adapter, golden, uart_prog.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(uart_prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(uart_prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, ord("U"), True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)
    for _ in range(100):
        await _step_both(adapter, golden, cyc, ui_in=0b001)
        cyc += 1

    # Session 2: Runtime Reconfig (soft reset only, no rst_n) -> SPI Master
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, False, cyc)
    cyc = await _spi_load_program(adapter, golden, spi_prog.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(spi_prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(spi_prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (20 << 10) | (11 << 5) | 11, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_SIDE, (PIN_UNMAPPED << 10) | (13 << 5) | 12, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 14) | 16, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0x5500, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc, proto_ui_in=(1 << 4))
    for _ in range(50):
        await _step_both(adapter, golden, cyc, ui_in=0b001 | (1 << 4))
        cyc += 1
    rx_spi, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, True, cyc)
    assert rx_spi == 0xFF

    # Session 3: Runtime Reconfig -> USB Low-Speed NRZI + Stuffing + CRC-16
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, False, cyc)
    cyc = await _spi_load_program(adapter, golden, usb_prog.to_contiguous_words(), 0, 0, cyc)
    _, cyc = await _spi_load_fsm_lut(adapter, golden, 0, "nrzi", cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 2, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 8, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(usb_prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(usb_prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (0 << 10) | (2 << 5) | 2, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_WIDTH, 0x21, False, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 16, True, cyc)
    cyc = await _spi_write_reg(
        adapter,
        golden,
        RegAddr.CORE0_PLSE_CFG,
        pack_plse_cfg(LineMode.NRZI, stuff_n=6, stuff_pol=0, diff_out=True),
        2,
        cyc,
    )
    p_usb, i_usb, _ = host_align_crc(0x8005, 0xFFFF, 16, reflect=True)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_POLY, p_usb, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_INIT, i_usb, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(reflect=True), 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xC380, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0x1234, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)
    for _ in range(460):
        await _step_both(adapter, golden, cyc, ui_in=0b001)
        cyc += 1


async def run_test_swd_host_turnaround(adapter: DutAdapter) -> None:
    """Verify `swd_host.pasm` single-cycle Dynamic OE turnaround and 3-bit ACK capture."""
    swd_prog = pasm.assemble_file(PROGRAMS_DIR / "swd_host.pasm")
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    cyc = await _spi_load_program(adapter, golden, swd_prog.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(swd_prog.wrap_target, ss_oe_en=True), 2, cyc
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(swd_prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (6 << 10) | (6 << 5) | 6, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_SIDE, (6 << 10) | (PIN_UNMAPPED << 5) | 12, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 14) | (1 << 13) | (1 << 12) | 16, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0x00A5, True, cyc)  # 8-bit SWD header
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xCAFE, True, cyc)  # 16-bit write data
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)

    # Simulate target driving ACK = 3'b001 (LSB-first: 1, 0, 0) whenever SWDIO OE == 0
    ack_bits = [1, 0, 0]
    ack_idx = 0
    prev_swclk = 0
    in_ack_phase = False
    oe_drops = 0

    for _ in range(130):
        swdio_oe = (golden.uio_oe >> 6) & 1
        if swdio_oe == 0 and cyc > 10:
            oe_drops += 1
        target_dio = ack_bits[min(ack_idx, 2)] if (swdio_oe == 0 and in_ack_phase) else 1

        uo, _, uio_oe = await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=(target_dio << 6))
        swclk = (uo >> 4) & 1
        if (uio_oe >> 6) & 1 == 0 and prev_swclk == 0 and swclk == 1:
            if not in_ack_phase:
                in_ack_phase = True  # First Trn rising edge completes turnaround
            else:
                ack_idx += 1
        prev_swclk = swclk
        cyc += 1

    rx_ack, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, True, cyc)
    assert oe_drops > 0
    assert rx_ack == 0b001, f"SWD ACK mismatch: got 0b{rx_ack:03b}, expected 0b001"


async def run_test_dual_core_self_test_loopback(adapter: DutAdapter) -> None:
    """Run `loopback_dual.pasm` self-test with BYPASS_PADS=1 + LOOPBACK_01=1."""
    tx_prog = pasm.assemble_file(PROGRAMS_DIR / "loopback_dual.pasm")
    rx_prog = pasm.assemble("""
    .origin 0
        WAIT  1 IRQ 0
        SET   X, 15
        IRQ   CLEAR 0
        NOP                 [3]
    rx_loop:
        IN    PINS, 1       [2]
        JMP   X--, rx_loop
        PUSH  NOBLOCK
        JMP   0
    """)
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    cyc = await _spi_load_program(adapter, golden, tx_prog.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_load_program(adapter, golden, rx_prog.to_contiguous_words(), 1, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(tx_prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(tx_prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_BASE, (10 << 10) | (12 << 5) | 12, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_SHIFT_CTRL, (1 << 13) | (1 << 12) | 16, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_CTRL, 0x09, False, cyc)  # LOOPBACK_01 | BYPASS_PADS
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xA55A, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, False, cyc)

    for _ in range(130):
        uo, uio_out, uio_oe = await _step_both(adapter, golden, cyc, ui_in=0b001)
        assert (uo & 0xFC) == 0 and uio_oe == 0, "BYPASS_PADS failed to isolate external pads!"
        cyc += 1

    rx1, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_RX_FIFO, True, cyc)
    assert rx1 == 0xA55A, f"Dual-core loopback expected 0xA55A, got 0x{rx1:04X}"


async def run_test_register_map_and_coverage_closure(adapter: DutAdapter) -> None:
    """
    Exercise complete SPI register space (0x00..0x22 + CMD=11 FIFO streaming + IRQ W1C),
    OUT/MOV PC & EXEC, IN CRC, PUSH/PULL blocking stalls, SET PLSE SE0, CRC-8,
    multi-depth deglitch filters (2/3/4/5-stage), and XBAR_OD_MASK open-drain crossbar mode.
    """
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # 1. Complete SPI register read/write sweep across Core 0, Core 1 & XBAR (v3.1 widths)
    rw_cases = [
        (RegAddr.CORE0_DIV_INT, 0xA55A, 2, 0xA55A),
        (RegAddr.CORE0_DIV_INT, 0x0000, 2, 0x0001),
        (RegAddr.CORE0_DIV_FRAC, 0xA5, 1, 0xA5),
        (RegAddr.CORE0_DIV_FRAC, 0x5A, 1, 0x5A),
        (RegAddr.CORE1_DIV_INT, 0x5AA5, 2, 0x5AA5),
        (RegAddr.CORE1_DIV_INT, 0x0000, 2, 0x0001),
        (RegAddr.CORE1_DIV_FRAC, 0x5A, 1, 0x5A),
        (RegAddr.CORE0_PLSE_CFG, 0x1A5A, 2, 0x1A5A),
        (RegAddr.CORE0_PLSE_POLY, 0x04C1A55A, 4, 0x04C1A55A),
        (RegAddr.CORE0_PLSE_INIT, 0xCAFE5AA5, 4, 0xCAFE5AA5),
        (RegAddr.CORE0_PLSE_CTRL, 0xFF, 1, 0xBC),
        (RegAddr.CORE0_PLSE_FILT, 0x0F, 1, 0x0F),
        (RegAddr.CORE1_PLSE_CFG, 0x0CA5, 2, 0x0CA5),
        (RegAddr.CORE1_PLSE_POLY, 0x10211021, 4, 0x10211021),
        (RegAddr.CORE1_PLSE_INIT, 0x1234A55A, 4, 0x1234A55A),
        (RegAddr.CORE1_PLSE_CTRL, 0xDF, 1, 0x9C),
        (RegAddr.CORE1_PLSE_FILT, 0x0F, 1, 0x0F),
        (RegAddr.WIRE_MEM_CFG, 0xA51A, 2, 0xA51A),
        (RegAddr.WIRE_MEM_CFG, 0x0000, 2, 0x0000),
        (RegAddr.STREAM_LEN, 0x055A, 2, 0x055A),
        (RegAddr.STREAM_LEN, 0x0000, 2, 0x0000),
        (RegAddr.XBAR_CTRL, 0x3F, 1, 0x3F),
        (RegAddr.XBAR_OD_MASK, 0xA5, 1, 0xA5),
        (RegAddr.CORE0_WRAP_TARGET, 0x83E5, 2, 0x83E5),
        (RegAddr.CORE0_WRAP_END, 0x0123, 2, 0x0123),
        (RegAddr.CORE0_SHIFT_CTRL, 0x3210, 2, 0x3210),
        (RegAddr.CORE0_PIN_BASE, 0x5084, 2, 0x5084),
        (RegAddr.CORE0_PIN_SIDE, 0x7FFE, 2, 0x7FFE),
        (RegAddr.CORE0_PIN_WIDTH, 0x22, 1, 0x22),
        (RegAddr.CORE1_WRAP_TARGET, 0x83E5, 2, 0x83E5),
        (RegAddr.CORE1_WRAP_END, 0x0123, 2, 0x0123),
        (RegAddr.CORE1_SHIFT_CTRL, 0x3210, 2, 0x3210),
        (RegAddr.CORE1_PIN_BASE, 0x5084, 2, 0x5084),
        (RegAddr.CORE1_PIN_SIDE, 0x7FFE, 2, 0x7FFE),
        (RegAddr.CORE1_PIN_WIDTH, 0x22, 1, 0x22),
        (RegAddr.C0_PLSE_BIT_CLKS, 0x1234, 2, 0x1234),
        (RegAddr.C0_PLSE_BIT_CLKS, 0x0000, 2, 0x0001),
        (RegAddr.C1_PLSE_BIT_CLKS, 0x5678, 2, 0x5678),
        (RegAddr.C1_PLSE_BIT_CLKS, 0x0000, 2, 0x0001),
    ]
    for addr, val, width, exp in rw_cases:
        cyc = await _spi_write_reg(adapter, golden, addr, val, width, cyc)
        rb, cyc = await _spi_read_reg(adapter, golden, addr, width, cyc)
        assert rb == exp, f"Reg 0x{addr:02X} expected 0x{exp:X}, got 0x{rb:X}"

    # Hit read-only / status / unmapped default addresses cleanly
    for addr, width in [
        (RegAddr.SYS_CTRL, 1),
        (RegAddr.SYS_STATUS, 2),
        (RegAddr.C0_DBG_STATUS, 2),
        (RegAddr.C1_DBG_STATUS, 2),
        (RegAddr.CORE0_CRC_VAL, 4),
        (RegAddr.CORE1_CRC_VAL, 4),
        (RegAddr.IRQ_FLAGS, 1),
        (RegAddr.ASSERT_LOG, 4),
    ]:
        _, cyc = await _spi_read_reg(adapter, golden, addr, width, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_THRESH, 0x0000_0000, 4, cyc)

    # Restore clean defaults and soft-reset cores
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_FRAC, 0x00, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_DIV_FRAC, 0x00, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_CTRL, 0x00, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_OD_MASK, 0x10, 1, cyc)  # Open-drain uio[4] (CAN TX)

    # 2. Core 0: OUT PC / OUT EXEC / MOV PC / MOV EXEC / SET PLSE SE0 / CRC-8 / PUSH stall / PULL stall
    prog_c0 = pasm.assemble(
        """
        .program cov_core0
        .wrap_target
            SET PINDIRS, 1
            SET PINS, 1
            SET PINS, 0
            SET PLSE, 2
            SET PLSE, 6
            SET PLSE, 2
            PULL BLOCK
            OUT EXEC, 16
            NOP
            PULL BLOCK
            OUT PC, 5
            NOP
        after_out_pc:
            PULL BLOCK
            OUT Y, 16
            MOV EXEC, Y
            NOP
            SET X, after_mov_pc
            MOV PC, X
            NOP
        after_mov_pc:
            PULL BLOCK
            OUT PINS, 1
            OUT PINS, 1
            IN CRC, 8
            PUSH BLOCK
            IRQ SET 3
        hold_here:
            JMP hold_here
        .wrap
        """
    )
    after_out_pc_addr = prog_c0.labels["after_out_pc"]
    prog_c1 = pasm.assemble(
        """
        .program cov_core1
        .wrap_target
            IN PINS, 8
            PUSH BLOCK
            IRQ SET 5
        wait_forever:
            JMP wait_forever
        .wrap
        """
    )

    cyc = await _spi_load_program(adapter, golden, prog_c0.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_load_program(adapter, golden, prog_c1.to_contiguous_words(), 1, 0, cyc)

    # Core 0 config: pin 4 (PROTO_IO[4] / uio[4] open-drain), out_shiftdir=LSB, CRC-8 width=8 dir=0 en=1
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (20 << 10) | (4 << 5) | 4, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_WIDTH, 0x22, False, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 0x210, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog_c0.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog_c0.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(LineMode.DIRECT), 2, cyc)
    p_crc8, i_crc8, _ = host_align_crc(0x0007, 0x00FF, 8, reflect=True)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_POLY, p_crc8, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_INIT, i_crc8, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(en=True, reflect=True, direction=0), 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_FILT, 0x00, False, cyc)

    # Core 1 config: IN base=20 (ui_in[4..7] + wrap)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_BASE, (20 << 10) | (7 << 5) | 7, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_WIDTH, 0x11, False, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_SHIFT_CTRL, 0x1210, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(prog_c1.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, pack_wrap_end(prog_c1.wrap_end), 2, cyc)

    # Enable Core 0 first with empty TX FIFO -> hits PULL BLOCK stall and open-drain high/low!
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)
    for _ in range(15):
        await _step_both(adapter, golden, cyc)
        cyc += 1
    st0, cyc = await _spi_read_reg(adapter, golden, RegAddr.SYS_STATUS, 2, cyc)
    assert (st0 & 0x01) == 0, f"Expected Core 0 stalled on PULL BLOCK, SYS_STATUS=0x{st0:04X}"

    # Stream TX words via CMD=11 (`ADDR[1:0]=00` -> Core 0 TX_FIFO):
    # word 0 = 0x6207 (`SET X, 7` via OUT EXEC), word 1 = after_out_pc_addr (via OUT PC),
    # word 2 = 0x6209 (`SET X, 9` via MOV EXEC), word 3 = 0xA55A (payload bits for CRC-8)
    stream_words = [0x6207, after_out_pc_addr, 0x6209, 0xA55A]
    stream_payload = [(0b11 << 6) | 0x00]
    for w in stream_words:
        stream_payload.extend([w & 0xFF, (w >> 8) & 0xFF])
    _, cyc = await _spi_transfer_both(adapter, golden, stream_payload, cyc)

    # Also test CMD=11 on CORE1_TX_FIFO (`ADDR[1:0]=01`, 2 words) so Core 1 TX path hits CMD=11 too
    c1_stream = [(0b11 << 6) | 0x01, 0x11, 0x22, 0x33, 0x44]
    _, cyc = await _spi_transfer_both(adapter, golden, c1_stream, cyc)

    for _ in range(36):
        await _step_both(adapter, golden, cyc)
        cyc += 1

    crc_obs, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_CRC_VAL, 4, cyc)
    crc_rx0, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, True, cyc)
    assert (crc_rx0 & 0xFF) == (crc_obs & 0xFF), (
        f"IN CRC 8 mismatch: rx=0x{crc_rx0:04X}, reg=0x{crc_obs:04X}"
    )

    # 3. Verify IRQ_FLAGS set and Host W1C clear + Core 1 multi-depth deglitch filters (depths 0..3) & RX FIFO full stall
    irq_rb, cyc = await _spi_read_reg(adapter, golden, RegAddr.IRQ_FLAGS, False, cyc)
    assert irq_rb & (1 << 3), f"Expected IRQ flag 3 set, got 0x{irq_rb:02X}"
    cyc = await _spi_write_reg(adapter, golden, RegAddr.IRQ_FLAGS, 0xFF, False, cyc)
    irq_after, cyc = await _spi_read_reg(adapter, golden, RegAddr.IRQ_FLAGS, False, cyc)
    assert irq_after == 0, f"Expected IRQ_FLAGS cleared by W1C, got 0x{irq_after:02X}"

    # Sweep Core 1 deglitch_en=1 with filter_depth = 0, 1, 2, 3 while toggling ui_in[4..7] & uio[0..7]
    for depth in range(4):
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PLSE_FILT, (depth << 1) | 0x01, False, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x02, False, cyc)
        for step_idx in range(16):
            ui_val = ((step_idx % 3) != 0) * 0xF0
            uio_val = ((step_idx % 2) == 0) * 0xA5
            await _step_both(adapter, golden, cyc, ui_in=ui_val | 0x01, uio_in=uio_val)
            cyc += 1
        # Soft-reset Core 1 & drain RX FIFO before reloading loop
        _, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_RX_FIFO, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x08, False, cyc)

    # 4. Trigger PUSH blocking on full RX FIFO (Core 1 pushing 5 times with depth=4 FIFO)
    push_prog = pasm.assemble(
        """
        .program push_fill
        .wrap_target
            IN NULL, 16
            PUSH BLOCK
        .wrap
        """
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x08, False, cyc)
    cyc = await _spi_load_program(adapter, golden, push_prog.to_contiguous_words(), 1, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(push_prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, pack_wrap_end(push_prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x02, False, cyc)
    for _ in range(25):
        await _step_both(adapter, golden, cyc)
        cyc += 1
    st1, cyc = await _spi_read_reg(adapter, golden, RegAddr.SYS_STATUS, 2, cyc)
    assert (st1 & 0x02) == 0, f"Expected Core 1 stalled on full RX FIFO PUSH, SYS_STATUS=0x{st1:04X}"
    # Drain one word so Core 1 unblocks
    _, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_RX_FIFO, True, cyc)
    for _ in range(4):
        await _step_both(adapter, golden, cyc)
        cyc += 1

    # 5. Exercise remaining Core 0 ISA control-flow, ALU invert/reverse, MOV/IN/NOBLOCK branches
    isa_cov = pasm.assemble(
        """
        .program isa_cov
            SET X, 0
            JMP !X, x_nonzero
        x_nonzero:
            SET X, 1
            JMP !X, y_zero
        y_zero:
            SET Y, 0
            JMP !Y, y_nonzero
        y_nonzero:
            SET Y, 1
            JMP !Y, xy_cmp
        xy_cmp:
            JMP X!=Y, xy_diff
        xy_diff:
            SET Y, 2
            JMP X!=Y, y_loop
        y_loop:
            JMP Y--, y_loop
            MOV X, ~Y
            MOV Y, ::X
            MOV ISR, X
            MOV OSR, Y
            MOV PINS, X
            JMP !OSRE, osre_skip
        osre_skip:
            MOV X, STATUS
            MOV X, CRC
            IN X, 8
            IN Y, 8
            IN ISR, 8
            IN OSR, 8
            IN STATUS, 8
            PULL NOBLOCK
            PUSH NOBLOCK
            PUSH NOBLOCK
            PUSH NOBLOCK
            PUSH NOBLOCK
            PUSH NOBLOCK
        cov_done:
            JMP cov_done
        """
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, False, cyc)
    cyc = await _spi_load_program(adapter, golden, isa_cov.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(31), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)
    for _ in range(50):
        await _step_both(adapter, golden, cyc)
        cyc += 1


NATIVE_VERILATOR_TESTS = [
    ("test_runtime_protocol_switching", run_test_runtime_protocol_switching),
    ("test_swd_host_turnaround", run_test_swd_host_turnaround),
    ("test_dual_core_self_test_loopback", run_test_dual_core_self_test_loopback),
    ("test_register_map_and_coverage_closure", run_test_register_map_and_coverage_closure),
]


if HAS_COCOTB:

    @cocotb.test()
    async def test_runtime_protocol_switching(dut) -> None:
        await run_test_runtime_protocol_switching(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_swd_host_turnaround(dut) -> None:
        await run_test_swd_host_turnaround(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_dual_core_self_test_loopback(dut) -> None:
        await run_test_dual_core_self_test_loopback(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_register_map_and_coverage_closure(dut) -> None:
        await run_test_register_map_and_coverage_closure(await start_cocotb_dut(dut))
