#!/usr/bin/env python3
"""
T2.5 Clean-Room Cross-Agent Differential Suite (`test_t25_clean_room.py`).

Tests the synthesizable RTL (`tt_um_sandeep271958_uplse` + 3x IHP 512x32 behavioral SRAMs)
strictly against `clean_golden.CleanEmulatorModel` — an independent Python reference model
authored from `docs/ARCHITECTURE.md` by a clean-room subagent with zero visibility into `src/`
or `test/sim_golden.py`.

Covers:
  1. Full 0x00..0x3F SPI register sweep, high-address 512x32 IMEM loads, TRACE_RD & 0xDEAD_BEEF,
     and asymmetric jittered SPI CDC.
  2. Directed ISA v3.1 verification (all 13 opcodes, tags, BRKPT+dbg_step, odd parity, chain_out,
     XBAR_OD_MASK, LOOPBACK_01/10, BYPASS_PADS, IRQ W1C).
  3. 105,000+ randomized ISA v3.1 cycles across low & high SRAM, all 13 opcodes, random dividers,
     ena==0 freezes, and live SPI traffic with 0 bit mismatches.
  4. Uninitialized SRAM speculative-prefetch poisoning immunity & hard power-cycle / tile
     deselection RP2350 reload verification.
"""

from __future__ import annotations

import random
import sys
from pathlib import Path
from typing import List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))

import pasm
from clean_golden import CleanEmulatorModel
from verilator_harness import VerilatorDut, build_verilator_shared_lib, run_coroutine_sync


# Unified Register Map (0x00..0x3F)
REG_SYS_CTRL        = 0x00
REG_SYS_STATUS      = 0x01
REG_IRQ_FLAGS       = 0x02
REG_XBAR_CTRL       = 0x03
REG_XBAR_OD_MASK    = 0x04
REG_WIRE_MEM_CFG    = 0x05
REG_TRACE_CTRL      = 0x06
REG_TRACE_STATUS    = 0x07
REG_TRACE_TRIG_MASK = 0x08
REG_TRACE_TRIG_VAL  = 0x09
REG_TRACE_RD_ADDR   = 0x0A
REG_TRACE_RD_DATA   = 0x0B
REG_C0_DBG_STATUS   = 0x0C
REG_C1_DBG_STATUS   = 0x0D
REG_CORE0_MEM_ADDR  = 0x0E
REG_CORE1_MEM_ADDR  = 0x0F

REG_C0_DIV_INT      = 0x10
REG_C0_DIV_FRAC     = 0x11
REG_C0_WRAP_TARGET  = 0x12
REG_C0_WRAP_END     = 0x13
REG_C0_SHIFT_CTRL   = 0x14
REG_C0_PIN_BASE     = 0x15
REG_C0_PIN_SIDE     = 0x16
REG_C0_PIN_WIDTH    = 0x17
REG_C0_PLSE_CFG     = 0x18
REG_C0_CRC_POLY     = 0x19
REG_C0_CRC_INIT     = 0x1A
REG_C0_CRC_CTRL     = 0x1B
REG_C0_CRC_VAL      = 0x1C
REG_C0_PLSE_FILT    = 0x1D
REG_C0_PAT_MATCH    = 0x1E
REG_C0_FSM_PORT     = 0x1F
REG_C0_FAULT_CFG    = 0x20
REG_C0_TX_FIFO      = 0x21
REG_C0_RX_FIFO      = 0x22
REG_STREAM_LEN      = 0x23
REG_ASSERT_CTRL     = 0x24
REG_ASSERT_STATUS   = 0x25
REG_ASSERT_SEL_CFG  = 0x26
REG_ASSERT_THRESH   = 0x27
REG_ASSERT_LOG      = 0x3B
REG_ASSERT_IDX      = 0x3C
REG_PRNG_SEED       = 0x3D

REG_C1_DIV_INT      = 0x28
REG_C1_DIV_FRAC     = 0x29
REG_C1_WRAP_TARGET  = 0x2A
REG_C1_WRAP_END     = 0x2B
REG_C1_SHIFT_CTRL   = 0x2C
REG_C1_PIN_BASE     = 0x2D
REG_C1_PIN_SIDE     = 0x2E
REG_C1_PIN_WIDTH    = 0x2F
REG_C1_PLSE_CFG     = 0x30
REG_C1_CRC_POLY     = 0x31
REG_C1_CRC_INIT     = 0x32
REG_C1_CRC_CTRL     = 0x33
REG_C1_CRC_VAL      = 0x34
REG_C1_PLSE_FILT    = 0x35
REG_C1_PAT_MATCH    = 0x36
REG_C1_FSM_PORT     = 0x37
REG_C1_FAULT_CFG    = 0x38
REG_C1_TX_FIFO      = 0x39
REG_C1_RX_FIFO      = 0x3A

PIN_UNMAPPED = 31


async def step_both(
    dut: VerilatorDut,
    clean: CleanEmulatorModel,
    cyc: int,
    ui_in: int = 0x01,
    uio_in: int = 0x00,
    rst_n: int = 1,
    ena: int = 1,
) -> Tuple[int, int, int, int]:
    dut.rst_n = rst_n & 1
    dut.ena = ena & 1
    dut.ui_in = ui_in & 0xFF
    dut.uio_in = uio_in & 0xFF
    await dut.step()
    r_uo, r_uio_out, r_uio_oe = dut.read_outputs()
    c_uo, c_uio_out, c_uio_oe = clean.step(ui_in=ui_in & 0xFF, uio_in=uio_in & 0xFF, rst_n=rst_n & 1, ena=ena & 1)

    if r_uo != c_uo or r_uio_out != c_uio_out or r_uio_oe != c_uio_oe:
        raise AssertionError(
            f"[Cycle {cyc}] RTL vs Clean-Room Mismatch (ui=0x{ui_in:02X}, uio_in=0x{uio_in:02X}, rst_n={rst_n}, ena={ena}):\n"
            f"  RTL  : uo_out=0x{r_uo:02X} uio_out=0x{r_uio_out:02X} uio_oe=0x{r_uio_oe:02X}\n"
            f"  Clean: uo_out=0x{c_uo:02X} uio_out=0x{c_uio_out:02X} uio_oe=0x{c_uio_oe:02X}\n"
            f"  Clean PC0={clean.get_pc(0)} PC1={clean.get_pc(1)} SYS_ST=0x{clean.get_sys_status():04X} "
            f"DBG0=0x{clean.get_dbg_status(0):04X} DBG1=0x{clean.get_dbg_status(1):04X}"
        )
    return r_uo, r_uio_out, r_uio_oe, cyc + 1


async def reset_both(dut: VerilatorDut, clean: CleanEmulatorModel) -> int:
    cyc = 0
    for _ in range(4):
        _, _, _, cyc = await step_both(dut, clean, cyc, ui_in=0x01, uio_in=0x00, rst_n=0, ena=1)
    for _ in range(4):
        _, _, _, cyc = await step_both(dut, clean, cyc, ui_in=0x01, uio_in=0x00, rst_n=1, ena=1)
    return cyc


