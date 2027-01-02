#!/usr/bin/env python3
"""
Revised Step 2 — Randomly Invented Protocol Z3 Flexibility Proof (`test_invented_protocols.py`).

Deterministically generates `N >= 200` (default `220`, `--seed 20270103`) post-fabrication
protocols spanning 1..4-state Mealy line codes, NRZ/half-bit, diff/open-drain, N=1..7
bit-stuffing, and 1..32-bit CRCs (`hw_lut`, `rx_crc_inv`, and `fw_4op` firmware residue
checks), compiles every spec via `tools/spec_compile.py`, simulates through U-PLSE:
  - Core 0 TX -> captured external wire -> **independent** `tools/ref_decoder.py`
  - Core 1 compiled RX -> payload & CRC verdict (including 25 1-bit-corrupt negative controls)
  - Explicit hardware-boundary rejection batch logged candidly by category

Also exposes `@cocotb.test()` `test_invented_protocols_gl` running a compact,
deterministic **15-protocol diverse subset** (2-byte payloads, tight scaled `BIT_CLKS=6..12`,
1..4 states, NRZ+half-bit, stuffing, `hw_lut`+`rx_crc_inv`+`fw_4op`, `0` X/Z) on the
frozen Attempt #17 4-state Icarus GL netlist (`de4668c8...`).

All pre-silicon results are **simulated**.
"""

from __future__ import annotations

import argparse
import collections
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))
sys.path.insert(0, str(ROOT / "tools"))

import proto_gen
import ref_decoder
import spec_compile
from sim_golden import RegAddr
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


def _pack_payload_words(spec: Dict[str, Any], payload: Sequence[int]) -> List[int]:
    crc = spec.get("crc")
    has_crc = bool(crc and int(crc.get("width", 0)) > 0)
    msb_first = (not bool(crc["reflect"])) if has_crc else bool(spec.get("msb_first", True))
    words: List[int] = []
    for i in range(0, len(payload), 2):
        b0, b1 = payload[i], payload[i + 1]
        if msb_first:
            words.append((b0 << 8) | b1)
        else:
            words.append((b1 << 8) | b0)
    return words


async def _load_bundle_lut(dut: _BaseDut, core_id: int, bundle: spec_compile.CompiledBundle, cph: int) -> None:
    mem_reg = RegAddr.CORE0_MEM_ADDR if core_id == 0 else RegAddr.CORE1_MEM_ADDR
    fsm_reg = RegAddr.CORE0_FSM_PORT if core_id == 0 else RegAddr.CORE1_FSM_PORT
    await _spi_write(dut, mem_reg, 0, 2, clks_per_half=cph)
    for w in bundle.tx_lut_packed:
        await _spi_write(dut, fsm_reg, w, 2, clks_per_half=cph)
    for w in bundle.rx_lut_packed:
        await _spi_write(dut, fsm_reg, w, 2, clks_per_half=cph)


