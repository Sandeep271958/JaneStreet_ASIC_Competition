#!/usr/bin/env python3
"""
Milestone 1 Differential Co-Simulation Testbench (Cocotb + Native Verilator).

Verifies bit-exact, cycle-by-cycle equivalence between synthesizable RTL
(`tt_um_sandeep271958_uplse`) and `sim_golden.ProtocolEmulatorGolden` across:
  1. Host SPI slave register read/write and burst 512x32 imem loading.
  2. UART 8N1 TX with 16.8 fractional clock divider (`uart_tx.pasm`).
  3. SPI Mode 0 Master (`spi_master.pasm`) full-duplex via Side-Set.
  4. I2C Open-Drain Controller (`i2c_ctrl.pasm`) with Dynamic OE + clock stretching.
  5. Dual-core IRQ synchronization and internal crossbar loopback (`LOOPBACK_01`).
  6. 10,000+ randomized instruction cycles across all 13 ISA v3.1 opcodes,
     side-set combinations, delays, shifts, FIFOs, and branches.
"""

from __future__ import annotations

import os
import random
import sys
from pathlib import Path
from typing import Callable, List, Optional, Protocol

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))

import pasm
from sim_golden import (
    PIN_UNMAPPED,
    ProtocolEmulatorGolden,
    RegAddr,
    pack_wrap_end,
    pack_wrap_target,
    render_ascii_waveform,
)

try:
    import cocotb
    from cocotb.clock import Clock
    from cocotb.triggers import FallingEdge, RisingEdge

    HAS_COCOTB = True
except ImportError:
    HAS_COCOTB = False


PROGRAMS_DIR = ROOT / "assembler" / "programs"


class DutAdapter(Protocol):
    rst_n: int
    ena: int
    ui_in: int
    uio_in: int

    async def step(self) -> None: ...
    def read_outputs(self) -> tuple[int, int, int]: ...


if HAS_COCOTB:

    class CocotbDutAdapter:
        """Wraps a live Cocotb DUT handle behind the shared DutAdapter protocol."""

        def __init__(self, dut):
            self._dut = dut
            self.rst_n = 0
            self.ena = 1
            self.ui_in = 0
            self.uio_in = 0

        async def step(self) -> None:
            self._dut.rst_n.value = self.rst_n & 1
            self._dut.ena.value = self.ena & 1
            self._dut.ui_in.value = self.ui_in & 0xFF
            self._dut.uio_in.value = self.uio_in & 0xFF
            await RisingEdge(self._dut.clk)
            await FallingEdge(self._dut.clk)

        def read_outputs(self) -> tuple[int, int, int]:
            return (
                int(self._dut.uo_out.value),
                int(self._dut.uio_out.value),
                int(self._dut.uio_oe.value),
            )


async def _step_both(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    cycle: int,
    ui_in: int = 0,
    uio_in: int = 0,
    rst_n: int = 1,
    ena: int = 1,
) -> tuple[int, int, int]:
    """Advance RTL and golden model by 1 clock cycle and assert bit-exact pin equality."""
    adapter.rst_n = rst_n
    adapter.ena = ena
    adapter.ui_in = ui_in
    adapter.uio_in = uio_in
    await adapter.step()

    golden.step(ui_in=ui_in, uio_in=uio_in, rst_n=rst_n, ena=ena)
    rtl_uo, rtl_uio_out, rtl_uio_oe = adapter.read_outputs()

    assert rtl_uo == golden.uo_out, (
        f"[Cycle {cycle}] uo_out mismatch! RTL=0x{rtl_uo:02X}, Golden=0x{golden.uo_out:02X}"
    )
    assert rtl_uio_out == golden.uio_out, (
        f"[Cycle {cycle}] uio_out mismatch! RTL=0x{rtl_uio_out:02X}, Golden=0x{golden.uio_out:02X}"
    )
    assert rtl_uio_oe == golden.uio_oe, (
        f"[Cycle {cycle}] uio_oe mismatch! RTL=0x{rtl_uio_oe:02X}, Golden=0x{golden.uio_oe:02X}"
    )
    return rtl_uo, rtl_uio_out, rtl_uio_oe


