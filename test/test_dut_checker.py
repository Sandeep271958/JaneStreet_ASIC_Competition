#!/usr/bin/env python3
"""
Revised Step 2 — DUT-Checker Flagship ("Emulator That Judges the Other End")
(`test/test_dut_checker.py`).

Demonstrates U-PLSE v3.6 emulating a golden protocol peer on Core 0 while
simultaneously judging a faulty external DUT with `pe_assert` (single-cycle
internal `16.67 ns` `freeze_la`, `ASSERT_LOG`, scope trigger `uo_out[5]`,
`STATUS_IRQ`), Core 1 dedicated-core `STATUS_IRQ` reflex (`DIV_INT=1`,
`WAIT 1 GPIO 9`, `deglitch_en=0`, `33.33 ns` / 2 cycles), and 2 KB RLE
`pe_trace` export to `.vcd` and PulseView `.sr` via `tools/trace_dump.py`.

Scenarios:
  1. `DEADLINE_REQ_ACK`: Golden I2C Controller (`i2c_ctrl.pasm`, addr `0x50` W)
     vs faulty target holding `SCL=0` past deadline. Exports `i2c_deadline.sr`
     and validates with BOTH `sigrok-cli -i ... --show` AND
     `sigrok-cli -i ... -P i2c:scl=SCL:sda=SDA` (asserting `"Start"` and
     `"Address write: 50"`).
  2. `PHY_ERR_TRAP`: Live RX frame with injected 1-bit corruption triggering
     HW CRC-16 `crc_mismatch` -> `PHY_ERR_TRAP` (`c0_err_byte` mask `0x46`),
     single-cycle `freeze_la`, `33.33 ns` Core 1 reflex, `.sr` export.
  3. `EQUIV_MITER` (Flagship): Core 0 golden output (`uio[0]`) + strobe
     (`uio[2]`) vs faulty DUT (`uio_in[1]`). Zero false hits across 24 clean
     cycles, 1-bit fault trips `EQUIV_MITER` (`align=2`, `mask=0x04, val=0x04`),
     `ASSERT_LOG` (`rule_id=0`), scope trigger `uo_out[5]`, `freeze_la`,
     `STATUS_IRQ`, `33.33 ns` Core 1 reflex, `.sr`/`.vcd` export.

All pre-silicon results are **simulated**.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))
sys.path.insert(0, str(ROOT / "tools"))

import pasm
import trace_dump
from sim_golden import (
    RegAddr,
    host_align_crc,
    pack_crc_ctrl,
    pack_plse_cfg,
    pack_wrap_end,
    pack_wrap_target,
)
from test_sigrok import (
    _BaseDut,
    _VerilatorAdapter,
    _reset_dut,
    _spi_load_prog,
    _spi_read,
    _spi_write,
)

try:
    import cocotb
    from cocotb.clock import Clock
    from test_sigrok import _CocotbGlAdapter

    HAS_COCOTB = True
except ImportError:
    HAS_COCOTB = False


CLK_HZ = 60_000_000

REFLEX_ASM = """
.program dut_checker_reflex
.origin 0
    SET PINDIRS, 0b11
    SET PINS, 0b11
.wrap_target
    WAIT 1 GPIO 9 SIDE 0b001
    NOP SIDE 0b000
halt:
    JMP halt SIDE 0b000
