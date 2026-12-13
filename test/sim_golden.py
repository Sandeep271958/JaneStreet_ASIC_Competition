#!/usr/bin/env python3
"""
Bit-Exact, Cycle-Accurate Golden Reference Model for the U-PLSE Protocol Emulator ASIC.

Models:
  - Dual synchronous 18-bit ISA v2.0 micro-engine cores (32x18 imem, 16-bit OSR/ISR/X/Y,
    4-word TX/RX FIFOs, autopull/autopush, 16.8 fractional clock divider, inline delay,
    3-bit Dynamic OE Side-Set, inter-core IRQ sync flags).
  - Dual Universal Physical-Layer Shaper Engines (U-PLSE):
      * Line coding: DIRECT, NRZI, NRZI_INV, MANCHESTER_IEEE, MANCHESTER_THOMAS,
        DIFF_MANCHESTER, RZ, plus complementary differential output (DIFF_OUT).
      * Programmable bit-stuffer (N=1..7, ones-only or identical-polarity) with
        autonomous plse_hold core stall.
      * Programmable 16-bit CRC/LFSR engine (widths 5, 8, 15, 16; reflect support).
      * Input digital deglitch filter (2..5 stage majority / consensus).
  - Registered 24-pin crossbar (uio[7:0], uo_out[7:0], ui_in[7:0]) with internal
    self-test loopback and open-drain modulation.
  - Host SPI slave register map & burst microcode/FIFO loader.
  - Jane Street Hardcaml-style ASCII waveform renderer for expect-tests.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Hardware Constants & Register Map Addresses (ARCHITECTURE.md Section 8.2)
# ---------------------------------------------------------------------------

PIN_NAMES: Dict[str, int] = {
    # Bidirectional uio[7:0] -> indices 0..7
    "I2C_SDA": 0,
    "I2C_SCL": 1,
    "USB_DP": 2,
    "USB_DM": 3,
    "ETH_TXP": 4,
    "ETH_TXN": 5,
    "SWD_DIO": 6,
    "GPIO_GENERIC": 7,
    # Dedicated outputs uo_out[7:0] -> indices 8..15
    "HOST_MISO": 8,
    "STATUS_IRQ": 9,
    "UART_TX": 10,
    "SPI_MOSI": 11,
    "AUX_OUT0": 12,
    "AUX_OUT1": 13,
    "AUX_OUT2": 14,
    "AUX_OUT3": 15,
    # Dedicated inputs ui_in[7:0] -> indices 16..23
    "HOST_CS_N": 16,
    "HOST_SCLK": 17,
    "HOST_MOSI": 18,
    "TRIGGER_IN": 19,
    "EXT_IN0": 20,
    "EXT_IN1": 21,
    "EXT_IN2": 22,
    "EXT_IN3": 23,
}

PIN_UNMAPPED = 31


class RegAddr(IntEnum):
    SYS_CTRL = 0x00
    SYS_STATUS = 0x01
    CORE0_DIV_INT = 0x02
    CORE0_DIV_FRAC = 0x03
    CORE1_DIV_INT = 0x04
    CORE1_DIV_FRAC = 0x05
    CORE0_PLSE_LINE = 0x06
    CORE0_PLSE_POLY = 0x07
    CORE0_PLSE_INIT = 0x08
    CORE0_PLSE_CTRL = 0x09
    CORE0_PLSE_FILT = 0x0A
    CORE1_PLSE_LINE = 0x0B
    CORE1_PLSE_POLY = 0x0C
    CORE1_PLSE_INIT = 0x0D
    CORE1_PLSE_CTRL = 0x0E
    CORE1_PLSE_FILT = 0x0F
    XBAR_PIN_MAP = 0x10
    XBAR_CTRL = 0x11
    CORE0_TX_FIFO = 0x12
    CORE0_RX_FIFO = 0x13
    CORE1_TX_FIFO = 0x14
    CORE1_RX_FIFO = 0x15
    CORE0_EXEC_CTRL = 0x16
    CORE0_SHIFT_CTRL = 0x17
    CORE0_PIN_BASE = 0x18
    CORE0_PIN_SIDE = 0x19
    CORE0_PIN_WIDTH = 0x1A
    CORE1_EXEC_CTRL = 0x1B
    CORE1_SHIFT_CTRL = 0x1C
    CORE1_PIN_BASE = 0x1D
    CORE1_PIN_SIDE = 0x1E
    CORE1_PIN_WIDTH = 0x1F
    IRQ_FLAGS = 0x20
    CORE0_CRC_VAL = 0x21
    CORE1_CRC_VAL = 0x22


class LineMode(IntEnum):
    DIRECT = 0b000
    NRZI = 0b001
    NRZI_INV = 0b010
    MANCHESTER_IEEE = 0b011
    MANCHESTER_THOMAS = 0b100
    DIFF_MANCHESTER = 0b101
    RZ = 0b110


def bitrev(val: int, width: int) -> int:
    """Reverse the lowest `width` bits of `val`."""
    res = 0
    for i in range(width):
        if (val >> i) & 1:
            res |= 1 << (width - 1 - i)
    return res


def compute_crc_reference(
    bits_stream: Sequence[int],
    poly: int,
    init: int,
    width: int,
    reflect: bool = False,
    xor_out: int = 0,
) -> int:
    """Reference CRC calculation bit-by-bit (LSB/MSB order matches hardware LFSR)."""
    mask = (1 << width) - 1
    reg = init & mask
    if reflect:
        rpoly = bitrev(poly & mask, width)
        for b in bits_stream:
            lsb = reg & 1
            reg >>= 1
            if lsb ^ (b & 1):
                reg ^= rpoly
    else:
        msb_shift = width - 1
        for b in bits_stream:
            msb = (reg >> msb_shift) & 1
            reg = ((reg << 1) & mask)
            if msb ^ (b & 1):
                reg ^= (poly & mask)
    return (reg ^ xor_out) & mask


# ---------------------------------------------------------------------------
# U-PLSE Model
# ---------------------------------------------------------------------------

@dataclass
class PlseModel:
    """Universal Physical-Layer Shaper Engine (per core)."""

    # Registers
    line_mode: int = LineMode.DIRECT
    stuff_n: int = 0
    stuff_pol: int = 0  # 0 = ones-only, 1 = identical polarity
    diff_out: bool = False

    crc_poly: int = 0x8005
    crc_init: int = 0xFFFF
    crc_width: int = 16
    crc_en: bool = False
    crc_reflect: bool = False
    crc_dir: int = 0  # 0 = TX, 1 = RX

    deglitch_en: bool = False
    filter_depth: int = 0  # 0=2, 1=3, 2=4, 3=5
    se0_detect: bool = False

    # Internal state
    nrzi_state: int = 0
    dm_state: int = 0
    stuff_cnt: int = 0
    last_bit: int = 0
    crc_reg: int = 0xFFFF

    # Sub-bit / hold timing state
    active_tx: bool = False
    force_raw: bool = False
    tx_p: int = 0
    tx_n: int = 1
    se0_active: bool = False

    bit_phase_cnt: int = 0
    bit_total_clks: int = 1
    cur_raw_bit: int = 0
    stuffed_pending: bool = False
    stuffed_bit_val: int = 0
    plse_hold: bool = False
    hold_rem_ticks: int = 0
    last_bit_ticks: int = 1
    ticks_since_tx: int = 0
    seen_first_bit: bool = False
    just_stuffed: bool = False

    # Deglitch history per input bit (for up to 24 pins)
    filt_hist: List[List[int]] = field(default_factory=lambda: [[0] * 5 for _ in range(24)])
    filt_out: List[int] = field(default_factory=lambda: [0] * 24)

    def reset(self) -> None:
        self.nrzi_state = 0
        self.dm_state = 0
        self.stuff_cnt = 0
        self.last_bit = 0
        self.last_bit_ticks = 1
        self.ticks_since_tx = 0
        self.seen_first_bit = False
        self.just_stuffed = False
        self.crc_reg = self.crc_init & self._crc_mask()
        self.active_tx = False
        self.force_raw = False
        self.tx_p = 0
        self.tx_n = 1 if self.diff_out else 0
        self.se0_active = False
        self.bit_phase_cnt = 0
        self.bit_total_clks = 1
        self.cur_raw_bit = 0
        self.stuffed_pending = False
        self.stuffed_bit_val = 0
        self.plse_hold = False
        self.hold_rem_ticks = 0
        self.last_bit_ticks = 1
        self.ticks_since_tx = 0
        self.seen_first_bit = False
        self.just_stuffed = False
        self.filt_hist = [[0] * 5 for _ in range(24)]
        self.filt_out = [0] * 24

    def _crc_mask(self) -> int:
        w = self.crc_width if self.crc_width in (5, 8, 15, 16) else 16
        return (1 << w) - 1

    def reset_crc(self) -> None:
        self.crc_reg = self.crc_init & self._crc_mask()

    def step_crc(self, bit: int) -> None:
        if not self.crc_en:
            return
        w = self.crc_width if self.crc_width in (5, 8, 15, 16) else 16
        mask = (1 << w) - 1
        b = bit & 1
        if self.crc_reflect:
            rpoly = bitrev(self.crc_poly & mask, w)
            lsb = self.crc_reg & 1
            self.crc_reg = (self.crc_reg >> 1) & mask
            if lsb ^ b:
                self.crc_reg ^= rpoly
        else:
            msb = (self.crc_reg >> (w - 1)) & 1
            self.crc_reg = (self.crc_reg << 1) & mask
            if msb ^ b:
                self.crc_reg ^= (self.crc_poly & mask)

    def get_line_ctrl(self) -> int:
        return (
            ((1 if self.diff_out else 0) << 7)
            | ((self.stuff_pol & 1) << 6)
            | ((self.stuff_n & 0x7) << 3)
            | (self.line_mode & 0x7)
        )

    def set_line_ctrl(self, val: int) -> None:
        self.line_mode = val & 0x7
        self.stuff_n = (val >> 3) & 0x7
        self.stuff_pol = (val >> 6) & 0x1
        self.diff_out = bool((val >> 7) & 0x1)
        self.nrzi_state = 0
        self.dm_state = 0
        self.stuff_cnt = 0
        self.last_bit = 0
        self.last_bit_ticks = 1
        self.ticks_since_tx = 0
        self.seen_first_bit = False
        self.just_stuffed = False

    def get_crc_ctrl(self) -> int:
        return (
            ((self.crc_dir & 1) << 7)
            | (0 << 6)
            | ((1 if self.crc_reflect else 0) << 5)
            | ((1 if self.crc_en else 0) << 4)
            | (self.crc_width & 0xF)
        )

    def set_crc_ctrl(self, val: int) -> None:
        w = val & 0xF
        self.crc_width = w if w in (5, 8, 15, 16) else 16
        self.crc_en = bool((val >> 4) & 1)
        self.crc_reflect = bool((val >> 5) & 1)
        self.crc_dir = (val >> 7) & 1
        if (val >> 6) & 1:
            self.reset_crc()

    def get_filt_ctrl(self) -> int:
        return (
            ((1 if self.se0_detect else 0) << 3)
            | ((self.filter_depth & 0x3) << 1)
            | (1 if self.deglitch_en else 0)
        )

    def set_filt_ctrl(self, val: int) -> None:
        self.deglitch_en = bool(val & 1)
        self.filter_depth = (val >> 1) & 0x3
        self.se0_detect = bool((val >> 3) & 1)

    def _encode_first_half(self, raw_bit: int) -> int:
        b = raw_bit & 1
        mode = self.line_mode
        if mode == LineMode.DIRECT:
            return b
        if mode == LineMode.NRZI:
            if b == 0:
                self.nrzi_state ^= 1
            return self.nrzi_state
        if mode == LineMode.NRZI_INV:
            if b == 1:
                self.nrzi_state ^= 1
            return self.nrzi_state
        if mode == LineMode.MANCHESTER_IEEE:
            # IEEE 802.3: 1 -> Low-to-High, 0 -> High-to-Low
            return 0 if b == 1 else 1
        if mode == LineMode.MANCHESTER_THOMAS:
            return 1 if b == 1 else 0
        if mode == LineMode.DIFF_MANCHESTER:
            # Always transition at bit boundary
            self.dm_state ^= 1
            return self.dm_state
        if mode == LineMode.RZ:
            return b
        return b

    def _encode_second_half(self, raw_bit: int) -> int:
        b = raw_bit & 1
        mode = self.line_mode
        if mode == LineMode.MANCHESTER_IEEE:
            return 1 if b == 1 else 0
        if mode == LineMode.MANCHESTER_THOMAS:
            return 0 if b == 1 else 1
        if mode == LineMode.DIFF_MANCHESTER:
            if b == 0:
                self.dm_state ^= 1
            return self.dm_state
        if mode == LineMode.RZ:
            return 0
        return self.tx_p

    def _apply_tx_outputs(self, p_val: int, se0: bool = False) -> None:
        self.se0_active = se0
        if se0:
            self.tx_p = 0
            self.tx_n = 0
        else:
            self.tx_p = p_val & 1
            self.tx_n = (p_val ^ 1) & 1 if self.diff_out else 0

    def is_shaping_active(self) -> bool:
        return self.line_mode != LineMode.DIRECT or self.stuff_n > 0 or self.diff_out

    def force_direct_pins(self, p_val: int, n_val: Optional[int] = None) -> None:
        """Called by SET PINS / direct override: bypasses stuffer and resets run counter."""
        self.force_raw = True
        self.active_tx = False
        self.stuff_cnt = 0
        self.stuffed_pending = False
        self.plse_hold = False
        self.hold_rem_ticks = 0
        self.last_bit_ticks = 1
        self.ticks_since_tx = 0
        self.seen_first_bit = False
        self.just_stuffed = False
        if self.diff_out and n_val is not None and p_val == 0 and n_val == 0:
            self._apply_tx_outputs(0, se0=True)
            self.nrzi_state = 0
        else:
            self.se0_active = False
            self.tx_p = p_val & 1
            self.tx_n = (n_val & 1) if n_val is not None else ((p_val ^ 1) if self.diff_out else 0)
            self.nrzi_state = p_val & 1

    def accept_tx_bit(self, raw_bit: int, bit_total_clks: int, is_stuffed: bool = False) -> None:
        """Accept a new raw data bit (from OUT PINS or internal stuffed-bit generator)."""
        b = raw_bit & 1
        self.force_raw = False
        self.active_tx = True
        self.cur_raw_bit = b
        self.bit_total_clks = max(1, bit_total_clks)
        self.bit_phase_cnt = 0

        if not is_stuffed and self.crc_dir == 0:
            self.step_crc(b)

        p = self._encode_first_half(b)
        self._apply_tx_outputs(p, se0=False)

        # Bit-stuff detection
        if not is_stuffed and self.stuff_n > 0:
            if self.stuff_pol == 0:
                # Ones-only stuffing (USB, HDLC)
                if b == 1:
                    self.stuff_cnt += 1
                    if self.stuff_cnt >= self.stuff_n:
                        self.stuffed_pending = True
                        self.stuffed_bit_val = 0
                        self.stuff_cnt = 0
                else:
                    self.stuff_cnt = 0
            else:
                # Identical-polarity stuffing (CAN)
                if self.stuff_cnt == 0 or b != self.last_bit:
                    self.stuff_cnt = 1
                    self.last_bit = b
                else:
                    self.stuff_cnt += 1
                    if self.stuff_cnt >= self.stuff_n:
                        self.stuffed_pending = True
                        self.stuffed_bit_val = b ^ 1
                        self.last_bit = b ^ 1
                        self.stuff_cnt = 1

    def tick_sys_clk(self) -> None:
        """Advance sub-bit line coder counter on every system clock."""
        if not self.active_tx:
            return
        self.bit_phase_cnt += 1
        half_pt = max(1, self.bit_total_clks // 2)
        if self.bit_phase_cnt == half_pt and self.line_mode in (
            LineMode.MANCHESTER_IEEE,
            LineMode.MANCHESTER_THOMAS,
            LineMode.DIFF_MANCHESTER,
            LineMode.RZ,
        ):
            p2 = self._encode_second_half(self.cur_raw_bit)
            self._apply_tx_outputs(p2, se0=False)

    def on_core_bit_boundary(self, bit_total_clks: int, core_bit_ticks: int) -> bool:
        """
        Called when a core bit-period finishes (ready for next bit / instruction).
        Returns True if U-PLSE asserts plse_hold for this core tick to inject a stuffed bit.
        """
        if self.hold_rem_ticks > 0:
            self.hold_rem_ticks -= 1
            return True

        self.plse_hold = False

        if self.stuffed_pending:
            self.stuffed_pending = False
            self.plse_hold = True
            self.just_stuffed = True
            self.hold_rem_ticks = max(0, core_bit_ticks - 1)
            self.accept_tx_bit(self.stuffed_bit_val, bit_total_clks, is_stuffed=True)
            return True

        self.plse_hold = False
        return False

    def filter_inputs(self, raw_bus: int) -> int:
        """Apply optional 2..5 stage digital deglitch filter to external protocol pins (0..7, 19..23)."""
        if not self.deglitch_en:
            return raw_bus & 0xFFFFFF
        depth = self.filter_depth + 2  # 2, 3, 4, 5
        out_bus = raw_bus & 0x07FF00  # Pass pins 8..18 directly
        for pin in (*range(0, 8), *range(19, 24)):
            sample = (raw_bus >> pin) & 1
            hist = self.filt_hist[pin]
            hist.pop()
            hist.insert(0, sample)
            window = hist[:depth]
            if depth == 2:
                if window[0] == window[1]:
                    self.filt_out[pin] = window[0]
            else:
                ones = sum(window)
                thresh = (depth // 2) + 1
                self.filt_out[pin] = 1 if ones >= thresh else 0
            out_bus |= (self.filt_out[pin] & 1) << pin
        return out_bus


# ---------------------------------------------------------------------------
# Micro-Engine Core Model
# ---------------------------------------------------------------------------

@dataclass
class CoreModel:
    """Single 18-bit ISA v2.0 Micro-Engine Core."""

    core_id: int
    imem: List[int] = field(default_factory=lambda: [0] * 32)
    plse: PlseModel = field(default_factory=PlseModel)

    # Configuration registers
    div_int: int = 1
    div_frac: int = 0
    wrap_target: int = 0
    wrap_end: int = 31
    jmp_pin: int = 0
    pull_thresh: int = 16  # 1..16 (0 encodes 16)
    push_thresh: int = 16
    autopull: bool = False
    autopush: bool = False
    out_shiftdir: int = 1  # 1 = right (LSB-first), 0 = left (MSB-first)
    in_shiftdir: int = 0   # 0 = left (MSB-first), 1 = right (LSB-first)
    sideset_en: bool = False
    sideset_oe_en: bool = False

    out_base: int = 10
    set_base: int = 10
    in_base: int = 0
    ss_pin_a: int = PIN_UNMAPPED
    ss_pin_b: int = PIN_UNMAPPED
    ss_oe_pin: int = 0
    out_count: int = 1
    set_count: int = 1

    # Architectural state
    pc: int = 0
    delay_cnt: int = 0
    x: int = 0
    y: int = 0
    isr: int = 0
    isr_count: int = 0
    osr: int = 0
    osr_count: int = 16  # Empty on reset
    tx_fifo: List[int] = field(default_factory=list)
    rx_fifo: List[int] = field(default_factory=list)

    # Clock divider state
    div_cnt: int = 0
    frac_accum: int = 0
    last_eff_div: int = 1

    # Execution tracking
    exec_pending: bool = False
    exec_instr: int = 0
    irq_wait_armed: bool = False
    stalled: bool = False

    # Core-driven pin state (24-bit bitmasks for mapped outputs and OEs)
    pin_out_mask: int = 0
    pin_out_val: int = 0
    pin_oe_mask: int = 0
    pin_oe_val: int = 0

    # Bit-stuff hold tracking for multi-tick OUT instructions
    active_out_ticks: int = 1
    active_out_rem: int = 0

    def __post_init__(self) -> None:
        if self.core_id == 1 and self.out_base == 10:
            self.out_base = 12
            self.set_base = 12
            self.in_base = 7

    def reset(self, clear_imem: bool = False, clear_fifos: bool = True) -> None:
        if clear_imem:
            self.imem = [0] * 32
        self.pc = 0
        self.delay_cnt = 0
        self.x = 0
        self.y = 0
        self.isr = 0
        self.isr_count = 0
        self.osr = 0
        self.osr_count = self._eff_pull_thresh()
        if clear_fifos:
            self.tx_fifo.clear()
            self.rx_fifo.clear()
        self.div_cnt = 0
        self.frac_accum = 0
        self.last_eff_div = max(1, self.div_int)
        self.exec_pending = False
        self.exec_instr = 0
        self.irq_wait_armed = False
        self.stalled = False
        self.pin_out_mask = 0
        self.pin_out_val = 0
        self.pin_oe_mask = 0
        self.pin_oe_val = 0
        self.active_out_ticks = 1
        self.active_out_rem = 0
        self.plse.reset()

    def _eff_pull_thresh(self) -> int:
        return 16 if self.pull_thresh == 0 else min(16, self.pull_thresh)

    def _eff_push_thresh(self) -> int:
        return 16 if self.push_thresh == 0 else min(16, self.push_thresh)

    def get_exec_ctrl(self) -> int:
        return (
            ((1 if self.sideset_oe_en else 0) << 15)
            | ((self.jmp_pin & 0x1F) << 10)
            | ((self.wrap_end & 0x1F) << 5)
            | (self.wrap_target & 0x1F)
        )

    def set_exec_ctrl(self, val: int) -> None:
        self.wrap_target = val & 0x1F
        self.wrap_end = (val >> 5) & 0x1F
        self.jmp_pin = (val >> 10) & 0x1F
        self.sideset_oe_en = bool((val >> 15) & 1)

    def get_shift_ctrl(self) -> int:
        return (
            ((1 if self.sideset_en else 0) << 14)
            | ((self.in_shiftdir & 1) << 13)
            | ((self.out_shiftdir & 1) << 12)
            | ((1 if self.autopush else 0) << 11)
            | ((1 if self.autopull else 0) << 10)
            | ((self.push_thresh & 0x1F) << 5)
            | (self.pull_thresh & 0x1F)
        )

    def set_shift_ctrl(self, val: int) -> None:
        self.pull_thresh = val & 0x1F
        self.push_thresh = (val >> 5) & 0x1F
        self.autopull = bool((val >> 10) & 1)
        self.autopush = bool((val >> 11) & 1)
        self.out_shiftdir = (val >> 12) & 1
        self.in_shiftdir = (val >> 13) & 1
        self.sideset_en = bool((val >> 14) & 1)

    def get_pin_base(self) -> int:
        return ((self.in_base & 0x1F) << 10) | ((self.set_base & 0x1F) << 5) | (self.out_base & 0x1F)

    def set_pin_base(self, val: int) -> None:
        self.out_base = val & 0x1F
        self.set_base = (val >> 5) & 0x1F
        self.in_base = (val >> 10) & 0x1F

    def get_pin_side(self) -> int:
        return ((self.ss_oe_pin & 0x1F) << 10) | ((self.ss_pin_b & 0x1F) << 5) | (self.ss_pin_a & 0x1F)

    def set_pin_side(self, val: int) -> None:
        self.ss_pin_a = val & 0x1F
        self.ss_pin_b = (val >> 5) & 0x1F
        self.ss_oe_pin = (val >> 10) & 0x1F

    def get_pin_width(self) -> int:
        return ((self.set_count & 0xF) << 4) | (self.out_count & 0xF)

    def set_pin_width(self, val: int) -> None:
        oc = val & 0xF
        sc = (val >> 4) & 0xF
        self.out_count = oc if oc >= 1 else 1
        self.set_count = sc if sc >= 1 else 1

    def push_tx(self, word: int) -> bool:
        if len(self.tx_fifo) >= 4:
            return False
        self.tx_fifo.append(word & 0xFFFF)
        return True

    def pop_rx(self) -> Optional[int]:
        if not self.rx_fifo:
            return None
        return self.rx_fifo.pop(0)

    def _set_pin_bit(self, pin: int, val: int) -> None:
        if 0 <= pin < 24:
            self.pin_out_mask |= 1 << pin
            if val & 1:
                self.pin_out_val |= 1 << pin
            else:
                self.pin_out_val &= ~(1 << pin)

    def _set_oe_bit(self, pin: int, oe: int) -> None:
        if 0 <= pin < 24:
            self.pin_oe_mask |= 1 << pin
            if oe & 1:
                self.pin_oe_val |= 1 << pin
            else:
                self.pin_oe_val &= ~(1 << pin)

    def _write_pin_range(self, base: int, count: int, val: int) -> None:
        for i in range(count):
            p = base + i
            if p < 24:
                self._set_pin_bit(p, (val >> i) & 1)

    def _write_oe_range(self, base: int, count: int, val: int) -> None:
        for i in range(count):
            p = base + i
            if p < 24:
                self._set_oe_bit(p, (val >> i) & 1)

    def _read_pin_range(self, filtered_in: int, base: int, count: int = 16) -> int:
        res = 0
        for i in range(count):
            p = base + i
            if p < 24:
                res |= ((filtered_in >> p) & 1) << i
        return res

    def _apply_sideset(self, side: int) -> None:
        if self.sideset_en:
            ss_a = (side >> 2) & 1
            ss_b = (side >> 1) & 1
            if self.ss_pin_a < 24:
                self._set_pin_bit(self.ss_pin_a, ss_a)
                self._set_oe_bit(self.ss_pin_a, 1)
            if self.ss_pin_b < 24:
                self._set_pin_bit(self.ss_pin_b, ss_b)
                self._set_oe_bit(self.ss_pin_b, 1)
        if self.sideset_oe_en:
            ss_oe = side & 1
            if self.ss_oe_pin < 24:
                self._set_oe_bit(self.ss_oe_pin, ss_oe)

    def _write_dst_from_mov(self, dst: int, val: int) -> Optional[int]:
        """Write 16-bit value to MOV/OUT destination. Returns new PC if dst == PC."""
        v = val & 0xFFFF
        if dst == 0:  # PINS
            self._write_pin_range(self.out_base, self.out_count, v)
            if self.plse.is_shaping_active():
                self.plse.force_direct_pins(v & 1, (v >> 1) & 1 if self.out_count > 1 else None)
        elif dst == 1:  # X
            self.x = v
        elif dst == 2:  # Y
            self.y = v
        elif dst == 3:  # EXEC
            self.exec_pending = True
            self.exec_instr = v & 0x3FFFF
        elif dst == 4:  # PC (MOV)
            return v & 0x1F
        elif dst == 5:  # ISR
            self.isr = v
            self.isr_count = 0
        elif dst == 6:  # OSR
            self.osr = v
            self.osr_count = 0
        return None

    def step(
        self, enabled: bool, raw_inputs: int, irq_flags: int
    ) -> Tuple[int, int]:
        """
        Execute 1 system clock cycle on this core + U-PLSE.
        Returns (irq_set_mask, irq_clr_mask) to be applied synchronously.
        """
        if not enabled:
            return 0, 0

        # Filter inputs through U-PLSE deglitcher
        filt_in = self.plse.filter_inputs(raw_inputs)

        # Clock divider step (runs every system clock)
        core_clk_en = self.div_cnt == 0
        if core_clk_en:
            accum_sum = self.frac_accum + self.div_frac
            self.frac_accum = accum_sum & 0xFF
            carry = (accum_sum >> 8) & 1
            eff_div = max(1, self.div_int) + carry
            self.last_eff_div = eff_div
            self.div_cnt = eff_div - 1
        else:
            self.div_cnt -= 1

        # Advance sub-bit line shaper counter on every system clock
        self.plse.tick_sys_clk()

        if not core_clk_en:
            return 0, 0

        # Check bit-boundary hold when U-PLSE needs to insert a stuffed bit
        if self.active_out_rem > 0:
            self.active_out_rem -= 1
        if self.active_out_rem == 0:
            if self.plse.on_core_bit_boundary(
                bit_total_clks=self.last_eff_div * self.active_out_ticks,
                core_bit_ticks=self.active_out_ticks,
            ):
                self.stalled = True
                return 0, 0
        if self.plse.seen_first_bit and not self.plse.just_stuffed:
            self.plse.ticks_since_tx = min(16, self.plse.ticks_since_tx + 1)

        # Inline delay counter phase
        if self.delay_cnt > 0:
            self.delay_cnt -= 1
            self.stalled = False
            return 0, 0

        # Fetch active instruction
        if self.exec_pending:
            instr = self.exec_instr
            self.exec_pending = False
        else:
            instr = self.imem[self.pc]

        side = (instr >> 15) & 0x7
        delay = (instr >> 11) & 0xF
        opcode = (instr >> 8) & 0x7
        operand = instr & 0xFF

        # Concurrent Side-Set
        self._apply_sideset(side)

        self.stalled = False
        irq_set = 0
        irq_clr = 0
        next_pc = self.wrap_target if self.pc == self.wrap_end else ((self.pc + 1) & 0x1F)
        pull_th = self._eff_pull_thresh()
        push_th = self._eff_push_thresh()

        if opcode == 0b000:  # JMP
            cond = (operand >> 5) & 0x7
            addr = operand & 0x1F
            taken = False
            if cond == 0:
                taken = True
            elif cond == 1:
                taken = self.x == 0
            elif cond == 2:
                taken = self.x != 0
                self.x = (self.x - 1) & 0xFFFF
            elif cond == 3:
                taken = self.y == 0
            elif cond == 4:
                taken = self.y != 0
                self.y = (self.y - 1) & 0xFFFF
            elif cond == 5:
                taken = self.x != self.y
            elif cond == 6:
                taken = ((filt_in >> self.jmp_pin) & 1) == 1 if self.jmp_pin < 24 else False
            elif cond == 7:
                taken = self.osr_count < pull_th
            if taken:
                next_pc = addr

        elif opcode == 0b001:  # WAIT
            pol = (operand >> 7) & 1
            src = (operand >> 5) & 0x3
            idx = operand & 0x1F
            val = 0
            if src == 0b00:  # GPIO
                val = (filt_in >> idx) & 1 if idx < 24 else 0
            elif src == 0b01:  # PIN relative to in_base
                p = self.in_base + idx
                val = (filt_in >> p) & 1 if p < 24 else 0
            elif src == 0b10:  # IRQ
                val = (irq_flags >> (idx & 0x7)) & 1
            if val != pol:
                self.stalled = True

        elif opcode == 0b010:  # IN
            src = (operand >> 5) & 0x7
            raw_cnt = operand & 0x1F
            cnt = 32 if raw_cnt == 0 else raw_cnt
            c = min(16, cnt)
            mask = (1 << c) - 1

            src_val = 0
            if src == 0b000:  # PINS
                src_val = self._read_pin_range(filt_in, self.in_base, c)
            elif src == 0b001:  # X
                src_val = self.x
            elif src == 0b010:  # Y
                src_val = self.y
            elif src == 0b011:  # NULL
                src_val = 0
            elif src == 0b100:  # ISR
                src_val = self.isr
            elif src == 0b101:  # OSR
                src_val = self.osr
            elif src == 0b110:  # STATUS
                src_val = self._read_status(filt_in)
            elif src == 0b111:  # CRC
                src_val = self.plse.crc_reg

            if self.in_shiftdir == 1:
                new_isr = ((self.isr >> c) | ((src_val & mask) << (16 - c))) & 0xFFFF
            else:
                new_isr = ((self.isr << c) | (src_val & mask)) & 0xFFFF
            new_cnt = min(16, self.isr_count + c)

            if self.autopush and new_cnt >= push_th:
                if len(self.rx_fifo) < 4:
                    self.rx_fifo.append(new_isr)
                    self.isr = 0
                    self.isr_count = 0
                else:
                    self.stalled = True
            else:
                self.isr = new_isr
                self.isr_count = new_cnt

        elif opcode == 0b011:  # OUT
            dst = (operand >> 5) & 0x7
            raw_cnt = operand & 0x1F
            cnt = 32 if raw_cnt == 0 else raw_cnt
            c = min(16, cnt)
            mask = (1 << c) - 1

            did_pre_pull = False
            if self.autopull and self.osr_count >= pull_th:
                if self.tx_fifo:
                    self.osr = self.tx_fifo.pop(0)
                    self.osr_count = 0
                    did_pre_pull = True
                else:
                    self.stalled = True

            if not self.stalled:
                if self.out_shiftdir == 1:
                    val = self.osr & mask
                    self.osr = (self.osr >> c) & 0xFFFF
                else:
                    val = (self.osr >> (16 - c)) & mask
                    self.osr = (self.osr << c) & 0xFFFF
                self.osr_count = min(16, self.osr_count + c)

                if dst == 0b000:  # PINS
                    self._write_pin_range(self.out_base, self.out_count, val)
                    if self.plse.is_shaping_active():
                        if self.plse.seen_first_bit and not self.plse.just_stuffed and self.plse.ticks_since_tx > 0:
                            self.plse.last_bit_ticks = self.plse.ticks_since_tx
                        else:
                            self.plse.last_bit_ticks = max(self.plse.last_bit_ticks, 1 + delay) if self.plse.just_stuffed else (1 + delay)
                        self.plse.seen_first_bit = True
                        self.plse.just_stuffed = False
                        self.plse.ticks_since_tx = 0
                        bit_ticks = max(1 + delay, self.plse.last_bit_ticks)
                        self.active_out_ticks = bit_ticks
                        self.active_out_rem = bit_ticks
                        self.plse.accept_tx_bit(
                            val & 1, bit_total_clks=self.last_eff_div * bit_ticks, is_stuffed=False
                        )
                    elif self.plse.crc_en and self.plse.crc_dir == 0:
                        self.plse.step_crc(val & 1)
                elif dst == 0b001:  # X
                    self.x = val
                elif dst == 0b010:  # Y
                    self.y = val
                elif dst == 0b011:  # NULL
                    pass
                elif dst == 0b100:  # PINDIRS
                    self._write_oe_range(self.out_base, self.out_count, val)
                elif dst == 0b101:  # PC
                    next_pc = val & 0x1F
                elif dst == 0b110:  # ISR
                    self.isr = val
                    self.isr_count = c
                elif dst == 0b111:  # EXEC
                    self.exec_pending = True
                    self.exec_instr = val

                # Post-shift autopull refill (max 1 FIFO pop per clock cycle)
                if not did_pre_pull and self.autopull and self.osr_count >= pull_th and self.tx_fifo:
                    self.osr = self.tx_fifo.pop(0)
                    self.osr_count = 0

        elif opcode == 0b100:  # PUSH / PULL
            direction = (operand >> 7) & 1
            cond_bit = (operand >> 6) & 1
            noblock = (operand >> 5) & 1
            if direction == 0:  # PUSH
                if cond_bit and self.isr_count < push_th:
                    pass
                elif len(self.rx_fifo) < 4:
                    self.rx_fifo.append(self.isr)
                    self.isr = 0
                    self.isr_count = 0
                elif noblock:
                    self.isr = 0
                    self.isr_count = 0
                else:
                    self.stalled = True
            else:  # PULL
                if cond_bit and self.osr_count < pull_th:
                    pass
                elif self.tx_fifo:
                    self.osr = self.tx_fifo.pop(0)
                    self.osr_count = 0
                elif noblock:
                    self.osr = self.x
                    self.osr_count = 0
                else:
                    self.stalled = True

        elif opcode == 0b101:  # MOV
            dst = (operand >> 5) & 0x7
            op = (operand >> 3) & 0x3
            src = operand & 0x7

            src_val = 0
            if src == 0b000:  # PINS
                src_val = self._read_pin_range(filt_in, self.in_base, 16)
            elif src == 0b001:  # X
                src_val = self.x
            elif src == 0b010:  # Y
                src_val = self.y
            elif src == 0b011:  # NULL
                src_val = 0
            elif src == 0b100:  # STATUS
                src_val = self._read_status(filt_in)
            elif src == 0b101:  # ISR
                src_val = self.isr
            elif src == 0b110:  # OSR
                src_val = self.osr
            elif src == 0b111:  # CRC
                src_val = self.plse.crc_reg

            if op == 0b01:  # Invert
                src_val = (~src_val) & 0xFFFF
            elif op == 0b10:  # Bit-reverse
                src_val = bitrev(src_val, 16)

            # Avoid no-op side effects on MOV Y, Y (NOP)
            if not (dst == 2 and op == 0 and src == 2):
                branch = self._write_dst_from_mov(dst, src_val)
                if branch is not None:
                    next_pc = branch

        elif opcode == 0b110:  # SET
            dst = (operand >> 5) & 0x7
            data = operand & 0x1F
            if dst == 0b000:  # PINS
                self._write_pin_range(self.set_base, self.set_count, data)
                if self.plse.is_shaping_active():
                    n_bit = (data >> 1) & 1 if self.set_count > 1 else None
                    self.plse.force_direct_pins(data & 1, n_bit)
            elif dst == 0b001:  # X
                self.x = data
            elif dst == 0b010:  # Y
                self.y = data
            elif dst == 0b100:  # PINDIRS
                self._write_oe_range(self.set_base, self.set_count, data)
            elif dst == 0b111:  # PLSE inline control
                # bit 0: crc_reset, bit 1: crc_en, bit 2: force SE0, bit 3: clear SE0/idle
                if data & 0x1:
                    self.plse.reset_crc()
                self.plse.crc_en = bool((data >> 1) & 1)
                if data & 0x4:
                    self.plse.force_direct_pins(0, 0)

        elif opcode == 0b111:  # IRQ
            wait_bit = (operand >> 7) & 1
            clr_bit = (operand >> 6) & 1
            idx = operand & 0x7
            if clr_bit:
                irq_clr |= 1 << idx
                self.irq_wait_armed = False
            else:
                if wait_bit:
                    if not self.irq_wait_armed:
                        irq_set |= 1 << idx
                        self.irq_wait_armed = True
                        self.stalled = True
                    elif (irq_flags >> idx) & 1:
                        self.stalled = True
                    else:
                        self.irq_wait_armed = False
                else:
                    irq_set |= 1 << idx

        if not self.stalled:
            self.pc = next_pc
            self.delay_cnt = delay

        return irq_set, irq_clr

    def _read_status(self, filt_in: int) -> int:
        # Status word: [0]=tx_empty, [1]=tx_full, [2]=rx_empty, [3]=rx_full, [4]=se0
        d_p = (filt_in >> PIN_NAMES["USB_DP"]) & 1
        d_m = (filt_in >> PIN_NAMES["USB_DM"]) & 1
        se0 = 1 if (self.plse.se0_detect and d_p == 0 and d_m == 0) else 0
        return (
            (se0 << 4)
            | ((1 if len(self.rx_fifo) >= 4 else 0) << 3)
            | ((1 if len(self.rx_fifo) == 0 else 0) << 2)
            | ((1 if len(self.tx_fifo) >= 4 else 0) << 1)
            | (1 if len(self.tx_fifo) == 0 else 0)
        )

    def get_effective_outputs(self) -> Tuple[int, int, int]:
        """
        Return (out_mask, out_val, oe_val) contributed by this core + its U-PLSE.
        When U-PLSE shaping is active on out_base (+ out_base+1 if diff_out),
        U-PLSE output overrides the core's raw OUT/SET bit on those pins.
        """
        out_mask = self.pin_out_mask
        out_val = self.pin_out_val
        oe_val = self.pin_oe_val

        if self.plse.is_shaping_active() and (self.plse.active_tx or self.plse.force_raw):
            p = self.out_base
            if 0 <= p < 24:
                out_mask |= 1 << p
                if self.plse.tx_p:
                    out_val |= 1 << p
                else:
                    out_val &= ~(1 << p)
                if p < 8:
                    oe_val |= 1 << p
            if self.plse.diff_out and (p + 1) < 24:
                out_mask |= 1 << (p + 1)
                if self.plse.tx_n:
                    out_val |= 1 << (p + 1)
                else:
                    out_val &= ~(1 << (p + 1))
                if (p + 1) < 8:
                    oe_val |= 1 << (p + 1)

        return out_mask, out_val, oe_val


# ---------------------------------------------------------------------------
# Full System Golden Model (Dual Core + U-PLSE + Crossbar + Host SPI)
# ---------------------------------------------------------------------------

class ProtocolEmulatorGolden:
    """Cycle-accurate golden reference model matching tt_um_sandeep271958_uplse."""

    def __init__(self, clock_mhz: float = 60.0):
        self.clock_mhz = clock_mhz
        self.cores = [CoreModel(core_id=0), CoreModel(core_id=1)]
        self.core_en = [False, False]
        self.irq_flags = 0

        # Crossbar registers
        self.xbar_pin_map = 0
        self.xbar_ctrl = 0  # [0]=LP01, [1]=LP10, [2]=IRQ_LP, [3]=BYPASS_PADS, [4]=OD_I2C, [5]=OD_CAN

        # Registered pad outputs (updated on each step)
        self.uo_out = 0
        self.uio_out = 0
        self.uio_oe = 0
        self.cycle_count = 0

        # 2-FF async-assert / sync-release reset synchronizer (starts released for unit tests)
        self._rst_sync_pipe = [1, 1]

        # 2-FF external protocol input synchronizers (ui_in[7:0], uio_in[7:0])
        self._ui_in_sync = [0, 0]
        self._uio_in_sync = [0, 0]

        # Host SPI slave transaction state (with 2-FF CDC synchronizers)
        self._spi_cs_n_sync = [1, 1]
        self._spi_sclk_sync = [0, 0]
        self._spi_mosi_sync = [0, 0]
        self._spi_prev_cs_n = 1
        self._spi_prev_sclk = 0
        self._spi_bit_cnt = 0
        self._spi_byte_idx = 0
        self._spi_mosi_shift = 0
        self._spi_miso_shift = 0
        self._spi_cmd = 0
        self._spi_addr = 0
        self._spi_word_buf = 0
        self._spi_miso_bit = 0
        self._pending_reg_writes: List[Tuple[int, int]] = []
        self._pending_imem_writes: List[Tuple[int, int, int]] = []
        self._pending_rx_pops: List[int] = []

    def reset(self, keep_sync_pipe: bool = False) -> None:
        # Hardware reset clears all Host SPI config registers, IMEM, FIFOs, PLSE, and cores
        self.cores = [CoreModel(core_id=0), CoreModel(core_id=1)]
        self.core_en = [False, False]
        self.irq_flags = 0
        self.xbar_pin_map = 0
        self.xbar_ctrl = 0
        self.uo_out = 0
        self.uio_out = 0
        self.uio_oe = 0
        self.cycle_count = 0
        if not keep_sync_pipe:
            self._rst_sync_pipe = [1, 1]
        self._ui_in_sync = [0, 0]
        self._uio_in_sync = [0, 0]
        self._spi_cs_n_sync = [1, 1]
        self._spi_sclk_sync = [0, 0]
        self._spi_mosi_sync = [0, 0]
        self._spi_prev_cs_n = 1
        self._spi_prev_sclk = 0
        self._spi_bit_cnt = 0
        self._spi_byte_idx = 0
        self._spi_mosi_shift = 0
        self._spi_miso_shift = 0
        self._spi_cmd = 0
        self._spi_addr = 0
        self._spi_word_buf = 0
        self._spi_miso_bit = 0
        self._pending_reg_writes.clear()
        self._pending_imem_writes.clear()
        self._pending_rx_pops.clear()

    # --- Host Control / Register Interface ---------------------------------

    def load_program(
        self,
        words: Sequence[int],
        core_id: int = 0,
        origin: int = 0,
        wrap_target: int = 0,
        wrap_end: int = 31,
    ) -> None:
        """Load 18-bit instruction words into a core's 32x18 DFF register file."""
        core = self.cores[core_id]
        for offset, w in enumerate(words):
            addr = origin + offset
            if 0 <= addr < 32:
                core.imem[addr] = w & 0x3FFFF
        core.wrap_target = wrap_target & 0x1F
        core.wrap_end = wrap_end & 0x1F

    def load_assembled(self, prog, core_id: int = 0) -> None:
        """Load an AssembledProgram object from assembler/pasm.py directly."""
        core = self.cores[core_id]
        for addr, w in prog.addr_map.items():
            if 0 <= addr < 32:
                core.imem[addr] = w & 0x3FFFF
        core.wrap_target = prog.wrap_target & 0x1F
        core.wrap_end = prog.wrap_end & 0x1F

    def write_reg(self, addr: int, value: int) -> None:
        """Write to a memory-mapped register (matching Host SPI Register Map)."""
        v8 = value & 0xFF
        v16 = value & 0xFFFF
        c0, c1 = self.cores[0], self.cores[1]

        if addr == RegAddr.SYS_CTRL:
            self.core_en[0] = bool(v8 & 0x01)
            self.core_en[1] = bool(v8 & 0x02)
            if v8 & 0x04:
                c0.reset(clear_imem=False, clear_fifos=True)
            if v8 & 0x08:
                c1.reset(clear_imem=False, clear_fifos=True)
        elif addr == RegAddr.CORE0_DIV_INT:
            c0.div_int = max(1, v16)
        elif addr == RegAddr.CORE0_DIV_FRAC:
            c0.div_frac = v8
        elif addr == RegAddr.CORE1_DIV_INT:
            c1.div_int = max(1, v16)
        elif addr == RegAddr.CORE1_DIV_FRAC:
            c1.div_frac = v8
        elif addr == RegAddr.CORE0_PLSE_LINE:
            c0.plse.set_line_ctrl(v8)
        elif addr == RegAddr.CORE0_PLSE_POLY:
            c0.plse.crc_poly = v16
        elif addr == RegAddr.CORE0_PLSE_INIT:
            c0.plse.crc_init = v16
            c0.plse.reset_crc()
        elif addr == RegAddr.CORE0_PLSE_CTRL:
            c0.plse.set_crc_ctrl(v8)
        elif addr == RegAddr.CORE0_PLSE_FILT:
            c0.plse.set_filt_ctrl(v8)
        elif addr == RegAddr.CORE1_PLSE_LINE:
            c1.plse.set_line_ctrl(v8)
        elif addr == RegAddr.CORE1_PLSE_POLY:
            c1.plse.crc_poly = v16
        elif addr == RegAddr.CORE1_PLSE_INIT:
            c1.plse.crc_init = v16
            c1.plse.reset_crc()
        elif addr == RegAddr.CORE1_PLSE_CTRL:
            c1.plse.set_crc_ctrl(v8)
        elif addr == RegAddr.CORE1_PLSE_FILT:
            c1.plse.set_filt_ctrl(v8)
        elif addr == RegAddr.XBAR_PIN_MAP:
            self.xbar_pin_map = v16
        elif addr == RegAddr.XBAR_CTRL:
            self.xbar_ctrl = v8
        elif addr == RegAddr.CORE0_TX_FIFO:
            c0.push_tx(v16)
        elif addr == RegAddr.CORE1_TX_FIFO:
            c1.push_tx(v16)
        elif addr == RegAddr.CORE0_EXEC_CTRL:
            c0.set_exec_ctrl(v16)
        elif addr == RegAddr.CORE0_SHIFT_CTRL:
            c0.set_shift_ctrl(v16)
        elif addr == RegAddr.CORE0_PIN_BASE:
            c0.set_pin_base(v16)
        elif addr == RegAddr.CORE0_PIN_SIDE:
            c0.set_pin_side(v16)
        elif addr == RegAddr.CORE0_PIN_WIDTH:
            c0.set_pin_width(v8)
        elif addr == RegAddr.CORE1_EXEC_CTRL:
            c1.set_exec_ctrl(v16)
        elif addr == RegAddr.CORE1_SHIFT_CTRL:
            c1.set_shift_ctrl(v16)
        elif addr == RegAddr.CORE1_PIN_BASE:
            c1.set_pin_base(v16)
        elif addr == RegAddr.CORE1_PIN_SIDE:
            c1.set_pin_side(v16)
        elif addr == RegAddr.CORE1_PIN_WIDTH:
            c1.set_pin_width(v8)
        elif addr == RegAddr.IRQ_FLAGS:
            # Write-1-to-clear
            self.irq_flags &= ~v8

    def read_reg(self, addr: int) -> int:
        """Read a memory-mapped register."""
        c0, c1 = self.cores[0], self.cores[1]
        if addr == RegAddr.SYS_CTRL:
            return (1 if self.core_en[0] else 0) | ((1 if self.core_en[1] else 0) << 1)
        if addr == RegAddr.SYS_STATUS:
            return (
                ((1 if self.core_en[0] and not c0.stalled else 0) << 0)
                | ((1 if self.core_en[1] and not c1.stalled else 0) << 1)
                | ((1 if len(c0.tx_fifo) >= 4 else 0) << 2)
                | ((1 if len(c0.tx_fifo) == 0 else 0) << 3)
                | ((1 if len(c0.rx_fifo) == 0 else 0) << 4)
                | ((1 if len(c1.tx_fifo) >= 4 else 0) << 5)
                | ((1 if len(c1.tx_fifo) == 0 else 0) << 6)
                | ((1 if len(c1.rx_fifo) == 0 else 0) << 7)
            )
        if addr == RegAddr.CORE0_DIV_INT:
            return c0.div_int
        if addr == RegAddr.CORE0_DIV_FRAC:
            return c0.div_frac
        if addr == RegAddr.CORE1_DIV_INT:
            return c1.div_int
        if addr == RegAddr.CORE1_DIV_FRAC:
            return c1.div_frac
        if addr == RegAddr.CORE0_PLSE_LINE:
            return c0.plse.get_line_ctrl()
        if addr == RegAddr.CORE0_PLSE_POLY:
            return c0.plse.crc_poly
        if addr == RegAddr.CORE0_PLSE_INIT:
            return c0.plse.crc_init
        if addr == RegAddr.CORE0_PLSE_CTRL:
            return c0.plse.get_crc_ctrl()
        if addr == RegAddr.CORE0_PLSE_FILT:
            return c0.plse.get_filt_ctrl()
        if addr == RegAddr.CORE1_PLSE_LINE:
            return c1.plse.get_line_ctrl()
        if addr == RegAddr.CORE1_PLSE_POLY:
            return c1.plse.crc_poly
        if addr == RegAddr.CORE1_PLSE_INIT:
            return c1.plse.crc_init
        if addr == RegAddr.CORE1_PLSE_CTRL:
            return c1.plse.get_crc_ctrl()
        if addr == RegAddr.CORE1_PLSE_FILT:
            return c1.plse.get_filt_ctrl()
        if addr == RegAddr.XBAR_PIN_MAP:
            return self.xbar_pin_map
        if addr == RegAddr.XBAR_CTRL:
            return self.xbar_ctrl
        if addr == RegAddr.CORE0_RX_FIFO:
            val = c0.pop_rx()
            return 0 if val is None else val
        if addr == RegAddr.CORE1_RX_FIFO:
            val = c1.pop_rx()
            return 0 if val is None else val
        if addr == RegAddr.CORE0_EXEC_CTRL:
            return c0.get_exec_ctrl()
        if addr == RegAddr.CORE0_SHIFT_CTRL:
            return c0.get_shift_ctrl()
        if addr == RegAddr.CORE0_PIN_BASE:
            return c0.get_pin_base()
        if addr == RegAddr.CORE0_PIN_SIDE:
            return c0.get_pin_side()
        if addr == RegAddr.CORE0_PIN_WIDTH:
            return c0.get_pin_width()
        if addr == RegAddr.CORE1_EXEC_CTRL:
            return c1.get_exec_ctrl()
        if addr == RegAddr.CORE1_SHIFT_CTRL:
            return c1.get_shift_ctrl()
        if addr == RegAddr.CORE1_PIN_BASE:
            return c1.get_pin_base()
        if addr == RegAddr.CORE1_PIN_SIDE:
            return c1.get_pin_side()
        if addr == RegAddr.CORE1_PIN_WIDTH:
            return c1.get_pin_width()
        if addr == RegAddr.IRQ_FLAGS:
            return self.irq_flags
        if addr == RegAddr.CORE0_CRC_VAL:
            return c0.plse.crc_reg
        if addr == RegAddr.CORE1_CRC_VAL:
            return c1.plse.crc_reg
        return 0

    def push_tx_fifo(self, word: int, core_id: int = 0) -> bool:
        return self.cores[core_id].push_tx(word)

    def pop_rx_fifo(self, core_id: int = 0) -> Optional[int]:
        return self.cores[core_id].pop_rx()

    def enable_cores(self, core0: bool = True, core1: bool = False) -> None:
        self.core_en[0] = core0
        self.core_en[1] = core1

    # --- Host SPI Slave Step (sampled synchronously on sys_clk) ------------

    def _read_reg_nopop(self, addr: int) -> int:
        """Read register value without popping RX FIFO (used for combinational latch)."""
        if addr == RegAddr.CORE0_RX_FIFO:
            return self.cores[0].rx_fifo[0] if self.cores[0].rx_fifo else 0
        if addr == RegAddr.CORE1_RX_FIFO:
            return self.cores[1].rx_fifo[0] if self.cores[1].rx_fifo else 0
        return self.read_reg(addr)

    def _step_host_spi(self, ui_in: int) -> None:
        raw_cs_n = (ui_in >> 0) & 1
        raw_sclk = (ui_in >> 1) & 1
        raw_mosi = (ui_in >> 2) & 1

        cs_n = self._spi_cs_n_sync[1]
        sclk = self._spi_sclk_sync[1]
        mosi = self._spi_mosi_sync[1]

        if cs_n == 1:
            self._spi_bit_cnt = 0
            self._spi_byte_idx = 0
            self._spi_word_buf = 0
            self._spi_miso_bit = 0
        else:
            if self._spi_prev_cs_n == 1:
                self._spi_bit_cnt = 0
                self._spi_byte_idx = 0
                self._spi_miso_shift = self._read_reg_nopop(RegAddr.SYS_STATUS)
                self._spi_miso_bit = (self._spi_miso_shift >> 7) & 1

            rising_sclk = (self._spi_prev_sclk == 0) and (sclk == 1)
            falling_sclk = (self._spi_prev_sclk == 1) and (sclk == 0)

            if rising_sclk:
                self._spi_mosi_shift = ((self._spi_mosi_shift << 1) | mosi) & 0xFF
                self._spi_bit_cnt += 1
                if self._spi_bit_cnt == 8:
                    byte_val = self._spi_mosi_shift
                    self._spi_bit_cnt = 0
                    if self._spi_byte_idx == 0:
                        self._spi_cmd = (byte_val >> 6) & 0x3
                        self._spi_addr = byte_val & 0x3F
                        if self._spi_cmd == 0b00:  # Read reg
                            self._spi_word_buf = self._read_reg_nopop(self._spi_addr)
                            if self._spi_addr == RegAddr.CORE0_RX_FIFO:
                                self._pending_rx_pops.append(0)
                            elif self._spi_addr == RegAddr.CORE1_RX_FIFO:
                                self._pending_rx_pops.append(1)
                    else:
                        self._handle_spi_payload_byte(byte_val)
                    self._spi_byte_idx += 1

            if falling_sclk and self._spi_bit_cnt == 0 and self._spi_byte_idx >= 1:
                if self._spi_cmd == 0b00:
                    shift = 8 if (self._spi_byte_idx % 2 == 0) else 0
                    self._spi_miso_shift = (self._spi_word_buf >> shift) & 0xFF
                else:
                    self._spi_miso_shift = (self._spi_miso_shift << 1) & 0xFF
                self._spi_miso_bit = (self._spi_miso_shift >> 7) & 1
            elif falling_sclk:
                self._spi_miso_shift = (self._spi_miso_shift << 1) & 0xFF
                self._spi_miso_bit = (self._spi_miso_shift >> 7) & 1

        self._spi_prev_cs_n = cs_n
        self._spi_prev_sclk = sclk
        self._spi_cs_n_sync = [raw_cs_n, self._spi_cs_n_sync[0]]
        self._spi_sclk_sync = [raw_sclk, self._spi_sclk_sync[0]]
        self._spi_mosi_sync = [raw_mosi, self._spi_mosi_sync[0]]

    def _handle_spi_payload_byte(self, byte_val: int) -> None:
        is_16b = self._spi_addr in (
            RegAddr.CORE0_DIV_INT,
            RegAddr.CORE1_DIV_INT,
            RegAddr.CORE0_PLSE_POLY,
            RegAddr.CORE0_PLSE_INIT,
            RegAddr.CORE1_PLSE_POLY,
            RegAddr.CORE1_PLSE_INIT,
            RegAddr.XBAR_PIN_MAP,
            RegAddr.CORE0_TX_FIFO,
            RegAddr.CORE1_TX_FIFO,
            RegAddr.CORE0_EXEC_CTRL,
            RegAddr.CORE0_SHIFT_CTRL,
            RegAddr.CORE0_PIN_BASE,
            RegAddr.CORE0_PIN_SIDE,
            RegAddr.CORE1_EXEC_CTRL,
            RegAddr.CORE1_SHIFT_CTRL,
            RegAddr.CORE1_PIN_BASE,
            RegAddr.CORE1_PIN_SIDE,
        )
        idx = self._spi_byte_idx - 1

        if self._spi_cmd == 0b01:  # Write Register (little-endian)
            if not is_16b:
                self._pending_reg_writes.append((self._spi_addr, byte_val))
            elif idx % 2 == 0:
                self._spi_word_buf = byte_val
            else:
                self._spi_word_buf |= byte_val << 8
                self._pending_reg_writes.append((self._spi_addr, self._spi_word_buf))

        elif self._spi_cmd == 0b10:  # Burst Write Program Memory (3 bytes/word)
            phase = idx % 3
            word_offset = idx // 3
            if phase == 0:
                self._spi_word_buf = byte_val
            elif phase == 1:
                self._spi_word_buf |= byte_val << 8
            else:
                self._spi_word_buf |= (byte_val & 0x3) << 16
                core_id = (self._spi_addr >> 5) & 1
                addr = (self._spi_addr + word_offset) & 0x1F
                self._pending_imem_writes.append((core_id, addr, self._spi_word_buf))

        elif self._spi_cmd == 0b11:  # FIFO stream write (2 bytes/word)
            if idx % 2 == 0:
                self._spi_word_buf = byte_val
            else:
                self._spi_word_buf |= byte_val << 8
                self._pending_reg_writes.append((self._spi_addr, self._spi_word_buf))

    def _commit_pending_spi_ops(self) -> None:
        while self._pending_rx_pops:
            cid = self._pending_rx_pops.pop(0)
            self.cores[cid].pop_rx()
        while self._pending_imem_writes:
            cid, addr, word = self._pending_imem_writes.pop(0)
            self.cores[cid].imem[addr] = word
        while self._pending_reg_writes:
            addr, val = self._pending_reg_writes.pop(0)
            self.write_reg(addr, val)

    # --- Cycle Step ---------------------------------------------------------

    def step(self, ui_in: int = 0, uio_in: int = 0, rst_n: int = 1, ena: int = 1) -> int:
        """Advance the entire ASIC by exactly 1 rising clock edge."""
        if rst_n == 0:
            self._rst_sync_pipe = [0, 0]
            self.reset(keep_sync_pipe=True)
            return 0
        rst_sync_n = self._rst_sync_pipe[1]
        self._rst_sync_pipe = [1, self._rst_sync_pipe[0]]
        if rst_sync_n == 0:
            self.reset(keep_sync_pipe=True)
            return 0
        if ena == 0:
            return self.uo_out

        self._step_host_spi(ui_in)

        # Build 24-bit physical input vector from 2-FF synchronized external pads:
        # [23:16]=ui_in_sync1, [15:8]=uo_out (synchronous), [7:0]=uio_in_sync1
        sync_ui_in = self._ui_in_sync[1]
        sync_uio_in = self._uio_in_sync[1]
        ext_bus = ((sync_ui_in & 0xFF) << 16) | ((self.uo_out & 0xFF) << 8) | (sync_uio_in & 0xFF)

        # Crossbar internal loopback routing
        c0_in_bus = ext_bus
        c1_in_bus = ext_bus
        c0_m, c0_v, _ = self.cores[0].get_effective_outputs()
        c1_m, c1_v, _ = self.cores[1].get_effective_outputs()

        if self.xbar_ctrl & 0x01:  # LOOPBACK_01: Core 0 TX -> Core 1 RX
            c1_in_bus = (c1_in_bus & ~c0_m) | (c0_v & c0_m)
        if self.xbar_ctrl & 0x02:  # LOOPBACK_10: Core 1 TX -> Core 0 RX
            c0_in_bus = (c0_in_bus & ~c1_m) | (c1_v & c1_m)

        s0, c0 = self.cores[0].step(self.core_en[0], c0_in_bus, self.irq_flags)
        s1, c1 = self.cores[1].step(self.core_en[1], c1_in_bus, self.irq_flags)
        self.irq_flags = (self.irq_flags | s0 | s1) & ~(c0 | c1) & 0xFF

        # Registered Crossbar Output Combining (Core 1 overrides Core 0 on overlap)
        m0, v0, oe0 = self.cores[0].get_effective_outputs()
        m1, v1, oe1 = self.cores[1].get_effective_outputs()

        comb_val = (v0 & m0 & ~m1) | (v1 & m1)
        comb_oe = (oe0 & (self.cores[0].pin_oe_mask | m0) & ~m1) | (oe1 & (self.cores[1].pin_oe_mask | m1))

        # Dedicated system outputs uo_out[0]=MISO, uo_out[1]=STATUS_IRQ
        new_uo = (comb_val >> 8) & 0xFC
        if self.irq_flags != 0:
            new_uo |= 0x02
        new_uo |= self._spi_miso_bit & 0x01

        new_uio_out = comb_val & 0xFF
        new_uio_oe = comb_oe & 0xFF

        # Open-drain modulation:
        # Bit 4 (OD_I2C): uio[0] (SDA) and uio[1] (SCL) drive 0 when low, High-Z when high
        if self.xbar_ctrl & 0x10:
            for p in (0, 1):
                if (new_uio_out >> p) & 1:
                    new_uio_oe &= ~(1 << p)
                new_uio_out &= ~(1 << p)

        # Bit 5 (OD_CAN): uio[4] (CAN_TX) drives dominant 0 actively, recessive 1 High-Z
        if self.xbar_ctrl & 0x20:
            if (new_uio_out >> 4) & 1:
                new_uio_oe &= ~(1 << 4)
            new_uio_out &= ~(1 << 4)

        # Bit 3 (BYPASS_PADS): suppress external pad driving during internal loopback self-test
        if self.xbar_ctrl & 0x08:
            new_uio_oe = 0
            new_uo &= 0x03

        self.uo_out = new_uo
        self.uio_out = new_uio_out
        self.uio_oe = new_uio_oe
        self._ui_in_sync = [ui_in & 0xFF, self._ui_in_sync[0]]
        self._uio_in_sync = [uio_in & 0xFF, self._uio_in_sync[0]]
        self._commit_pending_spi_ops()
        self.cycle_count += 1
        return self.uo_out

    def get_pins(self) -> int:
        """Return uo_out byte (compatible with verification_cocotb_verilator.md snippet)."""
        return self.uo_out

    def get_pin(self, name_or_idx: str | int, pullup_uio: int = 0xFF) -> int:
        """
        Read current physical pin logic state (0 or 1).
        For uio[7:0], returns uio_out when uio_oe==1, or pullup_uio when High-Z (uio_oe==0).
        """
        idx = PIN_NAMES[name_or_idx] if isinstance(name_or_idx, str) else int(name_or_idx)
        if 0 <= idx <= 7:
            if (self.uio_oe >> idx) & 1:
                return (self.uio_out >> idx) & 1
            return (pullup_uio >> idx) & 1
        if 8 <= idx <= 15:
            return (self.uo_out >> (idx - 8)) & 1
        return 0