async def _reset_both(adapter: DutAdapter, golden: ProtocolEmulatorGolden, cycles: int = 5) -> int:
    # Drive one pre-check reset cycle so async-assert rst_sync_pipe clears
    # deterministically under Verilator --x-initial unique and 4-state GLS.
    adapter.rst_n = 0
    adapter.ena = 1
    adapter.ui_in = 0x01
    adapter.uio_in = 0
    await adapter.step()
    golden.step(ui_in=0x01, uio_in=0, rst_n=0, ena=1)
    for c in range(cycles):
        await _step_both(adapter, golden, cycle=c, ui_in=0x01, rst_n=0, ena=1)
    # Two synchronized reset-release cycles (rst_sync_pipe: 00 -> 01 -> 11)
    for r in range(2):
        await _step_both(adapter, golden, cycle=cycles + r, ui_in=0x01, rst_n=1, ena=1)
    return cycles + 2


async def _spi_transfer_both(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    tx_bytes: List[int],
    cycle_start: int,
    uio_in: int = 0,
    clks_per_half: int = 6,
    jitter_seq: tuple[int, ...] = (),
    proto_ui_in: int = 0,
    proto_ui_in_fn: Optional[Callable[[], int]] = None,
    on_step: Optional[Callable[[int, int, int], None]] = None,
) -> tuple[List[int], int]:
    """Execute SPI Mode 0 transaction at <= f_clk/12 (default 5.0 MHz @ 60 MHz) across 2-FF CDC."""
    rx_bytes: List[int] = []
    cyc = cycle_start
    j_idx = 0

    def next_half() -> int:
        nonlocal j_idx
        if jitter_seq:
            val = jitter_seq[j_idx % len(jitter_seq)]
            j_idx += 1
            return val
        return clks_per_half

    async def step_spi(spi_bits: int) -> int:
        nonlocal cyc
        extra = proto_ui_in_fn() if proto_ui_in_fn is not None else proto_ui_in
        ui_val = (spi_bits & 0x07) | (extra & 0xF8)
        uo_val, uio_out_val, uio_oe_val = await _step_both(adapter, golden, cyc, ui_in=ui_val, uio_in=uio_in)
        if on_step is not None:
            on_step(uo_val, uio_out_val, uio_oe_val)
        cyc += 1
        return uo_val

    # Pull CS_N low cleanly before first rising edge
    for _ in range(next_half()):
        await step_spi(0b000)

    for b in tx_bytes:
        rx_b = 0
        for bit_idx in range(7, -1, -1):
            mosi = (b >> bit_idx) & 1
            uo = 0
            # SCLK=0, drive MOSI and let 2-FF CDC + MISO settle before rising edge
            for _ in range(next_half()):
                uo = await step_spi(mosi << 2)
            rx_b = (rx_b << 1) | (uo & 1)
            # SCLK=1, slave samples MOSI cleanly after 2-FF sync
            for _ in range(next_half()):
                await step_spi((mosi << 2) | 0b010)
        rx_bytes.append(rx_b)

    # SCLK=0, deassert CS_N=1 for >= 1 half-period so synchronizer settles to idle
    for _ in range(next_half()):
        await step_spi(0b001)
    return rx_bytes, cyc


async def _spi_write_reg(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    addr: int,
    val: int,
    width: int | bool,
    cyc: int,
    proto_ui_in: int = 0,
    proto_ui_in_fn: Optional[Callable[[], int]] = None,
    on_step: Optional[Callable[[int, int, int], None]] = None,
) -> int:
    nbytes = 2 if width is True else (1 if width is False else int(width))
    payload = [(0b01 << 6) | (addr & 0x3F)]
    for i in range(nbytes):
        payload.append((val >> (8 * i)) & 0xFF)
    _, cyc = await _spi_transfer_both(
        adapter,
        golden,
        payload,
        cyc,
        proto_ui_in=proto_ui_in,
        proto_ui_in_fn=proto_ui_in_fn,
        on_step=on_step,
    )
    return cyc


async def _spi_read_reg(
    adapter: DutAdapter, golden: ProtocolEmulatorGolden, addr: int, width: int | bool, cyc: int
) -> tuple[int, int]:
    nbytes = 2 if width is True else (1 if width is False else int(width))
    payload = [(0b00 << 6) | (addr & 0x3F)] + [0x00] * nbytes
    rx, cyc = await _spi_transfer_both(adapter, golden, payload, cyc)
    val = 0
    for i in range(nbytes):
        val |= rx[1 + i] << (8 * i)
    return val, cyc


