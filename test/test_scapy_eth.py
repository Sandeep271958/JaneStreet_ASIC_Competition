#!/usr/bin/env python3
"""
Phase 2 T4.3 — Unmodified `scapy` + `zlib.crc32` 10BASE-T Ethernet MTU Oracle (`test_scapy_eth.py`).

Constructs Ethernet II / IPv4 / UDP frames (72 B minimum + **1,526 B full MTU**)
using unmodified `scapy` and `zlib.crc32`, then executes end-to-end across U-PLSE:

  - Core 0 TX (`10.000 Mbps`, `DIV_INT=2, C0_PLSE_BIT_CLKS=6` @ `60.0 MHz`):
      `u_sram_trace` `STREAM_TX` -> `TX_FIFO` -> `manchester_ieee` 4-state TX LUT
      (diff_out=1, ETH_TXP/ETH_TXN) -> **HW CRC-32 gated ON strictly after 8-byte
      Preamble/SFD (`0x55*7 + 0xD5`)** -> appends HW-computed 4-byte FCS -> TP_IDL.
  - Independent wire decoder verifies complementarity (`TXP ^ TXN == 1`), recovers
    exact wire bytes, asserts `wire_fcs == (zlib.crc32(eth_body) & 0xFFFFFFFF)`,
    and parses `scapy.layers.l2.Ether(eth_body)` bit-exactly (MACs, IP/UDP checksums,
    payload).
  - Core 1 RX (`10.000 Mbps`, `DIV_INT=3, C1_PLSE_BIT_CLKS=6` @ `60.0 MHz`):
      Replays captured wire waveform into physical RX pin (`uio_in[0]`) ->
      `manchester_ieee` 4-state RX LUT (dead-center `q1=1 / q3=4` half-bit sampling)
      -> **HW RX CRC-32 gated ON strictly after 8-byte Preamble/SFD (`0xD5`)**
      checking residue **`0xDEBB20E3`** (`residue_sel=4`) -> `u_sram_trace` `STREAM_RX`
      -> Host SPI `CMD 11(10)` readout -> bit-exact `scapy` + `zlib.crc32` match.
  - Negative control: flips 1 Manchester bit in the captured wire waveform and asserts
    `C1_DBG_STATUS[15] (crc_mismatch) == 1`, `SYS_STATUS[15] == 1`, and `zlib.crc32` mismatch.

Missing `scapy` fails loudly (never skips). All pre-silicon results are **simulated**.
"""

from __future__ import annotations

import random
import sys
import zlib
from pathlib import Path
from typing import List, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))
sys.path.insert(0, str(ROOT / "tools"))

# Fail loudly if unmodified scapy is missing
from scapy.layers.inet import IP, UDP
from scapy.layers.l2 import Ether
from scapy.packet import Raw

import pasm
import verilator_harness
from linecode_verify import PRESETS
from sim_golden import (
    RegAddr,
    host_align_crc,
    pack_crc_ctrl,
    pack_plse_cfg,
    pack_wrap_end,
    pack_wrap_target,
)

PREAMBLE_SFD = b"\x55" * 7 + b"\xd5"
ETH_CRC_RESIDUE = 0xDEBB_20E3
ETH_POLY_REFLECTED = 0xEDB8_8320


# ---------------------------------------------------------------------------
# Low-Level Native Verilator Host SPI Helpers
# ---------------------------------------------------------------------------
def _step(dut: verilator_harness.VerilatorDut, rst_n: int, ena: int, ui_in: int, uio_in: int) -> Tuple[int, int, int]:
    dut.rst_n = rst_n & 1
    dut.ena = ena & 1
    dut.ui_in = ui_in & 0xFF
    dut.uio_in = uio_in & 0xFF
    dut._lib.sim_step_clock(dut._handle, dut.rst_n, dut.ena, dut.ui_in, dut.uio_in)
    return dut.read_outputs()


def _reset(dut: verilator_harness.VerilatorDut) -> None:
    for _ in range(8):
        _step(dut, 0, 1, 0x01, 0x00)
    for _ in range(4):
        _step(dut, 1, 1, 0x01, 0x00)


