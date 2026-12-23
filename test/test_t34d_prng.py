#!/usr/bin/env python3
"""
T3.4d Differential Verification Suite: 32-Bit Galois LFSR PRNG (`pe_prng.sv`).

Verifies bit-exact equivalence between `tt_um_sandeep271958_uplse` and `sim_golden.py`:
  1. Hardware reset default `0xACE1_1337`, non-destructive `0x3D` (`PRNG_SEED`) readback,
     zero-seed lockup guard (`0x0000_0000 -> 0xACE1_1337`), `ena == 0` freeze, persistence
     across `core*_sw_rst`, `MOV dst, PRNG_LO`, and simultaneous dual-core single-step advance.
  2. Live `REPLAY` `replay_fuzz_en = 1` wire-rate jamming driven by `u_pe_prng`, covering both
     1-bit value flip (`prng[7:4] == 4'hF`) and `-1 / +1` cycle delta jitter (`prng[11:9] == 100/101`).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))

import pasm
from sim_golden import ProtocolEmulatorGolden, RegAddr
from test_core import (
    DutAdapter,
    HAS_COCOTB,
    _reset_both,
    _spi_load_program,
    _spi_read_reg,
    _spi_transfer_both,
    _spi_write_reg,
    _step_both,
)


async def _step_n(adapter: DutAdapter, golden: ProtocolEmulatorGolden, cyc: int, n: int) -> int:
    for _ in range(n):
        await _step_both(adapter, golden, cyc, ui_in=0x01)
        cyc += 1
    return cyc

if HAS_COCOTB:
    import cocotb
    from cocotb.clock import Clock
    from test_core import CocotbDutAdapter


def _lfsr_step(val: int) -> int:
    return ((val >> 1) ^ (0xE000_0200 if (val & 1) else 0)) & 0xFFFF_FFFF


def _rpl_word(delta: int, oe: int, val: int, tag: int = 0) -> int:
    return ((tag & 0x3) << 30) | ((delta & 0x3FFF) << 16) | ((oe & 0xFF) << 8) | (val & 0xFF)


async def _spi_load_trace(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    start_addr: int,
    words: List[int],
    cyc: int,
) -> int:
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_RD_ADDR, start_addr & 0x1FF, 2, cyc)
    payload = [(0b10 << 6) | (0b01 << 4)]
    for w in words:
        payload.extend([w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0xFF, (w >> 24) & 0xFF])
    _, cyc = await _spi_transfer_both(adapter, golden, payload, cyc)
    return cyc


async def run_test_t34d_prng_seed_zero_guard_and_mov_prng_lo(adapter: DutAdapter) -> None:
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # 1. Reset default 0xACE1_1337 and non-destructive readback
    s0, cyc = await _spi_read_reg(adapter, golden, RegAddr.PRNG_SEED, 4, cyc)
    s1, cyc = await _spi_read_reg(adapter, golden, RegAddr.PRNG_SEED, 4, cyc)
    assert s0 == 0xACE1_1337 and s1 == 0xACE1_1337, f"Expected default non-destructive 0xACE11337, got 0x{s0:08X}/0x{s1:08X}"

    # 2. Zero-seed lockup guard: writing 0 reloads 0xACE1_1337
    cyc = await _spi_write_reg(adapter, golden, RegAddr.PRNG_SEED, 0x1234_5678, 4, cyc)
    assert (await _spi_read_reg(adapter, golden, RegAddr.PRNG_SEED, 4, cyc))[0] == 0x1234_5678
    cyc = await _spi_write_reg(adapter, golden, RegAddr.PRNG_SEED, 0x0000_0000, 4, cyc)
    assert (await _spi_read_reg(adapter, golden, RegAddr.PRNG_SEED, 4, cyc))[0] == 0xACE1_1337

    # 3. Single-core MOV PRNG_LO + persistence across core sw_rst + ena==0 freeze
    prog_c0 = pasm.assemble(
        """
        .origin 0
            MOV  ISR, PRNG_LO
            PUSH BLOCK
            MOV  ISR, PRNG_LO
            PUSH BLOCK
            MOV  ISR, PRNG_LO
            PUSH BLOCK
        halt:
            JMP  halt
        """
    )
    seed = 0x1357_2469
    cyc = await _spi_write_reg(adapter, golden, RegAddr.PRNG_SEED, seed, 4, cyc)
    cyc = await _spi_load_program(adapter, golden, prog_c0.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, 6, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, 6, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)
    cyc = await _step_n(adapter, golden, cyc, 18)

    e1 = seed
    e2 = _lfsr_step(e1)
    e3 = _lfsr_step(e2)
    e4 = _lfsr_step(e3)

    # Read RX FIFO before sw_rst clears it, then verify ena==0 freeze and sw_rst persistence
    for _ in range(6):
        await _step_both(adapter, golden, cyc, ui_in=0x01, ena=0)
        cyc += 1
    r1, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc)
    r2, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc)
    r3, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc)
    assert (r1, r2, r3) == (e1 & 0xFFFF, e2 & 0xFFFF, e3 & 0xFFFF), (
        f"MOV PRNG_LO mismatch: got ({hex(r1)}, {hex(r2)}, {hex(r3)})"
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
    got_seed, cyc = await _spi_read_reg(adapter, golden, RegAddr.PRNG_SEED, 4, cyc)
    assert got_seed == e4, f"LFSR must persist across sw_rst at 0x{e4:08X}, got 0x{got_seed:08X}"

    # 4. Simultaneous dual-core MOV PRNG_LO (both see same pre-edge value, LFSR advances ONCE)
    prog_sim = pasm.assemble(
        """
        .origin 0
            MOV  ISR, PRNG_LO
            PUSH BLOCK
        done:
            JMP  done
        """
    )
    sim_seed = 0xCAFE_BAB1
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.PRNG_SEED, sim_seed, 4, cyc)
    cyc = await _spi_load_program(adapter, golden, prog_sim.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_load_program(adapter, golden, prog_sim.to_contiguous_words(), 1, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, 2, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, 2, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, 2, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, 2, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, 1, cyc)
    cyc = await _step_n(adapter, golden, cyc, 16)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x00, 1, cyc)
    c0_v, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc)
    c1_v, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_RX_FIFO, 2, cyc)
    after_sim, cyc = await _spi_read_reg(adapter, golden, RegAddr.PRNG_SEED, 4, cyc)
    assert c0_v == (sim_seed & 0xFFFF) and c1_v == (sim_seed & 0xFFFF), (
        f"Simultaneous PRNG_LO must share pre-edge value: c0=0x{c0_v:04X} c1=0x{c1_v:04X}"
    )
    assert after_sim == _lfsr_step(sim_seed), (
        f"Simultaneous PRNG_LO must advance LFSR once: got 0x{after_sim:08X}, exp 0x{_lfsr_step(sim_seed):08X}"
    )


async def run_test_t34d_prng_live_replay_fuzz(adapter: DutAdapter) -> None:
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # Seed crafted to hit bit-flip (prng[7:4]==0xF, flip bit 3 -> 0x08) AND delta-1 (prng[11:9]==100)
    seed_flip_dec = 0x0000_08F3
    # Confirm next step or second seed hits delta+1 (prng[11:9]==101)
    records = [
        _rpl_word(2, 0xFF, 0x00),  # flips 0x00 -> 0x08 and shrinks delta 2 -> 1 (holds 2 clks)
        _rpl_word(2, 0xFF, 0xAA),
        _rpl_word(0, 0xFF, 0x55),
    ]
    cyc = await _spi_load_trace(adapter, golden, 0, records, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.STREAM_LEN, len(records), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.PRNG_SEED, seed_flip_dec, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.WIRE_MEM_CFG, 0x0011, 2, cyc)  # REPLAY, fuzz=1
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x04, 1, cyc)
    obs: List[int] = []

    def _cap(_uo: int, uio_out: int, uio_oe: int) -> None:
        if uio_oe == 0xFF:
            obs.append(uio_out)

    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x01, 1, cyc, on_step=_cap)
    for _ in range(12):
        uo, uio_out, uio_oe = await _step_both(adapter, golden, cyc, ui_in=0x01)
        cyc += 1
        _cap(uo, uio_out, uio_oe)
    assert obs[:2] == [0x08, 0x08] and obs[2] == 0xAA, f"Expected flipped 0x08 x2 (delta-1) then 0xAA, got {[hex(x) for x in obs]}"
    expected_after = _lfsr_step(_lfsr_step(_lfsr_step(seed_flip_dec)))
    got_after, cyc = await _spi_read_reg(adapter, golden, RegAddr.PRNG_SEED, 4, cyc)
    assert got_after == expected_after, f"Expected 3 LFSR steps after 3 REPLAY records: got 0x{got_after:08X}, exp 0x{expected_after:08X}"

    # Part 2: delta+1 jitter (prng[11:9] == 3'b101 -> 0x0000_0A00)
    seed_inc = 0x0000_0A00
    records2 = [
        _rpl_word(1, 0xFF, 0x33),  # delta 1 -> 2 (holds 3 clks)
        _rpl_word(0, 0xFF, 0xCC),
    ]
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x00, 1, cyc)
    cyc = await _spi_load_trace(adapter, golden, 0, records2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.STREAM_LEN, len(records2), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.PRNG_SEED, seed_inc, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x04, 1, cyc)
    obs2: List[int] = []

    def _cap2(_uo: int, uio_out: int, uio_oe: int) -> None:
        if uio_oe == 0xFF:
            obs2.append(uio_out)

    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x01, 1, cyc, on_step=_cap2)
    for _ in range(10):
        uo, uio_out, uio_oe = await _step_both(adapter, golden, cyc, ui_in=0x01)
        cyc += 1
        _cap2(uo, uio_out, uio_oe)
    assert obs2[:4] == [0x33, 0x33, 0x33, 0xCC], f"Expected 0x33 x3 (delta+1) then 0xCC, got {[hex(x) for x in obs2]}"


NATIVE_VERILATOR_TESTS = [
    ("test_t34d_prng_seed_zero_guard_and_mov_prng_lo", run_test_t34d_prng_seed_zero_guard_and_mov_prng_lo),
    ("test_t34d_prng_live_replay_fuzz", run_test_t34d_prng_live_replay_fuzz),
]

if HAS_COCOTB:

    @cocotb.test()
    async def test_t34d_prng_seed_zero_guard_and_mov_prng_lo(dut):
        cocotb.start_soon(Clock(dut.clk, 16666, unit="ps").start())
        await run_test_t34d_prng_seed_zero_guard_and_mov_prng_lo(CocotbDutAdapter(dut))

    @cocotb.test()
    async def test_t34d_prng_live_replay_fuzz(dut):
        cocotb.start_soon(Clock(dut.clk, 16666, unit="ps").start())
        await run_test_t34d_prng_live_replay_fuzz(CocotbDutAdapter(dut))
