#!/usr/bin/env python3
"""
Revised Step 2 — Concurrent Dual-Core Heterogeneous Verification (`test_concurrent_dual_core.py`).

Runs Core 0 and Core 1 SIMULTANEOUSLY on disjoint pin groups in a single capture pass:
  - Pair A: Core 0 Classical CAN 2.0B (`1.000 Mbps`, `uio[4]`)
          + Core 1 I2C Controller (`400 kHz`, `uio[1:0]`), shared `XBAR_OD_MASK = 0x13`.
          One unified 3-channel VCD `[can_rx, scl, sda]` decoded independently by
          unmodified `sigrok-cli -P can` and `sigrok-cli -P i2c` (`0` warnings).
  - Pair B: Core 0 10BASE-T Ethernet `STREAM_TX` (`10.000 Mbps`, `uio[5:4]`, `72 B` scapy frame)
          + Core 1 UART 8N1 (`115,200` baud, `uo_out[4]`, `"JS36"`).
          Verified in one capture pass by unmodified `scapy`+`zlib.crc32` and
          unmodified `sigrok-cli -P uart`.

All pre-silicon results are **simulated**.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
import tempfile
import zlib
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))
sys.path.insert(0, str(ROOT / "tools"))

import pasm
import verilator_harness
from linecode_verify import PRESETS, verify_line_code
from sim_golden import (
    LineMode,
    PIN_UNMAPPED,
    RegAddr,
    compute_crc_reference,
    host_align_crc,
    pack_crc_ctrl,
    pack_plse_cfg,
    pack_wrap_end,
    pack_wrap_target,
)
from test_sigrok import (
    VcdPinRecorder,
    _VerilatorAdapter,
    _reset_dut,
    _spi_load_prog,
    _spi_read,
    _spi_write,
    _spi_xfer,
    _stuff_bits_can,
    run_sigrok_cli,
)

PROGRAMS_DIR = ROOT / "assembler" / "programs"
PREAMBLE_SFD = b"\x55" * 7 + b"\xd5"


def _decode_uart_8n1_sw(samples: Sequence[int], bit_clks: float) -> List[int]:
    """Lightweight Python UART 8N1 decoder (used only in --verilator-only mode)."""
    out: List[int] = []
    i = 1
    n = len(samples)
    while i < n - int(bit_clks * 9.5):
        if samples[i - 1] == 1 and samples[i] == 0:
            # Start bit falling edge -> sample data bits at center
            val = 0
            for b in range(8):
                idx = int(round(i + bit_clks * (b + 1.5)))
                if idx < n:
                    val |= (samples[idx] & 1) << b
            stop_idx = int(round(i + bit_clks * 9.5))
            assert stop_idx < n and samples[stop_idx] == 1, f"UART framing error at idx={i}"
            out.append(val)
            i = int(round(i + bit_clks * 9.8))
        else:
            i += 1
    return out


def _decode_manchester_ieee(wire_pairs: Sequence[Tuple[int, int]], expected_bits: int) -> bytes:
    start = next((i for i, (p, n) in enumerate(wire_pairs) if (p | n) != 0), None)
    assert start is not None, "No active Ethernet carrier on uio[5:4]"
    active = wire_pairs[start : start + expected_bits * 6]
    assert len(active) == expected_bits * 6
    for p, n in active:
        assert (p ^ n) == 1, f"Non-complementary diff pair: ({p}, {n})"
    bits: List[int] = []
    for b_idx in range(expected_bits):
        h1_p = active[b_idx * 6 + 1][0]
        h2_p = active[b_idx * 6 + 4][0]
        if (h1_p, h2_p) == (1, 0):
            bits.append(0)
        elif (h1_p, h2_p) == (0, 1):
            bits.append(1)
        else:
            raise AssertionError(f"Invalid Manchester pair at bit {b_idx}: ({h1_p}, {h2_p})")
    return bytes(sum(bits[i + j] << j for j in range(8)) for i in range(0, len(bits), 8))


async def run_pair_a_can_and_i2c(dut: _VerilatorAdapter, use_sigrok: bool) -> None:
    """Simultaneous Classical CAN 2.0B (Core 0, 1 Mbps) + I2C 400 kHz (Core 1) in ONE capture pass."""
    can_id = 0x123
    dlc = 4
    can_data = [0x00, 0xFF, 0x55, 0xA5]
    raw_bits: List[int] = [0] + [(can_id >> i) & 1 for i in range(10, -1, -1)] + [0, 0, 0]
    raw_bits.extend([(dlc >> i) & 1 for i in range(3, -1, -1)])
    for b in can_data:
        raw_bits.extend([(b >> i) & 1 for i in range(7, -1, -1)])
    exp_crc15 = compute_crc_reference(raw_bits, 0x4599, 0x0000, 15, reflect=False, xor_out=0)
    crc_bits = [(exp_crc15 >> i) & 1 for i in range(14, -1, -1)]
    stuffed_len = len(_stuff_bits_can(raw_bits + crc_bits))
    padded = raw_bits + [0] * (64 - len(raw_bits))
    can_words = [int("".join(str(x) for x in padded[i : i + 16]), 2) for i in range(0, 64, 16)]

    asm_can = """
    .origin 0
        SET  PINS, 1
        PULL BLOCK
        SET  PLSE, 0b00011
        SET  X, 14
    w0: OUT  PINS, 1 [2]
        JMP  X--, w0
        OUT  PINS, 1
        PULL BLOCK
        NOP
        SET  X, 14
    w1: OUT  PINS, 1 [2]
        JMP  X--, w1
        OUT  PINS, 1
        PULL BLOCK
        NOP
        SET  X, 14
    w2: OUT  PINS, 1 [2]
        JMP  X--, w2
        OUT  PINS, 1
        PULL BLOCK
        NOP
        SET  X, 1
    w3: OUT  PINS, 1 [2]
        JMP  X--, w3
        OUT  PINS, 1
        MOV  OSR, CRC_HI
        SET  PLSE, 0b00000
        SET  X, 13
    cl: OUT  PINS, 1 [2]
        JMP  X--, cl
        OUT  PINS, 1 [3]
        SET  PINS, 1 [15]
        NOP [15]
        NOP [15]
    done: JMP done
    """
    i2c_bytes = [0xA0, 0x42, 0xA5]
    asm_i2c = f"""
    .origin 0
        SET  PINS, 1        SIDE 0b100
        SET  Y, {len(i2c_bytes) - 1} SIDE 0b100
        PULL BLOCK          SIDE 0b100
        SET  PINS, 0        SIDE 0b101 [3]
        SET  X, 7           SIDE 0b001 [3]
    byte_loop:
        OUT  PINS, 1        SIDE 0b001 [3]
        NOP                 SIDE 0b101 [1]
        WAIT 1 PIN 1        SIDE 0b101
        NOP                 SIDE 0b101 [1]
        JMP  X--, byte_loop SIDE 0b001 [1]
        NOP                 SIDE 0b000 [3]
        NOP                 SIDE 0b100 [1]
        WAIT 1 PIN 1        SIDE 0b100
        IN   PINS, 1        SIDE 0b100 [1]
        PUSH NOBLOCK        SIDE 0b000 [1]
        JMP  Y--, next_byte SIDE 0b000 [1]
        SET  PINS, 0        SIDE 0b001 [3]
        NOP                 SIDE 0b101 [3]
        SET  PINS, 1        SIDE 0b100 [3]
    done:
        JMP  done           SIDE 0b100
    next_byte:
        PULL BLOCK          SIDE 0b000
        SET  X, 7           SIDE 0b001 [1]
        JMP  byte_loop      SIDE 0b001
    """
    p_can_prog = pasm.assemble(asm_can)
    p_i2c_prog = pasm.assemble(asm_i2c)

    await _reset_dut(dut)
    await _spi_load_prog(dut, p_can_prog.to_contiguous_words(), 0, 0)
    await _spi_load_prog(dut, p_i2c_prog.to_contiguous_words(), 1, 0)

    # Core 0: CAN 2.0B 1.000 Mbps on uio[4]
    p_can, i_can, _ = host_align_crc(0x4599, 0x0000, 15, reflect=False)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, 15, 2)
    await _spi_write(dut, RegAddr.C0_PLSE_BIT_CLKS, 60, 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(p_can_prog.addr_map) - 1), 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, (0 << 10) | (4 << 5) | 4, 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x11, 1)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, 16, 2)
    await _spi_write(dut, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(LineMode.DIRECT, stuff_n=5, stuff_pol=1), 2)
    await _spi_write(dut, RegAddr.CORE0_PLSE_POLY, p_can, 4)
    await _spi_write(dut, RegAddr.CORE0_PLSE_INIT, i_can, 4)
    await _spi_write(dut, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(reflect=False, reset=True, direction=0), 1)

    # Core 1: I2C 400 kHz Controller on uio[1:0]
    await _spi_write(dut, RegAddr.CORE1_DIV_INT, 15, 2)
    await _spi_write(dut, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(0, ss_oe_en=True), 2)
    await _spi_write(dut, RegAddr.CORE1_WRAP_END, pack_wrap_end(len(p_i2c_prog.addr_map) - 1), 2)
    await _spi_write(dut, RegAddr.CORE1_PIN_BASE, 0, 2)
    await _spi_write(dut, RegAddr.CORE1_PIN_SIDE, (0 << 10) | (PIN_UNMAPPED << 5) | 1, 2)
    await _spi_write(dut, RegAddr.CORE1_PIN_WIDTH, 0x11, 1)
    await _spi_write(dut, RegAddr.CORE1_SHIFT_CTRL, (1 << 14) | 16, 2)

    await _spi_write(dut, RegAddr.XBAR_OD_MASK, 0x13, 1)  # uio[4] (CAN) + uio[1:0] (I2C)
    await _spi_write(dut, RegAddr.SYS_CTRL, 0x03, 1)      # Enable BOTH cores simultaneously!

    rec = VcdPinRecorder(["can_rx", "scl", "sda"], timescale_ns=10)
    sof_cyc: Optional[int] = None
    ack_start: Optional[int] = None
    ack_end: Optional[int] = None
    prev_can = 1
    prev_scl, prev_sda = 1, 1
    in_i2c = False
    scl_cnt = 0
    i2c_slave_low = 0
    i2c_uio_in = 0x03
    can_active_seen = False
    i2c_active_seen = False
    overlap_seen = False
    c = 0

    async def _dual_step(ui_val: int) -> None:
        nonlocal sof_cyc, ack_start, ack_end, prev_can, prev_scl, prev_sda
        nonlocal in_i2c, scl_cnt, i2c_slave_low, i2c_uio_in
        nonlocal can_active_seen, i2c_active_seen, overlap_seen, c
        ext_can_ack = (ack_start is not None and ack_end is not None and ack_start <= c < ack_end)
        uio_in = i2c_uio_in | (0x00 if ext_can_ack else 0x10)
        _, uio_out, uio_oe = await dut.step(1, 1, ui_val, uio_in)
        can_low = ((uio_oe >> 4) & 1) and (((uio_out >> 4) & 1) == 0)
        can_bus = 0 if (can_low or ext_can_ack) else 1
        scl_low = ((uio_oe >> 1) & 1) and (((uio_out >> 1) & 1) == 0)
        sda_low = ((uio_oe >> 0) & 1) and (((uio_out >> 0) & 1) == 0)
        bus_scl = 0 if scl_low else 1
        bus_sda = 0 if (sda_low or i2c_slave_low) else 1
        rec.record([can_bus, bus_scl, bus_sda])
        if can_bus == 0:
            can_active_seen = True
        if in_i2c:
            i2c_active_seen = True
            if can_bus == 0:
                overlap_seen = True
        if sof_cyc is None and prev_can == 1 and can_bus == 0:
            sof_cyc = c
            ack_start = sof_cyc + (stuffed_len + 1) * 60
            ack_end = ack_start + 60
        prev_can = can_bus

        if prev_scl == 1 and bus_scl == 1 and prev_sda == 1 and bus_sda == 0:
            in_i2c = True
            scl_cnt = 0
            i2c_slave_low = 0
        elif prev_scl == 1 and bus_scl == 1 and prev_sda == 0 and bus_sda == 1:
            in_i2c = False
            i2c_slave_low = 0
        elif in_i2c and prev_scl == 1 and bus_scl == 0:
            scl_cnt += 1
            if scl_cnt == 9:
                i2c_slave_low = 1
            elif scl_cnt == 10:
                i2c_slave_low = 0
                scl_cnt = 1
        prev_scl, prev_sda = bus_scl, bus_sda
        i2c_uio_in = (bus_scl << 1) | bus_sda
        c += 1

    async def _stream_spi(payload: Sequence[int]) -> None:
        for _ in range(6):
            await _dual_step(0x00)
        for byte in payload:
            for bi in range(7, -1, -1):
                mosi = (byte >> bi) & 1
                for _ in range(6):
                    await _dual_step(mosi << 2)
                for _ in range(6):
                    await _dual_step((mosi << 2) | 0b010)
        for _ in range(6):
            await _dual_step(0x01)

    for _ in range(180):
        await _dual_step(0x01)
    # Launch BOTH protocols back-to-back so frames truly overlap in time!
    for w in can_words:
        await _stream_spi([0x40 | RegAddr.CORE0_TX_FIFO, w & 0xFF, (w >> 8) & 0xFF])
    for b in i2c_bytes:
        await _stream_spi([0x40 | RegAddr.CORE1_TX_FIFO, 0x00, b & 0xFF])
    for _ in range(6200):
        await _dual_step(0x01)

    assert can_active_seen and i2c_active_seen and overlap_seen, (
        f"[PAIR_A] Protocols did not overlap! can={can_active_seen} i2c={i2c_active_seen} overlap={overlap_seen}"
    )
    acks = [await _spi_read(dut, RegAddr.CORE1_RX_FIFO, 2, uio_in=0x13) for _ in range(len(i2c_bytes))]
    assert acks == [0, 0, 0], f"[PAIR_A] I2C ACK mismatch: {acks}"

    if use_sigrok:
        with tempfile.TemporaryDirectory() as td:
            vcd = rec.write(Path(td) / "dual_can_i2c.vcd")
            can_dec = "can:can_rx=can_rx:nominal_bitrate=1000000:sample_point=75"
            can_out = run_sigrok_cli(vcd, can_dec)
            can_warn = run_sigrok_cli(vcd, can_dec, annotations="can=warnings")
            assert can_warn.strip() == "", f"[PAIR_A CAN] warnings:\n{can_warn}"
            for needle in [f"identifier: {can_id} (0x{can_id:x})", f"crc-15 sequence: 0x{exp_crc15:04x}", "ack slot: ack"]:
                assert needle in can_out.lower(), f"[PAIR_A CAN] missing '{needle}':\n{can_out}"
            i2c_out = run_sigrok_cli(vcd, "i2c:scl=scl:sda=sda")
            for needle in ["Start", "Address write: 50", "ACK", "Data write: 42", "Data write: A5", "Stop"]:
                assert needle in i2c_out, f"[PAIR_A I2C] missing '{needle}':\n{i2c_out}"
    print("[PASS] Concurrent Dual-Core Pair A: CAN 2.0B (1 Mbps) + I2C (400 kHz) overlapping in one pass")


async def run_pair_b_eth_and_uart(dut: _VerilatorAdapter, use_sigrok: bool) -> None:
    """Simultaneous 10BASE-T STREAM_TX (Core 0, 10 Mbps) + UART 115200 (Core 1, uo_out[4]) in ONE pass."""
    uart_payload = [0x4A, 0x53, 0x33, 0x36]  # "JS36"
    eth_payload = bytes((i * 37 + 11) & 0xFF for i in range(18))
    if use_sigrok:
        from scapy.layers.inet import IP, UDP
        from scapy.layers.l2 import Ether
        from scapy.packet import Raw

        eth_body = bytes(
            Ether(dst="02:de:ad:be:ef:01", src="02:55:aa:13:37:42")
            / IP(src="10.60.0.1", dst="10.60.0.2")
            / UDP(sport=4242, dport=10000)
            / Raw(load=eth_payload)
        )
    else:
        eth_body = b"\x02\xde\xad\xbe\xef\x01\x02\x55\xaa\x13\x37\x42\x88\xb5" + b"\x00" * 28 + eth_payload
    assert len(eth_body) == 60
    exp_fcs = zlib.crc32(eth_body) & 0xFFFF_FFFF
    tx_body = PREAMBLE_SFD + eth_body
    hws = [tx_body[i] | (tx_body[i + 1] << 8) for i in range(0, len(tx_body), 2)]
    odd_hw = len(hws) & 1
    sram_words = [((hws[i + 1] if i + 1 < len(hws) else 0) << 16) | hws[i] for i in range(0, len(hws), 2)]
    total_eth_bits = (len(tx_body) + 4) * 8

    asm_eth = """
    .origin 0
        SET  PINS, 0
        PULL BLOCK
        MOV  Y, OSR
        PULL BLOCK
        SET  X, 30
    pa: OUT  PINS, 1
        JMP  X--, pa [1]
        OUT  PINS, 1
        SET  X, 30
        NOP
    pb: OUT  PINS, 1
        JMP  X--, pb [1]
        OUT  PINS, 1
        SET  X, 14
        SET  PLSE, 0b00011
    bl: OUT  PINS, 1
        JMP  Y--, bl [1]
        OUT  PINS, 1
        SET  PLSE, 0b00000
        MOV  OSR, CRC
    fl: OUT  PINS, 1
        JMP  X--, fl [1]
        OUT  PINS, 1
        MOV  OSR, CRC_HI
        SET  X, 15
    fh: OUT  PINS, 1
        JMP  X--, fh [1]
        SET  PINS, 0
    done: JMP done
    """
    p_eth_prog = pasm.assemble(asm_eth)
    p_uart_prog = pasm.assemble_file(PROGRAMS_DIR / "uart_tx.pasm")

    await _reset_dut(dut)
    # Preload 72 B Ethernet frame into u_sram_trace
    await _spi_write(dut, RegAddr.TRACE_RD_ADDR, 0, 2)
    burst = [(0b10 << 6) | (0b01 << 4)]
    for w in sram_words:
        burst.extend([w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0xFF, (w >> 24) & 0xFF])
    await _spi_xfer(dut, burst, clks_per_half=4)

    await _spi_load_prog(dut, p_eth_prog.to_contiguous_words(), 0, 0)
    await _spi_load_prog(dut, p_uart_prog.to_contiguous_words(), 1, 0)

    # Core 0: 10BASE-T STREAM_TX on uio[5:4]
    spec = PRESETS["manchester_ieee"]
    rep = verify_line_code(spec)
    assert rep.invertible and rep.rx_packed is not None
    await _spi_write(dut, RegAddr.CORE0_MEM_ADDR, 0, 2)
    for w in rep.tx_packed:
        await _spi_write(dut, RegAddr.CORE0_FSM_PORT, w, 2)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, 2, 2)
    await _spi_write(dut, RegAddr.C0_PLSE_BIT_CLKS, 6, 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(p_eth_prog.addr_map) - 1), 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, (0 << 10) | (4 << 5) | 4, 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x21, 1)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | (1 << 10) | 16, 2)
    await _spi_write(dut, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(tx_fsm_en=True, half_bit_en=True, diff_out=True, init_state=spec.init_state), 2)
    p_eth, i_eth, _ = host_align_crc(0x04C1_1DB7, 0xFFFF_FFFF, 32, reflect=True)
    await _spi_write(dut, RegAddr.CORE0_PLSE_POLY, p_eth, 4)
    await _spi_write(dut, RegAddr.CORE0_PLSE_INIT, i_eth, 4)
    await _spi_write(dut, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=True, reset=True, direction=0, xorout_inv=True), 1)
    await _spi_write(dut, RegAddr.CORE0_TX_FIFO, len(eth_body) * 8 - 2, 2)
    await _spi_write(dut, RegAddr.STREAM_LEN, (odd_hw << 10) | len(sram_words), 2)
    await _spi_write(dut, RegAddr.WIRE_MEM_CFG, 0x0002, 2)  # STREAM_TX, Core 0

    # Core 1: UART 8N1 115,200 baud on uo_out[4] (pin 12)
    await _spi_write(dut, RegAddr.CORE1_DIV_INT, 65, 2)
    await _spi_write(dut, RegAddr.CORE1_DIV_FRAC, 27, 1)
    await _spi_write(dut, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(p_uart_prog.wrap_target), 2)
    await _spi_write(dut, RegAddr.CORE1_WRAP_END, pack_wrap_end(p_uart_prog.wrap_end), 2)
    await _spi_write(dut, RegAddr.CORE1_PIN_BASE, (0 << 10) | (12 << 5) | 12, 2)
    await _spi_write(dut, RegAddr.CORE1_PIN_WIDTH, 0x11, 1)
    await _spi_write(dut, RegAddr.CORE1_SHIFT_CTRL, (1 << 12) | 16, 2)
    for b in uart_payload:
        await _spi_write(dut, RegAddr.CORE1_TX_FIFO, b, 2)

    await _spi_write(dut, RegAddr.TRACE_CTRL, 0x04, 1)
    await _spi_write(dut, RegAddr.TRACE_CTRL, 0x01, 1)
    await _spi_write(dut, RegAddr.SYS_CTRL, 0x03, 1)  # BOTH cores active simultaneously!

    rec_uart = VcdPinRecorder(["tx"], timescale_ns=100)
    eth_pairs: List[Tuple[int, int]] = []
    uart_samples: List[int] = []
    bit_clks_uart = (65 + 27 / 256.0) * 8.0
    total_clks = int(round(bit_clks_uart * (11 * len(uart_payload) + 3)))
    # Record 1 idle UART bit preamble before checking
    for _ in range(total_clks):
        uo, uio_out, _ = await dut.step(1, 1, 0x01, 0x00)
        eth_pairs.append(((uio_out >> 4) & 1, (uio_out >> 5) & 1))
        ub = (uo >> 4) & 1
        uart_samples.append(ub)
        rec_uart.record([ub])

    # Verify Ethernet 72 B frame from same capture pass
    eth_bytes = _decode_manchester_ieee(eth_pairs, total_eth_bits)
    assert eth_bytes[:8] == PREAMBLE_SFD
    assert eth_bytes[8:-4] == eth_body
    wire_fcs = int.from_bytes(eth_bytes[-4:], "little")
    assert wire_fcs == exp_fcs, f"[PAIR_B ETH] FCS mismatch: got=0x{wire_fcs:08X}, exp=0x{exp_fcs:08X}"
    if use_sigrok:
        from scapy.layers.l2 import Ether

        parsed = Ether(eth_bytes[8:-4])
        assert parsed.dst == "02:de:ad:be:ef:01"
        with tempfile.TemporaryDirectory() as td:
            vcd = rec_uart.write(Path(td) / "dual_uart.vcd")
            data_out = run_sigrok_cli(vcd, "uart:rx=tx:baudrate=115200:format=hex", annotations="uart=rx-data")
            got = [m.upper() for m in re.findall(r"uart-1:\s*([0-9A-Fa-f]{2})\b", data_out)]
            exp = [f"{b:02X}" for b in uart_payload]
            assert got == exp, f"[PAIR_B UART] sigrok mismatch: got={got}, exp={exp}\n{data_out}"
    else:
        got_sw = _decode_uart_8n1_sw(uart_samples, bit_clks_uart)
        assert got_sw == uart_payload, f"[PAIR_B UART] SW decode mismatch: got={[hex(x) for x in got_sw]}"
    print("[PASS] Concurrent Dual-Core Pair B: 10BASE-T STREAM_TX (72 B, 10 Mbps) + UART (115200) in one pass")


def run_all(verilator_only: bool = False) -> None:
    use_sigrok = not verilator_only
    if use_sigrok:
        if not shutil.which("sigrok-cli"):
            raise RuntimeError("sigrok-cli required (pass --verilator-only for bare Verilator dev).")
        import scapy  # noqa: F401
    lib_path = verilator_harness.build_verilator_shared_lib()
    for name, fn in (("pair_a_can_i2c", run_pair_a_can_and_i2c), ("pair_b_eth_uart", run_pair_b_eth_and_uart)):
        vd = verilator_harness.VerilatorDut(lib_path)
        try:
            verilator_harness.run_coroutine_sync(fn(_VerilatorAdapter(vd), use_sigrok))
        finally:
            vd.close()
    print("\nConcurrent Dual-Core Summary: TESTS=2 PASS=2 FAIL=0")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--verilator-only", action="store_true")
    args = ap.parse_args()
    run_all(verilator_only=args.verilator_only)