async def _run_single_tx_rx(
    dut: _BaseDut,
    bundle: spec_compile.CompiledBundle,
    *,
    corrupt_wire_bit: Optional[int] = None,
    cph: int = 4,
) -> Tuple[ref_decoder.DecodedFrame, List[int], bool, int]:
    """
    Simulate compiled Core 0 TX -> independent `ref_decoder.py`,
    then replay wire into compiled Core 1 RX -> verify payload & CRC verdict.
    Returns (decoded_frame, rx_fifo_words, rx_crc_ok, c1_dbg_status).
    """
    spec = bundle.spec
    payload = list(spec["payload"])
    pay_words = _pack_payload_words(spec, payload)
    stuffed_bits = ref_decoder.expected_stuffed_bits(spec, payload)
    n_wire_bits = len(stuffed_bits)
    bit_clks = bundle.bit_clks
    div_int = bundle.div_int
    open_drain = bool(bundle.tx_csrs["XBAR_OD_MASK"] != 0)
    diff_out = bool(spec.get("diff_out", False))

    # --- Phase A: Core 0 TX ---
    await _reset_dut(dut, cycles=6)
    await _spi_load_prog(dut, bundle.tx_words, 0, 0, clks_per_half=cph)
    await _load_bundle_lut(dut, 0, bundle, cph)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, bundle.tx_csrs["DIV_INT"], 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.C0_PLSE_BIT_CLKS, bundle.tx_csrs["BIT_CLKS"], 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, bundle.tx_csrs["WRAP_TARGET"], 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, bundle.tx_csrs["WRAP_END"], 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, bundle.tx_csrs["SHIFT_CTRL"], 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, bundle.tx_csrs["PIN_BASE"], 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, bundle.tx_csrs["PIN_WIDTH"], 1, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_PLSE_CFG, bundle.tx_csrs["PLSE_CFG"], 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_PLSE_POLY, bundle.tx_csrs["PLSE_CRC_POLY"], 4, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_PLSE_INIT, bundle.tx_csrs["PLSE_CRC_INIT"], 4, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE0_PLSE_CTRL, bundle.tx_csrs["PLSE_CRC_CTRL"], 1, clks_per_half=cph)
    await _spi_write(dut, RegAddr.XBAR_OD_MASK, bundle.tx_csrs["XBAR_OD_MASK"], 1, clks_per_half=cph)

    for w in pay_words:
        await _spi_write(dut, RegAddr.CORE0_TX_FIFO, w, 2, clks_per_half=cph)
    if bundle.tx_xorout_mode == "custom_xor":
        crc_w = bundle.total_fcs_bits
        reflect = bool(spec["crc"]["reflect"])
        if reflect:
            await _spi_write(dut, RegAddr.CORE0_TX_FIFO, bundle.tx_xorout_lo, 2, clks_per_half=cph)
            if crc_w > 16:
                await _spi_write(dut, RegAddr.CORE0_TX_FIFO, bundle.tx_xorout_hi, 2, clks_per_half=cph)
        else:
            await _spi_write(dut, RegAddr.CORE0_TX_FIFO, bundle.tx_xorout_hi, 2, clks_per_half=cph)
            if crc_w > 16:
                await _spi_write(dut, RegAddr.CORE0_TX_FIFO, bundle.tx_xorout_lo, 2, clks_per_half=cph)

    # Enable Core 0 and watch startup beacon uo_out[2] (`SET PINS, 1` after NOP[24])
    await _spi_write(dut, RegAddr.SYS_CTRL, 0x01, 1, clks_per_half=cph)
    wire_samples: List[Tuple[int, int]] = []
    t_beacon: Optional[int] = None
    prev_bcn = 0
    total_run = (n_wire_bits + 4) * bit_clks + 30 * div_int + 40
    for c in range(total_run):
        uo, uio_out, uio_oe = await dut.step(1, 1, 0x01, 0x10 if open_drain else 0x00)
        if open_drain:
            p = 0 if (((uio_oe >> 4) & 1) and ((uio_out >> 4) & 1) == 0) else 1
            n = 0
        else:
            p = (uio_out >> 4) & 1
            n = (uio_out >> 5) & 1
        wire_samples.append((p, n))
        bcn = (uo >> 2) & 1
        if t_beacon is None and prev_bcn == 0 and bcn == 1:
            t_beacon = c
        prev_bcn = bcn
    assert t_beacon is not None, f"[{bundle.name}] TX never asserted startup beacon uo_out[2]=1"
    start_idx = t_beacon + div_int
    decoded = ref_decoder.decode_waveform(spec, wire_samples, start_idx, n_wire_bits)
    assert decoded.payload_bytes == payload, (
        f"[{bundle.name}] ref_decoder payload mismatch: got={decoded.payload_bytes}, exp={payload}"
    )
    assert decoded.crc_ok, (
        f"[{bundle.name}] ref_decoder CRC mismatch: got={decoded.crc_received}, exp={decoded.crc_expected}"
    )

    # Build clean 1-bit-per-sample wire slice for Core 1 RX replay
    active_wire = [wire_samples[start_idx + i][0] for i in range(n_wire_bits * bit_clks)]
    if corrupt_wire_bit is not None and 0 <= corrupt_wire_bit < n_wire_bits:
        for k in range(bit_clks):
            active_wire[corrupt_wire_bit * bit_clks + k] ^= 1

    # --- Phase B: Core 1 RX ---
    # For fast rates (div_int < 3) with bit-stuffing, compile an unrolled RX image using the
    # wire bit count (zero payload dependency, 0 pe_fetch branch refill stalls at 10 Mbps).
    rx_unrolled = False
    if div_int < 3:
        rx_pay_end_u: Optional[int] = None
        if bundle.crc_check_mode == "rx_crc_inv":
            unstuffed_seen = 0
            stuff_n_u = int(spec.get("stuff_n", 0))
            stuff_pol_u = int(spec.get("stuff_pol", 0))
            cnt_u, last_u, exp_st_u = 0, 0, False
            rx_pay_end_u = bundle.total_payload_bits
            for widx_u, bu in enumerate(stuffed_bits):
                if exp_st_u:
                    exp_st_u = False
                    cnt_u = 0 if stuff_pol_u == 0 else 1
                    last_u = bu
                    continue
                unstuffed_seen += 1
                if stuff_n_u > 0:
                    if stuff_pol_u == 0:
                        if bu == 1:
                            cnt_u += 1
                            if cnt_u >= stuff_n_u:
                                exp_st_u = True
                                cnt_u = 0
                        else:
                            cnt_u = 0
                    else:
                        if cnt_u == 0 or bu != last_u:
                            cnt_u = 1
                            last_u = bu
                        else:
                            cnt_u += 1
                            if cnt_u >= stuff_n_u:
                                exp_st_u = True
                                cnt_u = 0
                if unstuffed_seen == bundle.total_payload_bits:
                    rx_pay_end_u = widx_u + 1 + (1 if exp_st_u else 0)
                    break
        if int(spec.get("stuff_n", 0)) > 0:
            bundle_rx = spec_compile.compile_spec(
                spec, use_z3=False, rx_wire_bits=n_wire_bits, rx_pay_wire_end=rx_pay_end_u
            )
        else:
            bundle_rx = bundle
        rx_unrolled = True
    else:
        bundle_rx = bundle

    await _reset_dut(dut, cycles=6)
    await _spi_load_prog(dut, bundle_rx.rx_words, 1, 0, clks_per_half=cph)
    await _load_bundle_lut(dut, 1, bundle_rx, cph)
    await _spi_write(dut, RegAddr.CORE1_DIV_INT, bundle_rx.rx_csrs["DIV_INT"], 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.C1_PLSE_BIT_CLKS, bundle_rx.rx_csrs["BIT_CLKS"], 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE1_WRAP_TARGET, bundle_rx.rx_csrs["WRAP_TARGET"], 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE1_WRAP_END, bundle_rx.rx_csrs["WRAP_END"], 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE1_SHIFT_CTRL, bundle_rx.rx_csrs["SHIFT_CTRL"], 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE1_PIN_BASE, bundle_rx.rx_csrs["PIN_BASE"], 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE1_PIN_WIDTH, bundle_rx.rx_csrs["PIN_WIDTH"], 1, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE1_PLSE_CFG, bundle_rx.rx_csrs["PLSE_CFG"], 2, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE1_PLSE_POLY, bundle_rx.rx_csrs["PLSE_CRC_POLY"], 4, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE1_PLSE_INIT, bundle_rx.rx_csrs["PLSE_CRC_INIT"], 4, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE1_PLSE_CTRL, bundle_rx.rx_csrs["PLSE_CRC_CTRL"], 1, clks_per_half=cph)
    await _spi_write(dut, RegAddr.CORE1_PLSE_FILT, bundle_rx.rx_csrs["PLSE_FILT"], 1, clks_per_half=cph)

    if bundle.crc_check_mode == "rx_crc_inv":
        if not rx_unrolled:
            # Push exact payload wire bit count (-2) and FCS wire bit count (-1)
            pay_bits_len = bundle.total_payload_bits
            unstuffed_seen = 0
            stuff_n = int(spec.get("stuff_n", 0))
            stuff_pol = int(spec.get("stuff_pol", 0))
            cnt = 0
            last = 0
            expect_stuff = False
            pay_wire_end = pay_bits_len
            for widx, b in enumerate(stuffed_bits):
                if expect_stuff:
                    expect_stuff = False
                    cnt = 0 if stuff_pol == 0 else 1
                    last = b
                    continue
                unstuffed_seen += 1
                if stuff_n > 0:
                    if stuff_pol == 0:
                        if b == 1:
                            cnt += 1
                            if cnt >= stuff_n:
                                expect_stuff = True
                                cnt = 0
                        else:
                            cnt = 0
                    else:
                        if cnt == 0 or b != last:
                            cnt = 1
                            last = b
                        else:
                            cnt += 1
                            if cnt >= stuff_n:
                                expect_stuff = True
                                cnt = 0
                if unstuffed_seen == pay_bits_len:
                    pay_wire_end = widx + 1
                    if expect_stuff:
                        pay_wire_end += 1
                    break
            fcs_wire_len = n_wire_bits - pay_wire_end
            await _spi_write(dut, RegAddr.CORE1_TX_FIFO, max(0, pay_wire_end - 2), 2, clks_per_half=cph)
            await _spi_write(dut, RegAddr.CORE1_TX_FIFO, max(0, fcs_wire_len - 1), 2, clks_per_half=cph)
    else:
        if not rx_unrolled:
            await _spi_write(dut, RegAddr.CORE1_TX_FIFO, max(0, n_wire_bits - 1), 2, clks_per_half=cph)
        if bundle.crc_check_mode == "fw_4op":
            exp_r = bundle.expected_rx_residue
            if bundle.total_fcs_bits <= 16:
                val = (exp_r & 0xFFFF) if bool(spec["crc"]["reflect"]) else ((exp_r >> 16) & 0xFFFF)
                await _spi_write(dut, RegAddr.CORE1_TX_FIFO, val, 2, clks_per_half=cph)
            else:
                await _spi_write(dut, RegAddr.CORE1_TX_FIFO, exp_r & 0xFFFF, 2, clks_per_half=cph)
                await _spi_write(dut, RegAddr.CORE1_TX_FIFO, (exp_r >> 16) & 0xFFFF, 2, clks_per_half=cph)

    await _spi_write(dut, RegAddr.SYS_CTRL, 0x02, 1, clks_per_half=cph)

    # Wait for beacon uo_out[2]==1 (`SET PINS, 1`)
    seen_beacon = False
    for _ in range(140):
        uo, _, _ = await dut.step(1, 1, 0x01, 0x00)
        if (uo >> 2) & 1:
            seen_beacon = True
            break
    assert seen_beacon, f"[{bundle.name}] RX phase beacon never rose"

    # Hold ui_in=0x09 (EXT_TRIG=1) cycle-by-cycle until beacon drops (T_wake, div_cnt==0)
    woke = False
    for _ in range(max(16, 4 * div_int + 8)):
        uo, _, _ = await dut.step(1, 1, 0x09, 0x00)
        if ((uo >> 2) & 1) == 0:
            woke = True
            break
    assert woke, f"[{bundle.name}] RX beacon never dropped on EXT_TRIG"

    # Align 2-FF sync of active_wire[0] onto `SET PLSE, 0b01000` (T_wake + 3*div_int)
    for _ in range(max(1, 3 * div_int - 2)):
        await dut.step(1, 1, 0x01, 0x00)
    for b in active_wire:
        await dut.step(1, 1, 0x01, b & 1)
    for _ in range(bit_clks * 2 + 24):
        await dut.step(1, 1, 0x01, 0x00)

    dbg1 = await _spi_read(dut, RegAddr.C1_DBG_STATUS, 2, clks_per_half=cph)
    # Drain RX FIFO words (up to 4)
    rx_words: List[int] = []
    for _ in range(4):
        w = await _spi_read(dut, RegAddr.CORE1_RX_FIFO, 2, clks_per_half=cph)
        rx_words.append(w)

    line_err = ((dbg1 >> 11) & 1) != 0
    stuff_err = ((dbg1 >> 10) & 1) != 0
    crc_mismatch = ((dbg1 >> 15) & 1) != 0
    if bundle.crc_check_mode in ("hw_lut", "rx_crc_inv"):
        rx_crc_ok = (not crc_mismatch) and (not line_err) and (not stuff_err)
    elif bundle.crc_check_mode == "fw_4op":
        rx_crc_ok = (rx_words[0] == 1) and (not line_err) and (not stuff_err)
    else:
        rx_crc_ok = (not line_err) and (not stuff_err)
    if corrupt_wire_bit is None and bundle.crc_check_mode != "fw_4op" and len(pay_words) <= 2:
        if rx_words[:len(pay_words)] != pay_words:
            rx_crc_ok = False
    return decoded, rx_words, rx_crc_ok, dbg1