async def _spi_load_program(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    words: List[int],
    core_id: int,
    origin: int,
    cyc: int,
) -> int:
    addr_reg = RegAddr.CORE0_MEM_ADDR if (core_id & 1) == 0 else RegAddr.CORE1_MEM_ADDR
    cyc = await _spi_write_reg(adapter, golden, addr_reg, origin & 0x1FF, 2, cyc)
    payload = [(0b10 << 6) | ((core_id & 1) << 5)]
    for w in words:
        payload.extend([w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0xFF, (w >> 24) & 0xFF])
    _, cyc = await _spi_transfer_both(adapter, golden, payload, cyc)
    return cyc


async def _spi_load_fsm_lut(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    core_id: int,
    preset_name: str,
    cyc: int,
):
    """Compile a `tools/linecode_verify.py` preset and load all 24 LUT entries over Host SPI."""
    tools_dir = str(ROOT / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    from linecode_verify import PRESETS, verify_line_code

    spec = PRESETS[preset_name]
    rep = verify_line_code(spec, use_z3=False)
    mem_addr_reg = RegAddr.CORE0_MEM_ADDR if (core_id & 1) == 0 else RegAddr.CORE1_MEM_ADDR
    fsm_port_reg = RegAddr.CORE0_FSM_PORT if (core_id & 1) == 0 else RegAddr.CORE1_FSM_PORT
    cyc = await _spi_write_reg(adapter, golden, mem_addr_reg, 0, 2, cyc)
    for w in rep.tx_packed:
        cyc = await _spi_write_reg(adapter, golden, fsm_port_reg, w, 2, cyc)
    if rep.rx_packed is not None:
        for w in rep.rx_packed:
            cyc = await _spi_write_reg(adapter, golden, fsm_port_reg, w, 2, cyc)
    return spec, cyc


# ---------------------------------------------------------------------------
# Differential Test Scenarios (Shared by Cocotb & Native Verilator)
# ---------------------------------------------------------------------------

async def run_test_host_spi_and_registers(adapter: DutAdapter) -> None:
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 416, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_FRAC, 171, False, cyc)
    div_int_rb, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_DIV_INT, True, cyc)
    div_frac_rb, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_DIV_FRAC, False, cyc)

    assert div_int_rb == 416, f"Expected 416, got {div_int_rb}"
    assert div_frac_rb == 171, f"Expected 171, got {div_frac_rb}"

    # Burst load 4 32-bit instructions to Core 0 & Core 1
    words0 = [0x80012345, 0x00000601, 0xA5A3ABCD, 0x12307B08]
    words1 = [0x00000480, 0x10028201, 0x00018400, 0x80000000]
    cyc = await _spi_load_program(adapter, golden, words0, core_id=0, origin=0, cyc=cyc)
    cyc = await _spi_load_program(adapter, golden, words1, core_id=1, origin=0, cyc=cyc)
    assert golden.cores[0].imem[:4] == words0
    assert golden.cores[1].imem[:4] == words1

    # Verify 2-FF CDC stability under asymmetric jittered SPI clocks (~4.3-6.0 MHz @ 60 MHz)
    jitter = (5, 7, 6, 5, 6, 7)
    _, cyc = await _spi_transfer_both(
        adapter, golden, [(0b01 << 6) | RegAddr.CORE1_DIV_INT, 0x34, 0x12], cyc, jitter_seq=jitter
    )
    rx_jit, cyc = await _spi_transfer_both(
        adapter, golden, [(0b00 << 6) | RegAddr.CORE1_DIV_INT, 0x00, 0x00], cyc, jitter_seq=jitter
    )
    rb_jit = rx_jit[1] | (rx_jit[2] << 8)
    assert rb_jit == 0x1234, f"Expected jittered CDC readback 0x1234, got 0x{rb_jit:04X}"


async def run_test_uart_tx_differential(adapter: DutAdapter) -> None:
    prog = pasm.assemble_file(PROGRAMS_DIR / "uart_tx.pasm")
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    cyc = await _spi_load_program(adapter, golden, prog.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2, cyc)
    # Use DIV_INT=3, DIV_FRAC=128 (avg 3.5 clks/tick) to verify fractional divider + UART TX in RTL!
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 3, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_FRAC, 128, False, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, ord("A"), True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, ord("Z"), True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)

    uart_trace = []
    for _ in range(700):
        uo, _, _ = await _step_both(adapter, golden, cyc, ui_in=0b001)
        uart_trace.append((uo >> 2) & 1)
        cyc += 1

    # Verify UART transitions occurred on both RTL and Golden identically
    assert 0 in uart_trace and 1 in uart_trace
    assert len(golden.cores[0].tx_fifo) == 0