async def spi_xfer(
    dut: VerilatorDut,
    clean: CleanEmulatorModel,
    tx_bytes: List[int],
    cyc: int,
    clks_per_half: int = 6,
    jitter_seq: Optional[Tuple[int, ...]] = None,
    proto_ui_in: int = 0,
) -> Tuple[List[int], int]:
    base_ui = proto_ui_in & 0xF8
    for _ in range(clks_per_half):
        _, _, _, cyc = await step_both(dut, clean, cyc, ui_in=base_ui | 0b000)

    rx_bytes: List[int] = []
    edge_i = 0
    for b in tx_bytes:
        rx_b = 0
        for bit_idx in range(7, -1, -1):
            mosi = (b >> bit_idx) & 1
            low_w = jitter_seq[edge_i % len(jitter_seq)] if jitter_seq else clks_per_half
            edge_i += 1
            high_w = jitter_seq[edge_i % len(jitter_seq)] if jitter_seq else clks_per_half
            edge_i += 1

            uo_cur = 0
            for _ in range(low_w):
                uo_cur, _, _, cyc = await step_both(dut, clean, cyc, ui_in=base_ui | (mosi << 2) | 0b000)
            rx_b = (rx_b << 1) | (uo_cur & 1)
            for _ in range(high_w):
                _, _, _, cyc = await step_both(dut, clean, cyc, ui_in=base_ui | (mosi << 2) | 0b010)
        rx_bytes.append(rx_b)

    for _ in range(clks_per_half):
        _, _, _, cyc = await step_both(dut, clean, cyc, ui_in=base_ui | 0b001)
    return rx_bytes, cyc


async def spi_write(
    dut: VerilatorDut,
    clean: CleanEmulatorModel,
    addr: int,
    val: int,
    width: int,
    cyc: int,
    proto_ui_in: int = 0,
) -> int:
    payload = [(0b01 << 6) | (addr & 0x3F)]
    for i in range(width):
        payload.append((val >> (8 * i)) & 0xFF)
    _, cyc = await spi_xfer(dut, clean, payload, cyc, proto_ui_in=proto_ui_in)
    return cyc


async def spi_read(
    dut: VerilatorDut,
    clean: CleanEmulatorModel,
    addr: int,
    width: int,
    cyc: int,
) -> Tuple[int, int]:
    payload = [(0b00 << 6) | (addr & 0x3F)] + [0x00] * width
    rx, cyc = await spi_xfer(dut, clean, payload, cyc)
    val = 0
    for i in range(width):
        val |= rx[1 + i] << (8 * i)
    return val, cyc


async def spi_load_imem(
    dut: VerilatorDut,
    clean: CleanEmulatorModel,
    words: List[int],
    core_id: int,
    origin: int,
    cyc: int,
) -> int:
    addr_reg = REG_CORE0_MEM_ADDR if (core_id & 1) == 0 else REG_CORE1_MEM_ADDR
    cyc = await spi_write(dut, clean, addr_reg, origin & 0x1FF, 2, cyc)
    payload = [(0b10 << 6) | ((core_id & 1) << 5)]
    for w in words:
        payload.extend([w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0xFF, (w >> 24) & 0xFF])
    _, cyc = await spi_xfer(dut, clean, payload, cyc)
    return cyc


# ---------------------------------------------------------------------------
# Test 1: Unified Register Map, High-SRAM CMD 10, Trace Readback & Jittered SPI
# ---------------------------------------------------------------------------

async def run_test_1_clean_room_spi_and_sram_high(dut: VerilatorDut) -> int:
    clean = CleanEmulatorModel()
    cyc = await reset_both(dut, clean)

    rw_cases = [
        (REG_SYS_CTRL, 0x30, 1, 0x30),
        (REG_SYS_CTRL, 0x00, 1, 0x00),
        (REG_XBAR_CTRL, 0x2B, 1, 0x2B),
        (REG_XBAR_OD_MASK, 0xA5, 1, 0xA5),
        (REG_WIRE_MEM_CFG, 0xBE0F, 2, 0xBE0F),
        (REG_WIRE_MEM_CFG, 0x0000, 2, 0x0000),
        (REG_TRACE_CTRL, 0xFF, 1, 0x3B),
        (REG_TRACE_CTRL, 0x00, 1, 0x00),
        (REG_TRACE_TRIG_MASK, 0x1234, 2, 0x1234),
        (REG_TRACE_TRIG_VAL, 0xABCD, 2, 0xABCD),
        (REG_TRACE_RD_ADDR, 0x01AA, 2, 0x01AA),
        (REG_CORE0_MEM_ADDR, 0x0155, 2, 0x0155),
        (REG_CORE1_MEM_ADDR, 0x01FE, 2, 0x01FE),
        (REG_C0_DIV_INT, 0x0000, 2, 0x0001),
        (REG_C0_DIV_INT, 0x0246, 2, 0x0246),
        (REG_C0_DIV_FRAC, 0x7E, 1, 0x7E),
        (REG_C0_WRAP_TARGET, 0xE123, 2, 0xE123),
        (REG_C0_WRAP_END, 0xAA1F, 2, 0xAA1F),
        (REG_C0_SHIFT_CTRL, 0x7654, 2, 0x7654),
        (REG_C0_PIN_BASE, 0x3456, 2, 0x3456),
        (REG_C0_PIN_SIDE, 0x5678, 2, 0x5678),
        (REG_C0_PIN_WIDTH, 0x34, 1, 0x34),
        (REG_C0_CRC_POLY, 0x04C11DB7, 4, 0x04C11DB7),
        (REG_C0_CRC_INIT, 0xFFFFFFFF, 4, 0xFFFFFFFF),
        (REG_C0_CRC_CTRL, 0xFF, 1, 0xBF),
        (REG_C0_PAT_MATCH, 0xAA55, 2, 0xAA55),
        (REG_C0_FAULT_CFG, 0x00A5, 2, 0x00A0),
        (REG_C1_DIV_INT, 0x1357, 2, 0x1357),
        (REG_C1_CRC_POLY, 0x10214599, 4, 0x10214599),
        (REG_C1_CRC_INIT, 0x87654321, 4, 0x87654321),
    ]
    for addr, val, w, exp in rw_cases:
        cyc = await spi_write(dut, clean, addr, val, w, cyc)
        rb, cyc = await spi_read(dut, clean, addr, w, cyc)
        assert rb == exp, f"Reg 0x{addr:02X}: got 0x{rb:X}, exp 0x{exp:X}"

    # Verify jittered 4-6 MHz SPI CDC transfers match CleanEmulatorModel on every clock edge
    jitter = (5, 7, 6, 5, 6, 7)
    _, cyc = await spi_xfer(dut, clean, [(0b01 << 6) | REG_C0_DIV_INT, 0x55, 0x0A], cyc, jitter_seq=jitter)
    rx, cyc = await spi_xfer(dut, clean, [(0b00 << 6) | REG_C0_DIV_INT, 0x00, 0x00], cyc, jitter_seq=jitter)
    assert (rx[1] | (rx[2] << 8)) == 0x0A55

    # Trace active -> TRACE_RD_DATA returns deterministic 0xDEAD_BEEF sentinel
    cyc = await spi_write(dut, clean, REG_TRACE_CTRL, 0x01, 1, cyc)
    td_en, cyc = await spi_read(dut, clean, REG_TRACE_RD_DATA, 4, cyc)
    assert td_en == 0xDEAD_BEEF, f"Expected 0xDEAD_BEEF when TRACE_CTRL.en=1, got 0x{td_en:08X}"
    cyc = await spi_write(dut, clean, REG_TRACE_CTRL, 0x00, 1, cyc)
    _, cyc = await spi_xfer(dut, clean, [(0b11 << 6) | 0b10] + [0] * 8, cyc)

    # Burst write high SRAM (256..271) on both cores
    words_hi = [pasm.compute_odd_parity((i * 0x1111) & 0x7FFF_FFFF) for i in range(16)]
    cyc = await spi_load_imem(dut, clean, words_hi, 0, 256, cyc)
    cyc = await spi_load_imem(dut, clean, words_hi, 1, 256, cyc)
    rb_addr0, cyc = await spi_read(dut, clean, REG_CORE0_MEM_ADDR, 2, cyc)
    rb_addr1, cyc = await spi_read(dut, clean, REG_CORE1_MEM_ADDR, 2, cyc)
    assert rb_addr0 == 272 and rb_addr1 == 272
    return cyc