# ---------------------------------------------------------------------------
# Jane Street Hardcaml-Style Terminal ASCII Waveform Generator
# ---------------------------------------------------------------------------

def render_ascii_waveform(
    signals: Dict[str, Sequence[int]],
    cycles: Optional[Sequence[int]] = None,
    step: int = 1,
    annotations: Optional[Dict[int, str]] = None,
) -> str:
    """
    Render compact, self-documenting terminal ASCII waveforms for expect-tests.

    Each sampled time point renders:
      - '¯' / '_' style crisp digital transitions:
        0 -> '_', 1 -> '~' (or '-' with edges '/' and '\\')
    When `step > 1`, subsamples every `step` cycles cleanly so multi-hundred-cycle
    protocol frames fit cleanly in terminal width.
    """
    if not signals:
        return ""
    length = len(next(iter(signals.values())))
    indices = list(range(0, length, step))
    if cycles is None:
        cyc_labels = indices
    else:
        cyc_labels = [cycles[i] for i in indices]

    # Build header rows
    width = len(indices)
    # Cycle index markers every 5 or 10 columns
    ruler = [" "] * width
    for col, cyc in enumerate(cyc_labels):
        if col % 8 == 0:
            s = str(cyc)
            for k, ch in enumerate(s):
                if col + k < width:
                    ruler[col + k] = ch

    lines = [
        "Cycle:    " + "".join(ruler),
        "CLK:      " + ("_.-." * ((width + 3) // 4))[:width],
    ]

    for name, trace in signals.items():
        chars: List[str] = []
        prev: Optional[int] = None
        for idx in indices:
            val = trace[idx]
            if val not in (0, 1):
                chars.append("X")
            elif prev is None:
                chars.append("~" if val == 1 else "_")
            elif prev == 0 and val == 1:
                chars.append("/")
            elif prev == 1 and val == 0:
                chars.append("\\")
            elif val == 1:
                chars.append("~")
            else:
                chars.append("_")
            prev = val
        lines.append(f"{name:<9} " + "".join(chars))

    if annotations:
        note_row = [" "] * width
        for col, idx in enumerate(indices):
            if idx in annotations:
                txt = annotations[idx]
                for k, ch in enumerate(txt):
                    if col + k < width:
                        note_row[col + k] = ch
        lines.append("Notes:    " + "".join(note_row).rstrip())

    return "\n".join(lines)
