#!/usr/bin/env python3
"""
TCP `remote_bitbang` Bridge for Stock Unmodified OpenOCD (`tools/bench/openocd_bridge.py`).

Drives the ACTUAL compiled Verilator U-PLSE ASIC DUT (`libtt_um_sandeep271958_uplse.so`)
over Host SPI (<= 5.0 MHz, `clks_per_half=6`) against simulated ARM CoreSight targets:

  - JTAG mode (`--mode jtag`):
      Runs `assembler/programs/jtag_host.pasm` on Core 0 (`uio[6:4] = {TDI, TMS, TCK}`,
      `ui_in[4] = TDO`). Translates OpenOCD `remote_bitbang` commands ('0'..'7', 'R',
      'r'..'u', 'B'/'b', 'Q') into live Host SPI FIFO transfers toggling real DUT pads
      against a full 16-state IEEE 1149.1 JTAG TAP (`IRLEN=4`, `IDCODE=0x4BA00477`, `BYPASS`).

  - SWD mode (`--mode swd`):
      Runs a compact SWD pin-control loop on Core 0 (`uio[4]=SWCLK`, `uio[5]=SWDIO` w/
      dynamic `uio_oe[5]`). Translates OpenOCD `remote_bitbang` commands ('d'..'g',
      'O', 'I', 'c', 'r'..'u', 'B'/'b', 'Q') through real DUT pads and 2-FF syncs
      against a simulated ARM CoreSight ADIv5 SW-DP responder (50-bit line reset,
      `0xE79E` JTAG-to-SWD switch, `ACK=001`, **`DPIDR=0x2BA01477`**, `CTRL/STAT`).

All pre-silicon results are **simulated**.
"""

from __future__ import annotations

import argparse
import socket
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))

import pasm
import verilator_harness
from sim_golden import RegAddr, pack_wrap_end, pack_wrap_target

PROGRAMS_DIR = ROOT / "assembler" / "programs"
DEFAULT_IDCODE = 0x4BA0_0477
DEFAULT_DPIDR = 0x2BA0_1477

SWD_CTRL_ASM = """
.program swd_bitbang
.origin 0
    SET   PINDIRS, 1            ; uio[4]=SWCLK always output; uio[5]=SWDIO dynamic OE
.wrap_target
    PULL  BLOCK                 ; {13'b0, swdio_oe, swdio_out, swclk}
    OUT   PINS, 2               ; Drive {swdio_out, swclk} on uio[5:4]
    OUT   PINDIRS, 1            ; Bit 2 -> OE? Use dedicated bit-order below!
    NOP                 [2]     ; Wait for external SWDIO + 2-FF input sync
    IN    PINS, 1               ; Sample uio_in[5] (SWDIO) into ISR[15]
    PUSH  NOBLOCK               ; Return SWDIO sample to Host SPI RX_FIFO
.wrap
"""
# Note: OUT PINDIRS, 1 writes OSR[0] into uio_oe[SET_BASE & 7]!
# So use SET_BASE=5 (uio[5]=SWDIO), OUT_BASE=4 (uio[5:4]={SWDIO, SWCLK}),
# and pack TX FIFO word = {13'b0, swdio_oe, swdio_out, swclk} ->
#   OUT PINS, 2 shifts {swdio_out, swclk} into uio[5:4]
#   OUT PINDIRS, 1 shifts swdio_oe into uio_oe[5] (SET_BASE=5)!
#   And SWCLK uio_oe[4] is set once via SET PINDIRS, 1 (with PIN_WIDTH=0x22) -> WAIT:
#   Even cleaner: SET_BASE=4, OUT_BASE=4, PIN_WIDTH=0x22, TX word = {12'b0, swdio_oe, 1'b1, swdio_out, swclk}
#   and `OUT PINDIRS, 2` writes {swdio_oe, 1'b1} into uio_oe[5:4] every command!
SWD_BITBANG_ASM = """
.program swd_bitbang
.origin 0
    SET   PINDIRS, 1            ; Initial uio_oe[4]=1 (SWCLK output)
.wrap_target
    PULL  BLOCK                 ; {12'b0, swdio_oe, 1'b1, swdio_out, swclk}
    OUT   PINS, 2               ; Drive uio[5:4] = {swdio_out, swclk}
    OUT   PINDIRS, 2            ; Drive uio_oe[5:4] = {swdio_oe, 1'b1}
    NOP                 [2]     ; Wait for external SWDIO + 2-FF input sync
    IN    PINS, 1               ; Sample uio_in[5] (SWDIO) into ISR[15]
    PUSH  NOBLOCK               ; Return sample to Host SPI RX_FIFO
.wrap
"""