# ---------------------------------------------------------------------------
# Test 2: Directed ISA v3.1 All-13-Opcode, Tags, Bridge & Crossbar Suite
# ---------------------------------------------------------------------------

async def run_test_2_clean_room_isa_v31_directed(dut: VerilatorDut) -> int:
    clean = CleanEmulatorModel()
    cyc = await reset_both(dut, clean)

    # Core 0: WAIT EXT_TRIG, ALU (all 8 ops), TIME, MOV STATUS/TIMESTAMP, OUT EXEC/PC,
    #         @BRKPT single-step, PUSH(chain=1), SET XBAR_OD_LSB, IRQ SET/WAIT, parity error.
    p0 = pasm.assemble(
        """
        .program c0_v31_dir
        .origin 256
            SET  PINDIRS, 7
            WAIT 1 EXT_TRIG
            PULL BLOCK
            OUT  X, 16
            PULL BLOCK
            OUT  Y, 16
            ALU  ADD, X, X, Y
            ALU  SUB, X, X, 2
            ALU  AND, X, X, Y
            ALU  OR,  X, X, 4
            ALU  XOR, X, X, 8
            ALU  SHL1, X, X, X
            ALU  SHR1, X, X, X
            ALU  CMP_EQ, Y, X, X   @TRACE
            TIME STAMP
            TIME ADD 6
            TIME WAIT 2            ; delta becomes negative mod 65536 until ts catches up
            MOV  ISR, ~X
            PUSH CHAIN BLOCK
            MOV  ISR, TIMESTAMP
            PUSH CHAIN BLOCK
            SET  XBAR_OD_LSB, 3    ; uio[1:0] open-drain via microcode
            SET  PINS, 3
            NOP  @BRKPT
            MOV  X, ::Y
            JMP  cont
        cont:
            PULL BLOCK
            OUT  EXEC, 16
            NOP
            SET  Y, 1              ; bypassed by OUT PC below
        after_out_pc:
            PULL BLOCK
            OUT  PC, 9
            NOP
        after_mov_pc:
            IRQ  SET 2
        done:
            JMP  done
        """
    )
    p1 = pasm.assemble(
        """
        .program c1_v31_dir
        .origin 320
            SET  PINDIRS, 3
            PULL BLOCK
            OUT  ISR, 16
            PUSH BLOCK
            PULL BLOCK
            OUT  ISR, 16
            PUSH BLOCK
            WAIT 1 IRQ 2
            IRQ  CLEAR 2
        loop1:
            JMP  loop1
        """
    )

    p0_boot = pasm.assemble(".origin 0\n JMP 256")
    p1_boot = pasm.assemble(".origin 0\n JMP 320")
    cyc = await spi_load_imem(dut, clean, [p0_boot.addr_map[0]], 0, 0, cyc)
    cyc = await spi_load_imem(dut, clean, [p1_boot.addr_map[0]], 1, 0, cyc)
    cyc = await spi_load_imem(dut, clean, p0.to_contiguous_words(), 0, 256, cyc)
    cyc = await spi_load_imem(dut, clean, p1.to_contiguous_words(), 1, 320, cyc)

    cyc = await spi_write(dut, clean, REG_C0_WRAP_TARGET, 256, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C0_WRAP_END, 256 + len(p0.addr_map) - 1, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C1_WRAP_TARGET, 320, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C1_WRAP_END, 320 + len(p1.addr_map) - 1, 2, cyc)

    cyc = await spi_write(dut, clean, REG_C0_PIN_BASE, (20 << 10) | (0 << 5) | 0, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C0_PIN_WIDTH, 0x33, 1, cyc)
    cyc = await spi_write(dut, clean, REG_C1_PIN_BASE, (20 << 10) | (4 << 5) | 4, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C1_PIN_WIDTH, 0x22, 1, cyc)

    # Set EXEC -> SET X, 9 (0x6209) + jump address for OUT PC
    after_pc_addr = p0.labels["after_mov_pc"]
    cyc = await spi_write(dut, clean, REG_C0_TX_FIFO, 0x1234, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C0_TX_FIFO, 0x0567, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C0_TX_FIFO, 0x6209, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C0_TX_FIFO, after_pc_addr, 2, cyc)

    # Enable chain_01 + both cores
    cyc = await spi_write(dut, clean, REG_SYS_CTRL, 0x13, 1, cyc)
    for _ in range(10):
        _, _, _, cyc = await step_both(dut, clean, cyc, ui_in=0x01)
    # Pulse EXT_TRIG_IN (ui_in[3]=1)
    for _ in range(30):
        _, _, _, cyc = await step_both(dut, clean, cyc, ui_in=0x09)

    dbg0, cyc = await spi_read(dut, clean, REG_C0_DBG_STATUS, 2, cyc)
    assert ((dbg0 >> 9) & 1) == 1, f"Expected Core 0 BRKPT hit, DBG0=0x{dbg0:04X}"
    cyc = await spi_write(dut, clean, REG_SYS_CTRL, 0x53, 1, cyc)  # dbg_step_c0 W1P

    for _ in range(40):
        _, _, _, cyc = await step_both(dut, clean, cyc, ui_in=0x01, uio_in=0x03)

    # Verify chained RX results from Core 1 RX FIFO
    rx1_a, cyc = await spi_read(dut, clean, REG_C1_RX_FIFO, 2, cyc)
    rx1_b, cyc = await spi_read(dut, clean, REG_C1_RX_FIFO, 2, cyc)
    assert rx1_a != 0 and rx1_b != 0

    # Deliberately load an odd-parity error instruction to Core 0 @ addr 400 and verify flag
    cyc = await spi_write(dut, clean, REG_SYS_CTRL, 0x0C, 1, cyc)
    boot_bad = pasm.assemble(".origin 0\n JMP 400").addr_map[0]
    bad_nop = pasm.assemble("NOP").to_contiguous_words()[0] ^ 0x8000_0000
    cyc = await spi_load_imem(dut, clean, [boot_bad], 0, 0, cyc)
    cyc = await spi_load_imem(dut, clean, [bad_nop], 0, 400, cyc)
    cyc = await spi_write(dut, clean, REG_C0_WRAP_TARGET, 400, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C0_WRAP_END, 400, 2, cyc)
    cyc = await spi_write(dut, clean, REG_SYS_CTRL, 0x01, 1, cyc)
    for _ in range(12):
        _, _, _, cyc = await step_both(dut, clean, cyc)
    sys_st, cyc = await spi_read(dut, clean, REG_SYS_STATUS, 2, cyc)
    dbg0_p, cyc = await spi_read(dut, clean, REG_C0_DBG_STATUS, 2, cyc)
    assert ((dbg0_p >> 12) & 1) == 1 and ((sys_st >> 15) & 1) == 1
    return cyc


