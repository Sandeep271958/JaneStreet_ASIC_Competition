#!/usr/bin/env python3
"""
Gate 2 Audit Closure Gate-Level & Internal-Reflex Verification (`test_gate2_gl_audit.py`).

Tests executed on the frozen Attempt #17 (`7ce2d3f`) 4-state Icarus Verilog GL netlist
in CI (`GATES=yes SIM=icarus MODULE=test_gate2_gl_audit`), with `test_firmware_reflex_gl`
also runnable locally on Verilator (`verilator_harness.py --module test_gate2_gl_audit`):

  1. `test_xscrub_gl` (F-07 + F-03):
     - Subtest A: Release `rst_n` with nothing programmed and assert `uo_out`, `uio_out`,
       and `uio_oe` contain ZERO `X`/`Z` for 1,000 cycles (`uio_oe == 8'h00`).
     - Subtest B: Repeat for 1,000 cycles with deterministic `ena` toggling (bursts,
       single-cycle glitches, and pseudo-random toggles) + external input activity.
     - Subtest C (F-03 empirical probe): Enable Core 1 (`SYS_CTRL = 0x02`) directly onto
       unprogrammed X-filled `u_sram_imem1`, log exact 4-state `uo_out`/`uio_out`/`uio_oe`
       and `C1_DBG_STATUS`/`SYS_STATUS` readbacks over 40 cycles, then assert clean
       recovery (`ZERO X/Z`, `uio_oe == 8'h00`) after `rst_n` reset.

  2. `test_firmware_reflex_gl` (Zero-pad-round-trip internal `STATUS_IRQ` on `ext_bus[9]`):
     - `pe_assert` Rule 0 (`FORBID_STATE` on `uio_in[0] == 1`, `irq_on_hit = 1`) raises
       internal registered `STATUS_IRQ` (`uo_out[1]` == `ext_bus[9]`) with ZERO external
       loopback pad wire.
     - Subtest A (`JMP PIN` with `WRAP_TARGET[13:9] = 9`): aborts via `SET PINDIRS, 0b10`
       (`uio_oe[2]` -> 0) + `INJ_CTRL FLIP_NEXT_BIT` + `OUT PINS, 1` (`uio_out[3]` flips
       1 -> 0) + `SET PINDIRS, 0`. Logs exact `T_irq - T_stim`, `T_hiz - T_irq`, `T_flip - T_irq`.
     - Subtest B (`WAIT 1 GPIO 9`): same abort sequence, logs exact measured cycle latencies.
     - Subtest C (`WAIT 1 GPIO 9 SIDE 0b000`, `ss_oe_en = 1`): measures fast single-opcode
       `SS_OE` Hi-Z abort latency `T_hiz - T_irq`.
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))

import pasm
from sim_golden import (
    ProtocolEmulatorGolden,
    RegAddr,
    pack_plse_cfg,
    pack_wrap_end,
    pack_wrap_target,
)
from test_core import (
    DutAdapter,
    HAS_COCOTB,
    _reset_both,
    _spi_load_program,
    _spi_read_reg,
    _spi_write_reg,
    _step_both,
)

if HAS_COCOTB:
    import cocotb
    from cocotb.triggers import FallingEdge, RisingEdge
    from test_core import start_cocotb_dut


def _sel_cfg(rtype: int, pin_a: int = 0, pin_b: int = 0, opt: int = 0, mask: int = 0, val: int = 0) -> int:
    return (
        ((val & 0xFF) << 24)
        | ((mask & 0xFF) << 16)
        | ((opt & 0xF) << 12)
        | ((pin_b & 0xF) << 8)
        | ((pin_a & 0xF) << 4)
        | (rtype & 0x7)
    )


def _has_xz(sig_str: str) -> bool:
    return any(c in "xXzZ" for c in sig_str)


def _sig_bin(sig) -> str:
    return str(sig.value)


def _assert_zero_xz(dut, cyc: int, label: str, expect_oe_zero: bool = True) -> tuple[str, str, str]:
    uo = _sig_bin(dut.uo_out)
    uio_out = _sig_bin(dut.uio_out)
    uio_oe = _sig_bin(dut.uio_oe)
    assert not _has_xz(uo), f"[{label} cyc={cyc}] uo_out contains X/Z: {uo}"
    assert not _has_xz(uio_out), f"[{label} cyc={cyc}] uio_out contains X/Z: {uio_out}"
    assert not _has_xz(uio_oe), f"[{label} cyc={cyc}] uio_oe contains X/Z: {uio_oe}"
    if expect_oe_zero:
        assert int(uio_oe, 2) == 0, f"[{label} cyc={cyc}] expected uio_oe==0x00, got 0x{int(uio_oe, 2):02X} ({uio_oe})"
    return uo, uio_out, uio_oe


async def _gl_step_raw(dut, rst_n: int, ena: int, ui_in: int, uio_in: int) -> None:
    dut.rst_n.value = rst_n & 1
    dut.ena.value = ena & 1
    dut.ui_in.value = ui_in & 0xFF
    dut.uio_in.value = uio_in & 0xFF
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)


async def _gl_spi_xfer_raw(dut, tx_bytes: list[int], half_clks: int = 8) -> list[str]:
    """4-state-safe Host SPI Mode 0 transaction returning per-byte MSB-first bit strings."""
    rx_bytes: list[str] = []
    # CS_N=1 idle
    for _ in range(4):
        await _gl_step_raw(dut, 1, 1, 0x01, 0x00)
    # CS_N=0 setup
    for _ in range(half_clks):
        await _gl_step_raw(dut, 1, 1, 0x00, 0x00)
    for b in tx_bytes:
        bits = ""
        for i in range(7, -1, -1):
            mosi = (b >> i) & 1
            ui_lo = mosi << 2  # CS_N=0, SCLK=0, MOSI=mosi
            ui_hi = (1 << 1) | (mosi << 2)
            for _ in range(half_clks):
                await _gl_step_raw(dut, 1, 1, ui_lo, 0x00)
            miso_ch = _sig_bin(dut.uo_out)[7]  # bit[0] is rightmost char
            bits += miso_ch
            for _ in range(half_clks):
                await _gl_step_raw(dut, 1, 1, ui_hi, 0x00)
        rx_bytes.append(bits)
    # CS_N=0 hold then CS_N=1 release
    for _ in range(half_clks):
        await _gl_step_raw(dut, 1, 1, 0x00, 0x00)
    for _ in range(4):
        await _gl_step_raw(dut, 1, 1, 0x01, 0x00)
    return rx_bytes


async def _gl_spi_write_raw(dut, addr: int, val: int, nbytes: int) -> None:
    hdr = 0x40 | (addr & 0x3F)
    payload = [hdr] + [(val >> (8 * i)) & 0xFF for i in range(nbytes)]
    await _gl_spi_xfer_raw(dut, payload)


async def _gl_spi_read_raw_str(dut, addr: int, nbytes: int) -> str:
    hdr = 0x00 | (addr & 0x3F)
    rx = await _gl_spi_xfer_raw(dut, [hdr] + [0x00] * nbytes)
    # Little-endian byte strings -> MSB-first hex/bin summary
    return "_".join(reversed(rx[1:]))


async def _step_n(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    cyc: int,
    n: int,
    ui_in: int = 0x01,
    uio_in: int = 0x00,
) -> int:
    for _ in range(n):
        await _step_both(adapter, golden, cyc, ui_in=ui_in, uio_in=uio_in)
        cyc += 1
    return cyc


def _pack_pin_base(out_base: int, set_base: int, in_base: int = 0) -> int:
    return ((in_base & 0x1F) << 10) | ((set_base & 0x1F) << 5) | (out_base & 0x1F)


def _pack_pin_side(ss_pin_a: int, ss_pin_b: int, ss_oe_pin: int) -> int:
    return ((ss_oe_pin & 0x1F) << 10) | ((ss_pin_b & 0x1F) << 5) | (ss_pin_a & 0x1F)


def _pack_pin_width(out_count: int, set_count: int) -> int:
    return ((set_count & 0xF) << 4) | (out_count & 0xF)


async def _configure_assert_rule0_forbid_uio0(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    cyc: int,
) -> int:
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_IDX, 0x3C, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_SEL_CFG, _sel_cfg(0, opt=0, mask=0x01, val=0x01), 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_THRESH, 1, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_CTRL, 0x0101, 2, cyc)  # rule0_en | rule0_irq_on_hit
    return cyc


async def _measure_reflex_case(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    cyc: int,
    *,
    label: str,
    asm_src: str,
    ss_oe_en: bool,
    ss_oe_pin: int = 2,
    expect_flip: bool = True,
) -> tuple[int, int, int, int | None]:
    prog = pasm.assemble(asm_src)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)  # c0_sw_rst
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_CTRL, 0x0000, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_STATUS, 0xFF03, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 1, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 1, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(tx_fsm_en=False, rx_fsm_en=False), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_FILT, 0x00, 1, cyc)  # deglitch_en=0, raw ext_bus
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_CTRL, 0x00, 1, cyc)  # NO loopback, NO bypass
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_OD_MASK, 0x00, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, 0x1210, 2, cyc)  # out LSB-first, pull_th=16
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, _pack_pin_base(out_base=3, set_base=2, in_base=0), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_WIDTH, _pack_pin_width(out_count=1, set_count=2), 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_SIDE, _pack_pin_side(31, 31, ss_oe_pin), 2, cyc)
    cyc = await _spi_write_reg(
        adapter,
        golden,
        RegAddr.CORE0_WRAP_TARGET,
        pack_wrap_target(prog.wrap_target, jmp_pin=9, ss_oe_en=ss_oe_en),
        2,
        cyc,
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2, cyc)
    cyc = await _spi_load_program(adapter, golden, prog.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0x0001, 2, cyc)
    cyc = await _configure_assert_rule0_forbid_uio0(adapter, golden, cyc)

    # Enable Core 0 and let it settle into its polling loop driving uio[3:2] = 2'b11
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)
    cyc = await _step_n(adapter, golden, cyc, 24, ui_in=0x01, uio_in=0x00)
    uo_idle, uio_out_idle, uio_oe_idle = adapter.read_outputs()
    assert (uo_idle & 0x02) == 0, f"[{label}] STATUS_IRQ should be 0 before stimulus, uo_out=0x{uo_idle:02X}"
    assert (uio_oe_idle & 0x04) != 0, f"[{label}] expected uio_oe[2]==1 while armed, uio_oe=0x{uio_oe_idle:02X}"
    assert (uio_out_idle & 0x08) != 0, f"[{label}] expected uio_out[3]==1 while armed, uio_out=0x{uio_out_idle:02X}"

    # Drive stimulus uio_in[0] = 1 (NO external connection to uo_out[1] / STATUS_IRQ!)
    t_stim = cyc
    t_irq: int | None = None
    t_hiz: int | None = None
    t_flip: int | None = None
    for _ in range(40):
        uo, uio_out, uio_oe = await _step_both(adapter, golden, cyc, ui_in=0x01, uio_in=0x01)
        if t_irq is None and ((uo >> 1) & 1) == 1:
            t_irq = cyc
        if t_irq is not None and t_hiz is None and ((uio_oe >> 2) & 1) == 0:
            t_hiz = cyc
        if t_irq is not None and expect_flip and t_flip is None and ((uio_out >> 3) & 1) == 0:
            t_flip = cyc
        cyc += 1

    # Drop stimulus and verify core reaches idle Hi-Z cleanly
    cyc = await _step_n(adapter, golden, cyc, 16, ui_in=0x01, uio_in=0x00)
    _, _, uio_oe_end = adapter.read_outputs()
    assert t_irq is not None, f"[{label}] STATUS_IRQ (uo_out[1]) never rose!"
    assert t_hiz is not None, f"[{label}] uio_oe[2] never dropped Hi-Z after internal STATUS_IRQ!"
    if expect_flip:
        assert t_flip is not None, f"[{label}] uio_out[3] never flipped 1->0 from INJ_CTRL FLIP_NEXT_BIT!"
    assert (uio_oe_end & 0x0C) == 0, f"[{label}] expected uio_oe[3:2]==0 after abort, got 0x{uio_oe_end:02X}"

    lat_irq = t_irq - t_stim
    lat_hiz = t_hiz - t_irq
    lat_flip = (t_flip - t_irq) if t_flip is not None else None
    print(
        f"[GATE2_GL_REFLEX] {label}: T_irq-T_stim={lat_irq} cyc, "
        f"T_hiz-T_irq={lat_hiz} cyc ({lat_hiz * 16.667:.2f} ns @ 60 MHz), "
        f"T_flip-T_irq={lat_flip} cyc"
    )
    return cyc, lat_irq, lat_hiz, lat_flip


async def run_test_firmware_reflex_gl(adapter: DutAdapter) -> None:
    """Verify internal registered STATUS_IRQ (ext_bus[9]) firmware reflex with zero pad round-trip."""
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden, cycles=10)

    # Subtest A: JMP PIN (WRAP_TARGET[13:9] = 9) polling in a 1-instruction wrap loop
    asm_jmp = """
    .program reflex_jmp
    .origin 0
        PULL
        SET PINDIRS, 0b11
        SET PINS, 0b11
    .wrap_target
        JMP PIN, abort
    .wrap
    abort:
        SET PINDIRS, 0b10
        INJ_CTRL FLIP_NEXT_BIT, 0
        OUT PINS, 1
        SET PINDIRS, 0b00
    done:
        JMP done
    """
    cyc, _, lat_hiz_jmp, lat_flip_jmp = await _measure_reflex_case(
        adapter, golden, cyc, label="JMP_PIN_ext_bus9", asm_src=asm_jmp, ss_oe_en=False, expect_flip=True
    )
    assert lat_hiz_jmp is not None and lat_hiz_jmp <= 12
    assert lat_flip_jmp is not None and lat_flip_jmp <= 16

    # Subtest B: WAIT 1 GPIO 9 (direct blocking wait on internal ext_bus[9])
    asm_wait = """
    .program reflex_wait
    .origin 0
        PULL
        SET PINDIRS, 0b11
        SET PINS, 0b11
        WAIT 1 GPIO 9
        SET PINDIRS, 0b10
        INJ_CTRL FLIP_NEXT_BIT, 0
        OUT PINS, 1
        SET PINDIRS, 0b00
    done:
        JMP done
    """
    cyc, _, lat_hiz_wait, lat_flip_wait = await _measure_reflex_case(
        adapter, golden, cyc, label="WAIT_1_GPIO_9", asm_src=asm_wait, ss_oe_en=False, expect_flip=True
    )
    assert lat_hiz_wait is not None and lat_hiz_wait <= 12
    assert lat_flip_wait is not None and lat_flip_wait <= 16

    # Subtest C: WAIT 1 GPIO 9 SIDE 0b001 -> INJ_CTRL SIDE 0b000 (ss_oe_en=1, single-cycle OE drop on wake)
    asm_wait_side = """
    .program reflex_wait_side
    .origin 0
        PULL
        SET PINDIRS, 0b11
        SET PINS, 0b11
        WAIT 1 GPIO 9 SIDE 0b001
        INJ_CTRL FLIP_NEXT_BIT, 0 SIDE 0b000
        OUT PINS, 1
        SET PINDIRS, 0b00
    done:
        JMP done
    """
    _, _, lat_hiz_side, lat_flip_side = await _measure_reflex_case(
        adapter,
        golden,
        cyc,
        label="WAIT_1_GPIO_9_SIDE_OE",
        asm_src=asm_wait_side,
        ss_oe_en=True,
        ss_oe_pin=2,
        expect_flip=True,
    )
    assert lat_hiz_side is not None and lat_hiz_side <= 12
    assert lat_flip_side is not None and lat_flip_side <= 16


NATIVE_VERILATOR_TESTS = [
    ("test_firmware_reflex_gl", run_test_firmware_reflex_gl),
]


if HAS_COCOTB:

    @cocotb.test()
    async def test_xscrub_gl(dut) -> None:
        """F-07 zero-X reset/ena scrub (1,000 + 1,000 cycles) & F-03 X-filled SRAM probe."""
        await start_cocotb_dut(dut)
        rng = random.Random(0x20261230)

        # Hold rst_n=0 cleanly (CS_N=1, ena=1)
        for _ in range(10):
            await _gl_step_raw(dut, rst_n=0, ena=1, ui_in=0x01, uio_in=0x00)

        # Subtest A: 1,000 cycles unprogrammed after reset release
        for cyc in range(1000):
            ui_ext = ((rng.randint(0, 0x1F)) << 3) | 0x01  # keep CS_N=1, SCLK=0, MOSI=0
            uio_ext = rng.randint(0, 0xFF)
            await _gl_step_raw(dut, rst_n=1, ena=1, ui_in=ui_ext, uio_in=uio_ext)
            _assert_zero_xz(dut, cyc, "XSCRUB_RST_RELEASE", expect_oe_zero=True)
        print("[GATE2_GL_XSCRUB] Subtest A PASS: 1000/1000 unprogrammed cycles zero X/Z, uio_oe==0x00")

        # Subtest B: 1,000 cycles with ena toggling (blocks + single-cycle glitches + random)
        for cyc in range(1000):
            if cyc < 200:
                ena = 0 if (cyc // 10) % 2 == 0 else 1
            elif cyc < 400:
                ena = cyc % 2
            else:
                ena = rng.randint(0, 1)
            ui_ext = ((rng.randint(0, 0x1F)) << 3) | 0x01
            uio_ext = rng.randint(0, 0xFF)
            await _gl_step_raw(dut, rst_n=1, ena=ena, ui_in=ui_ext, uio_in=uio_ext)
            _assert_zero_xz(dut, cyc, "XSCRUB_ENA_TOGGLE", expect_oe_zero=True)
        print("[GATE2_GL_XSCRUB] Subtest B PASS: 1000/1000 ena-toggle cycles zero X/Z, uio_oe==0x00")

        # Ensure ena=1 before Host SPI probe of F-03 X-filled SRAM
        for _ in range(10):
            await _gl_step_raw(dut, rst_n=1, ena=1, ui_in=0x01, uio_in=0x00)

        # Subtest C (F-03 empirical probe): enable Core 1 on completely unprogrammed X-filled u_sram_imem1
        await _gl_spi_write_raw(dut, RegAddr.SYS_CTRL, 0x02, 1)
        first_xz_cyc = None
        first_xz_snap = None
        xz_count = 0
        for cyc in range(40):
            await _gl_step_raw(dut, rst_n=1, ena=1, ui_in=0x01, uio_in=0x00)
            uo_s = _sig_bin(dut.uo_out)
            uio_out_s = _sig_bin(dut.uio_out)
            uio_oe_s = _sig_bin(dut.uio_oe)
            if _has_xz(uo_s) or _has_xz(uio_out_s) or _has_xz(uio_oe_s):
                xz_count += 1
                if first_xz_cyc is None:
                    first_xz_cyc = cyc
                    first_xz_snap = (uo_s, uio_out_s, uio_oe_s)

        c1_dbg_raw = await _gl_spi_read_raw_str(dut, RegAddr.C1_DBG_STATUS, 2)
        sys_st_raw = await _gl_spi_read_raw_str(dut, RegAddr.SYS_STATUS, 2)
        print(
            f"[GATE2_GL_F03_XSRAM] enabled c1_en=1 on unprogrammed X-filled SRAM (40 cyc): "
            f"xz_cycles={xz_count}/40, first_xz_cyc={first_xz_cyc}, first_xz_snap={first_xz_snap}, "
            f"C1_DBG_STATUS_raw={c1_dbg_raw}, SYS_STATUS_raw={sys_st_raw}"
        )

        # Reset recovery check: rst_n=0 x10 -> release x20 MUST return to zero X/Z & uio_oe==0x00
        for _ in range(10):
            await _gl_step_raw(dut, rst_n=0, ena=1, ui_in=0x01, uio_in=0x00)
        for cyc in range(20):
            await _gl_step_raw(dut, rst_n=1, ena=1, ui_in=0x01, uio_in=0x00)
            _assert_zero_xz(dut, cyc, "XSCRUB_POST_XSRAM_RECOVERY", expect_oe_zero=True)
        print("[GATE2_GL_F03_XSRAM] Post-X-SRAM rst_n recovery PASS: 20/20 cycles zero X/Z, uio_oe==0x00")

    @cocotb.test()
    async def test_firmware_reflex_gl(dut) -> None:
        await run_test_firmware_reflex_gl(await start_cocotb_dut(dut))
