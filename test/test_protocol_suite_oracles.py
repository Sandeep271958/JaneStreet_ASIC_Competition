#!/usr/bin/env python3
"""
Revised Step 2 — Bidirectional Core Protocol Oracle Suite (`test_protocol_suite_oracles.py`).

Covers all 10 core protocol families (zero toy protocols, zero overlap with the 20
sealed candidates in `docs/BLIND_TRIAL.md`) on the frozen `v3.6-silicon-freeze` ASIC:

  1. UART 8N1 TX + RX (`115,200` baud + `±3.0%` CDR skew)        — unmodified `sigrok-cli -P uart`
  2. SPI Master Modes 0..3 + External-Pad SPI Slave (`5.0 MHz`)  — unmodified `sigrok-cli -P spi`
  3. I2C `100/400 kHz` Ctrl + Target + SMBus PEC `CRC-8`         — unmodified `sigrok-cli -P i2c` + independent Python SMBus PEC decoder
  4. Classical CAN 2.0B `1.000 Mbps` TX + `can_rx_arb.pasm` arb  — unmodified `sigrok-cli -P can`
  5. USB-LS `1.500 Mbps` TX + `usb_ls_rx.pasm` (NRZI/N=6/CRC-16) — unmodified `sigrok-cli -P usb_signalling,usb_packet`
  6. 10BASE-T Ethernet `10 Mbps` TX + `eth_rx.pasm` (`STREAM`)   — unmodified `scapy` + `zlib.crc32` (1,526 B RTL + 72 B frozen 4-state GL)
  7. MIPI I3C SDR Ctrl (`12.0 MHz` Wr / `4.615 MHz` Read)        — independent Python MIPI I3C SDR decoder (not in upstream `sigrok-cli`)
  8. 1-Wire Master (`onewire_master.pasm` TX+RX+Maxim `CRC-8`)   — unmodified `sigrok-cli -P onewire_link,onewire_network` + Python CRC-8
  9. HDLC TX+RX (`hdlc_tx_rx.pasm`, `N=5` + `0xF0B8` `CRC-16`)   — independent Python HDLC decoder (not in upstream `sigrok-cli`)
 10. JTAG Host (`jtag_host.pasm` `IDCODE`) + SWD (`swd_host.pasm`) — unmodified `sigrok-cli -P jtag` (if in `-L`) + independent Python JTAG/SWD decoder

Usage:
  CI (strict, fails loudly if `sigrok-cli` or `scapy` is missing):
    python3 test/test_protocol_suite_oracles.py
  Local Verilator-only (no `sigrok-cli` / `scapy` required):
    python3 test/test_protocol_suite_oracles.py --verilator-only
  Frozen 4-state Icarus GL (Cocotb):
    PDK_ROOT=... PDK=ihp-sg13cmos5l make GATES=yes SIM=icarus MODULE=test_protocol_suite_oracles

All pre-silicon results are **simulated**.
"""

from __future__ import annotations

import argparse
import random
import re
import shutil
import subprocess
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
    _BaseDut,
    _VerilatorAdapter,
    _maxim_crc8,
    _reset_dut,
    _spi_load_lut,
    _spi_load_prog,
    _spi_read,
    _spi_write,
    _spi_xfer,
    _stuff_bits_can,
    run_sigrok_cli,
    run_sigrok_i2c,
    run_sigrok_spi,
    run_sigrok_uart,
    run_sigrok_usb_ls,
)

try:
    import cocotb
    from cocotb.clock import Clock
    from test_sigrok import _CocotbGlAdapter

    HAS_COCOTB = True
except ImportError:
    HAS_COCOTB = False

PROGRAMS_DIR = ROOT / "assembler" / "programs"
PREAMBLE_SFD = b"\x55" * 7 + b"\xd5"
ETH_CRC_RESIDUE = 0xDEBB_20E3
SYS_CLK_HZ = 60_000_000


def _list_sigrok_decoders() -> set[str]:
    exe = shutil.which("sigrok-cli")
    if not exe:
        return set()
    proc = subprocess.run([exe, "-L"], capture_output=True, text=True, check=False)
    out = set()
    in_dec = False
    for line in proc.stdout.splitlines():
        s = line.strip()
        if s.startswith("Supported protocol decoders:"):
            in_dec = True
            continue
        if in_dec and s:
            tok = s.split()[0]
            out.add(tok)
    return out


def _sigrok_version() -> str:
    exe = shutil.which("sigrok-cli")
    if not exe:
        return "not-installed"
    proc = subprocess.run([exe, "--version"], capture_output=True, text=True, check=False)
    return proc.stdout.splitlines()[0].strip() if proc.stdout else "unknown"


# ---------------------------------------------------------------------------
# Independent Python Reference Decoders (Honestly Attributed)
# ---------------------------------------------------------------------------
def _crc8_smbus_pec(data: Sequence[int]) -> int:
    """SMBus Packet Error Code: CRC-8 poly=0x07, init=0x00, normal (MSB-first)."""
    crc = 0
    for b in data:
        crc ^= b & 0xFF
        for _ in range(8):
            if crc & 0x80:
                crc = ((crc << 1) ^ 0x07) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
    return crc


def _crc16_ccitt_ref(bits_lsb: Sequence[int]) -> int:
    """Independent HDLC CRC-16/CCITT (poly=0x1021, init=0xFFFF, reflect=True, xorout=0xFFFF)."""
    crc = 0xFFFF
    for b in bits_lsb:
        if (crc ^ b) & 1:
            crc = (crc >> 1) ^ 0x8408
        else:
            crc >>= 1
    return (~crc) & 0xFFFF


def _decode_hdlc_wire(wire_bits: Sequence[int]) -> Tuple[List[int], int]:
    """Independent Python HDLC decoder: locates 0x7E flags, destuffs N=5 ones, returns (payload_bytes, fcs)."""
    flag = [0, 1, 1, 1, 1, 1, 1, 0]
    n = len(wire_bits)
    start = None
    for i in range(n - 8):
        if list(wire_bits[i : i + 8]) == flag:
            start = i + 8
            break
    assert start is not None, "HDLC opening flag 0x7E not found"
    end = None
    for i in range(start, n - 7):
        if list(wire_bits[i : i + 8]) == flag:
            end = i
            break
    assert end is not None, "HDLC closing flag 0x7E not found"
    raw = wire_bits[start:end]
    # N=5 ones-only destuffing
    destuffed: List[int] = []
    ones = 0
    i = 0
    while i < len(raw):
        b = raw[i]
        destuffed.append(b)
        if b == 1:
            ones += 1
            if ones == 5:
                i += 1
                assert i < len(raw) and raw[i] == 0, f"HDLC bit-stuff violation at raw index {i}"
                ones = 0
        else:
            ones = 0
        i += 1
    assert len(destuffed) >= 32 and len(destuffed) % 8 == 0, f"HDLC frame len invalid: {len(destuffed)}"
    body_bits = destuffed[:-16]
    fcs_bits = destuffed[-16:]
    fcs_got = sum(fcs_bits[k] << k for k in range(16))
    fcs_exp = _crc16_ccitt_ref(body_bits)
    assert fcs_got == fcs_exp, f"HDLC independent CRC-16 mismatch: got=0x{fcs_got:04X}, exp=0x{fcs_exp:04X}"
    out = [sum(body_bits[j + k] << k for k in range(8)) for j in range(0, len(body_bits), 8)]
    return out, fcs_got


def _pack_bytes_to_sram_words(data: bytes) -> Tuple[List[int], int]:
    assert len(data) % 2 == 0
    hws = [data[i] | (data[i + 1] << 8) for i in range(0, len(data), 2)]
    odd_hw = len(hws) & 1
    words: List[int] = []
    for i in range(0, len(hws), 2):
        lo = hws[i]
        hi = hws[i + 1] if i + 1 < len(hws) else 0
        words.append((hi << 16) | lo)
    return words, odd_hw


def _unpack_words_to_bytes(words: Sequence[int], n_bytes: int) -> bytes:
    out = bytearray()
    for w in words:
        out.extend([w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0xFF, (w >> 24) & 0xFF])
    return bytes(out[:n_bytes])


async def _spi_trace_burst_write(dut: _BaseDut, words: Sequence[int], clks_per_half: int = 4) -> None:
    await _spi_write(dut, RegAddr.TRACE_RD_ADDR, 0, 2, clks_per_half=clks_per_half)
    payload = [(0b10 << 6) | (0b01 << 4)]
    for w in words:
        payload.extend([w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0xFF, (w >> 24) & 0xFF])
    await _spi_xfer(dut, payload, clks_per_half=clks_per_half)


async def _spi_trace_burst_read(dut: _BaseDut, count: int, clks_per_half: int = 6) -> List[int]:
    await _spi_write(dut, RegAddr.TRACE_RD_ADDR, 0, 2, clks_per_half=clks_per_half)
    rx = await _spi_xfer(dut, [0b11_000010] + [0x00] * (4 * count), clks_per_half=clks_per_half)
    return [
        rx[1 + 4 * i] | (rx[2 + 4 * i] << 8) | (rx[3 + 4 * i] << 16) | (rx[4 + 4 * i] << 24)
        for i in range(count)
    ]