# ---------------------------------------------------------------------------
# Test 3: 105,000+ Randomized ISA v3.1 Cycles Across Both Cores & High SRAM
# ---------------------------------------------------------------------------

def gen_random_v31_instr(rng: random.Random, lo: int, hi: int) -> int:
    tags = rng.choice([0, 2, 4])  # @FAULT / @TRACE / none (avoid permanent @BRKPT halt)
    side = rng.randint(0, 7)
    delay = rng.randint(0, 3)
    op = rng.randint(0, 12)

    if op == 0b0000:  # JMP strictly within [lo, hi]
        cond = rng.randint(0, 7)
        addr = rng.randint(lo, hi)
        opnd = (cond << 9) | addr
    elif op == 0b0001:  # WAIT level (no permanent hang)
        pol = rng.randint(0, 1)
        src = rng.choice([0b000, 0b001, 0b010, 0b011])
        idx = rng.randint(0, 7) if src == 0b010 else rng.randint(19, 23)
        opnd = (pol << 11) | (src << 8) | idx
    elif op == 0b0010:  # IN
        src = rng.randint(0, 7)
        cnt = rng.choice([1, 2, 4, 8, 16])
        opnd = (src << 9) | cnt
    elif op == 0b0011:  # OUT
        dst = rng.choice([0, 1, 2, 3, 4, 6])
        cnt = rng.choice([1, 2, 4, 8, 16])
        opnd = (dst << 9) | cnt
    elif op == 0b0100:  # PUSH / PULL NOBLOCK (with occasional CHAIN on PUSH)
        direction = rng.randint(0, 1)
        cond = rng.randint(0, 1)
        chain = rng.randint(0, 1) if direction == 0 else 0
        opnd = (direction << 11) | (cond << 10) | (0 << 9) | (chain << 8)
    elif op == 0b0101:  # MOV
        dst = rng.choice([0, 1, 2, 5, 6])
        mop = rng.randint(0, 3)
        src = rng.randint(0, 9)
        opnd = (dst << 9) | (mop << 7) | src
    elif op == 0b0110:  # SET (exclude PLSE_INLINE=7 in S2 until S3 U-PLSE v3.1)
        dst = rng.choice([0, 1, 2, 4, 6])
        data = rng.randint(0, 31)
        opnd = (dst << 9) | data
    elif op == 0b0111:  # IRQ (non-blocking)
        clr = rng.randint(0, 1)
        idx = rng.randint(0, 7)
        opnd = (clr << 10) | idx
    elif op == 0b1000:  # ALU (all 8 ops)
        alu_op = rng.randint(0, 7)
        dst = rng.randint(0, 4)
        src_a = rng.randint(0, 7)
        src_b = rng.randint(0, 7)
        opnd = (alu_op << 9) | (dst << 6) | (src_a << 3) | src_b
    elif op == 0b1001:  # TIME STAMP / ADD (non-blocking)
        sub = rng.choice([0b00, 0b11])
        imm10 = rng.randint(0, 127) if sub == 0b11 else 0
        opnd = (sub << 10) | imm10
    elif op == 0b1010:  # CDR_SYNC ANY on toggling uio_in[0]
        opnd = (0 << 11) | (1 << 10) | 0
    elif op == 0b1011:  # INJ_CTRL
        cmd = rng.randint(0, 3)
        arg9 = rng.randint(0, 15)
        opnd = (cmd << 9) | arg9
    else:  # TRACE_TRIG
        opnd = rng.randint(0, 3) << 10

    word31 = (tags << 24) | (side << 21) | (delay << 16) | (op << 12) | opnd
    return pasm.compute_odd_parity(word31)


async def run_test_3_clean_room_randomized_100k_cycles(dut: VerilatorDut) -> int:
    rng = random.Random(20261213)
    clean = CleanEmulatorModel()
    cyc = await reset_both(dut, clean)

    rounds = 25
    steps_per_round = 4250  # 106,100 active randomized cycles (>1.17M total edges incl. SPI)
    total_active_cycles = 0

    for rnd in range(rounds):
        cyc = await spi_write(dut, clean, REG_SYS_CTRL, 0x0C, 1, cyc)
        n0 = rng.randint(16, 48)
        n1 = rng.randint(16, 48)
        org0 = rng.choice([0, 64, 256, 440])
        org1 = rng.choice([0, 96, 300, 448])

        prog0 = [gen_random_v31_instr(rng, org0, org0 + n0 - 1) for _ in range(n0)]
        prog1 = [gen_random_v31_instr(rng, org1, org1 + n1 - 1) for _ in range(n1)]
        if org0 != 0:
            boot0 = pasm.assemble(f".origin 0\n JMP {org0}").addr_map[0]
            cyc = await spi_load_imem(dut, clean, [boot0], 0, 0, cyc)
        if org1 != 0:
            boot1 = pasm.assemble(f".origin 0\n JMP {org1}").addr_map[0]
            cyc = await spi_load_imem(dut, clean, [boot1], 1, 0, cyc)
        cyc = await spi_load_imem(dut, clean, prog0, 0, org0, cyc)
        cyc = await spi_load_imem(dut, clean, prog1, 1, org1, cyc)

        cyc = await spi_write(dut, clean, REG_C0_WRAP_TARGET, org0, 2, cyc)
        cyc = await spi_write(dut, clean, REG_C0_WRAP_END, org0 + n0 - 1, 2, cyc)
        cyc = await spi_write(dut, clean, REG_C1_WRAP_TARGET, org1, 2, cyc)
        cyc = await spi_write(dut, clean, REG_C1_WRAP_END, org1 + n1 - 1, 2, cyc)

        c0_shift = (1 << 14) | (rng.randint(0, 1) << 13) | (rng.randint(0, 1) << 12) | (1 << 11) | (1 << 10) | (8 << 5) | 8
        c1_shift = (1 << 14) | (rng.randint(0, 1) << 13) | (rng.randint(0, 1) << 12) | (1 << 11) | (1 << 10) | (8 << 5) | 8
        cyc = await spi_write(dut, clean, REG_C0_SHIFT_CTRL, c0_shift, 2, cyc)
        cyc = await spi_write(dut, clean, REG_C1_SHIFT_CTRL, c1_shift, 2, cyc)
        cyc = await spi_write(dut, clean, REG_C0_PIN_BASE, (20 << 10) | (10 << 5) | 0, 2, cyc)
        cyc = await spi_write(dut, clean, REG_C0_PIN_SIDE, (0 << 10) | (12 << 5) | 11, 2, cyc)
        cyc = await spi_write(dut, clean, REG_C1_PIN_BASE, (4 << 10) | (13 << 5) | 4, 2, cyc)
        cyc = await spi_write(dut, clean, REG_C1_PIN_SIDE, (6 << 10) | (15 << 5) | 14, 2, cyc)
        cyc = await spi_write(dut, clean, REG_C0_DIV_INT, rng.randint(1, 4), 2, cyc)
        cyc = await spi_write(dut, clean, REG_C0_DIV_FRAC, rng.randint(0, 255), 1, cyc)
        cyc = await spi_write(dut, clean, REG_C1_DIV_INT, rng.randint(1, 4), 2, cyc)
        cyc = await spi_write(dut, clean, REG_C1_DIV_FRAC, rng.randint(0, 255), 1, cyc)
        cyc = await spi_write(dut, clean, REG_XBAR_CTRL, rng.choice([0x00, 0x01, 0x02, 0x03, 0x08]), 1, cyc)
        cyc = await spi_write(dut, clean, REG_XBAR_OD_MASK, rng.randint(0, 255), 1, cyc)

        for _ in range(3):
            cyc = await spi_write(dut, clean, REG_C0_TX_FIFO, rng.randint(0, 0xFFFF), 2, cyc)
            cyc = await spi_write(dut, clean, REG_C1_TX_FIFO, rng.randint(0, 0xFFFF), 2, cyc)

        sys_en = 0x03 | (rng.randint(0, 1) << 4) | (rng.randint(0, 1) << 5)
        cyc = await spi_write(dut, clean, REG_SYS_CTRL, sys_en, 1, cyc)

        for step_idx in range(steps_per_round):
            if step_idx % 700 == 350:
                cyc = await spi_write(dut, clean, REG_C0_TX_FIFO, rng.randint(0, 0xFFFF), 2, cyc)
                _, cyc = await spi_read(dut, clean, REG_C0_RX_FIFO, 2, cyc)
                cyc = await spi_write(dut, clean, REG_C1_TX_FIFO, rng.randint(0, 0xFFFF), 2, cyc)
                _, cyc = await spi_read(dut, clean, REG_C1_RX_FIFO, 2, cyc)
                _, cyc = await spi_read(dut, clean, REG_SYS_STATUS, 2, cyc)
            else:
                ext_ui = 0b001 | (rng.randint(0, 31) << 3)
                # Keep uio_in[0] toggling so CDR_SYNC unblocks deterministically
                ext_uio = (rng.randint(0, 127) << 1) | (step_idx & 1)
                ena_val = 0 if rng.randint(0, 15) == 0 else 1
                _, _, _, cyc = await step_both(dut, clean, cyc, ui_in=ext_ui, uio_in=ext_uio, ena=ena_val)
                total_active_cycles += 1

    print(
        f"  [Clean-Room Randomized] Verified {total_active_cycles} active cycles "
        f"({cyc} total edges incl. SPI) with 0 RTL mismatches."
    )
    return cyc