# ---------------------------------------------------------------------------
# Simulated ARM CoreSight JTAG TAP Responder (Full 16-State IEEE 1149.1 FSM)
# ---------------------------------------------------------------------------
class ArmJtagTapResponder:
    """IEEE 1149.1 16-state TAP responder with 4-bit IR, IDCODE (0x4BA00477), and BYPASS."""

    def __init__(self, idcode: int = DEFAULT_IDCODE, ir_len: int = 4) -> None:
        self.idcode = idcode & 0xFFFF_FFFF
        self.ir_len = ir_len
        self.state = "TLR"
        self.ir = 0xE  # IDCODE on reset
        self.ir_shift = 0
        self.dr_shift = idcode
        self.dr_len = 32
        self.prev_tck = 0
        self.tdo = 0

    def reset(self) -> None:
        self.state = "TLR"
        self.ir = 0xE
        self.dr_shift = self.idcode
        self.dr_len = 32

    def _next_state(self, tms: int) -> str:
        s = self.state
        if s == "TLR":
            return "TLR" if tms else "RTI"
        if s == "RTI":
            return "SEL_DR" if tms else "RTI"
        if s == "SEL_DR":
            return "SEL_IR" if tms else "CAP_DR"
        if s == "CAP_DR":
            return "EX1_DR" if tms else "SHF_DR"
        if s == "SHF_DR":
            return "EX1_DR" if tms else "SHF_DR"
        if s == "EX1_DR":
            return "UPD_DR" if tms else "PAU_DR"
        if s == "PAU_DR":
            return "EX2_DR" if tms else "PAU_DR"
        if s == "EX2_DR":
            return "UPD_DR" if tms else "SHF_DR"
        if s == "UPD_DR":
            return "SEL_DR" if tms else "RTI"
        if s == "SEL_IR":
            return "TLR" if tms else "CAP_IR"
        if s == "CAP_IR":
            return "EX1_IR" if tms else "SHF_IR"
        if s == "SHF_IR":
            return "EX1_IR" if tms else "SHF_IR"
        if s == "EX1_IR":
            return "UPD_IR" if tms else "PAU_IR"
        if s == "PAU_IR":
            return "EX2_IR" if tms else "PAU_IR"
        if s == "EX2_IR":
            return "UPD_IR" if tms else "SHF_IR"
        if s == "UPD_IR":
            return "SEL_DR" if tms else "RTI"
        return "TLR"

    def step(self, tck: int, tms: int, tdi: int) -> int:
        if self.prev_tck == 0 and tck == 1:
            # Sample TMS/TDI on rising TCK
            if self.state == "CAP_DR":
                if self.ir == 0xE:
                    self.dr_shift = self.idcode
                    self.dr_len = 32
                elif self.ir == 0xF:
                    self.dr_shift = 0
                    self.dr_len = 1
                else:
                    self.dr_shift = 0
                    self.dr_len = 32
            elif self.state == "SHF_DR":
                self.dr_shift = ((self.dr_shift >> 1) | ((tdi & 1) << (self.dr_len - 1))) & ((1 << self.dr_len) - 1)
            elif self.state == "CAP_IR":
                self.ir_shift = 0b0001  # IEEE 1149.1 mandates LSBs = 01
            elif self.state == "SHF_IR":
                self.ir_shift = ((self.ir_shift >> 1) | ((tdi & 1) << (self.ir_len - 1))) & ((1 << self.ir_len) - 1)
            elif self.state == "UPD_IR":
                self.ir = self.ir_shift
            elif self.state == "TLR":
                self.ir = 0xE
            self.state = self._next_state(tms & 1)
            if self.state == "TLR":
                self.ir = 0xE
        elif self.prev_tck == 1 and tck == 0:
            # Update TDO on falling TCK
            if self.state == "SHF_DR":
                self.tdo = self.dr_shift & 1
            elif self.state == "SHF_IR":
                self.tdo = self.ir_shift & 1
            else:
                self.tdo = 0
        self.prev_tck = tck & 1
        return self.tdo