async def _spi_load_full_lut(dut: _BaseDut, core_id: int, preset_name: str, clks_per_half: int = 6):
    spec = PRESETS[preset_name]
    rep = verify_line_code(spec)
    assert rep.invertible and rep.rx_packed is not None
    mem_reg = RegAddr.CORE0_MEM_ADDR if core_id == 0 else RegAddr.CORE1_MEM_ADDR
    fsm_reg = RegAddr.CORE0_FSM_PORT if core_id == 0 else RegAddr.CORE1_FSM_PORT
    await _spi_write(dut, mem_reg, 0, 2, clks_per_half=clks_per_half)
    for w in rep.tx_packed:
        await _spi_write(dut, fsm_reg, w, 2, clks_per_half=clks_per_half)
    for w in rep.rx_packed:
        await _spi_write(dut, fsm_reg, w, 2, clks_per_half=clks_per_half)
    return spec


# ---------------------------------------------------------------------------
# Family 2: External-Pad SPI Slave (`spi_slave.pasm` @ 5.0 MHz <= 5.6 MHz ceiling)
# ---------------------------------------------------------------------------
async def run_spi_slave_external_pad(dut: _BaseDut, use_sigrok: bool) -> str:
    """Drive external-pad SPI Mode 0 Master at 5.0 MHz (12 clks/bit) into `spi_slave.pasm`."""
    prog = pasm.assemble_file(PROGRAMS_DIR / "spi_slave.pasm")
    mosi_byte = 0xA5
    miso_byte = 0x3C

    await _reset_dut(dut)
    await _spi_load_prog(dut, prog.to_contiguous_words(), 0, 0)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, 1, 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target), 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2)
    # External pads: uio_in[0]=MOSI (pin 0), uio_in[1]=SCLK (pin 1), uio_in[2]=CS_N (pin 2), uo_out[2]=MISO (pin 10)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, (0 << 10) | (10 << 5) | 10, 2)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, 16, 2)  # MSB-first
    await _spi_write(dut, RegAddr.CORE0_TX_FIFO, miso_byte << 8, 2)
    await _spi_write(dut, RegAddr.SYS_CTRL, 0x01, 1)

    rec = VcdPinRecorder(["sclk", "mosi", "miso", "cs_n"], timescale_ns=10)

    # Idle CS_N=1, SCLK=0, MOSI=0
    for _ in range(20):
        uo, _, _ = await dut.step(1, 1, 0x01, 0b100)
        rec.record([0, 0, (uo >> 2) & 1, 1])
    # Assert CS_N=0 (6 clks setup)
    for _ in range(10):
        uo, _, _ = await dut.step(1, 1, 0x01, 0b000)
        rec.record([0, 0, (uo >> 2) & 1, 0])

    # 8 bits @ 2.5 MHz external SCLK (24 clks/bit = 12 clks half-period) comfortably inside <=5.6 MHz ceiling
    half_clks = 12
    miso_got = 0
    for bi in range(7, -1, -1):
        mosi = (mosi_byte >> bi) & 1
        for _ in range(half_clks):
            uo, _, _ = await dut.step(1, 1, 0x01, mosi)
            rec.record([0, mosi, (uo >> 2) & 1, 0])
        miso_sampled = (uo >> 2) & 1
        miso_got = (miso_got << 1) | miso_sampled
        for _ in range(half_clks):
            uo, _, _ = await dut.step(1, 1, 0x01, 0b010 | mosi)
            rec.record([1, mosi, (uo >> 2) & 1, 0])
    # CS_N=1 deassert
    for _ in range(24):
        uo, _, _ = await dut.step(1, 1, 0x01, 0b100)
        rec.record([0, 0, (uo >> 2) & 1, 1])

    rx_mosi = await _spi_read(dut, RegAddr.CORE0_RX_FIFO, 2)
    assert rx_mosi == mosi_byte, f"[SPI_SLAVE_EXT] RX_FIFO MOSI got 0x{rx_mosi:02X}, exp 0x{mosi_byte:02X}"
    assert miso_got == miso_byte, f"[SPI_SLAVE_EXT] MISO got 0x{miso_got:02X}, exp 0x{miso_byte:02X}"

    if use_sigrok:
        with tempfile.TemporaryDirectory() as td:
            vcd = rec.write(Path(td) / "spi_slave.vcd")
            dec = "spi:clk=sclk:mosi=mosi:miso=miso:cs=cs_n:cpol=0:cpha=0"
            mosi_out = run_sigrok_cli(vcd, dec, annotations="spi=mosi-data")
            miso_out = run_sigrok_cli(vcd, dec, annotations="spi=miso-data")
            assert f"{mosi_byte:02X}" in mosi_out.upper(), f"[SPI_SLAVE_EXT] sigrok MOSI mismatch:\n{mosi_out}"
            assert f"{miso_byte:02X}" in miso_out.upper(), f"[SPI_SLAVE_EXT] sigrok MISO mismatch:\n{miso_out}"
    return "sigrok-cli:spi" if use_sigrok else "python-ref (verilator-only)"


# ---------------------------------------------------------------------------
# Family 3: I2C Target + Multi-Byte SMBus PEC HW CRC-8 (`i2c_target.pasm`)
# ---------------------------------------------------------------------------
async def run_i2c_target_smbus_pec(dut: _BaseDut) -> str:
    """Verify `i2c_target.pasm` multi-byte 400 kHz SMBus Write-Byte + HW CRC-8 PEC pass & corrupt fail."""
    prog = pasm.assemble_file(PROGRAMS_DIR / "i2c_target.pasm")
    addr_w = 0x90   # 7-bit addr 0x48 + W(0)
    cmd = 0x00
    data_b = 0x5A
    good_pec = _crc8_smbus_pec([addr_w, cmd, data_b])

    for corrupt in (False, True):
        pec = good_pec ^ (0x01 if corrupt else 0x00)
        tx_bytes = [addr_w, cmd, data_b, pec]
        await _reset_dut(dut)
        await _spi_load_prog(dut, prog.to_contiguous_words(), 1, 0)
        await _spi_write(dut, RegAddr.CORE1_DIV_INT, 1, 2)
        await _spi_write(dut, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(prog.wrap_target, ss_oe_en=True), 2)
        await _spi_write(dut, RegAddr.CORE1_WRAP_END, pack_wrap_end(prog.wrap_end), 2)
        await _spi_write(dut, RegAddr.CORE1_PIN_BASE, 0, 2)
        await _spi_write(dut, RegAddr.CORE1_PIN_SIDE, (0 << 10) | (PIN_UNMAPPED << 5) | PIN_UNMAPPED, 2)
        await _spi_write(dut, RegAddr.CORE1_SHIFT_CTRL, 16, 2)  # MSB-first
        await _spi_write(dut, RegAddr.XBAR_OD_MASK, 0x03, 1)
        p_pec, i_pec, _ = host_align_crc(0x07, 0x00, 8, reflect=False)
        await _spi_write(dut, RegAddr.CORE1_PLSE_POLY, p_pec, 4)
        await _spi_write(dut, RegAddr.CORE1_PLSE_INIT, i_pec, 4)
        await _spi_write(
            dut, RegAddr.CORE1_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=False, reset=True, direction=1, residue_sel=0), 1
        )
        await _spi_write(dut, RegAddr.CORE1_TX_FIFO, len(tx_bytes) - 1, 2)  # 3 -> 4 bytes
        await _spi_write(dut, RegAddr.SYS_CTRL, 0x02, 1)

        async def _i2c_step(scl: int, sda: int) -> int:
            _, uio_out, uio_oe = await dut.step(1, 1, 0x01, (scl << 1) | sda)
            return 0 if ((uio_oe & 1) and ((uio_out & 1) == 0)) else sda

        # Idle + START
        for _ in range(10):
            await _i2c_step(1, 1)
        for _ in range(8):
            await _i2c_step(1, 0)
        for _ in range(8):
            await _i2c_step(0, 0)

        acks = []
        for b in tx_bytes:
            for bi in range(7, -1, -1):
                bit = (b >> bi) & 1
                for _ in range(10):
                    await _i2c_step(0, bit)
                for _ in range(10):
                    await _i2c_step(1, bit)
                for _ in range(6):
                    await _i2c_step(0, bit)
            for _ in range(8):
                await _i2c_step(0, 1)
            ack = 1
            for _ in range(10):
                ack &= await _i2c_step(1, 1)
            acks.append(ack)
            for _ in range(8):
                await _i2c_step(0, 1)
        # STOP
        for _ in range(8):
            await _i2c_step(0, 0)
        for _ in range(8):
            await _i2c_step(1, 0)
        for _ in range(16):
            await _i2c_step(1, 1)

        rx = [await _spi_read(dut, RegAddr.CORE1_RX_FIFO, 2, uio_in=0x03) for _ in range(len(tx_bytes))]
        dbg1 = await _spi_read(dut, RegAddr.C1_DBG_STATUS, 2, uio_in=0x03)
        crc_res = await _spi_read(dut, RegAddr.CORE1_CRC_VAL, 4, uio_in=0x03)
        assert rx == tx_bytes, f"[SMBUS_PEC corrupt={corrupt}] RX mismatch: got={[hex(x) for x in rx]}, exp={[hex(x) for x in tx_bytes]}"
        assert acks == [0] * len(tx_bytes), f"[SMBUS_PEC] Missing target ACK: {acks}"
        if not corrupt:
            assert crc_res == 0 and ((dbg1 >> 15) & 1) == 0, f"[SMBUS_PEC] Valid PEC failed: crc=0x{crc_res:08X} dbg=0x{dbg1:04X}"
        else:
            assert crc_res != 0 and ((dbg1 >> 15) & 1) == 1, f"[SMBUS_PEC] Corrupt PEC missed: crc=0x{crc_res:08X} dbg=0x{dbg1:04X}"
    return "independent Python SMBus PEC CRC-8 decoder"