# ---------------------------------------------------------------------------
# Test 4: Uninitialized SRAM Speculative-Prefetch Poisoning & Power-Cycle Reload
# ---------------------------------------------------------------------------

async def run_test_4_uninit_sram_prefetch_and_power_cycle_reload(lib_path: Path) -> None:
    # Part A: Deliberately poison words immediately after JMP/wrap boundaries
    dut = VerilatorDut(lib_path)
    clean = CleanEmulatorModel()
    cyc = await reset_both(dut, clean)

    # Poisoned words that would raise parity error and @BRKPT if leaked from speculative prefetch:
    poison = [
        0x0000_0000,  # parity=0 with 0x0000_0000 -> odd parity error!
        0x0700_0000,  # @BRKPT | @FAULT | @TRACE + parity=0!
        0xFFFF_FFFE,  # odd parity error!
    ]
    cyc = await spi_load_imem(dut, clean, poison, 0, 1, cyc)   # addr 1..3 poisoned right after PC=0!
    cyc = await spi_load_imem(dut, clean, poison, 0, 17, cyc)  # addr 17..19 poisoned right after wrap_end=16!

    prog = pasm.assemble(
        """
        .origin 0
            JMP body           ; speculative prefetch of addr 1..2 MUST be flushed!
        .origin 15
        .wrap_target
        body:
            SET X, 2
            SET PINS, 1
        .wrap                  ; wrap at PC=16 -> PC=15 while addr 17..18 are poisoned!
        """
    )
    # Write ONLY valid words at 0 and 15..16 (leaving 1..3 and 17..19 poisoned!)
    cyc = await spi_load_imem(dut, clean, [prog.addr_map[0]], 0, 0, cyc)
    cyc = await spi_load_imem(dut, clean, [prog.addr_map[15], prog.addr_map[16]], 0, 15, cyc)
    cyc = await spi_write(dut, clean, REG_C0_WRAP_TARGET, 15, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C0_WRAP_END, 16, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C0_PIN_BASE, (20 << 10) | (10 << 5) | 10, 2, cyc)

    for div_int in (1, 2, 3):
        cyc = await spi_write(dut, clean, REG_SYS_CTRL, 0x04, 1, cyc)
        cyc = await spi_write(dut, clean, REG_C0_DIV_INT, div_int, 2, cyc)
        cyc = await spi_write(dut, clean, REG_SYS_CTRL, 0x01, 1, cyc)
        for _ in range(40):
            _, _, _, cyc = await step_both(dut, clean, cyc)
        dbg0, cyc = await spi_read(dut, clean, REG_C0_DBG_STATUS, 2, cyc)
        sys_st, cyc = await spi_read(dut, clean, REG_SYS_STATUS, 2, cyc)
        assert ((dbg0 >> 12) & 1) == 0, f"Spurious parity err from flushed poison prefetch at DIV_INT={div_int}: 0x{dbg0:04X}"
        assert ((dbg0 >> 9) & 1) == 0, f"Spurious BRKPT from flushed poison prefetch at DIV_INT={div_int}: 0x{dbg0:04X}"
        assert ((sys_st >> 15) & 1) == 0, f"Unexpected any_core_err at DIV_INT={div_int}: 0x{sys_st:04X}"

    # Part B: Simulate Tiny Tapeout slot deselection (ena=0) + full power-off wipe + RP2350 reload
    for _ in range(10):
        _, _, _, cyc = await step_both(dut, clean, cyc, ui_in=0xA9, uio_in=0x5A, ena=0)
    dut.close()

    # Recreate fresh VerilatorDut + fresh CleanEmulatorModel (hard power-down loses all FF & SRAM contents)
    dut = VerilatorDut(lib_path)
    clean = CleanEmulatorModel()
    cyc = await reset_both(dut, clean)

    reload_prog = pasm.assemble(
        """
        .origin 0
        .wrap_target
            PULL BLOCK
            ALU  XOR, ISR, OSR, 8
            OUT  PINS, 16
            PUSH BLOCK
        .wrap
        """
    )
    cyc = await spi_load_imem(dut, clean, reload_prog.to_contiguous_words(), 0, 0, cyc)
    cyc = await spi_write(dut, clean, REG_C0_WRAP_TARGET, 0, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C0_WRAP_END, len(reload_prog.addr_map) - 1, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C0_PIN_BASE, (20 << 10) | (10 << 5) | 10, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C0_TX_FIFO, 0xCAFE, 2, cyc)
    cyc = await spi_write(dut, clean, REG_SYS_CTRL, 0x01, 1, cyc)
    for _ in range(25):
        _, _, _, cyc = await step_both(dut, clean, cyc)
    rb_fifo, cyc = await spi_read(dut, clean, REG_C0_RX_FIFO, 2, cyc)
    assert rb_fifo == (0xCAFE ^ 8), f"Reload post-power-cycle mismatch: got 0x{rb_fifo:04X}"
    dut.close()


