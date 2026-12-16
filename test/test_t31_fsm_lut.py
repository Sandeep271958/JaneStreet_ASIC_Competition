#!/usr/bin/env python3
"""
Sprint S3 T3.1 Verification Suite: Clean-Slate 4-State U-PLSE Mealy FSM LUTs &
Explicit `C0/C1_PLSE_BIT_CLKS` (`test_t31_fsm_lut.py`).

Tests differentially against `sim_golden.ProtocolEmulatorGolden` across both
Native Verilator and Cocotb:
  1. `PLSE_FSM_PORT` (`0x1F`/`0x37`) 24-entry write + sequential auto-inc readback,
     bit masking (6b TX / 5b RX / >=24 reads 0), persistence across `sw_rst`, and
     `C0/C1_PLSE_BIT_CLKS` (`0x3E`/`0x3F`) R/W + `0 -> 1` clamping.
  2. All 9 invertible presets from `tools/linecode_verify.py` (`nrz`, `nrzi`,
     `nrzi_inv`, `manchester_ieee`, `manchester_thomas`, `diff_manchester`,
     `bmc`, `miller`, `rz`) running full Core 0 TX -> Core 1 RX roundtrip via
     `rx_pin_sel=13` (`peer_tx_in`), recovering exact `0xB49A` with `line_err==0`.
  3. MLT-3 3-level differential TX (`+1`, `0V/SE0`, `-1`) & `SYM_HIZ` (`10`)
     dynamic tristate OE modulation.
  4. RX illegal-symbol `line_err` (`C1_DBG_STATUS[11]`, `SYS_STATUS[15]`),
     `bit_valid==0` ISR-skip, and clearing via `PLSE_CFG` rewrite.
  5. Orthogonal composition of loadable 4-state TX FSM LUTs with the `N=1..7`
     hardware bit-stuffer (`bmc` + identical-pol `N=5` and `nrzi_inv` + `N=6`).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))
sys.path.insert(0, str(ROOT / "tools"))

import pasm
from linecode_verify import PRESETS, TxEntry, verify_line_code
from sim_golden import (
    ProtocolEmulatorGolden,
    RegAddr,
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


INVERTIBLE_PRESETS = [
    "nrz",
    "nrzi",
    "nrzi_inv",
    "manchester_ieee",
    "manchester_thomas",
    "diff_manchester",
    "bmc",
    "miller",
    "rz",
]


async def run_test_fsm_port_rw_and_bit_clks(adapter: DutAdapter) -> None:
    """Verify PLSE_FSM_PORT 24-entry R/W masking, auto-inc, sw_rst retention, and BIT_CLKS."""
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    tx_vals = [(0xFF00 | ((i * 11 + 5) & 0x3F)) for i in range(8)]
    rx_vals = [(0xAA00 | ((i * 7 + 3) & 0x1F)) for i in range(16)]

    # Verify hardware-reset default NRZ RX LUT (addr 8..11 = [0x08, 0x10, 0x10, 0x0C])
    # before writing custom values (guards against symmetric address-mapping inversions)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_MEM_ADDR, 8, 2, cyc)
    for exp_def in (0x08, 0x10, 0x10, 0x0C):
        rb_def, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_FSM_PORT, 2, cyc)
        assert rb_def == exp_def, f"Default RX LUT mismatch before write: got 0x{rb_def:02X}, exp 0x{exp_def:02X}"

    for core_id, mem_reg, fsm_reg, clk_reg in [
        (0, RegAddr.CORE0_MEM_ADDR, RegAddr.CORE0_FSM_PORT, RegAddr.C0_PLSE_BIT_CLKS),
        (1, RegAddr.CORE1_MEM_ADDR, RegAddr.CORE1_FSM_PORT, RegAddr.C1_PLSE_BIT_CLKS),
    ]:
        # Write 24 entries sequentially from addr 0 (including upper garbage bits)
        cyc = await _spi_write_reg(adapter, golden, mem_reg, 0, 2, cyc)
        for v in tx_vals + rx_vals:
            cyc = await _spi_write_reg(adapter, golden, fsm_reg, v, 2, cyc)

        ptr_after_wr, cyc = await _spi_read_reg(adapter, golden, mem_reg, 2, cyc)
        assert ptr_after_wr == 24, f"Core {core_id} MEM_ADDR after 24 writes: {ptr_after_wr}"

        # Reset pointer & read back 26 consecutive entries via auto-incrementing FSM_PORT reads
        cyc = await _spi_write_reg(adapter, golden, mem_reg, 0, 2, cyc)
        for i in range(26):
            rb, cyc = await _spi_read_reg(adapter, golden, fsm_reg, 2, cyc)
            if i < 8:
                exp = tx_vals[i] & 0x3F
            elif i < 24:
                exp = rx_vals[i - 8] & 0x1F
            else:
                exp = 0
            assert rb == exp, f"Core {core_id} FSM_PORT[{i}] mismatch: got 0x{rb:04X}, exp 0x{exp:04X}"

        ptr_after_rd, cyc = await _spi_read_reg(adapter, golden, mem_reg, 2, cyc)
        assert ptr_after_rd == 26, f"Core {core_id} MEM_ADDR after 26 reads: {ptr_after_rd}"

        # Test C*_PLSE_BIT_CLKS R/W and 0->1 clamp
        cyc = await _spi_write_reg(adapter, golden, clk_reg, 0x0000, 2, cyc)
        rb_bc, cyc = await _spi_read_reg(adapter, golden, clk_reg, 2, cyc)
        assert rb_bc == 1, f"Core {core_id} BIT_CLKS 0->1 clamp failed: {rb_bc}"

        cyc = await _spi_write_reg(adapter, golden, clk_reg, 0x1357, 2, cyc)
        rb_bc2, cyc = await _spi_read_reg(adapter, golden, clk_reg, 2, cyc)
        assert rb_bc2 == 0x1357, f"Core {core_id} BIT_CLKS R/W failed: 0x{rb_bc2:04X}"
        cyc = await _spi_write_reg(adapter, golden, clk_reg, 1, 2, cyc)

    # Pulse sw_rst on both cores and confirm loaded LUT entries survive
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, 1, cyc)
    for mem_reg, fsm_reg in [
        (RegAddr.CORE0_MEM_ADDR, RegAddr.CORE0_FSM_PORT),
        (RegAddr.CORE1_MEM_ADDR, RegAddr.CORE1_FSM_PORT),
    ]:
        cyc = await _spi_write_reg(adapter, golden, mem_reg, 0, 2, cyc)
        rb0, cyc = await _spi_read_reg(adapter, golden, fsm_reg, 2, cyc)
        assert rb0 == (tx_vals[0] & 0x3F), f"TX LUT[0] wiped by sw_rst: got 0x{rb0:02X}"
        cyc = await _spi_write_reg(adapter, golden, mem_reg, 8, 2, cyc)
        rb8, cyc = await _spi_read_reg(adapter, golden, fsm_reg, 2, cyc)
        assert rb8 == (rx_vals[0] & 0x1F), f"RX LUT[0] wiped by sw_rst: got 0x{rb8:02X}"


async def run_test_all_9_linecodes_tx_to_rx_roundtrip(adapter: DutAdapter) -> None:
    """Stream 0xB49A Core 0 TX -> Core 1 RX across all 9 invertible line codes via LUTs."""
    tx_prog = pasm.assemble(
        """
        .origin 0
            PULL  BLOCK
            SET   X, 15
        tx_loop:
            OUT   PINS, 1
            JMP   X--, tx_loop
        done:
            JMP   done
        """
    )
    rx_prog = pasm.assemble(
        """
        .origin 0
            NOP
            SET   Y, 15
            SET   PLSE, 0b01000
            NOP
        rx_loop:
            IN    PINS, 1
            JMP   Y--, rx_loop
            PUSH  BLOCK
        done:
            JMP   done
        """
    )

    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    payload = 0xB49A
    for preset_name in INVERTIBLE_PRESETS:
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, 1, cyc)
        cyc = await _spi_load_program(adapter, golden, tx_prog.to_contiguous_words(), 0, 0, cyc)
        cyc = await _spi_load_program(adapter, golden, rx_prog.to_contiguous_words(), 1, 0, cyc)
        spec, cyc = await _spi_load_fsm_lut(adapter, golden, 0, preset_name, cyc)
        _, cyc = await _spi_load_fsm_lut(adapter, golden, 1, preset_name, cyc)

        # Lockstep DIV_INT=8, BIT_CLKS=16 (2 core ticks/bit: OUT+JMP <-> IN+JMP)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 8, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_DIV_INT, 8, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 16, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.C1_PLSE_BIT_CLKS, 16, 2, cyc)

        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(31), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, pack_wrap_end(31), 2, cyc)

        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 4, 2, cyc)  # uio[4]
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_BASE, (0 << 10) | (6 << 5) | 6, 2, cyc)
        # out_shiftdir=1 (LSB-first), in_shiftdir=1 (LSB-first -> LSBs shift down into bits[0..15])
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 16, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_SHIFT_CTRL, (1 << 13) | 16, 2, cyc)

        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_PLSE_CFG,
            pack_plse_cfg(
                tx_fsm_en=True,
                diff_out=spec.diff_out,
                half_bit_en=spec.half_bit_en,
                init_state=spec.init_state,
                rx_init_st=spec.init_state,
            ),
            2,
            cyc,
        )
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE1_PLSE_CFG,
            pack_plse_cfg(
                tx_fsm_en=False,
                rx_fsm_en=True,
                half_bit_en=spec.half_bit_en,
                init_state=spec.init_state,
                rx_init_st=spec.init_state,
            ),
            2,
            cyc,
        )
        # Core 1 rx_pin_sel = 13 (peer_tx_in from Core 0 eff_reg_out_val[out_base=4])
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PLSE_FILT, (13 << 4), 1, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, payload, 2, cyc)

        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, 1, cyc)
        for _ in range(340):
            await _step_both(adapter, golden, cyc, ui_in=0b001)
            cyc += 1

        rx_word, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_RX_FIFO, 2, cyc)
        dbg1, cyc = await _spi_read_reg(adapter, golden, RegAddr.C1_DBG_STATUS, 2, cyc)
        assert rx_word == payload, (
            f"Preset '{preset_name}' roundtrip failed: got 0x{rx_word:04X}, expected 0x{payload:04X}"
        )
        assert ((dbg1 >> 11) & 1) == 0, f"Preset '{preset_name}' unexpected line_err! C1_DBG=0x{dbg1:04X}"


async def run_test_mlt3_three_level_tx_and_hiz_symbol(adapter: DutAdapter) -> None:
    """Verify MLT-3 (+1/0V/-1) differential states and SYM_HIZ tristate OE toggling."""
    prog = pasm.assemble(
        """
        .wrap_target
            OUT PINS, 1
        .wrap
        """
    )
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # Part A: MLT-3 3-level TX (+1=(1,0), 0V=(0,0), -1=(0,1), 0V=(0,0), ...)
    cyc = await _spi_load_program(adapter, golden, prog.to_contiguous_words(), 0, 0, cyc)
    spec, cyc = await _spi_load_fsm_lut(adapter, golden, 0, "mlt3", cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 4, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 4, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 4, 2, cyc)  # uio[4], uio[5]
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | (1 << 10) | 16, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(
        adapter,
        golden,
        RegAddr.CORE0_PLSE_CFG,
        pack_plse_cfg(tx_fsm_en=True, diff_out=True, half_bit_en=False, init_state=spec.init_state),
        2,
        cyc,
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xFFFF, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)

    seen_levels = set()
    for _ in range(40):
        _, uio_out, uio_oe = await _step_both(adapter, golden, cyc, ui_in=0b001)
        if ((uio_oe >> 4) & 0x3) == 0x3:
            seen_levels.add(((uio_out >> 4) & 1, (uio_out >> 5) & 1))
        cyc += 1

    assert seen_levels == {(1, 0), (0, 0), (0, 1)}, f"MLT-3 levels missing: {seen_levels}"

    # Part B: SYM_HIZ (10) on bit=0, SYM_1 (01) on bit=1 -> actively drives uio_oe[4] 0 vs 1
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_MEM_ADDR, 0, 2, cyc)
    hiz_e0 = TxEntry(next_state=0, sym_h1=2, sym_h2=2).pack()
    hiz_e1 = TxEntry(next_state=0, sym_h1=1, sym_h2=1).pack()
    for _ in range(4):
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_FSM_PORT, hiz_e0, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_FSM_PORT, hiz_e1, 2, cyc)

    cyc = await _spi_write_reg(
        adapter,
        golden,
        RegAddr.CORE0_PLSE_CFG,
        pack_plse_cfg(tx_fsm_en=True, diff_out=False, half_bit_en=False, init_state=0),
        2,
        cyc,
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xA55A, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)

    oe_vals = set()
    for _ in range(36):
        _, _, uio_oe = await _step_both(adapter, golden, cyc, ui_in=0b001)
        oe_vals.add((uio_oe >> 4) & 1)
        cyc += 1
    assert oe_vals == {0, 1}, f"SYM_HIZ failed to modulate uio_oe[4]: {oe_vals}"


async def run_test_rx_illegal_symbol_line_err_and_isr_skip(adapter: DutAdapter) -> None:
    """Inject illegal Manchester symbol (0,0); assert line_err=1 & bit_valid=0 ISR skip."""
    rx_prog = pasm.assemble(
        """
        .origin 0
            WAIT  1 EXT_TRIG
            SET   PLSE, 0b01000 [7]
            IN    PINS, 1       [7]
            IN    PINS, 1       [7]
            IN    PINS, 1
            PUSH  BLOCK
        done:
            JMP   done
        """
    )
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    cyc = await _spi_load_program(adapter, golden, rx_prog.to_contiguous_words(), 1, 0, cyc)
    spec, cyc = await _spi_load_fsm_lut(adapter, golden, 1, "manchester_ieee", cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_DIV_INT, 1, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.C1_PLSE_BIT_CLKS, 8, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, pack_wrap_end(31), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_BASE, (0 << 10) | (6 << 5) | 6, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_SHIFT_CTRL, (0 << 13) | 16, 2, cyc)  # MSB-first -> pushes (1<<1)|0 = 0b10
    cyc = await _spi_write_reg(
        adapter,
        golden,
        RegAddr.CORE1_PLSE_CFG,
        pack_plse_cfg(tx_fsm_en=False, rx_fsm_en=True, half_bit_en=True, init_state=spec.init_state),
        2,
        cyc,
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PLSE_FILT, (4 << 4), 1, cyc)  # uio_in[4]
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x02, 1, cyc)

    # Settle Core 1 onto WAIT 1 EXT_TRIG (PC=0)
    for _ in range(6):
        await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=0)
        cyc += 1

    # Assert EXT_TRIG=1; 2 clocks later Core 1 unblocks -> SET PLSE [7] finishes on s10
    # and the 3 x 8-clock Manchester windows span s3..s10, s12..s19, s20..s27 (2-FF synced):
    #   Window 0 (valid '1' = 0 -> 1): 4x 0, 4x 1
    #   Window 1 (illegal   = 0 -> 0): steady 0 (raises line_err & skips ISR shift!)
    #   Window 2 (valid '0' = 1 -> 0): 4x 1, 4x 0
    wire_bits: List[int] = [0] * 5 + [1] * 4 + [0] * 9 + [1] * 4 + [0] * 12
    for bit_val in wire_bits:
        await _step_both(adapter, golden, cyc, ui_in=0b001 | (1 << 3), uio_in=(bit_val << 4))
        cyc += 1

    dbg1, cyc = await _spi_read_reg(adapter, golden, RegAddr.C1_DBG_STATUS, 2, cyc)
    sys_st, cyc = await _spi_read_reg(adapter, golden, RegAddr.SYS_STATUS, 2, cyc)
    rx_word, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_RX_FIFO, 2, cyc)

    assert ((dbg1 >> 11) & 1) == 1, f"Expected C1_DBG_STATUS[11] line_err=1, got 0x{dbg1:04X}"
    assert ((sys_st >> 15) & 1) == 1, f"Expected SYS_STATUS[15] any_core_err=1, got 0x{sys_st:04X}"
    # Only the 2 valid bits ('1', then '0' shifted MSB-first) must be present -> 0b10
    assert rx_word == 0b10, f"Expected ISR=0b10 after skipping illegal symbol, got 0x{rx_word:04X}"

    # Re-writing PLSE_CFG clears sticky line_err cleanly
    cyc = await _spi_write_reg(
        adapter,
        golden,
        RegAddr.CORE1_PLSE_CFG,
        pack_plse_cfg(tx_fsm_en=False, rx_fsm_en=True, half_bit_en=True, init_state=spec.init_state),
        2,
        cyc,
    )
    dbg1_clr, cyc = await _spi_read_reg(adapter, golden, RegAddr.C1_DBG_STATUS, 2, cyc)
    assert ((dbg1_clr >> 11) & 1) == 0, f"Expected PLSE_CFG write to clear line_err: 0x{dbg1_clr:04X}"


async def run_test_orthogonal_fsm_lut_plus_bit_stuffer(adapter: DutAdapter) -> None:
    """Compose loadable 4-state TX FSM LUTs with N=5 identical-pol & N=6 ones-only bit-stuffer."""
    prog = pasm.assemble(
        """
        .wrap_target
            OUT PINS, 1
        .wrap
        """
    )
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    cases = [
        # (preset, stuff_n, stuff_pol, div_int, tx_word)
        ("bmc", 5, 1, 8, 0xFFFF),
        ("nrzi_inv", 6, 0, 6, 0xFFFF),
    ]
    for preset_name, stuff_n, stuff_pol, div_int, tx_word in cases:
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
        cyc = await _spi_load_program(adapter, golden, prog.to_contiguous_words(), 0, 0, cyc)
        spec, cyc = await _spi_load_fsm_lut(adapter, golden, 0, preset_name, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, div_int, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, div_int, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 4, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | (1 << 10) | 16, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2, cyc)
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_PLSE_CFG,
            pack_plse_cfg(
                tx_fsm_en=True,
                stuff_n=stuff_n,
                stuff_pol=stuff_pol,
                diff_out=True,
                half_bit_en=spec.half_bit_en,
                init_state=spec.init_state,
            ),
            2,
            cyc,
        )
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, tx_word, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)

        saw_hold = False
        for _ in range(div_int * 19):
            _, uio_out, _ = await _step_both(adapter, golden, cyc, ui_in=0b001)
            txp = (uio_out >> 4) & 1
            txn = (uio_out >> 5) & 1
            assert (txp ^ txn) == 1
            if golden.cores[0].plse.plse_hold:
                saw_hold = True
            cyc += 1
        assert saw_hold, f"Expected autonomous plse_hold stall for {preset_name} + stuff_n={stuff_n}"


NATIVE_VERILATOR_TESTS = [
    ("test_fsm_port_rw_and_bit_clks", run_test_fsm_port_rw_and_bit_clks),
    ("test_all_9_linecodes_tx_to_rx_roundtrip", run_test_all_9_linecodes_tx_to_rx_roundtrip),
    ("test_mlt3_three_level_tx_and_hiz_symbol", run_test_mlt3_three_level_tx_and_hiz_symbol),
    ("test_rx_illegal_symbol_line_err_and_isr_skip", run_test_rx_illegal_symbol_line_err_and_isr_skip),
    ("test_orthogonal_fsm_lut_plus_bit_stuffer", run_test_orthogonal_fsm_lut_plus_bit_stuffer),
]


if HAS_COCOTB:

    @cocotb.test()
    async def test_fsm_port_rw_and_bit_clks(dut) -> None:
        await run_test_fsm_port_rw_and_bit_clks(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_all_9_linecodes_tx_to_rx_roundtrip(dut) -> None:
        await run_test_all_9_linecodes_tx_to_rx_roundtrip(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_mlt3_three_level_tx_and_hiz_symbol(dut) -> None:
        await run_test_mlt3_three_level_tx_and_hiz_symbol(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_rx_illegal_symbol_line_err_and_isr_skip(dut) -> None:
        await run_test_rx_illegal_symbol_line_err_and_isr_skip(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_orthogonal_fsm_lut_plus_bit_stuffer(dut) -> None:
        await run_test_orthogonal_fsm_lut_plus_bit_stuffer(await start_cocotb_dut(dut))