async def run_test_spi_and_i2c_differential(adapter: DutAdapter) -> None:
    spi_prog = pasm.assemble_file(PROGRAMS_DIR / "spi_master.pasm")
    i2c_prog = pasm.assemble_file(PROGRAMS_DIR / "i2c_ctrl.pasm")
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # 1. SPI Mode 0 on Core 0
    cyc = await _spi_load_program(adapter, golden, spi_prog.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(spi_prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(spi_prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (20 << 10) | (11 << 5) | 11, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_SIDE, (PIN_UNMAPPED << 10) | (13 << 5) | 12, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 14) | 16, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xA500, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)

    # Toggle EXT_IN0 (MISO=ui_in[4]) dynamically over 60 cycles
    for k in range(60):
        miso_bit = (0x5A >> (7 - ((k // 4) & 7))) & 1
        await _step_both(adapter, golden, cyc, ui_in=0b001 | (miso_bit << 4))
        cyc += 1

    rx_spi, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, True, cyc)
    assert rx_spi != 0

    # 2. Switch runtime to I2C Open-Drain on Core 0 (with soft reset)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, False, cyc)  # sw_rst core 0, disable
    cyc = await _spi_load_program(adapter, golden, i2c_prog.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(i2c_prog.wrap_target, ss_oe_en=True), 2, cyc
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(i2c_prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 0, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_SIDE, (0 << 10) | (PIN_UNMAPPED << 5) | 1, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 14) | 16, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_OD_MASK, 0x03, False, cyc)  # Open-drain uio[1:0]
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xA600, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)

    # Run 180 cycles with simulated slave clock stretch and ACK on uio_in
    prev_scl = 1
    rising_clocks = 0
    stretch_rem = 0
    stretch_done = False
    for k in range(180):
        # Slave pulls SDA low on 9th clock (when master releases SDA for ACK)
        slave_sda_low = rising_clocks in (8, 9) and ((golden.uio_oe & 1) == 0)
        if rising_clocks == 3 and prev_scl == 0 and not stretch_done:
            stretch_rem = 10
            stretch_done = True
        scl_in = 0 if stretch_rem > 0 else 1
        if stretch_rem > 0:
            stretch_rem -= 1
        sda_in = 0 if slave_sda_low else 1

        _, uio_out_val, uio_oe_val = await _step_both(
            adapter, golden, cyc, ui_in=0b001, uio_in=(scl_in << 1) | sda_in
        )
        eff_scl = 0 if ((uio_oe_val >> 1) & 1) else scl_in
        if prev_scl == 0 and eff_scl == 1:
            rising_clocks += 1
        prev_scl = eff_scl
        cyc += 1

    ack_word, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, True, cyc)
    assert ack_word == 0, f"Expected I2C ACK=0, got {ack_word}"


async def run_test_dual_core_loopback_and_irq(adapter: DutAdapter) -> None:
    """Verify Core 0 -> Core 1 internal loopback (LOOPBACK_01) and IRQ synchronization."""
    p0 = pasm.assemble("""
    .origin 0
        IRQ  WAIT 0
        SET  PINS, 1 [2]
        SET  PINS, 0 [2]
        JMP  0
    """)
    p1 = pasm.assemble("""
    .origin 0
        WAIT 1 IRQ 0
        IRQ  CLEAR 0
        IN   PINS, 1
        PUSH NOBLOCK
        JMP  2
    """)
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    cyc = await _spi_load_program(adapter, golden, p0.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_load_program(adapter, golden, p1.to_contiguous_words(), 1, 0, cyc)
    # Core 1 reads Core 0's UART_TX (pin 10) via internal loopback
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_BASE, (10 << 10) | (12 << 5) | 12, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_CTRL, 0x01, False, cyc)  # LOOPBACK_01
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, False, cyc)  # Enable both cores

    for _ in range(100):
        await _step_both(adapter, golden, cyc, ui_in=0b001)
        cyc += 1

    rx1, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_RX_FIFO, True, cyc)
    assert rx1 in (0, 1)