# ---------------------------------------------------------------------------
# Simulated ARM CoreSight ADIv5 SW-DP Responder (`DPIDR = 0x2BA01477`)
# ---------------------------------------------------------------------------
class ArmSwdDpResponder:
    """ADIv5 SW-DP state machine responding to line reset, 0xE79E switch, DPIDR & CTRL/STAT."""

    def __init__(self, dpidr: int = DEFAULT_DPIDR) -> None:
        self.dpidr = dpidr & 0xFFFF_FFFF
        self.prev_swclk = 0
        self.swd_active = False
        self.ones_run = 0
        self.shift_16 = 0
        self.phase = "IDLE"  # IDLE, REQ, TRN_TO_ACK, ACK, RDATA, RDATA_PAR, TRN_TO_W, WDATA, WDATA_PAR, TRN_TO_HOST
        self.req_bits = []
        self.ack_bits = [1, 0, 0]  # ACK = 3'b001 (OK) LSB-first
        self.bit_idx = 0
        self.cur_rdata = 0
        self.cur_rpar = 0
        self.cur_wdata = 0
        self.cur_apndp = 0
        self.cur_addr = 0
        self.ctrl_stat = 0x0000_0000
        self.select = 0x0000_0000
        self.drive_val = 1

    def reset(self) -> None:
        self.swd_active = False
        self.ones_run = 0
        self.shift_16 = 0
        self.phase = "IDLE"
        self.req_bits.clear()
        self.drive_val = 1

    def _start_read_resp(self, apndp: int, addr: int) -> None:
        if apndp == 0:
            if addr == 0:
                val = self.dpidr
            elif addr == 4:
                # Mirror power-up requests into ACK bits so OpenOCD dap init succeeds cleanly
                req = (self.ctrl_stat >> 28) & 0x5  # CDBGPWRUPREQ(0) | CSYSPWRUPREQ(2)
                ack = (req << 1)
                val = self.ctrl_stat | (ack << 28)
            else:
                val = 0
        else:
            val = 0
        self.cur_rdata = val & 0xFFFF_FFFF
        self.cur_rpar = self.cur_rdata.bit_count() & 1

    def step(self, swclk: int, swdio_in: int, host_oe: int) -> int:
        din = swdio_in & 1
        if self.prev_swclk == 0 and swclk == 1:
            if self.phase == "IDLE":
                if din == 1:
                    self.ones_run += 1
                else:
                    if self.ones_run >= 50:
                        self.swd_active = True
                    self.ones_run = 0
                self.shift_16 = ((self.shift_16 >> 1) | (din << 15)) & 0xFFFF
                if self.shift_16 == 0xE79E:
                    self.swd_active = True
                if self.swd_active and din == 1 and self.ones_run == 0 and host_oe:
                    # Wait for Start=1 after >=1 idle 0s
                    pass
                # Detect Start bit (host drives 1 after at least 1 zero, and not during >=50 line reset)
                if self.swd_active and host_oe and din == 1 and self.ones_run == 1:
                    self.req_bits = [1]
                    self.phase = "REQ"
            elif self.phase == "REQ":
                if din == 1 and len(self.req_bits) == 1:
                    # Consecutive 1s -> likely line reset sequence
                    self.ones_run += 1
                    self.phase = "IDLE"
                    self.req_bits = []
                else:
                    self.ones_run = 0
                    self.req_bits.append(din)
                    if len(self.req_bits) == 8:
                        start, apndp, rnw, a2, a3, par, stop, park = self.req_bits
                        calc_par = (apndp ^ rnw ^ a2 ^ a3) & 1
                        if start == 1 and stop == 0 and park == 1 and calc_par == par:
                            self.cur_apndp = apndp
                            self.cur_addr = (a3 << 3) | (a2 << 2)
                            self.cur_rnw = rnw
                            if rnw == 1:
                                self._start_read_resp(apndp, self.cur_addr)
                            self.ack_bits = [1, 0, 0]  # OK
                        else:
                            self.cur_rnw = 0
                            self.ack_bits = [1, 1, 1]  # protocol error (no data)
                        self.bit_idx = 0
                        self.phase = "TRN_TO_ACK"
            elif self.phase == "TRN_TO_ACK":
                self.phase = "ACK"
                self.bit_idx = 0
            elif self.phase == "ACK":
                self.bit_idx += 1
                if self.bit_idx >= 3:
                    if self.ack_bits != [1, 0, 0]:
                        self.phase = "IDLE"
                    elif self.cur_rnw == 1:
                        self.phase = "RDATA"
                        self.bit_idx = 0
                    else:
                        self.phase = "TRN_TO_W"
            elif self.phase == "RDATA":
                self.bit_idx += 1
                if self.bit_idx >= 32:
                    self.phase = "RDATA_PAR"
            elif self.phase == "RDATA_PAR":
                self.phase = "TRN_TO_HOST"
            elif self.phase == "TRN_TO_HOST":
                self.phase = "IDLE"
                self.ones_run = 0
            elif self.phase == "TRN_TO_W":
                self.phase = "WDATA"
                self.cur_wdata = 0
                self.bit_idx = 0
            elif self.phase == "WDATA":
                self.cur_wdata |= din << self.bit_idx
                self.bit_idx += 1
                if self.bit_idx >= 32:
                    self.phase = "WDATA_PAR"
            elif self.phase == "WDATA_PAR":
                if self.cur_apndp == 0:
                    if self.cur_addr == 4:
                        self.ctrl_stat = self.cur_wdata
                    elif self.cur_addr == 8:
                        self.select = self.cur_wdata
                self.phase = "IDLE"
                self.ones_run = 0

        # Output update on falling SWCLK (target drives ACK and RDATA phases)
        if self.prev_swclk == 1 and swclk == 0:
            if self.phase == "ACK" and self.bit_idx < 3:
                self.drive_val = self.ack_bits[self.bit_idx]
            elif self.phase == "RDATA" and self.bit_idx < 32:
                self.drive_val = (self.cur_rdata >> self.bit_idx) & 1
            elif self.phase == "RDATA_PAR":
                self.drive_val = self.cur_rpar
            else:
                self.drive_val = 1
        self.prev_swclk = swclk & 1
        return self.drive_val