async def spi_load_trace(
    dut: VerilatorDut,
    clean: CleanEmulatorModel,
    start_addr: int,
    words: List[int],
    cyc: int,
) -> int:
    cyc = await spi_write(dut, clean, REG_TRACE_RD_ADDR, start_addr & 0x1FF, 2, cyc)
    payload = [(0b10 << 6) | (0b01 << 4)]
    for w in words:
        payload.extend([w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0xFF, (w >> 24) & 0xFF])
    _, cyc = await spi_xfer(dut, clean, payload, cyc)
    return cyc


async def spi_stream_trace(
    dut: VerilatorDut,
    clean: CleanEmulatorModel,
    count: int,
    cyc: int,
) -> Tuple[List[int], int]:
    rx, cyc = await spi_xfer(dut, clean, [0xC2] + [0x00] * (4 * count), cyc)
    out: List[int] = []
    for i in range(count):
        base = 1 + 4 * i
        out.append(rx[base] | (rx[base + 1] << 8) | (rx[base + 2] << 16) | (rx[base + 3] << 24))
    return out, cyc


# ---------------------------------------------------------------------------
# Test 5: Clean-Room Tri-Modal Wire Memory Verification (T3.4b)
# ---------------------------------------------------------------------------

async def run_test_5_clean_room_t34b_wire_memory(dut: VerilatorDut) -> None:
    clean = CleanEmulatorModel()
    cyc = await reset_both(dut, clean)

    # 1. Host 32b R/W (0x0B), CMD 10 (0x10), CMD 11(10), hw_clear_go 513-cycle wipe & mutex
    cyc = await spi_write(dut, clean, REG_STREAM_LEN, 0x0412, 2, cyc)
    assert (await spi_read(dut, clean, REG_STREAM_LEN, 2, cyc))[0] == 0x0412
    cyc = await spi_write(dut, clean, REG_TRACE_RD_ADDR, 40, 2, cyc)
    cyc = await spi_write(dut, clean, REG_TRACE_RD_DATA, 0xCAFEBABE, 4, cyc)
    cyc = await spi_load_trace(dut, clean, 100, [0x11112222, 0x33334444, 0x55556666], cyc)
    cyc = await spi_write(dut, clean, REG_TRACE_RD_ADDR, 40, 2, cyc)
    w40, cyc = await spi_read(dut, clean, REG_TRACE_RD_DATA, 4, cyc)
    assert w40 == 0xCAFEBABE
    cyc = await spi_write(dut, clean, REG_TRACE_RD_ADDR, 100, 2, cyc)
    streamed, cyc = await spi_stream_trace(dut, clean, 3, cyc)
    assert streamed == [0x11112222, 0x33334444, 0x55556666]

    cyc = await spi_write(dut, clean, REG_WIRE_MEM_CFG, 0x0020, 2, cyc)
    tst_mid, cyc = await spi_read(dut, clean, REG_TRACE_STATUS, 2, cyc)
    assert (tst_mid >> 13) & 1 == 1
    rd_busy, cyc = await spi_read(dut, clean, REG_TRACE_RD_DATA, 4, cyc)
    assert rd_busy == 0xDEAD_BEEF
    for _ in range(260):
        _, _, _, cyc = await step_both(dut, clean, cyc)
    cyc = await spi_write(dut, clean, REG_TRACE_RD_ADDR, 100, 2, cyc)
    assert (await spi_stream_trace(dut, clean, 3, cyc))[0] == [0, 0, 0]

    # 2. CAPTURE (circular trig_mode=01, post_trig_cnt=3, ARM_LA + @TRACE + STOP_LA coverage)
    prog_cap = pasm.assemble(
        """
        .origin 0
            SET  PINDIRS, 0x0F
            SET  PINS, 0x03 @TRACE [3]
            TRACE_TRIG ARM_LA
            SET  PINS, 0x0A [3]
        hold:
            SET  PINS, 0x05 [2]
            JMP  hold
        """
    ).to_contiguous_words()
    cyc = await spi_load_imem(dut, clean, prog_cap, 0, 0, cyc)
    cyc = await spi_write(dut, clean, REG_C0_PIN_BASE, 0, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C0_PIN_WIDTH, 0x44, 1, cyc)
    cyc = await spi_write(dut, clean, REG_C0_WRAP_TARGET, 4, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C0_WRAP_END, 5, 2, cyc)
    cyc = await spi_write(dut, clean, REG_TRACE_TRIG_MASK, 0x000F, 2, cyc)
    cyc = await spi_write(dut, clean, REG_TRACE_TRIG_VAL, 0x000A, 2, cyc)
    cyc = await spi_write(dut, clean, REG_WIRE_MEM_CFG, (3 << 8) | 0x00, 2, cyc)
    cyc = await spi_write(dut, clean, REG_TRACE_CTRL, 0x19, 1, cyc)  # trig_mode=01, wrap_en=1, en=1
    cyc = await spi_write(dut, clean, REG_SYS_CTRL, 0x01, 1, cyc)
    uio_cur = 0
    for k in range(45):
        uo, uio_out, uio_oe, cyc = await step_both(dut, clean, cyc, ui_in=(0x11 if k == 20 else 0x01), uio_in=uio_cur)
        uio_cur = uio_out & uio_oe
    st_cap, cyc = await spi_read(dut, clean, REG_TRACE_STATUS, 2, cyc)
    assert ((st_cap >> 9) & 1) == 1 and ((st_cap >> 12) & 1) == 1, f"Clean T3.4b cap fail: 0x{st_cap:04X}"
    cyc = await spi_write(dut, clean, REG_SYS_CTRL, 0x04, 1, cyc)

    # 3. REPLAY (delta=0 back-to-back zero-bubble + XBAR_OD_MASK + replay_loop)
    recs = [
        (0 << 16) | (0xFF << 8) | 0x55,
        (0 << 16) | (0xFF << 8) | 0xAA,
        (1 << 16) | (0xF0 << 8) | 0x3C,
    ]
    cyc = await spi_load_trace(dut, clean, 0, recs, cyc)
    cyc = await spi_write(dut, clean, REG_STREAM_LEN, len(recs), 2, cyc)
    cyc = await spi_write(dut, clean, REG_XBAR_OD_MASK, 0x0F, 1, cyc)
    cyc = await spi_write(dut, clean, REG_WIRE_MEM_CFG, 0x0009, 2, cyc)  # REPLAY, loop=1
    cyc = await spi_write(dut, clean, REG_TRACE_CTRL, 0x04, 1, cyc)
    cyc = await spi_write(dut, clean, REG_TRACE_CTRL, 0x01, 1, cyc)
    for _ in range(15):
        _, _, _, cyc = await step_both(dut, clean, cyc)
    cyc = await spi_write(dut, clean, REG_TRACE_CTRL, 0x00, 1, cyc)
    cyc = await spi_write(dut, clean, REG_XBAR_OD_MASK, 0x00, 1, cyc)

    # 4. STREAM_TX -> Core 0 -> PUSH chain=1 -> Core 1 -> STREAM_RX (odd_halfword_last=1)
    prog_fwd0 = pasm.assemble(
        """
        .origin 0
            PULL BLOCK
            MOV  ISR, OSR
            PUSH CHAIN BLOCK
        """
    ).to_contiguous_words()
    prog_fwd1 = pasm.assemble(
        """
        .origin 0
            PULL BLOCK
            MOV  ISR, OSR
            PUSH BLOCK
        """
    ).to_contiguous_words()
    cyc = await spi_write(dut, clean, REG_SYS_CTRL, 0x0C, 1, cyc)
    cyc = await spi_load_imem(dut, clean, prog_fwd0, 0, 0, cyc)
    cyc = await spi_load_imem(dut, clean, prog_fwd1, 1, 0, cyc)
    cyc = await spi_write(dut, clean, REG_C0_WRAP_TARGET, 0, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C0_WRAP_END, 2, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C1_WRAP_TARGET, 0, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C1_WRAP_END, 2, 2, cyc)

    tx_burst = [0xBEEF_CAFE, 0xDEAD_1234]  # 4 halfwords -> TX FIFO -> C0 RX? Use odd_halfword_last=1 -> 3 halfwords!
    cyc = await spi_load_trace(dut, clean, 0, tx_burst, cyc)
    cyc = await spi_write(dut, clean, REG_STREAM_LEN, (1 << 10) | 2, 2, cyc)  # 3 halfwords
    cyc = await spi_write(dut, clean, REG_WIRE_MEM_CFG, 0x0002, 2, cyc)  # STREAM_TX -> C0
    cyc = await spi_write(dut, clean, REG_TRACE_CTRL, 0x04, 1, cyc)
    cyc = await spi_write(dut, clean, REG_TRACE_CTRL, 0x01, 1, cyc)
    cyc = await spi_write(dut, clean, REG_SYS_CTRL, 0x13, 1, cyc)  # chain_01=1, C0+C1 en
    for _ in range(30):
        _, _, _, cyc = await step_both(dut, clean, cyc)
    cyc = await spi_write(dut, clean, REG_TRACE_CTRL, 0x00, 1, cyc)
    cyc = await spi_write(dut, clean, REG_STREAM_LEN, (1 << 10) | 2, 2, cyc)
    cyc = await spi_write(dut, clean, REG_WIRE_MEM_CFG, 0x0007, 2, cyc)  # STREAM_RX <- C1
    cyc = await spi_write(dut, clean, REG_TRACE_CTRL, 0x04, 1, cyc)
    cyc = await spi_write(dut, clean, REG_TRACE_CTRL, 0x01, 1, cyc)
    for _ in range(20):
        _, _, _, cyc = await step_both(dut, clean, cyc)
    st_rx, cyc = await spi_read(dut, clean, REG_TRACE_STATUS, 2, cyc)
    assert ((st_rx >> 9) & 1) == 1 and (st_rx & 0x1FF) == 2
    cyc = await spi_write(dut, clean, REG_TRACE_RD_ADDR, 0, 2, cyc)
    rx_words, cyc = await spi_stream_trace(dut, clean, 2, cyc)
    assert rx_words == [0xBEEF_CAFE, 0x0000_1234], f"Clean STREAM_RX mismatch: {[hex(x) for x in rx_words]}"