def _gen_random_instruction(rng: random.Random) -> int:
    """Generate a valid randomized 32-bit ISA v3.1 instruction exercising all 13 opcodes."""
    tags = rng.choice([0, 2, 4])  # Exercise @FAULT/@TRACE safely without permanent @BRKPT halt
    side = rng.randint(0, 7)
    delay = rng.randint(0, 3)  # Keep delays short so many instructions execute per 10,000 cycles
    op = rng.randint(0, 12)

    if op == 0b0000:  # JMP
        cond = rng.randint(0, 7)
        addr = rng.randint(0, 31)
        opnd = (cond << 9) | addr
    elif op == 0b0001:  # WAIT (avoid permanent hangs by using IRQ/GPIO that change or skip rarely)
        pol = rng.randint(0, 1)
        src = rng.choice([0b00, 0b01, 0b10])
        idx = rng.randint(0, 7) if src == 0b10 else rng.randint(19, 23)
        opnd = (pol << 11) | (src << 8) | idx
    elif op == 0b0010:  # IN
        src = rng.randint(0, 7)
        cnt = rng.choice([1, 2, 4, 8, 16])
        opnd = (src << 9) | cnt
    elif op == 0b0011:  # OUT
        dst = rng.choice([0, 1, 2, 3, 4, 6])  # Exclude random PC/EXEC jumps for higher coverage
        cnt = rng.choice([1, 2, 4, 8, 16])
        opnd = (dst << 9) | cnt
    elif op == 0b0100:  # PUSH / PULL (blk=0 NOBLOCK in random stress so core never permanently blocks)
        direction = rng.randint(0, 1)
        cond = rng.randint(0, 1)
        opnd = (direction << 11) | (cond << 10) | (0 << 9) | 0
    elif op == 0b0101:  # MOV
        dst = rng.choice([0, 1, 2, 5, 6])
        mop = rng.randint(0, 2)
        src = rng.randint(0, 7)
        opnd = (dst << 9) | (mop << 7) | src
    elif op == 0b0110:  # SET
        dst = rng.choice([0, 1, 2, 4])
        data = rng.randint(0, 31)
        opnd = (dst << 9) | data
    elif op == 0b0111:  # IRQ (no wait in random loop to avoid permanent stall; IRQ WAIT tested explicitly)
        clr = rng.randint(0, 1)
        idx = rng.randint(0, 7)
        opnd = (clr << 11) | idx
    elif op == 0b1000:  # ALU
        alu_op = rng.randint(0, 7)
        dst = rng.randint(0, 3)
        src_a = rng.randint(0, 3)
        src_b = rng.randint(0, 7)
        opnd = (alu_op << 9) | (dst << 6) | (src_a << 3) | src_b
    elif op == 0b1001:  # TIME (STAMP or ADD; exclude TIME WAIT in random loop to avoid stall)
        sub = rng.choice([0b00, 0b11])
        imm10 = rng.randint(0, 63) if sub == 0b11 else 0
        opnd = (sub << 10) | imm10
    elif op == 0b1010:  # CDR_SYNC
        pol = rng.choice([0, 1, 2])
        pin = rng.randint(19, 23)
        opnd = (pol << 9) | pin
    elif op == 0b1011:  # INJ_CTRL
        cmd = rng.randint(0, 4)
        arg9 = rng.randint(0, 15)
        opnd = (cmd << 9) | arg9
    else:  # TRACE_TRIG
        opnd = rng.randint(0, 3)

    word31 = (tags << 24) | (side << 21) | (delay << 16) | (op << 12) | opnd
    return pasm.compute_odd_parity(word31)