def _spi_xfer(dut: verilator_harness.VerilatorDut, tx_bytes: Sequence[int], clks_per_half: int = 4) -> List[int]:
    rx: List[int] = []
    for _ in range(clks_per_half):
        _step(dut, 1, 1, 0x00, 0x00)
    for b in tx_bytes:
        rb = 0
        for bi in range(7, -1, -1):
            mosi = (b >> bi) & 1
            uo = 0
            for _ in range(clks_per_half):
                uo, _, _ = _step(dut, 1, 1, mosi << 2, 0x00)
            rb = (rb << 1) | (uo & 1)
            for _ in range(clks_per_half):
                _step(dut, 1, 1, (mosi << 2) | 0b010, 0x00)
        rx.append(rb)
    for _ in range(clks_per_half):
        _step(dut, 1, 1, 0x01, 0x00)
    return rx


def _spi_write(dut: verilator_harness.VerilatorDut, addr: int, val: int, nbytes: int) -> None:
    _spi_xfer(dut, [0x40 | (addr & 0x3F)] + [(val >> (8 * i)) & 0xFF for i in range(nbytes)])


def _spi_read(dut: verilator_harness.VerilatorDut, addr: int, nbytes: int) -> int:
    rx = _spi_xfer(dut, [addr & 0x3F] + [0x00] * nbytes)
    out = 0
    for i in range(nbytes):
        out |= rx[1 + i] << (8 * i)
    return out


def _spi_load_prog(dut: verilator_harness.VerilatorDut, words: Sequence[int], core_id: int) -> None:
    addr_reg = RegAddr.CORE0_MEM_ADDR if core_id == 0 else RegAddr.CORE1_MEM_ADDR
    _spi_write(dut, addr_reg, 0, 2)
    payload = [(0b10 << 6) | ((core_id & 1) << 5)]
    for w in words:
        payload.extend([w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0xFF, (w >> 24) & 0xFF])
    _spi_xfer(dut, payload)


def _spi_load_fsm_lut(dut: verilator_harness.VerilatorDut, core_id: int, preset_name: str):
    spec = PRESETS[preset_name]
    mem_reg = RegAddr.CORE0_MEM_ADDR if core_id == 0 else RegAddr.CORE1_MEM_ADDR
    fsm_reg = RegAddr.CORE0_FSM_PORT if core_id == 0 else RegAddr.CORE1_FSM_PORT
    # Compute RX LUT via linecode_verify
    from linecode_verify import verify_line_code

    rep = verify_line_code(spec)
    assert rep.invertible and rep.rx_packed is not None
    _spi_write(dut, mem_reg, 0, 2)
    for w in rep.tx_packed:
        _spi_write(dut, fsm_reg, w, 2)
    for w in rep.rx_packed:
        _spi_write(dut, fsm_reg, w, 2)
    return spec


def _spi_trace_burst_write(dut: verilator_harness.VerilatorDut, words: Sequence[int]) -> None:
    _spi_write(dut, RegAddr.TRACE_RD_ADDR, 0, 2)
    payload = [(0b10 << 6) | (0b01 << 4)]
    for w in words:
        payload.extend([w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0xFF, (w >> 24) & 0xFF])
    _spi_xfer(dut, payload, clks_per_half=4)


def _spi_trace_burst_read(dut: verilator_harness.VerilatorDut, count: int) -> List[int]:
    _spi_write(dut, RegAddr.TRACE_RD_ADDR, 0, 2)
    rx = _spi_xfer(dut, [0b11_000010] + [0x00] * (4 * count), clks_per_half=6)
    return [
        rx[1 + 4 * i]
        | (rx[2 + 4 * i] << 8)
        | (rx[3 + 4 * i] << 16)
        | (rx[4 + 4 * i] << 24)
        for i in range(count)
    ]


def _pack_bytes_to_halfwords_and_words(data: bytes) -> Tuple[List[int], int]:
    """Pack LSB-first byte stream into 32b SRAM words + odd_halfword_last flag."""
    assert len(data) % 2 == 0
    hws = [data[i] | (data[i + 1] << 8) for i in range(0, len(data), 2)]
    odd_hw = len(hws) & 1
    words: List[int] = []
    for i in range(0, len(hws), 2):
        lo = hws[i]
        hi = hws[i + 1] if (i + 1 < len(hws)) else 0
        words.append((hi << 16) | lo)
    return words, odd_hw


def _unpack_words_to_bytes(words: Sequence[int], n_bytes: int) -> bytes:
    out = bytearray()
    for w in words:
        out.extend([w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0xFF, (w >> 24) & 0xFF])
    return bytes(out[:n_bytes])