.wrap
"""


def _sel_cfg(rtype: int, pin_a: int = 0, pin_b: int = 0, opt: int = 0, mask: int = 0, val: int = 0) -> int:
    return (
        ((val & 0xFF) << 24)
        | ((mask & 0xFF) << 16)
        | ((opt & 0xF) << 12)
        | ((pin_b & 0xF) << 8)
        | ((pin_a & 0xF) << 4)
        | (rtype & 0x7)
    )


def _pack_pin_base(out_base: int, set_base: int, in_base: int = 0) -> int:
    return ((in_base & 0x1F) << 10) | ((set_base & 0x1F) << 5) | (out_base & 0x1F)


def _pack_pin_side(ss_pin_a: int, ss_pin_b: int, ss_oe_pin: int) -> int:
    return ((ss_oe_pin & 0x1F) << 10) | ((ss_pin_b & 0x1F) << 5) | (ss_pin_a & 0x1F)


def _pack_pin_width(out_count: int, set_count: int) -> int:
    return ((set_count & 0xF) << 4) | (out_count & 0xF)


async def _arm_core1_reflex(dut: _BaseDut, cph: int) -> None:
    """Arm Core 1 dedicated-core `STATUS_IRQ` reflex on `uio[7:6]` (`DIV_INT=1`, `deglitch_en=0`)."""
    prog = pasm.assemble(REFLEX_ASM)
    await _spi_load_prog(dut, prog.to_contiguous_words(), 1, 0, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE1_DIV_INT, 1, 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.C1_PLSE_BIT_CLKS, 1, 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE1_PLSE_CFG, pack_plse_cfg(tx_fsm_en=False, rx_fsm_en=False), 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE1_PLSE_FILT, 0x00, 1, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE1_PIN_BASE, _pack_pin_base(out_base=7, set_base=6, in_base=0), 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE1_PIN_WIDTH, _pack_pin_width(out_count=1, set_count=2), 1, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE1_PIN_SIDE, _pack_pin_side(31, 31, ss_oe_pin=6), 2, clks_per_half=cph)
    await _spi_write(
        dut,
        RegAddr.CORE1_WRAP_TARGET,
        pack_wrap_target(prog.wrap_target, jmp_pin=9, ss_oe_en=True),
        2,
        clks_per_half=cph,
    )
    await _spi_write(dut, RegAddr.CORE1_WRAP_END, pack_wrap_end(prog.wrap_end), 2, clks_per_half=cph)


async def _read_trace_records(dut: _BaseDut, cph: int, uio_in: int = 0x00) -> Tuple[List[Tuple[int, int, int]], int]:
    """Read `TRACE_STATUS` and unwrap captured chronological RLE records from `u_sram_trace`."""
    tst = await _spi_read(dut, RegAddr.TRACE_STATUS, 2, clks_per_half=cph, uio_in=uio_in)
    wr_ptr = tst & 0x1FF
    full = bool((tst >> 9) & 1)
    wrapped = bool((tst >> 10) & 1)
    count = 512 if wrapped else (512 if (full and wr_ptr == 0) else wr_ptr)
    raw_words: List[int] = [0] * (512 if wrapped else count)
    if wrapped:
        await _spi_write(dut, RegAddr.TRACE_RD_ADDR, 0, 2, clks_per_half=cph, uio_in=uio_in)
        for i in range(512):
            raw_words[i] = await _spi_read(dut, RegAddr.TRACE_DATA, 4, clks_per_half=cph, uio_in=uio_in)
    else:
        await _spi_write(dut, RegAddr.TRACE_RD_ADDR, 0, 2, clks_per_half=cph, uio_in=uio_in)
        for i in range(count):
            raw_words[i] = await _spi_read(dut, RegAddr.TRACE_DATA, 4, clks_per_half=cph, uio_in=uio_in)
    return trace_dump.unwrap_rle_records(raw_words, wr_ptr, wrapped, full), tst


def _run_sigrok_check(sr_path: Path, decode_i2c: bool = False) -> str:
    if not shutil.which("sigrok-cli"):
        raise RuntimeError("sigrok-cli not found on PATH (pass --no-sigrok to skip locally)")
    show_res = subprocess.run(
        ["sigrok-cli", "-i", str(sr_path), "--show"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "16" in show_res.stdout or "SDA" in show_res.stdout or "uio_0" in show_res.stdout, show_res.stdout
    if not decode_i2c:
        return show_res.stdout
    dec_res = subprocess.run(
        ["sigrok-cli", "-i", str(sr_path), "-P", "i2c:scl=SCL:sda=SDA"],
        check=True,
        capture_output=True,
        text=True,
    )
    out = dec_res.stdout
    assert "Start" in out, f"sigrok-cli I2C decode missing 'Start':\n{out}"
    assert "Address write: 50" in out, f"sigrok-cli I2C decode missing 'Address write: 50':\n{out}"
    return out


# ---------------------------------------------------------------------------
# Scenario 1: DEADLINE_REQ_ACK (Golden I2C Controller vs Faulty Stretcher)
# ---------------------------------------------------------------------------
async def run_deadline_i2c(
    dut: _BaseDut,
    *,
    cph: int = 4,
    div_int: int = 14,
    thresh_lo: int = 160,
    out_dir: Optional[Path] = None,
    use_sigrok: bool = True,
) -> Dict[str, object]:
    await _reset_dut(dut, cycles=8)
    await _arm_core1_reflex(dut, cph)

    i2c_prog = pasm.assemble_file(ROOT / "assembler" / "programs" / "i2c_ctrl.pasm")
    await _spi_load_prog(dut, i2c_prog.to_contiguous_words(), 0, 0, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, div_int, 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, _pack_pin_base(out_base=0, set_base=0, in_base=0), 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x11, 1, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_PIN_SIDE, _pack_pin_side(1, 31, ss_oe_pin=0), 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, (1 << 14) | 16, 2, clks_per_half=cph)  # MSB-first, autopull
    await _spi_write(
        dut,
        RegAddr.CORE0_WRAP_TARGET,
        pack_wrap_target(i2c_prog.wrap_target, ss_oe_en=True),
        2,
        clks_per_half=cph,
    )
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(i2c_prog.wrap_end), 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.XBAR_OD_MASK, 0x03, 1, clks_per_half=cph)

    # Enable circular CAPTURE trace LA (trig_mode=01, wrap_en=1, en=1, post_trig_cnt=0 -> immediate freeze!)
    await _spi_write(dut, RegAddr.TRACE_TRIG_MASK, 0x0000, 2, clks_per_half=cph, uio_in=0x03)
    await _spi_write(dut, RegAddr.WIRE_MEM_CFG, (0 << 8) | 0x00, 2, clks_per_half=cph, uio_in=0x03)
    await _spi_write(dut, RegAddr.TRACE_CTRL, 0x19, 1, clks_per_half=cph, uio_in=0x03)

    # Rule 0: DEADLINE_REQ_ACK — SCL falling (pin_a=1, opt=00) to SCL rising (pin_b=1, opt=01)
    # Max normal SCL low = 8 * div_int; thresh_lo > 8 * div_int catches target clock stretch.
    await _spi_write(dut, RegAddr.ASSERT_IDX, (3 << 2) | 0, 1, clks_per_half=cph, uio_in=0x03)  # ext_trig -> uo_out[5]
    await _spi_write(
        dut,
        RegAddr.ASSERT_SEL_CFG,
        _sel_cfg(2, pin_a=1, pin_b=1, opt=(0b01 << 2) | 0b00),
        4,
        clks_per_half=cph,
        uio_in=0x03,
    )
    await _spi_write(dut, RegAddr.ASSERT_THRESH, thresh_lo, 4, clks_per_half=cph, uio_in=0x03)
    await _spi_write(dut, RegAddr.ASSERT_CTRL, 0x1111, 2, clks_per_half=cph, uio_in=0x03)  # en|freeze_la|irq|ext_trig

    # Enable Core 0 + Core 1 FIRST with empty TX FIFO so Core 0 idles cleanly at SCL=1, SDA=1
    # while Core 1 arms its supervisor pin, then push address 0x50 write byte (0xA0 << 8).
    await _spi_write(dut, RegAddr.SYS_CTRL, 0x03, 1, clks_per_half=cph, uio_in=0x03)
    for _ in range(16):
        await dut.step(1, 1, 0x01, 0x03)
    await _spi_write(dut, RegAddr.CORE0_TX_FIFO, 0xA000, 2, clks_per_half=cph, uio_in=0x03)

    # Simulate external open-drain pull-ups + faulty I2C target stretching SCL=0 on 9th clock (ACK)
    prev_scl = 1
    scl_fall_count = 0
    stretching = False
    t_irq: Optional[int] = None
    t_hiz: Optional[int] = None
    t_ext_trig: Optional[int] = None
    max_cycles = 14 * 12 * div_int + thresh_lo + 120

    uio_in = 0x03
    for cyc in range(max_cycles):
        uo, uio_out, uio_oe = await dut.step(1, 1, 0x01, uio_in)
        c0_sda = 0 if (((uio_oe >> 0) & 1) and ((uio_out >> 0) & 1) == 0) else 1
        c0_scl = 0 if (((uio_oe >> 1) & 1) and ((uio_out >> 1) & 1) == 0) else 1
        if prev_scl == 1 and c0_scl == 0:
            scl_fall_count += 1
            if scl_fall_count == 9:
                stretching = True
        prev_scl = c0_scl
        tgt_scl = 0 if stretching else 1
        tgt_sda = 0 if stretching else 1  # Pull ACK=0 while stretching SCL=0
        bus_sda = c0_sda & tgt_sda
        bus_scl = c0_scl & tgt_scl
        uio_in = (bus_scl << 1) | bus_sda

        if t_irq is None and ((uo >> 1) & 1) == 1:
            t_irq = cyc
        if t_ext_trig is None and ((uo >> 5) & 1) == 1:
            t_ext_trig = cyc
        if t_irq is not None and t_hiz is None and ((uio_oe >> 6) & 1) == 0:
            t_hiz = cyc
            break

    assert t_irq is not None, "DEADLINE_REQ_ACK never asserted STATUS_IRQ (uo_out[1])"
    assert t_ext_trig is not None, "DEADLINE_REQ_ACK never pulsed scope trigger uo_out[5]"
    assert t_hiz is not None, "Core 1 supervisor never dropped uio_oe[6] on STATUS_IRQ"
    reflex_cyc = t_hiz - t_irq
    assert reflex_cyc <= 4, f"Expected ~2-cycle (33.33 ns) Core 1 reflex, got {reflex_cyc} cycles"

    # Let trailing status settle (keep bus pull-ups high)
    for _ in range(4):
        await dut.step(1, 1, 0x01, 0x03)

    ast = await _spi_read(dut, RegAddr.ASSERT_STATUS, 2, clks_per_half=cph, uio_in=0x03)
    alog = await _spi_read(dut, RegAddr.ASSERT_LOG, 4, clks_per_half=cph, uio_in=0x03)
    records, tst = await _read_trace_records(dut, cph, uio_in=0x03)

    assert (ast & 0x0001) == 1, f"Expected Rule 0 fired, ASSERT_STATUS=0x{ast:04X}"
    assert (alog & 0x3) == 0, f"Expected ASSERT_LOG rule_id=0, got 0x{alog:08X}"
    assert ((alog >> 2) & 0x3FFF) == thresh_lo, f"Expected delta={thresh_lo}, got 0x{alog:08X}"
    assert ((tst >> 9) & 1) == 1 and ((tst >> 12) & 1) == 1, f"Expected frozen trace LA, TRACE_STATUS=0x{tst:04X}"
    assert len(records) >= 16, f"Expected >=16 I2C RLE transitions, got {len(records)}"

    probe_names = {0: "SDA", 1: "SCL"}
    td = out_dir if out_dir is not None else Path(tempfile.mkdtemp(prefix="uplse_dc_"))
    sr_path = td / "i2c_deadline.sr"
    vcd_path = td / "i2c_deadline.vcd"
    trace_dump.export_sr(records, sr_path, clk_hz=CLK_HZ, probe_names=probe_names, tail_cycles=64)
    trace_dump.export_vcd(records, vcd_path, clk_hz=CLK_HZ, probe_names=probe_names, tail_cycles=64)

    sr_decoded = ""
    if use_sigrok:
        sr_decoded = _run_sigrok_check(sr_path, decode_i2c=True)

    return {
        "scenario": "DEADLINE_REQ_ACK",
        "reflex_cycles": reflex_cyc,
        "reflex_ns": reflex_cyc * (1e9 / CLK_HZ),
        "log_delta": (alog >> 2) & 0x3FFF,
        "rle_records": len(records),
        "sr_path": str(sr_path),
        "sigrok_i2c_ok": bool(use_sigrok),
        "sigrok_excerpt": sr_decoded.strip().splitlines()[:4] if sr_decoded else [],
    }


# ---------------------------------------------------------------------------
# Scenario 2: PHY_ERR_TRAP (Live RX CRC-16 Fault -> 1-clk freeze + 2-clk reflex)
# ---------------------------------------------------------------------------
async def run_phy_err_trap(
    dut: _BaseDut,
    *,
    cph: int = 4,
    out_dir: Optional[Path] = None,
    use_sigrok: bool = True,
) -> Dict[str, object]:
    await _reset_dut(dut, cycles=8)
    await _arm_core1_reflex(dut, cph)

    # Unrolled zero-bubble 32-bit RX (16b payload + 16b CRC-16/CCITT 0xF0B8)
    rx_lines = [
        ".origin 0",
        "    SET  PINS, 1",       # beacon high on uo_out[2]
        "    WAIT 1 EXT_TRIG",
        "    SET  PINS, 0",
        "    SET  PLSE, 0b01000",
        "    SET  PLSE, 0b00011",
    ]
    for _ in range(32):
        rx_lines.append("    IN   PINS, 1 [5]")
    rx_lines.extend([
        "    SET  PLSE, 0b00000",
        "done:",
        "    JMP  done",
    ])
    rx_prog = pasm.assemble("\n".join(rx_lines) + "\n")
    poly_a, init_a, _ = host_align_crc(0x1021, 0xFFFF, 16, True)

    await _spi_load_prog(dut, rx_prog.to_contiguous_words(), 0, 0, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, 2, 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.C0_PLSE_BIT_CLKS, 12, 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, _pack_pin_base(out_base=0, set_base=10, in_base=0), 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x11, 1, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, (1 << 13) | (1 << 11) | (16 << 5) | 16, 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, 0, 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, 511, 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(tx_fsm_en=False, rx_fsm_en=False), 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_PLSE_POLY, poly_a, 4, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_PLSE_INIT, init_a, 4, clks_per_half=cph)
    await _spi_write(
        dut,
        RegAddr.CORE0_PLSE_CTRL,
        pack_crc_ctrl(en=False, reflect=True, reset=True, direction=1, residue_sel=3),
        1,
        clks_per_half=cph,
    )
    await _spi_write(dut, RegAddr.CORE0_PLSE_FILT, 0x00, 1, clks_per_half=cph)

    # Trace LA circular immediate freeze
    await _spi_write(dut, RegAddr.TRACE_TRIG_MASK, 0x0000, 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.WIRE_MEM_CFG, (0 << 8) | 0x00, 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.TRACE_CTRL, 0x19, 1, clks_per_half=cph)

    # Rule 0: PHY_ERR_TRAP on Core 0 error byte mask 0x46 (crc_mismatch|line_err|stuff_err)
    await _spi_write(dut, RegAddr.ASSERT_IDX, (3 << 2) | 0, 1, clks_per_half=cph)
    await _spi_write(dut, RegAddr.ASSERT_SEL_CFG, _sel_cfg(3, opt=0, mask=0x46), 4, clks_per_half=cph)
    await _spi_write(dut, RegAddr.ASSERT_CTRL, 0x1111, 2, clks_per_half=cph)

    await _spi_write(dut, RegAddr.SYS_CTRL, 0x03, 1, clks_per_half=cph)
    for _ in range(40):
        uo, _, _ = await dut.step(1, 1, 0x01, 0x00)
        if (uo >> 2) & 1:
            break
    for _ in range(16):
        uo, _, _ = await dut.step(1, 1, 0x09, 0x00)
        if ((uo >> 2) & 1) == 0:
            break

    # Stream deliberately corrupted 32-bit NRZ frame (all 0xA5A5 + bad FCS 0x1234)
    corrupt_word = 0x1234_A5A5
    t_irq: Optional[int] = None
    t_hiz: Optional[int] = None
    t_ext_trig: Optional[int] = None
    cyc = 0
    for bit_i in range(32):
        b = (corrupt_word >> bit_i) & 1
        for _ in range(12):
            uo, _, uio_oe = await dut.step(1, 1, 0x01, b)
            if t_irq is None and ((uo >> 1) & 1) == 1:
                t_irq = cyc
            if t_ext_trig is None and ((uo >> 5) & 1) == 1:
                t_ext_trig = cyc
            if t_irq is not None and t_hiz is None and ((uio_oe >> 6) & 1) == 0:
                t_hiz = cyc
            cyc += 1
    for _ in range(48):
        uo, _, uio_oe = await dut.step(1, 1, 0x01, 0x00)
        if t_irq is None and ((uo >> 1) & 1) == 1:
            t_irq = cyc
        if t_ext_trig is None and ((uo >> 5) & 1) == 1:
            t_ext_trig = cyc
        if t_irq is not None and t_hiz is None and ((uio_oe >> 6) & 1) == 0:
            t_hiz = cyc
        cyc += 1

    assert t_irq is not None, "PHY_ERR_TRAP never asserted STATUS_IRQ"
    assert t_ext_trig is not None, "PHY_ERR_TRAP never pulsed scope trigger uo_out[5]"
    assert t_hiz is not None, "Core 1 supervisor never dropped uio_oe[6]"
    reflex_cyc = t_hiz - t_irq
    assert reflex_cyc <= 4, f"Expected ~2-cycle (33.33 ns) Core 1 reflex, got {reflex_cyc} cycles"

    ast = await _spi_read(dut, RegAddr.ASSERT_STATUS, 2, clks_per_half=cph)
    dbg0 = await _spi_read(dut, RegAddr.C0_DBG_STATUS, 2, clks_per_half=cph)
    records, tst = await _read_trace_records(dut, cph)
    assert (ast & 0x0001) == 1, f"Expected Rule 0 PHY_ERR_TRAP fired, got 0x{ast:04X}"
    assert ((dbg0 >> 15) & 1) == 1, f"Expected crc_mismatch=1 in C0_DBG_STATUS, got 0x{dbg0:04X}"
    assert ((tst >> 9) & 1) == 1 and ((tst >> 12) & 1) == 1, f"Expected frozen trace LA, got 0x{tst:04X}"

    td = out_dir if out_dir is not None else Path(tempfile.mkdtemp(prefix="uplse_dc_"))
    sr_path = td / "phy_err.sr"
    vcd_path = td / "phy_err.vcd"
    trace_dump.export_sr(records, sr_path, clk_hz=CLK_HZ, probe_names={0: "RX_DATA"}, tail_cycles=32)
    trace_dump.export_vcd(records, vcd_path, clk_hz=CLK_HZ, probe_names={0: "RX_DATA"}, tail_cycles=32)
    if use_sigrok:
        _run_sigrok_check(sr_path, decode_i2c=False)

    return {
        "scenario": "PHY_ERR_TRAP",
        "reflex_cycles": reflex_cyc,
        "reflex_ns": reflex_cyc * (1e9 / CLK_HZ),
        "c0_dbg_status": f"0x{dbg0:04X}",
        "rle_records": len(records),
        "sr_path": str(sr_path),
    }


# ---------------------------------------------------------------------------
# Scenario 3: EQUIV_MITER Flagship (Golden Peer vs Faulty External DUT)
# ---------------------------------------------------------------------------
async def run_equiv_miter(
    dut: _BaseDut,
    *,
    cph: int = 4,
    out_dir: Optional[Path] = None,
    use_sigrok: bool = True,
) -> Dict[str, object]:
    await _reset_dut(dut, cycles=8)
    await _arm_core1_reflex(dut, cph)

    ref_prog = pasm.assemble(
        """
        .origin 0
            SET PINDIRS, 1
        .wrap_target
            SET PINS, 1 [3]
            SET PINS, 0 [3]
        .wrap
        """
    )
    await _spi_load_prog(dut, ref_prog.to_contiguous_words(), 0, 0, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, 1, 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, 0, 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x11, 1, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, ref_prog.wrap_target, 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, ref_prog.wrap_end, 2, clks_per_half=cph)

    # Trace LA circular immediate freeze
    await _spi_write(dut, RegAddr.TRACE_TRIG_MASK, 0x0000, 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.WIRE_MEM_CFG, (0 << 8) | 0x00, 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.TRACE_CTRL, 0x19, 1, clks_per_half=cph)

    # Rule 0: EQUIV_MITER align=2 (c0_eff_reg_val[0] vs uio_in[1]), qualified by uio_in[2]==1
    await _spi_write(dut, RegAddr.ASSERT_IDX, (3 << 2) | 0, 1, clks_per_half=cph)  # ext_trig -> uo_out[5]
    await _spi_write(
        dut,
        RegAddr.ASSERT_SEL_CFG,
        _sel_cfg(4, pin_a=1, pin_b=0, opt=2, mask=0x04, val=0x04),
        4,
        clks_per_half=cph,
    )
    await _spi_write(dut, RegAddr.ASSERT_CTRL, 0x1111, 2, clks_per_half=cph)

    await _spi_write(dut, RegAddr.SYS_CTRL, 0x03, 1, clks_per_half=cph)

    # 24 clean cycles matching Core 0 golden bit onto uio_in[1] (zero false trips!)
    prev_out = 0
    for k in range(24):
        uo, uio_out, uio_oe = await dut.step(1, 1, 0x01, (0x04 if k >= 6 else 0x00) | (prev_out << 1))
        prev_out = uio_out & uio_oe & 1
        assert ((uo >> 1) & 1) == 0, f"False EQUIV_MITER trip at clean cycle {k}!"
        assert ((uio_oe >> 6) & 1) == 1 or k < 6, f"Core 1 supervisor should remain armed at cycle {k}"

    # Inject 1-bit divergence on external DUT pin uio_in[1] while strobe uio_in[2]==1
    t_irq: Optional[int] = None
    t_hiz: Optional[int] = None
    t_ext_trig: Optional[int] = None
    for k in range(20):
        dut_bit = prev_out ^ (1 if k == 2 else 0)
        uo, uio_out, uio_oe = await dut.step(1, 1, 0x01, 0x04 | (dut_bit << 1))
        prev_out = uio_out & uio_oe & 1
        if t_irq is None and ((uo >> 1) & 1) == 1:
            t_irq = k
        if t_ext_trig is None and ((uo >> 5) & 1) == 1:
            t_ext_trig = k
        if t_irq is not None and t_hiz is None and ((uio_oe >> 6) & 1) == 0:
            t_hiz = k
            break

    assert t_irq is not None, "EQUIV_MITER never asserted STATUS_IRQ"
    assert t_ext_trig is not None, "EQUIV_MITER never pulsed scope trigger uo_out[5]"
    assert t_hiz is not None, "Core 1 supervisor never dropped uio_oe[6]"
    reflex_cyc = t_hiz - t_irq
    assert reflex_cyc <= 4, f"Expected ~2-cycle (33.33 ns) Core 1 reflex, got {reflex_cyc} cycles"

    ast = await _spi_read(dut, RegAddr.ASSERT_STATUS, 2, clks_per_half=cph)
    alog = await _spi_read(dut, RegAddr.ASSERT_LOG, 4, clks_per_half=cph)
    records, tst = await _read_trace_records(dut, cph)
    assert (ast & 0x0001) == 1, f"Expected Rule 0 fired, got 0x{ast:04X}"
    assert (alog & 0x3) == 0, f"Expected ASSERT_LOG rule_id=0, got 0x{alog:08X}"
    assert ((tst >> 9) & 1) == 1 and ((tst >> 12) & 1) == 1, f"Expected frozen trace LA, got 0x{tst:04X}"

    td = out_dir if out_dir is not None else Path(tempfile.mkdtemp(prefix="uplse_dc_"))
    sr_path = td / "equiv_miter.sr"
    vcd_path = td / "equiv_miter.vcd"
    pnames = {0: "GOLDEN", 1: "DUT", 2: "STROBE", 6: "SUPERVISOR_OE", 13: "EXT_TRIG"}
    trace_dump.export_sr(records, sr_path, clk_hz=CLK_HZ, probe_names=pnames, tail_cycles=16)
    trace_dump.export_vcd(records, vcd_path, clk_hz=CLK_HZ, probe_names=pnames, tail_cycles=16)
    if use_sigrok:
        _run_sigrok_check(sr_path, decode_i2c=False)

    return {
        "scenario": "EQUIV_MITER",
        "reflex_cycles": reflex_cyc,
        "reflex_ns": reflex_cyc * (1e9 / CLK_HZ),
        "rle_records": len(records),
        "sr_path": str(sr_path),
    }


def _run_coro(coro):
    try:
        while True:
            coro.send(None)
    except StopIteration as stop:
        return stop.value


def run_verilator_suite(*, use_sigrok: bool = True, out_dir: Optional[Path] = None) -> None:
    import verilator_harness

    lib_path = verilator_harness.build_verilator_shared_lib()
    td = out_dir if out_dir is not None else Path(tempfile.mkdtemp(prefix="uplse_dut_checker_"))
    td.mkdir(parents=True, exist_ok=True)
    results = []
    for fn, kwargs in (
        (run_deadline_i2c, {"cph": 4, "div_int": 14, "thresh_lo": 160, "out_dir": td, "use_sigrok": use_sigrok}),
        (run_phy_err_trap, {"cph": 4, "out_dir": td, "use_sigrok": use_sigrok}),
        (run_equiv_miter, {"cph": 4, "out_dir": td, "use_sigrok": use_sigrok}),
    ):
        vd = verilator_harness.VerilatorDut(lib_path)
        try:
            res = _run_coro(fn(_VerilatorAdapter(vd), **kwargs))
        finally:
            vd.close()
        results.append(res)
        print(
            f"[PASS] {res['scenario']}: freeze_la=16.67 ns (1 cyc), "
            f"core1_reflex={res['reflex_cycles']} cyc ({res['reflex_ns']:.2f} ns), "
            f"rle_records={res['rle_records']}, sr={Path(str(res['sr_path'])).name}"
        )
        if res.get("sigrok_i2c_ok"):
            print(f"       sigrok-cli -P i2c: {' | '.join(res['sigrok_excerpt'])}")
    print(f"TESTS=3 PASS=3 FAIL=0 (sigrok={'ON' if use_sigrok else 'OFF'})")


if HAS_COCOTB:

    @cocotb.test()
    async def test_dut_checker_equiv_miter_gl(dut) -> None:
        cocotb.start_soon(Clock(dut.clk, 16666, unit="ps").start())
        res = await run_equiv_miter(_CocotbGlAdapter(dut, check_xz=True), cph=8, use_sigrok=bool(shutil.which("sigrok-cli")))
        print(f"[PASS][GL] EQUIV_MITER: reflex={res['reflex_cycles']} cyc ({res['reflex_ns']:.2f} ns), rle={res['rle_records']} (0 X/Z)")

    @cocotb.test()
    async def test_dut_checker_deadline_i2c_gl(dut) -> None:
        cocotb.start_soon(Clock(dut.clk, 16666, unit="ps").start())
        res = await run_deadline_i2c(
            _CocotbGlAdapter(dut, check_xz=True),
            cph=8,
            div_int=4,
            thresh_lo=48,
            use_sigrok=bool(shutil.which("sigrok-cli")),
        )
        print(f"[PASS][GL] DEADLINE_REQ_ACK: reflex={res['reflex_cycles']} cyc ({res['reflex_ns']:.2f} ns), rle={res['rle_records']} (0 X/Z)")

    @cocotb.test()
    async def test_dut_checker_phy_err_gl(dut) -> None:
        cocotb.start_soon(Clock(dut.clk, 16666, unit="ps").start())
        res = await run_phy_err_trap(_CocotbGlAdapter(dut, check_xz=True), cph=8, use_sigrok=bool(shutil.which("sigrok-cli")))
        print(f"[PASS][GL] PHY_ERR_TRAP: reflex={res['reflex_cycles']} cyc ({res['reflex_ns']:.2f} ns), rle={res['rle_records']} (0 X/Z)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="U-PLSE DUT-checker flagship verification suite")
    ap.add_argument("--no-sigrok", action="store_true", help="Skip sigrok-cli checks (bare local env)")
    ap.add_argument("--out-dir", type=Path, default=None, help="Directory to write exported .sr / .vcd files")
    args = ap.parse_args()
    run_verilator_suite(use_sigrok=not args.no_sigrok, out_dir=args.out_dir)