async def run_test_randomized_10k_cycles(adapter: DutAdapter) -> None:
    """
    M1 Exit Gate: Execute 10,000+ randomized instruction cycles across both cores
    with randomized inputs, FIFO traffic, side-set, autopull/autopush, and loopback,
    asserting 100% bit-exact pin equality on every single rising clock edge.
    """
    rng = random.Random(20261208)
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    rounds = 1 if os.environ.get("GATES") == "yes" else 5
    steps_per_round = 300 if os.environ.get("GATES") == "yes" else 2200

    # Run 5 random programs x 2,200 cycles each = 11,000 cycles (>10,000 requirement)
    for round_idx in range(rounds):
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, False, cyc)  # sw_rst both, disable

        prog0 = [_gen_random_instruction(rng) for _ in range(32)]
        prog1 = [_gen_random_instruction(rng) for _ in range(32)]
        cyc = await _spi_load_program(adapter, golden, prog0, 0, 0, cyc)
        cyc = await _spi_load_program(adapter, golden, prog1, 1, 0, cyc)

        # Configure randomized valid pin routing, shift directions, and divider
        c0_shift = (1 << 14) | (rng.randint(0, 1) << 13) | (rng.randint(0, 1) << 12) | (1 << 11) | (1 << 10) | (8 << 5) | 8
        c1_shift = (1 << 14) | (rng.randint(0, 1) << 13) | (rng.randint(0, 1) << 12) | (1 << 11) | (1 << 10) | (8 << 5) | 8
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, c0_shift, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_SHIFT_CTRL, c1_shift, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0, ss_oe_en=True), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(31), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(0, ss_oe_en=True), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, pack_wrap_end(31), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (20 << 10) | (10 << 5) | 0, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_SIDE, (0 << 10) | (12 << 5) | 11, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_BASE, (4 << 10) | (13 << 5) | 4, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_SIDE, (6 << 10) | (15 << 5) | 14, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, rng.randint(1, 3), True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_FRAC, rng.randint(0, 255), False, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_DIV_INT, rng.randint(1, 3), True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_DIV_FRAC, rng.randint(0, 255), False, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_CTRL, rng.choice([0x00, 0x01, 0x02, 0x03]), False, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_OD_MASK, rng.choice([0x00, 0x03, 0x10]), False, cyc)

        # Pre-fill TX FIFOs
        for _ in range(3):
            cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, rng.randint(0, 0xFFFF), True, cyc)
            cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_TX_FIFO, rng.randint(0, 0xFFFF), True, cyc)

        # Enable both cores
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, False, cyc)

        for step_idx in range(steps_per_round):
            # Periodically feed TX FIFO and drain RX FIFO via SPI
            if step_idx % 250 == 100:
                cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, rng.randint(0, 0xFFFF), True, cyc)
                _, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, True, cyc)
                cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_TX_FIFO, rng.randint(0, 0xFFFF), True, cyc)
                _, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_RX_FIFO, True, cyc)
            else:
                ext_ui = 0b001 | (rng.randint(0, 31) << 3)
                ext_uio = rng.randint(0, 255)
                await _step_both(adapter, golden, cyc, ui_in=ext_ui, uio_in=ext_uio)
                cyc += 1

        print(f"  [Round {round_idx + 1}/{rounds}] Verified {cyc} cumulative differential cycles with 0 mismatches.")