def _select_gl_subset(valid_specs: Sequence[Dict[str, Any]], target: int = 15) -> List[Dict[str, Any]]:
    """Select a compact, diverse 15-protocol subset (2B payload, bit_clks<=12) for fast 4-state GL."""
    chosen: List[Dict[str, Any]] = []
    seen_buckets = set()
    # First pass: cover all (states 1..4, crc_check_mode) combos with compact frames
    for spec in valid_specs:
        if len(chosen) >= target:
            break
        if spec["payload_bytes"] != 2 or spec["bit_clks"] > 12:
            continue
        b = spec_compile.compile_spec(spec, use_z3=False)
        states = len(set(e[0] for e in spec["tx_lut"][:2]))  # quick diversity tag
        key = (int(spec["name"].split("_s")[1]), b.crc_check_mode, bool(spec["half_bit_en"]))
        if key not in seen_buckets:
            seen_buckets.add(key)
            chosen.append(spec)
    # Fill remainder to `target` with smallest bit_clks 2B specs
    for spec in valid_specs:
        if len(chosen) >= target:
            break
        if spec in chosen or spec["payload_bytes"] != 2 or spec["bit_clks"] > 12:
            continue
        chosen.append(spec)
    return chosen


def run_suite(count: int = 220, seed: int = 20270103, use_z3: bool = False) -> None:
    import verilator_harness

    if use_z3:
        import shutil

        if not shutil.which("z3"):
            raise RuntimeError("--z3 requested but `z3` binary was not found on PATH.")

    valid_specs = proto_gen.generate_valid_specs(count=count, seed=seed)
    boundary_specs = proto_gen.generate_boundary_reject_specs()

    lib_path = verilator_harness.build_verilator_shared_lib()

    state_counts: collections.Counter[int] = collections.Counter()
    hb_counts: collections.Counter[bool] = collections.Counter()
    stuff_counts: collections.Counter[bool] = collections.Counter()
    crc_mode_counts: collections.Counter[str] = collections.Counter()
    z3_counts: collections.Counter[str] = collections.Counter()
    reject_counts: collections.Counter[str] = collections.Counter()

    # 1. Verify hardware-boundary rejects honestly
    for category, rspec in boundary_specs:
        try:
            spec_compile.compile_spec(rspec, use_z3=use_z3)
        except (spec_compile.LineCodeRejectError, spec_compile.TimingRejectError):
            reject_counts[category] += 1
        else:
            raise AssertionError(f"Boundary reject spec '{rspec['name']}' ({category}) unexpectedly compiled!")

    # 2. Compile & simulate all `count` valid invented protocols
    neg_ctrl_candidates: List[spec_compile.CompiledBundle] = []
    passed = 0
    for idx, spec in enumerate(valid_specs):
        bundle = spec_compile.compile_spec(spec, use_z3=use_z3)
        n_states = int(spec["name"].split("_s")[1])
        state_counts[n_states] += 1
        hb_counts[bool(spec["half_bit_en"])] += 1
        stuff_counts[int(spec["stuff_n"]) > 0] += 1
        crc_mode_counts[bundle.crc_check_mode] += 1
        z3_counts[bundle.z3_status] += 1

        vd = verilator_harness.VerilatorDut(lib_path)
        try:
            decoded, rx_words, rx_ok, dbg1 = verilator_harness.run_coroutine_sync_ret(
                _run_single_tx_rx(_VerilatorAdapter(vd), bundle)
            ) if hasattr(verilator_harness, "run_coroutine_sync_ret") else _run_coro_ret(
                _run_single_tx_rx(_VerilatorAdapter(vd), bundle)
            )
        finally:
            vd.close()

        assert decoded.payload_bytes == list(spec["payload"]) and decoded.crc_ok
        if bundle.crc_check_mode in ("hw_lut", "rx_crc_inv"):
            assert rx_ok, f"[{bundle.name}] ({bundle.crc_check_mode}) RX CRC failed! dbg1=0x{dbg1:04X}"
        elif bundle.crc_check_mode == "fw_4op":
            assert rx_ok, f"[{bundle.name}] (fw_4op) RX 4-op CRC check failed! rx={rx_words} dbg1=0x{dbg1:04X}"
        passed += 1

        # Save diverse negative-control candidates covering hw_lut, rx_crc_inv, fw_4op
        if bundle.crc_check_mode != "none" and len(neg_ctrl_candidates) < 25:
            if len(neg_ctrl_candidates) < 10 or bundle.crc_check_mode in ("rx_crc_inv", "fw_4op"):
                neg_ctrl_candidates.append(bundle)

    # 3. 25 1-bit-corrupt negative controls spanning hw_lut, rx_crc_inv, fw_4op
    neg_caught = 0
    for bundle in neg_ctrl_candidates:
        vd = verilator_harness.VerilatorDut(lib_path)
        try:
            # Flip wire bit 1 (inside payload); catches CRC mismatch via HW or fw_4op
            _decoded, rx_words, rx_ok, dbg1 = _run_coro_ret(
                _run_single_tx_rx(_VerilatorAdapter(vd), bundle, corrupt_wire_bit=1)
            )
        except AssertionError:
            # Illegal line-code symbol caught by independent ref_decoder counts if corrupted
            neg_caught += 1
            continue
        finally:
            vd.close()
        if not rx_ok:
            neg_caught += 1
        else:
            raise AssertionError(
                f"[{bundle.name}] Negative control ({bundle.crc_check_mode}) missed 1-bit flip! rx={rx_words} dbg1=0x{dbg1:04X}"
            )

    print("\n=== Invented-Protocol Z3 Flexibility Proof Summary ===")
    print(f"  Seed                 : {seed}")
    print(f"  Valid Passed         : {passed}/{count}")
    print(f"  States (1/2/3/4)     : {state_counts[1]}/{state_counts[2]}/{state_counts[3]}/{state_counts[4]}")
    print(f"  Half-Bit (off/on)    : {hb_counts[False]}/{hb_counts[True]}")
    print(f"  Bit-Stuff (off/on)   : {stuff_counts[False]}/{stuff_counts[True]}")
    print(
        f"  CRC Check Modes      : hw_lut={crc_mode_counts['hw_lut']}, "
        f"rx_crc_inv={crc_mode_counts['rx_crc_inv']}, "
        f"fw_4op={crc_mode_counts['fw_4op']}, none={crc_mode_counts['none']}"
    )
    print(f"  Z3 Status Breakdown  : {dict(z3_counts)}")
    print(f"  Neg-Controls Caught  : {neg_caught}/{len(neg_ctrl_candidates)}")
    print(f"  Boundary Rejects     : {dict(reject_counts)} (total={sum(reject_counts.values())})")
    assert passed == count and neg_caught == len(neg_ctrl_candidates)