# ---------------------------------------------------------------------------
# Unmodified `scapy` Frame Builder & Independent Manchester Decoder
# ---------------------------------------------------------------------------
def build_scapy_eth_frame(payload_len: int, seed: int = 20270101) -> Tuple[bytes, dict]:
    """Build Ethernet II / IPv4 / UDP frame via unmodified scapy and return (body_bytes, meta)."""
    rng = random.Random(seed + payload_len)
    payload = bytes(rng.getrandbits(8) for _ in range(payload_len))
    pkt = (
        Ether(dst="02:de:ad:be:ef:01", src="02:55:aa:13:37:42")
        / IP(src="10.60.0.1", dst="10.60.0.2")
        / UDP(sport=4242, dport=10000)
        / Raw(load=payload)
    )
    body = bytes(pkt)
    # Re-parse to obtain canonical wire-serialized checksums
    built = Ether(body)
    meta = {
        "dst": "02:de:ad:be:ef:01",
        "src": "02:55:aa:13:37:42",
        "ip_src": "10.60.0.1",
        "ip_dst": "10.60.0.2",
        "sport": 4242,
        "dport": 10000,
        "ip_chksum": built[IP].chksum,
        "udp_chksum": built[UDP].chksum,
        "payload": payload,
    }
    return body, meta


def verify_scapy_and_crc32(mac_body: bytes, wire_fcs: int, meta: dict, label: str) -> None:
    exp_fcs = zlib.crc32(mac_body) & 0xFFFF_FFFF
    assert wire_fcs == exp_fcs, f"[{label}] zlib.crc32 FCS mismatch: got=0x{wire_fcs:08X}, exp=0x{exp_fcs:08X}"
    parsed = Ether(mac_body)
    assert parsed.dst == meta["dst"] and parsed.src == meta["src"], f"[{label}] MAC mismatch: {parsed.src}->{parsed.dst}"
    assert parsed[IP].src == meta["ip_src"] and parsed[IP].dst == meta["ip_dst"], f"[{label}] IP mismatch"
    assert parsed[UDP].sport == meta["sport"] and parsed[UDP].dport == meta["dport"], f"[{label}] UDP port mismatch"
    assert bytes(parsed[Raw].load) == meta["payload"], f"[{label}] Raw payload mismatch!"
    # Force scapy to recompute IP/UDP checksums from scratch and verify wire checksums match
    recheck = Ether(mac_body)
    del recheck[IP].chksum
    del recheck[UDP].chksum
    rebuilt = Ether(bytes(recheck))
    assert rebuilt[IP].chksum == meta["ip_chksum"], f"[{label}] IPv4 checksum mismatch"
    assert rebuilt[UDP].chksum == meta["udp_chksum"], f"[{label}] UDP checksum mismatch"


def decode_manchester_wire(wire_pairs: Sequence[Tuple[int, int]], expected_bits: int, label: str) -> bytes:
    """Independently decode IEEE 802.3 Manchester differential pairs (6 clks/bit, 3 clks/half-bit)."""
    # Find first active (non-TP_IDL) clock
    start = next((i for i, (p, n) in enumerate(wire_pairs) if (p | n) != 0), None)
    assert start is not None, f"[{label}] No active carrier observed on ETH_TXP/ETH_TXN!"
    active = wire_pairs[start : start + expected_bits * 6]
    assert len(active) == expected_bits * 6, f"[{label}] Truncated carrier: {len(active)} < {expected_bits * 6}"
    # Verify strict differential complementarity on every single clock cycle
    for idx, (p, n) in enumerate(active):
        assert (p ^ n) == 1, f"[{label}] Non-complementary diff pair at active clk {idx}: ({p},{n})"
    # Verify return to TP_IDL (0,0) after frame
    tail = wire_pairs[start + expected_bits * 6 : start + expected_bits * 6 + 6]
    assert tail and all((p, n) == (0, 0) for p, n in tail), f"[{label}] Missing TP_IDL after frame: {tail}"

    bits: List[int] = []
    for b_idx in range(expected_bits):
        base = b_idx * 6
        h1_p = active[base + 1][0]
        h2_p = active[base + 4][0]
        # IEEE 802.3 Manchester: bit 0 -> (1, 0), bit 1 -> (0, 1)
        if (h1_p, h2_p) == (1, 0):
            bits.append(0)
        elif (h1_p, h2_p) == (0, 1):
            bits.append(1)
        else:
            raise AssertionError(f"[{label}] Invalid Manchester half-bit pair at bit {b_idx}: ({h1_p},{h2_p})")

    assert len(bits) % 8 == 0
    out = bytearray()
    for i in range(0, len(bits), 8):
        out.append(sum(bits[i + j] << j for j in range(8)))
    return bytes(out)