async def run_test_t22a_reset_sync_and_ena_freeze(adapter: DutAdapter) -> None:
    """T2.2a silicon hygiene: 2-FF reset-release sync, ena==0 SPI freeze, & 2-FF external input sync."""
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # 1. Verify 2-FF external input synchronizer latency on ui_in[4] (pin 20)
    # Core 0 waits for external pin 20 == 1, then drives uo_out[2] (pin 10) high.
    prog_ext = pasm.assemble("""
    .origin 0
        WAIT 1 GPIO 20
        SET  PINS, 1
    hold:
        JMP  hold
    """)
    cyc = await _spi_load_program(adapter, golden, prog_ext.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (20 << 10) | (10 << 5) | 10, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)

    # Settle idle low
    for _ in range(3):
        uo, _, _ = await _step_both(adapter, golden, cyc, ui_in=0b001)
        assert ((uo >> 2) & 1) == 0
        cyc += 1

    # Assert external ui_in[4]=1; must take 2 sync cycles before core sees it + drives pin
    uo0, _, _ = await _step_both(adapter, golden, cyc, ui_in=0b001 | (1 << 4))
    cyc += 1
    assert ((uo0 >> 2) & 1) == 0, "External input bypassed 2-FF sync on cycle 0!"
    uo1, _, _ = await _step_both(adapter, golden, cyc, ui_in=0b001 | (1 << 4))
    cyc += 1
    assert ((uo1 >> 2) & 1) == 0, "External input bypassed 2-FF sync on cycle 1!"
    uo2, _, _ = await _step_both(adapter, golden, cyc, ui_in=0b001 | (1 << 4))
    cyc += 1
    assert ((uo2 >> 2) & 1) == 0, "WAIT should observe sync1=1 on cycle 2 and advance to SET!"
    uo3, _, _ = await _step_both(adapter, golden, cyc, ui_in=0b001 | (1 << 4))
    cyc += 1
    assert ((uo3 >> 2) & 1) == 1, "Expected uo_out[2]=1 after 2-FF sync + WAIT + SET!"

    # 2. Verify ena==0 freezes chip cleanly even right on a SPI commit edge (TX FIFO push & sw_rst)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, False, cyc)  # sw_rst core 0
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xCAFE, True, cyc)

    # Begin a SPI write to SYS_CTRL=0x04 (sw_rst) and drop ena=0 mid-transfer, holding ena=0
    # across the rising SCLK edge while toggling external pins wildly!
    tx_bytes = [(0b01 << 6) | RegAddr.SYS_CTRL, 0x04]
    for _ in range(6):
        await _step_both(adapter, golden, cyc, ui_in=0b000, ena=1)
        cyc += 1
    for b_idx, b in enumerate(tx_bytes):
        for bit_idx in range(7, -1, -1):
            mosi = (b >> bit_idx) & 1
            for _ in range(6):
                await _step_both(adapter, golden, cyc, ui_in=(mosi << 2), ena=1)
                cyc += 1
            # On final bit of payload byte (commit edge!), freeze with ena=0 for 8 cycles
            if b_idx == 1 and bit_idx == 0:
                for freeze_i in range(8):
                    await _step_both(
                        adapter,
                        golden,
                        cyc,
                        ui_in=(mosi << 2) | 0b010 | ((freeze_i & 1) << 4),
                        uio_in=0xA5 if (freeze_i & 1) else 0x5A,
                        ena=0,
                    )
                    cyc += 1
                # Confirm TX FIFO is still non-empty (sw_rst did NOT fire while ena==0!)
                assert len(golden.cores[0].tx_fifo) == 1
            for _ in range(6):
                await _step_both(adapter, golden, cyc, ui_in=(mosi << 2) | 0b010, ena=1)
                cyc += 1
    for _ in range(6):
        await _step_both(adapter, golden, cyc, ui_in=0b001, ena=1)
        cyc += 1

    # After resuming ena=1, the deferred sw_rst completed cleanly -> TX FIFO is now empty
    status, cyc = await _spi_read_reg(adapter, golden, RegAddr.SYS_STATUS, 2, cyc)
    assert ((status >> 4) & 1) == 1, f"Expected c0_tx_empty=1 after resumed sw_rst, status=0x{status:04X}"

    # 3. Verify async-assert / 2-FF sync-release reset timing (rst_n 1 -> 0 -> 1)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 0x1234, True, cyc)
    # Assert rst_n=0 for 2 cycles
    for _ in range(2):
        await _step_both(adapter, golden, cyc, ui_in=0x01, rst_n=0, ena=1)
        cyc += 1
    # Release rst_n=1 while trying to drive SPI CS_N=0 during the 2 sync-release cycles:
    # both RTL and Golden must stay cleanly in reset for 2 cycles, then run on cycle 3.
    for _ in range(2):
        uo_r, uio_o_r, uio_oe_r = await _step_both(adapter, golden, cyc, ui_in=0x00, rst_n=1, ena=1)
        assert uo_r == 0 and uio_o_r == 0 and uio_oe_r == 0
        cyc += 1
    # Return CS_N idle high and verify CORE0_DIV_INT was reset to default 1
    for _ in range(6):
        await _step_both(adapter, golden, cyc, ui_in=0x01, rst_n=1, ena=1)
        cyc += 1
    div_rb, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_DIV_INT, True, cyc)
    assert div_rb == 1, f"Expected CORE0_DIV_INT reset default 1, got {div_rb}"