# ---------------------------------------------------------------------------
# Test 6: Clean-Room Temporal Assertion & PRNG Verification (T3.4c / T3.4d)
# ---------------------------------------------------------------------------

async def run_test_6_clean_room_t34c_t34d_assert_prng(dut: VerilatorDut) -> None:
    clean = CleanEmulatorModel()
    cyc = await reset_both(dut, clean)

    def _sel(rt: int, pa: int = 0, pb: int = 0, opt: int = 0, m: int = 0, v: int = 0) -> int:
        return ((v & 0xFF) << 24) | ((m & 0xFF) << 16) | ((opt & 0xF) << 12) | ((pb & 0xF) << 8) | ((pa & 0xF) << 4) | (rt & 0x7)

    # 1. PRNG reset default, zero-seed guard, MOV PRNG_LO, live REPLAY fuzz
    assert (await spi_read(dut, clean, REG_PRNG_SEED, 4, cyc))[0] == 0xACE1_1337
    cyc = await spi_write(dut, clean, REG_PRNG_SEED, 0x0000_0000, 4, cyc)
    assert (await spi_read(dut, clean, REG_PRNG_SEED, 4, cyc))[0] == 0xACE1_1337
    cyc = await spi_write(dut, clean, REG_PRNG_SEED, 0x0000_08F3, 4, cyc)
    rpl_recs = [(2 << 16) | (0xFF << 8) | 0x00, (1 << 16) | (0xFF << 8) | 0xAA]
    cyc = await spi_load_trace(dut, clean, 0, rpl_recs, cyc)
    cyc = await spi_write(dut, clean, REG_STREAM_LEN, len(rpl_recs), 2, cyc)
    cyc = await spi_write(dut, clean, REG_WIRE_MEM_CFG, 0x0011, 2, cyc)  # REPLAY + fuzz
    cyc = await spi_write(dut, clean, REG_TRACE_CTRL, 0x04, 1, cyc)
    cyc = await spi_write(dut, clean, REG_TRACE_CTRL, 0x01, 1, cyc)
    for _ in range(12):
        _, _, _, cyc = await step_both(dut, clean, cyc)
    cyc = await spi_write(dut, clean, REG_TRACE_CTRL, 0x00, 1, cyc)

    # Core 0 & Core 1 simultaneous MOV PRNG_LO
    prog_prng = pasm.assemble(".origin 0\n MOV ISR, PRNG_LO\n PUSH BLOCK\n h: JMP h").to_contiguous_words()
    cyc = await spi_load_imem(dut, clean, prog_prng, 0, 0, cyc)
    cyc = await spi_load_imem(dut, clean, prog_prng, 1, 0, cyc)
    cyc = await spi_write(dut, clean, REG_C0_WRAP_TARGET, 2, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C0_WRAP_END, 2, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C1_WRAP_TARGET, 2, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C1_WRAP_END, 2, 2, cyc)
    cyc = await spi_write(dut, clean, REG_PRNG_SEED, 0xCAFE_BAB1, 4, cyc)
    cyc = await spi_write(dut, clean, REG_SYS_CTRL, 0x03, 1, cyc)
    for _ in range(14):
        _, _, _, cyc = await step_both(dut, clean, cyc)
    assert (await spi_read(dut, clean, REG_C0_RX_FIFO, 2, cyc))[0] == 0xBAB1
    assert (await spi_read(dut, clean, REG_C1_RX_FIFO, 2, cyc))[0] == 0xBAB1
    cyc = await spi_write(dut, clean, REG_SYS_CTRL, 0x0C, 1, cyc)

    # 2. All 5 pe_assert rule types across 2 hardware slots (Phases A/B/C) + ASSERT_LOG + freeze_la + IRQ + ext_trig
    assert (await spi_read(dut, clean, REG_ASSERT_IDX, 1, cyc))[0] == 0x3C
    cyc = await spi_write(dut, clean, REG_ASSERT_IDX, 0xFF, 1, cyc)
    assert (await spi_read(dut, clean, REG_ASSERT_IDX, 1, cyc))[0] == 0x3D
    cyc = await spi_write(dut, clean, REG_ASSERT_CTRL, 0xFFFF, 2, cyc)
    assert (await spi_read(dut, clean, REG_ASSERT_CTRL, 2, cyc))[0] == 0x3333
    cyc = await spi_write(dut, clean, REG_ASSERT_CTRL, 0x0000, 2, cyc)

    # Phase A — Rule 0: FORBID_STATE uio[3:0]==0x0C >=2 clks; Rule 1: PULSE_WINDOW active-high uio_in[0], min=3, max=5
    cyc = await spi_write(dut, clean, REG_ASSERT_IDX, (2 << 2) | 0, 1, cyc)  # ext_trig uo_out[4]
    cyc = await spi_write(dut, clean, REG_ASSERT_SEL_CFG, _sel(0, opt=0, m=0x0F, v=0x0C), 4, cyc)
    cyc = await spi_write(dut, clean, REG_ASSERT_THRESH, 2, 4, cyc)
    cyc = await spi_write(dut, clean, REG_ASSERT_IDX, (2 << 2) | 1, 1, cyc)
    cyc = await spi_write(dut, clean, REG_ASSERT_SEL_CFG, _sel(1, pa=0, opt=1), 4, cyc)
    cyc = await spi_write(dut, clean, REG_ASSERT_THRESH, (5 << 16) | 3, 4, cyc)

    # Enable circular CAPTURE frozen by Rule 0 hit
    cyc = await spi_write(dut, clean, REG_TRACE_TRIG_MASK, 0x0000, 2, cyc)
    cyc = await spi_write(dut, clean, REG_WIRE_MEM_CFG, (1 << 8) | 0x00, 2, cyc)
    cyc = await spi_write(dut, clean, REG_TRACE_CTRL, 0x19, 1, cyc)
    cyc = await spi_write(dut, clean, REG_ASSERT_CTRL, 0x1113, 2, cyc)  # en rules 0,1; hit actions on Rule 0
    for uio in (0x00, 0x01, 0x01, 0x00, 0x0C, 0x0C, 0x0C, 0x08, 0x00):
        _, _, _, cyc = await step_both(dut, clean, cyc, ui_in=0x01, uio_in=uio)
    ast, cyc = await spi_read(dut, clean, REG_ASSERT_STATUS, 2, cyc)
    alog, cyc = await spi_read(dut, clean, REG_ASSERT_LOG, 4, cyc)
    tst, cyc = await spi_read(dut, clean, REG_TRACE_STATUS, 2, cyc)
    assert (ast & 0x0003) == 0x0003 and ((ast >> 8) & 0xFF) >= 2 and alog != 0
    assert ((tst >> 9) & 1) == 1, f"Expected freeze_la_on_hit, TRACE_STATUS=0x{tst:04X}"
    cyc = await spi_write(dut, clean, REG_ASSERT_CTRL, 0x0000, 2, cyc)
    cyc = await spi_write(dut, clean, REG_ASSERT_STATUS, 0xFF03, 2, cyc)

    # Phase B — Rule 0: DEADLINE_REQ_ACK req=rising uio_in[1], ack=rising uio_in[2], dl=3; Rule 1: EQUIV_MITER align=1 Core 0 uio[0] vs uio_in[3]
    cyc = await spi_write(dut, clean, REG_ASSERT_IDX, (2 << 2) | 0, 1, cyc)
    cyc = await spi_write(dut, clean, REG_ASSERT_SEL_CFG, _sel(2, pa=1, pb=2, opt=5), 4, cyc)
    cyc = await spi_write(dut, clean, REG_ASSERT_THRESH, 3, 4, cyc)
    cyc = await spi_write(dut, clean, REG_ASSERT_IDX, (2 << 2) | 1, 1, cyc)
    cyc = await spi_write(dut, clean, REG_ASSERT_SEL_CFG, _sel(4, pa=3, pb=0, opt=1), 4, cyc)
    cyc = await spi_write(dut, clean, REG_ASSERT_CTRL, 0x0003, 2, cyc)
    for uio in (0x00, 0x02, 0x00, 0x00, 0x00, 0x08, 0x00):
        _, _, _, cyc = await step_both(dut, clean, cyc, ui_in=0x01, uio_in=uio)
    ast_b, cyc = await spi_read(dut, clean, REG_ASSERT_STATUS, 2, cyc)
    alog_b, cyc = await spi_read(dut, clean, REG_ASSERT_LOG, 4, cyc)
    assert (ast_b & 0x0003) == 0x0003 and ((ast_b >> 8) & 0xFF) >= 2 and alog_b != 0
    cyc = await spi_write(dut, clean, REG_ASSERT_CTRL, 0x0000, 2, cyc)
    cyc = await spi_write(dut, clean, REG_ASSERT_STATUS, 0xFF03, 2, cyc)

    # Phase C — PHY_ERR_TRAP on Rule 0 catching Core 0 parity error
    cyc = await spi_write(dut, clean, REG_ASSERT_IDX, 0x3C, 1, cyc)
    cyc = await spi_write(dut, clean, REG_ASSERT_SEL_CFG, _sel(3, opt=0, m=0x08), 4, cyc)
    cyc = await spi_write(dut, clean, REG_ASSERT_CTRL, 0x0001, 2, cyc)
    bad_nop = pasm.assemble("NOP").to_contiguous_words()[0] ^ 0x8000_0000
    cyc = await spi_load_imem(dut, clean, [bad_nop], 0, 0, cyc)
    cyc = await spi_write(dut, clean, REG_C0_WRAP_TARGET, 0, 2, cyc)
    cyc = await spi_write(dut, clean, REG_C0_WRAP_END, 0, 2, cyc)
    cyc = await spi_write(dut, clean, REG_SYS_CTRL, 0x01, 1, cyc)
    for _ in range(18):
        _, _, _, cyc = await step_both(dut, clean, cyc)
    ast_pe, cyc = await spi_read(dut, clean, REG_ASSERT_STATUS, 2, cyc)
    assert (ast_pe & 0x0001) == 1 and ((ast_pe >> 8) & 0xFF) == 1


def main() -> int:
    lib_path = build_verilator_shared_lib(force=False)

    for name, fn in [
        ("test_1_clean_room_spi_and_sram_high", run_test_1_clean_room_spi_and_sram_high),
        ("test_2_clean_room_isa_v31_directed", run_test_2_clean_room_isa_v31_directed),
        ("test_3_clean_room_randomized_100k_cycles", run_test_3_clean_room_randomized_100k_cycles),
        ("test_5_clean_room_t34b_wire_memory", run_test_5_clean_room_t34b_wire_memory),
        ("test_6_clean_room_t34c_t34d_assert_prng", run_test_6_clean_room_t34c_t34d_assert_prng),
    ]:
        dut = VerilatorDut(lib_path)
        try:
            run_coroutine_sync(fn(dut))
            print(f"[PASS] {name}")
        finally:
            dut.close()

    run_coroutine_sync(run_test_4_uninit_sram_prefetch_and_power_cycle_reload(lib_path))
    print("[PASS] test_4_uninit_sram_prefetch_and_power_cycle_reload")
    print("\nT2.5 + T3.4b/c/d Clean-Room Differential Suite: ALL 6 TESTS PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