# ---------------------------------------------------------------------------
# End-to-End Core 0 STREAM_TX -> Wire -> Core 1 STREAM_RX Execution
# ---------------------------------------------------------------------------
def _tx_stream_frame(lib_path: Path, body_bytes: bytes, label: str) -> Tuple[List[Tuple[int, int]], int, bytes]:
    """Stream Preamble+SFD+body via Core 0 STREAM_TX + manchester_ieee LUT + HW CRC-32."""
    tx_body = PREAMBLE_SFD + body_bytes
    sram_words, odd_hw = _pack_bytes_to_halfwords_and_words(tx_body)
    n_body_bits = len(body_bytes) * 8
    total_bits = len(tx_body) * 8 + 32  # +4 B HW FCS
    assert n_body_bits >= 4 and len(sram_words) <= 512

    # Zero-bubble 10.000 Mbps TX (DIV_INT=2, C0_PLSE_BIT_CLKS=6 -> 3 ticks/bit).
    # SET immediate is 5 bits (0..31), so 63 Preamble/SFD bits = 32 + 31 bits (`pre_a` + `pre_b`).
    # HW CRC-32 is strictly OFF for all 64 Preamble/SFD bits and enabled ON ONLY after SFD!
    asm_tx = """
    .origin 0
        SET  PINS, 0                ; Differential TP_IDL (0,0)
        PULL BLOCK                  ; Pull (8*N - 2) Ethernet body bit count
        MOV  Y, OSR
        PULL BLOCK                  ; Load first Preamble halfword (0x5555) from STREAM_TX
        SET  X, 30                  ; Preamble bits 0..30 (31 bits, CRC OFF)
    pre_a:
        OUT  PINS, 1
        JMP  X--, pre_a     [1]     ; 3 ticks = exact 6 clks/bit (0 bubbles at DIV_INT=2)
        OUT  PINS, 1                ; Preamble bit 31 tick 0 (CRC OFF)
        SET  X, 30                  ; tick 1: next 31 bits (bits 32..62)
        NOP                         ; tick 2
    pre_b:
        OUT  PINS, 1                ; Bits 32..62 (CRC OFF)
        JMP  X--, pre_b     [1]     ; 3 ticks/bit
        OUT  PINS, 1                ; SFD bit 63 tick 0 (CRC OFF)
        SET  X, 14                  ; tick 1: preload FCS lo loop count (X untouched by body_loop)
        SET  PLSE, 0b00011          ; tick 2: reset & enable HW CRC-32 strictly AFTER 0xD5 SFD!
    body_loop:
        OUT  PINS, 1                ; Body bits 0..8*N-2 (CRC ON)
        JMP  Y--, body_loop [1]
        OUT  PINS, 1                ; Body bit 8*N-1 tick 0 (updates HW CRC-32)
        SET  PLSE, 0b00000          ; tick 1: freeze HW CRC-32
        MOV  OSR, CRC               ; tick 2: load ~CRC[15:0] (via xorout_inv=1)
    fcs_lo_loop:
        OUT  PINS, 1                ; FCS bits 0..14 (CRC OFF)
        JMP  X--, fcs_lo_loop [1]
        OUT  PINS, 1                ; FCS bit 15 tick 0
        MOV  OSR, CRC_HI            ; tick 1: load ~CRC[31:16]
        SET  X, 15                  ; tick 2: 16 high FCS bits
    fcs_hi_loop:
        OUT  PINS, 1                ; FCS bits 16..31 (CRC OFF)
        JMP  X--, fcs_hi_loop [1]
        SET  PINS, 0                ; Return to TP_IDL (0,0)
    done:
        JMP  done
    """
    prog_tx = pasm.assemble(asm_tx)

    dut = verilator_harness.VerilatorDut(lib_path)
    try:
        _reset(dut)
        _spi_trace_burst_write(dut, sram_words)
        _spi_load_prog(dut, prog_tx.to_contiguous_words(), 0)
        spec = _spi_load_fsm_lut(dut, 0, "manchester_ieee")
        _spi_write(dut, RegAddr.CORE0_DIV_INT, 2, 2)
        _spi_write(dut, RegAddr.C0_PLSE_BIT_CLKS, 6, 2)
        _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2)
        _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(prog_tx.addr_map) - 1), 2)
        _spi_write(dut, RegAddr.CORE0_PIN_BASE, (0 << 10) | (4 << 5) | 4, 2)
        _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x21, 1)
        _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | (1 << 10) | 16, 2)  # LSB-first, autopull=16
        _spi_write(
            dut,
            RegAddr.CORE0_PLSE_CFG,
            pack_plse_cfg(tx_fsm_en=True, half_bit_en=True, diff_out=True, init_state=spec.init_state),
            2,
        )
        p_eth, i_eth, _ = host_align_crc(0x04C1_1DB7, 0xFFFF_FFFF, 32, reflect=True)
        _spi_write(dut, RegAddr.CORE0_PLSE_POLY, p_eth, 4)
        _spi_write(dut, RegAddr.CORE0_PLSE_INIT, i_eth, 4)
        _spi_write(
            dut,
            RegAddr.CORE0_PLSE_CTRL,
            pack_crc_ctrl(en=False, reflect=True, reset=True, direction=0, xorout_inv=True),
            1,
        )
        # Preload (8*N - 2) count into Core 0 TX FIFO BEFORE enabling STREAM_TX
        _spi_write(dut, RegAddr.CORE0_TX_FIFO, n_body_bits - 2, 2)
        _spi_write(dut, RegAddr.STREAM_LEN, (odd_hw << 10) | len(sram_words), 2)
        _spi_write(dut, RegAddr.WIRE_MEM_CFG, 0x0002, 2)  # mode=STREAM_TX, core_sel=0
        _spi_write(dut, RegAddr.TRACE_CTRL, 0x04, 1)
        _spi_write(dut, RegAddr.TRACE_CTRL, 0x01, 1)
        _spi_write(dut, RegAddr.SYS_CTRL, 0x01, 1)

        wire_pairs: List[Tuple[int, int]] = []
        run_clks = total_bits * 6 + 600
        for _ in range(run_clks):
            _, uio_out, _ = _step(dut, 1, 1, 0x01, 0x00)
            wire_pairs.append(((uio_out >> 4) & 1, (uio_out >> 5) & 1))

        st_tx = _spi_read(dut, RegAddr.TRACE_STATUS, 2)
        assert ((st_tx >> 9) & 1) == 1 and (st_tx & 0x1FF) == len(sram_words), (
            f"[{label}] STREAM_TX incomplete: TRACE_STATUS=0x{st_tx:04X}, exp wr_ptr={len(sram_words)}"
        )
        sys_st = _spi_read(dut, RegAddr.SYS_STATUS, 2)
        assert ((sys_st >> 4) & 1) == 1, f"[{label}] C0 TX FIFO not empty after frame: SYS_STATUS=0x{sys_st:04X}"
        hw_fcs = _spi_read(dut, RegAddr.CORE0_CRC_VAL, 4)

        wire_bytes = decode_manchester_wire(wire_pairs, total_bits, label)
        assert wire_bytes[:8] == PREAMBLE_SFD, f"[{label}] Preamble/SFD mismatch: {wire_bytes[:8].hex()}"
        assert len(wire_bytes) == 8 + len(body_bytes) + 4
        assert wire_bytes[8:-4] == body_bytes, f"[{label}] Wire body differs from scapy frame!"
        wire_fcs = int.from_bytes(wire_bytes[-4:], "little")
        assert wire_fcs == hw_fcs, f"[{label}] Wire FCS 0x{wire_fcs:08X} != HW CRC_VAL 0x{hw_fcs:08X}"

        # Return active waveform trimmed cleanly to carrier start + tail
        first_act = next(i for i, (p, n) in enumerate(wire_pairs) if (p | n) != 0)
        return wire_pairs[first_act : first_act + total_bits * 6], hw_fcs, wire_bytes
    finally:
        dut.close()