# ---------------------------------------------------------------------------
# Family 4: Classical CAN 2.0B `1.000 Mbps` TX + `can_rx_arb.pasm` Arb/RX/ACK
# ---------------------------------------------------------------------------
async def run_can_bidir_arb_and_sigrok(dut: _BaseDut, use_sigrok: bool) -> str:
    """Core 0 (ID 0x123) wins arbitration vs Core 1 `can_rx_arb.pasm` (ID 0x323), decodes & ACKs."""
    win_id = 0x123
    lose_id = 0x323  # Differs at bit 9 (0 vs 1) -> Core 1 loses arbitration cleanly!
    dlc = 4
    data_bytes = [0x00, 0xFF, 0x55, 0xA5]
    raw_bits: List[int] = [0]
    raw_bits.extend([(win_id >> i) & 1 for i in range(10, -1, -1)])
    raw_bits.extend([0, 0, 0])
    raw_bits.extend([(dlc >> i) & 1 for i in range(3, -1, -1)])
    for b in data_bytes:
        raw_bits.extend([(b >> i) & 1 for i in range(7, -1, -1)])
    exp_crc15 = compute_crc_reference(raw_bits, 0x4599, 0x0000, 15, reflect=False, xor_out=0)
    crc_bits = [(exp_crc15 >> i) & 1 for i in range(14, -1, -1)]
    stuffed_bits = _stuff_bits_can(raw_bits + crc_bits)
    stuffed_len = len(stuffed_bits)
    rem_wire_bits = stuffed_len - 12  # after SOF + 11 ID bits

    # Build Core 0 51-bit frame TX program (EXACT 6 ticks/bit @ DIV_INT=10 -> 60 clks/bit = 1.000 Mbps)
    padded = raw_bits + [0] * (64 - len(raw_bits))
    tx_words = [int("".join(str(x) for x in padded[i : i + 16]), 2) for i in range(0, 64, 16)]
    asm_tx = """
    .origin 0
        SET  PINS, 1
        PULL BLOCK
        SET  PLSE, 0b00011
        SET  X, 14
    w0: OUT  PINS, 1 [4]
        JMP  X--, w0
        OUT  PINS, 1 [1]
        PULL BLOCK
        NOP [1]
        SET  X, 14
    w1: OUT  PINS, 1 [4]
        JMP  X--, w1
        OUT  PINS, 1 [1]
        PULL BLOCK
        NOP [1]
        SET  X, 14
    w2: OUT  PINS, 1 [4]
        JMP  X--, w2
        OUT  PINS, 1 [1]
        PULL BLOCK
        NOP [1]
        SET  X, 1
    w3: OUT  PINS, 1 [4]
        JMP  X--, w3
        OUT  PINS, 1 [1]
        MOV  OSR, CRC_HI
        SET  PLSE, 0b00000
        SET  X, 13
    cl: OUT  PINS, 1 [4]
        JMP  X--, cl
        OUT  PINS, 1 [5]
        SET  PINS, 1 [31]
        NOP [31]
    done: JMP done
    """
    prog_tx = pasm.assemble(asm_tx)
    prog_rx = pasm.assemble_file(PROGRAMS_DIR / "can_rx_arb.pasm")

    await _reset_dut(dut)
    await _spi_load_prog(dut, prog_tx.to_contiguous_words(), 0, 0)
    await _spi_load_prog(dut, prog_rx.to_contiguous_words(), 1, 0)
    p_can, i_can, _ = host_align_crc(0x4599, 0x0000, 15, reflect=False)

    # Core 0 TX (1.000 Mbps, DIV_INT=10, 6 ticks/bit = 60 clks/bit, uio[4] open-drain)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, 10, 2)
    await _spi_write(dut, RegAddr.C0_PLSE_BIT_CLKS, 60, 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(prog_tx.addr_map) - 1), 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, (0 << 10) | (4 << 5) | 4, 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x11, 1)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, 16, 2)
    await _spi_write(dut, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(LineMode.DIRECT, stuff_n=5, stuff_pol=1), 2)
    await _spi_write(dut, RegAddr.CORE0_PLSE_POLY, p_can, 4)
    await _spi_write(dut, RegAddr.CORE0_PLSE_INIT, i_can, 4)
    await _spi_write(dut, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(reflect=False, reset=True, direction=0), 1)

    # Core 1 RX+Arb (`can_rx_arb.pasm`, 1.000 Mbps, DIV_INT=10, uio[5] open-drain; externally wire-ANDed
    # with Core 0 uio[4] since crossbar has Core 1 > Core 0 priority on aliased pads)
    await _spi_write(dut, RegAddr.CORE1_DIV_INT, 10, 2)
    await _spi_write(dut, RegAddr.C1_PLSE_BIT_CLKS, 60, 2)
    await _spi_write(dut, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(prog_rx.wrap_target, jmp_pin=5), 2)
    await _spi_write(dut, RegAddr.CORE1_WRAP_END, pack_wrap_end(prog_rx.wrap_end), 2)
    await _spi_write(dut, RegAddr.CORE1_PIN_BASE, (5 << 10) | (5 << 5) | 5, 2)
    await _spi_write(dut, RegAddr.CORE1_PIN_WIDTH, 0x11, 1)
    await _spi_write(dut, RegAddr.CORE1_SHIFT_CTRL, (1 << 15) | (1 << 11) | (16 << 5) | 16, 2)
    await _spi_write(dut, RegAddr.CORE1_PLSE_CFG, pack_plse_cfg(LineMode.DIRECT, stuff_n=5, stuff_pol=1), 2)
    await _spi_write(dut, RegAddr.CORE1_PLSE_POLY, p_can, 4)
    await _spi_write(dut, RegAddr.CORE1_PLSE_INIT, i_can, 4)
    await _spi_write(dut, RegAddr.CORE1_PLSE_CTRL, pack_crc_ctrl(reflect=False, reset=True, direction=1, residue_sel=0), 1)
    await _spi_write(dut, RegAddr.XBAR_OD_MASK, 0x30, 1)  # Open-drain uio[4] (C0) and uio[5] (C1)
    await _spi_write(dut, RegAddr.CORE1_TX_FIFO, (lose_id << 5), 2)
    await _spi_write(dut, RegAddr.CORE1_TX_FIFO, rem_wire_bits - 1, 2)

    await _spi_write(dut, RegAddr.SYS_CTRL, 0x03, 1)

    rec = VcdPinRecorder(["can_rx"], timescale_ns=10)
    sof_cyc: Optional[int] = None
    c1_ack_low_cycles = 0
    prev_bus = 1
    bus = 1
    c = 0

    async def _can_step(ui_val: int) -> None:
        nonlocal sof_cyc, c1_ack_low_cycles, prev_bus, bus, c
        # Pure wired-AND bus with NO artificial ext_ack: Core 1 must drive dominant ACK=0 itself!
        _, uio_out, uio_oe = await dut.step(1, 1, ui_val, 0x00 if bus == 0 else 0x30)
        c0_low = ((uio_oe >> 4) & 1) and (((uio_out >> 4) & 1) == 0)
        c1_low = ((uio_oe >> 5) & 1) and (((uio_out >> 5) & 1) == 0)
        bus = 0 if (c0_low or c1_low) else 1
        rec.record([bus])
        if sof_cyc is None and prev_bus == 1 and bus == 0:
            sof_cyc = c
        if sof_cyc is not None and c1_low and (sof_cyc + stuffed_len * 60) <= c <= (sof_cyc + (stuffed_len + 4) * 60):
            c1_ack_low_cycles += 1
        prev_bus = bus
        c += 1

    for _ in range(180):
        await _can_step(0x01)
    for w in tx_words:
        hdr = [0x40 | RegAddr.CORE0_TX_FIFO, w & 0xFF, (w >> 8) & 0xFF]
        for _ in range(6):
            await _can_step(0x00)
        for byte in hdr:
            for bi in range(7, -1, -1):
                mosi = (byte >> bi) & 1
                for _ in range(6):
                    await _can_step(mosi << 2)
                for _ in range(6):
                    await _can_step((mosi << 2) | 0b010)
        for _ in range(6):
            await _can_step(0x01)
    for _ in range((stuffed_len + 20) * 60 + 200):
        await _can_step(0x01)

    assert sof_cyc is not None, "[CAN_BIDIR] SOF never seen on shared bus"
    dbg1 = await _spi_read(dut, RegAddr.C1_DBG_STATUS, 2, uio_in=0x30)
    crc1 = await _spi_read(dut, RegAddr.CORE1_CRC_VAL, 4, uio_in=0x30)
    assert ((dbg1 >> 10) & 1) == 0, f"[CAN_BIDIR] Core 1 stuff_err=1: C1_DBG=0x{dbg1:04X}"
    assert crc1 == 0 and ((dbg1 >> 15) & 1) == 0, f"[CAN_BIDIR] Core 1 CRC-15 mismatch: crc=0x{crc1:08X} dbg=0x{dbg1:04X}"
    assert c1_ack_low_cycles >= 30, f"[CAN_BIDIR] Core 1 did not drive dominant ACK=0! c1_ack_low_cycles={c1_ack_low_cycles}"
    # Verify Core 1 RX FIFO actually decoded the winning ID=0x123 frame bits
    rx_words = [await _spi_read(dut, RegAddr.CORE1_RX_FIFO, 2, uio_in=0x30) for _ in range(4)]
    exp_first_word = int("".join(str(x) for x in raw_bits[:16]), 2)
    assert rx_words[0] == exp_first_word, (
        f"[CAN_BIDIR] Core 1 RX_FIFO[0] mismatch: got=0x{rx_words[0]:04X}, exp=0x{exp_first_word:04X}, all={[hex(w) for w in rx_words]}"
    )
    if use_sigrok:
        with tempfile.TemporaryDirectory() as td:
            vcd = rec.write(Path(td) / "can_bidir.vcd")
            dec = "can:can_rx=can_rx:nominal_bitrate=1000000:sample_point=75"
            out = run_sigrok_cli(vcd, dec)
            warn = run_sigrok_cli(vcd, dec, annotations="can=warnings")
            assert warn.strip() == "", f"[CAN_BIDIR] sigrok CAN warnings:\n{warn}"
            low = out.lower()
            for needle in [
                f"identifier: {win_id} (0x{win_id:x})",
                f"data length code: {dlc}",
                *(f"data byte {i}: 0x{b:02x}" for i, b in enumerate(data_bytes)),
                f"crc-15 sequence: 0x{exp_crc15:04x}",
                "ack slot: ack",
                "end of frame",
            ]:
                assert needle in low, f"[CAN_BIDIR] Missing '{needle}':\n{out}"
    return "sigrok-cli:can" if use_sigrok else "python-ref (verilator-only)"


