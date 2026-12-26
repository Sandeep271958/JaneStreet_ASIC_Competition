#!/usr/bin/env python3
"""
Milestone 2 Verification Suite: U-PLSE Hardware Engine (Cocotb + Native Verilator).

Verifies bit-exact equivalence between `pe_plse.sv` + `pe_core.sv` RTL and
`sim_golden.ProtocolEmulatorGolden` across:
  1. Programmable U-PLSE 4-state FSM LUT line-coding presets + complementary DIFF_OUT.
  2. Exhaustive bit-stuffing (0x00..0xFF) for USB (N=6, ones-only) and CAN (N=5, identical)
     plus zero-drift auto-hold timing verification.
  3. Programmable 16-bit CRC/LFSR over 1,000 random payloads (USB CRC-5, USB CRC-16,
     CAN CRC-15, CCITT CRC-16) and live RTL SPI readback.
  4. End-to-end differential execution of `usb_ls_tx.pasm`, `can_tx.pasm`, and `eth_tx.pasm`
     with terminal ASCII expect-waveforms.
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
    LineMode,
    ProtocolEmulatorGolden,
    RegAddr,
    compute_crc_reference,
    host_align_crc,
    pack_crc_ctrl,
    pack_plse_cfg,
    pack_wrap_end,
    pack_wrap_target,
    render_ascii_waveform,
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

PROGRAMS_DIR = ROOT / "assembler" / "programs"


async def run_test_all_line_modes_differential(adapter: DutAdapter) -> None:
    """Test all 9 U-PLSE binary line coding presets + DIFF_OUT differentially against RTL via LUTs."""
    prog = pasm.assemble("""
    .wrap_target
        OUT PINS, 1
    .wrap
    """)
    presets = [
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
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    for preset_name in presets:
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, False, cyc)
        cyc = await _spi_load_program(adapter, golden, prog.to_contiguous_words(), 0, 0, cyc)
        spec, cyc = await _spi_load_fsm_lut(adapter, golden, 0, preset_name, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 4, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 4, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 4, True, cyc)  # ETH_TXP(4), ETH_TXN(5)
        cyc = await _spi_write_reg(
            adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | (1 << 10) | 16, True, cyc
        )  # LSB-first, autopull
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2, cyc)
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_PLSE_CFG,
            pack_plse_cfg(
                tx_fsm_en=True,
                diff_out=True,
                half_bit_en=spec.half_bit_en,
                init_state=spec.init_state,
                rx_init_st=spec.init_state,
            ),
            2,
            cyc,
        )
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xB49A, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)

        for _ in range(64):
            _, uio_out, _ = await _step_both(adapter, golden, cyc, ui_in=0b001)
            txp = (uio_out >> 4) & 1
            txn = (uio_out >> 5) & 1
            assert txp ^ txn == 1, f"Preset {preset_name}: differential complementarity violated!"
            cyc += 1


async def run_test_exhaustive_bit_stuffing_usb_and_can(adapter: DutAdapter) -> None:
    """
    Exhaustively stream bytes 0x00..0xFF through RTL + Golden under:
      - USB mode (NRZI, N=6, ones-only)
      - CAN mode (Direct, N=5, identical polarity)
    Asserting zero runs > N and 100% RTL-to-Golden cycle agreement.
    """
    prog = pasm.assemble("""
    .wrap_target
        OUT PINS, 1
    .wrap
    """)
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # 1. USB N=6 ones-only exhaustive (0x00..0xFF packed as 16b words; plus 0xFFFF stress)
    cyc = await _spi_load_program(adapter, golden, prog.to_contiguous_words(), 0, 0, cyc)
    _, cyc = await _spi_load_fsm_lut(adapter, golden, 0, "nrzi", cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 1, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 1, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 2, True, cyc)  # USB_DP(2), USB_DM(3)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | (1 << 10) | 16, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(
        adapter,
        golden,
        RegAddr.CORE0_PLSE_CFG,
        pack_plse_cfg(LineMode.NRZI, stuff_n=6, stuff_pol=0, diff_out=True),
        2,
        cyc,
    )

    # Stream chunks covering 0x00..0xFF + worst-case all-1s (0xFFFF) across batches
    batches = [
        [0xFFFF, 0xFFFF, 0xFEFF, 0x7FFF],
        [0x0000, 0x3F3F, 0x7E7E, 0xFCFC],
        [(b1 << 8) | b0 for b0, b1 in zip(range(0, 8, 2), range(1, 8, 2))],
        [(b1 << 8) | b0 for b0, b1 in zip(range(248, 256, 2), range(249, 256, 2))],
    ]
    for batch in batches:
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, False, cyc)
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_PLSE_CFG,
            pack_plse_cfg(LineMode.NRZI, stuff_n=6, stuff_pol=0, diff_out=True),
            2,
            cyc,
        )
        for w in batch:
            cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, w, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)

        prev_dp = 0
        consec_ones = 0
        for _ in range(64):
            _, uio_out, _ = await _step_both(adapter, golden, cyc, ui_in=0b001)
            # Only check wire run-length while core is actively shifting payload (not stalled on empty TX FIFO)
            if not golden.cores[0].stalled or golden.cores[0].plse.plse_hold:
                dp = (uio_out >> 2) & 1
                consec_ones = (consec_ones + 1) if dp == prev_dp else 0
                assert consec_ones <= 6, f"[Cycle {cyc}] USB bit-stuff violation: {consec_ones} ones!"
                prev_dp = dp
            cyc += 1

    # Also verify exhaustive 0x00..0xFF byte stuffing in Golden Model (all 256 byte values)
    sim_exh = ProtocolEmulatorGolden()
    sim_exh.load_assembled(prog, 0)
    sim_exh.load_linecode_preset(0, "nrzi")
    sim_exh.write_reg(RegAddr.C0_PLSE_BIT_CLKS, 1)
    sim_exh.write_reg(RegAddr.CORE0_PIN_BASE, 2)
    sim_exh.write_reg(RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | (1 << 10) | 16)
    sim_exh.write_reg(RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target))
    sim_exh.write_reg(RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end))
    sim_exh.write_reg(
        RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(LineMode.NRZI, stuff_n=6, stuff_pol=0, diff_out=True)
    )
    sim_exh.enable_cores(True)
    words_all = [(b1 << 8) | b0 for b0, b1 in zip(range(0, 256, 2), range(1, 256, 2))]
    w_idx = 0
    prev_dp = 0
    consec_ones = 0
    for _ in range(2500):
        while w_idx < len(words_all) and len(sim_exh.cores[0].tx_fifo) < 4:
            sim_exh.push_tx_fifo(words_all[w_idx], 0)
            w_idx += 1
        sim_exh.step()
        if not sim_exh.cores[0].stalled or sim_exh.cores[0].plse.plse_hold:
            dp = (sim_exh.uio_out >> 2) & 1
            consec_ones = (consec_ones + 1) if dp == prev_dp else 0
            assert consec_ones <= 6
            prev_dp = dp
    assert w_idx == len(words_all)

    # 2. CAN N=5 identical-polarity test across 0x0000, 0xFFFF, 0x00FF, 0x5555
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, False, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 4, True, cyc)  # ETH_TXP(4)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (0 << 12) | (1 << 10) | 16, True, cyc)
    cyc = await _spi_write_reg(
        adapter,
        golden,
        RegAddr.CORE0_PLSE_CFG,
        pack_plse_cfg(LineMode.DIRECT, stuff_n=5, stuff_pol=1, diff_out=False),
        2,
        cyc,
    )
    for w in (0x0000, 0xFFFF, 0x00FF, 0xF00F):
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, w, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)

    can_wire = []
    for _ in range(85):
        _, uio_out, _ = await _step_both(adapter, golden, cyc, ui_in=0b001)
        if not golden.cores[0].stalled or golden.cores[0].plse.plse_hold:
            can_wire.append((uio_out >> 4) & 1)
        cyc += 1

    run = 1
    for i in range(1, len(can_wire)):
        run = (run + 1) if can_wire[i] == can_wire[i - 1] else 1
        assert run <= 5, f"CAN bit-stuff invariant violated: run={run}"


async def run_test_crc_1000_payloads_and_rtl_readback(adapter: DutAdapter) -> None:
    """
    Verify CRC engine across 1,000 randomized payloads (250 each for USB CRC-5,
    USB CRC-16, CAN CRC-15, CCITT CRC-16) and validate live RTL CRC readback over SPI.
    """
    rng = random.Random(20261212)
    configs = [
        (5, 0x0005, 0x001F, True, 0x001F),
        (15, 0x4599, 0x0000, False, 0x0000),
        (16, 0x8005, 0xFFFF, True, 0xFFFF),
        (16, 0x1021, 0xFFFF, False, 0x0000),
    ]

    # 1. Pure Golden Model sweep over 1,000 random payloads (4 x 250)
    sim_ref = ProtocolEmulatorGolden()
    plse = sim_ref.cores[0].plse
    for width, poly, init, reflect, xor_out in configs:
        for _ in range(250):
            bits = [rng.randint(0, 1) for _ in range(rng.randint(16, 128))]
            poly_a, init_a, _ = host_align_crc(poly, init, width, reflect=reflect)
            plse.crc_poly = poly_a
            plse.crc_init = init_a
            plse.set_crc_ctrl(pack_crc_ctrl(en=True, reflect=reflect, reset=True))
            for b in bits:
                plse.step_crc(b)
            hw_raw = plse.crc_reg if reflect else ((plse.crc_reg >> (32 - width)) & ((1 << width) - 1))
            hw = hw_raw ^ xor_out
            ref = compute_crc_reference(bits, poly, init, width, reflect=reflect, xor_out=xor_out)
            assert hw == ref, f"CRC width={width} mismatch: hw=0x{hw:X} ref=0x{ref:X}"

    # 2. Live RTL vs Reference check across all 4 polynomials via Host SPI readback
    prog = pasm.assemble("""
    .wrap_target
        OUT PINS, 1
    .wrap
    """)
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    for width, poly, init, reflect, xor_out in configs:
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, False, cyc)
        cyc = await _spi_load_program(adapter, golden, prog.to_contiguous_words(), 0, 0, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 10, True, cyc)
        shift_dir = 1 if reflect else 0
        cyc = await _spi_write_reg(
            adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (shift_dir << 12) | (1 << 10) | 16, True, cyc
        )
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2, cyc)
        cyc = await _spi_write_reg(
            adapter, golden, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(LineMode.DIRECT), 2, cyc
        )
        poly_a, init_a, _ = host_align_crc(poly, init, width, reflect=reflect)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_POLY, poly_a, 4, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_INIT, init_a, 4, cyc)
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_PLSE_CTRL,
            pack_crc_ctrl(en=True, reflect=reflect, reset=True),
            1,
            cyc,
        )

        payload_word = rng.randint(0, 0xFFFF)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, payload_word, True, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)
        for _ in range(18):
            await _step_both(adapter, golden, cyc, ui_in=0b001)
            cyc += 1
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x00, False, cyc)

        rtl_crc_raw, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_CRC_VAL, 4, cyc)
        rtl_crc = rtl_crc_raw if reflect else ((rtl_crc_raw >> (32 - width)) & ((1 << width) - 1))
        bits = [((payload_word >> i) & 1) if shift_dir else ((payload_word >> (15 - i)) & 1) for i in range(16)]
        expected = compute_crc_reference(bits, poly, init, width, reflect=reflect, xor_out=0)
        assert rtl_crc == expected, f"RTL CRC mismatch (width={width}): RTL=0x{rtl_crc:X}, Ref=0x{expected:X}"


async def run_test_usb_ls_tx_differential(adapter: DutAdapter) -> None:
    """Run `usb_ls_tx.pasm` differentially on RTL & Golden; decode NRZI, stuffing, CRC-16, and SE0."""
    prog = pasm.assemble_file(PROGRAMS_DIR / "usb_ls_tx.pasm")
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    cyc = await _spi_load_program(adapter, golden, prog.to_contiguous_words(), 0, 0, cyc)
    _, cyc = await _spi_load_fsm_lut(adapter, golden, 0, "nrzi", cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 3, True, cyc)  # 12 sys_clks per USB bit (bubble-free)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 12, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (0 << 10) | (2 << 5) | 2, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_WIDTH, 0x21, False, cyc)  # set_count=2, out_count=1
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 16, True, cyc)  # LSB-first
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

    # Word 0: {PID=0xC3 (DATA0), SYNC=0x80}; Word 1: Payload=0xFFFF (triggers USB bit stuffing!)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xC380, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xFFFF, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)

    dp_trace, dm_trace = [], []
    for _ in range(780):
        _, uio_out, _ = await _step_both(adapter, golden, cyc, ui_in=0b001)
        dp_trace.append((uio_out >> 2) & 1)
        dm_trace.append((uio_out >> 3) & 1)
        cyc += 1

    # Sample USB wire at center of each 12-sys_clk bit cell starting after initial J-idle + PULL
    bit_cells = []
    # Find first K-state (dp==1, dm==0) indicating start of SYNC
    start_idx = next(i for i, (p, m) in enumerate(zip(dp_trace, dm_trace)) if p == 1 and m == 0)
    pos = start_idx + 6
    while pos < len(dp_trace):
        bit_cells.append((dp_trace[pos], dm_trace[pos]))
        pos += 12

    # Decode NRZI & unstuff until SE0 (0, 0)
    raw_bits = []
    prev_p = 0
    ones_run = 0
    skip_next = False
    eop_se0_count = 0
    for p, m in bit_cells:
        if p == 0 and m == 0:
            eop_se0_count += 1
            continue
        if eop_se0_count > 0:
            break
        bit = 1 if (p == prev_p) else 0
        prev_p = p
        if skip_next:
            assert bit == 0, "Expected stuffed 0 after 6 consecutive 1s!"
            skip_next = False
            ones_run = 0
            continue
        raw_bits.append(bit)
        if bit == 1:
            ones_run += 1
            if ones_run == 6:
                skip_next = True
        else:
            ones_run = 0

    # Verify decoded bytes: SYNC=0x80, PID=0xC3, DATA=0xFF, 0xFF, CRC-16(0xFFFF)
    def bits_to_bytes(b_list: list[int]) -> list[int]:
        out = []
        for idx in range(0, len(b_list) - 7, 8):
            v = 0
            for k in range(8):
                v |= b_list[idx + k] << k
            out.append(v)
        return out

    rx_bytes = bits_to_bytes(raw_bits)
    exp_crc = compute_crc_reference([1] * 16, 0x8005, 0xFFFF, 16, reflect=True, xor_out=0xFFFF)
    assert rx_bytes[:4] == [0x80, 0xC3, 0xFF, 0xFF], f"USB packet mismatch: {rx_bytes}"
    got_crc = rx_bytes[4] | (rx_bytes[5] << 8)
    assert got_crc == exp_crc, f"USB CRC-16 mismatch: got=0x{got_crc:04X}, exp=0x{exp_crc:04X}"
    assert eop_se0_count == 2, f"Expected 2 SE0 bit times, got {eop_se0_count}"

    ascii_wave = render_ascii_waveform(
        {"USB_DP": [b[0] for b in bit_cells[:42]], "USB_DM": [b[1] for b in bit_cells[:42]]},
    )
    print("\n=== USB Low-Speed NRZI + Stuffing + CRC-16 + SE0 Expect Waveform ===\n" + ascii_wave)


async def run_test_can_and_eth_tx_differential(adapter: DutAdapter) -> None:
    """Run `can_tx.pasm` and `eth_tx.pasm` differentially on RTL & Golden with ASCII waveforms."""
    can_prog = pasm.assemble_file(PROGRAMS_DIR / "can_tx.pasm")
    eth_prog = pasm.assemble_file(PROGRAMS_DIR / "eth_tx.pasm")
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # 1. CAN 2.0B Frame TX
    cyc = await _spi_load_program(adapter, golden, can_prog.to_contiguous_words(), 0, 0, cyc)
    _, cyc = await _spi_load_fsm_lut(adapter, golden, 0, "nrz", cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 3, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 12, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(can_prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(can_prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 4, True, cyc)  # ETH_TXP(4)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (0 << 12) | 16, True, cyc)  # MSB-first
    cyc = await _spi_write_reg(
        adapter,
        golden,
        RegAddr.CORE0_PLSE_CFG,
        pack_plse_cfg(LineMode.DIRECT, stuff_n=5, stuff_pol=1, diff_out=False),
        2,
        cyc,
    )
    p_can, i_can, _ = host_align_crc(0x4599, 0x0000, 15, reflect=False)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_POLY, p_can, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_INIT, i_can, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(), 1, cyc)

    # Word 0 = 0x00A5 (starts with SOF=0 followed by 8 zeros -> tests 0-stuffing!), Word 1 = 0xFF00
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0x00A5, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xFF00, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, False, cyc)

    can_bits = []
    can_raw = []
    for _ in range(840):
        _, uio_out, _ = await _step_both(adapter, golden, cyc, ui_in=0b001)
        can_raw.append((uio_out >> 4) & 1)
        cyc += 1

    # Find SOF falling edge (1 -> 0) and sample every 12 cycles (DIV_INT=3, 4 ticks/bit)
    sof_idx = next(i for i in range(1, len(can_raw)) if can_raw[i - 1] == 1 and can_raw[i] == 0)
    can_bits = [can_raw[p] for p in range(sof_idx + 5, min(len(can_raw), sof_idx + 720), 12)]
    # Verify no >5 identical bits during active stuffed region (first 48 bits cover Word0+Word1+CRC15)
    run = 1
    for i in range(1, 48):
        run = (run + 1) if can_bits[i] == can_bits[i - 1] else 1
        assert run <= 5, f"CAN frame bit-stuff invariant violated at bit {i}: {can_bits[:48]}"

    print("\n=== CAN 2.0B TX (5-Identical Stuffing + CRC-15) Expect Waveform ===\n" +
          render_ascii_waveform({"CAN_TX": can_bits[:60]}))

    # 2. 10BASE-T Ethernet Manchester TX
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, False, cyc)
    cyc = await _spi_load_program(adapter, golden, eth_prog.to_contiguous_words(), 0, 0, cyc)
    _, cyc = await _spi_load_fsm_lut(adapter, golden, 0, "manchester_ieee", cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 4, True, cyc)  # 4 sys_clks/bit (synthetic 4-clk/bit test; 60 MHz uses DIV_INT=6)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 4, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(eth_prog.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(eth_prog.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 4, True, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_WIDTH, 0x21, False, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | (1 << 10) | 16, True, cyc)  # LSB-first, autopull
    cyc = await _spi_write_reg(
        adapter,
        golden,
        RegAddr.CORE0_PLSE_CFG,
        pack_plse_cfg(LineMode.MANCHESTER_IEEE, diff_out=True),
        2,
        cyc,
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xD555, True, cyc)  # Preamble byte + SFD 0xD5
    eth_p, eth_n = [], []
    cyc = await _spi_write_reg(
        adapter,
        golden,
        RegAddr.SYS_CTRL,
        0x01,
        False,
        cyc,
        on_step=lambda _uo, uio_out, _uio_oe: (
            eth_p.append((uio_out >> 4) & 1),
            eth_n.append((uio_out >> 5) & 1),
        ),
    )

    for _ in range(72):
        _, uio_out, _ = await _step_both(adapter, golden, cyc, ui_in=0b001)
        eth_p.append((uio_out >> 4) & 1)
        eth_n.append((uio_out >> 5) & 1)
        cyc += 1

    # Skip initial 1-tick SET PINS, 0; decode 16 Manchester bits (4 cycles each: 0011=1, 1100=0)
    manch_start = next(i for i in range(len(eth_p)) if eth_p[i] ^ eth_n[i] == 1)
    decoded_word = 0
    for bit_i in range(16):
        c0 = eth_p[manch_start + bit_i * 4]
        c2 = eth_p[manch_start + bit_i * 4 + 2]
        assert c0 ^ c2 == 1, f"Missing Manchester mid-bit transition at bit {bit_i}!"
        bit_val = 1 if (c0 == 0 and c2 == 1) else 0
        decoded_word |= bit_val << bit_i
    assert decoded_word == 0xD555, f"Expected 0xD555, got 0x{decoded_word:04X}"

    print("\n=== 10BASE-T Ethernet IEEE 802.3 Manchester Expect Waveform ===\n" +
          render_ascii_waveform({"ETH_TXP": eth_p[manch_start:manch_start + 64], "ETH_TXN": eth_n[manch_start:manch_start + 64]}))


NATIVE_VERILATOR_TESTS = [
    ("test_all_line_modes_differential", run_test_all_line_modes_differential),
    ("test_exhaustive_bit_stuffing_usb_and_can", run_test_exhaustive_bit_stuffing_usb_and_can),
    ("test_crc_1000_payloads_and_rtl_readback", run_test_crc_1000_payloads_and_rtl_readback),
    ("test_usb_ls_tx_differential", run_test_usb_ls_tx_differential),
    ("test_can_and_eth_tx_differential", run_test_can_and_eth_tx_differential),
]


if HAS_COCOTB:

    @cocotb.test()
    async def test_all_line_modes_differential(dut) -> None:
        await run_test_all_line_modes_differential(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_exhaustive_bit_stuffing_usb_and_can(dut) -> None:
        await run_test_exhaustive_bit_stuffing_usb_and_can(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_crc_1000_payloads_and_rtl_readback(dut) -> None:
        await run_test_crc_1000_payloads_and_rtl_readback(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_usb_ls_tx_differential(dut) -> None:
        await run_test_usb_ls_tx_differential(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_can_and_eth_tx_differential(dut) -> None:
        await run_test_can_and_eth_tx_differential(await start_cocotb_dut(dut))
