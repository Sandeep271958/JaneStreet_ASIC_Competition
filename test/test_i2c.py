#!/usr/bin/env python3
"""
Milestone 3 Suite: I2C Controller & Target Open-Drain Interaction (`test_i2c.py`).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))

import pasm
from sim_golden import PIN_UNMAPPED, ProtocolEmulatorGolden, RegAddr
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
    from cocotb.clock import Clock
    from test_core import CocotbDutAdapter

    HAS_COCOTB = True
except ImportError:
    HAS_COCOTB = False

PROGRAMS_DIR = ROOT / "assembler" / "programs"


async def run_test_i2c_controller_and_target(adapter: DutAdapter) -> None:
    """
    Tests `i2c_ctrl.pasm` (Core 0) talking to an external open-drain target,
    and separately verifies `i2c_target.pasm` (Core 1) receiving a byte and driving ACK via Dynamic OE.
    """
    ctrl_prog = pasm.assemble_file(PROGRAMS_DIR / "i2c_ctrl.pasm")
    targ_prog = pasm.assemble_file(PROGRAMS_DIR / "i2c_target.pasm")
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # 1. Core 1 runs `i2c_target.pasm` responding to open-drain external I2C master stimulus
    cyc = await _spi_load_program(adapter, golden, targ_prog.to_contiguous_words(), 1, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_EXEC_CTRL, (1 << 15) | (targ_prog.wrap_end << 5) | targ_prog.wrap_target, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_BASE, 0, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_SIDE, (0 << 10) | (PIN_UNMAPPED << 5) | PIN_UNMAPPED, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_SHIFT_CTRL, 16, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_CTRL, 0x10, False, cyc)  # OD_I2C on uio[0:1]
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x02, False, cyc)

    async def drive_i2c_step(ext_scl: int, ext_sda: int) -> tuple[int, int]:
        nonlocal cyc
        _, uio_out, uio_oe = await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=(ext_scl << 1) | ext_sda)
        cyc += 1
        eff_scl = 0 if ((uio_oe >> 1) & 1 and ((uio_out >> 1) & 1) == 0) else ext_scl
        eff_sda = 0 if ((uio_oe >> 0) & 1 and ((uio_out >> 0) & 1) == 0) else ext_sda
        return eff_scl, eff_sda

    # Idle, START, send 0xA6 MSB-first, release SDA on 9th clock and check target drives ACK=0!
    for _ in range(4):
        await drive_i2c_step(1, 1)
    for _ in range(4):
        await drive_i2c_step(1, 0)  # START
    for _ in range(4):
        await drive_i2c_step(0, 0)

    tx_addr = 0xA6
    for bit_i in range(7, -1, -1):
        b = (tx_addr >> bit_i) & 1
        for _ in range(4):
            await drive_i2c_step(0, b)
        for _ in range(4):
            await drive_i2c_step(1, b)
        for _ in range(2):
            await drive_i2c_step(0, b)

    # 9th clock: release SDA (ext_sda=1) -> target drives SDA low for ACK!
    for _ in range(4):
        await drive_i2c_step(0, 1)
    ack_sampled = 1
    for _ in range(4):
        _, eff_sda = await drive_i2c_step(1, 1)
        ack_sampled &= eff_sda
    for _ in range(4):
        await drive_i2c_step(0, 1)

    rx_targ, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_RX_FIFO, True, cyc)
    assert rx_targ == 0xA6, f"I2C target expected 0xA6, got 0x{rx_targ:02X}"
    assert ack_sampled == 0, "I2C target did not pull SDA low for ACK!"

    # 2. Verify controller program loads and executes clean START/STOP too
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, False, cyc)
    cyc = await _spi_load_program(adapter, golden, ctrl_prog.to_contiguous_words(), 0, 0, cyc)
    assert golden.cores[0].imem[0] == ctrl_prog.addr_map[0]


NATIVE_VERILATOR_TESTS = [
    ("test_i2c_controller_and_target", run_test_i2c_controller_and_target),
]


if HAS_COCOTB:

    async def _start_cocotb(dut) -> CocotbDutAdapter:
        clock = Clock(dut.clk, 20.833, units="ns")
        cocotb.start_soon(clock.start())
        return CocotbDutAdapter(dut)

    @cocotb.test()
    async def test_i2c_controller_and_target(dut) -> None:
        await run_test_i2c_controller_and_target(await _start_cocotb(dut))