# ---------------------------------------------------------------------------
# Verilator U-PLSE DUT Driver & TCP remote_bitbang Server
# ---------------------------------------------------------------------------
@dataclass
class BridgeStats:
    verilator_cycles: int = 0
    spi_xfers: int = 0
    bitbang_cmds: int = 0
    reads: int = 0


class UplseRemoteBitbangBridge:
    """TCP remote_bitbang bridge driving live compiled Verilator U-PLSE DUT."""

    def __init__(self, mode: str, lib_path: Optional[Path] = None, clks_per_half: int = 6) -> None:
        if mode not in ("jtag", "swd"):
            raise ValueError(f"Unsupported mode: {mode}")
        self.mode = mode
        self.clks_per_half = clks_per_half
        self.lib_path = lib_path or verilator_harness.build_verilator_shared_lib()
        self.dut = verilator_harness.VerilatorDut(self.lib_path)
        self.stats = BridgeStats()
        self.jtag_tap = ArmJtagTapResponder()
        self.swd_dp = ArmSwdDpResponder()
        self._swd_oe = 1
        self._cur_tdo = 0
        self._cur_swdio_in = 1
        self._server_sock: Optional[socket.socket] = None
        self._port = 0
        self._thread: Optional[threading.Thread] = None
        self._stop_evt = threading.Event()
        self._init_dut()

    def _step(self, rst_n: int, ui_in: int, uio_in: int) -> tuple[int, int, int]:
        self.dut.rst_n = rst_n & 1
        self.dut.ena = 1
        self.dut.ui_in = ui_in & 0xFF
        self.dut.uio_in = uio_in & 0xFF
        self.dut._lib.sim_step_clock(self.dut._handle, self.dut.rst_n, 1, self.dut.ui_in, self.dut.uio_in)
        self.stats.verilator_cycles += 1
        uo, uio_out, uio_oe = self.dut.read_outputs()
        if rst_n:
            if self.mode == "jtag":
                tck = (uio_out >> 4) & 1
                tms = (uio_out >> 5) & 1
                tdi = (uio_out >> 6) & 1
                self._cur_tdo = self.jtag_tap.step(tck, tms, tdi)
            else:
                swclk = (uio_out >> 4) & 1
                host_oe = (uio_oe >> 5) & 1
                swdio_drv = (uio_out >> 5) & 1
                tgt = self.swd_dp.step(swclk, swdio_drv if host_oe else 1, host_oe)
                self._cur_swdio_in = swdio_drv if host_oe else tgt
        return uo, uio_out, uio_oe

    def _spi_xfer(self, tx_bytes: list[int]) -> list[int]:
        self.stats.spi_xfers += 1
        rx: list[int] = []
        extra = (self._cur_tdo << 4) if self.mode == "jtag" else 0
        uio_in = (self._cur_swdio_in << 5) if self.mode == "swd" else 0
        cph = self.clks_per_half
        for _ in range(cph):
            self._step(1, 0x00 | extra, uio_in)
        for b in tx_bytes:
            rb = 0
            for bi in range(7, -1, -1):
                mosi = (b >> bi) & 1
                extra = (self._cur_tdo << 4) if self.mode == "jtag" else 0
                uio_in = (self._cur_swdio_in << 5) if self.mode == "swd" else 0
                uo = 0
                for _ in range(cph):
                    uo, _, _ = self._step(1, (mosi << 2) | extra, uio_in)
                rb = (rb << 1) | (uo & 1)
                extra = (self._cur_tdo << 4) if self.mode == "jtag" else 0
                uio_in = (self._cur_swdio_in << 5) if self.mode == "swd" else 0
                for _ in range(cph):
                    self._step(1, (mosi << 2) | 0b010 | extra, uio_in)
            rx.append(rb)
        extra = (self._cur_tdo << 4) if self.mode == "jtag" else 0
        uio_in = (self._cur_swdio_in << 5) if self.mode == "swd" else 0
        for _ in range(cph):
            self._step(1, 0x01 | extra, uio_in)
        return rx

    def _spi_write(self, addr: int, val: int, nbytes: int) -> None:
        self._spi_xfer([0x40 | (addr & 0x3F)] + [(val >> (8 * i)) & 0xFF for i in range(nbytes)])

    def _spi_read(self, addr: int, nbytes: int) -> int:
        rx = self._spi_xfer([addr & 0x3F] + [0x00] * nbytes)
        out = 0
        for i in range(nbytes):
            out |= rx[1 + i] << (8 * i)
        return out

    def _load_prog(self, prog: pasm.AssembledProgram) -> None:
        self._spi_write(RegAddr.CORE0_MEM_ADDR, 0, 2)
        payload = [0b10 << 6]
        for w in prog.to_contiguous_words():
            payload.extend([w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0xFF, (w >> 24) & 0xFF])
        self._spi_xfer(payload)

    def _init_dut(self) -> None:
        for _ in range(8):
            self._step(0, 0x01, 0x00)
        for _ in range(4):
            self._step(1, 0x01, 0x00)
        if self.mode == "jtag":
            prog = pasm.assemble_file(PROGRAMS_DIR / "jtag_host.pasm")
            self._load_prog(prog)
            self._spi_write(RegAddr.CORE0_DIV_INT, 1, 2)
            self._spi_write(RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target), 2)
            self._spi_write(RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2)
            self._spi_write(RegAddr.CORE0_PIN_BASE, (20 << 10) | (4 << 5) | 4, 2)
            self._spi_write(RegAddr.CORE0_PIN_WIDTH, 0x33, 1)
            self._spi_write(RegAddr.CORE0_SHIFT_CTRL, (1 << 13) | (1 << 12) | 16, 2)
        else:
            prog = pasm.assemble(SWD_BITBANG_ASM)
            self._load_prog(prog)
            self._spi_write(RegAddr.CORE0_DIV_INT, 1, 2)
            self._spi_write(RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target), 2)
            self._spi_write(RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end), 2)
            self._spi_write(RegAddr.CORE0_PIN_BASE, (5 << 10) | (4 << 5) | 4, 2)
            self._spi_write(RegAddr.CORE0_PIN_WIDTH, 0x22, 1)
            self._spi_write(RegAddr.CORE0_SHIFT_CTRL, (1 << 13) | (1 << 12) | 16, 2)
        self._spi_write(RegAddr.SYS_CTRL, 0x01, 1)

    def _drive_word(self, word: int) -> int:
        self._spi_write(RegAddr.CORE0_TX_FIFO, word, 2)
        extra = (self._cur_tdo << 4) if self.mode == "jtag" else 0
        uio_in = (self._cur_swdio_in << 5) if self.mode == "swd" else 0
        for _ in range(16):
            self._step(1, 0x01 | extra, uio_in)
            extra = (self._cur_tdo << 4) if self.mode == "jtag" else 0
            uio_in = (self._cur_swdio_in << 5) if self.mode == "swd" else 0
        return (self._spi_read(RegAddr.CORE0_RX_FIFO, 2) >> 15) & 1

    def handle_command(self, ch: str) -> Optional[str]:
        self.stats.bitbang_cmds += 1
        if ch in ("B", "b"):
            return None
        if ch == "Q":
            return "QUIT"
        if self.mode == "jtag":
            if "0" <= ch <= "7":
                v = ord(ch) - ord("0")
                tck = (v >> 2) & 1
                tms = (v >> 1) & 1
                tdi = v & 1
                cmd = (tdi << 2) | (tms << 1) | tck
                self._last_read = self._drive_word(cmd)
                return None
            if ch == "R":
                self.stats.reads += 1
                return "1" if getattr(self, "_last_read", 0) else "0"
            if ch in ("r", "s", "t", "u"):
                if ch in ("t", "u"):
                    self.jtag_tap.reset()
                return None
        else:
            if "d" <= ch <= "g":
                v = ord(ch) - ord("d")
                swclk = (v >> 1) & 1
                swdio = v & 1
                word = (self._swd_oe << 3) | (1 << 2) | (swdio << 1) | swclk
                self._last_read = self._drive_word(word)
                return None
            if ch == "O":
                self._swd_oe = 1
                return None
            if ch == "I":
                self._swd_oe = 0
                return None
            if ch == "c":
                self.stats.reads += 1
                return "1" if getattr(self, "_last_read", 0) else "0"
            if ch in ("r", "s", "t", "u"):
                if ch in ("t", "u"):
                    self.swd_dp.reset()
                return None
        return None

    @property
    def port(self) -> int:
        return self._port

    def start(self) -> int:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        sock.settimeout(0.2)
        self._server_sock = sock
        self._port = sock.getsockname()[1]
        self._thread = threading.Thread(target=self._serve_loop, daemon=True)
        self._thread.start()
        return self._port

    def _serve_loop(self) -> None:
        assert self._server_sock is not None
        while not self._stop_evt.is_set():
            try:
                conn, _ = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(0.2)
                while not self._stop_evt.is_set():
                    try:
                        data = conn.recv(4096)
                    except socket.timeout:
                        continue
                    except OSError:
                        break
                    if not data:
                        break
                    out_buf = bytearray()
                    quit_now = False
                    for b in data:
                        res = self.handle_command(chr(b))
                        if res == "QUIT":
                            quit_now = True
                            break
                        if res is not None:
                            out_buf.extend(res.encode("ascii"))
                    if out_buf:
                        conn.sendall(out_buf)
                    if quit_now:
                        self._stop_evt.set()
                        break

    def close(self) -> None:
        self._stop_evt.set()
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        self.dut.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="U-PLSE OpenOCD remote_bitbang TCP bridge")
    ap.add_argument("--mode", choices=("jtag", "swd"), required=True)
    ap.add_argument("--port-file", type=Path, default=None)
    args = ap.parse_args()
    bridge = UplseRemoteBitbangBridge(args.mode)
    port = bridge.start()
    if args.port_file:
        args.port_file.write_text(str(port), encoding="utf-8")
    print(f"UPLSE_RBB_READY mode={args.mode} port={port}", flush=True)
    try:
        while not bridge._stop_evt.is_set():
            bridge._stop_evt.wait(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        stats = bridge.stats
        bridge.close()
        print(
            f"UPLSE_RBB_STATS mode={args.mode} verilator_cycles={stats.verilator_cycles} "
            f"spi_xfers={stats.spi_xfers} bitbang_cmds={stats.bitbang_cmds} reads={stats.reads}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
