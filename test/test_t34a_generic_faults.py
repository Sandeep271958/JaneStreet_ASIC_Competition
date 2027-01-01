#!/usr/bin/env python3
"""
Sprint S3 T3.4a Verification Suite: Generic Pattern Match, Crossbar Purge &
Deterministic Fault Triggers (`test_t34a_generic_faults.py`).

Tests differentially against `sim_golden.ProtocolEmulatorGolden` across both
Native Verilator and Cocotb:
  1. `test_t34a_generic_pat_match_and_od_purge`:
     - Proves legacy hardcoded `uio[2:3]` `SE0_DETECT` shortcut is purged:
       with `PAT_MATCH[7:0] == 0` and `PLSE_FILT.pat_en == 1`, `uio[3:2] == 00`
       produces `plse_pat_status == 0`.
     - Verifies `PLSE_FILT[3]` (`pat_en`) gating and arbitrary `uio[7:0]`
       bitmask/value matching via `WAIT 1 PAT_MATCH` & `IN STATUS, 8`.
     - Verifies generic `XBAR_OD_MASK[7:0]` across upper + lower `uio` pins.
  2. `test_t34a_invert_1_bit_cfg_tag_and_inj_ctrl`:
     - Verifies `FAULT_CFG[4:0]` strictly masks to `0` on readback.
     - Tests `invert_1_bit` via `FAULT_CFG` (`arm=1`, `bit_idx=5`, 1-shot clear),
       `INJ_CTRL ARM_1SHOT`, `@FAULT` tag `[25]`, `INJ_CTRL FLIP_NEXT_BIT` across
       both 4-state TX FSM (`tx_fsm_en=1`) and raw PIO (`tx_fsm_en=0`), plus
       `INJ_CTRL DISARM` and reserved `RSV` no-op.
  3. `test_t34a_skip_stuff_detected_by_peer_rx`:
     - Core 0 TX -> Core 1 RX via `rx_pin_sel=13` on both USB NRZI (`N=6`) and
       CAN NRZ (`N=5`): baseline passes with `stuff_err == 0`, while
       `skip_1_stuff_bit` (both `FAULT_CFG` and `@FAULT`) skips stuff insertion
       and triggers Core 1 `C1_DBG_STATUS[10]` (`stuff_err=1`) & `SYS_STATUS[15]`.
  4. `test_t34a_corrupt_crc_detected_by_peer_rx`:
     - Core 0 TX (`CRC-16`) -> Core 1 RX (`CRC-16`, `dir=1`) via `rx_pin_sel=13`:
       baseline verifies `CRC_VAL == 0` / `crc_mismatch == 0`, while
       `corrupt_crc` (both `FAULT_CFG` and `@FAULT`) flips TX CRC bit `[0]`
       and triggers Core 1 `C1_DBG_STATUS[15]` (`crc_mismatch=1`).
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
from sim_golden import (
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
    _spi_write_reg,
    _step_both,
)

try:
    import cocotb
    from test_core import start_cocotb_dut

    HAS_COCOTB = True
except ImportError:
    HAS_COCOTB = False


def _pack_fault_cfg(bit_idx: int, arm: bool, fault_mode: int) -> int:
    return ((bit_idx & 0xFF) << 8) | ((1 if arm else 0) << 7) | ((fault_mode & 0x3) << 5)


async def run_test_t34a_generic_pat_match_and_od_purge(adapter: DutAdapter) -> None:
    """Verify purged uio[2:3] SE0 shortcut, generic PAT_MATCH + pat_en, and XBAR_OD_MASK[7:0]."""
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # 1. Negative Control A: PAT_MATCH[7:0]==0 with PLSE_FILT.pat_en==1 must yield 0 even on uio[3:2]==00
    prog_status = pasm.assemble(
        """
        .origin 0
            IN    STATUS, 8
            PUSH  BLOCK
        done:
            JMP   done
        """
    )
    cyc = await _spi_load_program(adapter, golden, prog_status.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(2), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_FILT, 0x08, 1, cyc)  # pat_en=1
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PAT_MATCH, 0x0000, 2, cyc)  # mask=0
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)
    for _ in range(18):
        await _step_both(adapter, golden, cyc, ui_in=0x01, uio_in=0x00)
        cyc += 1
    st0, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc)
    assert ((st0 >> 4) & 1) == 0, f"Hardcoded uio[2:3] SE0 shortcut still active! STATUS=0x{st0:04X}"

    # 2. Negative Control B: Non-zero PAT_MATCH (0x000C) with pat_en==0 must also yield 0
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_FILT, 0x00, 1, cyc)  # pat_en=0
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PAT_MATCH, 0x000C, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)
    for _ in range(18):
        await _step_both(adapter, golden, cyc, ui_in=0x01, uio_in=0xF3)  # uio[3:2]=00
        cyc += 1
    st1, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc)
    assert ((st1 >> 4) & 1) == 0, f"PAT_MATCH fired with pat_en==0! STATUS=0x{st1:04X}"

    # 3. Positive generic PAT_MATCH: mask=0xA5, val=0x81 on uio[7,5,2,0] = 1,0,0,1
    prog_wait_pat = pasm.assemble(
        """
        .origin 0
            WAIT  1 PAT_MATCH
            IN    STATUS, 8
            PUSH  BLOCK
        done:
            JMP   done
        """
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
    cyc = await _spi_load_program(adapter, golden, prog_wait_pat.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(3), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_FILT, 0x08, 1, cyc)  # pat_en=1
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PAT_MATCH, 0x81A5, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)

    # Non-matching pattern (0x80 -> bit0=0 fails mask=0xA5,val=0x81): core MUST stay stalled at PC=0
    for _ in range(16):
        await _step_both(adapter, golden, cyc, ui_in=0x01, uio_in=0x80)
        cyc += 1
    assert golden.cores[0].stalled and golden.cores[0].pc == 0

    # Generic matching pattern: 0xD3 & 0xA5 == 0x81 (unmasked bits 6,4,3,1 ignored!)
    for _ in range(14):
        await _step_both(adapter, golden, cyc, ui_in=0x01, uio_in=0xD3)
        cyc += 1
    st2, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc)
    assert ((st2 >> 4) & 1) == 1, f"Expected WAIT 1 PAT_MATCH wakeup w/ bit4=1, got 0x{st2:04X}"

    # 4. Generic XBAR_OD_MASK across upper & lower uio pins (0xD5)
    prog_od = pasm.assemble(
        """
        .origin 0
            SET   PINDIRS, 0x1F
            SET   PINS, 0x1F   [31]
            NOP                [31]
            SET   PINS, 0x00   [31]
        done:
            JMP   done
        """
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
    cyc = await _spi_load_program(adapter, golden, prog_od.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (0 << 5) | 0, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_WIDTH, 0x55, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 2, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(4), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_OD_MASK, 0xD5, 1, cyc)
    hi_obs, lo_obs = [], []
    def _obs_od(_uo, uio_out, uio_oe):
        if (uio_oe & 0x1F) == 0x0A and (uio_out & 0x1F) == 0x0A:
            hi_obs.append((uio_out, uio_oe))
        if (uio_oe & 0x1F) == 0x1F and (uio_out & 0x1F) == 0x00:
            lo_obs.append((uio_out, uio_oe))
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)

    for _ in range(220):
        _, uio_out, uio_oe = await _step_both(adapter, golden, cyc, ui_in=0x01)
        _obs_od(0, uio_out, uio_oe)
        assert (uio_out & 0xD5) == 0, f"Open-drain pin drove high: uio_out=0x{uio_out:02X}"
        cyc += 1
    assert len(hi_obs) > 0 and len(lo_obs) > 0, (
        f"Generic XBAR_OD_MASK check failed: hi={len(hi_obs)}, lo={len(lo_obs)}"
    )


async def run_test_t34a_invert_1_bit_cfg_tag_and_inj_ctrl(adapter: DutAdapter) -> None:
    """Verify FAULT_CFG[4:0]=0, invert_1_bit (FAULT_CFG + @FAULT), and INJ_CTRL cmds."""
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # 1. Verify FAULT_CFG[4:0] reads back 0 per Red-Line Cut List
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_FAULT_CFG, 0xFFFF, 2, cyc)
    rb, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_FAULT_CFG, 2, cyc)
    assert rb == 0xFFE0, f"Expected FAULT_CFG[4:0]==0 (0xFFE0), got 0x{rb:04X}"

    # 2. FAULT_CFG mode=01 (invert_1_bit), bit_idx=5, arm=1 over 16b TX FSM NRZ + CRC-16
    prog_tx16 = pasm.assemble(
        """
        .origin 0
            PULL  BLOCK
            SET   PLSE, 0b00011    ; rst_crc + crc_en=1
            SET   X, 15
        bit_loop:
            OUT   PINS, 1
            JMP   X--, bit_loop
        done:
            JMP   done
        """
    )
    payload = 0xB49A
    cyc = await _spi_load_program(adapter, golden, prog_tx16.to_contiguous_words(), 0, 0, cyc)
    spec, cyc = await _spi_load_fsm_lut(adapter, golden, 0, "nrz", cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 4, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 4, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(prog_tx16.addr_map) - 1), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 4, 2, cyc)  # uio[4]
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 16, 2, cyc)
    cyc = await _spi_write_reg(
        adapter,
        golden,
        RegAddr.CORE0_PLSE_CFG,
        pack_plse_cfg(tx_fsm_en=True, init_state=spec.init_state),
        2,
        cyc,
    )
    p_usb, i_usb, _ = host_align_crc(0x8005, 0xFFFF, 16, reflect=True)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_POLY, p_usb, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_INIT, i_usb, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=True), 1, cyc)
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE0_FAULT_CFG, _pack_fault_cfg(bit_idx=5, arm=True, fault_mode=1), 2, cyc
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, payload, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)

    # Sample wire state after each of the 16 TX OUT PINS (PC==3) retirements
    wire_bits: List[int] = []
    out_just_retired = False
    for _ in range(180):
        pc_before = golden.cores[0].pc
        _, uio_out, _ = await _step_both(adapter, golden, cyc, ui_in=0x01)
        cyc += 1
        if out_just_retired:
            wire_bits.append((uio_out >> 4) & 1)
        out_just_retired = (pc_before == 3 and golden.cores[0].pc == 4)
    assert len(wire_bits) == 16, f"Expected 16 TX bits sampled, got {len(wire_bits)}"
    rx_word = sum((b & 1) << i for i, b in enumerate(wire_bits))
    assert rx_word == (payload ^ (1 << 5)), (
        f"Expected bit 5 inverted (0x{payload ^ (1 << 5):04X}), got 0x{rx_word:04X}"
    )
    # CRC must remain clean on uninverted payload bits
    exp_crc = compute_crc_reference([(payload >> i) & 1 for i in range(16)], 0x8005, 0xFFFF, 16, reflect=True)
    crc_rb, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_CRC_VAL, 4, cyc)
    assert crc_rb == exp_crc, f"TX CRC was unexpectedly corrupted by invert_1_bit: got 0x{crc_rb:04X}, exp 0x{exp_crc:04X}"

    # Verify one-shot disarm + firmware re-arm via INJ_CTRL ARM_1SHOT (`cmd=001`) +
    # DISARM (`cmd=000`) + RSV (`010`) + FLIP_NEXT_BIT (`011`) + @FAULT tag (`[25]`)
    # in raw PIO mode (`tx_fsm_en=0`) to verify both FSM and non-FSM fault paths.
    src_with_tag = """
        .origin 0
            WAIT  1 EXT_TRIG    ; 0: sync release after SPI SYS_CTRL write completes
            SET   PINDIRS, 1    ; 1
            PULL  BLOCK         ; 2
            OUT   PINS, 1       ; 3: bit0=0 (clean)
            OUT   PINS, 1       ; 4: bit1=0 (clean)
            OUT   PINS, 1 @FAULT ; 5: bit2=0 (tagged @FAULT -> flips = 1)
            OUT   PINS, 1       ; 6: bit3=0 (clean)
            OUT   PINS, 1       ; 7: bit4=0 (clean)
            OUT   PINS, 1       ; 8: bit5=0 (disarmed -> clean)
            INJ_CTRL ARM_1SHOT  ; 9: re-arms bit_idx=5 & resets tx_bit_idx=0
            OUT   PINS, 1       ; 10: idx0=0
            OUT   PINS, 1       ; 11: idx1=0
            OUT   PINS, 1       ; 12: idx2=0
            OUT   PINS, 1       ; 13: idx3=0
            OUT   PINS, 1       ; 14: idx4=0
            OUT   PINS, 1       ; 15: idx5=0 (armed match -> flips = 1)
            INJ_CTRL ARM_1SHOT  ; 16: re-arm then cancel via DISARM + RSV
            INJ_CTRL DISARM     ; 17
            INJ_CTRL RSV        ; 18
            OUT   PINS, 1       ; 19: idx0=0 (disarmed -> clean)
            INJ_CTRL FLIP_NEXT_BIT ; 20
            OUT   PINS, 1       ; 21: inverted = 1
            OUT   PINS, 1       ; 22: 0 (auto-cleared)
        done:
            JMP   done
        """
    p_tag = pasm.assemble(src_with_tag)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
    cyc = await _spi_load_program(adapter, golden, p_tag.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (0 << 10) | (4 << 5) | 4, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_WIDTH, 0x11, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 16, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(p_tag.addr_map) - 1), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 2, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 2, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(tx_fsm_en=False), 2, cyc)
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE0_FAULT_CFG, _pack_fault_cfg(bit_idx=5, arm=False, fault_mode=1), 2, cyc
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0x0000, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)

    out_after_pc: dict[int, int] = {}
    just_retired_pc: int | None = None
    for _ in range(110):
        pc_prev = golden.cores[0].pc
        _, uio_out, _ = await _step_both(adapter, golden, cyc, ui_in=0x09)
        cyc += 1
        if just_retired_pc is not None and just_retired_pc not in out_after_pc:
            out_after_pc[just_retired_pc] = (uio_out >> 4) & 1
        just_retired_pc = pc_prev if (golden.cores[0].pc != pc_prev) else None

    assert out_after_pc[3] == 0 and out_after_pc[4] == 0
    assert out_after_pc[5] == 1, "@FAULT tag on OUT PINS failed to invert bit in raw PIO mode"
    assert out_after_pc[6] == 0 and out_after_pc[8] == 0
    assert out_after_pc[15] == 1, "INJ_CTRL ARM_1SHOT failed to invert bit_idx=5"
    assert out_after_pc[19] == 0, "INJ_CTRL DISARM/RSV failed to stay clean"
    assert out_after_pc[21] == 1, "INJ_CTRL FLIP_NEXT_BIT failed to invert next OUT PINS bit"
    assert out_after_pc[22] == 0, "INJ_CTRL FLIP_NEXT_BIT failed to auto-clear after 1 bit"


async def run_test_t34a_skip_stuff_detected_by_peer_rx(adapter: DutAdapter) -> None:
    """Core 0 TX -> Core 1 RX via peer_tx_in: skip_1_stuff_bit triggers Core 1 stuff_err=1."""
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # Core 0 TX sends 16 ones cleanly (or w/ skip_stuff on idx 0 / @FAULT on idx 5) -> 18 wire bits max
    p_tx_cfg = pasm.assemble(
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
    p_rx = pasm.assemble(
        """
        .origin 0
            NOP
            SET   Y, 17
            SET   PLSE, 0b01000
            NOP
        rx_loop:
            IN    PINS, 1
            JMP   Y--, rx_loop
        done:
            JMP   done
        """
    )

    # Build a @FAULT-tagged unrolled 16-bit TX program (tagging the 6th '1' bit = index 5)
    tag_lines = [".origin 0", "    PULL  BLOCK"]
    for i in range(16):
        tag_lines.append("    OUT   PINS, 1 @FAULT" if i == 5 else "    OUT   PINS, 1")
    tag_lines.extend(["done:", "    JMP   done"])
    p_tx_tag = pasm.assemble("\n".join(tag_lines))

    for case_name, fault_mode, fault_arm_reg, fault_idx, use_tag, expect_err in [
        ("usb_nrzi_clean", 0, False, 0, False, 0),
        ("usb_nrzi_skip_by_idx0", 2, True, 0, False, 1),
        ("usb_nrzi_skip_by_tag", 2, False, 0, True, 1),
        ("can_nrz_skip_by_idx0", 2, True, 0, False, 1),
    ]:
        is_can = case_name.startswith("can_")
        preset = "nrz" if is_can else "nrzi"
        stuff_n = 5 if is_can else 6
        stuff_pol = 1 if is_can else 0
        payload = 0x0000 if is_can else 0xFFFF
        tx_prog = p_tx_tag if use_tag else p_tx_cfg

        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, 1, cyc)
        cyc = await _spi_load_program(adapter, golden, tx_prog.to_contiguous_words(), 0, 0, cyc)
        cyc = await _spi_load_program(adapter, golden, p_rx.to_contiguous_words(), 1, 0, cyc)
        spec, cyc = await _spi_load_fsm_lut(adapter, golden, 0, preset, cyc)
        _, cyc = await _spi_load_fsm_lut(adapter, golden, 1, preset, cyc)

        div_tx = 16 if use_tag else 8  # Unrolled OUT uses 1 core tick/bit (16); loop uses 2 ticks/bit (8)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, div_tx, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_DIV_INT, 8, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 16, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.C1_PLSE_BIT_CLKS, 16, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(tx_prog.addr_map) - 1), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, pack_wrap_end(len(p_rx.addr_map) - 1), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 4, 2, cyc)  # uio[4]
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_BASE, (0 << 10) | (6 << 5) | 6, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 16, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_SHIFT_CTRL, (1 << 15) | (1 << 13) | 16, 2, cyc)
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_PLSE_CFG,
            pack_plse_cfg(tx_fsm_en=True, stuff_n=stuff_n, stuff_pol=stuff_pol, init_state=spec.init_state),
            2,
            cyc,
        )
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE1_PLSE_CFG,
            pack_plse_cfg(tx_fsm_en=False, stuff_n=stuff_n, stuff_pol=stuff_pol, rx_fsm_en=True, rx_init_st=spec.init_state),
            2,
            cyc,
        )
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PLSE_FILT, (13 << 4), 1, cyc)  # peer_tx_in
        cyc = await _spi_write_reg(
            adapter, golden, RegAddr.CORE0_FAULT_CFG, _pack_fault_cfg(fault_idx, fault_arm_reg, fault_mode), 2, cyc
        )
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, payload, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, 1, cyc)

        for _ in range(360):
            await _step_both(adapter, golden, cyc, ui_in=0x01)
            cyc += 1

        dbg1, cyc = await _spi_read_reg(adapter, golden, RegAddr.C1_DBG_STATUS, 2, cyc)
        sys_st, cyc = await _spi_read_reg(adapter, golden, RegAddr.SYS_STATUS, 2, cyc)
        stuff_err = (dbg1 >> 10) & 1
        any_err = (sys_st >> 15) & 1
        assert stuff_err == expect_err and any_err == expect_err, (
            f"{case_name}: expected stuff_err=any_err={expect_err}, got C1_DBG=0x{dbg1:04X} SYS=0x{sys_st:04X}"
        )


async def run_test_t34a_corrupt_crc_detected_by_peer_rx(adapter: DutAdapter) -> None:
    """Core 0 TX (CRC-16) -> Core 1 RX (CRC-16 dir=1) via peer_tx_in: corrupt_crc flags crc_mismatch=1."""
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # Unrolled TX: 16 payload bits (crc_en=1), then disable crc_en, MOV ~CRC, and shift 16 FCS bits
    tx_lines_clean = [".origin 0", "    PULL  BLOCK", "    SET   PLSE, 0b00011"]
    tx_lines_tag = list(tx_lines_clean)
    for i in range(16):
        tx_lines_clean.append("    OUT   PINS, 1")
        tx_lines_tag.append("    OUT   PINS, 1 @FAULT" if i == 4 else "    OUT   PINS, 1")
    for lst in (tx_lines_clean, tx_lines_tag):
        lst.extend(["    SET   PLSE, 0b00000", "    MOV   OSR, ~CRC"])
        for _ in range(16):
            lst.append("    OUT   PINS, 1")
        lst.extend(["tx_done:", "    JMP   tx_done"])

    p_tx_clean = pasm.assemble("\n".join(tx_lines_clean))
    p_tx_tag = pasm.assemble("\n".join(tx_lines_tag))

    # Core 1 RX receives 16 payload bits (dir=1, crc_en=1), then 16 FCS bits with SET PLSE[4]=1 (invert residue)
    rx_lines = [".origin 0", "    NOP", "    SET   PLSE, 0b00011", "    NOP"]
    for _ in range(16):
        rx_lines.append("    IN    PINS, 1")
    rx_lines.extend(["    SET   PLSE, 0b10010", "    NOP"])
    for _ in range(16):
        rx_lines.append("    IN    PINS, 1")
    rx_lines.extend(["    SET   PLSE, 0b00000", "rx_done:", "    JMP   rx_done"])
    p_rx = pasm.assemble("\n".join(rx_lines))

    p_usb, i_usb, _ = host_align_crc(0x8005, 0xFFFF, 16, reflect=True)

    for case_name, fault_mode, fault_arm_reg, fault_idx, use_tag, expect_mm in [
        ("crc16_clean", 0, False, 0, False, 0),
        ("crc16_corrupt_by_idx3", 3, True, 3, False, 1),
        ("crc16_corrupt_by_tag", 3, False, 0, True, 1),
    ]:
        tx_prog = p_tx_tag if use_tag else p_tx_clean
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, 1, cyc)
        cyc = await _spi_load_program(adapter, golden, tx_prog.to_contiguous_words(), 0, 0, cyc)
        cyc = await _spi_load_program(adapter, golden, p_rx.to_contiguous_words(), 1, 0, cyc)

        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 8, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_DIV_INT, 8, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 8, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.C1_PLSE_BIT_CLKS, 8, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(tx_prog.addr_map) - 1), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, pack_wrap_end(len(p_rx.addr_map) - 1), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 4, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_BASE, (4 << 10) | (6 << 5) | 6, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 16, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_SHIFT_CTRL, (1 << 13) | 16, 2, cyc)

        # tx_fsm_en=0 / rx_fsm_en=0 over synchronous LOOPBACK_01 (in_base=4 sees c0_eff_reg_val[4])
        cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_CTRL, 0x01, 1, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(tx_fsm_en=False), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PLSE_CFG, pack_plse_cfg(tx_fsm_en=False, rx_fsm_en=False), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PLSE_FILT, 0x00, 1, cyc)

        for creg_poly, creg_init, creg_res, creg_ctrl, direction in [
            (RegAddr.CORE0_PLSE_POLY, RegAddr.CORE0_PLSE_INIT, RegAddr.CORE0_CRC_VAL, RegAddr.CORE0_PLSE_CTRL, 0),
            (RegAddr.CORE1_PLSE_POLY, RegAddr.CORE1_PLSE_INIT, RegAddr.CORE1_CRC_VAL, RegAddr.CORE1_PLSE_CTRL, 1),
        ]:
            cyc = await _spi_write_reg(adapter, golden, creg_poly, p_usb, 4, cyc)
            cyc = await _spi_write_reg(adapter, golden, creg_init, i_usb, 4, cyc)
            cyc = await _spi_write_reg(adapter, golden, creg_res, 0, 4, cyc)
            cyc = await _spi_write_reg(
                adapter, golden, creg_ctrl, pack_crc_ctrl(en=False, reflect=True, reset=True, direction=direction), 1, cyc
            )

        cyc = await _spi_write_reg(
            adapter, golden, RegAddr.CORE0_FAULT_CFG, _pack_fault_cfg(fault_idx, fault_arm_reg, fault_mode), 2, cyc
        )
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xA55A, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, 1, cyc)

        for _ in range(340):
            await _step_both(adapter, golden, cyc, ui_in=0x01)
            cyc += 1

        c1_crc, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_CRC_VAL, 4, cyc)
        dbg1, cyc = await _spi_read_reg(adapter, golden, RegAddr.C1_DBG_STATUS, 2, cyc)
        mm = (dbg1 >> 15) & 1
        assert mm == expect_mm, f"{case_name}: expected crc_mismatch={expect_mm}, got C1_DBG=0x{dbg1:04X} (CRC=0x{c1_crc:08X})"
        if expect_mm == 0:
            assert c1_crc == 0, f"{case_name}: expected zero RX residue, got 0x{c1_crc:08X}"


NATIVE_VERILATOR_TESTS = [
    ("test_t34a_generic_pat_match_and_od_purge", run_test_t34a_generic_pat_match_and_od_purge),
    ("test_t34a_invert_1_bit_cfg_tag_and_inj_ctrl", run_test_t34a_invert_1_bit_cfg_tag_and_inj_ctrl),
    ("test_t34a_skip_stuff_detected_by_peer_rx", run_test_t34a_skip_stuff_detected_by_peer_rx),
    ("test_t34a_corrupt_crc_detected_by_peer_rx", run_test_t34a_corrupt_crc_detected_by_peer_rx),
]


if HAS_COCOTB:

    @cocotb.test()
    async def test_t34a_generic_pat_match_and_od_purge(dut) -> None:
        await run_test_t34a_generic_pat_match_and_od_purge(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_t34a_invert_1_bit_cfg_tag_and_inj_ctrl(dut) -> None:
        await run_test_t34a_invert_1_bit_cfg_tag_and_inj_ctrl(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_t34a_skip_stuff_detected_by_peer_rx(dut) -> None:
        await run_test_t34a_skip_stuff_detected_by_peer_rx(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_t34a_corrupt_crc_detected_by_peer_rx(dut) -> None:
        await run_test_t34a_corrupt_crc_detected_by_peer_rx(await start_cocotb_dut(dut))
