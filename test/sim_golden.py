#!/usr/bin/env python3
"""
Bit-Exact, Cycle-Accurate Golden Reference Model for the U-PLSE Protocol Emulator ASIC (v3.1).

Models:
  - Dual synchronous 32-bit ISA v3.1 micro-engine cores (512x32 IHP SRAM IMEM +
    4-state `pe_fetch` 2-cycle registered-boundary fetch & 2-word Skid FIFO, 16-bit
    OSR/ISR/X/Y, 4-word TX/RX FIFOs w/ single-writer `PUSH chain=1` bridge, autopull/
    autopush, 16.8 fractional clock divider, 5-bit delay, 3-bit Dynamic OE Side-Set,
    hardware tags [31:24] (`parity`, `TRACE_MARK`, `FAULT_ARM`, `BRKPT` + `dbg_step`),
    and all 13 opcodes including `ALU`, `TIME`, `CDR_SYNC`, `INJ_CTRL`, `TRACE_TRIG`).
  - Dual Universal Physical-Layer Shaper Engines (U-PLSE) with S2 v3.1->v2.0
    compatibility shim (`pack_plse_cfg`, `pack_crc_ctrl`).
  - Registered 24-pin crossbar (`uio[7:0]`, `uo_out[7:0]`, `ui_in[7:0]`) with 2-FF
    external input CDC, internal loopback bypass, generic `XBAR_OD_MASK[7:0]`, and
    2-FF async-assert / sync-release reset (`rst_sync_n`).
  - Unified `0x00..0x3F` Host SPI slave (`CMD 00..11`, 4-byte `CMD 10` IMEM burst,
    32-bit `u_sram_trace` read stub w/ `0xDEAD_BEEF` active sentinel).
  - Jane Street Hardcaml-style terminal ASCII waveform renderer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Dict, List, Optional, Sequence, Tuple


PIN_NAMES: Dict[str, int] = {
    # Bidirectional uio[7:0] -> indices 0..7
    "PROTO_IO0": 0,
    "PROTO_IO1": 1,
    "PROTO_IO2": 2,
    "PROTO_IO3": 3,
    "PROTO_IO4": 4,
    "PROTO_IO5": 5,
    "PROTO_IO6": 6,
    "PROTO_IO7": 7,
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
    """Unified collision-free Host SPI Register Map (0x00..0x3F)."""

    SYS_CTRL = 0x00
    SYS_STATUS = 0x01
    IRQ_FLAGS = 0x02
    XBAR_CTRL = 0x03
    XBAR_OD_MASK = 0x04
    WIRE_MEM_CFG = 0x05
    XBAR_PIN_MAP = 0x05
    TRACE_CTRL = 0x06
    TRACE_STATUS = 0x07
    TRACE_TRIG_MASK = 0x08
    TRACE_TRIG_VAL = 0x09
    TRACE_RD_ADDR = 0x0A
    TRACE_DATA = 0x0B
    TRACE_RD_DATA = 0x0B
    C0_DBG_STATUS = 0x0C
    C1_DBG_STATUS = 0x0D
    CORE0_MEM_ADDR = 0x0E
    CORE1_MEM_ADDR = 0x0F

    CORE0_DIV_INT = 0x10
    CORE0_DIV_FRAC = 0x11
    CORE0_WRAP_TARGET = 0x12
    CORE0_WRAP_END = 0x13
    CORE0_SHIFT_CTRL = 0x14
    CORE0_PIN_BASE = 0x15
    CORE0_PIN_SIDE = 0x16
    CORE0_PIN_WIDTH = 0x17
    CORE0_PLSE_CFG = 0x18
    CORE0_PLSE_POLY = 0x19
    CORE0_PLSE_INIT = 0x1A
    CORE0_PLSE_CTRL = 0x1B
    CORE0_CRC_VAL = 0x1C
    CORE0_PLSE_FILT = 0x1D
    CORE0_PAT_MATCH = 0x1E
    CORE0_FSM_PORT = 0x1F
    CORE0_FAULT_CFG = 0x20
    CORE0_TX_FIFO = 0x21
    CORE0_RX_FIFO = 0x22

    CORE1_DIV_INT = 0x28
    CORE1_DIV_FRAC = 0x29
    CORE1_WRAP_TARGET = 0x2A
    CORE1_WRAP_END = 0x2B
    CORE1_SHIFT_CTRL = 0x2C
    CORE1_PIN_BASE = 0x2D
    CORE1_PIN_SIDE = 0x2E
    CORE1_PIN_WIDTH = 0x2F
    CORE1_PLSE_CFG = 0x30
    CORE1_PLSE_POLY = 0x31
    CORE1_PLSE_INIT = 0x32
    CORE1_PLSE_CTRL = 0x33
    CORE1_CRC_VAL = 0x34
    CORE1_PLSE_FILT = 0x35
    CORE1_PAT_MATCH = 0x36
    CORE1_FSM_PORT = 0x37
    CORE1_FAULT_CFG = 0x38
    CORE1_TX_FIFO = 0x39
    CORE1_RX_FIFO = 0x3A
    STREAM_LEN = 0x23
    ASSERT_CTRL = 0x24
    ASSERT_STATUS = 0x25
    ASSERT_SEL_CFG = 0x26
    ASSERT_THRESH = 0x27
    ASSERT_LOG = 0x3B
    ASSERT_IDX = 0x3C
    PRNG_SEED = 0x3D
    C0_PLSE_BIT_CLKS = 0x3E
    C1_PLSE_BIT_CLKS = 0x3F


REG_WIDTH_BYTES: Dict[int, int] = {
    RegAddr.SYS_STATUS: 2,
    RegAddr.WIRE_MEM_CFG: 2,
    RegAddr.TRACE_STATUS: 2,
    RegAddr.TRACE_TRIG_MASK: 2,
    RegAddr.TRACE_TRIG_VAL: 2,
    RegAddr.TRACE_RD_ADDR: 2,
    RegAddr.TRACE_DATA: 4,
    RegAddr.STREAM_LEN: 2,
    RegAddr.ASSERT_CTRL: 2,
    RegAddr.ASSERT_STATUS: 2,
    RegAddr.ASSERT_SEL_CFG: 4,
    RegAddr.ASSERT_THRESH: 4,
    RegAddr.ASSERT_LOG: 4,
    RegAddr.PRNG_SEED: 4,
    RegAddr.C0_DBG_STATUS: 2,
    RegAddr.C1_DBG_STATUS: 2,
    RegAddr.CORE0_MEM_ADDR: 2,
    RegAddr.CORE1_MEM_ADDR: 2,
    RegAddr.CORE0_DIV_INT: 2,
    RegAddr.CORE0_WRAP_TARGET: 2,
    RegAddr.CORE0_WRAP_END: 2,
    RegAddr.CORE0_SHIFT_CTRL: 2,
    RegAddr.CORE0_PIN_BASE: 2,
    RegAddr.CORE0_PIN_SIDE: 2,
    RegAddr.CORE0_PLSE_CFG: 2,
    RegAddr.CORE0_PLSE_POLY: 4,
    RegAddr.CORE0_PLSE_INIT: 4,
    RegAddr.CORE0_CRC_VAL: 4,
    RegAddr.CORE0_PAT_MATCH: 2,
    RegAddr.CORE0_FSM_PORT: 2,
    RegAddr.CORE0_FAULT_CFG: 2,
    RegAddr.CORE0_TX_FIFO: 2,
    RegAddr.CORE0_RX_FIFO: 2,
    RegAddr.CORE1_DIV_INT: 2,
    RegAddr.CORE1_WRAP_TARGET: 2,
    RegAddr.CORE1_WRAP_END: 2,
    RegAddr.CORE1_SHIFT_CTRL: 2,
    RegAddr.CORE1_PIN_BASE: 2,
    RegAddr.CORE1_PIN_SIDE: 2,
    RegAddr.CORE1_PLSE_CFG: 2,
    RegAddr.CORE1_PLSE_POLY: 4,
    RegAddr.CORE1_PLSE_INIT: 4,
    RegAddr.CORE1_CRC_VAL: 4,
    RegAddr.CORE1_PAT_MATCH: 2,
    RegAddr.CORE1_FSM_PORT: 2,
    RegAddr.CORE1_FAULT_CFG: 2,
    RegAddr.CORE1_TX_FIFO: 2,
    RegAddr.CORE1_RX_FIFO: 2,
    RegAddr.C0_PLSE_BIT_CLKS: 2,
    RegAddr.C1_PLSE_BIT_CLKS: 2,
}


def _default_tx_fsm_lut() -> List[int]:
    return [((0 << 4) | (0 << 2) | 0) if (i & 1) == 0 else ((1 << 4) | (1 << 2) | 0) for i in range(8)]


def _default_rx_fsm_lut() -> List[int]:
    out: List[int] = []
    for _s in range(4):
        out.extend([0b01000, 0b10000, 0b10000, 0b01100])
    return out


class LineMode(IntEnum):
    """Preset indices mapped onto loadable 4-state TX/RX FSM LUTs."""

    DIRECT = 0b000
    NRZI = 0b001
    NRZI_INV = 0b010
    MANCHESTER_IEEE = 0b011
    MANCHESTER_THOMAS = 0b100
    DIFF_MANCHESTER = 0b101
    RZ = 0b110


def pack_plse_cfg(
    mode: int = LineMode.DIRECT,
    stuff_n: int = 0,
    stuff_pol: int = 0,
    diff_out: bool = False,
    *,
    tx_fsm_en: Optional[bool] = None,
    rx_fsm_en: bool = False,
    half_bit_en: Optional[bool] = None,
    init_state: Optional[int] = None,
    cdr_edge_mode: int = 0,
    rx_init_st: int = 0,
) -> int:
    """Pack v3.5 PLSE_CFG (16b) fields cleanly."""
    if tx_fsm_en is None or half_bit_en is None or init_state is None:
        m = int(mode)
        if m == LineMode.DIRECT:
            d_tx, d_hb, d_st = False, False, 0
        elif m == LineMode.NRZI:
            d_tx, d_hb, d_st = True, False, 0
        elif m == LineMode.NRZI_INV:
            d_tx, d_hb, d_st = True, False, 1
        elif m == LineMode.RZ:
            d_tx, d_hb, d_st = True, True, 0
        elif m == LineMode.MANCHESTER_IEEE:
            d_tx, d_hb, d_st = True, True, 0
        elif m == LineMode.MANCHESTER_THOMAS:
            d_tx, d_hb, d_st = True, True, 0
        elif m == LineMode.DIFF_MANCHESTER:
            d_tx, d_hb, d_st = True, True, 0
        else:
            d_tx, d_hb, d_st = False, False, 0
        if tx_fsm_en is None:
            tx_fsm_en = d_tx
        if half_bit_en is None:
            half_bit_en = d_hb
        if init_state is None:
            init_state = d_st

    return (
        ((rx_init_st & 0x3) << 12)
        | ((cdr_edge_mode & 0x3) << 10)
        | ((init_state & 0x3) << 8)
        | ((1 if half_bit_en else 0) << 7)
        | ((1 if rx_fsm_en else 0) << 6)
        | ((1 if diff_out else 0) << 5)
        | ((stuff_pol & 1) << 4)
        | ((stuff_n & 0x7) << 1)
        | (1 if tx_fsm_en else 0)
    )


def pack_crc_ctrl(
    width: int = 16,
    en: bool = False,
    reflect: bool = False,
    reset: bool = False,
    direction: int = 0,
    xorout_inv: bool = False,
    rd_residue_sel: bool = False,
) -> int:
    """Pack v3.6 PLSE_CRC_CTRL (8b, mask 0xBC): [7]=dir,[6]=rst,[5]=refl,[4]=en,[3]=xorout_inv,[2]=rd_res."""
    _ = width  # v3.6 is width-agnostic (1-32b) via host alignment
    return (
        ((direction & 1) << 7)
        | ((1 if reset else 0) << 6)
        | ((1 if reflect else 0) << 5)
        | ((1 if en else 0) << 4)
        | ((1 if xorout_inv else 0) << 3)
        | ((1 if rd_residue_sel else 0) << 2)
    )


def host_align_crc(
    poly: int,
    init: int,
    width: int,
    reflect: bool = False,
    residue: int = 0,
) -> Tuple[int, int, int]:
    """Return host-aligned (poly32, init32, residue32) for the v3.6 width-agnostic 32-bit CRC."""
    mask = (1 << width) - 1
    if reflect:
        return (
            bitrev(poly & mask, width) & 0xFFFF_FFFF,
            bitrev(init & mask, width) & 0xFFFF_FFFF,
            residue & 0xFFFF_FFFF,
        )
    shift = 32 - width
    return (
        ((poly & mask) << shift) & 0xFFFF_FFFF,
        ((init & mask) << shift) & 0xFFFF_FFFF,
        ((residue & mask) << shift) & 0xFFFF_FFFF,
    )


def pack_wrap_target(
    wrap_target: int,
    jmp_pin: int = 0,
    ss_oe_en: bool = False,
    cdr_en: bool = False,
) -> int:
    return (
        ((1 if cdr_en else 0) << 15)
        | ((1 if ss_oe_en else 0) << 14)
        | ((jmp_pin & 0x1F) << 9)
        | (wrap_target & 0x1FF)
    )


def pack_wrap_end(wrap_end: int, cdr_phase_offs: int = 0) -> int:
    return ((cdr_phase_offs & 0x7F) << 9) | (wrap_end & 0x1FF)


def map_v31_to_v20_crc_ctrl(crc_ctrl: int) -> int:
    """Mirror `tt_um_sandeep271958_uplse.v` CRC width enum mapping."""
    w4 = {0: 5, 1: 8, 2: 15}.get(crc_ctrl & 0x7, 0)
    return (crc_ctrl & 0xF0) | w4


def bitrev(val: int, width: int) -> int:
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
            reg = (reg << 1) & mask
            if msb ^ (b & 1):
                reg ^= poly & mask
    return (reg ^ xor_out) & mask


# ---------------------------------------------------------------------------
# U-PLSE Model (Cycle-Exact with pe_plse.sv + S2 Compat Shim)
# ---------------------------------------------------------------------------

@dataclass
class PlseModel:
    """Universal Physical-Layer Shaper Engine (per core, v3.5 4-state TX/RX FSM LUTs)."""

    plse_cfg: int = 0
    tx_fsm_en: bool = False
    stuff_n: int = 0
    stuff_pol: int = 0
    diff_out: bool = False
    rx_fsm_en: bool = False
    half_bit_en: bool = False
    init_state: int = 0
    cdr_edge_mode: int = 0
    rx_init_st: int = 0
    bit_clks: int = 1

    tx_fsm_lut: List[int] = field(default_factory=_default_tx_fsm_lut)
    rx_fsm_lut: List[int] = field(default_factory=_default_rx_fsm_lut)

    crc_poly: int = 0x8005_0000
    crc_init: int = 0xFFFF_0000
    crc_residue: int = 0x0000_0000
    crc_ctrl_raw: int = 0x00
    crc_en: bool = False
    crc_en_prev: bool = False
    crc_mismatch_q: bool = False
    crc_reflect: bool = False
    crc_xorout_inv: bool = False
    crc_rd_residue_sel: bool = False
    crc_dir: int = 0
    rx_crc_inv: bool = False

    deglitch_en: bool = False
    filter_depth: int = 0
    pat_en: bool = False
    rx_pin_sel: int = 0
    pat_match: int = 0
    fault_cfg: int = 0

    fault_armed: bool = False
    tx_bit_idx: int = 0
    fault_flip_pending: bool = False
    skip_stuff_pending: bool = False
    raw_invert_q: bool = False

    tx_fsm_state: int = 0
    cur_sym_h2: int = 0
    stuff_cnt: int = 0
    last_bit: int = 0
    crc_reg: int = 0xFFFF_0000

    active_tx: bool = False
    force_raw: bool = False
    tx_p: int = 0
    tx_n: int = 0
    tx_oe: int = 1

    bit_phase_cnt: int = 0
    stuffed_pending: bool = False
    stuffed_bit_val: int = 0
    stuff_hold_active: bool = False
    plse_hold: bool = False

    rx_fsm_state: int = 0
    rx_phase_cnt: int = 0
    rx_h1: int = 0
    rx_mid: int = 0
    rx_h2: int = 0
    rx_line_err: bool = False

    prev_rx_wire: int = 0
    rx_cdr_armed: bool = False
    rx_stuff_cnt: int = 0
    rx_last_bit: int = 0
    rx_expect_stuff: bool = False
    rx_expect_val: int = 0
    rx_stuff_err: bool = False

    filt_hist: List[List[int]] = field(default_factory=lambda: [[0] * 5 for _ in range(24)])
    filt_out: List[int] = field(default_factory=lambda: [0] * 24)

    def reset(self, clear_luts: bool = False) -> None:
        if clear_luts:
            self.tx_fsm_lut = _default_tx_fsm_lut()
            self.rx_fsm_lut = _default_rx_fsm_lut()
        self.tx_fsm_state = self.init_state & 0x3
        self.cur_sym_h2 = 0
        self.stuff_cnt = 0
        self.last_bit = 0
        self.crc_en = False
        self.crc_en_prev = False
        self.crc_mismatch_q = False
        self.rx_crc_inv = False
        self.crc_reg = self.crc_init & 0xFFFF_FFFF
        if clear_luts:
            self.crc_residue = 0
        self.active_tx = False
        self.force_raw = False
        self.tx_p = 0
        self.tx_n = 1 if self.diff_out else 0
        self.tx_oe = 1
        self.bit_phase_cnt = 0
        self.stuffed_pending = False
        self.stuffed_bit_val = 0
        self.stuff_hold_active = False
        self.plse_hold = False
        self.rx_fsm_state = self.rx_init_st & 0x3
        self.rx_phase_cnt = 0
        self.rx_h1 = 0
        self.rx_mid = 0
        self.rx_h2 = 0
        self.rx_line_err = False
        self.prev_rx_wire = 0
        self.rx_cdr_armed = False
        self.rx_stuff_cnt = 0
        self.rx_last_bit = 0
        self.rx_expect_stuff = False
        self.rx_expect_val = 0
        self.rx_stuff_err = False
        self.fault_armed = bool((self.fault_cfg >> 7) & 1)
        self.tx_bit_idx = 0
        self.fault_flip_pending = False
        self.skip_stuff_pending = False
        self.raw_invert_q = False
        self.filt_hist = [[0] * 5 for _ in range(24)]
        self.filt_out = [0] * 24

    @property
    def crc_val_out(self) -> int:
        if self.crc_rd_residue_sel:
            return self.crc_residue & 0xFFFF_FFFF
        if self.crc_dir == 0 and self.crc_xorout_inv:
            return (~self.crc_reg) & 0xFFFF_FFFF
        return self.crc_reg & 0xFFFF_FFFF

    @property
    def crc_mismatch(self) -> bool:
        return bool(self.crc_mismatch_q)

    def reset_crc(self) -> None:
        self.crc_reg = self.crc_init & 0xFFFF_FFFF
        self.rx_crc_inv = False
        self.crc_mismatch_q = False

    def step_crc(self, bit: int) -> None:
        if not self.crc_en:
            return
        b = bit & 1
        if self.crc_reflect:
            lsb = self.crc_reg & 1
            self.crc_reg = (self.crc_reg >> 1) & 0xFFFF_FFFF
            if lsb ^ b:
                self.crc_reg = (self.crc_reg ^ self.crc_poly) & 0xFFFF_FFFF
        else:
            msb = (self.crc_reg >> 31) & 1
            self.crc_reg = (self.crc_reg << 1) & 0xFFFF_FFFF
            if msb ^ b:
                self.crc_reg = (self.crc_reg ^ self.crc_poly) & 0xFFFF_FFFF

    def write_fsm_port(self, addr: int, val: int) -> None:
        a = addr & 0x1F
        if a < 8:
            self.tx_fsm_lut[a] = val & 0x3F
        elif a < 24:
            self.rx_fsm_lut[a - 8] = val & 0x1F

    def read_fsm_port(self, addr: int) -> int:
        a = addr & 0x1F
        if a < 8:
            return self.tx_fsm_lut[a] & 0x3F
        if a < 24:
            return self.rx_fsm_lut[a - 8] & 0x1F
        return 0

    def set_plse_cfg(self, val: int) -> None:
        self.plse_cfg = val & 0xFFFF
        self.tx_fsm_en = bool(val & 0x1)
        self.stuff_n = (val >> 1) & 0x7
        self.stuff_pol = (val >> 4) & 0x1
        self.diff_out = bool((val >> 5) & 0x1)
        self.rx_fsm_en = bool((val >> 6) & 0x1)
        self.half_bit_en = bool((val >> 7) & 0x1)
        self.init_state = (val >> 8) & 0x3
        self.cdr_edge_mode = (val >> 10) & 0x3
        self.rx_init_st = (val >> 12) & 0x3
        self.tx_fsm_state = self.init_state
        self.cur_sym_h2 = 0
        self.stuff_cnt = 0
        self.last_bit = 0
        self.stuffed_pending = False
        self.stuff_hold_active = False
        self.rx_fsm_state = self.rx_init_st
        self.rx_phase_cnt = 0
        self.rx_h1 = 0
        self.rx_mid = 0
        self.rx_h2 = 0
        self.rx_line_err = False
        self.rx_stuff_cnt = 0
        self.rx_last_bit = 0
        self.rx_expect_stuff = False
        self.rx_expect_val = 0
        self.rx_stuff_err = False

    def set_line_ctrl(self, val: int) -> None:
        """Legacy helper converting v2.0 cfg_line_ctrl into 4-state LUT preset + PLSE_CFG."""
        mode = val & 0x7
        stuff_n = (val >> 3) & 0x7
        stuff_pol = (val >> 6) & 0x1
        diff_out = bool((val >> 7) & 0x1)
        self.set_plse_cfg(pack_plse_cfg(mode, stuff_n, stuff_pol, diff_out))

    def set_crc_ctrl(self, val: int) -> None:
        self.crc_ctrl_raw = val & 0xBC
        self.crc_rd_residue_sel = bool((val >> 2) & 1)
        self.crc_xorout_inv = bool((val >> 3) & 1)
        self.crc_en = bool((val >> 4) & 1)
        self.crc_reflect = bool((val >> 5) & 1)
        self.crc_dir = (val >> 7) & 1
        self.rx_crc_inv = False
        if (val >> 6) & 1:
            self.reset_crc()
        elif self.crc_dir == 0:
            self.crc_mismatch_q = False

    def get_filt_ctrl(self) -> int:
        return (
            ((self.rx_pin_sel & 0xF) << 4)
            | ((1 if self.pat_en else 0) << 3)
            | ((self.filter_depth & 0x3) << 1)
            | (1 if self.deglitch_en else 0)
        )

    def set_filt_ctrl(self, val: int) -> None:
        self.deglitch_en = bool(val & 1)
        self.filter_depth = (val >> 1) & 0x3
        self.pat_en = bool((val >> 3) & 1)
        self.rx_pin_sel = (val >> 4) & 0xF

    def set_fault_cfg(self, val: int) -> None:
        self.fault_cfg = val & 0xFFE0
        self.fault_armed = bool((self.fault_cfg >> 7) & 1)
        self.tx_bit_idx = 0
        self.fault_flip_pending = False
        self.skip_stuff_pending = False
        self.raw_invert_q = False

    def apply_inj_ctrl(self, cmd: int) -> None:
        if cmd == 0b000:
            self.fault_armed = False
            self.tx_bit_idx = 0
            self.fault_flip_pending = False
            self.skip_stuff_pending = False
        elif cmd == 0b001:
            self.fault_armed = True
            self.tx_bit_idx = 0
        elif cmd == 0b011:
            self.fault_flip_pending = True

    def eval_tx_fault(self, act_fault: bool) -> Tuple[bool, bool, bool]:
        fault_mode = (self.fault_cfg >> 5) & 0x3
        fault_bit_idx = (self.fault_cfg >> 8) & 0xFF
        idx_hit = self.fault_armed and (self.tx_bit_idx == fault_bit_idx)
        mode_trig = (fault_mode != 0) and (idx_hit or act_fault)
        do_invert = self.fault_flip_pending or (mode_trig and fault_mode == 1)
        do_corrupt = mode_trig and fault_mode == 3
        skip_arm_now = mode_trig and fault_mode == 2
        if idx_hit:
            self.fault_armed = False
        if self.fault_flip_pending:
            self.fault_flip_pending = False
        if skip_arm_now:
            self.skip_stuff_pending = True
        self.tx_bit_idx = 255 if self.tx_bit_idx == 255 else (self.tx_bit_idx + 1)
        return do_invert, do_corrupt, skip_arm_now

    def compute_pat_status(self, filt_in: int) -> bool:
        if not self.pat_en:
            return False
        mask = self.pat_match & 0xFF
        if mask == 0:
            return False
        val = (self.pat_match >> 8) & 0xFF
        return ((filt_in & 0xFF) & mask) == (val & mask)

    def _decode_tx_sym(self, sym: int) -> Tuple[int, int, int]:
        if sym == 0:
            return 0, (1 if self.diff_out else 0), 1
        if sym == 1:
            return 1, 0, 1
        if sym == 2:
            return 0, 0, 0
        return 0, 0, 1

    def is_shaping_active(self) -> bool:
        return self.tx_fsm_en or self.stuff_n > 0 or self.diff_out

    def eval_hold(self, core_en: bool) -> bool:
        eff_bc = max(1, self.bit_clks)
        bit_end_thresh = eff_bc - 1
        bit_at_end = self.active_tx and (self.bit_phase_cnt >= bit_end_thresh)
        stuff_launch = core_en and bit_at_end and self.stuffed_pending
        stuff_done = core_en and bit_at_end and self.stuff_hold_active and (not self.stuffed_pending)
        return core_en and (stuff_launch or (self.stuff_hold_active and (not stuff_done)))

    def get_rx_wire(self, filt_in: int, peer_tx_in: int) -> int:
        sel = self.rx_pin_sel & 0xF
        if sel < 8:
            return (filt_in >> sel) & 1
        if sel <= 12:
            return (filt_in >> (11 + sel)) & 1
        if sel == 13:
            return peer_tx_in & 1
        return 0

    def _rx_idle_thresh(self) -> int:
        eff_bc = max(1, self.bit_clks)
        return min(0xFFFF, eff_bc + (eff_bc >> 2))

    def eval_cdr_resync(self, core_en: bool, cdr_en: bool, rx_wire_filt: int) -> bool:
        if not (core_en and cdr_en and self.rx_cdr_armed):
            return False
        w = rx_wire_filt & 1
        if self.cdr_edge_mode == 1:
            edge_raw = (self.prev_rx_wire == 0) and (w == 1)
        elif self.cdr_edge_mode == 2:
            edge_raw = (self.prev_rx_wire == 1) and (w == 0)
        else:
            edge_raw = self.prev_rx_wire != w
        if not self.half_bit_en:
            return edge_raw
        eff_bc = max(1, self.bit_clks)
        q1_pt = eff_bc >> 2
        q3_pt = (eff_bc >> 1) + q1_pt
        idle_th = self._rx_idle_thresh()
        in_mid_win = q1_pt < self.rx_phase_cnt <= q3_pt
        is_idle = self.rx_phase_cnt >= idle_th
        if self.cdr_edge_mode == 3:
            return edge_raw and ((not in_mid_win) or is_idle)
        return edge_raw and (in_mid_win or is_idle)

    def eval_rx_lut(self, rx_wire_filt: int, cdr_en: bool = False) -> int:
        eff_bc = max(1, self.bit_clks)
        q1_pt = eff_bc >> 2
        mid_pt = eff_bc >> 1
        q3_pt = mid_pt + q1_pt
        eh1 = rx_wire_filt if self.rx_phase_cnt == q1_pt else self.rx_h1
        if cdr_en and not self.half_bit_en:
            emid = rx_wire_filt
        else:
            emid = rx_wire_filt if self.rx_phase_cnt == mid_pt else self.rx_mid
        eh2 = rx_wire_filt if self.rx_phase_cnt == q3_pt else self.rx_h2
        idx = ((self.rx_fsm_state & 0x3) << 2) | (
            ((eh2 & 1) << 1) | (eh1 & 1) if self.half_bit_en else ((emid & 1) << 1) | (emid & 1)
        )
        return self.rx_fsm_lut[idx] & 0x1F

    def force_direct_pins(self, p_val: int, n_val: Optional[int] = None) -> None:
        self.force_raw = True
        self.active_tx = False
        self.stuff_cnt = 0
        self.stuffed_pending = False
        self.stuff_hold_active = False
        self.tx_oe = 1
        self.tx_fsm_state = self.init_state & 0x3
        if self.diff_out and n_val is not None and p_val == 0 and n_val == 0:
            self.tx_p = 0
            self.tx_n = 0
        else:
            self.tx_p = p_val & 1
            self.tx_n = (n_val & 1) if n_val is not None else ((p_val ^ 1) if self.diff_out else 0)

    def accept_tx_bit(
        self,
        raw_bit: int,
        is_stuffed: bool = False,
        *,
        do_invert: bool = False,
        do_corrupt: bool = False,
        skip_arm_now: bool = False,
    ) -> None:
        b = raw_bit & 1
        self.force_raw = False
        self.active_tx = True
        self.bit_phase_cnt = 0

        if not is_stuffed and self.crc_dir == 0:
            self.step_crc(b)
            if do_corrupt:
                flip_bit = 0x0000_0001 if self.crc_reflect else 0x8000_0000
                self.crc_reg = (self.crc_reg ^ flip_bit) & 0xFFFF_FFFF

        fsm_bit = b if is_stuffed else (b ^ (1 if do_invert else 0))

        if self.tx_fsm_en:
            entry = self.tx_fsm_lut[((self.tx_fsm_state & 0x3) << 1) | fsm_bit] & 0x3F
            self.tx_fsm_state = entry & 0x3
            h1_sym = (entry >> 2) & 0x3
            self.cur_sym_h2 = (entry >> 4) & 0x3
        else:
            h1_sym = 1 if fsm_bit else 0
            self.cur_sym_h2 = h1_sym

        self.tx_p, self.tx_n, self.tx_oe = self._decode_tx_sym(h1_sym)

        if not is_stuffed and self.stuff_n > 0:
            skip_eff = self.skip_stuff_pending or skip_arm_now
            if self.stuff_pol == 0:
                if b == 1:
                    self.stuff_cnt += 1
                    if self.stuff_cnt >= self.stuff_n:
                        if skip_eff:
                            self.stuffed_pending = False
                            self.stuff_cnt = 0
                            self.skip_stuff_pending = False
                        else:
                            self.stuffed_pending = True
                            self.stuffed_bit_val = 0
                            self.stuff_cnt = 0
                else:
                    self.stuff_cnt = 0
            else:
                if self.stuff_cnt == 0 or b != self.last_bit:
                    self.stuff_cnt = 1
                    self.last_bit = b
                else:
                    self.stuff_cnt += 1
                    if self.stuff_cnt >= self.stuff_n:
                        if skip_eff:
                            self.stuffed_pending = False
                            self.stuff_cnt = 0
                            self.skip_stuff_pending = False
                        else:
                            self.stuffed_pending = True
                            self.stuffed_bit_val = b ^ 1
                            self.last_bit = b ^ 1
                            self.stuff_cnt = 1

    def begin_sys_cycle(self, core_en: bool, rx_wire_filt: int) -> None:
        """Advance sub-bit TX/RX phase counters and launch/retire stuffed bits for this clock."""
        if not core_en:
            return
        eff_bc = max(1, self.bit_clks)
        bit_end_thresh = eff_bc - 1
        half_pt = eff_bc >> 1
        bit_at_end = self.active_tx and (self.bit_phase_cnt >= bit_end_thresh)
        stuff_launch = bit_at_end and self.stuffed_pending
        stuff_done = bit_at_end and self.stuff_hold_active and (not self.stuffed_pending)

        if self.active_tx:
            cur_phase = self.bit_phase_cnt
            self.bit_phase_cnt = (cur_phase + 1) if cur_phase < bit_end_thresh else cur_phase
            if self.half_bit_en and eff_bc >= 2 and cur_phase == (half_pt - 1):
                self.tx_p, self.tx_n, self.tx_oe = self._decode_tx_sym(self.cur_sym_h2)

        if stuff_launch:
            self.stuffed_pending = False
            self.stuff_hold_active = True
            self.accept_tx_bit(self.stuffed_bit_val, is_stuffed=True)
        elif stuff_done:
            self.stuff_hold_active = False

        if self.rx_fsm_en:
            q1_pt = eff_bc >> 2
            mid_pt = eff_bc >> 1
            q3_pt = mid_pt + q1_pt
            if self.rx_phase_cnt == q1_pt:
                self.rx_h1 = rx_wire_filt & 1
            if self.rx_phase_cnt == mid_pt:
                self.rx_mid = rx_wire_filt & 1
            if self.rx_phase_cnt == q3_pt:
                self.rx_h2 = rx_wire_filt & 1
            # Phase advance or reset happens after rx_sample_en check in end_rx_cycle()

    def end_rx_cycle(
        self,
        core_en: bool,
        rx_sample_en: bool,
        rx_entry: int,
        rx_wire_filt: int = 0,
        cdr_resync: bool = False,
        cdr_en: bool = False,
        rx_destuff_en: bool = False,
        rx_pre_bit: int = 0,
        rx_pre_valid: bool = True,
        rx_valid_eff: bool = True,
        inline_rx_rst: bool = False,
        crc_rst_this_cycle: bool = False,
        pre_crc_en: Optional[bool] = None,
    ) -> None:
        if not core_en:
            self.rx_cdr_armed = False
            if self.crc_dir == 0 or crc_rst_this_cycle:
                self.crc_mismatch_q = False
            else:
                was_en = self.crc_en_prev if pre_crc_en is None else pre_crc_en
                if was_en and not self.crc_en:
                    if (self.crc_reg & 0xFFFF_FFFF) != (self.crc_residue & 0xFFFF_FFFF):
                        self.crc_mismatch_q = True
            self.crc_en_prev = self.crc_en
            return
        self.prev_rx_wire = rx_wire_filt & 1
        self.rx_cdr_armed = True

        eff_bc = max(1, self.bit_clks)
        mid_pt = eff_bc >> 1
        idle_th = self._rx_idle_thresh()

        if self.rx_fsm_en or cdr_en:
            if cdr_resync:
                if self.half_bit_en and self.cdr_edge_mode != 3:
                    self.rx_phase_cnt = min(idle_th, mid_pt + 1)
                else:
                    self.rx_phase_cnt = min(idle_th, 1)
            elif rx_sample_en:
                self.rx_phase_cnt = 0
            elif self.rx_phase_cnt < idle_th:
                self.rx_phase_cnt += 1

        if inline_rx_rst:
            self.rx_fsm_state = self.rx_init_st & 0x3
            self.rx_phase_cnt = 0
            self.rx_h1 = 0
            self.rx_mid = 0
            self.rx_h2 = 0
            self.rx_line_err = False
            self.rx_stuff_cnt = 0
            self.rx_last_bit = 0
            self.rx_expect_stuff = False
            self.rx_expect_val = 0
            self.rx_stuff_err = False
        elif rx_sample_en:
            if self.rx_fsm_en:
                self.rx_fsm_state = rx_entry & 0x3
                if (rx_entry >> 4) & 1:
                    self.rx_line_err = True

            destuff_active = rx_destuff_en and (self.stuff_n > 0)
            if destuff_active and rx_pre_valid:
                b = rx_pre_bit & 1
                if self.rx_expect_stuff:
                    if b != self.rx_expect_val:
                        self.rx_stuff_err = True
                    self.rx_expect_stuff = False
                    if self.stuff_pol == 0:
                        self.rx_stuff_cnt = 0
                    else:
                        self.rx_stuff_cnt = 1
                        self.rx_last_bit = b
                else:
                    if self.stuff_pol == 0:
                        if b:
                            if (self.rx_stuff_cnt + 1) >= self.stuff_n:
                                self.rx_expect_stuff = True
                                self.rx_expect_val = 0
                                self.rx_stuff_cnt = 0
                            else:
                                self.rx_stuff_cnt += 1
                        else:
                            self.rx_stuff_cnt = 0
                    else:
                        if (self.rx_stuff_cnt == 0) or (b != self.rx_last_bit):
                            self.rx_stuff_cnt = 1
                            self.rx_last_bit = b
                        elif (self.rx_stuff_cnt + 1) >= self.stuff_n:
                            self.rx_expect_stuff = True
                            self.rx_expect_val = b ^ 1
                            self.rx_stuff_cnt = 0
                        else:
                            self.rx_stuff_cnt += 1

            if rx_valid_eff and self.crc_en and self.crc_dir == 1:
                self.step_crc((rx_pre_bit ^ (1 if self.rx_crc_inv else 0)) & 1)

        if self.crc_dir == 0 or crc_rst_this_cycle:
            self.crc_mismatch_q = False
        else:
            was_en = self.crc_en_prev if pre_crc_en is None else pre_crc_en
            if was_en and not self.crc_en:
                if (self.crc_reg & 0xFFFF_FFFF) != (self.crc_residue & 0xFFFF_FFFF):
                    self.crc_mismatch_q = True
        self.crc_en_prev = self.crc_en

    def filter_inputs(self, raw_bus: int) -> int:
        if not self.deglitch_en:
            return raw_bus & 0xFFFFFF
        depth = self.filter_depth + 2
        out_bus = raw_bus & 0x07FF00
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
# 4-State 2-Cycle SRAM Fetch + 2-Word Skid FIFO (`pe_fetch.sv`)
# ---------------------------------------------------------------------------

class FetchState(IntEnum):
    IDLE = 0
    REFILL1 = 1
    REFILL2 = 2
    RUN = 3


@dataclass
class FetchModel:
    """Bit-exact 1:1 model of `src/pe_fetch.sv` against 512x32 1-cycle synchronous SRAM."""

    imem: List[int] = field(default_factory=lambda: [0] * 512)
    fetch_state: int = FetchState.IDLE
    ir_q: int = 0
    ir_pc_q: int = 0
    ir_valid_q: bool = False

    skid0_q: int = 0
    skid1_q: int = 0
    skid_pc0_q: int = 0
    skid_pc1_q: int = 0
    skid_occ_q: int = 0

    sram_addr_q: int = 0
    sram_men_q: bool = False
    sram_ren_q: bool = False
    sram_wen_q: bool = False
    sram_wdata_q: int = 0
    sram_dout_q: int = 0

    sram_rd_s1_q: bool = False
    sram_rd_s1_pc_q: int = 0
    prefetch_pc_q: int = 0
    refill_target_q: int = 0
    resume_pc_q: int = 0

    def reset_state(self, clear_imem: bool = False) -> None:
        if clear_imem:
            self.imem = [0] * 512
        self.fetch_state = FetchState.IDLE
        self.ir_q = 0
        self.ir_pc_q = 0
        self.ir_valid_q = False
        self.skid0_q = 0
        self.skid1_q = 0
        self.skid_pc0_q = 0
        self.skid_pc1_q = 0
        self.skid_occ_q = 0
        self.sram_addr_q = 0
        self.sram_men_q = False
        self.sram_ren_q = False
        self.sram_wen_q = False
        self.sram_wdata_q = 0
        self.sram_dout_q = 0
        self.sram_rd_s1_q = False
        self.sram_rd_s1_pc_q = 0
        self.prefetch_pc_q = 0
        self.refill_target_q = 0
        self.resume_pc_q = 0

    @property
    def ir_valid(self) -> bool:
        return self.ir_valid_q and (self.fetch_state == FetchState.RUN)

    @property
    def ir_brkpt(self) -> bool:
        return bool((self.ir_q >> 24) & 1)

    @property
    def ir_fault_arm(self) -> bool:
        return bool((self.ir_q >> 25) & 1)

    @property
    def ir_trace_mark(self) -> bool:
        return bool((self.ir_q >> 26) & 1)

    @property
    def ir_parity_err(self) -> bool:
        return self.ir_valid and (((self.ir_q & 0xFFFF_FFFF).bit_count() % 2) == 0)

    @staticmethod
    def _seq_next_pc(pc: int, wt: int, we: int) -> int:
        return wt if pc == we else ((pc + 1) & 0x1FF)

    def step(
        self,
        *,
        core_en: bool,
        sw_rst_eff: bool,
        wrap_target: int,
        wrap_end: int,
        imem_wr_en: bool,
        imem_wr_addr: int,
        imem_wr_data: int,
        retire_seq: bool,
        branch_taken: bool,
        branch_target: int,
    ) -> None:
        wt = wrap_target & 0x1FF
        we = wrap_end & 0x1FF

        # 1. Snapshot SRAM synchronous access (occurs at posedge clk before FFs update)
        cur_dout = self.sram_dout_q
        next_dout = self.sram_dout_q
        if self.sram_men_q:
            addr = self.sram_addr_q & 0x1FF
            if self.sram_wen_q:
                self.imem[addr] = self.sram_wdata_q & 0xFFFF_FFFF
                if self.sram_ren_q:
                    next_dout = self.imem[addr]
            elif self.sram_ren_q:
                next_dout = self.imem[addr]
        self.sram_dout_q = next_dout

        if sw_rst_eff:
            self.reset_state(clear_imem=False)
            self.sram_dout_q = next_dout
            return

        if self.fetch_state == FetchState.IDLE:
            self.ir_valid_q = False
            self.skid_occ_q = 0
            self.sram_rd_s1_q = False
            if core_en:
                self.sram_addr_q = self.resume_pc_q
                self.sram_men_q = True
                self.sram_ren_q = True
                self.sram_wen_q = False
                self.refill_target_q = self.resume_pc_q
                self.prefetch_pc_q = self._seq_next_pc(self.resume_pc_q, wt, we)
                self.fetch_state = FetchState.REFILL1
            elif imem_wr_en:
                self.sram_addr_q = imem_wr_addr & 0x1FF
                self.sram_wdata_q = imem_wr_data & 0xFFFF_FFFF
                self.sram_men_q = True
                self.sram_wen_q = True
                self.sram_ren_q = False
            else:
                self.sram_men_q = False
                self.sram_ren_q = False
                self.sram_wen_q = False

        elif self.fetch_state == FetchState.REFILL1:
            if not core_en:
                self.fetch_state = FetchState.IDLE
                self.resume_pc_q = self.refill_target_q
                self.ir_valid_q = False
                self.skid_occ_q = 0
                self.sram_men_q = False
                self.sram_ren_q = False
                self.sram_wen_q = False
                self.sram_rd_s1_q = False
            else:
                self.sram_rd_s1_q = True
                self.sram_rd_s1_pc_q = self.sram_addr_q
                self.sram_addr_q = self.prefetch_pc_q
                self.sram_men_q = True
                self.sram_ren_q = True
                self.sram_wen_q = False
                self.prefetch_pc_q = self._seq_next_pc(self.prefetch_pc_q, wt, we)
                self.fetch_state = FetchState.REFILL2

        elif self.fetch_state == FetchState.REFILL2:
            if not core_en:
                self.fetch_state = FetchState.IDLE
                self.resume_pc_q = self.refill_target_q
                self.ir_valid_q = False
                self.skid_occ_q = 0
                self.sram_men_q = False
                self.sram_ren_q = False
                self.sram_wen_q = False
                self.sram_rd_s1_q = False
            else:
                self.ir_q = cur_dout
                self.ir_pc_q = self.sram_rd_s1_pc_q
                self.ir_valid_q = True
                self.skid_occ_q = 0
                self.sram_rd_s1_q = True
                self.sram_rd_s1_pc_q = self.sram_addr_q
                self.sram_addr_q = self.prefetch_pc_q
                self.sram_men_q = True
                self.sram_ren_q = True
                self.sram_wen_q = False
                self.prefetch_pc_q = self._seq_next_pc(self.prefetch_pc_q, wt, we)
                self.fetch_state = FetchState.RUN

        else:  # FETCH_RUN
            if not core_en:
                self.fetch_state = FetchState.IDLE
                self.resume_pc_q = self.ir_pc_q
                self.ir_valid_q = False
                self.skid_occ_q = 0
                self.sram_men_q = False
                self.sram_ren_q = False
                self.sram_wen_q = False
                self.sram_rd_s1_q = False
            elif branch_taken:
                bt = branch_target & 0x1FF
                self.ir_valid_q = False
                self.skid_occ_q = 0
                self.sram_rd_s1_q = False
                self.sram_addr_q = bt
                self.sram_men_q = True
                self.sram_ren_q = True
                self.sram_wen_q = False
                self.refill_target_q = bt
                self.prefetch_pc_q = self._seq_next_pc(bt, wt, we)
                self.fetch_state = FetchState.REFILL1
            else:
                credits_after = (
                    self.skid_occ_q
                    + (1 if self.sram_ren_q else 0)
                    + (1 if self.sram_rd_s1_q else 0)
                    - (1 if retire_seq else 0)
                )
                old_rd_s1 = self.sram_rd_s1_q
                old_rd_s1_pc = self.sram_rd_s1_pc_q

                self.sram_rd_s1_q = self.sram_ren_q
                self.sram_rd_s1_pc_q = self.sram_addr_q

                if credits_after < 2:
                    self.sram_addr_q = self.prefetch_pc_q
                    self.sram_men_q = True
                    self.sram_ren_q = True
                    self.sram_wen_q = False
                    self.prefetch_pc_q = self._seq_next_pc(self.prefetch_pc_q, wt, we)
                else:
                    self.sram_men_q = False
                    self.sram_ren_q = False
                    self.sram_wen_q = False

                if not retire_seq and old_rd_s1:
                    if self.skid_occ_q == 0:
                        self.skid0_q = cur_dout
                        self.skid_pc0_q = old_rd_s1_pc
                        self.skid_occ_q = 1
                    elif self.skid_occ_q == 1:
                        self.skid1_q = cur_dout
                        self.skid_pc1_q = old_rd_s1_pc
                        self.skid_occ_q = 2
                elif retire_seq and not old_rd_s1:
                    if self.skid_occ_q != 0:
                        self.ir_q = self.skid0_q
                        self.ir_pc_q = self.skid_pc0_q
                        self.skid0_q = self.skid1_q
                        self.skid_pc0_q = self.skid_pc1_q
                        self.skid_occ_q -= 1
                elif retire_seq and old_rd_s1:
                    if self.skid_occ_q == 0:
                        self.ir_q = cur_dout
                        self.ir_pc_q = old_rd_s1_pc
                    elif self.skid_occ_q == 1:
                        self.ir_q = self.skid0_q
                        self.ir_pc_q = self.skid_pc0_q
                        self.skid0_q = cur_dout
                        self.skid_pc0_q = old_rd_s1_pc
                    else:
                        self.ir_q = self.skid0_q
                        self.ir_pc_q = self.skid_pc0_q
                        self.skid0_q = self.skid1_q
                        self.skid_pc0_q = self.skid_pc1_q
                        self.skid_occ_q = 1


# ---------------------------------------------------------------------------
# Micro-Engine Core v3.1 Model
# ---------------------------------------------------------------------------

@dataclass
class CoreEdgeActions:
    """Combinational outputs emitted by a core on the current rising clock edge."""

    irq_set: int = 0
    irq_clr: int = 0
    chain_push: bool = False
    chain_wdata: int = 0
    xbar_od_lsb_wr: bool = False
    xbar_od_lsb_val: int = 0
    trace_trig_valid: bool = False
    trace_trig_cmd: int = 0
    trace_mark_pulse: bool = False
    prng_step: bool = False


@dataclass
class CoreModel:
    """Single 32-bit ISA v3.1 Micro-Engine Core + 512x32 SRAM Fetch."""

    core_id: int
    fetch: FetchModel = field(default_factory=FetchModel)
    plse: PlseModel = field(default_factory=PlseModel)

    # Configuration registers
    div_int: int = 1
    div_frac: int = 0
    wrap_target_reg: int = 0
    wrap_end_reg: int = 0x001F
    shift_ctrl_reg: int = 0x1210
    pin_base_reg: int = 0x014A
    pin_side_reg: int = 0x03FF
    pin_width_reg: int = 0x11

    # Architectural state
    delay_cnt: int = 0
    x: int = 0
    y: int = 0
    ts_anchor: int = 0
    isr: int = 0
    isr_count: int = 0
    osr: int = 0
    osr_count: int = 16
    tx_fifo: List[int] = field(default_factory=list)
    rx_fifo: List[int] = field(default_factory=list)

    # Divider state
    div_cnt: int = 0
    frac_accum: int = 0
    last_eff_div: int = 1

    # Execution & tag state
    exec_pending: bool = False
    exec_instr: int = 0
    irq_wait_armed: bool = False
    wait_edge_armed: bool = False
    prev_wait_val: int = 0
    brkpt_hit: bool = False
    brkpt_step_armed: bool = False
    sram_parity_err: bool = False
    rx_ovf: bool = False
    stalled: bool = False

    # Pin driver state (24-bit)
    pin_out_mask: int = 0
    pin_out_val: int = 0
    pin_oe_mask: int = 0
    pin_oe_val: int = 0

    def __post_init__(self) -> None:
        if self.core_id == 1 and self.pin_base_reg == 0x014A:
            self.pin_base_reg = 0x1D8C

    @property
    def imem(self) -> List[int]:
        return self.fetch.imem

    @imem.setter
    def imem(self, val: List[int]) -> None:
        self.fetch.imem = val

    @property
    def pc(self) -> int:
        return self.fetch.ir_pc_q

    @property
    def wrap_target(self) -> int:
        return self.wrap_target_reg & 0x1FF

    @wrap_target.setter
    def wrap_target(self, val: int) -> None:
        self.wrap_target_reg = (self.wrap_target_reg & ~0x1FF) | (val & 0x1FF)

    @property
    def wrap_end(self) -> int:
        return self.wrap_end_reg & 0x1FF

    @wrap_end.setter
    def wrap_end(self, val: int) -> None:
        self.wrap_end_reg = (self.wrap_end_reg & ~0x1FF) | (val & 0x1FF)

    @property
    def jmp_pin(self) -> int:
        return (self.wrap_target_reg >> 9) & 0x1F

    @property
    def ss_oe_en(self) -> bool:
        return bool((self.wrap_target_reg >> 14) & 1)

    @property
    def cdr_en(self) -> bool:
        return bool((self.wrap_target_reg >> 15) & 1)

    @property
    def cdr_phase_offs(self) -> int:
        raw7 = (self.wrap_end_reg >> 9) & 0x7F
        return raw7 - 128 if (raw7 & 0x40) else raw7

    @property
    def pull_thresh(self) -> int:
        return self.shift_ctrl_reg & 0x1F

    @property
    def push_thresh(self) -> int:
        return (self.shift_ctrl_reg >> 5) & 0x1F

    @property
    def autopull(self) -> bool:
        return bool((self.shift_ctrl_reg >> 10) & 1)

    @property
    def autopush(self) -> bool:
        return bool((self.shift_ctrl_reg >> 11) & 1)

    @property
    def out_shiftdir(self) -> int:
        return (self.shift_ctrl_reg >> 12) & 1

    @property
    def in_shiftdir(self) -> int:
        return (self.shift_ctrl_reg >> 13) & 1

    @property
    def sideset_en(self) -> bool:
        return bool((self.shift_ctrl_reg >> 14) & 1)

    @property
    def rx_destuff_en(self) -> bool:
        return bool((self.shift_ctrl_reg >> 15) & 1)

    @property
    def out_base(self) -> int:
        return self.pin_base_reg & 0x1F

    @out_base.setter
    def out_base(self, val: int) -> None:
        self.pin_base_reg = (self.pin_base_reg & ~0x1F) | (val & 0x1F)

    @property
    def set_base(self) -> int:
        return (self.pin_base_reg >> 5) & 0x1F

    @set_base.setter
    def set_base(self, val: int) -> None:
        self.pin_base_reg = (self.pin_base_reg & ~(0x1F << 5)) | ((val & 0x1F) << 5)

    @property
    def in_base(self) -> int:
        return (self.pin_base_reg >> 10) & 0x1F

    @in_base.setter
    def in_base(self, val: int) -> None:
        self.pin_base_reg = (self.pin_base_reg & ~(0x1F << 10)) | ((val & 0x1F) << 10)

    @property
    def ss_pin_a(self) -> int:
        return self.pin_side_reg & 0x1F

    @property
    def ss_pin_b(self) -> int:
        return (self.pin_side_reg >> 5) & 0x1F

    @property
    def ss_oe_pin(self) -> int:
        return (self.pin_side_reg >> 10) & 0x1F

    @property
    def out_count(self) -> int:
        c = self.pin_width_reg & 0xF
        return c if c >= 1 else 1

    @property
    def set_count(self) -> int:
        c = (self.pin_width_reg >> 4) & 0xF
        return c if c >= 1 else 1

    def _eff_pull_thresh(self) -> int:
        return 16 if (self.pull_thresh == 0 or self.pull_thresh > 16) else self.pull_thresh

    def _eff_push_thresh(self) -> int:
        return 16 if (self.push_thresh == 0 or self.push_thresh > 16) else self.push_thresh

    def _cdr_reload_m1(self) -> int:
        d = max(1, self.div_int)
        raw = (d >> 1) + self.cdr_phase_offs
        clamped = max(1, min(d, raw))
        return max(0, clamped - 1)

    def fetch_stall_now(self, enabled: bool) -> bool:
        need_ir_now = (self.delay_cnt == 0) and (not self.exec_pending)
        return enabled and (self.div_cnt == 0) and need_ir_now and (not self.fetch.ir_valid)

    def reset(self, clear_imem: bool = False, clear_fifos: bool = True, clear_luts: bool = False) -> None:
        self.fetch.reset_state(clear_imem=clear_imem)
        self.delay_cnt = 0
        self.x = 0
        self.y = 0
        self.ts_anchor = 0
        self.isr = 0
        self.isr_count = 0
        self.osr = 0
        self.osr_count = self._eff_pull_thresh()
        if clear_fifos:
            self.tx_fifo.clear()
            self.rx_fifo.clear()
        self.div_cnt = 0
        self.frac_accum = 0
        self.last_eff_div = 1
        self.exec_pending = False
        self.exec_instr = 0
        self.irq_wait_armed = False
        self.wait_edge_armed = False
        self.prev_wait_val = 0
        self.brkpt_hit = False
        self.brkpt_step_armed = False
        self.sram_parity_err = False
        self.rx_ovf = False
        self.stalled = False
        self.pin_out_mask = 0
        self.pin_out_val = 0
        self.pin_oe_mask = 0
        self.pin_oe_val = 0
        self.plse.reset(clear_luts=clear_luts)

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

    def _read_status(self, filt_in: int) -> int:
        return (
            ((1 if self.rx_ovf else 0) << 7)
            | ((1 if self.sram_parity_err else 0) << 6)
            | ((1 if self.brkpt_hit else 0) << 5)
            | ((1 if self.plse.compute_pat_status(filt_in) else 0) << 4)
            | ((1 if len(self.rx_fifo) >= 4 else 0) << 3)
            | ((1 if len(self.rx_fifo) == 0 else 0) << 2)
            | ((1 if len(self.tx_fifo) >= 4 else 0) << 1)
            | (1 if len(self.tx_fifo) == 0 else 0)
        )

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
        if self.ss_oe_en and self.ss_oe_pin < 24:
            self._set_oe_bit(self.ss_oe_pin, side & 1)

    def step(
        self,
        *,
        enabled: bool,
        sw_rst_eff: bool,
        raw_inputs: int,
        ext_trig_sync: int,
        irq_flags: int,
        timestamp: int,
        dbg_step: bool,
        cfg_chain_out_en: bool,
        peer_tx_full: bool,
        imem_wr_en: bool,
        imem_wr_addr: int,
        imem_wr_data: int,
        host_tx_push: bool,
        host_tx_data: int,
        chain_rx_push: bool,
        chain_rx_data: int,
        host_rx_pop: bool,
        peer_tx_in: int = 0,
        prng_lo_in: int = 0x1337,
    ) -> CoreEdgeActions:
        """Advance 1 system clock cycle matching `pe_fetch.sv` + `pe_core.sv` + `pe_plse.sv`."""
        actions = CoreEdgeActions()

        if sw_rst_eff:
            self.reset(clear_imem=False, clear_fifos=True, clear_luts=False)
            return actions

        # Pre-edge state reads
        pre_crc_en_now = self.plse.crc_en
        crc_rst_inline_now = False
        filt_in = self.plse.filter_inputs(raw_inputs)
        rx_wire_filt = self.plse.get_rx_wire(filt_in, peer_tx_in)
        rx_lut_entry = self.plse.eval_rx_lut(rx_wire_filt, self.cdr_en)
        rx_in_base_bit = (filt_in >> self.in_base) & 1 if self.in_base < 24 else 0
        rx_pre_bit = ((rx_lut_entry >> 2) & 1) if self.plse.rx_fsm_en else rx_in_base_bit
        rx_pre_valid = bool((rx_lut_entry >> 3) & 1) if self.plse.rx_fsm_en else True
        destuff_active = self.rx_destuff_en and (self.plse.stuff_n > 0)
        rx_bit_now = rx_pre_bit
        rx_valid_now = 0 if (destuff_active and self.plse.rx_expect_stuff) else (1 if rx_pre_valid else 0)
        plse_rx_en = self.plse.rx_fsm_en or self.rx_destuff_en
        cdr_resync_pulse = self.plse.eval_cdr_resync(enabled, self.cdr_en, rx_wire_filt)

        eff_div_int = max(1, self.div_int)
        need_ir_now = (self.delay_cnt == 0) and (not self.exec_pending)
        fetch_stall = enabled and (self.div_cnt == 0) and need_ir_now and (not self.fetch.ir_valid)
        raw_core_clk_en = enabled and (self.div_cnt == 0) and ((not need_ir_now) or self.fetch.ir_valid)

        div_accum_sum = self.frac_accum + (self.div_frac & 0xFF)
        cur_eff_div = eff_div_int + ((div_accum_sum >> 8) & 1)

        # Evaluate pure-FF / cfg_bit_clks hold & advance sub-bit TX/RX phase state
        plse_hold_now = self.plse.eval_hold(enabled)
        self.plse.plse_hold = plse_hold_now
        self.plse.begin_sys_cycle(enabled, rx_wire_filt)

        # Execute core combinational evaluation
        retire_seq = False
        branch_taken = False
        branch_target = 0
        cdr_sync_reload_now = False
        rx_sample_en = False
        inline_rx_rst = False
        tx_pop = False
        rx_push = False
        rx_wdata = 0

        if raw_core_clk_en:
            pull_th = self._eff_pull_thresh()
            push_th = self._eff_push_thresh()
            active_instr = (self.exec_instr & 0xFFFFFF) if self.exec_pending else (self.fetch.ir_q & 0xFFFFFF)
            act_brkpt = (not self.exec_pending) and self.fetch.ir_brkpt
            act_fault = (not self.exec_pending) and self.fetch.ir_fault_arm
            act_parity = (not self.exec_pending) and self.fetch.ir_parity_err

            side = (active_instr >> 21) & 0x7
            delay = (active_instr >> 16) & 0x1F
            op = (active_instr >> 12) & 0xF
            opnd = active_instr & 0xFFF

            next_brkpt_hit = False
            next_brkpt_step_armed = self.brkpt_step_armed

            if plse_hold_now:
                self.stalled = True
            elif self.delay_cnt > 0:
                self.delay_cnt -= 1
                self.stalled = False
            elif act_parity:
                self.sram_parity_err = True
                self.stalled = True
            elif act_brkpt and not self.brkpt_step_armed:
                next_brkpt_hit = True
                self.stalled = True
            else:
                self.stalled = False
                self._apply_sideset(side)
                was_exec_pending = self.exec_pending
                self.exec_pending = False

                if op == 0b0000:  # JMP
                    cond = (opnd >> 9) & 0x7
                    addr = opnd & 0x1FF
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
                        branch_taken = True
                        branch_target = addr

                elif op == 0b0001:  # WAIT
                    pol = (opnd >> 11) & 1
                    src = (opnd >> 8) & 0x7
                    edge = (opnd >> 7) & 1
                    idx = opnd & 0x1F
                    if src == 0:
                        wb = (filt_in >> idx) & 1 if idx < 24 else 0
                    elif src == 1:
                        p = self.in_base + idx
                        wb = (filt_in >> p) & 1 if p < 24 else 0
                    elif src == 2:
                        wb = (irq_flags >> (idx & 0x7)) & 1
                    elif src == 3:
                        wb = ext_trig_sync & 1
                    elif src == 4:
                        wb = 1 if self.plse.compute_pat_status(filt_in) else 0
                    else:
                        wb = 0

                    if edge:
                        if not self.wait_edge_armed:
                            self.wait_edge_armed = True
                            self.prev_wait_val = wb
                            self.stalled = True
                        else:
                            hit = (self.prev_wait_val == 0 and wb == 1) if pol else (self.prev_wait_val == 1 and wb == 0)
                            if hit:
                                self.wait_edge_armed = False
                            else:
                                self.prev_wait_val = wb
                                self.stalled = True
                    else:
                        if wb != pol:
                            self.stalled = True

                elif op == 0b0010:  # IN
                    src = (opnd >> 9) & 0x7
                    raw_cnt = opnd & 0x1F
                    c = 16 if (raw_cnt == 0 or raw_cnt > 16) else raw_cnt
                    mask = (1 << c) - 1
                    use_rx_plse = plse_rx_en and (src == 0) and (c == 1)
                    if use_rx_plse:
                        sv = rx_bit_now
                    elif src == 0:
                        sv = self._read_pin_range(filt_in, self.in_base, 16)
                    elif src == 1:
                        sv = self.x
                    elif src == 2:
                        sv = self.y
                    elif src == 3:
                        sv = 0
                    elif src == 4:
                        sv = self.isr
                    elif src == 5:
                        sv = self.osr
                    elif src == 6:
                        sv = self._read_status(filt_in)
                    else:
                        sv = self.plse.crc_val_out & 0xFFFF

                    if use_rx_plse and not rx_valid_now:
                        rx_sample_en = True
                    else:
                        if self.in_shiftdir == 1:
                            new_isr = ((self.isr >> c) | ((sv & mask) << (16 - c))) & 0xFFFF
                        else:
                            new_isr = ((self.isr << c) | (sv & mask)) & 0xFFFF
                        new_cnt = min(16, self.isr_count + c)
                        if self.autopush and new_cnt >= push_th:
                            if len(self.rx_fifo) < 4:
                                rx_push = True
                                rx_wdata = new_isr
                                self.isr = 0
                                self.isr_count = 0
                                if (src == 0) and (c == 1):
                                    rx_sample_en = True
                            else:
                                self.stalled = True
                        else:
                            self.isr = new_isr
                            self.isr_count = new_cnt
                            if (src == 0) and (c == 1):
                                rx_sample_en = True

                elif op == 0b0011:  # OUT
                    dst = (opnd >> 9) & 0x7
                    raw_cnt = opnd & 0x1F
                    c = 16 if (raw_cnt == 0 or raw_cnt > 16) else raw_cnt
                    mask = (1 << c) - 1

                    did_pre_pull = False
                    if self.autopull and self.osr_count >= pull_th:
                        if self.tx_fifo:
                            self.osr = self.tx_fifo[0]
                            self.osr_count = 0
                            tx_pop = True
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

                        if dst == 0:  # PINS
                            self._write_pin_range(self.out_base, self.out_count, val)
                            do_inv, do_corrupt, skip_arm_now = self.plse.eval_tx_fault(act_fault)
                            if self.plse.is_shaping_active():
                                self.plse.raw_invert_q = False
                                self.plse.accept_tx_bit(
                                    val & 1,
                                    is_stuffed=False,
                                    do_invert=do_inv,
                                    do_corrupt=do_corrupt,
                                    skip_arm_now=skip_arm_now,
                                )
                            else:
                                self.plse.raw_invert_q = do_inv
                                if self.plse.crc_en and self.plse.crc_dir == 0:
                                    self.plse.step_crc(val & 1)
                                if do_corrupt and self.plse.crc_dir == 0:
                                    flip_bit = 0x0000_0001 if self.plse.crc_reflect else 0x8000_0000
                                    self.plse.crc_reg = (self.plse.crc_reg ^ flip_bit) & 0xFFFF_FFFF
                        elif dst == 1:
                            self.x = val
                        elif dst == 2:
                            self.y = val
                        elif dst == 4:
                            self._write_oe_range(self.out_base, self.out_count, val)
                        elif dst == 5:
                            branch_taken = True
                            branch_target = val & 0x1FF
                        elif dst == 6:
                            self.isr = val
                            self.isr_count = c
                        elif dst == 7:
                            self.exec_pending = True
                            self.exec_instr = val & 0xFFFF

                        if not did_pre_pull and self.autopull and self.osr_count >= pull_th and self.tx_fifo:
                            self.osr = self.tx_fifo[0]
                            self.osr_count = 0
                            tx_pop = True

                elif op == 0b0100:  # PUSH / PULL
                    direction = (opnd >> 11) & 1
                    cond_bit = (opnd >> 10) & 1
                    blk = (opnd >> 9) & 1
                    chain = (opnd >> 8) & 1
                    if direction == 0:  # PUSH
                        if cond_bit and self.isr_count < push_th:
                            pass
                        elif chain and cfg_chain_out_en:
                            if not peer_tx_full:
                                actions.chain_push = True
                                actions.chain_wdata = self.isr
                                self.isr = 0
                                self.isr_count = 0
                            elif not blk:
                                self.isr = 0
                                self.isr_count = 0
                                self.rx_ovf = True
                            else:
                                self.stalled = True
                        elif len(self.rx_fifo) < 4:
                            rx_push = True
                            rx_wdata = self.isr
                            self.isr = 0
                            self.isr_count = 0
                        elif not blk:
                            self.isr = 0
                            self.isr_count = 0
                            self.rx_ovf = True
                        else:
                            self.stalled = True
                    else:  # PULL
                        if cond_bit and self.osr_count < pull_th:
                            pass
                        elif self.tx_fifo:
                            self.osr = self.tx_fifo[0]
                            self.osr_count = 0
                            tx_pop = True
                        elif not blk:
                            self.osr = self.x
                            self.osr_count = 0
                        else:
                            self.stalled = True

                elif op == 0b0101:  # MOV
                    dst = (opnd >> 9) & 0x7
                    mop = (opnd >> 7) & 0x3
                    src = opnd & 0xF
                    sv = 0
                    if src == 0:
                        sv = self._read_pin_range(filt_in, self.in_base, 16)
                    elif src == 1:
                        sv = self.x
                    elif src == 2:
                        sv = self.y
                    elif src == 4:
                        sv = self._read_status(filt_in)
                    elif src == 5:
                        sv = self.isr
                    elif src == 6:
                        sv = self.osr
                    elif src == 7:
                        sv = self.plse.crc_val_out & 0xFFFF
                    elif src == 8:
                        sv = (self.plse.crc_val_out >> 16) & 0xFFFF
                    elif src == 9:
                        sv = timestamp & 0xFFFF
                    elif src == 10:
                        sv = prng_lo_in & 0xFFFF
                        actions.prng_step = True

                    if mop == 1:
                        sv = (~sv) & 0xFFFF
                    elif mop == 2:
                        sv = bitrev(sv, 16)
                    elif mop == 3:
                        sv = ((sv & 0xFF) << 8) | ((sv >> 8) & 0xFF)

                    if not (dst == 2 and mop == 0 and src == 2):
                        if dst == 0:
                            self._write_pin_range(self.out_base, self.out_count, sv)
                            self.plse.raw_invert_q = False
                            if self.plse.is_shaping_active():
                                n_bit = (sv >> 1) & 1 if self.out_count > 1 else None
                                self.plse.force_direct_pins(sv & 1, n_bit)
                        elif dst == 1:
                            self.x = sv
                        elif dst == 2:
                            self.y = sv
                        elif dst == 3:
                            self.exec_pending = True
                            self.exec_instr = sv & 0xFFFF
                        elif dst == 4:
                            branch_taken = True
                            branch_target = sv & 0x1FF
                        elif dst == 5:
                            self.isr = sv
                            self.isr_count = 0
                        elif dst == 6:
                            self.osr = sv
                            self.osr_count = 0

                elif op == 0b0110:  # SET
                    dst = (opnd >> 9) & 0x7
                    data = opnd & 0x1F
                    if dst == 0:
                        self._write_pin_range(self.set_base, self.set_count, data)
                        self.plse.raw_invert_q = False
                        if self.plse.is_shaping_active():
                            n_bit = (data >> 1) & 1 if self.set_count > 1 else None
                            self.plse.force_direct_pins(data & 1, n_bit)
                    elif dst == 1:
                        self.x = data
                    elif dst == 2:
                        self.y = data
                    elif dst == 4:
                        self._write_oe_range(self.set_base, self.set_count, data)
                    elif dst == 6:
                        actions.xbar_od_lsb_wr = True
                        actions.xbar_od_lsb_val = data
                    elif dst == 7:
                        if data & 0x1:
                            self.plse.reset_crc()
                            crc_rst_inline_now = True
                        self.plse.crc_en = bool((data >> 1) & 1)
                        self.plse.rx_crc_inv = bool((data >> 4) & 1)
                        if data & 0x4:
                            self.plse.raw_invert_q = False
                            self.plse.force_direct_pins(0, 0)
                        if data & 0x8:
                            inline_rx_rst = True

                elif op == 0b0111:  # IRQ
                    wait_bit = (opnd >> 11) & 1
                    clr_bit = (opnd >> 10) & 1
                    fidx = opnd & 0x7
                    if clr_bit:
                        actions.irq_clr |= 1 << fidx
                        self.irq_wait_armed = False
                    elif wait_bit:
                        if not self.irq_wait_armed:
                            actions.irq_set |= 1 << fidx
                            self.irq_wait_armed = True
                            self.stalled = True
                        elif (irq_flags >> fidx) & 1:
                            self.stalled = True
                        else:
                            self.irq_wait_armed = False
                    else:
                        actions.irq_set |= 1 << fidx

                elif op == 0b1000:  # ALU
                    alu_op = (opnd >> 9) & 0x7
                    alu_dst = (opnd >> 6) & 0x7
                    sa_code = (opnd >> 3) & 0x7
                    sb_code = opnd & 0x7
                    sa_map = [
                        self.x, self.y, self.osr, self.isr, 0,
                        self.plse.crc_val_out & 0xFFFF, self._read_status(filt_in), timestamp & 0xFFFF,
                    ]
                    sb_map = [self.x, self.y, self.osr, self.isr, 1, 2, 4, 8]
                    aa, bb = sa_map[sa_code], sb_map[sb_code]
                    if alu_op == 0:
                        res = (aa + bb) & 0xFFFF
                    elif alu_op == 1:
                        res = (aa - bb) & 0xFFFF
                    elif alu_op == 2:
                        res = aa & bb
                    elif alu_op == 3:
                        res = aa | bb
                    elif alu_op == 4:
                        res = aa ^ bb
                    elif alu_op == 5:
                        res = (aa << 1) & 0xFFFF
                    elif alu_op == 6:
                        res = (aa >> 1) & 0xFFFF
                    else:
                        res = 1 if aa == bb else 0

                    if alu_dst == 0:
                        self.x = res
                    elif alu_dst == 1:
                        self.y = res
                    elif alu_dst == 2:
                        self.osr = res
                        self.osr_count = 0
                    elif alu_dst == 3:
                        self.isr = res
                        self.isr_count = 0

                elif op == 0b1001:  # TIME
                    mode = (opnd >> 10) & 0x3
                    imm10 = opnd & 0x3FF
                    delta = (timestamp - self.ts_anchor) & 0xFFFF
                    if mode == 0:
                        self.ts_anchor = timestamp & 0xFFFF
                    elif mode == 1:
                        if delta < self.x:
                            self.stalled = True
                    elif mode == 2:
                        if delta < imm10:
                            self.stalled = True
                    else:
                        self.ts_anchor = (self.ts_anchor + imm10) & 0xFFFF

                elif op == 0b1010:  # CDR_SYNC
                    pol = (opnd >> 11) & 1
                    any_edge = (opnd >> 10) & 1
                    pin_i = opnd & 0x1F
                    pv = (filt_in >> pin_i) & 1 if pin_i < 24 else 0
                    if not self.wait_edge_armed:
                        self.wait_edge_armed = True
                        self.prev_wait_val = pv
                        self.stalled = True
                    else:
                        hit = (
                            (self.prev_wait_val != pv)
                            if any_edge
                            else ((self.prev_wait_val == 0 and pv == 1) if pol else (self.prev_wait_val == 1 and pv == 0))
                        )
                        if hit:
                            self.wait_edge_armed = False
                            cdr_sync_reload_now = True
                        else:
                            self.prev_wait_val = pv
                            self.stalled = True

                elif op == 0b1011:  # INJ_CTRL
                    cmd = (opnd >> 9) & 0x7
                    self.plse.apply_inj_ctrl(cmd)

                elif op == 0b1100:  # TRACE_TRIG
                    actions.trace_trig_valid = True
                    actions.trace_trig_cmd = (opnd >> 10) & 0x3

                # Delay, breakpoint, and fetch-retirement update
                if self.stalled:
                    self.delay_cnt = 0
                else:
                    self.delay_cnt = delay
                    if act_brkpt:
                        next_brkpt_step_armed = False
                    if (not was_exec_pending) and self.fetch.ir_trace_mark:
                        actions.trace_mark_pulse = True
                    if (not branch_taken) and (not was_exec_pending):
                        retire_seq = True

            if dbg_step:
                self.brkpt_step_armed = True
                self.brkpt_hit = False
            else:
                self.brkpt_hit = next_brkpt_hit
                self.brkpt_step_armed = next_brkpt_step_armed
        elif dbg_step:
            self.brkpt_step_armed = True
            self.brkpt_hit = False

        # Divider update (`always_ff @(posedge clk)`)
        if enabled:
            if (self.cdr_en and cdr_resync_pulse) or (raw_core_clk_en and cdr_sync_reload_now):
                self.div_cnt = self._cdr_reload_m1()
                self.last_eff_div = cur_eff_div
            elif fetch_stall:
                self.div_cnt = 0
            elif self.div_cnt == 0:
                self.frac_accum = div_accum_sum & 0xFF
                self.last_eff_div = cur_eff_div
                self.div_cnt = cur_eff_div - 1
            else:
                self.div_cnt -= 1

        # FIFO read/write updates (`pe_fifo` single-writer semantics)
        if tx_pop and self.tx_fifo:
            self.tx_fifo.pop(0)
        tx_wr_en = host_tx_push or chain_rx_push
        if tx_wr_en and len(self.tx_fifo) < 4:
            self.tx_fifo.append((chain_rx_data if chain_rx_push else host_tx_data) & 0xFFFF)

        if host_rx_pop and self.rx_fifo:
            self.rx_fifo.pop(0)
        if rx_push and len(self.rx_fifo) < 4:
            self.rx_fifo.append(rx_wdata & 0xFFFF)

        # Finalize RX phase/state advance, CDR, destuffer & RX CRC
        self.plse.end_rx_cycle(
            enabled,
            rx_sample_en,
            rx_lut_entry,
            rx_wire_filt=rx_wire_filt,
            cdr_resync=cdr_resync_pulse,
            cdr_en=self.cdr_en,
            rx_destuff_en=self.rx_destuff_en,
            rx_pre_bit=rx_pre_bit,
            rx_pre_valid=rx_pre_valid,
            rx_valid_eff=bool(rx_valid_now),
            inline_rx_rst=inline_rx_rst,
            crc_rst_this_cycle=crc_rst_inline_now,
            pre_crc_en=pre_crc_en_now,
        )

        # Fetch / SRAM update
        self.fetch.step(
            core_en=enabled,
            sw_rst_eff=False,
            wrap_target=self.wrap_target,
            wrap_end=self.wrap_end,
            imem_wr_en=imem_wr_en,
            imem_wr_addr=imem_wr_addr,
            imem_wr_data=imem_wr_data,
            retire_seq=retire_seq,
            branch_taken=branch_taken,
            branch_target=branch_target,
        )

        return actions

    def get_effective_outputs(self) -> Tuple[int, int, int]:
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
                    if self.plse.tx_oe:
                        oe_val |= 1 << p
                    else:
                        oe_val &= ~(1 << p)
            if self.plse.diff_out and (p + 1) < 24:
                out_mask |= 1 << (p + 1)
                if self.plse.tx_n:
                    out_val |= 1 << (p + 1)
                else:
                    out_val &= ~(1 << (p + 1))
                if (p + 1) < 8:
                    if self.plse.tx_oe:
                        oe_val |= 1 << (p + 1)
                    else:
                        oe_val &= ~(1 << (p + 1))
        elif self.plse.raw_invert_q:
            p = self.out_base
            if 0 <= p < 24:
                out_val ^= 1 << p

        return out_mask, out_val, oe_val

    def get_effective_reg_oe(self) -> int:
        base_oe = (self.pin_oe_val & (self.pin_oe_mask | self.pin_out_mask)) & 0xFF
        if self.plse.is_shaping_active() and (self.plse.active_tx or self.plse.force_raw):
            p = self.out_base
            ovr = 0
            if 0 <= p < 8:
                ovr |= 1 << p
            if self.plse.diff_out and 0 <= (p + 1) < 8:
                ovr |= 1 << (p + 1)
            return (base_oe | ovr) if self.plse.tx_oe else (base_oe & ~ovr)
        return base_oe


# ---------------------------------------------------------------------------
# Full System Golden Model (Dual Core v3.1 + 3x SRAM + Crossbar + Host SPI)
# ---------------------------------------------------------------------------

class ProtocolEmulatorGolden:
    """Cycle-accurate golden reference model matching `tt_um_sandeep271958_uplse` v3.1."""

    def __init__(self, clock_mhz: float = 60.0):
        self.clock_mhz = clock_mhz
        self.cores = [CoreModel(core_id=0), CoreModel(core_id=1)]
        self.core_en = [False, False]
        self.chain_01 = False
        self.chain_10 = False
        self.irq_flags = 0
        self.timestamp = 0

        self.xbar_ctrl = 0
        self.xbar_od_mask = 0

        # Tri-Modal 2 KB Wire Memory Controller (`pe_trace` + 512 x 32 SRAM)
        self.wire_mem_cfg = 0
        self.stream_len = 0
        self.prng_val = 0xACE1_1337
        self.assert_ctrl = 0
        self.assert_idx = 0x3C
        self._assert_sel_cfg = [0, 0]
        self._assert_thresh = [0, 0]
        self._assert_armed = [False, False]
        self._assert_cnt = [0, 0]
        self._assert_prev_valid = [False, False]
        self._assert_prev_a = [0, 0]
        self._assert_prev_b = [0, 0]
        self._assert_miter_pipe = [0, 0]
        self._assert_sticky = 0
        self._assert_viol_cnt = 0
        self._assert_log_locked = False
        self._assert_log = 0
        self._assert_halt_cores_q = False
        self._assert_arm_fault_q = False
        self._prev_uio_oe_q = 0
        self._prev_uio_out_q = 0
        self._df_cnt_q = [0] * 8
        self._ext_drive_fight_q = False
        self._int_mask_overlap_q = False
        self.trace_ctrl = 0
        self.trace_trig_mask = 0xFFFF
        self.trace_trig_val = 0x0000
        self.trace_rd_addr = 0
        self.trace_sram: List[int] = [0] * 512
        self._trace_hw_clear_go_pulse = False
        self._trace_ctrl_wr_pulse = False
        self._trace_clr_pulse = False
        self._trace_rd_addr_wr_pulse = False
        self._trace_rd_pop_q = False
        self._trace_reset_state(clear_sram=False)

        # Core RAM pointers
        self.core_mem_addr = [0, 0]

        # Pad outputs
        self.uo_out = 0
        self.uio_out = 0
        self.uio_oe = 0
        self.cycle_count = 0

        # 2-FF reset & external input synchronizers
        self._rst_sync_pipe = [1, 1]
        self._ui_in_sync = [0, 0]
        self._uio_in_sync = [0, 0]

        # Host SPI slave registers + 2-FF CDC
        self._spi_cs_n_sync = [1, 1]
        self._spi_sclk_sync = [0, 0]
        self._spi_mosi_sync = [0, 0]
        self._spi_prev_cs_n = 1
        self._spi_prev_sclk = 0
        self._spi_bit_cnt = 0
        self._spi_header_done = False
        self._spi_byte_idx = 0
        self._spi_trace_need_pop = False
        self._spi_mosi_shift = 0
        self._spi_miso_shift = 0
        self._spi_cmd = 0
        self._spi_addr = 0
        self._spi_word_buf = 0
        self._spi_miso_bit = 0

    def reset(self, keep_sync_pipe: bool = False) -> None:
        self.cores = [CoreModel(core_id=0), CoreModel(core_id=1)]
        self.core_en = [False, False]
        self.chain_01 = False
        self.chain_10 = False
        self.irq_flags = 0
        self.timestamp = 0
        self.xbar_ctrl = 0
        self.xbar_od_mask = 0
        self.wire_mem_cfg = 0
        self.stream_len = 0
        self.prng_val = 0xACE1_1337
        self.assert_ctrl = 0
        self.assert_idx = 0x3C
        self._assert_sel_cfg = [0, 0]
        self._assert_thresh = [0, 0]
        self._assert_armed = [False, False]
        self._assert_cnt = [0, 0]
        self._assert_prev_valid = [False, False]
        self._assert_prev_a = [0, 0]
        self._assert_prev_b = [0, 0]
        self._assert_miter_pipe = [0, 0]
        self._assert_sticky = 0
        self._assert_viol_cnt = 0
        self._assert_log_locked = False
        self._assert_log = 0
        self._assert_halt_cores_q = False
        self._assert_arm_fault_q = False
        self._prev_uio_oe_q = 0
        self._prev_uio_out_q = 0
        self._df_cnt_q = [0] * 8
        self._ext_drive_fight_q = False
        self._int_mask_overlap_q = False
        self.trace_ctrl = 0
        self.trace_trig_mask = 0xFFFF
        self.trace_trig_val = 0x0000
        self.trace_rd_addr = 0
        self._trace_hw_clear_go_pulse = False
        self._trace_ctrl_wr_pulse = False
        self._trace_clr_pulse = False
        self._trace_rd_addr_wr_pulse = False
        self._trace_rd_pop_q = False
        self._trace_reset_state(clear_sram=False)
        self.core_mem_addr = [0, 0]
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
        self._spi_header_done = False
        self._spi_byte_idx = 0
        self._spi_trace_need_pop = False
        self._spi_mosi_shift = 0
        self._spi_miso_shift = 0
        self._spi_cmd = 0
        self._spi_addr = 0
        self._spi_word_buf = 0
        self._spi_miso_bit = 0

    def load_program(
        self,
        words: Sequence[int],
        core_id: int = 0,
        origin: int = 0,
        wrap_target: int = 0,
        wrap_end: int = 511,
    ) -> None:
        core = self.cores[core_id]
        for offset, w in enumerate(words):
            addr = origin + offset
            if 0 <= addr < 512:
                core.fetch.imem[addr] = w & 0xFFFF_FFFF
        core.wrap_target = wrap_target
        core.wrap_end = wrap_end
        core.fetch.reset_state(clear_imem=False)

    def load_assembled(self, prog, core_id: int = 0) -> None:
        core = self.cores[core_id]
        for addr, w in prog.addr_map.items():
            if 0 <= addr < 512:
                core.fetch.imem[addr] = w & 0xFFFF_FFFF
        core.wrap_target = prog.wrap_target
        core.wrap_end = prog.wrap_end
        core.fetch.reset_state(clear_imem=False)

    def load_linecode_preset(self, core_id: int, preset_name: str, *, set_cfg: bool = False) -> None:
        """Compile a `tools/linecode_verify.py` preset and load TX[0..7] + RX[8..23] LUTs."""
        import sys
        from pathlib import Path

        tools_dir = str(Path(__file__).resolve().parent.parent / "tools")
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        from linecode_verify import PRESETS, verify_line_code

        spec = PRESETS[preset_name]
        rep = verify_line_code(spec, use_z3=False)
        for idx, word in enumerate(rep.tx_packed):
            self.cores[core_id].plse.write_fsm_port(idx, word)
        if rep.rx_packed is not None:
            for idx, word in enumerate(rep.rx_packed):
                self.cores[core_id].plse.write_fsm_port(8 + idx, word)
        if set_cfg:
            self.cores[core_id].plse.set_plse_cfg(
                pack_plse_cfg(
                    tx_fsm_en=True,
                    stuff_n=spec.default_stuff_n,
                    stuff_pol=spec.default_stuff_pol,
                    diff_out=spec.diff_out,
                    half_bit_en=spec.half_bit_en,
                    init_state=spec.init_state,
                    rx_init_st=spec.init_state,
                )
            )

    def _trace_reset_state(self, clear_sram: bool = False) -> None:
        if clear_sram:
            self.trace_sram = [0] * 512
        self._trace_wr_ptr_q = 0
        self._trace_full_q = False
        self._trace_wrapped_q = False
        self._trace_armed_q = False
        self._trace_triggered_q = False
        self._trace_hw_clear_busy_q = False
        self._trace_clear_cnt_q = 0
        self._trace_prev_mode_q = 0
        self._trace_host_prefetch_pending_q = False
        self._trace_rd_dst_host_q = False
        self._trace_rd_dst_host_s1_q = False
        self._trace_rd_buf_q = 0
        self._trace_sram_addr_q = 0
        self._trace_sram_men_q = False
        self._trace_sram_ren_q = False
        self._trace_sram_wen_q = False
        self._trace_sram_din_q = 0
        self._trace_sram_dout_q = 0
        self._trace_prev_bus_q = 0
        self._trace_delta_cnt_q = 0
        self._trace_seen_baseline_q = False
        self._trace_post_rem_q = 0
        self._trace_skid_buf_q = [0, 0]
        self._trace_skid_occ_q = 0
        self._trace_pref_addr_q = 0
        self._trace_pref_done_q = False
        self._trace_rd_dst_skid_q = False
        self._trace_rd_dst_skid_s1_q = False
        self._trace_rpl_drv_en_q = False
        self._trace_rpl_oe_q = 0
        self._trace_rpl_val_q = 0
        self._trace_rpl_active_q = False
        self._trace_rpl_hold_cnt_q = 0
        self._trace_rpl_idx_q = 0
        self._trace_rpl_last_done_q = False
        self._trace_stx_word_q = 0
        self._trace_stx_valid_q = False
        self._trace_stx_hi_half_q = False
        self._trace_stx_word_idx_q = 0
        self._trace_srx_hi_half_q = False
        self._trace_srx_lo_q = 0
        self._trace_srx_word_idx_q = 0

    def _step_pe_trace(
        self,
        *,
        comb: dict,
        pre_trace_bus: int,
        pre_trace_busy: bool,
        act0: CoreEdgeActions,
        act1: CoreEdgeActions,
        stream_tx_ack: bool,
        stream_rx_ack: bool,
        srx_rdata: int,
        ext_freeze_la: bool = False,
        prng_val: int = 0,
    ) -> bool:
        """Advance Tri-Modal `pe_trace` + `u_sram_trace` 1 clock cycle (1:1 with `src/pe_trace.sv`)."""
        # 1. Pre-edge `sram_dout` vs post-edge SRAM array update (`posedge clk` updates `sram_dout` AFTER reads!)
        pre_sram_dout = self._trace_sram_dout_q
        if self._trace_sram_men_q:
            addr_idx = self._trace_sram_addr_q & 0x1FF
            if self._trace_sram_wen_q:
                self.trace_sram[addr_idx] = self._trace_sram_din_q & 0xFFFF_FFFF
            if self._trace_sram_ren_q:
                next_sram_dout = self.trace_sram[addr_idx] & 0xFFFF_FFFF
            else:
                next_sram_dout = pre_sram_dout
        else:
            next_sram_dout = pre_sram_dout
        self._trace_sram_dout_q = next_sram_dout

        # Snapshot pre-edge FF state to preserve exact Verilog non-blocking (<=) semantics
        pre_wr_ptr = self._trace_wr_ptr_q
        pre_full = self._trace_full_q
        pre_armed = self._trace_armed_q
        pre_triggered = self._trace_triggered_q
        pre_hw_clr_busy = self._trace_hw_clear_busy_q
        pre_clear_cnt = self._trace_clear_cnt_q
        pre_prev_mode = self._trace_prev_mode_q

        pre_host_prefetch_pending = self._trace_host_prefetch_pending_q
        pre_rd_dst_host = self._trace_rd_dst_host_q
        pre_rd_dst_host_s1 = self._trace_rd_dst_host_s1_q

        pre_prev_bus = self._trace_prev_bus_q
        pre_delta_cnt = self._trace_delta_cnt_q
        pre_seen_baseline = self._trace_seen_baseline_q
        pre_post_rem = self._trace_post_rem_q

        pre_skid_buf0 = self._trace_skid_buf_q[0]
        pre_skid_buf1 = self._trace_skid_buf_q[1]
        pre_skid_occ = self._trace_skid_occ_q
        pre_pref_addr = self._trace_pref_addr_q
        pre_pref_done = self._trace_pref_done_q
        pre_rd_dst_skid = self._trace_rd_dst_skid_q
        pre_rd_dst_skid_s1 = self._trace_rd_dst_skid_s1_q

        pre_rpl_active = self._trace_rpl_active_q
        pre_rpl_hold_cnt = self._trace_rpl_hold_cnt_q
        pre_rpl_idx = self._trace_rpl_idx_q
        pre_rpl_last_done = self._trace_rpl_last_done_q

        pre_stx_word = self._trace_stx_word_q
        pre_stx_valid = self._trace_stx_valid_q
        pre_stx_hi_half = self._trace_stx_hi_half_q
        pre_stx_word_idx = self._trace_stx_word_idx_q

        pre_srx_hi_half = self._trace_srx_hi_half_q
        pre_srx_lo = self._trace_srx_lo_q
        pre_srx_word_idx = self._trace_srx_word_idx_q

        pre_rd_pop_q = self._trace_rd_pop_q

        # 2. Pre-edge combinational evaluation (`src/pe_trace.sv` lines 97-258)
        mode = self.wire_mem_cfg & 0x3
        replay_loop = bool(self.wire_mem_cfg & 0x8)
        replay_fuzz_en = bool(self.wire_mem_cfg & 0x10)
        post_trig_cnt = (self.wire_mem_cfg >> 8) & 0xFF

        la_en = bool(self.trace_ctrl & 0x1)
        la_wrap_en = bool(self.trace_ctrl & 0x8)
        trig_mode = (self.trace_ctrl >> 4) & 0x3

        raw_sl = self.stream_len & 0x3FF
        eff_len = 512 if (raw_sl == 0 or raw_sl >= 512) else raw_sl
        odd_last = bool(self.stream_len & 0x400)

        mode_stable = mode == pre_prev_mode
        base_active = (
            la_en
            and (not pre_full)
            and (not pre_hw_clr_busy)
            and (not self._trace_clr_pulse)
            and mode_stable
        )
        cap_active = base_active and (mode == 0)
        rpl_active = base_active and (mode == 1)
        stx_active = base_active and (mode == 2)
        srx_active = base_active and (mode == 3)

        c0_mark_evt = cap_active and (act0.trace_mark_pulse or (act0.trace_trig_valid and act0.trace_trig_cmd == 0))
        c1_mark_evt = cap_active and (act1.trace_mark_pulse or (act1.trace_trig_valid and act1.trace_trig_cmd == 0))
        marker_any = c0_mark_evt or c1_mark_evt

        c0_arm_evt = cap_active and act0.trace_trig_valid and (act0.trace_trig_cmd == 1)
        c1_arm_evt = cap_active and act1.trace_trig_valid and (act1.trace_trig_cmd == 1)
        c0_trig_evt = cap_active and act0.trace_trig_valid and (act0.trace_trig_cmd == 2)
        c1_trig_evt = cap_active and act1.trace_trig_valid and (act1.trace_trig_cmd == 2)
        c0_stop_evt = cap_active and act0.trace_trig_valid and (act0.trace_trig_cmd == 3)
        c1_stop_evt = cap_active and act1.trace_trig_valid and (act1.trace_trig_cmd == 3)

        stop_cmd = c0_stop_evt or (c1_stop_evt and not act0.trace_trig_valid)
        arm_cmd = c0_arm_evt or (c1_arm_evt and not act0.trace_trig_valid)
        force_trig = c0_trig_evt or (c1_trig_evt and not act0.trace_trig_valid)

        pat_match = (self.trace_trig_mask != 0) and (
            (pre_trace_bus & self.trace_trig_mask) == (self.trace_trig_val & self.trace_trig_mask)
        )
        if trig_mode == 0:
            trig_src_match = (not la_wrap_en) or (pre_armed and pat_match) or marker_any or force_trig or ext_freeze_la
        elif trig_mode == 1:
            trig_src_match = (pre_armed and pat_match) or force_trig or ext_freeze_la
        elif trig_mode == 2:
            trig_src_match = marker_any or force_trig or ext_freeze_la
        else:
            trig_src_match = (pre_armed and pat_match) or marker_any or force_trig or ext_freeze_la
        trig_fires = cap_active and (not stop_cmd) and (not pre_triggered) and trig_src_match

        stx_is_last_word = pre_stx_valid and ((pre_stx_word_idx + 1) == eff_len)
        stx_last_half = pre_stx_hi_half or (stx_is_last_word and odd_last)
        stx_need_load = stx_active and ((not pre_stx_valid) or (stream_tx_ack and stx_last_half and (not stx_is_last_word)))
        stx_finishing = stx_active and pre_stx_valid and stream_tx_ack and stx_last_half and stx_is_last_word

        rpl_need_next = rpl_active and ((not pre_rpl_active) or (pre_rpl_hold_cnt == 0 and (not pre_rpl_last_done)))
        rpl_finishing = rpl_active and pre_rpl_active and (pre_rpl_hold_cnt == 0) and pre_rpl_last_done

        eng_pref_active = rpl_active or stx_active
        eng_want_consume = rpl_need_next if (mode == 1) else stx_need_load
        stream_has_data = (pre_skid_occ != 0) or (pre_rd_dst_skid_s1 and eng_pref_active)
        will_consume_stream = eng_want_consume and stream_has_data
        consumed_word = (pre_skid_buf0 if pre_skid_occ != 0 else pre_sram_dout) & 0xFFFF_FFFF

        skid_pop = will_consume_stream and (pre_skid_occ != 0)
        skid_push = pre_rd_dst_skid_s1 and eng_pref_active and not (will_consume_stream and (pre_skid_occ == 0))
        eng_finishing = rpl_finishing if (mode == 1) else stx_finishing
        inflight_cnt = (
            pre_skid_occ
            + (1 if pre_rd_dst_skid else 0)
            + (1 if pre_rd_dst_skid_s1 else 0)
            - (1 if will_consume_stream else 0)
        )
        eng_can_launch = eng_pref_active and (not pre_pref_done) and (not eng_finishing) and (inflight_cnt < 2)

        rpl_raw_delta = (consumed_word >> 16) & 0x3FFF
        rpl_raw_oe = (consumed_word >> 8) & 0xFF
        rpl_raw_val = consumed_word & 0xFF
        replay_fuzz_step = rpl_active and replay_fuzz_en and will_consume_stream
        rpl_fuzz_val = (
            (rpl_raw_val ^ (1 << (prng_val & 7)))
            if (replay_fuzz_en and ((prng_val >> 4) & 0xF) == 0xF)
            else rpl_raw_val
        )
        rpl_fuzz_delta = rpl_raw_delta
        if replay_fuzz_en:
            p9_11 = (prng_val >> 9) & 0x7
            if p9_11 == 0b100 and rpl_raw_delta > 0:
                rpl_fuzz_delta = rpl_raw_delta - 1
            elif p9_11 == 0b101 and rpl_raw_delta < 0x3FFF:
                rpl_fuzz_delta = rpl_raw_delta + 1

        # 3. Sequential updates (`src/pe_trace.sv` lines 319-676)
        self._trace_prev_mode_q = mode
        self._trace_rd_pop_q = comb["trace_rd_pop"]
        self._trace_rd_dst_host_s1_q = pre_rd_dst_host
        self._trace_rd_dst_skid_s1_q = pre_rd_dst_skid

        self._trace_sram_men_q = False
        self._trace_sram_ren_q = False
        self._trace_sram_wen_q = False
        self._trace_rd_dst_host_q = False
        self._trace_rd_dst_skid_q = False

        if pre_rd_dst_host_s1:
            self._trace_rd_buf_q = pre_sram_dout & 0xFFFF_FFFF

        if self._trace_ctrl_wr_pulse and bool(self.trace_ctrl & 0x2) and (not self._trace_clr_pulse) and (not pre_full) and (not pre_triggered):
            self._trace_armed_q = True

        if self._trace_clr_pulse:
            self._trace_wr_ptr_q = 0
            self._trace_full_q = False
            self._trace_wrapped_q = False
            self._trace_armed_q = False
            self._trace_triggered_q = False
            self._trace_delta_cnt_q = 0
            self._trace_seen_baseline_q = False
            self._trace_post_rem_q = 0
            self._trace_skid_occ_q = 0
            self._trace_pref_addr_q = 0
            self._trace_pref_done_q = False
            self._trace_rd_dst_skid_s1_q = False
            self._trace_rpl_drv_en_q = False
            self._trace_rpl_oe_q = 0
            self._trace_rpl_val_q = 0
            self._trace_rpl_active_q = False
            self._trace_rpl_hold_cnt_q = 0
            self._trace_rpl_idx_q = 0
            self._trace_rpl_last_done_q = False
            self._trace_stx_valid_q = False
            self._trace_stx_hi_half_q = False
            self._trace_stx_word_idx_q = 0
            self._trace_srx_hi_half_q = False
            self._trace_srx_word_idx_q = 0

        # Priority tree: hw_clear_busy -> hw_clear_go -> active operation
        if pre_hw_clr_busy:
            if pre_clear_cnt < 512:
                self._trace_sram_men_q = True
                self._trace_sram_wen_q = True
                self._trace_sram_addr_q = pre_clear_cnt & 0x1FF
                self._trace_sram_din_q = 0
                self._trace_clear_cnt_q = (pre_clear_cnt + 1) & 0x3FF
            else:
                self._trace_hw_clear_busy_q = False
        elif self._trace_hw_clear_go_pulse and (not pre_trace_busy):
            self._trace_hw_clear_busy_q = True
            self._trace_clear_cnt_q = 0
            self._trace_wr_ptr_q = 0
            self._trace_full_q = False
            self._trace_wrapped_q = False
            self._trace_armed_q = False
            self._trace_triggered_q = False
            self._trace_rd_buf_q = 0
            self._trace_host_prefetch_pending_q = False
            self._trace_rd_dst_host_s1_q = False
            self._trace_delta_cnt_q = 0
            self._trace_seen_baseline_q = False
            self._trace_post_rem_q = 0
            self._trace_skid_occ_q = 0
            self._trace_pref_addr_q = 0
            self._trace_pref_done_q = False
            self._trace_rd_dst_skid_s1_q = False
            self._trace_rpl_drv_en_q = False
            self._trace_rpl_active_q = False
            self._trace_rpl_hold_cnt_q = 0
            self._trace_rpl_idx_q = 0
            self._trace_rpl_last_done_q = False
            self._trace_stx_valid_q = False
            self._trace_stx_hi_half_q = False
            self._trace_stx_word_idx_q = 0
            self._trace_srx_hi_half_q = False
            self._trace_srx_word_idx_q = 0
        else:
            if not rpl_active:
                self._trace_rpl_drv_en_q = False
                self._trace_rpl_active_q = False
                self._trace_rpl_hold_cnt_q = 0
                self._trace_rpl_idx_q = 0
                self._trace_rpl_last_done_q = False
            if not stx_active:
                self._trace_stx_valid_q = False
                self._trace_stx_hi_half_q = False
                self._trace_stx_word_idx_q = 0
            if not eng_pref_active:
                self._trace_skid_occ_q = 0
                self._trace_pref_addr_q = 0
                self._trace_pref_done_q = False
                self._trace_rd_dst_skid_s1_q = False
            if not srx_active:
                self._trace_srx_hi_half_q = False
                self._trace_srx_word_idx_q = 0
            if not cap_active:
                self._trace_seen_baseline_q = False
                self._trace_delta_cnt_q = 0

            # Host R/W when !trace_busy
            if not pre_trace_busy:
                if comb["trace_wr_en"]:
                    self._trace_sram_men_q = True
                    self._trace_sram_wen_q = True
                    self._trace_sram_addr_q = comb["trace_wr_addr"] & 0x1FF
                    self._trace_sram_din_q = comb["trace_wr_data"] & 0xFFFF_FFFF
                    self._trace_host_prefetch_pending_q = True
                elif self._trace_rd_addr_wr_pulse or pre_rd_pop_q or pre_host_prefetch_pending:
                    self._trace_sram_men_q = True
                    self._trace_sram_ren_q = True
                    self._trace_sram_addr_q = self.trace_rd_addr & 0x1FF
                    self._trace_rd_dst_host_q = True
                    self._trace_host_prefetch_pending_q = False

            # Mode 00: CAPTURE
            if cap_active:
                if stop_cmd:
                    self._trace_full_q = True
                    self._trace_armed_q = False
                else:
                    if arm_cmd and (not pre_triggered):
                        self._trace_armed_q = True
                    if pre_triggered or la_wrap_en or trig_fires:
                        pin_chg = (not pre_seen_baseline) or (pre_trace_bus != pre_prev_bus)
                        cap_event = trig_fires or marker_any or pin_chg or (pre_delta_cnt == 0x3FFF)
                        if c0_mark_evt:
                            cap_src = 0b01
                        elif c1_mark_evt:
                            cap_src = 0b10
                        elif trig_fires or pin_chg:
                            cap_src = 0b00
                        else:
                            cap_src = 0b11
                        if cap_event:
                            self._trace_sram_men_q = True
                            self._trace_sram_wen_q = True
                            self._trace_sram_addr_q = pre_wr_ptr & 0x1FF
                            self._trace_sram_din_q = ((cap_src & 0x3) << 30) | ((pre_delta_cnt & 0x3FFF) << 16) | (pre_trace_bus & 0xFFFF)
                            self._trace_wr_ptr_q = (pre_wr_ptr + 1) & 0x1FF
                            if pre_wr_ptr == 511:
                                self._trace_wrapped_q = True
                            self._trace_prev_bus_q = pre_trace_bus & 0xFFFF
                            self._trace_delta_cnt_q = 0
                            self._trace_seen_baseline_q = True

                            if trig_fires:
                                self._trace_triggered_q = True
                                self._trace_armed_q = False
                                if la_wrap_en:
                                    if post_trig_cnt == 0:
                                        self._trace_full_q = True
                                    else:
                                        self._trace_post_rem_q = post_trig_cnt & 0xFF
                                elif pre_wr_ptr == 511:
                                    self._trace_full_q = True
                            elif la_wrap_en and pre_triggered:
                                self._trace_post_rem_q = (pre_post_rem - 1) & 0xFF
                                if pre_post_rem == 1:
                                    self._trace_full_q = True
                            elif (not la_wrap_en) and (pre_wr_ptr == 511):
                                self._trace_full_q = True
                                self._trace_armed_q = False
                        else:
                            self._trace_delta_cnt_q = (pre_delta_cnt + 1) & 0x3FFF
                    else:
                        self._trace_prev_bus_q = pre_trace_bus & 0xFFFF
                        self._trace_delta_cnt_q = 0

            # Shared 2-Word Prefetch Skid Engine (REPLAY / STREAM_TX)
            if eng_pref_active:
                if skid_push and not skid_pop:
                    self._trace_skid_buf_q[pre_skid_occ & 1] = pre_sram_dout & 0xFFFF_FFFF
                    self._trace_skid_occ_q = (pre_skid_occ + 1) & 0x3
                elif skid_pop and not skid_push:
                    self._trace_skid_buf_q[0] = pre_skid_buf1
                    self._trace_skid_occ_q = (pre_skid_occ - 1) & 0x3
                elif skid_push and skid_pop:
                    if pre_skid_occ == 1:
                        self._trace_skid_buf_q[0] = pre_sram_dout & 0xFFFF_FFFF
                    else:
                        self._trace_skid_buf_q[0] = pre_skid_buf1
                        self._trace_skid_buf_q[1] = pre_sram_dout & 0xFFFF_FFFF

                if eng_can_launch:
                    self._trace_sram_men_q = True
                    self._trace_sram_ren_q = True
                    self._trace_sram_addr_q = pre_pref_addr & 0x1FF
                    self._trace_rd_dst_skid_q = True
                    if (pre_pref_addr + 1) >= eff_len:
                        if (mode == 1) and replay_loop:
                            self._trace_pref_addr_q = 0
                        else:
                            self._trace_pref_done_q = True
                    else:
                        self._trace_pref_addr_q = (pre_pref_addr + 1) & 0x3FF

            # Mode 01: REPLAY
            if rpl_active:
                if rpl_finishing:
                    self._trace_full_q = True
                    self._trace_rpl_drv_en_q = False
                    self._trace_rpl_active_q = False
                elif will_consume_stream:
                    self._trace_rpl_drv_en_q = True
                    self._trace_rpl_oe_q = rpl_raw_oe
                    self._trace_rpl_val_q = rpl_fuzz_val
                    self._trace_rpl_hold_cnt_q = rpl_fuzz_delta
                    self._trace_rpl_active_q = True

                    self._trace_wr_ptr_q = (pre_wr_ptr + 1) & 0x1FF
                    if pre_wr_ptr == 511:
                        self._trace_wrapped_q = True

                    if (pre_rpl_idx + 1) >= eff_len:
                        if replay_loop:
                            self._trace_rpl_idx_q = 0
                            self._trace_wrapped_q = True
                        else:
                            self._trace_rpl_last_done_q = True
                    else:
                        self._trace_rpl_idx_q = (pre_rpl_idx + 1) & 0x3FF
                elif pre_rpl_active and (pre_rpl_hold_cnt != 0):
                    self._trace_rpl_hold_cnt_q = (pre_rpl_hold_cnt - 1) & 0x3FFF

            # Mode 10: STREAM_TX
            if stx_active:
                if pre_stx_valid and stream_tx_ack:
                    if not stx_last_half:
                        self._trace_stx_hi_half_q = True
                    else:
                        self._trace_stx_hi_half_q = False
                        self._trace_stx_word_idx_q = (pre_stx_word_idx + 1) & 0x3FF
                        self._trace_wr_ptr_q = (pre_wr_ptr + 1) & 0x1FF
                        if pre_wr_ptr == 511:
                            self._trace_wrapped_q = True
                        if stx_is_last_word:
                            self._trace_stx_valid_q = False
                            self._trace_full_q = True
                        elif will_consume_stream:
                            self._trace_stx_word_q = consumed_word
                            self._trace_stx_valid_q = True
                        else:
                            self._trace_stx_valid_q = False
                elif (not pre_stx_valid) and will_consume_stream:
                    self._trace_stx_word_q = consumed_word
                    self._trace_stx_valid_q = True
                    self._trace_stx_hi_half_q = False

            # Mode 11: STREAM_RX
            if srx_active and stream_rx_ack:
                srx_last_word = (pre_srx_word_idx + 1) == eff_len
                if not pre_srx_hi_half:
                    if srx_last_word and odd_last:
                        self._trace_sram_men_q = True
                        self._trace_sram_wen_q = True
                        self._trace_sram_addr_q = pre_srx_word_idx & 0x1FF
                        self._trace_sram_din_q = srx_rdata & 0xFFFF
                        self._trace_srx_word_idx_q = (pre_srx_word_idx + 1) & 0x3FF
                        self._trace_wr_ptr_q = (pre_wr_ptr + 1) & 0x1FF
                        if pre_wr_ptr == 511:
                            self._trace_wrapped_q = True
                        self._trace_full_q = True
                    else:
                        self._trace_srx_lo_q = srx_rdata & 0xFFFF
                        self._trace_srx_hi_half_q = True
                else:
                    self._trace_sram_men_q = True
                    self._trace_sram_wen_q = True
                    self._trace_sram_addr_q = pre_srx_word_idx & 0x1FF
                    self._trace_sram_din_q = ((srx_rdata & 0xFFFF) << 16) | (pre_srx_lo & 0xFFFF)
                    self._trace_srx_hi_half_q = False
                    self._trace_srx_word_idx_q = (pre_srx_word_idx + 1) & 0x3FF
                    self._trace_wr_ptr_q = (pre_wr_ptr + 1) & 0x1FF
                    if pre_wr_ptr == 511:
                        self._trace_wrapped_q = True
                    if srx_last_word:
                        self._trace_full_q = True
        return replay_fuzz_step

    def _trace_busy(self) -> bool:
        return (bool(self.trace_ctrl & 1) and not self._trace_full_q) or self._trace_hw_clear_busy_q

    def _trace_rd_data_mux(self) -> int:
        if self._trace_busy():
            return 0xDEAD_BEEF
        return self._trace_rd_buf_q

    def _trace_status_16(self) -> int:
        return (
            ((1 if self._trace_hw_clear_busy_q else 0) << 13)
            | ((1 if self._trace_triggered_q else 0) << 12)
            | ((1 if self._trace_armed_q else 0) << 11)
            | ((1 if self._trace_wrapped_q else 0) << 10)
            | ((1 if self._trace_full_q else 0) << 9)
            | (self._trace_wr_ptr_q & 0x1FF)
        )

    def _sys_status_16(self) -> int:
        c0, c1 = self.cores[0], self.cores[1]
        any_err = int(
            c0.plse.rx_stuff_err
            or c1.plse.rx_stuff_err
            or c0.plse.rx_line_err
            or c1.plse.rx_line_err
            or c0.sram_parity_err
            or c1.sram_parity_err
            or c0.rx_ovf
            or c1.rx_ovf
            or c0.plse.crc_mismatch
            or c1.plse.crc_mismatch
        )
        return (
            (any_err << 15)
            | ((1 if self._trace_wrapped_q else 0) << 14)
            | ((1 if self._trace_full_q else 0) << 13)
            | ((1 if self._trace_armed_q else 0) << 12)
            | ((1 if len(c1.rx_fifo) >= 4 else 0) << 11)
            | ((1 if len(c1.rx_fifo) == 0 else 0) << 10)
            | ((1 if len(c1.tx_fifo) >= 4 else 0) << 9)
            | ((1 if len(c1.tx_fifo) == 0 else 0) << 8)
            | ((1 if len(c0.rx_fifo) >= 4 else 0) << 7)
            | ((1 if len(c0.rx_fifo) == 0 else 0) << 6)
            | ((1 if len(c0.tx_fifo) >= 4 else 0) << 5)
            | ((1 if len(c0.tx_fifo) == 0 else 0) << 4)
            | ((1 if c1.stalled else 0) << 3)
            | ((1 if c0.stalled else 0) << 2)
            | ((1 if self.core_en[1] and not c1.stalled else 0) << 1)
            | ((1 if self.core_en[0] and not c0.stalled else 0) << 0)
        )

    def _core_dbg_status_16(self, cid: int) -> int:
        c = self.cores[cid]
        en = self.core_en[cid]
        return (
            ((1 if c.plse.crc_mismatch else 0) << 15)
            | ((1 if c.fetch_stall_now(en) else 0) << 14)
            | ((1 if c.rx_ovf else 0) << 13)
            | ((1 if c.sram_parity_err else 0) << 12)
            | ((1 if c.plse.rx_line_err else 0) << 11)
            | ((1 if c.plse.rx_stuff_err else 0) << 10)
            | ((1 if c.brkpt_hit else 0) << 9)
            | (c.pc & 0x1FF)
        )

    def _assert_active_armed(self) -> int:
        mask = 0
        for i in range(2):
            if not ((self.assert_ctrl >> i) & 1):
                continue
            rtype = self._assert_sel_cfg[i] & 0x7
            if rtype in (0, 1, 2):
                if self._assert_armed[i]:
                    mask |= 1 << i
            elif rtype == 3:
                mask |= 1 << i
            elif rtype == 4:
                align = (self._assert_sel_cfg[i] >> 12) & 0x3
                if self._assert_cnt[i] >= align:
                    mask |= 1 << i
        return mask

    def _assert_status_16(self) -> int:
        return ((self._assert_viol_cnt & 0xFF) << 8) | ((self._assert_active_armed() & 0x3) << 4) | (self._assert_sticky & 0x3)

    def _eval_and_step_assert(
        self,
        *,
        assert_bus: int,
        c0_eff_val: int,
        c1_eff_val: int,
        c0_err_byte: int,
        c1_err_byte: int,
        sw_rst_both: bool,
        sel_cfg_wr_en: bool,
        thresh_wr_en: bool,
        cfg_wdata: int,
        status_wr_en: bool,
        status_wdata: int,
    ) -> Tuple[bool, int]:
        """Evaluate & advance 2-rule x 5-type `pe_assert` (1:1 with `src/pe_assert.sv`)."""
        def _sat_inc16(v: int) -> int:
            return 0xFFFF if v == 0xFFFF else (v + 1)

        def _evt(mode: int, prev_valid: bool, prev_v: int, cur_v: int) -> bool:
            if mode == 0:
                return prev_valid and (prev_v == 1) and (cur_v == 0)
            if mode == 1:
                return prev_valid and (prev_v == 0) and (cur_v == 1)
            if mode == 2:
                return cur_v == 0
            return cur_v == 1

        idx_sel = self.assert_idx & 0x1
        trig_pin_sel = (self.assert_idx >> 2) & 0xF
        rule_fire = 0
        rule_delta = [0, 0]

        n_armed = [False] * 2
        n_cnt = [0] * 2
        n_pv = [False] * 2
        n_pa = [0] * 2
        n_pb = [0] * 2
        n_mp = [0] * 2

        for i in range(2):
            if i == 0:
                r_en = bool(self.assert_ctrl & 0x1)
            else:
                r_en = bool((self.assert_ctrl >> 1) & 0x1) and (
                    (not bool((self.assert_ctrl >> 14) & 0x1)) or bool(self._assert_sticky & 0x1)
                )
            cfg = self._assert_sel_cfg[i]
            thr = self._assert_thresh[i]
            r_type = cfg & 0x7
            pin_a = (cfg >> 4) & 0xF
            pin_b = (cfg >> 8) & 0xF
            opt = (cfg >> 12) & 0xF
            mask = (cfg >> 16) & 0xFF
            val = (cfg >> 24) & 0xFF
            tlo = thr & 0xFFFF
            thi = (thr >> 16) & 0xFFFF

            if not r_en:
                continue

            cnt = self._assert_cnt[i]
            cnt_p1 = _sat_inc16(cnt)
            eff_tlo = 1 if tlo == 0 else tlo
            sig_a = (assert_bus >> pin_a) & 1
            sig_b = (assert_bus >> pin_b) & 1
            armed = self._assert_armed[i]
            pv = self._assert_prev_valid[i]
            pa = self._assert_prev_a[i]
            pb = self._assert_prev_b[i]
            mp = self._assert_miter_pipe[i]

            if r_type == 0:  # FORBID_STATE
                sl = ((assert_bus >> 8) & 0xFF) if (opt & 0x8) else (assert_bus & 0xFF)
                match = (mask != 0) and ((sl & mask) == (val & mask))
                if match:
                    n_armed[i] = True
                    n_cnt[i] = cnt_p1
                    if cnt < eff_tlo and cnt_p1 == eff_tlo:
                        rule_fire |= 1 << i
                        rule_delta[i] = min(eff_tlo, 0x3FFF)
                else:
                    n_armed[i] = False
                    n_cnt[i] = 0
            elif r_type == 1:  # PULSE_WINDOW
                pw_act = sig_a if (opt & 1) else (sig_a ^ 1)
                n_armed[i] = armed
                n_cnt[i] = cnt
                n_pb[i] = pb
                n_pa[i] = pw_act
                n_pv[i] = True
                if not armed:
                    if pv and (pw_act == 1) and (pa == 0):
                        n_armed[i] = True
                        n_cnt[i] = 1
                        n_pb[i] = 0
                elif pw_act == 1:
                    n_cnt[i] = cnt_p1
                    if (thi != 0) and (pb == 0) and (cnt_p1 > thi):
                        rule_fire |= 1 << i
                        rule_delta[i] = min(cnt_p1, 0x3FFF)
                        n_pb[i] = 1
                else:
                    if (pb == 0) and (cnt < tlo):
                        rule_fire |= 1 << i
                        rule_delta[i] = min(cnt, 0x3FFF)
                    n_armed[i] = False
                    n_cnt[i] = 0
                    n_pb[i] = 0
            elif r_type == 2:  # DEADLINE_REQ_ACK
                n_armed[i] = armed
                n_cnt[i] = cnt
                n_pa[i] = sig_a
                n_pb[i] = sig_b
                n_pv[i] = True
                ev_a = _evt(opt & 0x3, pv, pa, sig_a)
                ev_b = _evt((opt >> 2) & 0x3, pv, pb, sig_b)
                if not armed:
                    if ev_a and (not ev_b):
                        n_armed[i] = True
                        n_cnt[i] = 0
                elif ev_b:
                    n_armed[i] = False
                    n_cnt[i] = 0
                elif cnt_p1 >= eff_tlo:
                    rule_fire |= 1 << i
                    rule_delta[i] = min(cnt_p1, 0x3FFF)
                    n_armed[i] = False
                    n_cnt[i] = 0
                else:
                    n_cnt[i] = cnt_p1
            elif r_type == 3:  # PHY_ERR_TRAP
                msel = opt & 0x3
                if msel == 0:
                    eb = c0_err_byte
                elif msel == 1:
                    eb = c1_err_byte
                elif msel == 2:
                    eb = c0_err_byte | c1_err_byte
                else:
                    eb = 0
                em = ((mask != 0) and ((eb & mask) == (val & mask))) if (opt & 0x4) else ((eb & mask) != 0)
                if em and (pa == 0):
                    rule_fire |= 1 << i
                    rule_delta[i] = 0
                n_pa[i] = 1 if em else 0
            elif r_type == 4:  # EQUIV_MITER
                ref_bus = c1_eff_val if (opt & 0x4) else c0_eff_val
                ref_bit = (ref_bus >> pin_b) & 1
                align = opt & 0x3
                aligned_ref = ref_bit if align == 0 else ((mp >> (align - 1)) & 1)
                primed = cnt >= align
                qual_lvl = 1 if (mask == 0 or ((assert_bus & 0xFF) & mask) == (val & mask)) else 0
                qual = (pv and qual_lvl == 1 and pb == 0) if (opt & 0x8) else (qual_lvl == 1)
                mhit = 1 if (primed and qual and (sig_a != aligned_ref)) else 0
                if mhit and (pa == 0):
                    rule_fire |= 1 << i
                    rule_delta[i] = min(cnt, 0x3FFF)
                n_mp[i] = ((mp << 1) | ref_bit) & 0x7
                n_pa[i] = mhit
                n_pb[i] = qual_lvl
                n_pv[i] = True
                n_cnt[i] = cnt_p1

        freeze_la = bool(rule_fire & ((self.assert_ctrl >> 4) & 0x3))
        next_halt_cores = bool(rule_fire & ((self.assert_ctrl >> 2) & 0x3))
        next_arm_fault = bool(rule_fire & ((self.assert_ctrl >> 6) & 0x3))
        ext_trig_mask = (
            (1 << trig_pin_sel)
            if (bool(rule_fire & ((self.assert_ctrl >> 12) & 0x3)) and trig_pin_sel <= 5)
            else 0
        )

        # Sequential updates
        self._assert_halt_cores_q = next_halt_cores
        self._assert_arm_fault_q = next_arm_fault
        for i in range(2):
            if sel_cfg_wr_en and idx_sel == i:
                self._assert_sel_cfg[i] = cfg_wdata & 0xFFFF_FFF7
            if thresh_wr_en and idx_sel == i:
                self._assert_thresh[i] = cfg_wdata & 0xFFFF_FFFF
            self._assert_armed[i] = n_armed[i]
            self._assert_cnt[i] = n_cnt[i]
            self._assert_prev_valid[i] = n_pv[i]
            self._assert_prev_a[i] = n_pa[i]
            self._assert_prev_b[i] = n_pb[i]
            self._assert_miter_pipe[i] = n_mp[i]

        sticky_after = (self._assert_sticky & ~(status_wdata & 0x3)) if status_wr_en else self._assert_sticky
        w1c_clears_all = (
            status_wr_en
            and ((status_wdata & 0x3) != 0)
            and ((self._assert_sticky & ~(status_wdata & 0x3)) == 0)
        )
        self._assert_sticky = (sticky_after | rule_fire) & 0x3

        if sw_rst_both or (status_wr_en and (((status_wdata >> 8) & 0xFF) == 0xFF)):
            self._assert_viol_cnt = 0
        else:
            self._assert_viol_cnt = min(255, self._assert_viol_cnt + (rule_fire & 0x3).bit_count())

        if rule_fire != 0:
            if not self._assert_log_locked:
                for rid in range(2):
                    if (rule_fire >> rid) & 1:
                        self._assert_log = ((assert_bus & 0xFFFF) << 16) | ((rule_delta[rid] & 0x3FFF) << 2) | rid
                        self._assert_log_locked = True
                        break
        elif w1c_clears_all:
            self._assert_log_locked = False

        return freeze_la, ext_trig_mask

    def write_reg(self, addr: int, value: int) -> None:
        v8 = value & 0xFF
        v16 = value & 0xFFFF
        v32 = value & 0xFFFF_FFFF
        c0, c1 = self.cores[0], self.cores[1]

        if addr == RegAddr.SYS_CTRL:
            self.core_en[0] = bool(v8 & 0x01)
            self.core_en[1] = bool(v8 & 0x02)
            if v8 & 0x04:
                c0.reset(clear_imem=False, clear_fifos=True)
            if v8 & 0x08:
                c1.reset(clear_imem=False, clear_fifos=True)
            self.chain_01 = bool(v8 & 0x10)
            self.chain_10 = bool(v8 & 0x20)
            if v8 & 0x40:
                c0.brkpt_step_armed = True
                c0.brkpt_hit = False
            if v8 & 0x80:
                c1.brkpt_step_armed = True
                c1.brkpt_hit = False
        elif addr == RegAddr.IRQ_FLAGS:
            self.irq_flags &= ~v8
        elif addr == RegAddr.XBAR_CTRL:
            self.xbar_ctrl = v8
        elif addr == RegAddr.XBAR_OD_MASK:
            self.xbar_od_mask = v8
        elif addr == RegAddr.WIRE_MEM_CFG:
            self.wire_mem_cfg = v16 & 0xFF1F
            if v16 & 0x0020:
                self._trace_hw_clear_go_pulse = True
        elif addr == RegAddr.TRACE_CTRL:
            self.trace_ctrl = v8 & 0x3B
            self._trace_ctrl_wr_pulse = True
            if v8 & 0x04:
                self._trace_clr_pulse = True
        elif addr == RegAddr.STREAM_LEN:
            self.stream_len = v16 & 0x07FF
        elif addr == RegAddr.ASSERT_CTRL:
            self.assert_ctrl = v16
        elif addr == RegAddr.ASSERT_IDX:
            self.assert_idx = v8 & 0x3D
        elif addr == RegAddr.ASSERT_SEL_CFG:
            self._assert_sel_cfg[self.assert_idx & 0x1] = v32 & 0xFFFF_FFF7
        elif addr == RegAddr.ASSERT_THRESH:
            self._assert_thresh[self.assert_idx & 0x1] = v32
        elif addr == RegAddr.PRNG_SEED:
            self.prng_val = 0xACE1_1337 if v32 == 0 else v32
        elif addr == RegAddr.TRACE_TRIG_MASK:
            self.trace_trig_mask = v16
        elif addr == RegAddr.TRACE_TRIG_VAL:
            self.trace_trig_val = v16
        elif addr == RegAddr.TRACE_RD_ADDR:
            self.trace_rd_addr = value & 0x1FF
            self._trace_rd_addr_wr_pulse = True
            self._trace_rd_addr_wr_pulse = True
        elif addr == RegAddr.CORE0_MEM_ADDR:
            self.core_mem_addr[0] = value & 0x1FF
        elif addr == RegAddr.CORE1_MEM_ADDR:
            self.core_mem_addr[1] = value & 0x1FF
        elif addr == RegAddr.C0_PLSE_BIT_CLKS:
            c0.plse.bit_clks = max(1, v16)
        elif addr == RegAddr.C1_PLSE_BIT_CLKS:
            c1.plse.bit_clks = max(1, v16)
        elif 0x10 <= addr <= 0x22 or 0x28 <= addr <= 0x3A:
            is_c1 = addr >= 0x28
            c = c1 if is_c1 else c0
            off = addr - (0x28 if is_c1 else 0x10)
            if off == 0x00:
                c.div_int = max(1, v16)
            elif off == 0x01:
                c.div_frac = v8
            elif off == 0x02:
                if not self.core_en[1 if is_c1 else 0]:
                    c.wrap_target_reg = v16
            elif off == 0x03:
                if not self.core_en[1 if is_c1 else 0]:
                    c.wrap_end_reg = v16
            elif off == 0x04:
                c.shift_ctrl_reg = v16
            elif off == 0x05:
                c.pin_base_reg = v16
            elif off == 0x06:
                c.pin_side_reg = v16
            elif off == 0x07:
                c.pin_width_reg = v8
            elif off == 0x08:
                c.plse.set_plse_cfg(v16)
            elif off == 0x09:
                c.plse.crc_poly = v32
            elif off == 0x0A:
                c.plse.crc_init = v32
                c.plse.reset_crc()
            elif off == 0x0B:
                c.plse.set_crc_ctrl(v8)
            elif off == 0x0C:
                c.plse.crc_residue = v32
            elif off == 0x0D:
                c.plse.set_filt_ctrl(v8)
            elif off == 0x0E:
                c.plse.pat_match = v16
            elif off == 0x0F:
                idx = 1 if is_c1 else 0
                c.plse.write_fsm_port(self.core_mem_addr[idx] & 0x1F, v16)
                self.core_mem_addr[idx] = (self.core_mem_addr[idx] + 1) & 0x1FF
            elif off == 0x10:
                c.plse.set_fault_cfg(v16)
            elif off == 0x11:
                c.push_tx(v16)

    def read_reg(self, addr: int) -> int:
        c0, c1 = self.cores[0], self.cores[1]
        if addr == RegAddr.SYS_CTRL:
            return (
                ((1 if self.chain_10 else 0) << 5)
                | ((1 if self.chain_01 else 0) << 4)
                | ((1 if self.core_en[1] else 0) << 1)
                | (1 if self.core_en[0] else 0)
            )
        if addr == RegAddr.SYS_STATUS:
            return self._sys_status_16()
        if addr == RegAddr.IRQ_FLAGS:
            return self.irq_flags
        if addr == RegAddr.XBAR_CTRL:
            return self.xbar_ctrl
        if addr == RegAddr.XBAR_OD_MASK:
            return self.xbar_od_mask
        if addr == RegAddr.WIRE_MEM_CFG:
            return self.wire_mem_cfg & 0xFF1F
        if addr == RegAddr.TRACE_CTRL:
            return self.trace_ctrl
        if addr == RegAddr.TRACE_STATUS:
            return self._trace_status_16()
        if addr == RegAddr.STREAM_LEN:
            return self.stream_len & 0x07FF
        if addr == RegAddr.ASSERT_CTRL:
            return self.assert_ctrl & 0xFFFF
        if addr == RegAddr.ASSERT_STATUS:
            return self._assert_status_16()
        if addr == RegAddr.ASSERT_SEL_CFG:
            return self._assert_sel_cfg[self.assert_idx & 0x1] & 0xFFFF_FFF7
        if addr == RegAddr.ASSERT_THRESH:
            return self._assert_thresh[self.assert_idx & 0x1] & 0xFFFF_FFFF
        if addr == RegAddr.ASSERT_LOG:
            return self._assert_log & 0xFFFF_FFFF
        if addr == RegAddr.ASSERT_IDX:
            return self.assert_idx & 0x3D
        if addr == RegAddr.PRNG_SEED:
            return self.prng_val & 0xFFFF_FFFF
        if addr == RegAddr.TRACE_TRIG_MASK:
            return self.trace_trig_mask
        if addr == RegAddr.TRACE_TRIG_VAL:
            return self.trace_trig_val
        if addr == RegAddr.TRACE_RD_ADDR:
            return self.trace_rd_addr & 0x1FF
        if addr == RegAddr.TRACE_RD_DATA:
            return self._trace_rd_data_mux()
        if addr == RegAddr.C0_DBG_STATUS:
            return self._core_dbg_status_16(0)
        if addr == RegAddr.C1_DBG_STATUS:
            return self._core_dbg_status_16(1)
        if addr == RegAddr.CORE0_MEM_ADDR:
            return self.core_mem_addr[0] & 0x1FF
        if addr == RegAddr.CORE1_MEM_ADDR:
            return self.core_mem_addr[1] & 0x1FF
        if addr == RegAddr.C0_PLSE_BIT_CLKS:
            return c0.plse.bit_clks
        if addr == RegAddr.C1_PLSE_BIT_CLKS:
            return c1.plse.bit_clks

        if 0x10 <= addr <= 0x22 or 0x28 <= addr <= 0x3A:
            is_c1 = addr >= 0x28
            c = c1 if is_c1 else c0
            off = addr - (0x28 if is_c1 else 0x10)
            if off == 0x00:
                return c.div_int
            if off == 0x01:
                return c.div_frac
            if off == 0x02:
                return c.wrap_target_reg
            if off == 0x03:
                return c.wrap_end_reg
            if off == 0x04:
                return c.shift_ctrl_reg
            if off == 0x05:
                return c.pin_base_reg
            if off == 0x06:
                return c.pin_side_reg
            if off == 0x07:
                return c.pin_width_reg
            if off == 0x08:
                return c.plse.plse_cfg
            if off == 0x09:
                return c.plse.crc_poly
            if off == 0x0A:
                return c.plse.crc_init
            if off == 0x0B:
                return c.plse.crc_ctrl_raw & 0xBC
            if off == 0x0C:
                return c.plse.crc_val_out & 0xFFFF_FFFF
            if off == 0x0D:
                return c.plse.get_filt_ctrl()
            if off == 0x0E:
                return c.plse.pat_match
            if off == 0x0F:
                idx = 1 if is_c1 else 0
                return c.plse.read_fsm_port(self.core_mem_addr[idx] & 0x1F)
            if off == 0x10:
                return c.plse.fault_cfg
            if off == 0x12:
                val = c.pop_rx()
                return 0 if val is None else val
        return 0

    def _read_reg_nopop(self, addr: int) -> int:
        if addr == RegAddr.CORE0_RX_FIFO:
            return self.cores[0].rx_fifo[0] if self.cores[0].rx_fifo else 0
        if addr == RegAddr.CORE1_RX_FIFO:
            return self.cores[1].rx_fifo[0] if self.cores[1].rx_fifo else 0
        return self.read_reg(addr)

    def push_tx_fifo(self, word: int, core_id: int = 0) -> bool:
        return self.cores[core_id].push_tx(word)

    def pop_rx_fifo(self, core_id: int = 0) -> Optional[int]:
        return self.cores[core_id].pop_rx()

    def enable_cores(self, core0: bool = True, core1: bool = False) -> None:
        self.core_en[0] = core0
        self.core_en[1] = core1

    # --- Host SPI Comb/FF Evaluation (1:1 with `src/pe_host_spi.sv`) ------

    def _eval_and_step_spi(self, ui_in: int) -> dict:
        raw_cs_n = (ui_in >> 0) & 1
        raw_sclk = (ui_in >> 1) & 1
        raw_mosi = (ui_in >> 2) & 1

        cs_n_s = self._spi_cs_n_sync[1]
        sclk_s = self._spi_sclk_sync[1]
        mosi_s = self._spi_mosi_sync[1]
        rising_sclk = (self._spi_prev_sclk == 0) and (sclk_s == 1)
        falling_sclk = (self._spi_prev_sclk == 1) and (sclk_s == 0)

        next_miso_bit = self._spi_miso_bit
        next_miso_shift = self._spi_miso_shift
        mosi_next = ((self._spi_mosi_shift << 1) | mosi_s) & 0xFF

        comb = {
            "c0_imem_wr_en": False,
            "c0_imem_wr_addr": self.core_mem_addr[0] & 0x1FF,
            "c0_imem_wr_data": 0,
            "c1_imem_wr_en": False,
            "c1_imem_wr_addr": self.core_mem_addr[1] & 0x1FF,
            "c1_imem_wr_data": 0,
            "c0_tx_push": False,
            "c0_tx_wdata": 0,
            "c0_rx_pop": False,
            "c1_tx_push": False,
            "c1_tx_wdata": 0,
            "c1_rx_pop": False,
            "c0_sw_rst": False,
            "c1_sw_rst": False,
            "dbg_step_c0": False,
            "dbg_step_c1": False,
            "irq_clr_mask": 0,
            "trace_rd_pop": False,
            "trace_wr_en": False,
            "trace_wr_addr": self.trace_rd_addr & 0x1FF,
            "trace_wr_data": 0,
            "assert_sel_cfg_wr_en": False,
            "assert_thresh_wr_en": False,
            "assert_cfg_wdata": 0,
            "assert_status_wr_en": False,
            "assert_status_wdata": 0,
            "prng_seed_wr_en": False,
            "prng_seed_wdata": 0,
            "reg_wr_commit": False,
            "reg_wr_addr": self._spi_addr,
            "reg_wr_data": self._spi_word_buf,
            "hdr_read_val": 0,
            "hdr_trace_val": 0,
            "next_trace_val": 0,
        }

        sys_st = self._sys_status_16()
        if cs_n_s == 1:
            next_miso_bit = 0
        else:
            if self._spi_prev_cs_n == 1:
                next_miso_shift = sys_st & 0xFF
                next_miso_bit = (next_miso_shift >> 7) & 1

            if rising_sclk:
                trace_busy_now = self._trace_busy()
                if (
                    self._spi_header_done
                    and self._spi_bit_cnt == 0
                    and self._spi_cmd == 0b11
                    and (self._spi_addr & 0x3) == 0b10
                    and self._spi_trace_need_pop
                    and not trace_busy_now
                ):
                    comb["trace_rd_pop"] = True
                if self._spi_bit_cnt == 7:
                    if not self._spi_header_done:
                        hdr_cmd = (mosi_next >> 6) & 0x3
                        hdr_addr = mosi_next & 0x3F
                        if hdr_cmd == 0b00:
                            comb["hdr_read_val"] = self._read_reg_nopop(hdr_addr)
                            if hdr_addr == RegAddr.CORE0_RX_FIFO and len(self.cores[0].rx_fifo) > 0:
                                comb["c0_rx_pop"] = True
                            elif hdr_addr == RegAddr.CORE1_RX_FIFO and len(self.cores[1].rx_fifo) > 0:
                                comb["c1_rx_pop"] = True
                            elif hdr_addr == RegAddr.TRACE_DATA and not trace_busy_now:
                                comb["trace_rd_pop"] = True
                        elif hdr_cmd == 0b11 and (hdr_addr & 0x3) == 0b10 and not trace_busy_now:
                            comb["hdr_trace_val"] = self._trace_rd_data_mux()
                            comb["trace_rd_pop"] = True
                        elif hdr_cmd == 0b11 and (hdr_addr & 0x3) == 0b10:
                            comb["hdr_trace_val"] = self._trace_rd_data_mux()
                    else:
                        if self._spi_cmd == 0b01:
                            max_b = REG_WIDTH_BYTES.get(self._spi_addr, 1) - 1
                            if self._spi_byte_idx == max_b:
                                comb["reg_wr_commit"] = True
                                bi = self._spi_byte_idx
                                if bi == 0:
                                    comb["reg_wr_data"] = mosi_next
                                elif bi == 1:
                                    comb["reg_wr_data"] = (mosi_next << 8) | (self._spi_word_buf & 0xFF)
                                elif bi == 2:
                                    comb["reg_wr_data"] = (mosi_next << 16) | (self._spi_word_buf & 0xFFFF)
                                else:
                                    comb["reg_wr_data"] = (mosi_next << 24) | (self._spi_word_buf & 0xFFFFFF)
                        elif self._spi_cmd == 0b10 and self._spi_byte_idx == 3:
                            wdata = (mosi_next << 24) | (self._spi_word_buf & 0xFFFFFF)
                            sel = (self._spi_addr >> 4) & 0x3
                            if sel == 0b00:
                                comb["c0_imem_wr_en"] = True
                                comb["c0_imem_wr_addr"] = self.core_mem_addr[0] & 0x1FF
                                comb["c0_imem_wr_data"] = wdata
                            elif sel == 0b10:
                                comb["c1_imem_wr_en"] = True
                                comb["c1_imem_wr_addr"] = self.core_mem_addr[1] & 0x1FF
                                comb["c1_imem_wr_data"] = wdata
                            elif sel == 0b01 and not trace_busy_now:
                                comb["trace_wr_en"] = True
                                comb["trace_wr_addr"] = self.trace_rd_addr & 0x1FF
                                comb["trace_wr_data"] = wdata
                        elif self._spi_cmd == 0b11 and self._spi_byte_idx == 1:
                            if (self._spi_addr & 0x3) == 0b00:
                                comb["c0_tx_push"] = True
                                comb["c0_tx_wdata"] = (mosi_next << 8) | (self._spi_word_buf & 0xFF)
                            elif (self._spi_addr & 0x3) == 0b01:
                                comb["c1_tx_push"] = True
                                comb["c1_tx_wdata"] = (mosi_next << 8) | (self._spi_word_buf & 0xFF)
                        elif self._spi_cmd == 0b11 and (self._spi_addr & 0x3) == 0b10 and self._spi_byte_idx == 3:
                            comb["next_trace_val"] = self._trace_rd_data_mux()

            if falling_sclk:
                if (
                    self._spi_bit_cnt == 0
                    and self._spi_header_done
                    and (self._spi_cmd == 0b00 or (self._spi_cmd == 0b11 and (self._spi_addr & 0x3) == 0b10))
                ):
                    next_miso_shift = (self._spi_word_buf >> (8 * self._spi_byte_idx)) & 0xFF
                    next_miso_bit = (next_miso_shift >> 7) & 1
                else:
                    next_miso_shift = (next_miso_shift << 1) & 0xFF
                    next_miso_bit = (next_miso_shift >> 7) & 1

        if comb["reg_wr_commit"]:
            rwa = comb["reg_wr_addr"]
            rwd = comb["reg_wr_data"]
            if rwa == RegAddr.CORE0_TX_FIFO:
                comb["c0_tx_push"] = True
                comb["c0_tx_wdata"] = rwd & 0xFFFF
            elif rwa == RegAddr.CORE1_TX_FIFO:
                comb["c1_tx_push"] = True
                comb["c1_tx_wdata"] = rwd & 0xFFFF
            elif rwa == RegAddr.SYS_CTRL:
                comb["c0_sw_rst"] = bool(rwd & 0x04)
                comb["c1_sw_rst"] = bool(rwd & 0x08)
                comb["dbg_step_c0"] = bool(rwd & 0x40)
                comb["dbg_step_c1"] = bool(rwd & 0x80)
            elif rwa == RegAddr.IRQ_FLAGS:
                comb["irq_clr_mask"] = rwd & 0xFF
            elif rwa == RegAddr.TRACE_DATA and not self._trace_busy():
                comb["trace_wr_en"] = True
                comb["trace_wr_addr"] = self.trace_rd_addr & 0x1FF
                comb["trace_wr_data"] = rwd & 0xFFFF_FFFF
            elif rwa == RegAddr.ASSERT_STATUS:
                comb["assert_status_wr_en"] = True
                comb["assert_status_wdata"] = rwd & 0xFFFF
            elif rwa == RegAddr.ASSERT_SEL_CFG:
                comb["assert_sel_cfg_wr_en"] = True
                comb["assert_cfg_wdata"] = rwd & 0xFFFF_FFFF
            elif rwa == RegAddr.ASSERT_THRESH:
                comb["assert_thresh_wr_en"] = True
                comb["assert_cfg_wdata"] = rwd & 0xFFFF_FFFF
            elif rwa == RegAddr.PRNG_SEED:
                comb["prng_seed_wr_en"] = True
                comb["prng_seed_wdata"] = rwd & 0xFFFF_FFFF
            elif rwa == RegAddr.CORE0_CRC_VAL:
                comb["c0_crc_res_wr_en"] = True
                comb["crc_res_wdata"] = rwd & 0xFFFF_FFFF
            elif rwa == RegAddr.CORE1_CRC_VAL:
                comb["c1_crc_res_wr_en"] = True
                comb["crc_res_wdata"] = rwd & 0xFFFF_FFFF

        comb["miso_bit_out"] = self._spi_miso_bit
        comb["next_miso_bit"] = next_miso_bit
        comb["next_miso_shift"] = next_miso_shift
        comb["raw_cs_n"] = raw_cs_n
        comb["raw_sclk"] = raw_sclk
        comb["raw_mosi"] = raw_mosi
        comb["cs_n_s"] = cs_n_s
        comb["rising_sclk"] = rising_sclk
        comb["mosi_next"] = mosi_next
        return comb

    def step(self, ui_in: int = 0, uio_in: int = 0, rst_n: int = 1, ena: int = 1) -> int:
        """Advance the entire ASIC by 1 rising clock edge."""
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

        # Pre-edge snapshot of SPI synchronizers & state
        prev_cs_n_before = self._spi_prev_cs_n
        sclk_s_before = self._spi_sclk_sync[1]
        comb = self._eval_and_step_spi(ui_in)

        # Build 24-bit physical input vector from 2-FF synchronized external pads
        sync_ui_in = self._ui_in_sync[1]
        sync_uio_in = self._uio_in_sync[1]
        ext_trig_sync = (sync_ui_in >> 3) & 1
        ext_bus = ((sync_ui_in & 0xFF) << 16) | ((self.uo_out & 0xFF) << 8) | (sync_uio_in & 0xFF)

        c0_m_reg, c0_v_reg, c0_oe_reg = self.cores[0].get_effective_outputs()
        c0_oe_mask_reg = self.cores[0].pin_oe_mask
        c0_eff_reg_oe = self.cores[0].get_effective_reg_oe()
        c1_m_reg, c1_v_reg, c1_oe_reg = self.cores[1].get_effective_outputs()
        c1_oe_mask_reg = self.cores[1].pin_oe_mask
        c1_eff_reg_oe = self.cores[1].get_effective_reg_oe()

        c1_in_bus = ((ext_bus & ~c0_m_reg) | (c0_v_reg & c0_m_reg)) if (self.xbar_ctrl & 0x01) else ext_bus
        c0_in_bus = ((ext_bus & ~c1_m_reg) | (c1_v_reg & c1_m_reg)) if (self.xbar_ctrl & 0x02) else ext_bus

        # Snapshot pre-edge FIFO, enable, alert & trace state for dual-core symmetry
        c0_en_now = self.core_en[0]
        c1_en_now = self.core_en[1]
        c0_tx_full_now = len(self.cores[0].tx_fifo) >= 4
        c1_tx_full_now = len(self.cores[1].tx_fifo) >= 4
        c0_rx_empty_now = len(self.cores[0].rx_fifo) == 0
        c1_rx_empty_now = len(self.cores[1].rx_fifo) == 0
        c0_rx_front_now = self.cores[0].rx_fifo[0] if self.cores[0].rx_fifo else 0
        c1_rx_front_now = self.cores[1].rx_fifo[0] if self.cores[1].rx_fifo else 0
        pre_c0_brkpt = self.cores[0].brkpt_hit
        pre_c1_brkpt = self.cores[1].brkpt_hit
        pre_c0_parity = self.cores[0].sram_parity_err
        pre_c1_parity = self.cores[1].sram_parity_err
        pre_trace_full = self._trace_full_q
        pre_trace_busy = self._trace_busy()
        pre_trace_bus = (((self.uo_out >> 2) & 0x3F) << 10) | (((sync_ui_in >> 4) & 0x3) << 8) | (sync_uio_in & 0xFF)
        pre_assert_bus = pre_trace_bus
        pre_drive_fight = 1 if (self._ext_drive_fight_q or self._int_mask_overlap_q) else 0
        pre_c0_err_byte = (pre_drive_fight << 7) | ((self._core_dbg_status_16(0) >> 9) & 0x7F)
        pre_c1_err_byte = (pre_drive_fight << 7) | ((self._core_dbg_status_16(1) >> 9) & 0x7F)
        pre_prng_val = self.prng_val & 0xFFFF_FFFF
        pre_assert_irq_out = bool(self._assert_sticky & ((self.assert_ctrl >> 8) & 0x3))
        pre_assert_halt_cores = self._assert_halt_cores_q
        pre_assert_arm_fault = self._assert_arm_fault_q
        pre_assert_hiz_active = bool(self._assert_sticky & ((self.assert_ctrl >> 10) & 0x3))

        trace_mode_now = self.wire_mem_cfg & 0x3
        trace_core_sel_now = (self.wire_mem_cfg >> 2) & 0x1
        pre_rpl_active = (
            self._trace_rpl_drv_en_q
            and bool(self.trace_ctrl & 1)
            and (trace_mode_now == 1)
            and (not self._trace_full_q)
            and (not self._trace_hw_clear_busy_q)
        )
        pre_rpl_oe = self._trace_rpl_oe_q
        pre_rpl_val = self._trace_rpl_val_q

        trace_base_act_pre = (
            bool(self.trace_ctrl & 1)
            and (not pre_trace_full)
            and (not self._trace_hw_clear_busy_q)
            and (not self._trace_clr_pulse)
            and (trace_mode_now == self._trace_prev_mode_q)
        )
        stream_tx_req_pre = trace_base_act_pre and (trace_mode_now == 2) and self._trace_stx_valid_q
        stream_tx_data_pre = (
            ((self._trace_stx_word_q >> 16) if self._trace_stx_hi_half_q else self._trace_stx_word_q) & 0xFFFF
        )
        stream_rx_req_pre = trace_base_act_pre and (trace_mode_now == 3)

        # Apply registered reflex ext_fault_arm (independent of core_clk_en)
        if pre_assert_arm_fault:
            for c_obj in self.cores:
                c_obj.plse.fault_armed = True
                c_obj.plse.tx_bit_idx = 0

        # Apply registered CRC_RESIDUE writes (`0x1C` / `0x34`)
        if comb.get("c0_crc_res_wr_en", False):
            self.cores[0].plse.crc_residue = comb["crc_res_wdata"] & 0xFFFF_FFFF
        if comb.get("c1_crc_res_wr_en", False):
            self.cores[1].plse.crc_residue = comb["crc_res_wdata"] & 0xFFFF_FFFF

        # Step both cores (commit chain_rx / stream_tx / stream_rx handshakes consistently with `pe_fifo`)
        c0_peer_tx_in = (c1_v_reg >> self.cores[1].out_base) & 1 if self.cores[1].out_base < 24 else 0
        c1_peer_tx_in = (c0_v_reg >> self.cores[0].out_base) & 1 if self.cores[0].out_base < 24 else 0

        act0 = self.cores[0].step(
            enabled=c0_en_now,
            sw_rst_eff=comb["c0_sw_rst"],
            raw_inputs=c0_in_bus,
            ext_trig_sync=ext_trig_sync,
            irq_flags=self.irq_flags,
            timestamp=self.timestamp,
            dbg_step=comb["dbg_step_c0"],
            cfg_chain_out_en=self.chain_01,
            peer_tx_full=c1_tx_full_now,
            imem_wr_en=comb["c0_imem_wr_en"],
            imem_wr_addr=comb["c0_imem_wr_addr"],
            imem_wr_data=comb["c0_imem_wr_data"],
            host_tx_push=comb["c0_tx_push"],
            host_tx_data=comb["c0_tx_wdata"],
            chain_rx_push=False,
            chain_rx_data=0,
            host_rx_pop=comb["c0_rx_pop"],
            peer_tx_in=c0_peer_tx_in,
            prng_lo_in=pre_prng_val & 0xFFFF,
        )
        act1 = self.cores[1].step(
            enabled=c1_en_now,
            sw_rst_eff=comb["c1_sw_rst"],
            raw_inputs=c1_in_bus,
            ext_trig_sync=ext_trig_sync,
            irq_flags=self.irq_flags,
            timestamp=self.timestamp,
            dbg_step=comb["dbg_step_c1"],
            cfg_chain_out_en=self.chain_10,
            peer_tx_full=c0_tx_full_now,
            imem_wr_en=comb["c1_imem_wr_en"],
            imem_wr_addr=comb["c1_imem_wr_addr"],
            imem_wr_data=comb["c1_imem_wr_data"],
            host_tx_push=comb["c1_tx_push"],
            host_tx_data=comb["c1_tx_wdata"],
            chain_rx_push=False,
            chain_rx_data=0,
            host_rx_pop=comb["c1_rx_pop"],
            peer_tx_in=c1_peer_tx_in,
            prng_lo_in=pre_prng_val & 0xFFFF,
        )

        # Evaluate STREAM_TX & STREAM_RX handshakes (`chain_rx > host_tx > stream_tx`, `host_rx_pop > stream_rx_pop`)
        c0_stream_tx_ack = (
            stream_tx_req_pre
            and (trace_core_sel_now == 0)
            and (not c0_tx_full_now)
            and (not comb["c0_tx_push"])
            and (not act1.chain_push)
        )
        c1_stream_tx_ack = (
            stream_tx_req_pre
            and (trace_core_sel_now == 1)
            and (not c1_tx_full_now)
            and (not comb["c1_tx_push"])
            and (not act0.chain_push)
        )
        stream_tx_ack = c1_stream_tx_ack if trace_core_sel_now else c0_stream_tx_ack

        c0_stream_rx_ack = (
            stream_rx_req_pre
            and (trace_core_sel_now == 0)
            and (not c0_rx_empty_now)
            and (not comb["c0_rx_pop"])
        )
        c1_stream_rx_ack = (
            stream_rx_req_pre
            and (trace_core_sel_now == 1)
            and (not c1_rx_empty_now)
            and (not comb["c1_rx_pop"])
        )
        stream_rx_ack = c1_stream_rx_ack if trace_core_sel_now else c0_stream_rx_ack
        srx_rdata = c1_rx_front_now if trace_core_sel_now else c0_rx_front_now

        # Apply chain_rx and stream_tx TX FIFO pushes (respecting pre-edge `tx_fifo_full`)
        if not comb["c1_sw_rst"] and not c1_tx_full_now:
            if act0.chain_push and not comb["c1_tx_push"] and len(self.cores[1].tx_fifo) < 4:
                self.cores[1].tx_fifo.append(act0.chain_wdata & 0xFFFF)
            elif c1_stream_tx_ack and len(self.cores[1].tx_fifo) < 4:
                self.cores[1].tx_fifo.append(stream_tx_data_pre)
        if not comb["c0_sw_rst"] and not c0_tx_full_now:
            if act1.chain_push and not comb["c0_tx_push"] and len(self.cores[0].tx_fifo) < 4:
                self.cores[0].tx_fifo.append(act1.chain_wdata & 0xFFFF)
            elif c0_stream_tx_ack and len(self.cores[0].tx_fifo) < 4:
                self.cores[0].tx_fifo.append(stream_tx_data_pre)

        # Apply stream_rx pops AFTER `CoreModel.step()` so `rx_fifo` overflow check saw pre-edge full
        if c0_stream_rx_ack and (not comb["c0_sw_rst"]) and self.cores[0].rx_fifo:
            self.cores[0].rx_fifo.pop(0)
        if c1_stream_rx_ack and (not comb["c1_sw_rst"]) and self.cores[1].rx_fifo:
            self.cores[1].rx_fifo.pop(0)

        # Inter-core IRQ flags (`next_core_irq_flags` feeds STATUS_IRQ uo_out[1])
        next_core_irq = (self.irq_flags | act0.irq_set | act1.irq_set) & ~(act0.irq_clr | act1.irq_clr) & 0xFF
        next_irq_flags = next_core_irq & ~comb["irq_clr_mask"] & 0xFF

        # Crossbar output combining using pre-edge xbar_od_mask, REPLAY override & next outputs
        if comb["c0_sw_rst"]:
            m0, v0, oe0, oe_mask0 = c0_m_reg, c0_v_reg, c0_oe_reg, c0_oe_mask_reg
        else:
            m0, v0, oe0 = self.cores[0].get_effective_outputs()
            oe_mask0 = self.cores[0].pin_oe_mask
        if comb["c1_sw_rst"]:
            m1, v1, oe1, oe_mask1 = c1_m_reg, c1_v_reg, c1_oe_reg, c1_oe_mask_reg
        else:
            m1, v1, oe1 = self.cores[1].get_effective_outputs()
            oe_mask1 = self.cores[1].pin_oe_mask
        comb_val = (v0 & m0 & ~m1) | (v1 & m1)
        comb_oe = (oe0 & (oe_mask0 | m0) & ~m1) | (oe1 & (oe_mask1 | m1))

        # Evaluate & advance `pe_assert` (strictly registered pre-edge inputs)
        assert_freeze_la, assert_ext_trig_mask = self._eval_and_step_assert(
            assert_bus=pre_assert_bus,
            c0_eff_val=c0_v_reg & 0xFFFF,
            c1_eff_val=c1_v_reg & 0xFFFF,
            c0_err_byte=pre_c0_err_byte,
            c1_err_byte=pre_c1_err_byte,
            sw_rst_both=bool(comb["c0_sw_rst"] and comb["c1_sw_rst"]),
            sel_cfg_wr_en=comb["assert_sel_cfg_wr_en"],
            thresh_wr_en=comb["assert_thresh_wr_en"],
            cfg_wdata=comb["assert_cfg_wdata"],
            status_wr_en=comb["assert_status_wr_en"],
            status_wdata=comb["assert_status_wdata"],
        )

        new_uo = ((comb_val >> 8) | ((assert_ext_trig_mask & 0x3F) << 2)) & 0xFC
        if (
            next_core_irq != 0
            or pre_c0_brkpt
            or pre_c1_brkpt
            or pre_c0_parity
            or pre_c1_parity
            or pre_trace_full
            or pre_assert_irq_out
        ):
            new_uo |= 0x02
        new_uo |= comb["next_miso_bit"] & 0x01

        new_uio_out = pre_rpl_val if pre_rpl_active else (comb_val & 0xFF)
        new_uio_oe = pre_rpl_oe if pre_rpl_active else (comb_oe & 0xFF)

        for p in range(8):
            if (self.xbar_od_mask >> p) & 1:
                if (new_uio_out >> p) & 1:
                    new_uio_oe &= ~(1 << p)
                new_uio_out &= ~(1 << p)

        if pre_assert_hiz_active:
            new_uio_oe = 0

        if self.xbar_ctrl & 0x08:  # BYPASS_PADS
            new_uio_oe = 0
            new_uo &= 0x03

        # (d') Strictly registered per-pin push-pull drive-fight & internal mask-overlap update
        df_hit = False
        new_df_cnt = [0] * 8
        for p in range(8):
            bit_oe = (self.uio_oe >> p) & 1
            bit_out = (self.uio_out >> p) & 1
            bit_in = (sync_uio_in >> p) & 1
            pin_static = (bit_oe == ((self._prev_uio_oe_q >> p) & 1)) and (
                bit_out == ((self._prev_uio_out_q >> p) & 1)
            )
            pin_pp_mm = (bit_oe == 1) and (((self.xbar_od_mask >> p) & 1) == 0) and (bit_out != bit_in)
            if pin_static and pin_pp_mm:
                if self._df_cnt_q[p] >= 5:
                    df_hit = True
                new_df_cnt[p] = 7 if self._df_cnt_q[p] == 7 else (self._df_cnt_q[p] + 1)
            else:
                new_df_cnt[p] = 0
        next_int_overlap = (
            ((c0_m_reg >> 10) & (c1_m_reg >> 10) & 0x3F) != 0
            or (c0_eff_reg_oe & c1_eff_reg_oe & (~self.xbar_od_mask & 0xFF)) != 0
        )

        # Advance Tri-Modal `pe_trace` + `u_sram_trace`
        replay_fuzz_step = self._step_pe_trace(
            comb=comb,
            pre_trace_bus=pre_trace_bus,
            pre_trace_busy=pre_trace_busy,
            act0=act0,
            act1=act1,
            stream_tx_ack=stream_tx_ack,
            stream_rx_ack=stream_rx_ack,
            srx_rdata=srx_rdata,
            ext_freeze_la=assert_freeze_la,
            prng_val=pre_prng_val,
        )

        # Advance 32-bit Galois LFSR PRNG (`seed_wr_en` takes priority over `step_en`)
        if comb["prng_seed_wr_en"]:
            sd = comb["prng_seed_wdata"] & 0xFFFF_FFFF
            self.prng_val = 0xACE1_1337 if sd == 0 else sd
        elif act0.prng_step or act1.prng_step or replay_fuzz_step:
            lfsr_next = (pre_prng_val >> 1) ^ (0xE000_0200 if (pre_prng_val & 1) else 0)
            self.prng_val = lfsr_next & 0xFFFF_FFFF

        # Commit Host SPI sequential state (clear 1-cycle control pulses before new SPI/write_reg commit)
        self._spi_cs_n_sync = [comb["raw_cs_n"], self._spi_cs_n_sync[0]]
        self._spi_sclk_sync = [comb["raw_sclk"], self._spi_sclk_sync[0]]
        self._spi_mosi_sync = [comb["raw_mosi"], self._spi_mosi_sync[0]]
        self._spi_prev_cs_n = comb["cs_n_s"]
        self._spi_prev_sclk = sclk_s_before
        self._spi_miso_bit = comb["next_miso_bit"]
        self._spi_miso_shift = comb["next_miso_shift"]
        self._trace_hw_clear_go_pulse = False
        self._trace_ctrl_wr_pulse = False
        self._trace_clr_pulse = False
        self._trace_rd_addr_wr_pulse = False

        if act0.xbar_od_lsb_wr:
            self.xbar_od_mask = (self.xbar_od_mask & 0xE0) | (act0.xbar_od_lsb_val & 0x1F)
        if act1.xbar_od_lsb_wr:
            self.xbar_od_mask = (self.xbar_od_mask & 0xE0) | (act1.xbar_od_lsb_val & 0x1F)

        if comb["cs_n_s"] == 1:
            self._spi_bit_cnt = 0
            self._spi_header_done = False
            self._spi_byte_idx = 0
            self._spi_trace_need_pop = False
            self._spi_word_buf = 0
        else:
            if prev_cs_n_before == 1:
                self._spi_bit_cnt = 0
                self._spi_header_done = False
                self._spi_byte_idx = 0
                self._spi_trace_need_pop = False
            elif comb["rising_sclk"]:
                mb = comb["mosi_next"]
                self._spi_mosi_shift = mb

                if (
                    self._spi_header_done
                    and self._spi_bit_cnt == 0
                    and self._spi_cmd == 0b11
                    and (self._spi_addr & 0x3) == 0b10
                    and self._spi_trace_need_pop
                ):
                    self._spi_trace_need_pop = False
                    if not pre_trace_busy:
                        self.trace_rd_addr = (self.trace_rd_addr + 1) & 0x1FF

                if self._spi_bit_cnt == 7:
                    self._spi_bit_cnt = 0
                    if not self._spi_header_done:
                        self._spi_header_done = True
                        self._spi_byte_idx = 0
                        self._spi_cmd = (mb >> 6) & 0x3
                        self._spi_addr = mb & 0x3F
                        if self._spi_cmd == 0b00:
                            self._spi_word_buf = comb["hdr_read_val"]
                            if self._spi_addr == RegAddr.TRACE_RD_DATA and not pre_trace_busy:
                                self.trace_rd_addr = (self.trace_rd_addr + 1) & 0x1FF
                            elif self._spi_addr == RegAddr.CORE0_FSM_PORT:
                                self.core_mem_addr[0] = (self.core_mem_addr[0] + 1) & 0x1FF
                            elif self._spi_addr == RegAddr.CORE1_FSM_PORT:
                                self.core_mem_addr[1] = (self.core_mem_addr[1] + 1) & 0x1FF
                        elif self._spi_cmd == 0b11 and (self._spi_addr & 0x3) == 0b10:
                            self._spi_word_buf = comb["hdr_trace_val"]
                            if not pre_trace_busy:
                                self.trace_rd_addr = (self.trace_rd_addr + 1) & 0x1FF
                    else:
                        if self._spi_cmd == 0b00:
                            self._spi_byte_idx = (self._spi_byte_idx + 1) & 0x3
                        elif self._spi_cmd == 0b01:
                            max_b = REG_WIDTH_BYTES.get(self._spi_addr, 1) - 1
                            if self._spi_byte_idx == max_b:
                                self._spi_byte_idx = 0
                            else:
                                shift = 8 * self._spi_byte_idx
                                self._spi_word_buf = (self._spi_word_buf & ~(0xFF << shift)) | (mb << shift)
                                self._spi_byte_idx = (self._spi_byte_idx + 1) & 0x3
                        elif self._spi_cmd == 0b10:
                            if self._spi_byte_idx == 3:
                                self._spi_byte_idx = 0
                                sel = (self._spi_addr >> 4) & 0x3
                                if sel == 0b00:
                                    self.core_mem_addr[0] = (self.core_mem_addr[0] + 1) & 0x1FF
                                elif sel == 0b10:
                                    self.core_mem_addr[1] = (self.core_mem_addr[1] + 1) & 0x1FF
                                elif sel == 0b01 and not pre_trace_busy:
                                    self.trace_rd_addr = (self.trace_rd_addr + 1) & 0x1FF
                            else:
                                shift = 8 * self._spi_byte_idx
                                self._spi_word_buf = (self._spi_word_buf & ~(0xFF << shift)) | (mb << shift)
                                self._spi_byte_idx = (self._spi_byte_idx + 1) & 0x3
                        elif self._spi_cmd == 0b11:
                            if (self._spi_addr & 0x3) == 0b10:
                                if self._spi_byte_idx == 3:
                                    self._spi_byte_idx = 0
                                    self._spi_word_buf = comb["next_trace_val"]
                                    self._spi_trace_need_pop = True
                                else:
                                    self._spi_byte_idx = (self._spi_byte_idx + 1) & 0x3
                            else:
                                if self._spi_byte_idx == 1:
                                    self._spi_byte_idx = 0
                                else:
                                    self._spi_word_buf = (self._spi_word_buf & ~0xFF) | mb
                                    self._spi_byte_idx = 1
                else:
                    self._spi_bit_cnt = (self._spi_bit_cnt + 1) & 0x7

        if pre_assert_halt_cores:
            self.core_en[0] = False
            self.core_en[1] = False

        if comb["reg_wr_commit"]:
            rwa = comb["reg_wr_addr"]
            rwd = comb["reg_wr_data"]
            if rwa == RegAddr.TRACE_RD_ADDR:
                self.trace_rd_addr = rwd & 0x1FF
                self._trace_rd_addr_wr_pulse = True
            elif rwa == RegAddr.TRACE_DATA:
                if not pre_trace_busy:
                    self.trace_rd_addr = (self.trace_rd_addr + 1) & 0x1FF
            elif rwa not in (
                RegAddr.CORE0_TX_FIFO,
                RegAddr.CORE1_TX_FIFO,
                RegAddr.CORE0_CRC_VAL,
                RegAddr.CORE1_CRC_VAL,
                RegAddr.IRQ_FLAGS,
                RegAddr.ASSERT_STATUS,
                RegAddr.ASSERT_SEL_CFG,
                RegAddr.ASSERT_THRESH,
                RegAddr.PRNG_SEED,
            ):
                if rwa == RegAddr.SYS_CTRL:
                    self.core_en[0] = bool(rwd & 0x01)
                    self.core_en[1] = bool(rwd & 0x02)
                    self.chain_01 = bool(rwd & 0x10)
                    self.chain_10 = bool(rwd & 0x20)
                else:
                    self.write_reg(rwa, rwd)

        # Commit top-level registers
        self.irq_flags = next_irq_flags
        self.timestamp = (self.timestamp + 1) & 0xFFFF
        self._prev_uio_oe_q = self.uio_oe
        self._prev_uio_out_q = self.uio_out
        self._df_cnt_q = new_df_cnt
        self._ext_drive_fight_q = df_hit
        self._int_mask_overlap_q = next_int_overlap
        self.uo_out = new_uo
        self.uio_out = new_uio_out
        self.uio_oe = new_uio_oe
        self._ui_in_sync = [ui_in & 0xFF, self._ui_in_sync[0]]
        self._uio_in_sync = [uio_in & 0xFF, self._uio_in_sync[0]]
        self.cycle_count += 1
        return self.uo_out

    def get_pins(self) -> int:
        return self.uo_out

    def get_pin(self, name_or_idx: str | int, pullup_uio: int = 0xFF) -> int:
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
    """Render compact, self-documenting terminal ASCII waveforms for expect-tests."""
    if not signals:
        return ""
    length = len(next(iter(signals.values())))
    indices = list(range(0, length, step))
    cyc_labels = indices if cycles is None else [cycles[i] for i in indices]

    width = len(indices)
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