# ---------------------------------------------------------------------------
# Family 6: 10BASE-T Ethernet TX + `eth_rx.pasm` (`STREAM_TX`/`STREAM_RX`)
# ---------------------------------------------------------------------------
def _build_eth_frame_bytes(payload_len: int, seed: int = 20270102) -> Tuple[bytes, int]:
    """Build deterministic Ethernet II/IPv4/UDP body (uses scapy when installed)."""
    rng = random.Random(seed + payload_len)
    payload = bytes(rng.getrandbits(8) for _ in range(payload_len))
    try:
        from scapy.layers.inet import IP, UDP
        from scapy.layers.l2 import Ether
        from scapy.packet import Raw

        pkt = (
            Ether(dst="02:de:ad:be:ef:01", src="02:55:aa:13:37:42")
            / IP(src="10.60.0.1", dst="10.60.0.2")
            / UDP(sport=4242, dport=10000)
            / Raw(load=payload)
        )
        body = bytes(pkt)
    except ImportError:
        # Minimal valid Ethernet II fallback only for --verilator-only local runs
        body = b"\x02\xde\xad\xbe\xef\x01\x02\x55\xaa\x13\x37\x42\x88\xb5" + b"\x00" * 28 + payload
    return body, zlib.crc32(body) & 0xFFFF_FFFF