def _rx_stream_frame(
    lib_path: Path,
    active_wire: Sequence[Tuple[int, int]],
    total_bytes: int,
    label: str,
) -> Tuple[bytes, int, int, int]:
    """Replay captured 10.000 Mbps wire into Core 1 manchester_ieee RX LUT + HW CRC-32 + STREAM_RX."""
    total_bits = total_bytes * 8
    mac_fcs_bits = (total_bytes - 8) * 8
    assert len(active_wire) == total_bits * 6
    n_hws = total_bytes // 2
    odd_hw = n_hws & 1
    n_words = (n_hws + 1) // 2

    # Core 1 RX: DIV_INT=3, C1_PLSE_BIT_CLKS=6 (2 ticks/bit = exact 6 clks/bit, 0 branch bubbles).
    # `SET PLSE, 0b01000` resets rx_phase_cnt=0 & line_err=0, followed by `NOP` so `pre_a`'s first
    # `IN PINS, 1` lands at rx_phase_cnt=5 (with H1 sampled at 1 and H2 sampled at 4 — dead center!).
    # SET immediate is 5 bits (0..31), so 63 Preamble/SFD bits = 32 + 31 bits (`pre_a` + `pre_b`).
    # HW RX CRC-32 stays OFF across all 64 Preamble/SFD bits and turns ON strictly AFTER SFD!
    asm_rx = """
    .origin 0
        PULL BLOCK                  ; Pull (8*(N+4) - 2) MAC+FCS bit count
        MOV  Y, OSR
        SET  X, 30                  ; Preamble bits 0..30 (31 bits, CRC OFF)
        SET  PINS, 1                ; Phase beacon on uo_out[2] (SET_BASE=10) at exact div_cnt==0
        WAIT 1 EXT_TRIG             ; Exact phase lock to captured Bit 0
        SET  PLSE, 0b01000          ; Reset RX FSM/phase/line_err at W+3
        NOP                         ; W+6: let H1 (W+5) and H2 (W+8) capture Bit 0
    pre_a:
        IN   PINS, 1                ; W+9: captures Bit 0, then 1..30
        JMP  X--, pre_a
        IN   PINS, 1                ; Preamble bit 31 tick 0 (CRC OFF)
        SET  X, 30                  ; tick 1: next 31 bits (bits 32..62)
    pre_b:
        IN   PINS, 1                ; Bits 32..62 (CRC OFF)
        JMP  X--, pre_b
        IN   PINS, 1                ; SFD bit 63 tick 0 (CRC OFF)
        SET  PLSE, 0b00011          ; tick 1: reset & enable HW RX CRC-32 strictly AFTER 0xD5 SFD!
    body_loop:
        IN   PINS, 1                ; MAC+FCS bits 0..8*(N+4)-2 (CRC ON)
        JMP  Y--, body_loop
        IN   PINS, 1                ; Final FCS bit (updates HW RX CRC-32)
        SET  PLSE, 0b00000          ; Frame-end -> latch crc_mismatch_q vs 0xDEBB20E3!
    done:
        JMP  done
    """
    prog_rx = pasm.assemble(asm_rx)

    dut = verilator_harness.VerilatorDut(lib_path)
    try:
        _reset(dut)
        _spi_load_prog(dut, prog_rx.to_contiguous_words(), 1)
        spec = _spi_load_fsm_lut(dut, 1, "manchester_ieee")
        _spi_write(dut, RegAddr.CORE1_DIV_INT, 3, 2)       # 2 ticks/bit * 3 = 6 clks/bit = 10.000 Mbps
        _spi_write(dut, RegAddr.C1_PLSE_BIT_CLKS, 6, 2)
        _spi_write(dut, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(0), 2)
        _spi_write(dut, RegAddr.CORE1_WRAP_END, pack_wrap_end(len(prog_rx.addr_map) - 1), 2)
        _spi_write(dut, RegAddr.CORE1_PIN_BASE, (0 << 10) | (10 << 5) | 6, 2)  # IN=uio[0], SET=uo_out[2] beacon
        _spi_write(dut, RegAddr.CORE1_SHIFT_CTRL, (1 << 13) | (1 << 11) | (16 << 5) | 16, 2)  # LSB-first, autopush=16
        _spi_write(
            dut,
            RegAddr.CORE1_PLSE_CFG,
            pack_plse_cfg(tx_fsm_en=False, rx_fsm_en=True, half_bit_en=True, rx_init_st=spec.init_state),
            2,
        )
        p_eth, i_eth, _ = host_align_crc(0x04C1_1DB7, 0xFFFF_FFFF, 32, reflect=True, residue=ETH_CRC_RESIDUE)
        _spi_write(dut, RegAddr.CORE1_PLSE_POLY, p_eth, 4)
        _spi_write(dut, RegAddr.CORE1_PLSE_INIT, i_eth, 4)
        _spi_write(
            dut,
            RegAddr.CORE1_PLSE_CTRL,
            pack_crc_ctrl(en=False, reflect=True, reset=True, direction=1, residue_sel=4),  # 0xDEBB20E3
            1,
        )
        _spi_write(dut, RegAddr.CORE1_TX_FIFO, mac_fcs_bits - 2, 2)
        _spi_write(dut, RegAddr.STREAM_LEN, (odd_hw << 10) | n_words, 2)
        _spi_write(dut, RegAddr.WIRE_MEM_CFG, 0x0007, 2)  # mode=STREAM_RX, core_sel=1
        _spi_write(dut, RegAddr.TRACE_CTRL, 0x04, 1)
        _spi_write(dut, RegAddr.TRACE_CTRL, 0x01, 1)
        _spi_write(dut, RegAddr.SYS_CTRL, 0x02, 1)

        # Wait for black-box phase beacon uo_out[2]==1 (`SET PINS, 1` retired on step -1 at div_cnt==0).
        # Next div_cnt==0 ticks occur at step +2, +5, +8, ...
        seen_beacon = False
        for _ in range(120):
            uo, _, _ = _step(dut, 1, 1, 0x01, 0x00)
            if (uo >> 2) & 1:
                seen_beacon = True
                break
        assert seen_beacon, f"[{label}] Core 1 RX phase beacon uo_out[2] never rose!"

        # Step +1: pulse EXT_TRIG=1 -> 2-FF synced onto step +3 (exact div_cnt==0 -> W=+3).
        # Steps +2, +3, +4: idle; step +5: start active_wire[0] -> 2-FF synced onto +7 (rx_phase_cnt==0),
        # placing H1 center (active_wire[1]) at +8 = rx_q1_pt=1 and H2 center (active_wire[4]) at +11 = rx_q3_pt=4.
        _step(dut, 1, 1, 0x09, 0x00)  # +1 (EXT_TRIG pulse)
        _step(dut, 1, 1, 0x01, 0x00)  # +2
        _step(dut, 1, 1, 0x01, 0x00)  # +3 (W: WAIT 1 EXT_TRIG wakes)
        _step(dut, 1, 1, 0x01, 0x00)  # +4
        for c in range(len(active_wire)):  # +5 onwards
            _step(dut, 1, 1, 0x01, active_wire[c][0])
        for _ in range(40):
            _step(dut, 1, 1, 0x01, 0x00)

        rx_crc = _spi_read(dut, RegAddr.CORE1_CRC_VAL, 4)
        dbg1 = _spi_read(dut, RegAddr.C1_DBG_STATUS, 2)
        sys_st = _spi_read(dut, RegAddr.SYS_STATUS, 2)
        st_rx = _spi_read(dut, RegAddr.TRACE_STATUS, 2)
        assert ((st_rx >> 9) & 1) == 1 and (st_rx & 0x1FF) == n_words, (
            f"[{label}] STREAM_RX incomplete: TRACE_STATUS=0x{st_rx:04X}, exp wr_ptr={n_words}"
        )
        words = _spi_trace_burst_read(dut, n_words)
        rx_bytes = _unpack_words_to_bytes(words, total_bytes)
        return rx_bytes, rx_crc, dbg1, sys_st
    finally:
        dut.close()