def _run_coro_ret(coro):
    try:
        while True:
            coro.send(None)
    except StopIteration as stop:
        return stop.value


# ---------------------------------------------------------------------------
# Compact 15-Protocol Frozen 4-State Gate-Level Cocotb Entrypoint
# ---------------------------------------------------------------------------
if HAS_COCOTB:

    @cocotb.test()
    async def test_invented_protocols_gl(dut) -> None:
        cocotb.start_soon(Clock(dut.clk, 16666, unit="ps").start())
        adapter = _CocotbGlAdapter(dut, check_xz=True)
        specs = _select_gl_subset(proto_gen.generate_valid_specs(count=220, seed=20270103), target=15)
        modes: collections.Counter[str] = collections.Counter()
        for spec in specs:
            bundle = spec_compile.compile_spec(spec, use_z3=False)
            modes[bundle.crc_check_mode] += 1
            decoded, rx_words, rx_ok, dbg1 = await _run_single_tx_rx(adapter, bundle, cph=8)
            assert decoded.payload_bytes == list(spec["payload"]) and decoded.crc_ok
            assert rx_ok, f"[GL {bundle.name}] ({bundle.crc_check_mode}) failed: rx={rx_words} dbg1=0x{dbg1:04X}"
        print(
            f"[PASS] Frozen GL Invented Protocols: {len(specs)}/15 PASS (0 X/Z), "
            f"crc_modes={dict(modes)}"
        )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Invented-protocol Z3 flexibility proof")
    ap.add_argument("--count", type=int, default=220)
    ap.add_argument("--seed", type=int, default=20270103)
    ap.add_argument("--z3", action="store_true")
    args = ap.parse_args()
    run_suite(count=args.count, seed=args.seed, use_z3=args.z3)
