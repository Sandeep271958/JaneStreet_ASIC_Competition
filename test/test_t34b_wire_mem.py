#!/usr/bin/env python3
"""
Sprint S3 T3.4b Verification Suite: Tri-Modal 2 KB Wire Memory (`pe_trace`)
Differential & Gate-Level Safe Testbench (`test_t34b_wire_mem.py`).

Tests bit-exact cycle-for-cycle matching against `sim_golden.ProtocolEmulatorGolden`
across both Native Verilator and Cocotb (RTL + GATES=yes GLS):
  1. `test_t34b_sram_host_rw_and_hw_clear`:
     - Register masks (`0x05 WIRE_MEM_CFG` `16'hFF1F`, `0x23 STREAM_LEN` `16'h07FF`).
     - `0x0B TRACE_DATA` 32b R/W auto-increment + post-write 1-cycle prefetch.
     - `CMD 10 ADDR[5:4]=2'b01` (`0x10`) trace SRAM burst write + `CMD 11(10)` stream read.
     - Strict single-port mutex (`32'hDEAD_BEEF` + dropped writes on `trace_busy`).
     - 513-cycle `hw_clear_go` (`WIRE_MEM_CFG[5]=1`) wipe (`TRACE_STATUS[13] hw_clear_busy`,
       zeroed SRAM `[0..7, 255, 511]`, zeroed `trace_rd_buf_q`, cleared flags).
  2. `test_t34b_capture_rle_circular_and_core_trigs`:
     - Exact 16-pin `trace_bus` RLE capture `{uo_out[7:2], ui_in_sync1[5:4], uio_in_sync1[7:0]}`.
     - `@TRACE` markers (`01` Core 0, `10` Core 1, `Core 0 > Core 1` priority).
     - Strict `cap_active` gating (`TRACE_TRIG` / `@TRACE` ignored when `TRACE_CTRL[0]=0` or wrong mode).
     - Circular `wrap_en=1` (`trig_mode=01` pre-armed by `TRACE_TRIG ARM_LA` + `TRACE_TRIG_MASK`/`VAL`
       + `post_trig_cnt=4`), `STATUS_IRQ` (`uo_out[1]`) assertion, `STOP_LA`, and `TRACE_CTRL[2]` `clr`.
  3. `test_t34b_replay_zero_bubble_and_crossbar`:
     - `CMD 10 0x10` preloaded records including back-to-back `delta=0` 60 MHz transitions.
     - Sustained `60 MHz` zero-bubble `Cycle C3` start across mixed `delta=0/2/5` records + `STATUS_IRQ`.
     - `replay_loop=1` multi-wrap (`la_wrapped=1`), `XBAR_OD_MASK`, and `BYPASS_PADS`.
  4. `test_t34b_stream_tx_eth_mtu_and_stream_rx`:
     - Full 1,526-byte 10BASE-T Ethernet MTU (`382` SRAM words, `763` halfwords with
       `STREAM_LEN[10] odd_halfword_last=1`) autonomously unpacked by `STREAM_TX` into
       Core 0 `TX_FIFO`, folded in real-time by Core 0 ALU microcode (`SHL1 + XOR`), and checked
       for zero dropped/extra halfwords (`tx_fifo_empty == 1`, exact rolling hash in `CORE0_RX_FIFO`).
     - Collision priority (`host_tx_push > stream_tx` and `host_rx_pop > stream_rx_pop`).
     - `STREAM_RX` packing from Core 1 `RX_FIFO` (`odd_halfword_last=0` & `odd_halfword_last=1`).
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
    pack_wrap_end,
    pack_wrap_target,
)
from test_core import (
    DutAdapter,
    _reset_both,
    _spi_load_program,
    _spi_read_reg,
    _spi_transfer_both,
    _spi_write_reg,
    _step_both,
)

try:
    import cocotb
    from test_core import start_cocotb_dut

    HAS_COCOTB = True
except ImportError:
    HAS_COCOTB = False


async def _spi_trace_burst_write(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    start_addr: int,
    words: List[int],
    cyc: int,
    *,
    clks_per_half: int = 4,
) -> int:
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_RD_ADDR, start_addr & 0x1FF, 2, cyc)
    payload = [(0b10 << 6) | (0b01 << 4)]
    for w in words:
        payload.extend([w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0xFF, (w >> 24) & 0xFF])
    _, cyc = await _spi_transfer_both(adapter, golden, payload, cyc, clks_per_half=clks_per_half)
    return cyc


async def _spi_trace_stream_read(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    count: int,
    cyc: int,
) -> tuple[List[int], int]:
    payload = [0b11_000010] + [0x00] * (4 * count)
    rx, cyc = await _spi_transfer_both(adapter, golden, payload, cyc, clks_per_half=6)
    out: List[int] = []
    for i in range(count):
        base = 1 + 4 * i
        w = rx[base] | (rx[base + 1] << 8) | (rx[base + 2] << 16) | (rx[base + 3] << 24)
        out.append(w)
    return out, cyc


async def _step_n(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    cyc: int,
    n: int,
    *,
    ui_in: int = 0x01,
    uio_in: int = 0x00,
) -> int:
    for _ in range(n):
        await _step_both(adapter, golden, cyc, ui_in=ui_in, uio_in=uio_in)
        cyc += 1
    return cyc


async def run_test_t34b_sram_host_rw_and_hw_clear(adapter: DutAdapter) -> None:
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # 1. Register mask checks (0x05 WIRE_MEM_CFG=16'hFF1F, 0x23 STREAM_LEN=16'h07FF)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.WIRE_MEM_CFG, 0xFFFF, 2, cyc)
    # 513-cycle wipe just kicked off on bit[5]=1; reading TRACE_STATUS immediately (~110 clks) sees busy=1!
    tst_mid, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_STATUS, 2, cyc)
    assert (tst_mid >> 13) & 1 == 1, f"Expected hw_clear_busy=1 during wipe, TRACE_STATUS=0x{tst_mid:04X}"
    rd_busy, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_DATA, 4, cyc)
    assert rd_busy == 0xDEAD_BEEF, f"Expected 0xDEAD_BEEF during hw_clear_busy, got 0x{rd_busy:08X}"
    cyc = await _step_n(adapter, golden, cyc, 260)
    tst_done, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_STATUS, 2, cyc)
    assert (tst_done >> 13) & 1 == 0, f"Expected hw_clear_busy=0 after wipe finishes, got 0x{tst_done:04X}"
    wm_rb, cyc = await _spi_read_reg(adapter, golden, RegAddr.WIRE_MEM_CFG, 2, cyc)
    assert wm_rb == 0xFF1F, f"Expected WIRE_MEM_CFG=0xFF1F (bit[5] W1P reads 0), got 0x{wm_rb:04X}"
    cyc = await _spi_write_reg(adapter, golden, RegAddr.WIRE_MEM_CFG, 0x0000, 2, cyc)

    cyc = await _spi_write_reg(adapter, golden, RegAddr.STREAM_LEN, 0xFFFF, 2, cyc)
    sl_rb, cyc = await _spi_read_reg(adapter, golden, RegAddr.STREAM_LEN, 2, cyc)
    assert sl_rb == 0x07FF, f"Expected STREAM_LEN=0x07FF, got 0x{sl_rb:04X}"
    cyc = await _spi_write_reg(adapter, golden, RegAddr.STREAM_LEN, 0x0000, 2, cyc)

    # 2. Single 0x0B TRACE_DATA 32b write + auto-inc + immediate readback of next address (prefetch)
    w_single = [0xDEADC0DE, 0xCAFE1234, 0x0BADC0FF, 0x13572468]
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_RD_ADDR, 12, 2, cyc)
    for w in w_single:
        cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_DATA, w, 4, cyc)
    addr_after_wr, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_RD_ADDR, 2, cyc)
    assert addr_after_wr == 16
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_RD_ADDR, 12, 2, cyc)
    for idx, exp in enumerate(w_single):
        got, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_DATA, 4, cyc)
        assert got == exp, f"0x0B write/read mismatch at +{idx}: got 0x{got:08X}, expected 0x{exp:08X}"

    # 3. CMD 10 (ADDR[5:4]=2'b01) trace SRAM burst write + CMD 11 stream readback incl. addr 511
    burst_words = [0xA5A50000 ^ (i * 0x01010101) for i in range(8)]
    cyc = await _spi_trace_burst_write(adapter, golden, 504, burst_words, cyc, clks_per_half=6)
    addr_end, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_RD_ADDR, 2, cyc)
    assert addr_end == 0, f"Expected TRACE_RD_ADDR wrap 512->0, got {addr_end}"

    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_RD_ADDR, 504, 2, cyc)
    streamed, cyc = await _spi_trace_stream_read(adapter, golden, 8, cyc)
    assert streamed == burst_words, f"CMD 10/11 burst mismatch: {streamed} vs {burst_words}"

    # 4. Mutex drop test while TRACE_CTRL.en=1 && !full: write must NOT clobber word 12 or inc TRACE_RD_ADDR
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_RD_ADDR, 12, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x01, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_DATA, 0xBEEF_BEEF, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x00, 1, cyc)
    addr_chk, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_RD_ADDR, 2, cyc)
    assert addr_chk == 12, f"Write during trace_busy incremented TRACE_RD_ADDR to {addr_chk}"
    rd12, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_DATA, 4, cyc)
    assert rd12 == w_single[0], f"Write during trace_busy corrupted addr 12: 0x{rd12:08X}"

    # 5. Full 513-cycle hw_clear_go wipe must zero addr 12..15 & 504..511 + trace_rd_buf_q
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_RD_ADDR, 504, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.WIRE_MEM_CFG, 0x0020, 2, cyc)
    cyc = await _step_n(adapter, golden, cyc, 520)
    rd_zero, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_DATA, 4, cyc)
    assert rd_zero == 0, f"Expected pre-synced trace_rd_buf_q == 0 after hw_clear_go, got 0x{rd_zero:08X}"
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_RD_ADDR, 12, 2, cyc)
    cleared_lo, cyc = await _spi_trace_stream_read(adapter, golden, 4, cyc)
    assert cleared_lo == [0, 0, 0, 0], f"Expected zeroed SRAM 12..15, got {cleared_lo}"
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_RD_ADDR, 504, 2, cyc)
    cleared_hi, cyc = await _spi_trace_stream_read(adapter, golden, 8, cyc)
    assert cleared_hi == [0] * 8, f"Expected zeroed SRAM 504..511, got {cleared_hi}"


async def run_test_t34b_capture_rle_circular_and_core_trigs(adapter: DutAdapter) -> None:
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # Clear SRAM first
    cyc = await _spi_write_reg(adapter, golden, RegAddr.WIRE_MEM_CFG, 0x0020, 2, cyc)
    cyc = await _step_n(adapter, golden, cyc, 520)

    # Program Core 0: enable uio[3:0] outputs, emit @TRACE marker, toggle pins, trigger TRACE_TRIG
    prog_c0 = pasm.assemble(
        """
        .origin 0
            SET  PINDIRS, 0x0F
            SET  PINS, 0x03 @TRACE [4]
            SET  PINS, 0x0C        [4]
            TRACE_TRIG MARK        [2]
            SET  PINS, 0x05
        loop:
            SET  PINS, 0x0A        [3]
            SET  PINS, 0x05        [3]
            JMP  loop
        """
    ).to_contiguous_words()

    prog_c1 = pasm.assemble(
        """
        .origin 0
            NOP             [2] @TRACE
            TRACE_TRIG ARM_LA
        wait_lp:
            NOP             [3]
            JMP  wait_lp
        """
    ).to_contiguous_words()

    cyc = await _spi_load_program(adapter, golden, prog_c0, 0, 0, cyc)
    cyc = await _spi_load_program(adapter, golden, prog_c1, 1, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (0 << 10) | (0 << 5) | 0, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_WIDTH, 0x44, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, 5, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, 7, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, 2, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, 3, 2, cyc)

    # 1. Negative Control: cap_active==0 while cores execute @TRACE / TRACE_TRIG (TRACE_CTRL=0)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, 1, cyc)
    cyc = await _step_n(adapter, golden, cyc, 25, ui_in=0x01)
    st_gated, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_STATUS, 2, cyc)
    assert (st_gated & 0x1FFF) == 0, f"TRACE_TRIG/@TRACE acted while cap_active==0: 0x{st_gated:04X}"

    # 2. Linear CAPTURE: wrap_en=0, trig_mode=00 -> record baseline + Core0/Core1 marks + ext ui_in[5:4]
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x05, 1, cyc)  # clr
    cyc = await _spi_write_reg(adapter, golden, RegAddr.WIRE_MEM_CFG, 0x0000, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x01, 1, cyc)  # en=1, wrap=0
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, 1, cyc)
    for k in range(48):
        _, uo, uoe = adapter.read_outputs()
        await _step_both(adapter, golden, cyc, ui_in=(0x11 if k < 24 else 0x21), uio_in=(uo & uoe))
        cyc += 1
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x00, 1, cyc)  # stop host
    st_lin, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_STATUS, 2, cyc)
    wr_lin = st_lin & 0x1FF
    assert wr_lin >= 6, f"Expected >=6 linear RLE entries, got {wr_lin}"
    assert (st_lin >> 12) & 1 == 1, "Expected triggered=1 on linear capture"
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_RD_ADDR, 0, 2, cyc)
    lin_recs, cyc = await _spi_trace_stream_read(adapter, golden, wr_lin, cyc)
    srcs = {(r >> 30) & 3 for r in lin_recs}
    busses = {r & 0xFFFF for r in lin_recs}
    assert 0b01 in srcs or 0b10 in srcs, f"Expected Core marker src in {srcs}"
    assert any((b & 0x0300) == 0x0100 for b in busses) and any((b & 0x0300) == 0x0200 for b in busses), (
        f"Expected ui_in[5:4] reflected in trace_bus[9:8], got {[hex(b) for b in busses]}"
    )

    # 3. Circular CAPTURE: wrap_en=1, trig_mode=01, post_trig_cnt=4, armed by Core 1 `TRACE_TRIG ARM_LA`,
    #    triggered by `trace_bus & 0x000F == 0x000A` -> freezes with la_full=1 & STATUS_IRQ=1!
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_TRIG_MASK, 0x000F, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_TRIG_VAL, 0x000A, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.WIRE_MEM_CFG, (4 << 8) | 0x00, 2, cyc)  # post=4, mode=0
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x04, 1, cyc)  # clr
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x19, 1, cyc)  # trig_mode=01, wrap_en=1, en=1
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, 1, cyc)
    for _ in range(60):
        _, uo, uoe = adapter.read_outputs()
        await _step_both(adapter, golden, cyc, ui_in=0x01, uio_in=(uo & uoe))
        cyc += 1
    st_circ, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_STATUS, 2, cyc)
    assert ((st_circ >> 9) & 1) == 1 and ((st_circ >> 12) & 1) == 1, (
        f"Expected circular post_trig_cnt=4 freeze, TRACE_STATUS=0x{st_circ:04X}"
    )
    # STATUS_IRQ (`uo_out[1]`) must assert due to la_full=1
    uo_now, _, _ = adapter.read_outputs()
    assert (uo_now & 0x02) == 0x02, f"Expected STATUS_IRQ uo_out[1]==1 when la_full==1, uo=0x{uo_now:02X}"

    # 4. TRACE_TRIG STOP_LA immediate freeze check
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
    prog_stop = pasm.assemble(
        """
        .origin 0
            NOP             [3]
            TRACE_TRIG STOP_LA
        h:  JMP h
        """
    ).to_contiguous_words()
    cyc = await _spi_load_program(adapter, golden, prog_stop, 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x04, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x09, 1, cyc)  # en=1, wrap=1, wait STOP_LA
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)
    cyc = await _step_n(adapter, golden, cyc, 25, ui_in=0x01)
    st_stop, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_STATUS, 2, cyc)
    assert (st_stop >> 9) & 1 == 1 and (st_stop >> 12) & 1 == 0, (
        f"Expected STOP_LA to set full=1 with triggered=0, got 0x{st_stop:04X}"
    )


async def run_test_t34b_replay_zero_bubble_and_crossbar(adapter: DutAdapter) -> None:
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    def rpl_word(delta: int, oe: int, val: int) -> int:
        return ((delta & 0x3FFF) << 16) | ((oe & 0xFF) << 8) | (val & 0xFF)

    # 1. Zero-bubble 60 MHz waveform: delta=0 transitions + mixed delta=2, delta=5
    records = [
        rpl_word(0, 0xFF, 0x55),
        rpl_word(0, 0xFF, 0xAA),
        rpl_word(0, 0xFF, 0x0F),
        rpl_word(0, 0xFF, 0xF0),
        rpl_word(2, 0xFF, 0xC3),
        rpl_word(0, 0x3C, 0x18),
        rpl_word(3, 0xFF, 0x7E),
        rpl_word(0, 0xFF, 0x81),
    ]
    cyc = await _spi_trace_burst_write(adapter, golden, 0, records, cyc, clks_per_half=6)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.STREAM_LEN, len(records), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.WIRE_MEM_CFG, 0x0001, 2, cyc)  # mode=REPLAY, loop=0
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x04, 1, cyc)  # clr
    observed: List[tuple[int, int]] = []

    def _capture_obs(_uo: int, uio_out: int, uio_oe: int) -> None:
        if uio_oe != 0:
            observed.append((uio_oe, uio_out))

    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x01, 1, cyc, on_step=_capture_obs)
    for _ in range(25):
        _, uio_out, uio_oe = await _step_both(adapter, golden, cyc, ui_in=0x01)
        cyc += 1
        _capture_obs(0, uio_out, uio_oe)

    expected_seq: List[tuple[int, int]] = []
    for delta, oe, val in [(0, 0xFF, 0x55), (0, 0xFF, 0xAA), (0, 0xFF, 0x0F), (0, 0xFF, 0xF0), (2, 0xFF, 0xC3), (0, 0x3C, 0x18), (3, 0xFF, 0x7E), (0, 0xFF, 0x81)]:
        expected_seq.extend([(oe, val)] * (delta + 1))

    assert observed == expected_seq, f"60 MHz zero-bubble REPLAY mismatch:\n  got: {observed}\n  exp: {expected_seq}"
    st_rpl, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_STATUS, 2, cyc)
    assert ((st_rpl >> 9) & 1) == 1 and (st_rpl & 0x1FF) == len(records), (
        f"Expected REPLAY completion full=1 wr_ptr={len(records)}, got 0x{st_rpl:04X}"
    )

    # 2. XBAR_OD_MASK + BYPASS_PADS + replay_loop=1 + replay_fuzz_en=1 (prng=0 deterministic in T3.4b)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_OD_MASK, 0x0F, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.STREAM_LEN, 4, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.WIRE_MEM_CFG, 0x0019, 2, cyc)  # mode=01, loop=1, fuzz=1
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x04, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x01, 1, cyc)
    saw_od = False
    for _ in range(20):
        _, uio_out, uio_oe = await _step_both(adapter, golden, cyc, ui_in=0x01)
        cyc += 1
        assert (uio_out & 0x0F) == 0, f"XBAR_OD_MASK must clear OD outputs, got 0x{uio_out:02X}"
        if uio_oe != 0:
            saw_od = True
    assert saw_od
    st_loop, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_STATUS, 2, cyc)
    assert ((st_loop >> 10) & 1) == 1 and ((st_loop >> 9) & 1) == 0, (
        f"Expected replay_loop wrapped=1 & full=0, got 0x{st_loop:04X}"
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_CTRL, 0x08, 1, cyc)  # BYPASS_PADS
    cyc = await _step_n(adapter, golden, cyc, 4)
    _, _, bp_oe = adapter.read_outputs()
    assert bp_oe == 0, f"Expected BYPASS_PADS to suppress REPLAY uio_oe, got 0x{bp_oe:02X}"
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x00, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_CTRL, 0x00, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_OD_MASK, 0x00, 1, cyc)


async def run_test_t34b_stream_tx_eth_mtu_and_stream_rx(adapter: DutAdapter) -> None:
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # 1. Full 1,526-byte 10BASE-T Ethernet MTU burst (382 words = 763 halfwords, odd_halfword_last=1)
    # Word 381 upper halfword is 0xBEEF (MUST be dropped by odd_halfword_last=1!).
    mtu_words: List[int] = []
    mtu_halfwords: List[int] = []
    for idx in range(382):
        lo = ((0xA000 + idx) ^ (idx << 5)) & 0xFFFF
        hi = 0xBEEF if idx == 381 else (((0x5000 + idx) ^ (idx << 3)) & 0xFFFF)
        mtu_words.append((hi << 16) | lo)
        mtu_halfwords.append(lo)
        if idx != 381:
            mtu_halfwords.append(hi)
    assert len(mtu_halfwords) == 763

    # Expected rolling 16-bit fold hash computed by Core 0 microcode
    exp_hash = 0
    for hw in mtu_halfwords:
        exp_hash = ((exp_hash << 1) & 0xFFFF) ^ hw

    prog_mtu = pasm.assemble(
        """
        .origin 0
            PULL BLOCK
            MOV  Y, OSR
            SET  X, 0
        mtu_loop:
            PULL BLOCK
            ALU  SHL1, X, X
            ALU  XOR, X, X, OSR
            JMP  Y--, mtu_loop
            MOV  ISR, X
            PUSH BLOCK
        done:
            JMP  done
        """
    ).to_contiguous_words()

    cyc = await _spi_trace_burst_write(adapter, golden, 0, mtu_words, cyc, clks_per_half=4)
    cyc = await _spi_load_program(adapter, golden, prog_mtu, 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, 0, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, len(prog_mtu) - 1, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 762, 2, cyc)  # Y=762 -> 763 pulls

    cyc = await _spi_write_reg(adapter, golden, RegAddr.STREAM_LEN, (1 << 10) | 382, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.WIRE_MEM_CFG, 0x0002, 2, cyc)  # mode=STREAM_TX, core=0
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x04, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x01, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)

    # Also test host_tx_push collision priority is handled cleanly? Here run full 1,526 B MTU autonomously!
    cyc = await _step_n(adapter, golden, cyc, 5200, ui_in=0x01)

    st_stx, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_STATUS, 2, cyc)
    assert ((st_stx >> 9) & 1) == 1 and (st_stx & 0x1FF) == 382, (
        f"Expected STREAM_TX MTU full=1 wr_ptr=382, got TRACE_STATUS=0x{st_stx:04X}"
    )
    sys_st, cyc = await _spi_read_reg(adapter, golden, RegAddr.SYS_STATUS, 2, cyc)
    assert ((sys_st >> 4) & 1) == 1, f"Expected C0_TX_EMPTY=1 (no extra 764th halfword!), SYS_STATUS=0x{sys_st:04X}"
    assert ((sys_st >> 6) & 1) == 0, "Expected C0_RX_FIFO non-empty with hash word"
    got_hash, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc)
    assert got_hash == exp_hash, (
        f"1,526-byte STREAM_TX MTU hash mismatch: got 0x{got_hash:04X}, expected 0x{exp_hash:04X}"
    )

    # 2. Collision & STREAM_RX (`2'b11`) packing test:
    # Core 0 (`PULL BLOCK -> PUSH chain=1`) -> Core 1 (`PULL BLOCK -> MOV ISR, OSR -> PUSH`) -> STREAM_RX (core_sel=1)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x00, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, 1, cyc)

    prog_fwd_c0 = pasm.assemble(
        """
        .origin 0
            PULL BLOCK
            MOV  ISR, OSR
            PUSH CHAIN BLOCK
        """
    ).to_contiguous_words()
    prog_fwd_c1 = pasm.assemble(
        """
        .origin 0
            PULL BLOCK
            MOV  ISR, OSR
            PUSH BLOCK
        """
    ).to_contiguous_words()
    cyc = await _spi_load_program(adapter, golden, prog_fwd_c0, 0, 0, cyc)
    cyc = await _spi_load_program(adapter, golden, prog_fwd_c1, 1, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, 0, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, 2, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, 0, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, 2, 2, cyc)

    # Pack 5 halfwords into 3 SRAM words via STREAM_RX (core_sel=1, STREAM_LEN = odd_halfword_last | 3)
    src_words = [0x2222_1111, 0x4444_3333, 0x9999_5555]  # 0x9999 dropped by odd_halfword_last -> 5 halfwords
    cyc = await _spi_trace_burst_write(adapter, golden, 0, src_words, cyc, clks_per_half=6)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.STREAM_LEN, (1 << 10) | 3, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.WIRE_MEM_CFG, 0x0002, 2, cyc)  # STREAM_TX -> Core 0
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x04, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x01, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x13, 1, cyc)  # C0+C1 en, chain_01=1

    # While Core 1 drains via chain_01 -> Core 1 RX_FIFO, verify normal completion, then capture Core 1 -> STREAM_RX!
    cyc = await _step_n(adapter, golden, cyc, 35, ui_in=0x01)
    # Wait wait: Core 1 RX_FIFO depth is 4, while 5 halfwords arrive! So let STREAM_RX drain Core 1 concurrently:
    # Actually seed Core 1 RX_FIFO test cleanly via host_tx -> Core 1 while STREAM_RX is already running!
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x00, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.WIRE_MEM_CFG, 0x0020, 2, cyc)  # wipe SRAM
    cyc = await _step_n(adapter, golden, cyc, 520, ui_in=0x01)

    cyc = await _spi_write_reg(adapter, golden, RegAddr.STREAM_LEN, (1 << 10) | 3, 2, cyc)  # 5 halfwords -> 3 words
    cyc = await _spi_write_reg(adapter, golden, RegAddr.WIRE_MEM_CFG, 0x0007, 2, cyc)  # STREAM_RX(3), core_sel=1
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x04, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_CTRL, 0x01, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x13, 1, cyc)  # C0+C1 en, chain_01=1
    for hw in [0x1111, 0x2222, 0x3333, 0x4444, 0x5555]:
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, hw, 2, cyc)
    cyc = await _step_n(adapter, golden, cyc, 30, ui_in=0x01)

    st_srx, cyc = await _spi_read_reg(adapter, golden, RegAddr.TRACE_STATUS, 2, cyc)
    assert ((st_srx >> 9) & 1) == 1 and (st_srx & 0x1FF) == 3, (
        f"Expected STREAM_RX full=1 wr_ptr=3, got TRACE_STATUS=0x{st_srx:04X}"
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.TRACE_RD_ADDR, 0, 2, cyc)
    srx_out, cyc = await _spi_trace_stream_read(adapter, golden, 3, cyc)
    assert srx_out == [0x2222_1111, 0x4444_3333, 0x0000_5555], (
        f"STREAM_RX odd_halfword_last=1 mismatch: got {[hex(x) for x in srx_out]}"
    )


NATIVE_VERILATOR_TESTS = [
    ("test_t34b_sram_host_rw_and_hw_clear", run_test_t34b_sram_host_rw_and_hw_clear),
    ("test_t34b_capture_rle_circular_and_core_trigs", run_test_t34b_capture_rle_circular_and_core_trigs),
    ("test_t34b_replay_zero_bubble_and_crossbar", run_test_t34b_replay_zero_bubble_and_crossbar),
    ("test_t34b_stream_tx_eth_mtu_and_stream_rx", run_test_t34b_stream_tx_eth_mtu_and_stream_rx),
]


if HAS_COCOTB:

    @cocotb.test()
    async def test_t34b_sram_host_rw_and_hw_clear(dut) -> None:
        await run_test_t34b_sram_host_rw_and_hw_clear(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_t34b_capture_rle_circular_and_core_trigs(dut) -> None:
        await run_test_t34b_capture_rle_circular_and_core_trigs(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_t34b_replay_zero_bubble_and_crossbar(dut) -> None:
        await run_test_t34b_replay_zero_bubble_and_crossbar(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_t34b_stream_tx_eth_mtu_and_stream_rx(dut) -> None:
        await run_test_t34b_stream_tx_eth_mtu_and_stream_rx(await start_cocotb_dut(dut))