def run_all() -> None:
    lib_path = verilator_harness.build_verilator_shared_lib()

    # 1. Minimum legal Ethernet II frame: 8 B Preamble/SFD + 60 B body + 4 B FCS = 72 B
    min_body, min_meta = build_scapy_eth_frame(payload_len=18, seed=101)  # 14+20+8+18 = 60 B
    assert len(min_body) == 60
    min_wire, min_fcs, min_tx_bytes = _tx_stream_frame(lib_path, min_body, "ETH_MIN_72B_TX")
    verify_scapy_and_crc32(min_tx_bytes[8:-4], min_fcs, min_meta, "ETH_MIN_72B_TX")
    min_rx_bytes, min_rx_crc, min_dbg1, _ = _rx_stream_frame(lib_path, min_wire, 72, "ETH_MIN_72B_RX")
    assert min_rx_bytes == min_tx_bytes, "ETH_MIN_72B STREAM_RX byte mismatch!"
    assert min_rx_crc == ETH_CRC_RESIDUE, f"ETH_MIN_72B RX CRC residue 0x{min_rx_crc:08X} != 0x{ETH_CRC_RESIDUE:08X}"
    assert ((min_dbg1 >> 15) & 1) == 0 and ((min_dbg1 >> 11) & 1) == 0, f"ETH_MIN_72B C1_DBG=0x{min_dbg1:04X}"
    verify_scapy_and_crc32(min_rx_bytes[8:-4], int.from_bytes(min_rx_bytes[-4:], "little"), min_meta, "ETH_MIN_72B_RX")
    print(
        f"[PASS] scapy+zlib ETH_MIN_72B: 72 B wire, "
        f"Ether {min_meta['src']}->{min_meta['dst']}, IP {min_meta['ip_src']}->{min_meta['ip_dst']}, "
        f"UDP {min_meta['sport']}->{min_meta['dport']}, FCS=0x{min_fcs:08X}, RX residue=0x{min_rx_crc:08X}"
    )

    # 2. Full-MTU 10BASE-T Ethernet frame: 8 B Preamble/SFD + 1,514 B body + 4 B FCS = 1,526 B
    mtu_body, mtu_meta = build_scapy_eth_frame(payload_len=1472, seed=202)  # 14+20+8+1472 = 1,514 B
    assert len(mtu_body) == 1514
    mtu_wire, mtu_fcs, mtu_tx_bytes = _tx_stream_frame(lib_path, mtu_body, "ETH_MTU_1526B_TX")
    assert len(mtu_tx_bytes) == 1526
    verify_scapy_and_crc32(mtu_tx_bytes[8:-4], mtu_fcs, mtu_meta, "ETH_MTU_1526B_TX")
    mtu_rx_bytes, mtu_rx_crc, mtu_dbg1, _ = _rx_stream_frame(lib_path, mtu_wire, 1526, "ETH_MTU_1526B_RX")
    assert mtu_rx_bytes == mtu_tx_bytes, "ETH_MTU_1526B STREAM_RX byte mismatch!"
    assert mtu_rx_crc == ETH_CRC_RESIDUE, f"ETH_MTU_1526B RX CRC residue 0x{mtu_rx_crc:08X} != 0x{ETH_CRC_RESIDUE:08X}"
    assert ((mtu_dbg1 >> 15) & 1) == 0 and ((mtu_dbg1 >> 11) & 1) == 0, f"ETH_MTU_1526B C1_DBG=0x{mtu_dbg1:04X}"
    verify_scapy_and_crc32(mtu_rx_bytes[8:-4], int.from_bytes(mtu_rx_bytes[-4:], "little"), mtu_meta, "ETH_MTU_1526B_RX")
    print(
        f"[PASS] scapy+zlib ETH_MTU_1526B: 1,526 B wire (382 SRAM words), "
        f"Ether {mtu_meta['src']}->{mtu_meta['dst']}, IP {mtu_meta['ip_src']}->{mtu_meta['ip_dst']}, "
        f"UDP {mtu_meta['sport']}->{mtu_meta['dport']}, FCS=0x{mtu_fcs:08X}, RX residue=0x{mtu_rx_crc:08X}"
    )

    # 3. Negative control: flip 1 Manchester bit inside payload (both half-bits inverted -> clean bit flip, line_err=0)
    bad_wire = list(min_wire)
    flip_bit_idx = 64 + 120  # Inside Ethernet payload, strictly after Preamble/SFD
    for k in range(6):
        p, n = bad_wire[flip_bit_idx * 6 + k]
        bad_wire[flip_bit_idx * 6 + k] = (p ^ 1, n ^ 1)
    bad_rx_bytes, bad_rx_crc, bad_dbg1, bad_sys_st = _rx_stream_frame(lib_path, bad_wire, 72, "ETH_CORRUPT_NEGCTRL")
    assert bad_rx_crc != ETH_CRC_RESIDUE, "Corrupt wire unexpectedly produced valid residue 0xDEBB20E3!"
    assert ((bad_dbg1 >> 15) & 1) == 1, f"Expected crc_mismatch=1 on corrupt frame, C1_DBG=0x{bad_dbg1:04X}"
    assert ((bad_sys_st >> 15) & 1) == 1, f"Expected SYS_STATUS[15]=1 on corrupt frame, SYS_STATUS=0x{bad_sys_st:04X}"
    assert (zlib.crc32(bad_rx_bytes[8:-4]) & 0xFFFF_FFFF) != int.from_bytes(bad_rx_bytes[-4:], "little")
    print(
        f"[PASS] scapy+zlib ETH_CORRUPT_NEGCTRL: 1-bit flip caught by HW CRC-32 "
        f"(residue=0x{bad_rx_crc:08X}, crc_mismatch=1, SYS_STATUS[15]=1) & zlib.crc32"
    )
    print("\nT4.3 scapy+zlib Ethernet Summary: TESTS=3 PASS=3 FAIL=0")


if __name__ == "__main__":
    run_all()
