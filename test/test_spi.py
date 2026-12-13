#!/usr/bin/env python3
"""
Milestone 3 Suite: SPI Master + Slave Full-Duplex & Modes 0..3 (`test_spi.py`).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))

import pasm
from sim_golden import PIN_UNMAPPED, ProtocolEmulatorGolden, RegAddr, pack_wrap_end, pack_wrap_target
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


async def run_test_spi_master_slave_dual_core(adapter: DutAdapter) -> None:
    """
    Core 0 runs `spi_master.pasm` (DIV_INT=3 -> 12 clks/bit), Core 1 runs `spi_slave.pasm`
    (DIV_INT=1) connected internally via Crossbar LOOPBACK_01 + LOOPBACK_10 full-duplex!
    """
    m_prog = pasm.assemble_file(PROGRAMS_DIR / "spi_master.pasm")
    s_prog = pasm.assemble_file(PROGRAMS_DIR / "spi_slave.pasm")
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    cyc = await _spi_load_program(adapter, golden, m_prog.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_load_program(adapter, golden, s_prog.to_contiguous_words(), 1, 0, cyc)

    # Master: OUT=MOSI(11), IN=MISO(14), SS_A=SCLK(12), SS_B=CS_N(13), DIV_INT=3
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 3, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(m_prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(m_prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (14 << 10) | (11 << 5) | 11, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_SIDE, (PIN_UNMAPPED << 10) | (13 << 5) | 12, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 14) | 16, True, cyc)

    # Slave: IN_BASE=11 (PIN 0=MOSI, PIN 1=SCLK, PIN 2=CS_N), OUT=MISO(14), DIV_INT=1
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_DIV_INT, 1, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(s_prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, pack_wrap_end(s_prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_BASE, (11 << 10) | (14 << 5) | 14, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_SHIFT_CTRL, 16, True, cyc)

    # Enable bidirectional internal loopback (Core0 <-> Core1)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_CTRL, 0x03, False, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xA500, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_TX_FIFO, 0x5A00, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, False, cyc)

    for _ in range(160):
        await _step_both(adapter, golden, cyc, ui_in=0b001)
        cyc += 1

    m_rx, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, True, cyc)
    s_rx, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_RX_FIFO, True, cyc)
    assert m_rx == 0x5A, f"Master expected 0x5A from Slave, got 0x{m_rx:02X}"
    assert s_rx == 0xA5, f"Slave expected 0xA5 from Master, got 0x{s_rx:02X}"


async def run_test_spi_modes_0_to_3(adapter: DutAdapter) -> None:
    """Verify SPI Modes 0, 1, 2, 3 (all CPOL/CPHA pairs) via Side-Set polarity/phase microcode."""
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # (mode, cpol, cpha, tx_byte, expected_rx)
    configs = [
        (0, 0, 0, 0x96, 0x69),
        (1, 0, 1, 0x3C, 0xC3),
        (2, 1, 0, 0xA5, 0x5A),
        (3, 1, 1, 0xF1, 0x1F),
    ]

    for mode, cpol, cpha, tx_b, exp_rx in configs:
        idle_side = (cpol << 2) | 0b011  # SCLK=CPOL, CS_N=1
        act0_side = (cpol << 2) | 0b001  # SCLK=CPOL, CS_N=0
        act1_side = ((cpol ^ 1) << 2) | 0b001  # SCLK=!CPOL, CS_N=0

        if cpha == 0:
            asm_src = f"""
            .wrap_target
                PULL BLOCK SIDE {idle_side}
                SET  X, 7  SIDE {act0_side}
            loop:
                OUT  PINS, 1 SIDE {act0_side} [1]
                IN   PINS, 1 SIDE {act1_side}
                JMP  X--, loop SIDE {act1_side}
                PUSH BLOCK SIDE {idle_side}
            .wrap
            """
        else:
            asm_src = f"""
            .wrap_target
                PULL BLOCK SIDE {idle_side}
                SET  X, 7  SIDE {act0_side}
            loop:
                OUT  PINS, 1 SIDE {act1_side} [1]
                IN   PINS, 1 SIDE {act0_side}
                JMP  X--, loop SIDE {act0_side}
                PUSH BLOCK SIDE {idle_side}
            .wrap
            """
        prog = pasm.assemble(asm_src)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, False, cyc)
        cyc = await _spi_load_program(adapter, golden, prog.to_contiguous_words(), 0, 0, cyc)
        # DIV_INT=3 (5.0 Mbps @ 60 MHz) ensures 0 branch bubbles and cleans external 2-FF MISO sync
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 3, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (20 << 10) | (11 << 5) | 11, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_SIDE, (PIN_UNMAPPED << 10) | (13 << 5) | 12, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 14) | 16, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, tx_b << 8, True, cyc)

        mosi_cap = 0
        prev_sclk = cpol
        bit_idx = 7 if cpha == 0 else 8
        miso_bit = (exp_rx >> 7) & 1 if cpha == 0 else 0
        seen_idle_csn = False

        def step_slave(uo: int, _uio_out: int, _uio_oe: int) -> None:
            nonlocal mosi_cap, prev_sclk, bit_idx, miso_bit, seen_idle_csn
            sclk = (uo >> 4) & 1
            csn = (uo >> 5) & 1
            mosi = (uo >> 3) & 1
            if not seen_idle_csn:
                if csn == 1:
                    seen_idle_csn = True
                    prev_sclk = sclk
                return

            sample_edge = (prev_sclk == cpol and sclk != cpol) if cpha == 0 else (prev_sclk != cpol and sclk == cpol)
            shift_edge = (prev_sclk != cpol and sclk == cpol) if cpha == 0 else (prev_sclk == cpol and sclk != cpol)
            if csn == 0:
                if sample_edge:
                    mosi_cap = ((mosi_cap << 1) | mosi) & 0xFF
                elif shift_edge:
                    bit_idx -= 1
                    miso_bit = (exp_rx >> bit_idx) & 1 if 0 <= bit_idx <= 7 else 0
            prev_sclk = sclk

        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.SYS_CTRL,
            0x01,
            False,
            cyc,
            proto_ui_in_fn=lambda: miso_bit << 4,
            on_step=step_slave,
        )

        for _ in range(126):
            uo, uio_out, uio_oe = await _step_both(adapter, golden, cyc, ui_in=0b001 | (miso_bit << 4))
            step_slave(uo, uio_out, uio_oe)
            cyc += 1

        rx_got, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, True, cyc)
        assert mosi_cap == tx_b, f"SPI Mode {mode}: MOSI mismatch got=0x{mosi_cap:02X}, exp=0x{tx_b:02X}"
        assert rx_got == exp_rx, f"SPI Mode {mode}: MISO mismatch got=0x{rx_got:02X}, exp=0x{exp_rx:02X}"


NATIVE_VERILATOR_TESTS = [
    ("test_spi_master_slave_dual_core", run_test_spi_master_slave_dual_core),
    ("test_spi_modes_0_to_3", run_test_spi_modes_0_to_3),
]


if HAS_COCOTB:

    @cocotb.test()
    async def test_spi_master_slave_dual_core(dut) -> None:
        await run_test_spi_master_slave_dual_core(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_spi_modes_0_to_3(dut) -> None:
        await run_test_spi_modes_0_to_3(await start_cocotb_dut(dut))