async def run_test_sram_x_init_and_deselection_reload(adapter: DutAdapter) -> None:
    """
    T2.5 Gate (RTL + GLS 'X'-safe):
      1. Speculatively prefetching unwritten/X SRAM words after a JMP/wrap boundary must NOT
         corrupt pad outputs, assert sram_parity_err, or trigger spurious BRKPTs.
      2. Deselection (ena==0) -> rst_n reset -> full Host SPI IMEM/register reload resumes cleanly.
    """
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # Leave addresses 1..2 unwritten (genuine 'X in GATES=yes Icarus GLS, unique garbage in Verilator)
    # and addresses 6..7 unwritten after wrap_end=5; load only 0 and 4..5!
    jmp_word = pasm.assemble(".origin 0\nJMP 4").addr_map[0]
    body_words = pasm.assemble(
        """
        .origin 4
        .wrap_target
            SET PINS, 1 [1]
            SET PINS, 0 [1]
        .wrap
        """
    ).to_contiguous_words()
    cyc = await _spi_load_program(adapter, golden, [jmp_word], 0, 0, cyc)
    cyc = await _spi_load_program(adapter, golden, body_words, 0, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(4), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(5), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (20 << 10) | (10 << 5) | 10, 2, cyc)

    for div_int in (1, 2, 3):
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, div_int, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)
        for _ in range(30):
            await _step_both(adapter, golden, cyc, ui_in=0x01, ena=1)
            cyc += 1
        dbg0, cyc = await _spi_read_reg(adapter, golden, RegAddr.C0_DBG_STATUS, 2, cyc)
        sys_st, cyc = await _spi_read_reg(adapter, golden, RegAddr.SYS_STATUS, 2, cyc)
        assert ((dbg0 >> 12) & 1) == 0, f"Spurious parity error on unwritten SRAM prefetch: 0x{dbg0:04X}"
        assert ((dbg0 >> 9) & 1) == 0, f"Spurious BRKPT on unwritten SRAM prefetch: 0x{dbg0:04X}"
        assert ((sys_st >> 15) & 1) == 0, f"Unexpected any_core_err: 0x{sys_st:04X}"

    # Simulate deselection ena==0 freeze followed by full RP2350 reset & IMEM/register reload
    for _ in range(6):
        await _step_both(adapter, golden, cyc, ui_in=0xAD, uio_in=0x55, ena=0)
        cyc += 1
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, 1, cyc)
    reload_prog = pasm.assemble(
        """
        .origin 0
        .wrap_target
            PULL BLOCK
            OUT  ISR, 16
            PUSH BLOCK
        .wrap
        """
    )
    cyc = await _spi_load_program(adapter, golden, reload_prog.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(reload_prog.addr_map) - 1), 2, cyc
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xBEEF, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)
    for _ in range(20):
        await _step_both(adapter, golden, cyc)
        cyc += 1
    rx_reload, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc)
    assert rx_reload == 0xBEEF, f"Expected 0xBEEF after deselection reload, got 0x{rx_reload:04X}"


NATIVE_VERILATOR_TESTS = [
    ("test_host_spi_and_registers", run_test_host_spi_and_registers),
    ("test_t22a_reset_sync_and_ena_freeze", run_test_t22a_reset_sync_and_ena_freeze),
    ("test_sram_x_init_and_deselection_reload", run_test_sram_x_init_and_deselection_reload),
    ("test_uart_tx_differential", run_test_uart_tx_differential),
    ("test_spi_and_i2c_differential", run_test_spi_and_i2c_differential),
    ("test_dual_core_loopback_and_irq", run_test_dual_core_loopback_and_irq),
    ("test_randomized_10k_cycles", run_test_randomized_10k_cycles),
]


if HAS_COCOTB:

    async def start_cocotb_dut(dut) -> CocotbDutAdapter:
        try:
            clock = Clock(dut.clk, 16.666, unit="ns")  # cocotb 2.x (~60.0 MHz, even ps for SimTime)
        except TypeError:
            clock = Clock(dut.clk, 16.666, units="ns")  # cocotb 1.x fallback
        cocotb.start_soon(clock.start())
        await FallingEdge(dut.clk)
        return CocotbDutAdapter(dut)

    @cocotb.test()
    async def test_host_spi_and_registers(dut) -> None:
        await run_test_host_spi_and_registers(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_t22a_reset_sync_and_ena_freeze(dut) -> None:
        await run_test_t22a_reset_sync_and_ena_freeze(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_sram_x_init_and_deselection_reload(dut) -> None:
        await run_test_sram_x_init_and_deselection_reload(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_uart_tx_differential(dut) -> None:
        await run_test_uart_tx_differential(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_spi_and_i2c_differential(dut) -> None:
        await run_test_spi_and_i2c_differential(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_dual_core_loopback_and_irq(dut) -> None:
        await run_test_dual_core_loopback_and_irq(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_randomized_10k_cycles(dut) -> None:
        await run_test_randomized_10k_cycles(await start_cocotb_dut(dut))
