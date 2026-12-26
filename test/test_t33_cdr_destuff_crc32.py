#!/usr/bin/env python3
"""
Sprint S3 T3.3 Verification Suite: Signed-Trim Edge-Resync RX CDR,
Hardware RX Bit-Destuffer (`stuff_err`), and Symmetric TX+RX CRC-5/8/15/16/32
(`crc_mismatch`) (`test_t33_cdr_destuff_crc32.py`).

Tests differentially against `sim_golden.ProtocolEmulatorGolden` across both
Native Verilator and Cocotb:
  1. `test_t33_uart_rx_cdr_skew`: 10-byte back-to-back UART 8N1 RX surviving
     +3.0% and -3.0% clock skew (`>= +-2.5%`), plus negative control with
     `cdr_en=0` proving unassisted RX fails.
  2. `test_t33_usb_ls_rx_cdr_destuff_crc16`: Full USB LS RX (NRZI 4-state RX LUT
     + HW RX destuff `N=6, pol=0` + HW RX CRC-16 + edge-resync CDR) over an
     all-ones stress payload at +3.0% and -3.0% skew, verifying destuffed
     `RX_FIFO` bytes, `0xB001` USB magic residue, and `stuff_err == line_err == 0`.
  3. `test_t33_manchester_rx_cdr_skew`: IEEE Manchester RX (`half_bit_en=1`
     mid-bit lock with boundary edge blanking) recovering 8 bytes across +3.0%
     and -3.0% skew with `line_err == 0`.
  4. `test_t33_rx_destuff_can_and_stuff_err`: CAN 2.0B (`N=5, pol=1`, `rx_fsm_en=0`)
     destuffing including consecutive opposite-polarity stuffs (`00000[1]1111[0]`),
     plus deliberate stuff-violation injection asserting `C0_DBG_STATUS[10]`
     (`stuff_err`) and `SYS_STATUS[15]` (`any_core_err`).
  5. `test_t33_symmetric_tx_rx_crc_all_5_widths`: TX (`dir=0`) and RX (`dir=1`)
     HW CRC across all 5 widths (`5, 8, 15, 16, 32`) including IEEE 802.3
     Ethernet CRC-32 (`0x04C11DB7`), `MOV CRC` / `MOV CRC_HI`, `0xDEBB20E3` /
     `0x00000000` residue, and 1-bit error flagging `C0_DBG_STATUS[15]` (`crc_mismatch`).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Sequence, Tuple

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


def _gen_skewed_pin_samples(
    wire_bits: Sequence[int],
    nominal_bit_clks: float,
    skew_pct: float,
    idle_val: int,
    tail_bits: int = 4,
) -> List[int]:
    """Synthesize a clocked external bit waveform drifted by `skew_pct`."""
    tx_period = nominal_bit_clks / (1.0 + (skew_pct / 100.0))
    total_bits = len(wire_bits) + tail_bits
    total_clks = int(round(total_bits * tx_period)) + 4
    samples: List[int] = []
    for c in range(total_clks):
        idx = int(c / tx_period)
        samples.append((wire_bits[idx] & 1) if idx < len(wire_bits) else (idle_val & 1))
    return samples


def _build_uart_bits(payload: Sequence[int]) -> List[int]:
    bits: List[int] = []
    for byte in payload:
        bits.append(0)  # Start bit
        for i in range(8):
            bits.append((byte >> i) & 1)
        bits.append(1)  # Stop bit
    return bits


def _stuff_bits_sw(bits: Sequence[int], n: int, pol: int) -> List[int]:
    out: List[int] = []
    cnt = 0
    last = 0
    for b in bits:
        b &= 1
        out.append(b)
        if pol == 0:
            if b == 1:
                cnt += 1
                if cnt >= n:
                    out.append(0)
                    cnt = 0
            else:
                cnt = 0
        else:
            if cnt == 0 or b != last:
                cnt = 1
                last = b
            else:
                cnt += 1
                if cnt >= n:
                    sb = b ^ 1
                    out.append(sb)
                    last = sb
                    cnt = 1
    return out


def _encode_nrzi(bits: Sequence[int], init_level: int = 0) -> List[int]:
    """USB NRZI: bit 0 toggles level, bit 1 holds level."""
    lvl = init_level & 1
    out: List[int] = []
    for b in bits:
        if (b & 1) == 0:
            lvl ^= 1
        out.append(lvl)
    return out


def _encode_manchester_ieee(bits: Sequence[int]) -> List[int]:
    """IEEE 802.3 Manchester (half-bit sequence): 0 -> 1 then 0; 1 -> 0 then 1."""
    out: List[int] = []
    for b in bits:
        if (b & 1) == 0:
            out.extend([1, 0])
        else:
            out.extend([0, 1])
    return out


async def _drive_wait_avoid_zero(
    adapter: DutAdapter, golden: ProtocolEmulatorGolden, cyc: int, pin_val: int, wait_pc: int = 1
) -> int:
    """Idle until Core 0 has reached `wait_pc` and its `div_cnt` is comfortably non-zero."""
    uio_in = pin_val & 1
    while golden.cores[0].pc < wait_pc or not golden.cores[0].stalled or golden.cores[0].div_cnt in (0, 1, 2):
        await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=uio_in)
        cyc += 1
    return cyc


async def _spi_xfer_with_wire(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    tx_bytes: Sequence[int],
    cyc: int,
    samples: Sequence[int],
    sample_idx: int,
    idle_val: int,
) -> Tuple[List[int], int, int]:
    """Execute Mode 0 SPI transfer while continuously driving `uio_in` from `samples`."""

    def _cur_uio(idx: int) -> int:
        return (samples[idx] & 1) if idx < len(samples) else (idle_val & 1)

    for _ in range(6):
        await _step_both(adapter, golden, cyc, ui_in=0b000, uio_in=_cur_uio(sample_idx))
        cyc += 1
        sample_idx += 1

    rx_bytes: List[int] = []
    for b in tx_bytes:
        rx_b = 0
        for bit in range(7, -1, -1):
            mosi = (b >> bit) & 1
            uo = 0
            for _ in range(6):
                uo, _, _ = await _step_both(adapter, golden, cyc, ui_in=(mosi << 2), uio_in=_cur_uio(sample_idx))
                cyc += 1
                sample_idx += 1
            rx_b = (rx_b << 1) | (uo & 1)
            for _ in range(6):
                await _step_both(adapter, golden, cyc, ui_in=(mosi << 2) | 0b010, uio_in=_cur_uio(sample_idx))
                cyc += 1
                sample_idx += 1
        rx_bytes.append(rx_b)

    for _ in range(6):
        await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=_cur_uio(sample_idx))
        cyc += 1
        sample_idx += 1
    return rx_bytes, cyc, sample_idx


async def _spi_read_reg_with_wire(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    addr: int,
    width_bytes: int,
    cyc: int,
    samples: Sequence[int],
    sample_idx: int,
    idle_val: int,
) -> Tuple[int, int, int]:
    rx, cyc, sample_idx = await _spi_xfer_with_wire(
        adapter, golden, [addr & 0x3F] + [0x00] * width_bytes, cyc, samples, sample_idx, idle_val
    )
    val = 0
    for i in range(width_bytes):
        val |= rx[1 + i] << (8 * i)
    return val, cyc, sample_idx


async def _spi_write_reg_with_wire(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    addr: int,
    val: int,
    width_bytes: int,
    cyc: int,
    samples: Sequence[int],
    sample_idx: int,
    idle_val: int,
) -> Tuple[int, int]:
    payload = [0x40 | (addr & 0x3F)] + [(val >> (8 * i)) & 0xFF for i in range(width_bytes)]
    _, cyc, sample_idx = await _spi_xfer_with_wire(
        adapter, golden, payload, cyc, samples, sample_idx, idle_val
    )
    return cyc, sample_idx


async def _run_wire_and_collect_bytes(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    cyc: int,
    samples: Sequence[int],
    idle_val: int,
    halt_after_idx: int | None = None,
) -> Tuple[List[int], int]:
    """Stream `samples` onto `uio_in[0]` while draining RX FIFO; optionally halt Core 0 seamlessly."""
    # Writing SYS_CTRL (2 bytes) at clks_per_half=6 takes (6 + 16*12 + 6) = 204 clocks;
    # the register commits on the final rising_sclk (8 clocks before the end of _spi_xfer_with_wire).
    halt_start_idx = (halt_after_idx - 190) if halt_after_idx is not None else None
    rx_bytes: List[int] = []
    idx = 0
    halted = False
    while idx < len(samples):
        if halt_start_idx is not None and not halted and idx >= halt_start_idx:
            cyc, idx = await _spi_write_reg_with_wire(
                adapter, golden, RegAddr.SYS_CTRL, 0x00, 1, cyc, samples, idx, idle_val
            )
            halted = True
            break
        if len(golden.cores[0].rx_fifo) >= 2 and (halt_start_idx is None or idx + 310 < halt_start_idx):
            w, cyc, idx = await _spi_read_reg_with_wire(
                adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc, samples, idx, idle_val
            )
            rx_bytes.append((w >> 8) & 0xFF)
        else:
            await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=samples[idx])
            cyc += 1
            idx += 1
    return rx_bytes, cyc


async def run_test_t33_uart_rx_cdr_skew(adapter: DutAdapter) -> None:
    """10-byte back-to-back UART 8N1 RX at +3.0% and -3.0% skew (+ cdr_en=0 negative ctrl)."""
    uart_prog = pasm.assemble(
        """
        .origin 0
            WAIT  1 PIN 0
        .wrap_target
        start:
            WAIT  0 PIN 0
            IN    PINS, 1
            IN    PINS, 1
            IN    PINS, 1
            IN    PINS, 1
            IN    PINS, 1
            IN    PINS, 1
            IN    PINS, 1
            IN    PINS, 1
            JMP   PIN, start
        .wrap
        """
    )
    payload = [0x55, 0x00, 0xFF, 0xA5, 0x3C, 0x00, 0xFF, 0x81, 0x7E, 0x4A]
    wire_bits = _build_uart_bits(payload)

    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    for skew_pct, cdr_on in [(+3.0, True), (-3.0, True), (+3.0, False)]:
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
        cyc = await _spi_load_program(adapter, golden, uart_prog.to_contiguous_words(), 0, 0, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 60, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 60, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 0, 2, cyc)
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_WRAP_TARGET,
            pack_wrap_target(uart_prog.wrap_target, jmp_pin=0, cdr_en=cdr_on),
            2,
            cyc,
        )
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(uart_prog.wrap_end, 0), 2, cyc)
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_SHIFT_CTRL,
            (1 << 13) | (1 << 11) | (8 << 5) | 16,
            2,
            cyc,
        )
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_PLSE_CFG,
            pack_plse_cfg(tx_fsm_en=False, rx_fsm_en=False, cdr_edge_mode=0),
            2,
            cyc,
        )
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_FILT, 0x00, 1, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)

        cyc = await _drive_wait_avoid_zero(adapter, golden, cyc, pin_val=1, wait_pc=1)
        samples = _gen_skewed_pin_samples(wire_bits, nominal_bit_clks=60.0, skew_pct=skew_pct, idle_val=1, tail_bits=3)
        rx_bytes, cyc = await _run_wire_and_collect_bytes(adapter, golden, cyc, samples, idle_val=1)
        while golden.cores[0].rx_fifo:
            w, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc)
            rx_bytes.append((w >> 8) & 0xFF)

        if cdr_on:
            assert rx_bytes == payload, (
                f"UART RX CDR ({skew_pct:+.1f}% skew) mismatch: got {[hex(x) for x in rx_bytes]}, exp {[hex(x) for x in payload]}"
            )
        else:
            assert rx_bytes != payload, "Negative control (cdr_en=0 at +3.0% skew) unexpectedly decoded all 10 bytes!"


async def run_test_t33_usb_ls_rx_cdr_destuff_crc16(adapter: DutAdapter) -> None:
    """Full USB LS RX (NRZI + HW destuff N=6 + HW CRC-16 + CDR) across +-3.0% skew."""
    rx_prog = pasm.assemble(
        """
        .origin 0
            SET   PLSE, 0b01000
            WAIT  1 PIN 0
            NOP
            NOP
            NOP
            NOP
            NOP
            NOP
            SET   PLSE, 0b01011
        .wrap_target
            IN    PINS, 1
        .wrap
        """
    )

    payload = [0xFF, 0xFC, 0x3F, 0xA5, 0xFF, 0xFF, 0x5A, 0x0F]
    payload_bits = [(b >> i) & 1 for b in payload for i in range(8)]
    fcs = compute_crc_reference(payload_bits, 0x8005, 0xFFFF, 16, reflect=True, xor_out=0xFFFF)
    fcs_bits = [(fcs >> i) & 1 for i in range(16)]
    frame_stuffed = _stuff_bits_sw(payload_bits + fcs_bits, n=6, pol=0)
    sync_bits = [0, 0, 0, 0, 0, 0, 0, 1]  # SYNC 0x80 LSB-first -> K J K J K J K K
    nrzi_wire = _encode_nrzi(sync_bits + frame_stuffed, init_level=0)

    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    for skew_pct in (+3.0, -3.0):
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
        cyc = await _spi_load_program(adapter, golden, rx_prog.to_contiguous_words(), 0, 0, cyc)
        spec, cyc = await _spi_load_fsm_lut(adapter, golden, 0, "nrzi", cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 40, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 40, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 0, 2, cyc)
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_WRAP_TARGET,
            pack_wrap_target(rx_prog.wrap_target, cdr_en=True),
            2,
            cyc,
        )
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(rx_prog.wrap_end, 0), 2, cyc)
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_SHIFT_CTRL,
            (1 << 15) | (1 << 13) | (1 << 11) | (8 << 5) | 16,
            2,
            cyc,
        )
        p_usb, i_usb, r_usb = host_align_crc(0x8005, 0xFFFF, 16, reflect=True, residue=0xB001)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_POLY, p_usb, 4, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_INIT, i_usb, 4, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_CRC_VAL, r_usb, 4, cyc)
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_PLSE_CTRL,
            pack_crc_ctrl(en=True, reflect=True, reset=True, direction=1),
            1,
            cyc,
        )
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_PLSE_CFG,
            pack_plse_cfg(
                tx_fsm_en=False,
                stuff_n=6,
                stuff_pol=0,
                rx_fsm_en=True,
                half_bit_en=spec.half_bit_en,
                init_state=spec.init_state,
                cdr_edge_mode=0,
                rx_init_st=1,
            ),
            2,
            cyc,
        )
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_FILT, 0x00, 1, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)

        cyc = await _drive_wait_avoid_zero(adapter, golden, cyc, pin_val=0, wait_pc=1)
        samples = _gen_skewed_pin_samples(nrzi_wire, nominal_bit_clks=40.0, skew_pct=skew_pct, idle_val=0, tail_bits=2)
        # Halt core cleanly right after final bit center (bit len-1 -> -0.5 + 0.3 bit margin)
        halt_idx = int(round((len(nrzi_wire) - 0.1) * (40.0 / (1.0 + skew_pct / 100.0))))
        rx_bytes, cyc = await _run_wire_and_collect_bytes(
            adapter, golden, cyc, samples, idle_val=0, halt_after_idx=halt_idx
        )
        while golden.cores[0].rx_fifo:
            w, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc)
            rx_bytes.append((w >> 8) & 0xFF)

        exp_all = payload + [fcs & 0xFF, (fcs >> 8) & 0xFF]
        assert rx_bytes[:10] == exp_all, (
            f"USB LS RX ({skew_pct:+.1f}% skew) mismatch: got {[hex(x) for x in rx_bytes]}, exp {[hex(x) for x in exp_all]}"
        )
        crc_res, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_CRC_VAL, 4, cyc)
        dbg0, cyc = await _spi_read_reg(adapter, golden, RegAddr.C0_DBG_STATUS, 2, cyc)
        assert crc_res == 0x0000_B001, (
            f"Expected USB-16 magic residue 0xB001 at {skew_pct:+.1f}%, got 0x{crc_res:08X}"
        )
        assert ((dbg0 >> 10) & 1) == 0, f"Unexpected stuff_err in USB LS RX: C0_DBG=0x{dbg0:04X}"
        assert ((dbg0 >> 11) & 1) == 0, f"Unexpected line_err in USB LS RX: C0_DBG=0x{dbg0:04X}"


async def run_test_t33_manchester_rx_cdr_skew(adapter: DutAdapter) -> None:
    """IEEE Manchester RX (`half_bit_en=1` mid-bit lock) recovering 8 bytes across +-3.0% skew."""
    rx_prog = pasm.assemble(
        """
        .origin 0
            SET   PLSE, 0b01000
            WAIT  1 PIN 0       ; idle is 0 -> wakes on end of SOF bit '1'
            SET   PLSE, 0b01000 ; runs during dummy '0' bit -> cleanly zeroes rx_phase_cnt before preamble
        .wrap_target
            IN    PINS, 1
        .wrap
        """
    )

    sof_dummy = [1, 0]
    preamble = [(0xAA >> i) & 1 for i in range(8)]
    payload = [0x00, 0xFF, 0xB4, 0x9A, 0x55, 0xAA, 0x0F, 0xF0]
    payload_bits = [(b >> i) & 1 for b in payload for i in range(8)]
    half_bits = _encode_manchester_ieee(sof_dummy + preamble + payload_bits)

    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    for skew_pct in (+3.0, -3.0):
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
        cyc = await _spi_load_program(adapter, golden, rx_prog.to_contiguous_words(), 0, 0, cyc)
        spec, cyc = await _spi_load_fsm_lut(adapter, golden, 0, "manchester_ieee", cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 40, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 40, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 0, 2, cyc)
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_WRAP_TARGET,
            pack_wrap_target(rx_prog.wrap_target, cdr_en=True),
            2,
            cyc,
        )
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(rx_prog.wrap_end, 0), 2, cyc)
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_SHIFT_CTRL,
            (1 << 13) | (1 << 11) | (8 << 5) | 16,
            2,
            cyc,
        )
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_PLSE_CFG,
            pack_plse_cfg(
                tx_fsm_en=False,
                rx_fsm_en=True,
                half_bit_en=True,
                init_state=spec.init_state,
                cdr_edge_mode=0,
                rx_init_st=spec.init_state,
            ),
            2,
            cyc,
        )
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_FILT, 0x00, 1, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)

        cyc = await _drive_wait_avoid_zero(adapter, golden, cyc, pin_val=0, wait_pc=1)
        samples = _gen_skewed_pin_samples(half_bits, nominal_bit_clks=20.0, skew_pct=skew_pct, idle_val=0, tail_bits=6)
        halt_idx = int(round((len(half_bits) + 0.8) * (20.0 / (1.0 + skew_pct / 100.0))))
        rx_bytes, cyc = await _run_wire_and_collect_bytes(
            adapter, golden, cyc, samples, idle_val=0, halt_after_idx=halt_idx
        )
        while golden.cores[0].rx_fifo:
            w, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc)
            rx_bytes.append((w >> 8) & 0xFF)

        exp_all = [0xAA] + payload
        assert rx_bytes[:9] == exp_all, (
            f"Manchester RX CDR ({skew_pct:+.1f}% skew) mismatch: got {[hex(x) for x in rx_bytes]}, exp {[hex(x) for x in exp_all]}"
        )
        dbg0, cyc = await _spi_read_reg(adapter, golden, RegAddr.C0_DBG_STATUS, 2, cyc)
        assert ((dbg0 >> 11) & 1) == 0, f"Unexpected line_err in Manchester RX ({skew_pct:+.1f}%): C0_DBG=0x{dbg0:04X}"


async def _drive_synced_raw_bits_exact(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    cyc: int,
    bits: Sequence[int],
    div_int: int = 4,
) -> int:
    """Release `WAIT 1 EXT_TRIG` and feed exact `len(bits)` bits into an unrolled `IN` program."""
    for _ in range(8):
        await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=bits[0])
        cyc += 1
    while not (golden.cores[0].pc == 0 and golden.cores[0].div_cnt == 0 and golden.cores[0].stalled):
        await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=bits[0])
        cyc += 1
    await _step_both(adapter, golden, cyc, ui_in=0b1001, uio_in=bits[0])
    cyc += 1
    while not (golden.cores[0].pc == 1 and golden.cores[0].div_cnt == 0):
        await _step_both(adapter, golden, cyc, ui_in=0b1001, uio_in=bits[0])
        cyc += 1
    for idx, b in enumerate(bits):
        for k in range(div_int):
            nxt_b = bits[idx + 1] if (k >= (div_int - 2) and idx + 1 < len(bits)) else b
            await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=nxt_b)
            cyc += 1
    for _ in range(4):
        await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=0)
        cyc += 1
    return cyc


def _make_unrolled_rx_prog(num_bits: int) -> pasm.AssembledProgram:
    lines = [".origin 0", "    WAIT  1 EXT_TRIG"]
    for _ in range(num_bits):
        lines.append("    IN    PINS, 1")
    lines.extend(["rx_done:", "    JMP   rx_done"])
    return pasm.assemble("\n".join(lines))


async def run_test_t33_rx_destuff_can_and_stuff_err(adapter: DutAdapter) -> None:
    """CAN 2.0B raw NRZ RX destuffing (N=5, pol=1) + deliberate stuff_err injection."""
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # Part A: Valid CAN 2.0B (N=5, pol=1) raw NRZ destuffing exercising 00000[1]1111[0]0000[1]
    can_payload_bits = (
        [0, 0, 0, 0, 0, 1, 1, 1, 1]
        + [0, 0, 0, 0]
        + [0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0]
    )
    assert len(can_payload_bits) == 32
    can_wire = _stuff_bits_sw(can_payload_bits, n=5, pol=1)
    assert len(can_wire) == 35
    p_can = _make_unrolled_rx_prog(len(can_wire))

    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
    cyc = await _spi_load_program(adapter, golden, p_can.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 4, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 4, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 0, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(p_can.addr_map) - 1), 2, cyc)
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 15) | (1 << 11) | (16 << 5) | 16, 2, cyc
    )
    cyc = await _spi_write_reg(
        adapter,
        golden,
        RegAddr.CORE0_PLSE_CFG,
        pack_plse_cfg(tx_fsm_en=False, stuff_n=5, stuff_pol=1, rx_fsm_en=False),
        2,
        cyc,
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)
    cyc = await _drive_synced_raw_bits_exact(adapter, golden, cyc, can_wire, div_int=4)

    w0, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc)
    w1, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc)
    dbg0, cyc = await _spi_read_reg(adapter, golden, RegAddr.C0_DBG_STATUS, 2, cyc)
    exp0 = int("".join(str(x) for x in can_payload_bits[:16]), 2)
    exp1 = int("".join(str(x) for x in can_payload_bits[16:]), 2)
    assert (w0, w1) == (exp0, exp1), (
        f"CAN destuff mismatch: got (0x{w0:04X}, 0x{w1:04X}), exp (0x{exp0:04X}, 0x{exp1:04X})"
    )
    assert ((dbg0 >> 10) & 1) == 0, f"Unexpected stuff_err on valid CAN stream: C0_DBG=0x{dbg0:04X}"

    # Part B: Deliberate stuff-bit error injection (CAN N=5 pol=1 AND USB N=6 pol=0)
    bad_streams = [
        ("CAN N=5 pol=1 missing 1", 5, 1, [0, 0, 0, 0, 0, 0]),
        ("USB N=6 pol=0 missing 0", 6, 0, [1, 1, 1, 1, 1, 1, 1]),
    ]
    for label, sn, sp, bad_bits in bad_streams:
        p_bad = _make_unrolled_rx_prog(len(bad_bits))
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
        cyc = await _spi_load_program(adapter, golden, p_bad.to_contiguous_words(), 0, 0, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(p_bad.addr_map) - 1), 2, cyc)
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_PLSE_CFG,
            pack_plse_cfg(tx_fsm_en=False, stuff_n=sn, stuff_pol=sp, rx_fsm_en=False),
            2,
            cyc,
        )
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)
        cyc = await _drive_synced_raw_bits_exact(adapter, golden, cyc, bad_bits, div_int=4)

        dbg_err, cyc = await _spi_read_reg(adapter, golden, RegAddr.C0_DBG_STATUS, 2, cyc)
        sys_err, cyc = await _spi_read_reg(adapter, golden, RegAddr.SYS_STATUS, 2, cyc)
        assert ((dbg_err >> 10) & 1) == 1, f"{label}: expected C0_DBG_STATUS[10]=1, got 0x{dbg_err:04X}"
        assert ((sys_err >> 15) & 1) == 1, f"{label}: expected SYS_STATUS[15]=1, got 0x{sys_err:04X}"

    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
    dbg_clr, cyc = await _spi_read_reg(adapter, golden, RegAddr.C0_DBG_STATUS, 2, cyc)
    assert ((dbg_clr >> 10) & 1) == 0, f"Expected sw_rst to clear stuff_err: 0x{dbg_clr:04X}"


async def run_test_t33_symmetric_tx_rx_crc_all_5_widths(adapter: DutAdapter) -> None:
    """Verify TX (dir=0) and RX (dir=1) HW CRC across all 5 widths (5, 8, 15, 16, 32) + crc_mismatch."""
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    test_cases = [
        ("CRC-5-USB",    5,  0x0000_0005, 0x0000_001F, True,  0x0000_001F, b"\x81\x02",     0x0000_0006),
        ("CRC-8",        8,  0x0000_0007, 0x0000_0000, False, 0x0000_0000, b"123456789",    0x0000_0000),
        ("CRC-15-CAN",   15, 0x0000_4599, 0x0000_0000, False, 0x0000_0000, b"\x12\x34\x56", 0x0000_0000),
        ("CRC-16-CCITT", 16, 0x0000_1021, 0x0000_FFFF, False, 0x0000_0000, b"123456789",    0x0000_0000),
        ("CRC-32-ETH",   32, 0x04C1_1DB7, 0xFFFF_FFFF, True,  0xFFFF_FFFF, b"123456789",    0xDEBB_20E3),
    ]

    for name, width, poly, init, reflect, xor_out, msg, magic_res in test_cases:
        if reflect:
            msg_bits = [(b >> i) & 1 for b in msg for i in range(8)]
        else:
            msg_bits = [(b >> (7 - i)) & 1 for b in msg for i in range(8)]
        raw_crc = compute_crc_reference(msg_bits, poly, init, width, reflect=reflect, xor_out=0)
        fcs = (raw_crc ^ xor_out) & ((1 << width) - 1)
        if reflect:
            fcs_bits = [(fcs >> i) & 1 for i in range(width)]
        else:
            fcs_bits = [(fcs >> (width - 1 - i)) & 1 for i in range(width)]

        # ---- TX Pass (dir=0) ----
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
        pad_bits = msg_bits + [0] * ((16 - (len(msg_bits) % 16)) % 16)
        tx_words: List[int] = []
        for idx in range(0, len(pad_bits), 16):
            chunk = pad_bits[idx : idx + 16]
            w = 0
            for j, bit in enumerate(chunk):
                w |= bit << (j if reflect else (15 - j))
            tx_words.append(w)

        exact_n = len(msg_bits)
        n_full, n_rem = divmod(exact_n, 16)
        asm_lines = [
            ".origin 0",
            "    SET PLSE, 0b00011",
        ]
        for ci in range(n_full):
            lbl = f"lp_{ci}"
            asm_lines.extend([
                "    PULL BLOCK",
                "    SET X, 15",
                f"{lbl}:",
                "    OUT PINS, 1",
                f"    JMP X--, {lbl}",
            ])
        if n_rem:
            asm_lines.extend([
                "    PULL BLOCK",
                f"    SET X, {n_rem - 1}",
                "lp_rem:",
                "    OUT PINS, 1",
                "    JMP X--, lp_rem",
            ])
        asm_lines.extend([
            "    SET PLSE, 0b00000",
            "    MOV ISR, CRC",
            "    PUSH BLOCK",
            "    MOV ISR, CRC_HI",
            "    PUSH BLOCK",
            "tx_done:",
            "    JMP tx_done",
        ])
        p_tx = pasm.assemble("\n".join(asm_lines))
        cyc = await _spi_load_program(adapter, golden, p_tx.to_contiguous_words(), 0, 0, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 2, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 2, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 4, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(p_tx.addr_map) - 1), 2, cyc)
        out_dir = 1 if reflect else 0
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (out_dir << 12) | 16, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(tx_fsm_en=False), 2, cyc)
        poly_a, init_a, res_a = host_align_crc(poly, init, width, reflect=reflect, residue=magic_res)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_POLY, poly_a, 4, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_INIT, init_a, 4, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_CRC_VAL, res_a, 4, cyc)
        cyc = await _spi_write_reg(
            adapter,
            golden,
            RegAddr.CORE0_PLSE_CTRL,
            pack_crc_ctrl(en=False, reflect=reflect, reset=True, direction=0),
            1,
            cyc,
        )
        # Pre-load up to 4 words before starting core; stream remaining words once TX_FIFO has room
        init_batch = tx_words[:4]
        rem_words = tx_words[4:]
        for tw in init_batch:
            cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, tw, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)

        rem_idx = 0
        done_pc = p_tx.labels["tx_done"]
        for _ in range(exact_n * 4 + 80):
            if rem_idx < len(rem_words) and len(golden.cores[0].tx_fifo) < 3:
                cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, rem_words[rem_idx], 2, cyc)
                rem_idx += 1
            elif golden.cores[0].pc == done_pc and len(golden.cores[0].rx_fifo) >= 2:
                break
            else:
                await _step_both(adapter, golden, cyc, ui_in=0b001)
                cyc += 1
        assert rem_idx == len(rem_words)
        crc_lo, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc)
        crc_hi, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_RX_FIFO, 2, cyc)
        crc_spi_raw, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_CRC_VAL, 4, cyc)
        dbg_tx, cyc = await _spi_read_reg(adapter, golden, RegAddr.C0_DBG_STATUS, 2, cyc)
        raw32_got = (crc_hi << 16) | crc_lo
        crc_spi = crc_spi_raw if reflect else ((crc_spi_raw >> (32 - width)) & ((1 << width) - 1))
        crc_mov = raw32_got if reflect else ((raw32_got >> (32 - width)) & ((1 << width) - 1))
        assert crc_spi == raw_crc, f"{name} TX CRC_VAL mismatch: got 0x{crc_spi:08X}, exp 0x{raw_crc:08X}"
        assert crc_mov == raw_crc, (
            f"{name} MOV CRC/CRC_HI mismatch: got 0x{crc_mov:08X}, exp 0x{raw_crc:08X}"
        )
        assert ((dbg_tx >> 15) & 1) == 0, f"{name} crc_mismatch unexpectedly asserted in dir=0!"

        # ---- RX Pass (dir=1): payload + FCS (magic residue & zero-residue via SET PLSE[4], + corrupt fail) ----
        for mode_label, use_inv_on_fcs, corrupt in [
            ("valid_raw", False, False),
            *( [("valid_inv_zero", True, False)] if xor_out != 0 else [] ),
            ("corrupt_bit", xor_out != 0, True),
        ]:
            rx_msg = list(msg_bits)
            if corrupt:
                rx_msg[0] ^= 1
            rx_asm = [
                ".origin 0",
                "    WAIT  1 EXT_TRIG",
                "    SET   PLSE, 0b00011",
            ]
            for _ in range(len(rx_msg)):
                rx_asm.append("    IN    PINS, 1")
            if use_inv_on_fcs:
                rx_asm.append("    SET   PLSE, 0b10010")
            for _ in range(width):
                rx_asm.append("    IN    PINS, 1")
            rx_asm.extend([
                "    SET   PLSE, 0b00000",
                "rx_done:",
                "    JMP   rx_done",
            ])
            p_rx = pasm.assemble("\n".join(rx_asm))

            cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
            cyc = await _spi_load_program(adapter, golden, p_rx.to_contiguous_words(), 0, 0, cyc)
            cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 4, 2, cyc)
            cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 4, 2, cyc)
            cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 0, 2, cyc)
            cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
            cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(p_rx.addr_map) - 1), 2, cyc)
            cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, ((1 if reflect else 0) << 13) | 16, 2, cyc)
            cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(tx_fsm_en=False, rx_fsm_en=False), 2, cyc)
            cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_POLY, poly_a, 4, cyc)
            cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_INIT, init_a, 4, cyc)
            exp_res_case = 0 if (use_inv_on_fcs and not corrupt) else (0 if corrupt else res_a)
            cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_CRC_VAL, exp_res_case, 4, cyc)
            cyc = await _spi_write_reg(
                adapter,
                golden,
                RegAddr.CORE0_PLSE_CTRL,
                pack_crc_ctrl(en=False, reflect=reflect, reset=True, direction=1),
                1,
                cyc,
            )
            cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)

            for _ in range(8):
                await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=rx_msg[0])
                cyc += 1
            while not (golden.cores[0].pc == 0 and golden.cores[0].div_cnt == 0 and golden.cores[0].stalled):
                await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=rx_msg[0])
                cyc += 1
            await _step_both(adapter, golden, cyc, ui_in=0b1001, uio_in=rx_msg[0])
            cyc += 1
            while not (golden.cores[0].pc == 1 and golden.cores[0].div_cnt == 0):
                await _step_both(adapter, golden, cyc, ui_in=0b1001, uio_in=rx_msg[0])
                cyc += 1
            # Advance across SET PLSE, 0b00011 (1 tick = 4 clks)
            for _ in range(4):
                await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=rx_msg[0])
                cyc += 1
            # Stream msg bits
            for idx, b in enumerate(rx_msg):
                for k in range(4):
                    if k >= 2:
                        nxt_b = rx_msg[idx + 1] if idx + 1 < len(rx_msg) else fcs_bits[0]
                    else:
                        nxt_b = b
                    await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=nxt_b)
                    cyc += 1
            if use_inv_on_fcs:
                for _ in range(4):
                    await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=fcs_bits[0])
                    cyc += 1
            # Stream FCS bits
            for idx, b in enumerate(fcs_bits):
                for k in range(4):
                    nxt_b = fcs_bits[idx + 1] if (k >= 2 and idx + 1 < len(fcs_bits)) else b
                    await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=nxt_b)
                    cyc += 1
            for _ in range(8):
                await _step_both(adapter, golden, cyc, ui_in=0b001, uio_in=0)
                cyc += 1

            rx_crc_raw, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_CRC_VAL, 4, cyc)
            rx_crc_val = rx_crc_raw if reflect else ((rx_crc_raw >> (32 - width)) & ((1 << width) - 1))
            dbg_rx, cyc = await _spi_read_reg(adapter, golden, RegAddr.C0_DBG_STATUS, 2, cyc)
            crc_mm = (dbg_rx >> 15) & 1

            if mode_label == "valid_raw":
                assert rx_crc_val == magic_res, (
                    f"{name} RX valid_raw residue mismatch: got 0x{rx_crc_val:08X}, exp 0x{magic_res:08X}"
                )
                assert crc_mm == 0, f"{name} valid_raw against programmed CRC_RESIDUE flagged mismatch!"
            elif mode_label == "valid_inv_zero":
                assert rx_crc_val == 0, f"{name} RX inv FCS zero-residue failed: got 0x{rx_crc_val:08X}"
                assert crc_mm == 0, f"{name} expected crc_mismatch=0 on valid_inv_zero!"
            else:
                assert rx_crc_val != 0 and crc_mm == 1, (
                    f"{name} corrupt_bit failed to assert crc_mismatch=1: crc=0x{rx_crc_val:08X} dbg=0x{dbg_rx:04X}"
                )


NATIVE_VERILATOR_TESTS = [
    ("test_t33_uart_rx_cdr_skew", run_test_t33_uart_rx_cdr_skew),
    ("test_t33_usb_ls_rx_cdr_destuff_crc16", run_test_t33_usb_ls_rx_cdr_destuff_crc16),
    ("test_t33_manchester_rx_cdr_skew", run_test_t33_manchester_rx_cdr_skew),
    ("test_t33_rx_destuff_can_and_stuff_err", run_test_t33_rx_destuff_can_and_stuff_err),
    ("test_t33_symmetric_tx_rx_crc_all_5_widths", run_test_t33_symmetric_tx_rx_crc_all_5_widths),
]


if HAS_COCOTB:

    @cocotb.test()
    async def test_t33_uart_rx_cdr_skew(dut) -> None:
        await run_test_t33_uart_rx_cdr_skew(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_t33_usb_ls_rx_cdr_destuff_crc16(dut) -> None:
        await run_test_t33_usb_ls_rx_cdr_destuff_crc16(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_t33_manchester_rx_cdr_skew(dut) -> None:
        await run_test_t33_manchester_rx_cdr_skew(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_t33_rx_destuff_can_and_stuff_err(dut) -> None:
        await run_test_t33_rx_destuff_can_and_stuff_err(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_t33_symmetric_tx_rx_crc_all_5_widths(dut) -> None:
        await run_test_t33_symmetric_tx_rx_crc_all_5_widths(await start_cocotb_dut(dut))