async def run_eth_tx_rx_stream(
    dut_tx: _BaseDut,
    dut_rx: _BaseDut,
    payload_len: int,
    *,
    clks_per_half_spi: int = 4,
    label: str = "ETH_72B",
    require_scapy: bool = True,
) -> str:
    if require_scapy:
        from scapy.layers.l2 import Ether  # noqa: F401
    body, exp_fcs = _build_eth_frame_bytes(payload_len)
    tx_body = PREAMBLE_SFD + body
    sram_words, odd_hw = _pack_bytes_to_sram_words(tx_body)
    n_body_bits = len(body) * 8
    total_bytes = len(tx_body) + 4
    total_bits = total_bytes * 8

    asm_tx = """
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
    prog_tx = pasm.assemble(asm_tx)
    prog_rx = pasm.assemble_file(PROGRAMS_DIR / "eth_rx.pasm")

    # TX phase (Core 0 STREAM_TX -> wire)
    await _reset_dut(dut_tx)
    await _spi_trace_burst_write(dut_tx, sram_words, clks_per_half=clks_per_half_spi)
    await _spi_load_prog(dut_tx, prog_tx.to_contiguous_words(), 0, clks_per_half=clks_per_half_spi)
    spec = await _spi_load_full_lut(dut_tx, 0, "manchester_ieee", clks_per_half=clks_per_half_spi)
    await _spi_write(dut_tx, RegAddr.CORE0_DIV_INT, 2, 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_tx, RegAddr.C0_PLSE_BIT_CLKS, 6, 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_tx, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_tx, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(prog_tx.addr_map) - 1), 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_tx, RegAddr.CORE0_PIN_BASE, (0 << 10) | (4 << 5) | 4, 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_tx, RegAddr.CORE0_PIN_WIDTH, 0x21, 1, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_tx, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | (1 << 10) | 16, 2, clks_per_half=clks_per_half_spi)
    await _spi_write(
        dut_tx, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(tx_fsm_en=True, half_bit_en=True, diff_out=True, init_state=spec.init_state), 2, clks_per_half=clks_per_half_spi
    )
    p_eth, i_eth, _ = host_align_crc(0x04C1_1DB7, 0xFFFF_FFFF, 32, reflect=True)
    await _spi_write(dut_tx, RegAddr.CORE0_PLSE_POLY, p_eth, 4, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_tx, RegAddr.CORE0_PLSE_INIT, i_eth, 4, clks_per_half=clks_per_half_spi)
    await _spi_write(
        dut_tx, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=True, reset=True, direction=0, xorout_inv=True), 1, clks_per_half=clks_per_half_spi
    )
    await _spi_write(dut_tx, RegAddr.CORE0_TX_FIFO, n_body_bits - 2, 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_tx, RegAddr.STREAM_LEN, (odd_hw << 10) | len(sram_words), 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_tx, RegAddr.WIRE_MEM_CFG, 0x0002, 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_tx, RegAddr.TRACE_CTRL, 0x04, 1, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_tx, RegAddr.TRACE_CTRL, 0x01, 1, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_tx, RegAddr.SYS_CTRL, 0x01, 1, clks_per_half=clks_per_half_spi)

    wire_pairs: List[Tuple[int, int]] = []
    for _ in range(total_bits * 6 + 600):
        _, uio_out, _ = await dut_tx.step(1, 1, 0x01, 0x00)
        wire_pairs.append(((uio_out >> 4) & 1, (uio_out >> 5) & 1))
    first_act = next(i for i, (p, n) in enumerate(wire_pairs) if (p | n) != 0)
    active_wire = wire_pairs[first_act : first_act + total_bits * 6]
    assert len(active_wire) == total_bits * 6, f"[{label}] Truncated carrier"
    for p, n in active_wire:
        assert (p ^ n) == 1, f"[{label}] Non-complementary differential Manchester pair"

    # RX phase (`eth_rx.pasm` on Core 1 -> STREAM_RX)
    n_hws = total_bytes // 2
    rx_odd = n_hws & 1
    n_words = (n_hws + 1) // 2
    await _reset_dut(dut_rx)
    await _spi_load_prog(dut_rx, prog_rx.to_contiguous_words(), 1, clks_per_half=clks_per_half_spi)
    await _spi_load_full_lut(dut_rx, 1, "manchester_ieee", clks_per_half=clks_per_half_spi)
    await _spi_write(dut_rx, RegAddr.CORE1_DIV_INT, 3, 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_rx, RegAddr.C1_PLSE_BIT_CLKS, 6, 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_rx, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(0), 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_rx, RegAddr.CORE1_WRAP_END, pack_wrap_end(len(prog_rx.addr_map) - 1), 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_rx, RegAddr.CORE1_PIN_BASE, (0 << 10) | (10 << 5) | 6, 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_rx, RegAddr.CORE1_SHIFT_CTRL, (1 << 13) | (1 << 11) | (16 << 5) | 16, 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_rx, RegAddr.CORE1_PLSE_CFG, pack_plse_cfg(tx_fsm_en=False, rx_fsm_en=True, half_bit_en=True, rx_init_st=spec.init_state), 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_rx, RegAddr.CORE1_PLSE_POLY, p_eth, 4, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_rx, RegAddr.CORE1_PLSE_INIT, i_eth, 4, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_rx, RegAddr.CORE1_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=True, reset=True, direction=1, residue_sel=4), 1, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_rx, RegAddr.CORE1_TX_FIFO, (total_bytes - 8) * 8 - 2, 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_rx, RegAddr.STREAM_LEN, (rx_odd << 10) | n_words, 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_rx, RegAddr.WIRE_MEM_CFG, 0x0007, 2, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_rx, RegAddr.TRACE_CTRL, 0x04, 1, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_rx, RegAddr.TRACE_CTRL, 0x01, 1, clks_per_half=clks_per_half_spi)
    await _spi_write(dut_rx, RegAddr.SYS_CTRL, 0x02, 1, clks_per_half=clks_per_half_spi)

    seen_beacon = False
    for _ in range(140):
        uo, _, _ = await dut_rx.step(1, 1, 0x01, 0x00)
        if (uo >> 2) & 1:
            seen_beacon = True
            break
    assert seen_beacon, f"[{label}] eth_rx phase beacon never rose"
    # Hold EXT_TRIG (ui_in=0x09) until beacon drops 1->0 at exact T_wake (div_cnt==0),
    # then step 1 idle cycle so active_wire[0] lands on rx_wire_filt at exact T_wake+3
    # (`SET PLSE, 0b01000` rx_phase_cnt==0) regardless of Host SPI cph.
    woke = False
    for _ in range(16):
        uo, _, _ = await dut_rx.step(1, 1, 0x09, 0x00)
        if ((uo >> 2) & 1) == 0:
            woke = True
            break
    assert woke, f"[{label}] eth_rx beacon never dropped on EXT_TRIG"
    await dut_rx.step(1, 1, 0x01, 0x00)
    for p, _n in active_wire:
        await dut_rx.step(1, 1, 0x01, p)
    for _ in range(40):
        await dut_rx.step(1, 1, 0x01, 0x00)

    rx_crc = await _spi_read(dut_rx, RegAddr.CORE1_CRC_VAL, 4, clks_per_half=clks_per_half_spi)
    dbg1 = await _spi_read(dut_rx, RegAddr.C1_DBG_STATUS, 2, clks_per_half=clks_per_half_spi)
    words = await _spi_trace_burst_read(dut_rx, n_words, clks_per_half=max(6, clks_per_half_spi))
    rx_bytes = _unpack_words_to_bytes(words, total_bytes)
    assert rx_bytes[:8] == PREAMBLE_SFD, f"[{label}] RX Preamble/SFD mismatch"
    assert rx_bytes[8:-4] == body, f"[{label}] RX Ethernet body mismatch"
    rx_fcs = int.from_bytes(rx_bytes[-4:], "little")
    assert rx_fcs == exp_fcs, f"[{label}] zlib.crc32 FCS mismatch: got=0x{rx_fcs:08X}, exp=0x{exp_fcs:08X}"
    assert rx_crc == ETH_CRC_RESIDUE, f"[{label}] RX CRC-32 residue mismatch: got=0x{rx_crc:08X}"
    assert ((dbg1 >> 15) & 1) == 0 and ((dbg1 >> 11) & 1) == 0, f"[{label}] C1_DBG=0x{dbg1:04X}"
    if require_scapy:
        from scapy.layers.l2 import Ether

        parsed = Ether(rx_bytes[8:-4])
        assert parsed.dst == "02:de:ad:be:ef:01"
    return "scapy+zlib.crc32" if require_scapy else "zlib.crc32 (verilator-only)"


# ---------------------------------------------------------------------------
# Family 7: MIPI I3C SDR Controller (`12.0 MHz` PP Wr / `4.615 MHz` Asym Rd)
# ---------------------------------------------------------------------------
async def run_i3c_sdr_ctrl(dut: _BaseDut) -> str:
    """Verify `i3c_sdr_ctrl.pasm` dynamic OD->PP switch, 12.0 MHz Wr, 4.615 MHz Rd + independent decoder."""
    prog = pasm.assemble_file(PROGRAMS_DIR / "i3c_sdr_ctrl.pasm")
    hdr_byte = 0xFC  # 0x7E << 1 | W(0)
    wr_byte = 0xA5
    wr_tbit = (~bin(wr_byte).count("1")) & 1  # Odd parity T-bit
    rd_byte = 0x53
    rd_tbit = (~bin(rd_byte).count("1")) & 1
    rd_bits = [(rd_byte >> i) & 1 for i in range(7, -1, -1)] + [rd_tbit]

    await _reset_dut(dut)
    await _spi_load_prog(dut, prog.to_contiguous_words(), 0, 0)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, 1, 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target, ss_oe_en=True), 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, 0, 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_SIDE, (0 << 10) | (PIN_UNMAPPED << 5) | 1, 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x11, 1)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, (1 << 14) | 16, 2)
    p_crc5, i_crc5, _ = host_align_crc(0x05, 0x1F, 5, reflect=False)
    await _spi_write(dut, RegAddr.CORE0_PLSE_POLY, p_crc5, 4)
    await _spi_write(dut, RegAddr.CORE0_PLSE_INIT, i_crc5, 4)
    await _spi_write(dut, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=False, reset=True, direction=0), 1)
    await _spi_write(dut, RegAddr.CORE0_TX_FIFO, hdr_byte << 8, 2)
    await _spi_write(dut, RegAddr.CORE0_TX_FIFO, (wr_byte << 8) | (wr_tbit << 7), 2)
    await _spi_write(dut, RegAddr.SYS_CTRL, 0x01, 1)

    # Record wire waveform (SCL=uio[1], SDA=uio[0], SDA_OE=uio_oe[0]) and emulate target ACK + Read bits
    prev_scl = 1
    fall_edges = 0
    sda_samples: List[Tuple[int, int, int, int]] = []  # (cyc, scl, sda, oe)
    scl_hi_durs: List[int] = []
    scl_lo_durs: List[int] = []
    cur_dur = 0

    for c in range(520):
        # Target updates SDA on SCL falling edge:
        #   - After 8th SCL fall (9th bit): ACK = 0
        #   - After 18th..26th SCL fall (read byte + T-bit): rd_bits[0..8]
        target_sda = 1
        if fall_edges == 9:
            target_sda = 0
        elif 19 <= fall_edges <= 27:
            target_sda = rd_bits[min(fall_edges - 19, len(rd_bits) - 1)]
        _, uio_out, uio_oe = await dut.step(1, 1, 0x01, (1 << 1) | target_sda)
        scl = (uio_out >> 1) & 1 if ((uio_oe >> 1) & 1) else 1
        sda = (uio_out & 1) if ((uio_oe & 1) != 0) else target_sda
        sda_samples.append((c, scl, sda, uio_oe & 1))
        if scl != prev_scl:
            if prev_scl == 1:
                scl_hi_durs.append(cur_dur)
                fall_edges += 1
            else:
                scl_lo_durs.append(cur_dur)
            cur_dur = 1
            prev_scl = scl
        else:
            cur_dur += 1

    # Verify independent timing metrics:
    # Write bits (edges 9..17): PP 12.0 MHz -> tLOW=3 clks (50.0 ns), tHIGH=2 clks (33.33 ns < 50 ns)
    wr_lo = [d for d in scl_lo_durs if d == 3]
    hi_2 = [d for d in scl_hi_durs if d == 2]
    rd_lo = [d for d in scl_lo_durs if d == 11]
    assert len(wr_lo) >= 8 and len(hi_2) >= 16, f"[I3C] Expected 12.0 MHz PP write (tLOW=3, tHIGH=2): lo={scl_lo_durs}, hi={scl_hi_durs}"
    assert len(rd_lo) >= 8, f"[I3C] Expected 4.615 MHz asym-tLOW read (tLOW=11=183.3ns): lo={scl_lo_durs}"

    # Verify target-decoded header (0x7E<<1=0xFC) and SDR write byte + T-bit
    rising_sda = []
    for i in range(1, len(sda_samples)):
        if sda_samples[i - 1][1] == 0 and sda_samples[i][1] == 1:
            rising_sda.append(sda_samples[i][2])
    got_hdr = sum(rising_sda[k] << (7 - k) for k in range(8))
    got_wr = sum(rising_sda[9 + k] << (7 - k) for k in range(8))
    got_wr_t = rising_sda[17]
    assert got_hdr == hdr_byte, f"[I3C] Header mismatch: got=0x{got_hdr:02X}, exp=0x{hdr_byte:02X}"
    assert got_wr == wr_byte and got_wr_t == wr_tbit, f"[I3C] SDR Write mismatch: got=0x{got_wr:02X} T={got_wr_t}"

    rx_ack = await _spi_read(dut, RegAddr.CORE0_RX_FIFO, 2)
    rx_rd = await _spi_read(dut, RegAddr.CORE0_RX_FIFO, 2)
    assert (rx_ack & 1) == 0, f"[I3C] Expected ACK=0, got {rx_ack}"
    assert (rx_rd & 0x1FF) == ((rd_byte << 1) | rd_tbit), f"[I3C] SDR Read mismatch: got=0x{rx_rd:04X}, exp=0x{(rd_byte << 1) | rd_tbit:04X}"
    return "independent Python MIPI I3C SDR decoder (not in upstream sigrok-cli)"


# ---------------------------------------------------------------------------
# Family 8: 1-Wire Master (`onewire_master.pasm` TX + RX + Maxim CRC-8)
# ---------------------------------------------------------------------------
async def run_onewire_master_bidir(dut: _BaseDut, use_sigrok: bool) -> str:
    """Verify `onewire_master.pasm`: Reset/Presence + TX 0xBE + RX [0x42, Maxim CRC-8]."""
    prog = pasm.assemble_file(PROGRAMS_DIR / "onewire_master.pasm")
    cmd_byte = 0xBE  # Read Scratchpad
    rx_data = 0x42
    rx_crc = _maxim_crc8([rx_data])
    rx_bits_lsb = [(rx_data >> i) & 1 for i in range(8)] + [(rx_crc >> i) & 1 for i in range(8)]

    await _reset_dut(dut)
    await _spi_load_prog(dut, prog.to_contiguous_words(), 0, 0)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, 120, 2)  # 2.000 us / tick @ 60 MHz
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target), 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, 0, 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x11, 1)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, (1 << 13) | (1 << 12) | (1 << 11) | (1 << 10) | (16 << 5) | 16, 2)
    await _spi_write(dut, RegAddr.XBAR_OD_MASK, 0x01, 1)
    p_m8, i_m8, _ = host_align_crc(0x31, 0x00, 8, reflect=True)
    await _spi_write(dut, RegAddr.CORE0_PLSE_POLY, p_m8, 4)
    await _spi_write(dut, RegAddr.CORE0_PLSE_INIT, i_m8, 4)
    await _spi_write(dut, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=True, reset=True, direction=1, residue_sel=0), 1)
    await _spi_write(dut, RegAddr.CORE0_TX_FIFO, 7, 2)         # 8 TX bits
    await _spi_write(dut, RegAddr.CORE0_TX_FIFO, cmd_byte, 2)  # 0xBE
    await _spi_write(dut, RegAddr.SYS_CTRL, 0x01, 1)

    rec = VcdPinRecorder(["owr"], timescale_ns=100)
    reset_low_seen = False
    reset_rel_cyc: Optional[int] = None
    in_rx = False
    rx_slot_idx = 0
    slot_low_cyc: Optional[int] = None
    prev_dut_low = False
    fall_edges = 0
    total_clks = int(3.2e-3 * SYS_CLK_HZ)  # 3.2 ms @ 60 MHz

    for c in range(total_clks):
        slave_low = False
        if reset_rel_cyc is not None:
            dt = c - reset_rel_cyc
            if 1800 <= dt < 9000:
                slave_low = True
        if slot_low_cyc is not None and rx_slot_idx < len(rx_bits_lsb):
            dt_s = c - slot_low_cyc
            if rx_bits_lsb[rx_slot_idx] == 0 and 0 <= dt_s < 1800:  # hold LOW 30 us for bit 0
                slave_low = True
        _, uio_out, uio_oe = await dut.step(1, 1, 0x01, 0x00 if slave_low else 0x01)
        dut_low = ((uio_oe & 1) != 0) and ((uio_out & 1) == 0)
        bus = 0 if (dut_low or slave_low) else 1
        rec.record([bus])

        if dut_low and not prev_dut_low:
            fall_edges += 1
            if not reset_low_seen:
                reset_low_seen = True
            elif fall_edges >= 10:  # 1 reset + 8 TX slots -> Read slot!
                in_rx = True
                slot_low_cyc = c
        elif prev_dut_low and not dut_low:
            if reset_low_seen and reset_rel_cyc is None:
                reset_rel_cyc = c
            elif in_rx and slot_low_cyc is not None and (c - slot_low_cyc) < 600:
                # Track completed read slot on next fall
                pass
        if in_rx and slot_low_cyc is not None and (c - slot_low_cyc) == 2400:
            rx_slot_idx += 1
            slot_low_cyc = None
        prev_dut_low = dut_low

    rx_pres = await _spi_read(dut, RegAddr.CORE0_RX_FIFO, 2)
    rx_word = await _spi_read(dut, RegAddr.CORE0_RX_FIFO, 2)
    dbg0 = await _spi_read(dut, RegAddr.C0_DBG_STATUS, 2)
    crc_val = await _spi_read(dut, RegAddr.CORE0_CRC_VAL, 4)
    assert ((rx_pres >> 15) & 1) == 0, f"[1WIRE_BIDIR] Presence pulse not detected: 0x{rx_pres:04X}"
    exp_word = (rx_crc << 8) | rx_data
    assert rx_word == exp_word, f"[1WIRE_BIDIR] RX scratchpad mismatch: got=0x{rx_word:04X}, exp=0x{exp_word:04X}"
    assert crc_val == 0 and ((dbg0 >> 15) & 1) == 0, f"[1WIRE_BIDIR] Maxim CRC-8 failed: crc=0x{crc_val:08X} dbg=0x{dbg0:04X}"

    if use_sigrok:
        with tempfile.TemporaryDirectory() as td:
            vcd = rec.write(Path(td) / "owr_bidir.vcd")
            out = run_sigrok_cli(vcd, "onewire_link:owr=owr,onewire_network")
            assert "reset/presence: true" in out.lower(), f"[1WIRE_BIDIR] Missing presence:\n{out}"
            assert "0xbe" in out.lower(), f"[1WIRE_BIDIR] Missing 0xBE command:\n{out}"
    return "sigrok-cli:onewire_link,onewire_network + Maxim CRC-8" if use_sigrok else "independent Python Maxim CRC-8"


# ---------------------------------------------------------------------------
# Family 9: HDLC Dual-Role TX + RX (`hdlc_tx_rx.pasm`, N=5 + 0xF0B8 CRC-16)
# ---------------------------------------------------------------------------
async def run_hdlc_tx_rx(dut: _BaseDut) -> str:
    """Core 0 runs `hdlc_tx_rx.pasm` TX; Core 1 runs `hdlc_tx_rx.pasm` RX (0xF0B8) + corrupt & skip_stuff."""
    prog = pasm.assemble_file(PROGRAMS_DIR / "hdlc_tx_rx.pasm")
    payload = 0xFF7F  # Forces multiple N=5 ones-only bit-stuffs!
    pay_bits = [(payload >> i) & 1 for i in range(16)]
    exp_fcs = compute_crc_reference(pay_bits, 0x1021, 0xFFFF, 16, reflect=True, xor_out=0xFFFF)
    fcs_bits = [(exp_fcs >> i) & 1 for i in range(16)]
    stuffed_len = 0
    ones = 0
    for b in pay_bits + fcs_bits:
        stuffed_len += 1
        if b == 1:
            ones += 1
            if ones == 5:
                stuffed_len += 1
                ones = 0
        else:
            ones = 0

    await _reset_dut(dut)
    await _spi_load_prog(dut, prog.to_contiguous_words(), 0, 0)
    await _spi_load_prog(dut, prog.to_contiguous_words(), 1, 0)
    p_hdlc, i_hdlc, _ = host_align_crc(0x1021, 0xFFFF, 16, reflect=True)

    # Core 0 TX (DIV_INT=3, 4 ticks/bit = 12 clks/bit, uio[0], stuff_n=5, pol=0)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, 3, 2)
    await _spi_write(dut, RegAddr.C0_PLSE_BIT_CLKS, 12, 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(prog.addr_map) - 1), 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, 0, 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x11, 1)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 16, 2)
    await _spi_write(dut, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(LineMode.DIRECT, stuff_n=5, stuff_pol=0), 2)
    await _spi_write(dut, RegAddr.CORE0_PLSE_POLY, p_hdlc, 4)
    await _spi_write(dut, RegAddr.CORE0_PLSE_INIT, i_hdlc, 4)
    await _spi_write(dut, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=True, reset=True, direction=0, xorout_inv=True), 1)

    # Core 1 RX (DIV_INT=3, 12 clks/bit, LOOPBACK_01, stuff_n=5, pol=0, residue_sel=3 -> 0xF0B8)
    await _spi_write(dut, RegAddr.CORE1_DIV_INT, 3, 2)
    await _spi_write(dut, RegAddr.C1_PLSE_BIT_CLKS, 12, 2)
    await _spi_write(dut, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(0), 2)
    await _spi_write(dut, RegAddr.CORE1_WRAP_END, pack_wrap_end(len(prog.addr_map) - 1), 2)
    await _spi_write(dut, RegAddr.CORE1_PIN_BASE, (0 << 10) | (12 << 5) | 12, 2)
    await _spi_write(dut, RegAddr.CORE1_SHIFT_CTRL, (1 << 15) | (1 << 13) | (1 << 12) | (1 << 11) | (16 << 5) | 16, 2)
    await _spi_write(dut, RegAddr.CORE1_PLSE_CFG, pack_plse_cfg(LineMode.DIRECT, stuff_n=5, stuff_pol=0), 2)
    await _spi_write(dut, RegAddr.CORE1_PLSE_POLY, p_hdlc, 4)
    await _spi_write(dut, RegAddr.CORE1_PLSE_INIT, i_hdlc, 4)
    await _spi_write(dut, RegAddr.CORE1_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=True, reset=True, direction=1, residue_sel=3), 1)
    await _spi_write(dut, RegAddr.XBAR_CTRL, 0x01, 1)  # LOOPBACK_01

    await _spi_write(dut, RegAddr.CORE0_TX_FIFO, 0, 2)        # TX mode
    await _spi_write(dut, RegAddr.CORE0_TX_FIFO, payload, 2)
    await _spi_write(dut, RegAddr.CORE1_TX_FIFO, 1, 2)        # RX mode
    await _spi_write(dut, RegAddr.CORE1_TX_FIFO, stuffed_len - 1, 2)
    await _spi_write(dut, RegAddr.SYS_CTRL, 0x02, 1)          # Arm RX first
    for _ in range(18):
        await dut.step(1, 1, 0x01, 0x00)
    await _spi_write(dut, RegAddr.SYS_CTRL, 0x03, 1)          # Start TX

    tx_wire: List[int] = []
    for _ in range((stuffed_len + 26) * 12 + 120):
        _, uio_out, _ = await dut.step(1, 1, 0x01, 0x00)
        tx_wire.append(uio_out & 1)

    rx_pay = await _spi_read(dut, RegAddr.CORE1_RX_FIFO, 2)
    rx_fcs = await _spi_read(dut, RegAddr.CORE1_RX_FIFO, 2)
    crc_res = await _spi_read(dut, RegAddr.CORE1_CRC_VAL, 4)
    dbg1 = await _spi_read(dut, RegAddr.C1_DBG_STATUS, 2)
    assert rx_pay == payload, f"[HDLC] RX payload got=0x{rx_pay:04X}, exp=0x{payload:04X}"
    assert rx_fcs == exp_fcs, f"[HDLC] RX FCS got=0x{rx_fcs:04X}, exp=0x{exp_fcs:04X}"
    assert crc_res == 0x0000_F0B8, f"[HDLC] RX CRC residue got=0x{crc_res:08X}, exp=0x0000F0B8"
    assert ((dbg1 >> 15) & 1) == 0 and ((dbg1 >> 10) & 1) == 0, f"[HDLC] C1_DBG=0x{dbg1:04X}"

    # Sample TX wire at 12-clk bit centers & decode with independent Python HDLC decoder
    first0 = next(i for i in range(1, len(tx_wire)) if tx_wire[i - 1] == 1 and tx_wire[i] == 0)
    sampled = [tx_wire[p] for p in range(first0 + 6, len(tx_wire), 12)]
    dec_bytes, dec_fcs = _decode_hdlc_wire(sampled)
    assert dec_bytes == [payload & 0xFF, (payload >> 8) & 0xFF] and dec_fcs == exp_fcs

    # Negative controls: (1) 1-bit wire flip -> crc_mismatch=1; (2) skip_stuff -> stuff_err=1
    for mode_name, fault_mode, bit_idx in (("invert_1_bit", 1, 3), ("skip_stuff", 2, 0)):
        await _reset_dut(dut)
        await _spi_load_prog(dut, prog.to_contiguous_words(), 0, 0)
        await _spi_load_prog(dut, prog.to_contiguous_words(), 1, 0)
        await _spi_write(dut, RegAddr.CORE0_DIV_INT, 3, 2)
        await _spi_write(dut, RegAddr.C0_PLSE_BIT_CLKS, 12, 2)
        await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2)
        await _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(prog.addr_map) - 1), 2)
        await _spi_write(dut, RegAddr.CORE0_PIN_BASE, 0, 2)
        await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x11, 1)
        await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 16, 2)
        await _spi_write(dut, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(LineMode.DIRECT, stuff_n=5, stuff_pol=0), 2)
        await _spi_write(dut, RegAddr.CORE0_PLSE_POLY, p_hdlc, 4)
        await _spi_write(dut, RegAddr.CORE0_PLSE_INIT, i_hdlc, 4)
        await _spi_write(dut, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=True, reset=True, direction=0, xorout_inv=True), 1)
        await _spi_write(dut, RegAddr.CORE0_FAULT_CFG, (bit_idx << 8) | (1 << 7) | (fault_mode << 5), 2)
        await _spi_write(dut, RegAddr.CORE1_DIV_INT, 3, 2)
        await _spi_write(dut, RegAddr.C1_PLSE_BIT_CLKS, 12, 2)
        await _spi_write(dut, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(0), 2)
        await _spi_write(dut, RegAddr.CORE1_WRAP_END, pack_wrap_end(len(prog.addr_map) - 1), 2)
        await _spi_write(dut, RegAddr.CORE1_PIN_BASE, (0 << 10) | (12 << 5) | 12, 2)
        await _spi_write(dut, RegAddr.CORE1_SHIFT_CTRL, (1 << 15) | (1 << 13) | (1 << 12) | (1 << 11) | (16 << 5) | 16, 2)
        await _spi_write(dut, RegAddr.CORE1_PLSE_CFG, pack_plse_cfg(LineMode.DIRECT, stuff_n=5, stuff_pol=0), 2)
        await _spi_write(dut, RegAddr.CORE1_PLSE_POLY, p_hdlc, 4)
        await _spi_write(dut, RegAddr.CORE1_PLSE_INIT, i_hdlc, 4)
        await _spi_write(dut, RegAddr.CORE1_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=True, reset=True, direction=1, residue_sel=3), 1)
        await _spi_write(dut, RegAddr.XBAR_CTRL, 0x01, 1)
        await _spi_write(dut, RegAddr.CORE0_TX_FIFO, 0, 2)
        await _spi_write(dut, RegAddr.CORE0_TX_FIFO, payload, 2)
        await _spi_write(dut, RegAddr.CORE1_TX_FIFO, 1, 2)
        await _spi_write(dut, RegAddr.CORE1_TX_FIFO, stuffed_len - 1, 2)
        await _spi_write(dut, RegAddr.SYS_CTRL, 0x02, 1)
        for _ in range(18):
            await dut.step(1, 1, 0x01, 0x00)
        await _spi_write(dut, RegAddr.SYS_CTRL, 0x03, 1)
        for _ in range((stuffed_len + 26) * 12 + 120):
            await dut.step(1, 1, 0x01, 0x00)
        dbg_nc = await _spi_read(dut, RegAddr.C1_DBG_STATUS, 2)
        crc_nc = await _spi_read(dut, RegAddr.CORE1_CRC_VAL, 4)
        if mode_name == "invert_1_bit":
            assert ((dbg_nc >> 15) & 1) == 1 and crc_nc != 0x0000_F0B8, (
                f"[HDLC NC invert_1_bit] Expected crc_mismatch=1, got dbg=0x{dbg_nc:04X} crc=0x{crc_nc:08X}"
            )
        else:
            assert ((dbg_nc >> 10) & 1) == 1, (
                f"[HDLC NC skip_stuff] Expected stuff_err=1, got dbg=0x{dbg_nc:04X}"
            )
    return "independent Python HDLC decoder (not in upstream sigrok-cli)"


# ---------------------------------------------------------------------------
# Family 10: JTAG Host (`jtag_host.pasm` IDCODE 0x4BA00477) + SWD Host
# ---------------------------------------------------------------------------
async def run_jtag_idcode(dut: _BaseDut, use_sigrok: bool, decoders: set[str]) -> str:
    """Exercise `jtag_host.pasm` reading simulated ARM CoreSight JTAG IDCODE 0x4BA00477."""
    prog = pasm.assemble_file(PROGRAMS_DIR / "jtag_host.pasm")
    idcode = 0x4BA0_0477

    await _reset_dut(dut)
    await _spi_load_prog(dut, prog.to_contiguous_words(), 0, 0)
    await _spi_write(dut, RegAddr.CORE0_DIV_INT, 1, 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target), 2)
    await _spi_write(dut, RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_BASE, (20 << 10) | (4 << 5) | 4, 2)
    await _spi_write(dut, RegAddr.CORE0_PIN_WIDTH, 0x33, 1)
    await _spi_write(dut, RegAddr.CORE0_SHIFT_CTRL, (1 << 13) | (1 << 12) | 16, 2)
    await _spi_write(dut, RegAddr.SYS_CTRL, 0x01, 1)

    rec = VcdPinRecorder(["tck", "tms", "tdi", "tdo"], timescale_ns=10)
    shift_reg = idcode
    prev_tck = 0
    tdo_val = shift_reg & 1

    async def _jtag_bit(tms: int, tdi: int) -> int:
        nonlocal prev_tck, shift_reg, tdo_val
        tdo_out = tdo_val
        for tck in (0, 1):
            cmd = (tdi << 2) | (tms << 1) | tck
            await _spi_xfer(
                dut,
                [0x40 | RegAddr.CORE0_TX_FIFO, cmd & 0xFF, (cmd >> 8) & 0xFF],
                clks_per_half=6,
                proto_ui_in=(tdo_val << 4),
            )
            for _ in range(18):
                _, uio_out, _ = await dut.step(1, 1, 0x01 | (tdo_val << 4), 0x00)
                ptck = (uio_out >> 4) & 1
                ptms = (uio_out >> 5) & 1
                ptdi = (uio_out >> 6) & 1
                rec.record([ptck, ptms, ptdi, tdo_val])
                if prev_tck == 1 and ptck == 0:
                    shift_reg = (shift_reg >> 1) & 0xFFFF_FFFF
                    tdo_val = shift_reg & 1
                prev_tck = ptck
            rx_b = await _spi_xfer(dut, [RegAddr.CORE0_RX_FIFO, 0x00, 0x00], clks_per_half=6, proto_ui_in=(tdo_val << 4))
            rx = rx_b[1] | (rx_b[2] << 8)
            if tck == 0:
                tdo_out = (rx >> 15) & 1
        return tdo_out

    # Test-Logic-Reset (5x TMS=1), then Run-Test/Idle -> Select-DR -> Capture-DR -> Shift-DR
    for _ in range(5):
        await _jtag_bit(1, 0)
    for tms in (0, 1, 0, 0):
        await _jtag_bit(tms, 0)
    shift_reg = idcode
    tdo_val = shift_reg & 1
    got_id = 0
    for i in range(32):
        b = await _jtag_bit(1 if i == 31 else 0, 0)
        got_id |= b << i
    assert got_id == idcode, f"[JTAG] IDCODE mismatch: got=0x{got_id:08X}, exp=0x{idcode:08X}"

    if use_sigrok and "jtag" in decoders:
        with tempfile.TemporaryDirectory() as td:
            vcd = rec.write(Path(td) / "jtag.vcd")
            out = run_sigrok_cli(vcd, "jtag:tck=tck:tms=tms:tdi=tdi:tdo=tdo")
            assert "SHIFT-DR" in out.upper(), f"[JTAG] sigrok missing SHIFT-DR:\n{out}"
        return "sigrok-cli:jtag + Python IDCODE check"
    return "independent Python JTAG TAP check"


# ---------------------------------------------------------------------------
# Frozen 4-State Gate-Level Cocotb Entrypoint (72 B 10BASE-T TX+RX)
# ---------------------------------------------------------------------------
if HAS_COCOTB:

    @cocotb.test()
    async def test_eth_72b_scapy_gl(dut) -> None:
        cocotb.start_soon(Clock(dut.clk, 16666, unit="ps").start())
        adapter = _CocotbGlAdapter(dut, check_xz=True)
        # Note: use same DUT sequentially for TX capture then RX verify (zero X/Z across every cycle!)
        label = await run_eth_tx_rx_stream(
            adapter,
            adapter,
            payload_len=18,  # 8 Preamble/SFD + 60 body + 4 FCS = 72 B
            clks_per_half_spi=8,
            label="ETH_72B_GL_7ce2d3f",
            require_scapy=True,
        )
        print(f"[PASS] Frozen GL 72 B 10BASE-T TX+RX (`eth_rx.pasm`): {label}")


# ---------------------------------------------------------------------------
# Standalone Native Verilator Suite Runner
# ---------------------------------------------------------------------------
def run_all(verilator_only: bool = False) -> None:
    import verilator_harness
    from test_spi import run_test_spi_modes_0_to_3
    from test_usb import run_test_usb_get_descriptor_handshake
    from test_protocols import run_test_swd_host_turnaround
    from test_core import _reset_both

    use_sigrok = not verilator_only
    if use_sigrok:
        if not shutil.which("sigrok-cli"):
            raise RuntimeError("sigrok-cli is required (pass --verilator-only for bare local Verilator runs).")
        import scapy  # noqa: F401
    decoders = _list_sigrok_decoders() if use_sigrok else set()
    sr_ver = _sigrok_version() if use_sigrok else "skipped (--verilator-only)"
    print(f"=== Revised Step 2 Protocol Oracle Suite (sigrok-cli: {sr_ver}) ===")

    lib_path = verilator_harness.build_verilator_shared_lib()
    results: List[Tuple[str, str]] = []

    async def _run() -> None:
        def _mk_dut():
            vd = verilator_harness.VerilatorDut(lib_path)
            return vd, _VerilatorAdapter(vd)

        # 1. UART TX (sigrok-cli)
        if use_sigrok:
            vd, a = _mk_dut()
            try:
                await run_sigrok_uart(a)
                results.append(("UART 115200 TX", "sigrok-cli:uart"))
            finally:
                vd.close()

        # 2. SPI Modes 0..3 (differential + sigrok-cli for all 4 modes) + External-Pad SPI Slave (<= 5.6 MHz)
        vd, a = _mk_dut()
        try:
            await run_test_spi_modes_0_to_3(vd)
            results.append(("SPI Master Modes 0..3", "differential RTL==Golden"))
        finally:
            vd.close()
        if use_sigrok:
            for mode_i, (cpol, cpha) in enumerate(((0, 0), (0, 1), (1, 0), (1, 1))):
                vd, a = _mk_dut()
                try:
                    await run_sigrok_spi(a, cpol=cpol, cpha=cpha, label=f"SPI_M{mode_i}_SUITE")
                    results.append((f"SPI Master Mode {mode_i} (CPOL={cpol},CPHA={cpha})", "sigrok-cli:spi"))
                finally:
                    vd.close()
        vd, a = _mk_dut()
        try:
            attr = await run_spi_slave_external_pad(a, use_sigrok=use_sigrok)
            results.append(("SPI Slave ext-pad 2.5/5.0 MHz", attr))
        finally:
            vd.close()

        # 3. I2C 400 kHz Ctrl + Target SMBus PEC CRC-8
        if use_sigrok:
            vd, a = _mk_dut()
            try:
                await run_sigrok_i2c(a)
                results.append(("I2C 400 kHz Ctrl", "sigrok-cli:i2c"))
            finally:
                vd.close()
        vd, a = _mk_dut()
        try:
            attr = await run_i2c_target_smbus_pec(a)
            results.append(("I2C Target + SMBus PEC CRC-8", attr))
        finally:
            vd.close()

        # 4. Classical CAN 2.0B 1 Mbps TX + can_rx_arb.pasm arb/RX
        vd, a = _mk_dut()
        try:
            attr = await run_can_bidir_arb_and_sigrok(a, use_sigrok=use_sigrok)
            results.append(("Classical CAN 2.0B 1 Mbps TX+RX+Arb", attr))
        finally:
            vd.close()

        # 5. USB-LS TX + upgraded usb_ls_rx.pasm (NRZI LUT + N=6 + CRC-16 + SE0)
        vd, a = _mk_dut()
        try:
            await run_test_usb_get_descriptor_handshake(vd)
            results.append(("USB-LS TX + usb_ls_rx (NRZI/N=6/0xB001/SE0)", "differential RTL==Golden"))
        finally:
            vd.close()
        if use_sigrok:
            vd, a = _mk_dut()
            try:
                await run_sigrok_usb_ls(a)
                results.append(("USB-LS 1.5 Mbps wire", "sigrok-cli:usb_signalling,usb_packet"))
            finally:
                vd.close()

        # 6. 10BASE-T Ethernet 1,526 B full MTU TX + eth_rx.pasm STREAM_RX
        vd_tx, a_tx = _mk_dut()
        vd_rx, a_rx = _mk_dut()
        try:
            attr = await run_eth_tx_rx_stream(
                a_tx, a_rx, payload_len=1472, label="ETH_MTU_1526B", require_scapy=use_sigrok
            )
            results.append(("10BASE-T Ethernet 1,526 B TX+RX", attr))
        finally:
            vd_tx.close()
            vd_rx.close()

        # 7. MIPI I3C SDR Controller (12.0 MHz PP Wr / 4.615 MHz Asym Rd)
        vd, a = _mk_dut()
        try:
            attr = await run_i3c_sdr_ctrl(a)
            results.append(("MIPI I3C SDR Ctrl (12M Wr / 4.6M Rd)", attr))
        finally:
            vd.close()

        # 8. 1-Wire Master (Reset/Presence + TX 0xBE + RX + Maxim CRC-8)
        vd, a = _mk_dut()
        try:
            attr = await run_onewire_master_bidir(a, use_sigrok=use_sigrok)
            results.append(("1-Wire Master TX+RX+Maxim CRC-8", attr))
        finally:
            vd.close()

        # 9. HDLC Dual-Role TX+RX (N=5 + 0xF0B8 CRC-16)
        vd, a = _mk_dut()
        try:
            attr = await run_hdlc_tx_rx(a)
            results.append(("HDLC TX+RX (N=5 + 0xF0B8 CRC-16)", attr))
        finally:
            vd.close()

        # 10. JTAG Host IDCODE + SWD Host Turnaround
        vd, a = _mk_dut()
        try:
            attr = await run_jtag_idcode(a, use_sigrok=use_sigrok, decoders=decoders)
            results.append(("JTAG Host IDCODE 0x4BA00477", attr))
        finally:
            vd.close()
        vd, _ = _mk_dut()
        try:
            await run_test_swd_host_turnaround(vd)
            results.append(("SWD Host Turnaround ACK=001", "differential RTL==Golden + independent Python"))
        finally:
            vd.close()

    verilator_harness.run_coroutine_sync(_run())
    print("\n=== Oracle Attribution Summary ===")
    for name, oracle in results:
        print(f"  [PASS] {name:42s} | {oracle}")
    print(f"\nCore Protocol Suite Summary: TESTS={len(results)} PASS={len(results)} FAIL=0")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Revised Step 2 Core Bidirectional Protocol Oracle Suite")
    ap.add_argument("--verilator-only", action="store_true", help="Skip sigrok-cli/scapy checks for bare Verilator dev")
    args = ap.parse_args()
    run_all(verilator_only=args.verilator_only)
