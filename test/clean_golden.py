"""Clean-room cycle-accurate golden behavioral model for U-PLSE v3.6.

Authored strictly from docs/ARCHITECTURE.md (including Section 6.1-6.3, 7.4, & 7.5)
without inspecting any other repository source, test, assembler, or formal files.
Standard library only.
"""

from collections import deque
from dataclasses import dataclass, field


# ---------------------------------------------------------------------------
# Constants from docs/ARCHITECTURE.md
# ---------------------------------------------------------------------------

IMEM_DEPTH = 512
TRACE_DEPTH = 512
FIFO_DEPTH = 4
SKID_DEPTH = 2
NUM_PINS = 24
TRACE_BUSY_SENTINEL = 0xDEAD_BEEF

# Fetch FSM states
FETCH_IDLE = 0
FETCH_REFILL1 = 1
FETCH_REFILL2 = 2
FETCH_RUN = 3

# ISA v3.1 Opcodes ([15:12])
OP_JMP = 0b0000
OP_WAIT = 0b0001
OP_IN = 0b0010
OP_OUT = 0b0011
OP_PUSH_PULL = 0b0100
OP_MOV = 0b0101
OP_SET = 0b0110
OP_IRQ = 0b0111
OP_ALU = 0b1000
OP_TIME = 0b1001
OP_CDR_SYNC = 0b1010
OP_INJ_CTRL = 0b1011
OP_TRACE_TRIG = 0b1100

# Wire Memory modes (WIRE_MEM_CFG[1:0])
WM_CAPTURE = 0b00
WM_REPLAY = 0b01
WM_STREAM_TX = 0b10
WM_STREAM_RX = 0b11

# v3.6-ultra-lean (BUG-42): per-core 3-bit CRC residue preset LUT (PLSE_CRC_CTRL[2:0])
CRC_RESIDUE_PRESETS = (
    0x0000_0000,  # 000: CAN-15 / CAN-FD / I3C / BLE / custom inverted-FCS
    0x0000_0006,  # 001: USB-LS Token (CRC-5)
    0x0000_B001,  # 010: USB-LS Data (CRC-16)
    0x0000_F0B8,  # 011: HDLC / X.25 / PPP / CCITT (CRC-16)
    0xDEBB_20E3,  # 100: 10BASE-T Ethernet / IEEE 802.3 (CRC-32)
    0x0000_0000,  # 101: reserved
    0x0000_0000,  # 110: reserved
    0x0000_0000,  # 111: reserved
)


def _bitrev16(val: int) -> int:
    val &= 0xFFFF
    out = 0
    for i in range(16):
        if (val >> i) & 1:
            out |= 1 << (15 - i)
    return out


def _sign_ext7(val: int) -> int:
    val &= 0x7F
    return val - 128 if (val & 0x40) else val


def _odd_parity_ok(word32: int) -> bool:
    """Return True iff [31:0] has odd parity (bit[31] is odd parity over [30:0])."""
    return ((word32 & 0xFFFF_FFFF).bit_count() & 1) == 1


@dataclass
class CoreState:
    """Per-core architectural, fetch-pipeline, FIFO, and config registers."""

    core_id: int

    # Config registers (preserved across sw_rst, reset on rst_n=0 to Section 7.4.1 defaults)
    div_int: int = 1
    div_frac: int = 0
    wrap_target: int = 0
    jmp_pin: int = 0
    ss_oe_en: int = 0
    cdr_en: int = 0
    wrap_end: int = 0x001F
    cdr_phase_offs: int = 0
    shift_ctrl: int = 0x1210
    pin_base: int = 0x014A
    pin_side: int = 0x03FF
    pin_width: int = 0x11
    plse_cfg: int = 0
    plse_crc_poly: int = 0x8005_0000
    plse_crc_init: int = 0xFFFF_0000
    plse_crc_ctrl: int = 0x00
    plse_crc_val: int = 0xFFFF_0000
    plse_filt: int = 0
    plse_pat_match: int = 0
    fault_cfg: int = 0
    plse_fsm_lut: list[int] = field(default_factory=lambda: [0] * 24)

    # Core execution registers (cleared on sw_rst and rst_n=0)
    x: int = 0
    y: int = 0
    osr: int = 0
    isr: int = 0
    osr_shift_cnt: int = 16
    isr_shift_cnt: int = 0
    anchor: int = 0

    div_cnt: int = 0
    frac_acc: int = 0
    delay_cnt: int = 0
    exec_pending: bool = False
    exec_ir: int = 0

    # Fetch FSM + Registered SRAM + 2-word Skid FIFO
    fetch_state: int = FETCH_IDLE
    exec_pc: int = 0
    resume_pc_q: int = 0
    sram_addr_q: int = 0
    sram_ren_q: int = 0
    sram_rd_s1_q: int = 0
    sram_dout_q: int = 0
    sram_wen_q: int = 0
    sram_wdata_q: int = 0
    sram_men_q: int = 0
    skid_fifo: deque[int] = field(default_factory=lambda: deque(maxlen=SKID_DEPTH))
    ir_q: int = 0
    ir_valid_q: bool = False
    ir_parity_checked_q: bool = False

    # FIFOs (4 x 16-bit)
    tx_fifo: deque[int] = field(default_factory=lambda: deque(maxlen=FIFO_DEPTH))
    rx_fifo: deque[int] = field(default_factory=lambda: deque(maxlen=FIFO_DEPTH))

    # Pin outputs and ownership masks driven by this core (24-bit crossbar space)
    out_pins: int = 0
    out_mask: int = 0
    oe_pins: int = 0
    oe_mask: int = 0

    # Debug, Stall, & Fault state
    brkpt_hit: bool = False
    dbg_step_allow: bool = False
    stalled_out: bool = False
    stuff_err: bool = False
    line_err: bool = False
    sram_parity_err: bool = False
    rx_ovf: bool = False
    crc_mismatch: bool = False
    fault_armed: bool = False
    fault_flip_pending: bool = False
    fault_skip_pending: bool = False
    tx_bit_idx: int = 0
    raw_invert_q: bool = False

    # U-PLSE v3.6 PHY pipeline runtime state (Sections 4.2, 5.1-5.5, 7.4.3, 7.5)
    cur_bit_clks: int = 1
    deglitch_hist: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    pin_in_filt_q: int = 0
    crc_en_q: bool = False
    rx_crc_inv_q: bool = False
    crc_init_wr_pulse_q: bool = False
    crc_ctrl_wr_pulse_q: bool = False
    crc_ctrl_rst_pulse_q: bool = False
    plse_cfg_wr_pulse_q: bool = False
    fault_cfg_wr_pulse_q: bool = False

    tx_fsm_state_q: int = 0
    cur_sym_h2_q: int = 0
    tx_p_q: int = 0
    tx_n_q: int = 0
    tx_oe_q: int = 0
    tx_phase_cnt_q: int = 0
    tx_active_q: bool = False
    tx_force_raw_q: bool = False
    tx_stuff_cnt_q: int = 0
    tx_last_bit_q: int = 0
    tx_stuff_pending_q: bool = False
    tx_stuff_val_q: int = 0
    tx_stuff_active_q: bool = False

    rx_fsm_state_q: int = 0
    rx_phase_cnt_q: int = 0
    rx_prev_in_q: int = 0
    rx_cdr_armed_q: bool = False
    rx_h1_q: int = 0
    rx_mid_q: int = 0
    rx_h2_q: int = 0
    rx_stuff_cnt_q: int = 0
    rx_last_bit_q: int = 0
    rx_expect_stuff_q: bool = False
    rx_expect_val_q: int = 0

    # Edge-wait / IRQ-wait arming state
    wait_edge_armed_q: bool = False
    wait_edge_prev_q: int = 0
    irq_wait_armed: bool = False
    side_set_applied_for_ir: bool = False

    def reset_config_regs(self) -> None:
        self.div_int = 1
        self.div_frac = 0
        self.wrap_target = 0
        self.jmp_pin = 0
        self.ss_oe_en = 0
        self.cdr_en = 0
        self.wrap_end = 0x001F
        self.cdr_phase_offs = 0
        self.shift_ctrl = 0x1210
        self.pin_base = 0x014A if self.core_id == 0 else 0x1D8C
        self.pin_side = 0x03FF
        self.pin_width = 0x11
        self.plse_cfg = 0
        self.plse_crc_poly = 0x8005_0000
        self.plse_crc_init = 0xFFFF_0000
        self.plse_crc_ctrl = 0x00
        self.plse_crc_val = 0xFFFF_0000
        self.plse_filt = 0
        self.plse_pat_match = 0
        self.fault_cfg = 0
        self.plse_fsm_lut = [0] * 24

    def reset_exec_state(self) -> None:
        self.x = 0
        self.y = 0
        self.osr = 0
        self.isr = 0
        self.osr_shift_cnt = self.pull_th_eff
        self.isr_shift_cnt = 0
        self.anchor = 0
        self.div_cnt = 0
        self.frac_acc = 0
        self.delay_cnt = 0
        self.exec_pending = False
        self.exec_ir = 0
        self.fetch_state = FETCH_IDLE
        self.exec_pc = 0
        self.resume_pc_q = 0
        self.sram_addr_q = 0
        self.sram_ren_q = 0
        self.sram_rd_s1_q = 0
        self.sram_dout_q = 0
        self.sram_wen_q = 0
        self.sram_wdata_q = 0
        self.sram_men_q = 0
        self.skid_fifo.clear()
        self.ir_q = 0
        self.ir_valid_q = False
        self.ir_parity_checked_q = False
        self.tx_fifo.clear()
        self.rx_fifo.clear()
        self.out_pins = 0
        self.out_mask = 0
        self.oe_pins = 0
        self.oe_mask = 0
        self.brkpt_hit = False
        self.dbg_step_allow = False
        self.stalled_out = False
        self.stuff_err = False
        self.line_err = False
        self.sram_parity_err = False
        self.rx_ovf = False
        self.crc_mismatch = False
        self.fault_armed = bool((self.fault_cfg >> 7) & 1)
        self.fault_flip_pending = False
        self.fault_skip_pending = False
        self.tx_bit_idx = 0
        self.raw_invert_q = False
        self.wait_edge_armed_q = False
        self.wait_edge_prev_q = 0
        self.irq_wait_armed = False
        self.side_set_applied_for_ir = False
        self.plse_crc_val = self.plse_crc_init & 0xFFFF_FFFF

        self.deglitch_hist = [0, 0, 0, 0]
        self.pin_in_filt_q = 0
        # Section 7.4.4 & 7.5(2): hardware !rst_n and sw_rst clear internal crc_en_reg <= 0
        self.crc_en_q = False
        self.rx_crc_inv_q = False
        self.crc_init_wr_pulse_q = False
        self.crc_ctrl_wr_pulse_q = False
        self.crc_ctrl_rst_pulse_q = False
        self.plse_cfg_wr_pulse_q = False
        self.fault_cfg_wr_pulse_q = False

        self.tx_fsm_state_q = (self.plse_cfg >> 8) & 0x3
        self.cur_sym_h2_q = 0
        self.tx_p_q = 0
        self.tx_n_q = 0
        self.tx_oe_q = 0
        self.tx_phase_cnt_q = 0
        self.tx_active_q = False
        self.tx_force_raw_q = False
        self.tx_stuff_cnt_q = 0
        self.tx_last_bit_q = 0
        self.tx_stuff_pending_q = False
        self.tx_stuff_val_q = 0
        self.tx_stuff_active_q = False

        self.rx_fsm_state_q = (self.plse_cfg >> 12) & 0x3
        self.rx_phase_cnt_q = 0
        self.rx_prev_in_q = 0
        self.rx_cdr_armed_q = False
        self.rx_h1_q = 0
        self.rx_mid_q = 0
        self.rx_h2_q = 0
        self.rx_stuff_cnt_q = 0
        self.rx_last_bit_q = 0
        self.rx_expect_stuff_q = False
        self.rx_expect_val_q = 0

    def reset_all(self) -> None:
        self.reset_config_regs()
        self.reset_exec_state()

    def seq_next(self, pc: int) -> int:
        pc &= 0x1FF
        if pc == (self.wrap_end & 0x1FF):
            return self.wrap_target & 0x1FF
        return (pc + 1) & 0x1FF

    # Shift control field helpers
    @property
    def pull_th_eff(self) -> int:
        th = self.shift_ctrl & 0x1F
        return 16 if (th == 0 or th > 16) else th

    @property
    def push_th_eff(self) -> int:
        th = (self.shift_ctrl >> 5) & 0x1F
        return 16 if (th == 0 or th > 16) else th

    @property
    def autopull(self) -> bool:
        return bool((self.shift_ctrl >> 10) & 1)

    @property
    def autopush(self) -> bool:
        return bool((self.shift_ctrl >> 11) & 1)

    @property
    def out_dir(self) -> int:
        return (self.shift_ctrl >> 12) & 1

    @property
    def in_dir(self) -> int:
        return (self.shift_ctrl >> 13) & 1

    @property
    def ss_en(self) -> bool:
        return bool((self.shift_ctrl >> 14) & 1)

    @property
    def rx_destuff_en(self) -> bool:
        return bool((self.shift_ctrl >> 15) & 1)

    @property
    def out_base(self) -> int:
        return self.pin_base & 0x1F

    @property
    def set_base(self) -> int:
        return (self.pin_base >> 5) & 0x1F

    @property
    def in_base(self) -> int:
        return (self.pin_base >> 10) & 0x1F

    @property
    def ss_pin_a(self) -> int:
        return self.pin_side & 0x1F

    @property
    def ss_pin_b(self) -> int:
        return (self.pin_side >> 5) & 0x1F

    @property
    def ss_oe_pin(self) -> int:
        return (self.pin_side >> 10) & 0x1F

    @property
    def out_count(self) -> int:
        cnt = self.pin_width & 0xF
        return 1 if cnt == 0 else cnt

    @property
    def set_count(self) -> int:
        cnt = (self.pin_width >> 4) & 0xF
        return 1 if cnt == 0 else cnt

    def fetch_stall_flag(self, core_en: bool) -> int:
        return (
            1
            if (
                core_en
                and self.div_cnt == 0
                and self.delay_cnt == 0
                and (not self.exec_pending)
                and (not self.ir_valid_q)
            )
            else 0
        )

    def dbg_status(self, core_en: bool) -> int:
        return (
            (self.exec_pc & 0x1FF)
            | ((1 if self.brkpt_hit else 0) << 9)
            | ((1 if self.stuff_err else 0) << 10)
            | ((1 if self.line_err else 0) << 11)
            | ((1 if self.sram_parity_err else 0) << 12)
            | ((1 if self.rx_ovf else 0) << 13)
            | (self.fetch_stall_flag(core_en) << 14)
            | ((1 if self.crc_mismatch else 0) << 15)
        )

    @property
    def tx_fsm_en(self) -> bool:
        return bool(self.plse_cfg & 0x1)

    @property
    def stuff_n(self) -> int:
        return (self.plse_cfg >> 1) & 0x7

    @property
    def stuff_pol(self) -> int:
        return (self.plse_cfg >> 4) & 0x1

    @property
    def diff_out(self) -> bool:
        return bool((self.plse_cfg >> 5) & 0x1)

    @property
    def rx_fsm_en(self) -> bool:
        return bool((self.plse_cfg >> 6) & 0x1)

    @property
    def half_bit_en(self) -> bool:
        return bool((self.plse_cfg >> 7) & 0x1)

    @property
    def tx_init_state(self) -> int:
        return (self.plse_cfg >> 8) & 0x3

    @property
    def cdr_edge_mode(self) -> int:
        return (self.plse_cfg >> 10) & 0x3

    @property
    def rx_init_state(self) -> int:
        return (self.plse_cfg >> 12) & 0x3

    @property
    def shaping_active(self) -> bool:
        return self.tx_fsm_en or (self.stuff_n > 0) or self.diff_out

    def _plse_override_active(self) -> bool:
        return self.shaping_active and (self.tx_active_q or self.tx_force_raw_q)

    def eff_out_pins(self) -> int:
        if self._plse_override_active():
            out_p = self.out_pins
            p0 = self.out_base
            if p0 < NUM_PINS:
                if self.tx_p_q & 1:
                    out_p |= 1 << p0
                else:
                    out_p &= ~(1 << p0)
            if self.diff_out and (p0 + 1) < NUM_PINS:
                if self.tx_n_q & 1:
                    out_p |= 1 << (p0 + 1)
                else:
                    out_p &= ~(1 << (p0 + 1))
            return out_p
        if (not self.shaping_active) and self.raw_invert_q and self.out_base < NUM_PINS:
            return self.out_pins ^ (1 << self.out_base)
        return self.out_pins

    def eff_out_mask(self) -> int:
        out_m = self.out_mask
        if self._plse_override_active():
            p0 = self.out_base
            if p0 < NUM_PINS:
                out_m |= 1 << p0
            if self.diff_out and (p0 + 1) < NUM_PINS:
                out_m |= 1 << (p0 + 1)
        return out_m

    def eff_oe_pins(self) -> int:
        oe_p = self.oe_pins
        if self._plse_override_active():
            p0 = self.out_base
            if p0 < 8:
                if self.tx_oe_q & 1:
                    oe_p |= 1 << p0
                else:
                    oe_p &= ~(1 << p0)
            if self.diff_out and (p0 + 1) < 8:
                if self.tx_oe_q & 1:
                    oe_p |= 1 << (p0 + 1)
                else:
                    oe_p &= ~(1 << (p0 + 1))
        return oe_p

    def eff_oe_mask(self) -> int:
        oe_m = self.oe_mask
        if self._plse_override_active():
            p0 = self.out_base
            if p0 < 8:
                oe_m |= 1 << p0
            if self.diff_out and (p0 + 1) < 8:
                oe_m |= 1 << (p0 + 1)
        return oe_m

    @property
    def crc_val_out(self) -> int:
        crc_dir = (self.plse_crc_ctrl >> 7) & 1
        xorout_inv = (self.plse_crc_ctrl >> 3) & 1
        if crc_dir == 0 and xorout_inv == 1:
            return (~self.plse_crc_val) & 0xFFFF_FFFF
        return self.plse_crc_val & 0xFFFF_FFFF

    def has_err(self) -> bool:
        return self.stuff_err or self.line_err or self.sram_parity_err or self.rx_ovf or self.crc_mismatch


@dataclass
class AssertRuleState:
    """Per-rule configuration and runtime state for pe_assert (Section 6.2)."""

    sel_cfg: int = 0
    thresh: int = 0
    armed_q: bool = False
    cnt_q: int = 0
    prev_valid_q: bool = False
    prev_a_q: int = 0
    prev_b_q: int = 0
    miter_pipe_q: int = 0

    def reset_runtime(self) -> None:
        self.armed_q = False
        self.cnt_q = 0
        self.prev_valid_q = False
        self.prev_a_q = 0
        self.prev_b_q = 0
        self.miter_pipe_q = 0

    def reset_all(self) -> None:
        self.sel_cfg = 0
        self.thresh = 0
        self.reset_runtime()


class CleanEmulatorModel:
    """Clean-room cycle-accurate behavioral model of U-PLSE v3.6-min (7ce2d3f)."""

    def __init__(self) -> None:
        self.imem: list[list[int]] = [[0] * IMEM_DEPTH, [0] * IMEM_DEPTH]
        self.trace_sram: list[int] = [0] * TRACE_DEPTH
        self.cores: list[CoreState] = [CoreState(0), CoreState(1)]
        self.assert_rules: list[AssertRuleState] = [AssertRuleState() for _ in range(2)]
        self.reset()

    def reset(self) -> None:
        """Assert hardware reset state (rst_sync_ff=0, sequential FFs reset; SRAM arrays retained)."""
        self.rst_sync_ff = 0
        self._apply_hw_reset_state()

    def _apply_hw_reset_state(self) -> None:
        # External 2-FF input synchronizers
        self.ext_ui_sync0 = 0
        self.ext_ui_sync1 = 0
        self.ext_uio_sync0 = 0
        self.ext_uio_sync1 = 0

        # Host SPI 2-FF CDC synchronizers & edge-detect FFs
        self.cs_n_sync0 = 1
        self.cs_n_sync1 = 1
        self.cs_n_prev = 1
        self.sclk_sync0 = 0
        self.sclk_sync1 = 0
        self.sclk_prev = 0
        self.mosi_sync0 = 0
        self.mosi_sync1 = 0

        # Host SPI protocol state
        self.spi_bit_cnt = 0
        self.spi_byte_cnt = 0
        self.spi_rx_shift = 0
        self.spi_cmd = 0
        self.spi_addr = 0
        self.spi_rdata = 0
        self.spi_wbuf = 0
        self.spi_miso_shift = 0
        self.spi_trace_pending = False
        self.miso_out_q = 0

        # Trace SRAM registered read/write interface & pe_trace Tri-Modal state
        self.trace_sram_ren_q = 0
        self.trace_sram_rd_s1_q = 0
        self.trace_sram_wen_q = 0
        self.trace_sram_wdata_q = 0
        self.trace_sram_men_q = 0
        self.trace_sram_addr_q = 0
        self.trace_sram_dout_q = 0
        self.trace_rd_buf_q = 0
        self.trace_host_rd_s1_q = False
        self.trace_post_wr_fetch_q = False
        self.hw_clear_go_pulse_q = False
        self.trace_ctrl_wr_pulse_q = False
        self.trace_clr_pulse_q = False
        self.trace_rd_addr_wr_pulse_q = False

        # Global control, status, crossbar, wire-memory, trace & v3.5 registers (Section 7.4.1)
        self.c0_en = False
        self.c1_en = False
        self.chain_01 = False
        self.chain_10 = False
        self.irq_flags = 0
        self.xbar_ctrl = 0
        self.xbar_od_mask = 0
        self.wire_mem_cfg = 0
        self.trace_ctrl = 0
        self.trace_wr_ptr = 0
        self.trace_full = False
        self.trace_wrapped = False
        self.trace_armed = False
        self.trace_triggered = False
        self.hw_clear_busy = False
        self.hw_clear_idx = 0
        self.trace_trig_mask = 0xFFFF
        self.trace_trig_val = 0
        self.trace_rd_addr = 0
        self.core_mem_addr = [0, 0]

        # T3.4b pe_trace CAPTURE / REPLAY / STREAM internal state
        self.cap_seen_baseline = False
        self.cap_prev_bus_q = 0
        self.cap_delta_cnt_q = 0
        self.cap_post_rem_q = 0
        self.prev_trace_mode_q = WM_CAPTURE
        self.trace_skid_fifo: deque[int] = deque(maxlen=SKID_DEPTH)
        self.replay_drv_en_q = False
        self.replay_oe_q = 0
        self.replay_val_q = 0
        self.rpl_hold_cnt_q = 0
        self.rpl_fetch_idx = 0
        self.rpl_consumed = 0
        self.stx_word_valid_q = False
        self.stx_word_q = 0
        self.stx_hi = 0
        self.stx_words_done = 0
        self.stx_fetch_idx = 0
        self.srx_hi = 0
        self.srx_lo_buf = 0
        self.srx_words_done = 0

        # v3.5/v3.6 additional registers (0x23..0x27, 0x3B..0x3F)
        self.stream_len = 0
        self.assert_ctrl = 0
        self.assert_sticky_q = 0
        self.assert_viol_cnt_q = 0
        self.assert_log = 0
        self.assert_log_locked_q = False
        self.assert_idx = 0x3C
        for rule in self.assert_rules:
            rule.reset_all()
        self.prng_seed = 0xACE1_1337
        self.plse_bit_clks = [1, 1]

        # Global 16-bit timestamp
        self.timestamp = 0

        # Registered pad outputs
        self.uo_out = 0
        self.uio_out = 0
        self.uio_oe = 0

        for core in self.cores:
            core.reset_all()

    # ------------------------------------------------------------------
    # Read-only inspection getters
    # ------------------------------------------------------------------
    def get_pc(self, core_id: int) -> int:
        if core_id not in (0, 1):
            raise ValueError(f"Invalid core_id: {core_id}")
        return self.cores[core_id].exec_pc & 0x1FF

    def get_sys_status(self) -> int:
        c0 = self.cores[0]
        c1 = self.cores[1]
        c0_stall = 1 if c0.stalled_out else 0
        c1_stall = 1 if c1.stalled_out else 0
        c0_run = 1 if (self.c0_en and not c0_stall) else 0
        c1_run = 1 if (self.c1_en and not c1_stall) else 0

        c0_tx_empty = 1 if len(c0.tx_fifo) == 0 else 0
        c0_tx_full = 1 if len(c0.tx_fifo) == FIFO_DEPTH else 0
        c0_rx_empty = 1 if len(c0.rx_fifo) == 0 else 0
        c0_rx_full = 1 if len(c0.rx_fifo) == FIFO_DEPTH else 0

        c1_tx_empty = 1 if len(c1.tx_fifo) == 0 else 0
        c1_tx_full = 1 if len(c1.tx_fifo) == FIFO_DEPTH else 0
        c1_rx_empty = 1 if len(c1.rx_fifo) == 0 else 0
        c1_rx_full = 1 if len(c1.rx_fifo) == FIFO_DEPTH else 0

        any_err = 1 if (c0.has_err() or c1.has_err()) else 0
        return (
            c0_run
            | (c1_run << 1)
            | (c0_stall << 2)
            | (c1_stall << 3)
            | (c0_tx_empty << 4)
            | (c0_tx_full << 5)
            | (c0_rx_empty << 6)
            | (c0_rx_full << 7)
            | (c1_tx_empty << 8)
            | (c1_tx_full << 9)
            | (c1_rx_empty << 10)
            | (c1_rx_full << 11)
            | ((1 if self.trace_armed else 0) << 12)
            | ((1 if self.trace_full else 0) << 13)
            | ((1 if self.trace_wrapped else 0) << 14)
            | (any_err << 15)
        )

    def get_dbg_status(self, core_id: int) -> int:
        if core_id not in (0, 1):
            raise ValueError(f"Invalid core_id: {core_id}")
        en = self.c0_en if core_id == 0 else self.c1_en
        return self.cores[core_id].dbg_status(en)

    # ------------------------------------------------------------------
    # Single rising-edge simulation step
    # ------------------------------------------------------------------
    def step(
        self,
        ui_in: int = 0x01,
        uio_in: int = 0x00,
        rst_n: int = 1,
        ena: int = 1,
    ) -> tuple[int, int, int]:
        ui_in &= 0xFF
        uio_in &= 0xFF
        rst_n &= 1
        ena &= 1

        # Async-assert reset (independent of ena)
        if rst_n == 0:
            self.reset()
            return (self.uo_out, self.uio_out, self.uio_oe)

        # Section 7.4.1: rst_sync_pipe shifts on every posedge clk independent of ena
        rst_sync_n = (self.rst_sync_ff >> 1) & 1
        self.rst_sync_ff = ((self.rst_sync_ff << 1) | 1) & 0x3

        # Under ena == 0, all functional flops and SRAM .A_MEN freeze
        if ena == 0:
            return (self.uo_out, self.uio_out, self.uio_oe)

        if rst_sync_n == 0:
            self._apply_hw_reset_state()
            return (self.uo_out, self.uio_out, self.uio_oe)

        return self._step_active(ui_in, uio_in)

    def _step_active(self, ui_in: int, uio_in: int) -> tuple[int, int, int]:
        # Capture pre-edge FF values
        prev_ext_ui_sync0 = self.ext_ui_sync0
        prev_ext_ui_sync1 = self.ext_ui_sync1
        prev_ext_uio_sync0 = self.ext_uio_sync0
        prev_ext_uio_sync1 = self.ext_uio_sync1

        prev_cs_n_sync0 = self.cs_n_sync0
        prev_cs_n_sync1 = self.cs_n_sync1
        prev_cs_n_prev = self.cs_n_prev
        prev_sclk_sync0 = self.sclk_sync0
        prev_sclk_sync1 = self.sclk_sync1
        prev_sclk_prev = self.sclk_prev
        prev_mosi_sync0 = self.mosi_sync0
        prev_mosi_sync1 = self.mosi_sync1

        # Snapshot pre-edge crossbar & pe_trace inputs
        c0_pre = self.cores[0]
        c1_pre = self.cores[1]
        c0_pre.cur_bit_clks = max(1, self.plse_bit_clks[0])
        c1_pre.cur_bit_clks = max(1, self.plse_bit_clks[1])
        pre_c0_out, pre_c0_omask = c0_pre.eff_out_pins(), c0_pre.eff_out_mask()
        pre_c0_oe, pre_c0_oemask = c0_pre.eff_oe_pins(), c0_pre.eff_oe_mask()
        pre_c1_out, pre_c1_omask = c1_pre.eff_out_pins(), c1_pre.eff_out_mask()
        pre_c1_oe, pre_c1_oemask = c1_pre.eff_oe_pins(), c1_pre.eff_oe_mask()
        pre_c0_err_byte = (c0_pre.dbg_status(self.c0_en) >> 9) & 0x7F
        pre_c1_err_byte = (c1_pre.dbg_status(self.c1_en) >> 9) & 0x7F
        pre_irq_flags = self.irq_flags
        pre_c0_brkpt = c0_pre.brkpt_hit
        pre_c1_brkpt = c1_pre.brkpt_hit
        pre_c0_parity_err = c0_pre.sram_parity_err
        pre_c1_parity_err = c1_pre.sram_parity_err
        pre_uo_out = self.uo_out
        pre_trace_ctrl = self.trace_ctrl
        pre_wire_mem_cfg = self.wire_mem_cfg
        pre_stream_len = self.stream_len
        pre_trace_full = self.trace_full
        pre_hw_clear_busy = self.hw_clear_busy
        pre_trace_busy = ((pre_trace_ctrl & 1) and not pre_trace_full) or pre_hw_clear_busy
        pre_hw_clear_go_pulse = self.hw_clear_go_pulse_q
        pre_trace_ctrl_wr_pulse = self.trace_ctrl_wr_pulse_q
        pre_trace_clr_pulse = self.trace_clr_pulse_q
        pre_trace_rd_addr_wr_pulse = self.trace_rd_addr_wr_pulse_q
        self.hw_clear_go_pulse_q = False
        self.trace_ctrl_wr_pulse_q = False
        self.trace_clr_pulse_q = False
        self.trace_rd_addr_wr_pulse_q = False
        pre_replay_drv_en = (
            self.replay_drv_en_q
            and bool(pre_trace_ctrl & 1)
            and ((pre_wire_mem_cfg & 0x3) == WM_REPLAY)
            and (not pre_trace_full)
            and (not pre_hw_clear_busy)
        )
        pre_replay_oe = self.replay_oe_q
        pre_replay_val = self.replay_val_q
        pre_xbar_ctrl = self.xbar_ctrl
        pre_xbar_od_mask = self.xbar_od_mask
        pre_prng = self.prng_seed & 0xFFFF_FFFF
        pre_assert_ctrl = self.assert_ctrl
        pre_assert_idx = self.assert_idx
        pre_assert_irq = ((self.assert_sticky_q & ((pre_assert_ctrl >> 8) & 0x3)) != 0)

        # Pre-edge u_sram_trace registered boundary
        prev_tr_ren = self.trace_sram_ren_q
        prev_tr_s1 = self.trace_sram_rd_s1_q
        prev_tr_dout = self.trace_sram_dout_q
        prev_tr_wen = self.trace_sram_wen_q
        prev_tr_men = self.trace_sram_men_q
        prev_tr_addr = self.trace_sram_addr_q
        prev_tr_wdata = self.trace_sram_wdata_q

        if prev_tr_wen and prev_tr_men:
            self.trace_sram[prev_tr_addr & 0x1FF] = prev_tr_wdata & 0xFFFF_FFFF
        next_tr_dout = (
            self.trace_sram[prev_tr_addr & 0x1FF] & 0xFFFF_FFFF
            if (prev_tr_ren and prev_tr_men)
            else prev_tr_dout
        )
        next_tr_s1 = prev_tr_ren

        # Update 2-FF synchronizers (SPEC-24: all 8 bits of ui_in and uio_in)
        self.ext_ui_sync0 = ui_in & 0xFF
        self.ext_ui_sync1 = prev_ext_ui_sync0
        self.ext_uio_sync0 = uio_in
        self.ext_uio_sync1 = prev_ext_uio_sync0

        self.cs_n_sync0 = ui_in & 1
        self.cs_n_sync1 = prev_cs_n_sync0
        self.cs_n_prev = prev_cs_n_sync1

        self.sclk_sync0 = (ui_in >> 1) & 1
        self.sclk_sync1 = prev_sclk_sync0
        self.sclk_prev = prev_sclk_sync1

        self.mosi_sync0 = (ui_in >> 2) & 1
        self.mosi_sync1 = prev_mosi_sync0

        # --------------------------------------------------------------
        # Host SPI Slave (combinational strobes fire on Cycle T;
        # registered CSR writes are staged in events["reg_wr"] for T+1)
        # --------------------------------------------------------------
        host_events = self._step_host_spi(
            cs_n=prev_cs_n_sync1,
            cs_n_prev=prev_cs_n_prev,
            sclk=prev_sclk_sync1,
            sclk_prev=prev_sclk_prev,
            mosi=prev_mosi_sync1,
            pre_trace_busy=pre_trace_busy,
            prev_tr_s1=prev_tr_s1,
            prev_tr_dout=prev_tr_dout,
        )

        # --------------------------------------------------------------
        # Core 0 & Core 1 execution + Fetch FSM
        # --------------------------------------------------------------
        sw_rst = [host_events["c0_sw_rst"], host_events["c1_sw_rst"]]
        dbg_step = [host_events["c0_dbg_step"], host_events["c1_dbg_step"]]
        imem_wr = host_events["imem_wr"]  # None or (core_id, addr, word32)
        host_tx_push = host_events["tx_push"]  # None or (core_id, word16)
        host_irq_clr = host_events["irq_host_clr"]  # uint8 mask

        # Commit pending registered SRAM IMEM write before core read/step
        for cid in (0, 1):
            core = self.cores[cid]
            if core.sram_wen_q and core.sram_men_q:
                self.imem[cid][core.sram_addr_q & 0x1FF] = core.sram_wdata_q & 0xFFFF_FFFF
            core.sram_wen_q = 0

        # Build synchronized input pin buses (using registered eff_reg_val/mask for loopback)
        pin_bus_c0 = self._build_core_pin_bus(
            0, prev_ext_ui_sync1, prev_ext_uio_sync1, pre_c1_out, pre_c1_omask, pre_xbar_ctrl
        )
        pin_bus_c1 = self._build_core_pin_bus(
            1, prev_ext_ui_sync1, prev_ext_uio_sync1, pre_c0_out, pre_c0_omask, pre_xbar_ctrl
        )
        pin_buses = [pin_bus_c0, pin_bus_c1]

        chain_pushes: list[tuple[int, int]] = []
        od_lsb_writes: list[int | None] = [None, None]
        trace_marks: list[bool] = [False, False]
        trace_cmds: list[int | None] = [None, None]
        prng_steps: list[bool] = [False, False]
        irq_sets = 0
        irq_clrs = 0
        pre_tx_full = [
            len(self.cores[0].tx_fifo) >= FIFO_DEPTH,
            len(self.cores[1].tx_fifo) >= FIFO_DEPTH,
        ]
        pre_rx_empty = [
            len(self.cores[0].rx_fifo) == 0,
            len(self.cores[1].rx_fifo) == 0,
        ]
        peer_tx_bits = [
            ((pre_c1_out >> c1_pre.out_base) & 1) if c1_pre.out_base < NUM_PINS else 0,
            ((pre_c0_out >> c0_pre.out_base) & 1) if c0_pre.out_base < NUM_PINS else 0,
        ]

        for cid in (0, 1):
            core = self.cores[cid]
            core_en = self.c0_en if cid == 0 else self.c1_en

            if sw_rst[cid]:
                core.reset_exec_state()
                continue

            filt_bus, plse_hold, plse_ctx = self._step_plse_pre_core(
                cid,
                raw_pin_bus=pin_buses[cid],
                peer_tx_bit=peer_tx_bits[cid],
                core_en=core_en,
                ext_trig_raw=(prev_ext_ui_sync1 >> 3) & 1,
            )

            # Host IMEM write takes priority on single-port SRAM
            if imem_wr is not None and imem_wr[0] == cid:
                _, waddr, wdata = imem_wr
                core.sram_addr_q = waddr & 0x1FF
                core.sram_wdata_q = wdata & 0xFFFF_FFFF
                core.sram_wen_q = 1
                core.sram_men_q = 1
                core.sram_ren_q = 0
                core.sram_rd_s1_q = 0
                self._step_plse_post_core(core, core_en=False, plse_ctx=plse_ctx, core_ev=None)
                continue

            if not core_en:
                # Section 3.2 & 7.4.2: pause state, preserve resume_pc_q (already tracks next PC/branch target),
                # return pe_fetch to FETCH_IDLE without overwriting resume_pc_q during refill.
                core.fetch_state = FETCH_IDLE
                core.sram_ren_q = 0
                core.sram_rd_s1_q = 0
                core.sram_men_q = 0
                core.skid_fifo.clear()
                core.ir_valid_q = False
                core.ir_parity_checked_q = False
                self._step_plse_post_core(core, core_en=False, plse_ctx=plse_ctx, core_ev=None)
                continue

            c_sets, c_clrs, c_chain, c_od, c_tmark, c_tcmd, c_prng_step, core_ev = self._step_core(
                cid,
                filt_bus,
                pre_peer_tx_full=pre_tx_full[1 - cid],
                pre_prng=pre_prng,
                plse_hold=plse_hold,
                plse_ctx=plse_ctx,
            )
            self._step_plse_post_core(core, core_en=True, plse_ctx=plse_ctx, core_ev=core_ev)
            irq_sets |= c_sets
            irq_clrs |= c_clrs
            if c_chain is not None:
                chain_pushes.append(c_chain)
            od_lsb_writes[cid] = c_od
            trace_marks[cid] = c_tmark
            trace_cmds[cid] = c_tcmd
            prng_steps[cid] = c_prng_step

            # Section 7.4.2 (SPEC-18): dbg_step_c* W1P clears brkpt_hit and latches
            # dbg_step_allow at posedge T (independent of div_cnt), so the halted
            # @BRKPT instruction executes starting on the next core_clk_en >= T+1.
            if dbg_step[cid]:
                core.brkpt_hit = False
                core.dbg_step_allow = True

        # Apply IRQ flag updates (core set/clr + combinational host W1C on Cycle T)
        next_core_irq_flags = (pre_irq_flags | irq_sets) & ~irq_clrs
        self.irq_flags = next_core_irq_flags & ~(host_irq_clr & 0xFF)

        # Core XBAR_OD_LSB writes (Host SPI XBAR_OD_MASK write applied below in priority order)
        if od_lsb_writes[1] is not None:
            self.xbar_od_mask = (self.xbar_od_mask & 0xE0) | (od_lsb_writes[1] & 0x1F)
        elif od_lsb_writes[0] is not None:
            self.xbar_od_mask = (self.xbar_od_mask & 0xE0) | (od_lsb_writes[0] & 0x1F)

        # --------------------------------------------------------------
        # Temporal Assertion & EQUIV Miter Monitor (pe_assert, T3.4c / v3.6)
        # Section 7.5(4): Unified assert_bus = trace_bus
        # --------------------------------------------------------------
        trace_bus = (
            ((pre_uo_out & 0xFC) << 8)
            | (((prev_ext_ui_sync1 >> 4) & 0x3) << 8)
            | (prev_ext_uio_sync1 & 0xFF)
        )
        assert_bus = trace_bus
        assert_freeze_la, assert_ext_trig_mask = self._step_pe_assert(
            assert_bus=assert_bus,
            c0_eff_reg_val=pre_c0_out & 0xFFFF,
            c1_eff_reg_val=pre_c1_out & 0xFFFF,
            c0_err_byte=pre_c0_err_byte,
            c1_err_byte=pre_c1_err_byte,
            pre_assert_ctrl=pre_assert_ctrl,
            pre_assert_idx=pre_assert_idx,
            sw_rst_both=sw_rst[0] and sw_rst[1],
            assert_status_wr=host_events["assert_status_wr"],
        )

        # --------------------------------------------------------------
        # Tri-Modal 2 KB Wire Memory (pe_trace) + FIFO Arbiter (T3.4b)
        # --------------------------------------------------------------
        chain_targets = {t_cid for t_cid, _ in chain_pushes}
        host_tx_target = host_tx_push[0] if host_tx_push is not None else None
        host_rx_pop_cid = host_events["rx_pop"]

        stream_tx_push, stream_rx_pop_cid, replay_fuzz_step = self._step_pe_trace(
            pre_trace_ctrl=pre_trace_ctrl,
            pre_wire_mem_cfg=pre_wire_mem_cfg,
            pre_stream_len=pre_stream_len,
            pre_trace_full=pre_trace_full,
            pre_hw_clear_busy=pre_hw_clear_busy,
            pre_trace_busy=pre_trace_busy,
            pre_hw_clear_go_pulse=pre_hw_clear_go_pulse,
            pre_trace_ctrl_wr_pulse=pre_trace_ctrl_wr_pulse,
            pre_trace_clr_pulse=pre_trace_clr_pulse,
            pre_trace_rd_addr_wr_pulse=pre_trace_rd_addr_wr_pulse,
            prev_tr_s1=prev_tr_s1,
            prev_tr_dout=prev_tr_dout,
            next_tr_s1=next_tr_s1,
            next_tr_dout=next_tr_dout,
            trace_bus=trace_bus,
            trace_marks=trace_marks,
            trace_cmds=trace_cmds,
            host_events=host_events,
            sw_rst=sw_rst,
            pre_tx_full=pre_tx_full,
            pre_rx_empty=pre_rx_empty,
            chain_targets=chain_targets,
            host_tx_target=host_tx_target,
            host_rx_pop_cid=host_rx_pop_cid,
            ext_freeze_la=assert_freeze_la,
            pre_prng=pre_prng,
        )

        # Section 7.4.4 (SPEC-22): Execute RX_FIFO pops at posedge T after cores evaluate pre-edge rx_fifo_full
        # Priority: host_rx_pop > stream_rx_pop
        if host_rx_pop_cid is not None and not sw_rst[host_rx_pop_cid] and len(self.cores[host_rx_pop_cid].rx_fifo) > 0:
            self.cores[host_rx_pop_cid].rx_fifo.popleft()
        if (
            stream_rx_pop_cid is not None
            and stream_rx_pop_cid != host_rx_pop_cid
            and not sw_rst[stream_rx_pop_cid]
            and len(self.cores[stream_rx_pop_cid].rx_fifo) > 0
        ):
            self.cores[stream_rx_pop_cid].rx_fifo.popleft()

        # Section 7.4.4: TX_FIFO write priority: chain_rx_push > host_tx_push > stream_tx_push
        for t_cid, t_val in chain_pushes:
            if len(self.cores[t_cid].tx_fifo) < FIFO_DEPTH:
                self.cores[t_cid].tx_fifo.append(t_val & 0xFFFF)
        if host_tx_push is not None:
            t_cid, t_val = host_tx_push
            if t_cid not in chain_targets and len(self.cores[t_cid].tx_fifo) < FIFO_DEPTH:
                self.cores[t_cid].tx_fifo.append(t_val & 0xFFFF)
        if stream_tx_push is not None:
            t_cid, t_val = stream_tx_push
            if (
                not sw_rst[t_cid]
                and t_cid not in chain_targets
                and host_tx_target != t_cid
                and len(self.cores[t_cid].tx_fifo) < FIFO_DEPTH
            ):
                self.cores[t_cid].tx_fifo.append(t_val & 0xFFFF)

        # --------------------------------------------------------------
        # Section 7.4.4 (SPEC-14): Registered pe_crossbar from post-step next_*
        # core outputs (pre-reset on sw_rst), pre-edge xbar_ctrl/od_mask,
        # pre-edge REPLAY outputs, and next_core_irq_flags + direct HOST_MISO.
        # --------------------------------------------------------------
        xb_c0_out = pre_c0_out if sw_rst[0] else c0_pre.eff_out_pins()
        xb_c0_omask = pre_c0_omask if sw_rst[0] else c0_pre.eff_out_mask()
        xb_c0_oe = pre_c0_oe if sw_rst[0] else c0_pre.eff_oe_pins()
        xb_c0_oemask = pre_c0_oemask if sw_rst[0] else c0_pre.eff_oe_mask()

        xb_c1_out = pre_c1_out if sw_rst[1] else c1_pre.eff_out_pins()
        xb_c1_omask = pre_c1_omask if sw_rst[1] else c1_pre.eff_out_mask()
        xb_c1_oe = pre_c1_oe if sw_rst[1] else c1_pre.eff_oe_pins()
        xb_c1_oemask = pre_c1_oemask if sw_rst[1] else c1_pre.eff_oe_mask()

        self._update_crossbar_outputs(
            c0_out=xb_c0_out,
            c0_omask=xb_c0_omask,
            c0_oe=xb_c0_oe,
            c0_oemask=xb_c0_oemask,
            c1_out=xb_c1_out,
            c1_omask=xb_c1_omask,
            c1_oe=xb_c1_oe,
            c1_oemask=xb_c1_oemask,
            next_core_irq_flags=next_core_irq_flags,
            c0_brkpt=pre_c0_brkpt,
            c1_brkpt=pre_c1_brkpt,
            c0_parity_err=pre_c0_parity_err,
            c1_parity_err=pre_c1_parity_err,
            trace_full=pre_trace_full,
            xbar_ctrl=pre_xbar_ctrl,
            xbar_od_mask=pre_xbar_od_mask,
            replay_drv_en=pre_replay_drv_en,
            replay_oe=pre_replay_oe,
            replay_val=pre_replay_val,
            assert_irq_out=pre_assert_irq,
            assert_ext_trig_mask=assert_ext_trig_mask,
        )

        # Section 6.3: Advance 32-bit Galois PRNG 1 step if any consumer fired
        # (placed before reg_wr so a PRNG_SEED write takes priority over step_en).
        if prng_steps[0] or prng_steps[1] or replay_fuzz_step:
            self._step_prng()

        # --------------------------------------------------------------
        # Section 7.4.2 (SPEC-17): Commit registered Host SPI CSR writes
        # at posedge T so they take effect starting on Cycle T+1.
        # --------------------------------------------------------------
        for reg_addr, reg_val in host_events["reg_wr"]:
            self._commit_registered_csr_write(reg_addr, reg_val)
        for inc_cid in host_events["mem_addr_inc"]:
            self.core_mem_addr[inc_cid] = (self.core_mem_addr[inc_cid] + 1) & 0x1FF

        # Section 7.4.3 (SPEC-19): Global 16-bit timestamp increments at posedge T
        # after cores observe pre-edge timestamp_q.
        self.timestamp = (self.timestamp + 1) & 0xFFFF

        return (self.uo_out, self.uio_out, self.uio_oe)

    # ------------------------------------------------------------------
    # Host SPI Slave + Register File (0x00..0x3F)
    # ------------------------------------------------------------------
    def _step_host_spi(
        self,
        cs_n: int,
        cs_n_prev: int,
        sclk: int,
        sclk_prev: int,
        mosi: int,
        pre_trace_busy: bool,
        prev_tr_s1: int,
        prev_tr_dout: int,
    ) -> dict:
        events: dict = {
            "c0_sw_rst": False,
            "c1_sw_rst": False,
            "c0_dbg_step": False,
            "c1_dbg_step": False,
            "imem_wr": None,
            "trace_sram_wr": None,
            "trace_rd_req": False,
            "tx_push": None,
            "rx_pop": None,
            "irq_host_clr": 0,
            "assert_status_wr": None,
            "reg_wr": [],
            "mem_addr_inc": [],
        }

        # Complete Trace SRAM read into spi_rdata once dout_q is valid
        if self.spi_trace_pending and prev_tr_s1:
            self.spi_rdata = prev_tr_dout & 0xFFFF_FFFF
            self.spi_trace_pending = False

        if cs_n == 1:
            self.spi_bit_cnt = 0
            self.spi_byte_cnt = 0
            self.spi_rx_shift = 0
            self.spi_wbuf = 0
            self.miso_out_q = 0
            return events

        # Section 7.4.2: On cs_n_s falling edge, miso_shift loads SYS_STATUS[7:0] & outputs bit[7]
        if cs_n_prev == 1 and cs_n == 0:
            self.spi_bit_cnt = 0
            self.spi_byte_cnt = 0
            self.spi_rx_shift = 0
            self.spi_wbuf = 0
            self.spi_miso_shift = self.get_sys_status() & 0xFF
            self.miso_out_q = (self.spi_miso_shift >> 7) & 1

        sclk_rising = (sclk == 1) and (sclk_prev == 0)
        sclk_falling = (sclk == 0) and (sclk_prev == 1)

        if sclk_rising:
            rx_byte = ((self.spi_rx_shift << 1) | mosi) & 0xFF
            self.spi_rx_shift = rx_byte

            if self.spi_bit_cnt == 7:
                self.spi_bit_cnt = 0
                if self.spi_byte_cnt == 0:
                    self.spi_cmd = (rx_byte >> 6) & 0x3
                    self.spi_addr = rx_byte & 0x3F
                    self.spi_byte_cnt = 1
                    self.spi_wbuf = 0

                    if self.spi_cmd == 0b00:
                        self._prepare_reg_read(self.spi_addr, events, pre_trace_busy)
                    elif self.spi_cmd == 0b11 and (self.spi_addr & 0x3) == 0b10:
                        self._start_trace_read(events, pre_trace_busy)
                else:
                    pbyte = self.spi_byte_cnt - 1
                    self.spi_byte_cnt += 1

                    if self.spi_cmd == 0b01:
                        width_bytes = self._reg_width_bytes(self.spi_addr)
                        lane = pbyte % width_bytes
                        self.spi_wbuf |= rx_byte << (8 * lane)
                        if lane == width_bytes - 1:
                            self._write_reg(self.spi_addr, self.spi_wbuf, events)
                            self.spi_wbuf = 0
                    elif self.spi_cmd == 0b10:
                        lane = pbyte & 0x3
                        self.spi_wbuf |= rx_byte << (8 * lane)
                        if lane == 3:
                            target_sel = (self.spi_addr >> 4) & 0x3
                            if target_sel in (0b00, 0b10):
                                cid = 0 if target_sel == 0b00 else 1
                                waddr = self.core_mem_addr[cid] & 0x1FF
                                events["imem_wr"] = (cid, waddr, self.spi_wbuf & 0xFFFF_FFFF)
                                events["mem_addr_inc"].append(cid)
                            elif target_sel == 0b01:
                                events["trace_sram_wr"] = self.spi_wbuf & 0xFFFF_FFFF
                            self.spi_wbuf = 0
                    elif self.spi_cmd == 0b11:
                        sub = self.spi_addr & 0x3
                        if sub in (0b00, 0b01):
                            lane = pbyte & 0x1
                            self.spi_wbuf |= rx_byte << (8 * lane)
                            if lane == 1:
                                events["tx_push"] = (sub, self.spi_wbuf & 0xFFFF)
                                self.spi_wbuf = 0
                        elif sub == 0b10:
                            if (pbyte & 0x3) == 3:
                                self._start_trace_read(events, pre_trace_busy)
            else:
                self.spi_bit_cnt += 1

        if sclk_falling:
            if self.spi_byte_cnt == 0:
                bit_pos = 7 - self.spi_bit_cnt
                self.miso_out_q = (self.spi_miso_shift >> bit_pos) & 1
            elif self.spi_cmd == 0b00 or (self.spi_cmd == 0b11 and (self.spi_addr & 0x3) == 0b10):
                pbyte = self.spi_byte_cnt - 1
                if self.spi_cmd == 0b00:
                    byte_val = (self.spi_rdata >> (8 * (pbyte & 0x3))) & 0xFF if pbyte < 4 else 0
                else:
                    byte_val = (self.spi_rdata >> (8 * (pbyte & 0x3))) & 0xFF
                bit_pos = 7 - self.spi_bit_cnt
                self.miso_out_q = (byte_val >> bit_pos) & 1
            else:
                self.miso_out_q = 0

        return events

    def _start_trace_read(self, events: dict, pre_trace_busy: bool) -> None:
        if pre_trace_busy:
            self.spi_rdata = TRACE_BUSY_SENTINEL
            self.spi_trace_pending = False
        else:
            self.spi_trace_pending = True
            events["trace_rd_req"] = True

    def _reg_width_bytes(self, addr: int) -> int:
        if addr in (0x00, 0x02, 0x03, 0x04, 0x06, 0x3C):
            return 1
        if addr in (0x0B, 0x19, 0x1A, 0x1C, 0x26, 0x27, 0x31, 0x32, 0x34, 0x3B, 0x3D):
            return 4
        if addr in (0x11, 0x17, 0x1B, 0x1D, 0x29, 0x2F, 0x33, 0x35):
            return 1
        return 2

    def _prepare_reg_read(self, addr: int, events: dict, pre_trace_busy: bool) -> None:
        if addr == 0x0B:  # TRACE_DATA
            self._start_trace_read(events, pre_trace_busy)
            return
        if addr == 0x22:  # C0 RX_FIFO: capture pre-edge head, defer pop to posedge T (SPEC-22)
            c0 = self.cores[0]
            if c0.rx_fifo:
                self.spi_rdata = c0.rx_fifo[0]
                events["rx_pop"] = 0
            else:
                self.spi_rdata = 0
            return
        if addr == 0x3A:  # C1 RX_FIFO: capture pre-edge head, defer pop to posedge T (SPEC-22)
            c1 = self.cores[1]
            if c1.rx_fifo:
                self.spi_rdata = c1.rx_fifo[0]
                events["rx_pop"] = 1
            else:
                self.spi_rdata = 0
            return
        if addr in (0x1F, 0x37):  # PLSE_FSM_PORT read: defer auto-inc to T+1
            cid = 0 if addr == 0x1F else 1
            idx = self.core_mem_addr[cid] & 0x1F
            self.spi_rdata = self.cores[cid].plse_fsm_lut[idx] if idx < 24 else 0
            events["mem_addr_inc"].append(cid)
            return
        self.spi_rdata = self._read_reg_pure(addr)

    def _read_reg_pure(self, addr: int) -> int:
        if addr == 0x00:
            return (
                (1 if self.c0_en else 0)
                | ((1 if self.c1_en else 0) << 1)
                | ((1 if self.chain_01 else 0) << 4)
                | ((1 if self.chain_10 else 0) << 5)
            )
        if addr == 0x01:
            return self.get_sys_status()
        if addr == 0x02:
            return self.irq_flags & 0xFF
        if addr == 0x03:
            return self.xbar_ctrl & 0xFF
        if addr == 0x04:
            return self.xbar_od_mask & 0xFF
        if addr == 0x05:
            return self.wire_mem_cfg & 0xFF1F
        if addr == 0x06:
            return self.trace_ctrl & 0x3B
        if addr == 0x07:
            return (
                (self.trace_wr_ptr & 0x1FF)
                | ((1 if self.trace_full else 0) << 9)
                | ((1 if self.trace_wrapped else 0) << 10)
                | ((1 if self.trace_armed else 0) << 11)
                | ((1 if self.trace_triggered else 0) << 12)
                | ((1 if self.hw_clear_busy else 0) << 13)
            )
        if addr == 0x08:
            return self.trace_trig_mask & 0xFFFF
        if addr == 0x09:
            return self.trace_trig_val & 0xFFFF
        if addr == 0x0A:
            return self.trace_rd_addr & 0x1FF
        if addr == 0x0C:
            return self.get_dbg_status(0)
        if addr == 0x0D:
            return self.get_dbg_status(1)
        if addr == 0x0E:
            return self.core_mem_addr[0] & 0x1FF
        if addr == 0x0F:
            return self.core_mem_addr[1] & 0x1FF

        if 0x10 <= addr <= 0x22:
            return self._read_core_reg(0, addr - 0x10)
        if 0x28 <= addr <= 0x3A:
            return self._read_core_reg(1, addr - 0x28)

        if addr == 0x23:
            return self.stream_len & 0x07FF
        if addr == 0x24:
            return self.assert_ctrl & 0x3333
        if addr == 0x25:
            return self._read_assert_status()
        if addr == 0x26:
            return self.assert_rules[self.assert_idx & 0x1].sel_cfg & 0xFFFF_FFF7
        if addr == 0x27:
            return self.assert_rules[self.assert_idx & 0x1].thresh & 0xFFFF_FFFF
        if addr == 0x3B:
            return self.assert_log & 0xFFFF_FFFF
        if addr == 0x3C:
            return self.assert_idx & 0x3D
        if addr == 0x3D:
            return self.prng_seed & 0xFFFF_FFFF
        if addr == 0x3E:
            return self.plse_bit_clks[0] & 0xFFFF
        if addr == 0x3F:
            return self.plse_bit_clks[1] & 0xFFFF
        return 0

    def _read_core_reg(self, cid: int, off: int) -> int:
        c = self.cores[cid]
        if off == 0x00:
            return c.div_int & 0xFFFF
        if off == 0x01:
            return c.div_frac & 0xFF
        if off == 0x02:
            return (
                (c.wrap_target & 0x1FF)
                | ((c.jmp_pin & 0x1F) << 9)
                | ((c.ss_oe_en & 1) << 14)
                | ((c.cdr_en & 1) << 15)
            )
        if off == 0x03:
            return (c.wrap_end & 0x1FF) | ((c.cdr_phase_offs & 0x7F) << 9)
        if off == 0x04:
            return c.shift_ctrl & 0xFFFF
        if off == 0x05:
            return c.pin_base & 0x7FFF
        if off == 0x06:
            return c.pin_side & 0x7FFF
        if off == 0x07:
            return c.pin_width & 0xFF
        if off == 0x08:
            return c.plse_cfg & 0x3FFF
        if off == 0x09:
            return c.plse_crc_poly & 0xFFFF_FFFF
        if off == 0x0A:
            return c.plse_crc_init & 0xFFFF_FFFF
        if off == 0x0B:
            return c.plse_crc_ctrl & 0xBF
        if off == 0x0C:
            return c.crc_val_out
        if off == 0x0D:
            return c.plse_filt & 0xFF
        if off == 0x0E:
            return c.plse_pat_match & 0xFFFF
        if off == 0x0F:
            idx = self.core_mem_addr[cid] & 0x1F
            val = c.plse_fsm_lut[idx] if idx < 24 else 0
            self.core_mem_addr[cid] = (self.core_mem_addr[cid] + 1) & 0x1FF
            return val
        if off == 0x10:
            return c.fault_cfg & 0xFFFF
        return 0

    def _write_reg(self, addr: int, val: int, events: dict) -> None:
        # Combinational strobes fire on Cycle T; registered CSR writes are staged for Cycle T+1.
        if addr == 0x00:
            if val & 0x04:
                events["c0_sw_rst"] = True
            if val & 0x08:
                events["c1_sw_rst"] = True
            if val & 0x40:
                events["c0_dbg_step"] = True
            if val & 0x80:
                events["c1_dbg_step"] = True
            events["reg_wr"].append((addr, val))
            return
        if addr == 0x02:
            events["irq_host_clr"] |= val & 0xFF
            return
        if addr == 0x0B:  # TRACE_DATA write fires on Cycle T when !trace_busy
            events["trace_sram_wr"] = val & 0xFFFF_FFFF
            return
        if addr in (0x1F, 0x37):  # plse_fsm_wr strobe fires on Cycle T; addr auto-inc at T+1
            cid = 0 if addr == 0x1F else 1
            idx = self.core_mem_addr[cid] & 0x1F
            if idx < 8:
                self.cores[cid].plse_fsm_lut[idx] = val & 0x3F
            elif idx < 24:
                self.cores[cid].plse_fsm_lut[idx] = val & 0x1F
            events["mem_addr_inc"].append(cid)
            return
        if addr in (0x21, 0x39):  # tx_push strobe fires on Cycle T
            cid = 0 if addr == 0x21 else 1
            events["tx_push"] = (cid, val & 0xFFFF)
            return
        if addr == 0x25:  # ASSERT_STATUS W1C / count clear resolved in pe_assert at posedge T
            events["assert_status_wr"] = val & 0xFFFF
            return
        events["reg_wr"].append((addr, val))

    def _commit_registered_csr_write(self, addr: int, val: int) -> None:
        if addr == 0x00:
            self.c0_en = bool(val & 0x01)
            self.c1_en = bool(val & 0x02)
            self.chain_01 = bool(val & 0x10)
            self.chain_10 = bool(val & 0x20)
            return
        if addr == 0x03:
            self.xbar_ctrl = val & 0xFF
            return
        if addr == 0x04:
            self.xbar_od_mask = val & 0xFF
            return
        if addr == 0x05:
            self.wire_mem_cfg = val & 0xFF1F
            if val & 0x20:
                self.hw_clear_go_pulse_q = True
            return
        if addr == 0x06:
            self.trace_ctrl = val & 0x3B
            self.trace_ctrl_wr_pulse_q = True
            if val & 0x04:
                self.trace_clr_pulse_q = True
            return
        if addr == 0x08:
            self.trace_trig_mask = val & 0xFFFF
            return
        if addr == 0x09:
            self.trace_trig_val = val & 0xFFFF
            return
        if addr == 0x0A:
            self.trace_rd_addr = val & 0x1FF
            self.trace_rd_addr_wr_pulse_q = True
            return
        if addr == 0x0E:
            self.core_mem_addr[0] = val & 0x1FF
            return
        if addr == 0x0F:
            self.core_mem_addr[1] = val & 0x1FF
            return

        if 0x10 <= addr <= 0x22:
            self._write_core_reg(0, addr - 0x10, val)
        elif 0x28 <= addr <= 0x3A:
            self._write_core_reg(1, addr - 0x28, val)
        elif addr == 0x23:
            self.stream_len = val & 0x07FF
        elif addr == 0x24:
            self.assert_ctrl = val & 0x3333
        elif addr == 0x26:
            self.assert_rules[self.assert_idx & 0x1].sel_cfg = val & 0xFFFF_FFF7
        elif addr == 0x27:
            self.assert_rules[self.assert_idx & 0x1].thresh = val & 0xFFFF_FFFF
        elif addr == 0x3C:
            self.assert_idx = val & 0x3D
        elif addr == 0x3D:
            v32 = val & 0xFFFF_FFFF
            self.prng_seed = 0xACE1_1337 if v32 == 0 else v32
        elif addr == 0x3E:
            v16 = val & 0xFFFF
            self.plse_bit_clks[0] = 1 if v16 == 0 else v16
            self.cores[0].cur_bit_clks = self.plse_bit_clks[0]
        elif addr == 0x3F:
            v16 = val & 0xFFFF
            self.plse_bit_clks[1] = 1 if v16 == 0 else v16
            self.cores[1].cur_bit_clks = self.plse_bit_clks[1]

    def _write_core_reg(self, cid: int, off: int, val: int) -> None:
        c = self.cores[cid]
        if off == 0x00:
            c.div_int = max(1, val & 0xFFFF)
        elif off == 0x01:
            c.div_frac = val & 0xFF
        elif off == 0x02:
            core_en = self.c0_en if cid == 0 else self.c1_en
            if not core_en:  # F4 runtime WRAP_* write interlock
                c.wrap_target = val & 0x1FF
                c.jmp_pin = (val >> 9) & 0x1F
                c.ss_oe_en = (val >> 14) & 1
                c.cdr_en = (val >> 15) & 1
        elif off == 0x03:
            core_en = self.c0_en if cid == 0 else self.c1_en
            if not core_en:  # F4 runtime WRAP_* write interlock
                c.wrap_end = val & 0x1FF
                c.cdr_phase_offs = (val >> 9) & 0x7F
        elif off == 0x04:
            c.shift_ctrl = val & 0xFFFF
        elif off == 0x05:
            c.pin_base = val & 0x7FFF
        elif off == 0x06:
            c.pin_side = val & 0x7FFF
        elif off == 0x07:
            c.pin_width = val & 0xFF
        elif off == 0x08:
            c.plse_cfg = val & 0x3FFF
            c.plse_cfg_wr_pulse_q = True
        elif off == 0x09:
            c.plse_crc_poly = val & 0xFFFF_FFFF
        elif off == 0x0A:
            c.plse_crc_init = val & 0xFFFF_FFFF
            c.crc_init_wr_pulse_q = True
        elif off == 0x0B:
            c.plse_crc_ctrl = val & 0xBF
            c.crc_ctrl_wr_pulse_q = True
            c.crc_ctrl_rst_pulse_q = bool(val & 0x40)
        elif off == 0x0D:
            c.plse_filt = val & 0xFF
        elif off == 0x0E:
            c.plse_pat_match = val & 0xFFFF
        elif off == 0x10:
            c.fault_cfg = val & 0xFFE0
            c.fault_cfg_wr_pulse_q = True

    # ------------------------------------------------------------------
    # U-PLSE v3.6 PHY Pipeline (Sections 4.2, 5.1-5.5, 7.4.3, 7.5)
    # ------------------------------------------------------------------
    @staticmethod
    def _decode_tx_sym(sym: int, diff_out: bool) -> tuple[int, int, int]:
        sym &= 0x3
        if sym == 0b00:  # SYM_0
            return (0, 1 if diff_out else 0, 1)
        if sym == 0b01:  # SYM_1
            return (1, 0, 1)
        if sym == 0b10:  # SYM_HIZ
            return (0, 0, 0)
        return (0, 0, 1)  # 0b11 = SYM_SE0

    def _launch_plse_tx_bit(self, c: CoreState, fsm_tx_bit: int) -> None:
        b = fsm_tx_bit & 1
        c.tx_phase_cnt_q = 0
        c.tx_active_q = True
        c.tx_force_raw_q = False
        if c.tx_fsm_en:
            lut_idx = ((c.tx_fsm_state_q & 0x3) << 1) | b
            entry = c.plse_fsm_lut[lut_idx] & 0x3F
            c.tx_fsm_state_q = entry & 0x3
            sym_h1 = (entry >> 2) & 0x3
            sym_h2 = (entry >> 4) & 0x3
        else:
            sym_h1 = 0b01 if b else 0b00
            sym_h2 = sym_h1
        c.cur_sym_h2_q = sym_h2
        c.tx_p_q, c.tx_n_q, c.tx_oe_q = self._decode_tx_sym(sym_h1, c.diff_out)

    def _select_rx_pin(self, c: CoreState, filt_bus: int, peer_tx_bit: int) -> int:
        sel = (c.plse_filt >> 4) & 0xF
        if sel <= 7:
            return (filt_bus >> sel) & 1
        if sel <= 12:
            return (filt_bus >> (11 + sel)) & 1
        if sel == 13:
            return peer_tx_bit & 1
        return 0

    def _step_plse_pre_core(
        self,
        cid: int,
        raw_pin_bus: int,
        peer_tx_bit: int,
        core_en: bool,
        ext_trig_raw: int = 0,
    ) -> tuple[int, bool, dict]:
        c = self.cores[cid]
        pre_crc_init_wr = c.crc_init_wr_pulse_q
        pre_crc_ctrl_wr = c.crc_ctrl_wr_pulse_q
        pre_crc_ctrl_rst = c.crc_ctrl_rst_pulse_q
        pre_plse_cfg_wr = c.plse_cfg_wr_pulse_q
        pre_fault_cfg_wr = c.fault_cfg_wr_pulse_q
        c.crc_init_wr_pulse_q = False
        c.crc_ctrl_wr_pulse_q = False
        c.crc_ctrl_rst_pulse_q = False
        c.plse_cfg_wr_pulse_q = False
        c.fault_cfg_wr_pulse_q = False

        # Section 5.4: 2..5-stage combinational deglitch filter (PLSE_FILT[2:0])
        # Filters strictly the 13 protocol input pins [23:19] (ui_in[7:3]) & [7:0] (uio[7:0]);
        # bits [18:8] pass through unfiltered; history & prev_filt_q update on ena && core_en.
        filt_mask = 0xF8_00FF
        raw24 = raw_pin_bus & 0xFF_FFFF
        raw_m = raw24 & filt_mask
        h0, h1, h2, h3 = c.deglitch_hist
        depth = (c.plse_filt >> 1) & 0x3
        if depth == 0:
            next_filt = ((raw_m & h0) | ((raw_m | h0) & c.pin_in_filt_q)) & filt_mask
        elif depth == 1:
            next_filt = ((raw_m & h0) | (raw_m & h1) | (h0 & h1)) & filt_mask
        elif depth == 2:
            next_filt = (
                (raw_m & h0 & h1) | (raw_m & h0 & h2) | (raw_m & h1 & h2) | (h0 & h1 & h2)
            ) & filt_mask
        else:
            s1 = raw_m ^ h0 ^ h1
            c1 = (raw_m & h0) | (raw_m & h1) | (h0 & h1)
            s2 = h2 ^ h3
            c2 = h2 & h3
            next_filt = ((c1 & c2) | ((c1 | c2) & (s1 | s2))) & filt_mask

        filt_bus = ((raw24 & ~filt_mask) | next_filt) if (c.plse_filt & 0x1) else raw24
        if core_en:
            c.pin_in_filt_q = next_filt
            c.deglitch_hist = [raw_m, h0, h1, h2]

        eff_bit_clks = max(1, c.cur_bit_clks)
        q1 = eff_bit_clks >> 2
        mid = eff_bit_clks >> 1
        q3 = mid + q1
        idle_th = min(65535, eff_bit_clks + q1)

        rx_wire_filt = self._select_rx_pin(c, filt_bus, peer_tx_bit)
        rx_phase = c.rx_phase_cnt_q
        in_mid_win = (rx_phase > q1) and (rx_phase <= q3)
        rx_is_idle = rx_phase >= idle_th

        # Signed-Trim Edge CDR qualification (Section 5.3)
        rx_rise = c.rx_cdr_armed_q and (c.rx_prev_in_q == 0) and (rx_wire_filt == 1)
        rx_fall = c.rx_cdr_armed_q and (c.rx_prev_in_q == 1) and (rx_wire_filt == 0)
        rx_any = c.rx_cdr_armed_q and (c.rx_prev_in_q != rx_wire_filt)
        emode = c.cdr_edge_mode
        raw_edge = rx_any if emode in (0, 3) else (rx_rise if emode == 1 else rx_fall)
        if not c.half_bit_en:
            cdr_edge_qual = raw_edge
        elif emode == 0b11:
            cdr_edge_qual = rx_any and ((not in_mid_win) or rx_is_idle)
        else:
            cdr_edge_qual = raw_edge and (in_mid_win or rx_is_idle)

        cdr_resync_pulse = core_en and bool(c.cdr_en) and cdr_edge_qual
        cdr_hw_reload: int | None = None
        if cdr_resync_pulse:
            div_i = max(1, c.div_int)
            trim = _sign_ext7(c.cdr_phase_offs)
            cdr_hw_reload = max(1, min(div_i, (div_i >> 1) + trim)) - 1

        # Sub-bit sampling with same-cycle feedthrough & combinational RX LUT (Section 5.4)
        eff_rx_h1 = rx_wire_filt if (rx_phase == q1) else c.rx_h1_q
        eff_rx_mid = (
            rx_wire_filt
            if ((c.cdr_en and (not c.half_bit_en)) or (rx_phase == mid))
            else c.rx_mid_q
        )
        eff_rx_h2 = rx_wire_filt if (rx_phase == q3) else c.rx_h2_q
        if c.half_bit_en:
            rx_pair = ((eff_rx_h2 & 1) << 1) | (eff_rx_h1 & 1)
        else:
            rx_pair = ((eff_rx_mid & 1) << 1) | (eff_rx_mid & 1)
        rx_lut_idx = 8 + (((c.rx_fsm_state_q & 0x3) << 2) | rx_pair)
        rx_lut_entry = c.plse_fsm_lut[rx_lut_idx] & 0x1F
        rx_next_state = rx_lut_entry & 0x3
        rx_pre_bit = (
            ((rx_lut_entry >> 2) & 1)
            if c.rx_fsm_en
            else (((filt_bus >> c.in_base) & 1) if c.in_base < NUM_PINS else 0)
        )
        rx_pre_valid = bool((rx_lut_entry >> 3) & 1) if c.rx_fsm_en else True
        rx_lut_line_err = bool((rx_lut_entry >> 4) & 1) if c.rx_fsm_en else False
        destuff_active = c.rx_destuff_en and (c.stuff_n != 0)
        rx_valid_out = False if (destuff_active and c.rx_expect_stuff_q) else rx_pre_valid
        plse_rx_en = c.rx_fsm_en or c.rx_destuff_en

        # TX Bit-Stuffer & TX-only plse_hold (Section 5.4)
        bit_at_end = c.tx_active_q and ((c.tx_phase_cnt_q + 1) >= eff_bit_clks)
        stuff_done = c.tx_stuff_active_q and bit_at_end
        stuff_launch = (
            core_en
            and (not pre_plse_cfg_wr)
            and c.tx_stuff_pending_q
            and (c.stuff_n > 0)
            and bit_at_end
            and (not c.tx_stuff_active_q)
        )
        plse_hold = core_en and (stuff_launch or (c.tx_stuff_active_q and (not stuff_done)))

        plse_ctx = {
            "pre_crc_init_wr": pre_crc_init_wr,
            "pre_crc_ctrl_wr": pre_crc_ctrl_wr,
            "pre_crc_ctrl_rst": pre_crc_ctrl_rst,
            "pre_plse_cfg_wr": pre_plse_cfg_wr,
            "pre_fault_cfg_wr": pre_fault_cfg_wr,
            "eff_bit_clks": eff_bit_clks,
            "q1": q1,
            "mid": mid,
            "q3": q3,
            "idle_th": idle_th,
            "rx_wire_filt": rx_wire_filt,
            "rx_phase": rx_phase,
            "rx_is_idle": rx_is_idle,
            "cdr_resync_pulse": cdr_resync_pulse,
            "cdr_hw_reload": cdr_hw_reload,
            "rx_next_state": rx_next_state,
            "rx_pre_bit": rx_pre_bit,
            "rx_pre_valid": rx_pre_valid,
            "rx_lut_line_err": rx_lut_line_err,
            "destuff_active": destuff_active,
            "rx_valid_out": rx_valid_out,
            "plse_rx_en": plse_rx_en,
            "stuff_done": stuff_done,
            "stuff_launch": stuff_launch,
            "ext_trig_raw": ext_trig_raw & 1,
        }
        return (filt_bus, plse_hold, plse_ctx)

    def _step_plse_post_core(
        self,
        c: CoreState,
        core_en: bool,
        plse_ctx: dict,
        core_ev: dict | None,
    ) -> None:
        pre_crc_init_wr = plse_ctx["pre_crc_init_wr"]
        pre_crc_ctrl_wr = plse_ctx["pre_crc_ctrl_wr"]
        pre_crc_ctrl_rst = plse_ctx["pre_crc_ctrl_rst"]
        pre_plse_cfg_wr = plse_ctx["pre_plse_cfg_wr"]
        pre_fault_cfg_wr = plse_ctx["pre_fault_cfg_wr"]
        eff_bit_clks = plse_ctx["eff_bit_clks"]
        q1 = plse_ctx["q1"]
        mid = plse_ctx["mid"]
        q3 = plse_ctx["q3"]
        idle_th = plse_ctx["idle_th"]
        rx_wire_filt = plse_ctx["rx_wire_filt"]
        rx_phase = plse_ctx["rx_phase"]
        rx_is_idle = plse_ctx["rx_is_idle"]
        cdr_resync_pulse = plse_ctx["cdr_resync_pulse"]

        set_plse_imm5 = core_ev["set_plse"] if core_ev is not None else None
        rx_sample_en_eff = core_ev["rx_sample_en_eff"] if core_ev is not None else False
        rx_crc_sample_en = core_ev["rx_crc_sample_en"] if core_ev is not None else False
        tx_out_ev = core_ev["tx_out_ev"] if core_ev is not None else None
        tx_bypass_ev = core_ev["tx_bypass_ev"] if core_ev is not None else None

        set_plse_crc_rst = (set_plse_imm5 is not None) and bool(set_plse_imm5 & 0x01)
        set_plse_tx_rst = (set_plse_imm5 is not None) and bool(set_plse_imm5 & 0x04)
        set_plse_rx_rst = (set_plse_imm5 is not None) and bool(set_plse_imm5 & 0x08)

        # --------------------------------------------------------------
        # 1. CRC control, rx_crc_inv, frame-end crc_mismatch_q, & stepping
        # --------------------------------------------------------------
        pre_crc_en = c.crc_en_q
        pre_crc_val = c.plse_crc_val & 0xFFFF_FFFF
        crc_dir = (c.plse_crc_ctrl >> 7) & 1

        next_crc_en = pre_crc_en
        if pre_crc_ctrl_wr:
            next_crc_en = bool((c.plse_crc_ctrl >> 4) & 1)
        if set_plse_imm5 is not None:
            next_crc_en = bool((set_plse_imm5 >> 1) & 1)

        crc_rst_req = pre_crc_init_wr or pre_crc_ctrl_rst or set_plse_crc_rst

        # Section 4.2 [0]/[4]: rx_crc_inv_q loads imm5[4] on SET PLSE unless cleared by CRC reset/CSR write
        next_rx_crc_inv = c.rx_crc_inv_q
        if pre_crc_init_wr or pre_crc_ctrl_wr or pre_crc_ctrl_rst:
            next_rx_crc_inv = False
        if set_plse_imm5 is not None:
            next_rx_crc_inv = False if set_plse_crc_rst else bool((set_plse_imm5 >> 4) & 1)

        # Section 7.5(2) BUG-38b / BUG-41 / BUG-42: sticky RX frame-end crc_mismatch_q
        is_rx_frame_end = (crc_dir == 1) and pre_crc_en and (not next_crc_en)
        if is_rx_frame_end:
            if pre_crc_val != CRC_RESIDUE_PRESETS[c.plse_crc_ctrl & 0x7]:
                c.crc_mismatch = True
        elif crc_dir == 0 or crc_rst_req:
            c.crc_mismatch = False

        if crc_rst_req:
            c.plse_crc_val = c.plse_crc_init & 0xFFFF_FFFF
        else:
            if tx_out_ev is not None:
                val, cnt, do_corrupt = tx_out_ev["val"], tx_out_ev["cnt"], tx_out_ev["do_corrupt"]
                if crc_dir == 0 and next_crc_en:
                    self._crc_feed_bits_uncond(c, val, cnt)
                if do_corrupt and crc_dir == 0:
                    reflect = bool((c.plse_crc_ctrl >> 5) & 1)
                    flip_mask = 0x0000_0001 if reflect else 0x8000_0000
                    c.plse_crc_val = (c.plse_crc_val ^ flip_mask) & 0xFFFF_FFFF
            if rx_crc_sample_en and crc_dir == 1 and next_crc_en:
                rx_crc_bit = plse_ctx["rx_pre_bit"] ^ (1 if next_rx_crc_inv else 0)
                self._crc_feed_bits_uncond(c, rx_crc_bit, 1)

        c.crc_en_q = next_crc_en
        c.rx_crc_inv_q = next_rx_crc_inv

        # --------------------------------------------------------------
        # 2. TX Shaper, Bit-Stuffer, half_bit_en sym_h2, & Fault Config
        # --------------------------------------------------------------
        if pre_fault_cfg_wr:
            c.fault_armed = bool((c.fault_cfg >> 7) & 1)
            c.tx_bit_idx = 0
            c.fault_flip_pending = False
            c.fault_skip_pending = False
            c.raw_invert_q = False

        if pre_plse_cfg_wr:
            c.tx_fsm_state_q = c.tx_init_state
            c.cur_sym_h2_q = 0
            c.tx_p_q = 0
            c.tx_n_q = 0
            c.tx_oe_q = 0
            c.tx_phase_cnt_q = 0
            c.tx_active_q = False
            c.tx_force_raw_q = False
            c.tx_stuff_cnt_q = 0
            c.tx_last_bit_q = 0
            c.tx_stuff_pending_q = False
            c.tx_stuff_val_q = 0
            c.tx_stuff_active_q = False
            c.raw_invert_q = False
        elif core_en:
            if plse_ctx["stuff_done"]:
                c.tx_stuff_active_q = False

            if plse_ctx["stuff_launch"]:
                # Section 5.4: Emit latched stuffed_bit_val without overwriting tx_stuff_cnt/tx_last_bit
                c.tx_stuff_pending_q = False
                c.tx_stuff_active_q = True
                self._launch_plse_tx_bit(c, c.tx_stuff_val_q)
            elif set_plse_tx_rst:
                c.tx_fsm_state_q = c.tx_init_state
                c.tx_stuff_cnt_q = 0
                c.tx_last_bit_q = 0
                c.tx_stuff_pending_q = False
                c.tx_stuff_val_q = 0
                c.tx_stuff_active_q = False
                c.tx_active_q = False
                c.tx_phase_cnt_q = 0
                c.raw_invert_q = False
                c.tx_force_raw_q = True
                c.tx_p_q = 0
                c.tx_n_q = 0
                c.tx_oe_q = 1
            elif tx_bypass_ev is not None:
                bval = tx_bypass_ev & 0x3
                c.tx_fsm_state_q = c.tx_init_state
                c.tx_stuff_cnt_q = 0
                c.tx_last_bit_q = 0
                c.tx_stuff_pending_q = False
                c.tx_stuff_val_q = 0
                c.tx_stuff_active_q = False
                c.tx_active_q = False
                c.tx_phase_cnt_q = 0
                c.raw_invert_q = False
                c.tx_force_raw_q = True
                c.tx_oe_q = 1
                if c.diff_out and c.set_count > 1 and bval == 0:
                    c.tx_p_q = 0
                    c.tx_n_q = 0
                else:
                    c.tx_p_q = bval & 1
                    c.tx_n_q = (
                        ((bval >> 1) & 1)
                        if (c.set_count > 1)
                        else ((1 ^ (bval & 1)) if c.diff_out else 0)
                    )
            elif tx_out_ev is not None:
                raw_bit = tx_out_ev["val"] & 1
                do_invert = tx_out_ev["do_invert"]
                c.raw_invert_q = do_invert
                if c.stuff_n > 0:
                    # Section 5.4: TX run-length rules & arming-time state commit
                    if c.stuff_pol == 0:
                        if raw_bit == 1:
                            nxt = c.tx_stuff_cnt_q + 1
                            if nxt >= c.stuff_n:
                                c.tx_stuff_cnt_q = 0
                                if c.fault_skip_pending:
                                    c.fault_skip_pending = False
                                    c.tx_stuff_pending_q = False
                                else:
                                    c.tx_stuff_pending_q = True
                                    c.tx_stuff_val_q = 0
                            else:
                                c.tx_stuff_cnt_q = nxt
                        else:
                            c.tx_stuff_cnt_q = 0
                    else:
                        if c.tx_stuff_cnt_q != 0 and raw_bit == c.tx_last_bit_q:
                            nxt = c.tx_stuff_cnt_q + 1
                            if nxt >= c.stuff_n:
                                if c.fault_skip_pending:
                                    c.fault_skip_pending = False
                                    c.tx_stuff_pending_q = False
                                    c.tx_stuff_cnt_q = 0
                                    c.tx_last_bit_q = raw_bit
                                else:
                                    c.tx_stuff_pending_q = True
                                    c.tx_stuff_val_q = raw_bit ^ 1
                                    c.tx_stuff_cnt_q = 1
                                    c.tx_last_bit_q = raw_bit ^ 1
                            else:
                                c.tx_stuff_cnt_q = nxt
                                c.tx_last_bit_q = raw_bit
                        else:
                            c.tx_stuff_cnt_q = 1
                            c.tx_last_bit_q = raw_bit
                if c.shaping_active:
                    self._launch_plse_tx_bit(c, raw_bit ^ (1 if do_invert else 0))
            elif c.tx_active_q:
                h1 = eff_bit_clks >> 1
                nxt_ph = c.tx_phase_cnt_q + 1
                if (nxt_ph == h1) and c.half_bit_en and (eff_bit_clks >= 2):
                    c.tx_p_q, c.tx_n_q, c.tx_oe_q = self._decode_tx_sym(c.cur_sym_h2_q, c.diff_out)
                c.tx_phase_cnt_q = min(eff_bit_clks - 1, nxt_ph)

        # --------------------------------------------------------------
        # 3. RX CDR Arming, Sub-Bit Latches, rx_phase_cnt, FSM & Destuffer
        # --------------------------------------------------------------
        if core_en:
            c.rx_prev_in_q = rx_wire_filt
            c.rx_cdr_armed_q = not pre_plse_cfg_wr
        else:
            c.rx_cdr_armed_q = False

        if pre_plse_cfg_wr or (core_en and set_plse_rx_rst):
            c.rx_fsm_state_q = c.rx_init_state
            c.rx_phase_cnt_q = 0
            c.rx_h1_q = 0
            c.rx_mid_q = 0
            c.rx_h2_q = 0
            c.rx_stuff_cnt_q = 0
            c.rx_last_bit_q = 0
            c.rx_expect_stuff_q = False
            c.rx_expect_val_q = 0
            c.line_err = False
            c.stuff_err = False
        elif core_en:
            if c.rx_fsm_en:
                if rx_phase == q1:
                    c.rx_h1_q = rx_wire_filt
                if rx_phase == mid:
                    c.rx_mid_q = rx_wire_filt
                if rx_phase == q3:
                    c.rx_h2_q = rx_wire_filt

            if c.rx_fsm_en or c.cdr_en:
                if cdr_resync_pulse:
                    c.rx_phase_cnt_q = (mid + 1) if (c.half_bit_en and c.cdr_edge_mode != 0b11) else 1
                elif rx_sample_en_eff:
                    c.rx_phase_cnt_q = 0
                elif not rx_is_idle:
                    c.rx_phase_cnt_q = min(idle_th, rx_phase + 1)

            if rx_sample_en_eff:
                if c.rx_fsm_en:
                    c.rx_fsm_state_q = plse_ctx["rx_next_state"]
                    if plse_ctx["rx_lut_line_err"]:
                        c.line_err = True
                if plse_ctx["destuff_active"] and plse_ctx["rx_pre_valid"]:
                    rx_b = plse_ctx["rx_pre_bit"]
                    if c.rx_expect_stuff_q:
                        if rx_b != c.rx_expect_val_q:
                            c.stuff_err = True
                        c.rx_expect_stuff_q = False
                        if c.stuff_pol == 0:
                            c.rx_stuff_cnt_q = 0
                        else:
                            c.rx_stuff_cnt_q = 1
                            c.rx_last_bit_q = rx_b
                    else:
                        if c.stuff_pol == 0:
                            if rx_b == 1:
                                nxt_cnt = c.rx_stuff_cnt_q + 1
                                if nxt_cnt >= c.stuff_n:
                                    c.rx_expect_stuff_q = True
                                    c.rx_expect_val_q = 0
                                    c.rx_stuff_cnt_q = 0
                                else:
                                    c.rx_stuff_cnt_q = nxt_cnt
                            else:
                                c.rx_stuff_cnt_q = 0
                        else:
                            # Section 5.4: Symmetric with TX — polarity change/first bit loads cnt<=1 without >= stuff_n
                            if c.rx_stuff_cnt_q == 0 or rx_b != c.rx_last_bit_q:
                                c.rx_stuff_cnt_q = 1
                                c.rx_last_bit_q = rx_b
                            else:
                                nxt_cnt = c.rx_stuff_cnt_q + 1
                                c.rx_last_bit_q = rx_b
                                if nxt_cnt >= c.stuff_n:
                                    c.rx_expect_stuff_q = True
                                    c.rx_expect_val_q = rx_b ^ 1
                                    c.rx_stuff_cnt_q = 0
                                else:
                                    c.rx_stuff_cnt_q = nxt_cnt

    # ------------------------------------------------------------------
    # Core Fetch FSM + ISA v3.1 Execution
    # ------------------------------------------------------------------
    def _step_core(
        self,
        cid: int,
        pin_bus: int,
        pre_peer_tx_full: bool = False,
        pre_prng: int = 0xACE1_1337,
        plse_hold: bool = False,
        plse_ctx: dict | None = None,
    ) -> tuple[int, int, tuple[int, int] | None, int | None, bool, int | None, bool, dict]:
        c = self.cores[cid]
        cdr_hw_reload = plse_ctx["cdr_hw_reload"] if plse_ctx is not None else None
        irq_sets = 0
        irq_clrs = 0
        chain_push: tuple[int, int] | None = None
        od_lsb_wr: int | None = None
        trace_mark = False
        trace_cmd: int | None = None
        prng_step = False
        core_ev: dict = {
            "set_plse": None,
            "rx_sample_en_eff": False,
            "rx_crc_sample_en": False,
            "tx_out_ev": None,
            "tx_bypass_ev": None,
        }

        prev_dout = c.sram_dout_q

        # Handle Fetch FSM states IDLE / REFILL1 / REFILL2 before RUN
        # Section 3.2: ir_pc_q (exec_pc) holds prior value through REFILL1/REFILL2 and
        # updates to resume_pc_q simultaneously with ir_q <= A_DOUT on REFILL2 -> RUN.
        if c.fetch_state == FETCH_IDLE:
            c.sram_addr_q = c.resume_pc_q & 0x1FF
            c.sram_ren_q = 1
            c.sram_men_q = 1
            c.sram_rd_s1_q = 0
            c.skid_fifo.clear()
            c.ir_valid_q = False
            c.fetch_state = FETCH_REFILL1
            self._tick_divider_on_stall(c, cdr_hw_reload=cdr_hw_reload, plse_hold=plse_hold)
            return (0, 0, None, None, False, None, False, core_ev)

        if c.fetch_state == FETCH_REFILL1:
            if c.sram_ren_q:
                c.sram_dout_q = self.imem[cid][c.sram_addr_q & 0x1FF] & 0xFFFF_FFFF
            c.sram_rd_s1_q = c.sram_ren_q
            c.sram_addr_q = c.seq_next(c.sram_addr_q)
            c.sram_ren_q = 1
            c.sram_men_q = 1
            c.fetch_state = FETCH_REFILL2
            self._tick_divider_on_stall(c, cdr_hw_reload=cdr_hw_reload, plse_hold=plse_hold)
            return (0, 0, None, None, False, None, False, core_ev)

        if c.fetch_state == FETCH_REFILL2:
            c.ir_q = prev_dout
            c.exec_pc = c.resume_pc_q & 0x1FF
            c.ir_valid_q = True
            c.ir_parity_checked_q = False
            c.side_set_applied_for_ir = False
            if c.sram_ren_q:
                c.sram_dout_q = self.imem[cid][c.sram_addr_q & 0x1FF] & 0xFFFF_FFFF
            c.sram_rd_s1_q = c.sram_ren_q
            c.sram_addr_q = c.seq_next(c.sram_addr_q)
            c.sram_ren_q = 1
            c.sram_men_q = 1
            c.fetch_state = FETCH_RUN
            self._tick_divider_on_stall(c, cdr_hw_reload=cdr_hw_reload, plse_hold=plse_hold)
            return (0, 0, None, None, False, None, False, core_ev)

        # --------------------------------------------------------------
        # FETCH_RUN: Strict Execute-Gate Priority (Section 7.4.3):
        # (1) plse_hold -> (2) delay_cnt != 0 -> (3) act_parity -> (4) act_brkpt -> (5) execute
        # --------------------------------------------------------------
        will_consume = False
        taken_branch = False
        branch_target = 0

        if c.div_cnt > 0:
            if cdr_hw_reload is not None:
                c.div_cnt = cdr_hw_reload
            else:
                c.div_cnt -= 1
        elif (c.delay_cnt == 0) and (not c.exec_pending) and (not c.ir_valid_q):
            # fetch_stall: hold div_cnt at 0 unless overridden by cdr_hw_reload
            if cdr_hw_reload is not None:
                c.div_cnt = cdr_hw_reload
        else:
            # raw_core_clk_en point (!fetch_stall; Section 5.3: cdr_resync_pulse does not suppress it)
            if plse_hold:
                c.stalled_out = True
                if cdr_hw_reload is not None:
                    c.div_cnt = cdr_hw_reload
                else:
                    self._reload_divider(c)
            elif c.delay_cnt > 0:
                c.delay_cnt -= 1
                c.stalled_out = False
                if cdr_hw_reload is not None:
                    c.div_cnt = cdr_hw_reload
                else:
                    self._reload_divider(c)
            elif c.exec_pending:
                ex_result = self._execute_instruction(
                    cid,
                    c.exec_ir,
                    is_exec=True,
                    pin_bus=pin_bus,
                    pre_peer_tx_full=pre_peer_tx_full,
                    pre_prng=pre_prng,
                    plse_ctx=plse_ctx,
                )
                irq_sets |= ex_result["irq_sets"]
                irq_clrs |= ex_result["irq_clrs"]
                chain_push = ex_result["chain_push"]
                od_lsb_wr = ex_result["od_lsb_wr"]
                core_ev["set_plse"] = ex_result["set_plse"]
                core_ev["rx_sample_en_eff"] = ex_result["rx_sample_en_eff"]
                core_ev["rx_crc_sample_en"] = ex_result["rx_crc_sample_en"]
                core_ev["tx_out_ev"] = ex_result["tx_out_ev"]
                core_ev["tx_bypass_ev"] = ex_result["tx_bypass_ev"]
                if ex_result["stalled"]:
                    c.stalled_out = True
                else:
                    c.stalled_out = False
                    c.exec_pending = False
                    if ex_result["prng_step"]:
                        prng_step = True
                    if ex_result["trace_cmd"] is not None:
                        if ex_result["trace_cmd"] == 0:
                            trace_mark = True
                        else:
                            trace_cmd = ex_result["trace_cmd"]
                    if ex_result["branch"]:
                        taken_branch = True
                        branch_target = ex_result["target"]
                if ex_result["cdr_reloaded"]:
                    pass
                elif cdr_hw_reload is not None:
                    c.div_cnt = cdr_hw_reload
                else:
                    self._reload_divider(c)
            else:
                ir = c.ir_q
                if not _odd_parity_ok(ir):
                    # Section 7.5(3) S2 fail-safe halt before act_brkpt, side-set, and opcode
                    c.sram_parity_err = True
                    c.stalled_out = True
                    if cdr_hw_reload is not None:
                        c.div_cnt = cdr_hw_reload
                    else:
                        self._reload_divider(c)
                elif ((ir >> 24) & 1) and not c.dbg_step_allow:
                    c.brkpt_hit = True
                    c.stalled_out = True
                    if cdr_hw_reload is not None:
                        c.div_cnt = cdr_hw_reload
                    else:
                        self._reload_divider(c)
                else:
                    if not c.side_set_applied_for_ir:
                        self._apply_side_set(c, ir)
                        c.side_set_applied_for_ir = True

                    ex_result = self._execute_instruction(
                        cid,
                        ir,
                        is_exec=False,
                        pin_bus=pin_bus,
                        pre_peer_tx_full=pre_peer_tx_full,
                        pre_prng=pre_prng,
                        plse_ctx=plse_ctx,
                    )
                    irq_sets |= ex_result["irq_sets"]
                    irq_clrs |= ex_result["irq_clrs"]
                    chain_push = ex_result["chain_push"]
                    od_lsb_wr = ex_result["od_lsb_wr"]
                    core_ev["set_plse"] = ex_result["set_plse"]
                    core_ev["rx_sample_en_eff"] = ex_result["rx_sample_en_eff"]
                    core_ev["rx_crc_sample_en"] = ex_result["rx_crc_sample_en"]
                    core_ev["tx_out_ev"] = ex_result["tx_out_ev"]
                    core_ev["tx_bypass_ev"] = ex_result["tx_bypass_ev"]

                    if ex_result["stalled"]:
                        c.stalled_out = True
                    else:
                        c.stalled_out = False
                        c.dbg_step_allow = False
                        c.delay_cnt = (ir >> 16) & 0x1F
                        if ex_result["prng_step"]:
                            prng_step = True
                        if (ir >> 26) & 1:
                            trace_mark = True
                        if ex_result["trace_cmd"] is not None:
                            if ex_result["trace_cmd"] == 0:
                                trace_mark = True
                            else:
                                trace_cmd = ex_result["trace_cmd"]
                        if ex_result["branch"]:
                            taken_branch = True
                            branch_target = ex_result["target"]
                        else:
                            will_consume = True
                    if ex_result["cdr_reloaded"]:
                        pass
                    elif cdr_hw_reload is not None:
                        c.div_cnt = cdr_hw_reload
                    else:
                        self._reload_divider(c)

        # --------------------------------------------------------------
        # Fetch Pipeline & 2-Word Skid FIFO Credit Update
        # --------------------------------------------------------------
        if taken_branch:
            # Section 3.2: resume_pc_q latches target at T; exec_pc (ir_pc_q) holds branch_pc until REFILL2->RUN
            c.resume_pc_q = branch_target & 0x1FF
            c.sram_addr_q = branch_target & 0x1FF
            c.sram_ren_q = 1
            c.sram_men_q = 1
            c.sram_rd_s1_q = 0
            c.skid_fifo.clear()
            c.ir_valid_q = False
            c.ir_parity_checked_q = False
            c.side_set_applied_for_ir = False
            c.fetch_state = FETCH_REFILL1
            return (irq_sets, irq_clrs, chain_push, od_lsb_wr, trace_mark, trace_cmd, prng_step, core_ev)

        cur_skid = len(c.skid_fifo)
        cur_ren = c.sram_ren_q
        cur_s1 = c.sram_rd_s1_q
        consume_flag = 1 if will_consume else 0

        if will_consume:
            if cur_skid > 0:
                c.ir_q = c.skid_fifo.popleft()
                if cur_s1:
                    c.skid_fifo.append(prev_dout)
            else:
                c.ir_q = prev_dout
            c.exec_pc = c.seq_next(c.exec_pc)
            c.resume_pc_q = c.exec_pc
            c.ir_valid_q = True
            c.ir_parity_checked_q = False
            c.side_set_applied_for_ir = False
        else:
            if cur_s1:
                c.skid_fifo.append(prev_dout)

        if cur_ren:
            c.sram_dout_q = self.imem[cid][c.sram_addr_q & 0x1FF] & 0xFFFF_FFFF
            c.sram_addr_q = c.seq_next(c.sram_addr_q)

        c.sram_rd_s1_q = cur_ren
        next_ren = 1 if (cur_skid + cur_ren + cur_s1 - consume_flag) < 2 else 0
        c.sram_ren_q = next_ren
        c.sram_men_q = next_ren

        return (irq_sets, irq_clrs, chain_push, od_lsb_wr, trace_mark, trace_cmd, prng_step, core_ev)

    def _tick_divider_on_stall(
        self,
        c: CoreState,
        cdr_hw_reload: int | None = None,
        plse_hold: bool = False,
    ) -> None:
        if c.div_cnt > 0:
            if cdr_hw_reload is not None:
                c.div_cnt = cdr_hw_reload
            else:
                c.div_cnt -= 1
        elif c.delay_cnt > 0:
            if plse_hold:
                c.stalled_out = True
            else:
                c.delay_cnt -= 1
                c.stalled_out = False
            if cdr_hw_reload is not None:
                c.div_cnt = cdr_hw_reload
            else:
                self._reload_divider(c)
        elif cdr_hw_reload is not None:
            c.div_cnt = cdr_hw_reload

    def _reload_divider(self, c: CoreState) -> None:
        acc = (c.frac_acc & 0xFF) + (c.div_frac & 0xFF)
        c.frac_acc = acc & 0xFF
        carry = (acc >> 8) & 1
        eff_div = max(1, c.div_int) + carry
        c.div_cnt = eff_div - 1

    def _apply_side_set(self, c: CoreState, ir: int) -> None:
        # Section 4.1 & 7.4.3(1): ss_en drives SS_PIN_A/B + implicit oe=1 on uio[7:0];
        # ss_oe_en (evaluated after ss_en) drives SS_OE on ss_oe_pin (< 8).
        ss_a = (ir >> 23) & 1
        ss_b = (ir >> 22) & 1
        ss_oe = (ir >> 21) & 1
        if c.ss_en:
            self._set_pin_bit(c, c.ss_pin_a, ss_a)
            if c.ss_pin_a < 8:
                self._set_oe_bit(c, c.ss_pin_a, 1)
            self._set_pin_bit(c, c.ss_pin_b, ss_b)
            if c.ss_pin_b < 8:
                self._set_oe_bit(c, c.ss_pin_b, 1)
        if c.ss_oe_en and c.ss_oe_pin < 8:
            self._set_oe_bit(c, c.ss_oe_pin, ss_oe)

    def _set_pin_bit(self, c: CoreState, pin: int, val: int) -> None:
        if pin >= NUM_PINS:  # Unmapped pins (e.g., 31)
            return
        c.out_mask |= 1 << pin
        if val & 1:
            c.out_pins |= 1 << pin
        else:
            c.out_pins &= ~(1 << pin)

    def _set_oe_bit(self, c: CoreState, pin: int, val: int) -> None:
        if pin >= NUM_PINS:
            return
        c.oe_mask |= 1 << pin
        if val & 1:
            c.oe_pins |= 1 << pin
        else:
            c.oe_pins &= ~(1 << pin)

    def _write_pin_range(self, c: CoreState, base: int, count: int, value: int, is_oe: bool) -> None:
        for i in range(count):
            bit = (value >> i) & 1
            pin = base + i
            if pin < NUM_PINS:
                if is_oe:
                    self._set_oe_bit(c, pin, bit)
                else:
                    self._set_pin_bit(c, pin, bit)

    def _read_pin_slice(self, pin_bus: int, base: int) -> int:
        val = 0
        for i in range(16):
            pin = base + i
            if pin < NUM_PINS and ((pin_bus >> pin) & 1):
                val |= 1 << i
        return val

    def _pat_match_ok(self, c: CoreState, pin_bus: int) -> bool:
        if not ((c.plse_filt >> 3) & 1):
            return False
        mask = c.plse_pat_match & 0xFF
        if mask == 0:
            return False
        uio_vals = pin_bus & 0xFF
        mval = (c.plse_pat_match >> 8) & 0xFF
        return (uio_vals & mask) == (mval & mask)

    def _core_status_word(self, cid: int, pin_bus: int) -> int:
        """Section 7.4.3 exact STATUS word bit layout."""
        c = self.cores[cid]
        return (
            (1 if len(c.tx_fifo) == 0 else 0)
            | ((1 if len(c.tx_fifo) == FIFO_DEPTH else 0) << 1)
            | ((1 if len(c.rx_fifo) == 0 else 0) << 2)
            | ((1 if len(c.rx_fifo) == FIFO_DEPTH else 0) << 3)
            | ((1 if self._pat_match_ok(c, pin_bus) else 0) << 4)
            | ((1 if c.brkpt_hit else 0) << 5)
            | ((1 if c.sram_parity_err else 0) << 6)
            | ((1 if c.rx_ovf else 0) << 7)
        )

    def _crc_feed_bits_uncond(self, c: CoreState, val: int, count: int) -> None:
        poly = c.plse_crc_poly & 0xFFFF_FFFF
        reflect = bool((c.plse_crc_ctrl >> 5) & 1)
        crc = c.plse_crc_val & 0xFFFF_FFFF
        for i in range(count):
            b = (val >> i) & 1
            if reflect:
                fb = (crc & 1) ^ b
                crc = ((crc >> 1) & 0x7FFF_FFFF) ^ (poly if fb else 0)
            else:
                fb = ((crc >> 31) & 1) ^ b
                crc = ((crc << 1) & 0xFFFF_FFFF) ^ (poly if fb else 0)
        c.plse_crc_val = crc & 0xFFFF_FFFF

    def _execute_instruction(
        self,
        cid: int,
        ir: int,
        is_exec: bool,
        pin_bus: int,
        pre_peer_tx_full: bool = False,
        pre_prng: int = 0xACE1_1337,
        plse_ctx: dict | None = None,
    ) -> dict:
        c = self.cores[cid]
        op = (ir >> 12) & 0xF
        opnd = ir & 0xFFF
        res = {
            "stalled": False,
            "branch": False,
            "target": 0,
            "irq_sets": 0,
            "irq_clrs": 0,
            "chain_push": None,
            "od_lsb_wr": None,
            "cdr_reloaded": False,
            "trace_cmd": None,
            "prng_step": False,
            "set_plse": None,
            "rx_sample_en_eff": False,
            "rx_crc_sample_en": False,
            "tx_out_ev": None,
            "tx_bypass_ev": None,
        }

        if op == OP_JMP:
            cond = (opnd >> 9) & 0x7
            addr = opnd & 0x1FF
            taken = False
            if cond == 0b000:
                taken = True
            elif cond == 0b001:
                taken = c.x == 0
            elif cond == 0b010:
                taken = c.x != 0
                c.x = (c.x - 1) & 0xFFFF
            elif cond == 0b011:
                taken = c.y == 0
            elif cond == 0b100:
                taken = c.y != 0
                c.y = (c.y - 1) & 0xFFFF
            elif cond == 0b101:
                taken = c.x != c.y
            elif cond == 0b110:
                taken = bool((pin_bus >> c.jmp_pin) & 1) if c.jmp_pin < NUM_PINS else False
            elif cond == 0b111:
                taken = c.osr_shift_cnt < c.pull_th_eff
            if taken:
                res["branch"] = True
                res["target"] = addr

        elif op == OP_WAIT:
            pol = (opnd >> 11) & 1
            src = (opnd >> 8) & 0x7
            edge = (opnd >> 7) & 1
            idx = opnd & 0x1F

            if src == 0b000:  # GPIO
                sig = (pin_bus >> idx) & 1 if idx < NUM_PINS else 0
            elif src == 0b001:  # IN_PIN
                pin_idx = c.in_base + idx
                sig = (pin_bus >> pin_idx) & 1 if pin_idx < NUM_PINS else 0
            elif src == 0b010:  # IRQ
                sig = (self.irq_flags >> (idx & 0x7)) & 1
            elif src == 0b011:  # EXT_TRIG: unfiltered ui_in_sync1[3] bypassing PLSE_FILT & LOOPBACK (Section 5.4)
                sig = plse_ctx["ext_trig_raw"] if (plse_ctx is not None and "ext_trig_raw" in plse_ctx) else ((pin_bus >> 19) & 1)
            elif src == 0b100:  # PAT_MATCH
                sig = 1 if self._pat_match_ok(c, pin_bus) else 0
            else:
                sig = 0

            if edge == 0:
                if sig != pol:
                    res["stalled"] = True
            else:
                if not c.wait_edge_armed_q:
                    c.wait_edge_armed_q = True
                    c.wait_edge_prev_q = sig
                    res["stalled"] = True
                else:
                    if sig != c.wait_edge_prev_q and sig == pol:
                        c.wait_edge_armed_q = False
                    else:
                        c.wait_edge_prev_q = sig
                        res["stalled"] = True

        elif op == OP_IN:
            src = (opnd >> 9) & 0x7
            raw_cnt = opnd & 0x1F
            cnt = 16 if (raw_cnt == 0 or raw_cnt > 16) else raw_cnt

            would_autopush = c.autopush and (
                c.isr_shift_cnt >= c.push_th_eff or (c.isr_shift_cnt + cnt) >= c.push_th_eff
            )
            rx_push_blk = would_autopush and (len(c.rx_fifo) == FIFO_DEPTH)

            if src == 0 and cnt == 1 and plse_ctx is not None:
                # Section 5.4 exact IN PINS, 1 U-PLSE RX handshake
                plse_rx_en = plse_ctx["plse_rx_en"]
                rx_valid_out = plse_ctx["rx_valid_out"]
                if plse_rx_en and (not rx_valid_out):
                    # Skip ISR shift & autopush WITHOUT stalling; step RX FSM/destuffer, skip RX CRC
                    res["rx_sample_en_eff"] = True
                    res["rx_crc_sample_en"] = False
                elif rx_push_blk:
                    res["stalled"] = True
                else:
                    val = plse_ctx["rx_pre_bit"] & 1
                    res["rx_sample_en_eff"] = True
                    res["rx_crc_sample_en"] = True
                    if c.in_dir == 1:
                        c.isr = ((c.isr >> 1) | (val << 15)) & 0xFFFF
                    else:
                        c.isr = ((c.isr << 1) | val) & 0xFFFF
                    c.isr_shift_cnt = min(16, c.isr_shift_cnt + 1)
                    if c.autopush and c.isr_shift_cnt >= c.push_th_eff:
                        c.rx_fifo.append(c.isr & 0xFFFF)
                        c.isr = 0
                        c.isr_shift_cnt = 0
            elif rx_push_blk:
                res["stalled"] = True
            else:
                src_map = {
                    0: self._read_pin_slice(pin_bus, c.in_base),
                    1: c.x,
                    2: c.y,
                    3: 0,
                    4: c.isr,
                    5: c.osr,
                    6: self._core_status_word(cid, pin_bus),
                    7: c.crc_val_out & 0xFFFF,
                }
                val = src_map[src] & ((1 << cnt) - 1)
                if c.in_dir == 1:  # Shift right (new bits at MSB 15..16-C)
                    c.isr = ((c.isr >> cnt) | (val << (16 - cnt))) & 0xFFFF
                else:  # Shift left (new bits at LSB C-1..0)
                    c.isr = ((c.isr << cnt) | val) & 0xFFFF
                c.isr_shift_cnt = min(16, c.isr_shift_cnt + cnt)

                if c.autopush and c.isr_shift_cnt >= c.push_th_eff:
                    c.rx_fifo.append(c.isr & 0xFFFF)
                    c.isr = 0
                    c.isr_shift_cnt = 0

        elif op == OP_OUT:
            dst = (opnd >> 9) & 0x7
            raw_cnt = opnd & 0x1F
            cnt = 16 if (raw_cnt == 0 or raw_cnt > 16) else raw_cnt

            did_pre_pull = False
            if c.autopull and c.osr_shift_cnt >= c.pull_th_eff:
                if len(c.tx_fifo) > 0:
                    c.osr = c.tx_fifo.popleft()
                    c.osr_shift_cnt = 0
                    did_pre_pull = True
                else:
                    res["stalled"] = True
                    return res

            if c.out_dir == 1:  # Shift right (LSB first)
                val = c.osr & ((1 << cnt) - 1)
                c.osr = (c.osr >> cnt) & 0xFFFF
            else:  # Shift left (MSB first)
                val = (c.osr >> (16 - cnt)) & ((1 << cnt) - 1)
                c.osr = (c.osr << cnt) & 0xFFFF
            c.osr_shift_cnt = min(16, c.osr_shift_cnt + cnt)

            if dst == 0b000:  # PINS -> TX CRC Tap -> TX Bit-Stuffer -> TX 4-State FSM -> Fault Trigger
                self._write_pin_range(c, c.out_base, c.out_count, val, is_oe=False)
                act_fault = (not is_exec) and bool((ir >> 25) & 1)
                fault_mode = (c.fault_cfg >> 5) & 0x3
                fault_bit_idx = (c.fault_cfg >> 8) & 0xFF
                idx_hit = c.fault_armed and (c.tx_bit_idx == fault_bit_idx)
                mode_trig = (fault_mode != 0) and (idx_hit or act_fault)
                do_invert = c.fault_flip_pending or (mode_trig and fault_mode == 1)
                do_corrupt = mode_trig and fault_mode == 3
                if idx_hit:
                    c.fault_armed = False
                if c.fault_flip_pending:
                    c.fault_flip_pending = False
                if mode_trig and fault_mode == 2:
                    c.fault_skip_pending = True
                c.tx_bit_idx = 255 if c.tx_bit_idx == 255 else (c.tx_bit_idx + 1)
                res["tx_out_ev"] = {
                    "val": val,
                    "cnt": cnt,
                    "do_invert": do_invert,
                    "do_corrupt": do_corrupt,
                }
            elif dst == 0b001:  # X
                c.x = val & 0xFFFF
            elif dst == 0b010:  # Y
                c.y = val & 0xFFFF
            elif dst == 0b011:  # NULL
                pass
            elif dst == 0b100:  # PINDIRS
                self._write_pin_range(c, c.out_base, c.out_count, val, is_oe=True)
            elif dst == 0b101:  # PC
                res["branch"] = True
                res["target"] = val & 0x1FF
            elif dst == 0b110:  # ISR
                c.isr = val & 0xFFFF
                c.isr_shift_cnt = cnt
            elif dst == 0b111:  # EXEC
                if not is_exec:
                    c.exec_pending = True
                    c.exec_ir = val & 0xFFFF

            if not did_pre_pull and c.autopull and c.osr_shift_cnt >= c.pull_th_eff and len(c.tx_fifo) > 0:
                c.osr = c.tx_fifo.popleft()
                c.osr_shift_cnt = 0

        elif op == OP_PUSH_PULL:
            direction = (opnd >> 11) & 1
            cond = (opnd >> 10) & 1
            blk = (opnd >> 9) & 1
            chain = (opnd >> 8) & 1

            if direction == 0:  # PUSH
                if cond and c.isr_shift_cnt < c.push_th_eff:
                    pass
                else:
                    peer_cid = 1 - cid
                    chain_en = self.chain_01 if cid == 0 else self.chain_10
                    if chain and chain_en:
                        if pre_peer_tx_full:
                            if blk:
                                res["stalled"] = True
                            else:
                                c.rx_ovf = True
                                c.isr = 0
                                c.isr_shift_cnt = 0
                        else:
                            res["chain_push"] = (peer_cid, c.isr & 0xFFFF)
                            c.isr = 0
                            c.isr_shift_cnt = 0
                    else:
                        if len(c.rx_fifo) >= FIFO_DEPTH:
                            if blk:
                                res["stalled"] = True
                            else:
                                c.rx_ovf = True
                                c.isr = 0
                                c.isr_shift_cnt = 0
                        else:
                            c.rx_fifo.append(c.isr & 0xFFFF)
                            c.isr = 0
                            c.isr_shift_cnt = 0
            else:  # PULL
                if cond and c.osr_shift_cnt < c.pull_th_eff:
                    pass
                else:
                    if len(c.tx_fifo) == 0:
                        if blk:
                            res["stalled"] = True
                        else:
                            c.osr = c.x & 0xFFFF
                            c.osr_shift_cnt = 0
                    else:
                        c.osr = c.tx_fifo.popleft()
                        c.osr_shift_cnt = 0

        elif op == OP_MOV:
            dst = (opnd >> 9) & 0x7
            mop = (opnd >> 7) & 0x3
            src = opnd & 0xF
            # Section 7.4.3 exact MOV src encoding: 4=STATUS, 5=ISR, 6=OSR, 10=PRNG_LO
            src_map = {
                0: self._read_pin_slice(pin_bus, c.in_base),
                1: c.x,
                2: c.y,
                3: 0,
                4: self._core_status_word(cid, pin_bus),
                5: c.isr,
                6: c.osr,
                7: c.crc_val_out & 0xFFFF,
                8: (c.crc_val_out >> 16) & 0xFFFF,
                9: self.timestamp & 0xFFFF,
                10: pre_prng & 0xFFFF,
            }
            if src == 10:
                res["prng_step"] = True
            val = src_map.get(src, 0) & 0xFFFF
            if mop == 0b01:
                val = (~val) & 0xFFFF
            elif mop == 0b10:
                val = _bitrev16(val)
            elif mop == 0b11:
                val = ((val & 0xFF) << 8) | ((val >> 8) & 0xFF)

            if dst == 0b000:  # PINS
                self._write_pin_range(c, c.out_base, c.out_count, val, is_oe=False)
                res["tx_bypass_ev"] = val & 0x3
            elif dst == 0b001:  # X
                c.x = val
            elif dst == 0b010:  # Y
                c.y = val
            elif dst == 0b011:  # EXEC
                if not is_exec:
                    c.exec_pending = True
                    c.exec_ir = val
            elif dst == 0b100:  # PC
                res["branch"] = True
                res["target"] = val & 0x1FF
            elif dst == 0b101:  # ISR
                c.isr = val
                c.isr_shift_cnt = 0
            elif dst == 0b110:  # OSR
                c.osr = val
                c.osr_shift_cnt = 0

        elif op == OP_SET:
            dst = (opnd >> 9) & 0x7
            imm5 = opnd & 0x1F
            if dst == 0b000:  # PINS
                self._write_pin_range(c, c.set_base, c.set_count, imm5, is_oe=False)
                res["tx_bypass_ev"] = imm5 & 0x3
            elif dst == 0b001:  # X
                c.x = imm5
            elif dst == 0b010:  # Y
                c.y = imm5
            elif dst == 0b100:  # PINDIRS
                self._write_pin_range(c, c.set_base, c.set_count, imm5, is_oe=True)
            elif dst == 0b110:  # XBAR_OD_LSB (arbitrated outside in Section 7.4.4 priority)
                res["od_lsb_wr"] = imm5
            elif dst == 0b111:  # PLSE_INLINE (SET PLSE)
                res["set_plse"] = imm5

        elif op == OP_IRQ:
            wait = (opnd >> 11) & 1
            clr = (opnd >> 10) & 1
            idx = opnd & 0x7
            if clr:
                res["irq_clrs"] |= 1 << idx
                c.irq_wait_armed = False
            elif wait:
                if not c.irq_wait_armed:
                    res["irq_sets"] |= 1 << idx
                    c.irq_wait_armed = True
                    res["stalled"] = True
                else:
                    if (self.irq_flags >> idx) & 1:
                        res["stalled"] = True
                    else:
                        c.irq_wait_armed = False
            else:
                res["irq_sets"] |= 1 << idx

        elif op == OP_ALU:
            alu_op = (opnd >> 9) & 0x7
            dst = (opnd >> 6) & 0x7
            src_a_sel = (opnd >> 3) & 0x7
            src_b_sel = opnd & 0x7

            src_a_map = {
                0: c.x,
                1: c.y,
                2: c.osr,
                3: c.isr,
                4: 0,
                5: c.crc_val_out & 0xFFFF,
                6: self._core_status_word(cid, pin_bus),
                7: self.timestamp & 0xFFFF,
            }
            src_b_map = {
                0: c.x,
                1: c.y,
                2: c.osr,
                3: c.isr,
                4: 1,
                5: 2,
                6: 4,
                7: 8,
            }
            a = src_a_map[src_a_sel] & 0xFFFF
            b = src_b_map[src_b_sel] & 0xFFFF

            if alu_op == 0b000:
                out_v = (a + b) & 0xFFFF
            elif alu_op == 0b001:
                out_v = (a - b) & 0xFFFF
            elif alu_op == 0b010:
                out_v = a & b
            elif alu_op == 0b011:
                out_v = a | b
            elif alu_op == 0b100:
                out_v = a ^ b
            elif alu_op == 0b101:
                out_v = (a << 1) & 0xFFFF
            elif alu_op == 0b110:
                out_v = (a >> 1) & 0xFFFF
            else:  # 0b111 CMP_EQ
                out_v = 1 if a == b else 0

            if dst == 0b000:
                c.x = out_v
            elif dst == 0b001:
                c.y = out_v
            elif dst == 0b010:
                c.osr = out_v
                c.osr_shift_cnt = 0
            elif dst == 0b011:
                c.isr = out_v
                c.isr_shift_cnt = 0

        elif op == OP_TIME:
            mode = (opnd >> 10) & 0x3
            imm10 = opnd & 0x3FF
            if mode == 0b00:
                c.anchor = self.timestamp & 0xFFFF
            elif mode in (0b01, 0b10):
                target = c.x if mode == 0b01 else imm10
                # Section 7.4.3: unsigned 16-bit ((timestamp - ts_anchor) & 0xFFFF) < target
                if ((self.timestamp - c.anchor) & 0xFFFF) < target:
                    res["stalled"] = True
            elif mode == 0b11:
                c.anchor = (c.anchor + imm10) & 0xFFFF

        elif op == OP_CDR_SYNC:
            # Section 7.4.3: Blocking edge wait on pin_idx using wait_edge_armed_q
            pol = (opnd >> 11) & 1
            any_edge = (opnd >> 10) & 1
            pin_idx = opnd & 0x1F
            sig = (pin_bus >> pin_idx) & 1 if pin_idx < NUM_PINS else 0
            if not c.wait_edge_armed_q:
                c.wait_edge_armed_q = True
                c.wait_edge_prev_q = sig
                res["stalled"] = True
            else:
                edge_ok = (sig != c.wait_edge_prev_q) if any_edge else (sig != c.wait_edge_prev_q and sig == pol)
                if edge_ok:
                    c.wait_edge_armed_q = False
                    div_i = max(1, c.div_int)
                    trim = _sign_ext7(c.cdr_phase_offs)
                    c.div_cnt = max(1, min(div_i, (div_i >> 1) + trim)) - 1
                    res["cdr_reloaded"] = True
                else:
                    c.wait_edge_prev_q = sig
                    res["stalled"] = True

        elif op == OP_INJ_CTRL:
            cmd = (opnd >> 9) & 0x7
            if cmd == 0b000:
                c.fault_armed = False
                c.tx_bit_idx = 0
                c.fault_flip_pending = False
                c.fault_skip_pending = False
            elif cmd == 0b001:
                c.fault_armed = True
                c.tx_bit_idx = 0
            elif cmd == 0b011:
                c.fault_flip_pending = True

        elif op == OP_TRACE_TRIG:
            res["trace_cmd"] = (opnd >> 10) & 0x3

        return res

    # ------------------------------------------------------------------
    # Tri-Modal 2 KB Wire Memory (pe_trace, T3.4b)
    # ------------------------------------------------------------------
    def _reset_pe_trace_internal(self) -> None:
        self.cap_seen_baseline = False
        self.cap_prev_bus_q = 0
        self.cap_delta_cnt_q = 0
        self.cap_post_rem_q = 0
        self.prev_trace_mode_q = WM_CAPTURE
        self.trace_skid_fifo.clear()
        self.replay_drv_en_q = False
        self.replay_oe_q = 0
        self.replay_val_q = 0
        self.rpl_hold_cnt_q = 0
        self.rpl_fetch_idx = 0
        self.rpl_consumed = 0
        self.stx_word_valid_q = False
        self.stx_word_q = 0
        self.stx_hi = 0
        self.stx_words_done = 0
        self.stx_fetch_idx = 0
        self.srx_hi = 0
        self.srx_lo_buf = 0
        self.srx_words_done = 0

    def _inc_trace_wr_ptr(self) -> None:
        if self.trace_wr_ptr == 511:
            self.trace_wrapped = True
        self.trace_wr_ptr = (self.trace_wr_ptr + 1) & 0x1FF

    def _load_replay_word(
        self, word32: int, eff_words: int, replay_loop: bool, fuzz_en: bool, pre_prng: int
    ) -> bool:
        val = word32 & 0xFF
        oe = (word32 >> 8) & 0xFF
        delta = (word32 >> 16) & 0x3FFF
        if fuzz_en:
            prng = pre_prng & 0xFFFF_FFFF
            if ((prng >> 4) & 0xF) == 0xF:
                val ^= 1 << (prng & 0x7)
            d_sel = (prng >> 9) & 0x7
            if d_sel == 0b100:
                delta = max(0, delta - 1)
            elif d_sel == 0b101:
                delta = min(0x3FFF, delta + 1)
        self.replay_drv_en_q = True
        self.replay_oe_q = oe
        self.replay_val_q = val
        self.rpl_hold_cnt_q = delta
        self._inc_trace_wr_ptr()
        self.rpl_consumed += 1
        if self.rpl_consumed >= eff_words and replay_loop:
            self.rpl_consumed = 0
            self.trace_wrapped = True
        return fuzz_en

    def _step_pe_trace(
        self,
        pre_trace_ctrl: int,
        pre_wire_mem_cfg: int,
        pre_stream_len: int,
        pre_trace_full: bool,
        pre_hw_clear_busy: bool,
        pre_trace_busy: bool,
        pre_hw_clear_go_pulse: bool,
        pre_trace_ctrl_wr_pulse: bool,
        pre_trace_clr_pulse: bool,
        pre_trace_rd_addr_wr_pulse: bool,
        prev_tr_s1: int,
        prev_tr_dout: int,
        next_tr_s1: int,
        next_tr_dout: int,
        trace_bus: int,
        trace_marks: list[bool],
        trace_cmds: list[int | None],
        host_events: dict,
        sw_rst: list[bool],
        pre_tx_full: list[bool],
        pre_rx_empty: list[bool],
        chain_targets: set[int],
        host_tx_target: int | None,
        host_rx_pop_cid: int | None,
        ext_freeze_la: bool = False,
        pre_prng: int = 0xACE1_1337,
    ) -> tuple[tuple[int, int] | None, int | None, bool]:
        # Always advance SRAM A_DOUT capture boundary
        self.trace_sram_dout_q = next_tr_dout
        self.trace_sram_rd_s1_q = next_tr_s1

        # Update trace_rd_buf_q when a host fetch completes
        if self.trace_host_rd_s1_q and prev_tr_s1:
            self.trace_rd_buf_q = prev_tr_dout & 0xFFFF_FFFF
            self.trace_host_rd_s1_q = False

        # Default: clear one-cycle SRAM launch strobes unless driven below
        self.trace_sram_ren_q = 0
        self.trace_sram_wen_q = 0
        self.trace_sram_men_q = 0

        stream_tx_push: tuple[int, int] | None = None
        stream_rx_pop_cid: int | None = None

        en = bool(pre_trace_ctrl & 0x01)
        mode = pre_wire_mem_cfg & 0x03
        pre_mode_eq = mode == self.prev_trace_mode_q
        self.prev_trace_mode_q = mode
        target_cid = (pre_wire_mem_cfg >> 2) & 0x01
        replay_loop = bool((pre_wire_mem_cfg >> 3) & 0x01)
        replay_fuzz_en = bool((pre_wire_mem_cfg >> 4) & 0x01)
        post_trig_cnt = (pre_wire_mem_cfg >> 8) & 0xFF
        wc = pre_stream_len & 0x3FF
        eff_words = 512 if (wc == 0 or wc > 512) else wc
        odd_halfword_last = bool((pre_stream_len >> 10) & 0x01)

        cap_active = en and (mode == WM_CAPTURE) and (not pre_trace_full) and (not pre_hw_clear_busy) and pre_mode_eq
        rpl_active = en and (mode == WM_REPLAY) and (not pre_trace_full) and (not pre_hw_clear_busy) and pre_mode_eq
        stx_active = en and (mode == WM_STREAM_TX) and (not pre_trace_full) and (not pre_hw_clear_busy) and pre_mode_eq
        srx_active = en and (mode == WM_STREAM_RX) and (not pre_trace_full) and (not pre_hw_clear_busy) and pre_mode_eq

        # Reset inactive mode internals cleanly
        if not cap_active:
            self.cap_seen_baseline = False
            self.cap_delta_cnt_q = 0
            self.cap_post_rem_q = 0
        if not rpl_active:
            self.replay_drv_en_q = False
            self.rpl_hold_cnt_q = 0
            self.rpl_fetch_idx = 0
            self.rpl_consumed = 0
        if not stx_active:
            self.stx_word_valid_q = False
            self.stx_word_q = 0
            self.stx_hi = 0
            self.stx_words_done = 0
            self.stx_fetch_idx = 0
        if not srx_active:
            self.srx_hi = 0
            self.srx_lo_buf = 0
            self.srx_words_done = 0
        if not (rpl_active or stx_active):
            self.trace_skid_fifo.clear()

        # --------------------------------------------------------------
        # 1. Hardware 513-cycle wipe (hw_clear_busy) & 1-cycle SPI pulses (SPEC-31)
        # --------------------------------------------------------------
        if pre_hw_clear_busy:
            if self.hw_clear_idx < TRACE_DEPTH:
                self.trace_sram_addr_q = self.hw_clear_idx
                self.trace_sram_wdata_q = 0
                self.trace_sram_wen_q = 1
                self.trace_sram_men_q = 1
                self.hw_clear_idx += 1
            else:
                # Cycle 513 commit: addr 511 just wrote into SRAM at top of step
                self.hw_clear_busy = False
                self.hw_clear_idx = 0
                self.trace_rd_buf_q = 0
                self.trace_wr_ptr = 0
                self.trace_full = False
                self.trace_wrapped = False
                self.trace_armed = False
                self.trace_triggered = False
                self._reset_pe_trace_internal()
            return (None, None, False)

        if pre_trace_clr_pulse:
            self.trace_wr_ptr = 0
            self.trace_full = False
            self.trace_wrapped = False
            self.trace_armed = False
            self.trace_triggered = False
            self._reset_pe_trace_internal()
            return (None, None, False)

        pre_la_armed = self.trace_armed
        if (
            pre_trace_ctrl_wr_pulse
            and bool(pre_trace_ctrl & 0x02)
            and (not pre_trace_full)
            and (not self.trace_triggered)
        ):
            self.trace_armed = True

        if pre_hw_clear_go_pulse and (not pre_trace_busy):
            self.hw_clear_busy = True
            self.hw_clear_idx = 0
            return (None, None, False)

        # --------------------------------------------------------------
        # 2. Idle / Full: Host SRAM port ownership (!pre_trace_busy)
        # --------------------------------------------------------------
        if not pre_trace_busy:
            if host_events["trace_sram_wr"] is not None:
                self.trace_sram_addr_q = self.trace_rd_addr & 0x1FF
                self.trace_sram_wdata_q = host_events["trace_sram_wr"] & 0xFFFF_FFFF
                self.trace_sram_wen_q = 1
                self.trace_sram_men_q = 1
                self.trace_rd_addr = (self.trace_rd_addr + 1) & 0x1FF
                self.trace_post_wr_fetch_q = True
            elif host_events["trace_rd_req"]:
                self.trace_sram_addr_q = self.trace_rd_addr & 0x1FF
                self.trace_sram_ren_q = 1
                self.trace_sram_men_q = 1
                self.trace_host_rd_s1_q = True
                self.trace_rd_addr = (self.trace_rd_addr + 1) & 0x1FF
                self.trace_post_wr_fetch_q = False
            elif pre_trace_rd_addr_wr_pulse or self.trace_post_wr_fetch_q:
                self.trace_post_wr_fetch_q = False
                self.trace_sram_addr_q = self.trace_rd_addr & 0x1FF
                self.trace_sram_ren_q = 1
                self.trace_sram_men_q = 1
                self.trace_host_rd_s1_q = True
            return (None, None, False)

        # --------------------------------------------------------------
        # 3. Active Mode 00: CAPTURE (gated on mode == prev_mode_q)
        # --------------------------------------------------------------
        if cap_active:
            c0_mark, c1_mark = trace_marks[0], trace_marks[1]
            marker = c0_mark or c1_mark
            ctrl_cmd = trace_cmds[0] if trace_cmds[0] is not None else trace_cmds[1]
            arm_la = ctrl_cmd == 0b01
            trigger_now = ctrl_cmd == 0b10
            stop_la = ctrl_cmd == 0b11

            if stop_la:
                self.trace_full = True
                self.trace_armed = False
                return (None, None, False)

            wrap_en = bool((pre_trace_ctrl >> 3) & 1)
            trig_mode = (pre_trace_ctrl >> 4) & 0x3
            pat_match = (self.trace_trig_mask != 0) and (
                (trace_bus & self.trace_trig_mask) == (self.trace_trig_val & self.trace_trig_mask)
            )

            if trig_mode == 0b00:
                trig_cond = (not wrap_en) or pat_match or marker or trigger_now or ext_freeze_la
            elif trig_mode == 0b01:
                trig_cond = (pre_la_armed and pat_match) or trigger_now or ext_freeze_la
            elif trig_mode == 0b10:
                trig_cond = marker or trigger_now or ext_freeze_la
            else:
                trig_cond = (pre_la_armed and pat_match) or marker or trigger_now or ext_freeze_la

            trig_fires = (not self.trace_triggered) and trig_cond
            if arm_la and not self.trace_triggered and not trig_fires:
                self.trace_armed = True

            if wrap_en or self.trace_triggered or trig_fires:
                log_now = (
                    (not self.cap_seen_baseline)
                    or trig_fires
                    or marker
                    or (trace_bus != self.cap_prev_bus_q)
                    or (self.cap_delta_cnt_q == 0x3FFF)
                )
                if log_now:
                    if c0_mark:
                        trig_src = 0b01
                    elif c1_mark:
                        trig_src = 0b10
                    elif (not self.cap_seen_baseline) or trig_fires or (trace_bus != self.cap_prev_bus_q):
                        trig_src = 0b00
                    else:
                        trig_src = 0b11

                    entry32 = ((trig_src & 0x3) << 30) | ((self.cap_delta_cnt_q & 0x3FFF) << 16) | (trace_bus & 0xFFFF)
                    self.trace_sram_addr_q = self.trace_wr_ptr & 0x1FF
                    self.trace_sram_wdata_q = entry32
                    self.trace_sram_wen_q = 1
                    self.trace_sram_men_q = 1

                    cur_ptr = self.trace_wr_ptr
                    self._inc_trace_wr_ptr()
                    self.cap_delta_cnt_q = 0
                    self.cap_prev_bus_q = trace_bus & 0xFFFF
                    self.cap_seen_baseline = True

                    if wrap_en:
                        if trig_fires:
                            self.trace_triggered = True
                            self.trace_armed = False
                            if post_trig_cnt == 0:
                                self.trace_full = True
                            else:
                                self.cap_post_rem_q = post_trig_cnt
                        elif self.trace_triggered:
                            if self.cap_post_rem_q <= 1:
                                self.cap_post_rem_q = 0
                                self.trace_full = True
                            else:
                                self.cap_post_rem_q -= 1
                    else:
                        if trig_fires:
                            self.trace_triggered = True
                            self.trace_armed = False
                        if cur_ptr == 511:
                            self.trace_full = True
                else:
                    self.cap_delta_cnt_q = (self.cap_delta_cnt_q + 1) & 0x3FFF
                    if trig_fires:
                        self.trace_triggered = True
                        self.trace_armed = False

            return (None, None, False)

        # --------------------------------------------------------------
        # 4. Active Mode 01: REPLAY (2-word skid FIFO + active register)
        # --------------------------------------------------------------
        if rpl_active:
            cur_skid = len(self.trace_skid_fifo)
            cur_ren = next_tr_s1
            cur_s1 = prev_tr_s1
            will_consume = False
            replay_fuzz_step = False

            if not self.replay_drv_en_q:
                if cur_skid > 0:
                    w32 = self.trace_skid_fifo.popleft()
                    if cur_s1:
                        self.trace_skid_fifo.append(prev_tr_dout)
                    will_consume = True
                    replay_fuzz_step = self._load_replay_word(
                        w32, eff_words, replay_loop, replay_fuzz_en, pre_prng
                    )
                elif cur_s1:
                    will_consume = True
                    replay_fuzz_step = self._load_replay_word(
                        prev_tr_dout, eff_words, replay_loop, replay_fuzz_en, pre_prng
                    )
            else:
                if self.rpl_hold_cnt_q > 0:
                    self.rpl_hold_cnt_q -= 1
                    if cur_s1:
                        self.trace_skid_fifo.append(prev_tr_dout)
                else:
                    if (not replay_loop) and (self.rpl_consumed >= eff_words):
                        self.replay_drv_en_q = False
                        self.trace_full = True
                        return (None, None, False)
                    if cur_skid > 0:
                        w32 = self.trace_skid_fifo.popleft()
                        if cur_s1:
                            self.trace_skid_fifo.append(prev_tr_dout)
                        will_consume = True
                        replay_fuzz_step = self._load_replay_word(
                            w32, eff_words, replay_loop, replay_fuzz_en, pre_prng
                        )
                    elif cur_s1:
                        will_consume = True
                        replay_fuzz_step = self._load_replay_word(
                            prev_tr_dout, eff_words, replay_loop, replay_fuzz_en, pre_prng
                        )
                    else:
                        self.replay_drv_en_q = False

            consume_flag = 1 if will_consume else 0
            can_fetch = replay_loop or (self.rpl_fetch_idx < eff_words)
            if can_fetch and (cur_skid + cur_ren + cur_s1 - consume_flag) < 2:
                self.trace_sram_addr_q = self.rpl_fetch_idx & 0x1FF
                self.trace_sram_ren_q = 1
                self.trace_sram_men_q = 1
                if self.rpl_fetch_idx + 1 >= eff_words:
                    self.rpl_fetch_idx = 0 if replay_loop else eff_words
                else:
                    self.rpl_fetch_idx += 1
            return (None, None, replay_fuzz_step)

        # --------------------------------------------------------------
        # 5. Active Mode 10: STREAM_TX (2-word skid FIFO + active word)
        # --------------------------------------------------------------
        if stx_active:
            cur_skid = len(self.trace_skid_fifo)
            cur_ren = next_tr_s1
            cur_s1 = prev_tr_s1
            will_consume = False

            if not self.stx_word_valid_q:
                if cur_skid > 0:
                    self.stx_word_q = self.trace_skid_fifo.popleft()
                    if cur_s1:
                        self.trace_skid_fifo.append(prev_tr_dout)
                    self.stx_word_valid_q = True
                    self.stx_hi = 0
                    will_consume = True
                elif cur_s1:
                    self.stx_word_q = prev_tr_dout
                    self.stx_word_valid_q = True
                    self.stx_hi = 0
                    will_consume = True
            else:
                stx_can_push = (
                    (not pre_tx_full[target_cid])
                    and (not sw_rst[target_cid])
                    and (target_cid not in chain_targets)
                    and (host_tx_target != target_cid)
                )
                if stx_can_push:
                    hw = (self.stx_word_q & 0xFFFF) if self.stx_hi == 0 else ((self.stx_word_q >> 16) & 0xFFFF)
                    stream_tx_push = (target_cid, hw)
                    is_last_word = (self.stx_words_done + 1) >= eff_words
                    done_this_word = (self.stx_hi == 1) or (is_last_word and odd_halfword_last)
                    if done_this_word:
                        self._inc_trace_wr_ptr()
                        self.stx_words_done += 1
                        self.stx_hi = 0
                        if is_last_word:
                            self.stx_word_valid_q = False
                            self.trace_full = True
                            return (stream_tx_push, None, False)
                        if cur_skid > 0:
                            self.stx_word_q = self.trace_skid_fifo.popleft()
                            if cur_s1:
                                self.trace_skid_fifo.append(prev_tr_dout)
                            will_consume = True
                        elif cur_s1:
                            self.stx_word_q = prev_tr_dout
                            will_consume = True
                        else:
                            self.stx_word_valid_q = False
                    else:
                        self.stx_hi = 1
                        if cur_s1:
                            self.trace_skid_fifo.append(prev_tr_dout)
                else:
                    if cur_s1:
                        self.trace_skid_fifo.append(prev_tr_dout)

            consume_flag = 1 if will_consume else 0
            if (self.stx_fetch_idx < eff_words) and (cur_skid + cur_ren + cur_s1 - consume_flag) < 2:
                self.trace_sram_addr_q = self.stx_fetch_idx & 0x1FF
                self.trace_sram_ren_q = 1
                self.trace_sram_men_q = 1
                self.stx_fetch_idx += 1
            return (stream_tx_push, None, False)

        # --------------------------------------------------------------
        # 6. Active Mode 11: STREAM_RX (immediate Cycle C0+ RX_FIFO pop)
        # --------------------------------------------------------------
        if srx_active:
            can_pop = (
                (not pre_rx_empty[target_cid])
                and (not sw_rst[target_cid])
                and (host_rx_pop_cid != target_cid)
            )
            if can_pop:
                hw = self.cores[target_cid].rx_fifo[0] & 0xFFFF
                stream_rx_pop_cid = target_cid
                is_last_word = (self.srx_words_done + 1) >= eff_words
                if self.srx_hi == 0:
                    if is_last_word and odd_halfword_last:
                        self.trace_sram_addr_q = self.srx_words_done & 0x1FF
                        self.trace_sram_wdata_q = hw
                        self.trace_sram_wen_q = 1
                        self.trace_sram_men_q = 1
                        self._inc_trace_wr_ptr()
                        self.srx_words_done += 1
                        self.trace_full = True
                    else:
                        self.srx_lo_buf = hw
                        self.srx_hi = 1
                else:
                    w32 = (hw << 16) | (self.srx_lo_buf & 0xFFFF)
                    self.trace_sram_addr_q = self.srx_words_done & 0x1FF
                    self.trace_sram_wdata_q = w32
                    self.trace_sram_wen_q = 1
                    self.trace_sram_men_q = 1
                    self.srx_hi = 0
                    self._inc_trace_wr_ptr()
                    self.srx_words_done += 1
                    if is_last_word:
                        self.trace_full = True
            return (None, stream_rx_pop_cid, False)

        return (None, None, False)

    # ------------------------------------------------------------------
    # 32-Bit Galois LFSR PRNG (Section 6.3)
    # ------------------------------------------------------------------
    def _step_prng(self) -> None:
        lfsr = self.prng_seed & 0xFFFF_FFFF
        self.prng_seed = ((lfsr >> 1) & 0x7FFF_FFFF) ^ (0xE000_0200 if (lfsr & 1) else 0)

    # ------------------------------------------------------------------
    # 2-Rule x 5-Type Temporal Assertion & EQUIV Monitor (Section 6.2)
    # ------------------------------------------------------------------
    def _compute_assert_active_armed(self) -> int:
        armed_bits = 0
        for i, r in enumerate(self.assert_rules):
            rule_en = bool((self.assert_ctrl >> i) & 1)
            rtype = r.sel_cfg & 0x7
            if rtype in (0, 1, 2):
                active = r.armed_q
            elif rtype == 3:
                active = rule_en
            elif rtype == 4:
                align = (r.sel_cfg >> 12) & 0x3
                active = rule_en and (r.cnt_q >= align)
            else:
                active = False
            if active:
                armed_bits |= 1 << i
        return armed_bits

    def _read_assert_status(self) -> int:
        return (
            (self.assert_sticky_q & 0x3)
            | ((self._compute_assert_active_armed() & 0x3) << 4)
            | ((self.assert_viol_cnt_q & 0xFF) << 8)
        )

    @staticmethod
    def _decode_assert_evt(mode: int, prev_valid: bool, prev_val: bool, cur_val: bool) -> bool:
        if mode == 0b00:
            return prev_valid and prev_val and (not cur_val)
        if mode == 0b01:
            return prev_valid and (not prev_val) and cur_val
        if mode == 0b10:
            return not cur_val
        return cur_val

    def _step_pe_assert(
        self,
        assert_bus: int,
        c0_eff_reg_val: int,
        c1_eff_reg_val: int,
        c0_err_byte: int,
        c1_err_byte: int,
        pre_assert_ctrl: int,
        pre_assert_idx: int,
        sw_rst_both: bool,
        assert_status_wr: int | None,
    ) -> tuple[bool, int]:
        rule_fire = 0
        rule_deltas = [0, 0]

        for i in range(2):
            r = self.assert_rules[i]
            rule_en = bool((pre_assert_ctrl >> i) & 1)
            if not rule_en:
                r.reset_runtime()
                continue

            cfg = r.sel_cfg
            rtype = cfg & 0x7
            pin_a = (cfg >> 4) & 0xF
            pin_b = (cfg >> 8) & 0xF
            opt = (cfg >> 12) & 0xF
            mask = (cfg >> 16) & 0xFF
            val = (cfg >> 24) & 0xFF
            thresh_lo = r.thresh & 0xFFFF
            thresh_hi = (r.thresh >> 16) & 0xFFFF

            fire = False
            delta = 0

            if rtype == 0:  # FORBID_STATE
                sl = ((assert_bus >> 8) & 0xFF) if ((opt >> 3) & 1) else (assert_bus & 0xFF)
                match = (mask != 0) and ((sl & mask) == (val & mask))
                eff_t = 1 if thresh_lo == 0 else thresh_lo
                if match:
                    next_cnt = 0xFFFF if r.cnt_q == 0xFFFF else (r.cnt_q + 1)
                    if (r.cnt_q < eff_t) and (next_cnt == eff_t):
                        fire = True
                        delta = min(eff_t, 0x3FFF)
                    r.cnt_q = next_cnt
                    r.armed_q = True
                else:
                    r.cnt_q = 0
                    r.armed_q = False

            elif rtype == 1:  # PULSE_WINDOW
                bit_a = bool((assert_bus >> pin_a) & 1)
                act = bit_a if (opt & 1) else (not bit_a)
                if not r.armed_q:
                    if r.prev_valid_q and act and (not r.prev_a_q):
                        r.armed_q = True
                        r.cnt_q = 1
                        r.prev_b_q = False
                elif act:
                    next_cnt = 0xFFFF if r.cnt_q == 0xFFFF else (r.cnt_q + 1)
                    if (thresh_hi != 0) and (not r.prev_b_q) and (next_cnt > thresh_hi):
                        fire = True
                        delta = min(next_cnt, 0x3FFF)
                        r.prev_b_q = True
                    r.cnt_q = next_cnt
                else:
                    if (not r.prev_b_q) and (r.cnt_q < thresh_lo):
                        fire = True
                        delta = min(r.cnt_q, 0x3FFF)
                    r.armed_q = False
                    r.cnt_q = 0
                    r.prev_b_q = False
                r.prev_a_q = act
                r.prev_valid_q = True

            elif rtype == 2:  # DEADLINE_REQ_ACK
                sig_a = bool((assert_bus >> pin_a) & 1)
                sig_b = bool((assert_bus >> pin_b) & 1)
                evt_a = self._decode_assert_evt(opt & 0x3, r.prev_valid_q, r.prev_a_q, sig_a)
                evt_b = self._decode_assert_evt((opt >> 2) & 0x3, r.prev_valid_q, r.prev_b_q, sig_b)
                eff_dl = 1 if thresh_lo == 0 else thresh_lo
                if not r.armed_q:
                    if evt_a and (not evt_b):
                        r.armed_q = True
                        r.cnt_q = 0
                elif evt_b:
                    r.armed_q = False
                    r.cnt_q = 0
                else:
                    next_cnt = (r.cnt_q + 1) & 0xFFFF
                    if next_cnt >= eff_dl:
                        fire = True
                        delta = min(next_cnt, 0x3FFF)
                        r.armed_q = False
                        r.cnt_q = 0
                    else:
                        r.cnt_q = next_cnt
                r.prev_a_q = sig_a
                r.prev_b_q = sig_b
                r.prev_valid_q = True

            elif rtype == 3:  # PHY_ERR_TRAP
                src_sel = opt & 0x3
                if src_sel == 0:
                    err_byte = c0_err_byte
                elif src_sel == 1:
                    err_byte = c1_err_byte
                elif src_sel == 2:
                    err_byte = c0_err_byte | c1_err_byte
                else:
                    err_byte = 0
                if (opt >> 2) & 1:
                    err_match = (mask != 0) and ((err_byte & mask) == (val & mask))
                else:
                    err_match = (err_byte & mask) != 0
                if err_match and (not r.prev_a_q):
                    fire = True
                    delta = 0
                r.prev_a_q = err_match

            elif rtype == 4:  # EQUIV_MITER
                dut_bit = (assert_bus >> pin_a) & 1
                ref_val = c1_eff_reg_val if ((opt >> 2) & 1) else c0_eff_reg_val
                ref_bit = (ref_val >> pin_b) & 1
                align = opt & 0x3
                aligned_ref = ref_bit if align == 0 else ((r.miter_pipe_q >> (align - 1)) & 1)
                primed = r.cnt_q >= align
                qual_lvl = True if mask == 0 else (((assert_bus & 0xFF) & mask) == (val & mask))
                qual = (r.prev_valid_q and qual_lvl and (not r.prev_b_q)) if ((opt >> 3) & 1) else qual_lvl
                miter_hit = primed and qual and (dut_bit != aligned_ref)
                if miter_hit and (not r.prev_a_q):
                    fire = True
                    delta = min(r.cnt_q, 0x3FFF)
                r.miter_pipe_q = ((r.miter_pipe_q << 1) | ref_bit) & 0x7
                r.prev_a_q = miter_hit
                r.prev_b_q = qual_lvl
                r.prev_valid_q = True
                r.cnt_q = 0xFFFF if r.cnt_q == 0xFFFF else (r.cnt_q + 1)

            if fire:
                rule_fire |= 1 << i
                rule_deltas[i] = delta & 0x3FFF

        pre_sticky = self.assert_sticky_q & 0x3
        w1c_mask = (assert_status_wr & 0x3) if assert_status_wr is not None else 0
        self.assert_sticky_q = ((pre_sticky & ~w1c_mask) | rule_fire) & 0x3

        clr_cnt = sw_rst_both or (
            assert_status_wr is not None and (((assert_status_wr >> 8) & 0xFF) == 0xFF)
        )
        if clr_cnt:
            self.assert_viol_cnt_q = 0
        elif rule_fire:
            inc = bin(rule_fire).count("1")
            self.assert_viol_cnt_q = min(255, self.assert_viol_cnt_q + inc)

        if rule_fire != 0:
            if not self.assert_log_locked_q:
                win_id = 0 if (rule_fire & 0x1) else 1
                self.assert_log = (
                    ((assert_bus & 0xFFFF) << 16)
                    | ((rule_deltas[win_id] & 0x3FFF) << 2)
                    | (win_id & 0x1)
                )
                self.assert_log_locked_q = True
        elif w1c_mask != 0 and ((pre_sticky & ~w1c_mask) == 0):
            self.assert_log_locked_q = False

        freeze_la = (rule_fire & ((pre_assert_ctrl >> 4) & 0x3)) != 0
        ext_trig_hit = (rule_fire & ((pre_assert_ctrl >> 12) & 0x3)) != 0
        trig_pin_sel = (pre_assert_idx >> 2) & 0xF
        ext_trig_mask = (1 << trig_pin_sel) if (ext_trig_hit and trig_pin_sel <= 5) else 0
        return (freeze_la, ext_trig_mask)

    # ------------------------------------------------------------------
    # Crossbar Input Muxing & Registered Output Staging (Section 7.4.4)
    # ------------------------------------------------------------------
    def _build_core_pin_bus(
        self,
        cid: int,
        ext_ui_sync1: int,
        ext_uio_sync1: int,
        peer_reg_val: int,
        peer_reg_mask: int,
        xbar_ctrl: int,
    ) -> int:
        # Section 7.4.4 (SPEC-24): {ui_in_sync1[7:0], uo_out[7:0], uio_in_sync1[7:0]}
        ext_bus = (ext_uio_sync1 & 0xFF) | ((self.uo_out & 0xFF) << 8) | ((ext_ui_sync1 & 0xFF) << 16)

        # Section 7.4.4: LOOPBACK_01 (bit 0 -> C1 sees C0) / LOOPBACK_10 (bit 1 -> C0 sees C1)
        lp_en = (cid == 1 and bool(xbar_ctrl & 0x01)) or (cid == 0 and bool(xbar_ctrl & 0x02))
        if lp_en:
            return (ext_bus & ~peer_reg_mask) | (peer_reg_val & peer_reg_mask)
        return ext_bus

    def _update_crossbar_outputs(
        self,
        c0_out: int,
        c0_omask: int,
        c0_oe: int,
        c0_oemask: int,
        c1_out: int,
        c1_omask: int,
        c1_oe: int,
        c1_oemask: int,
        next_core_irq_flags: int,
        c0_brkpt: bool,
        c1_brkpt: bool,
        c0_parity_err: bool,
        c1_parity_err: bool,
        trace_full: bool,
        xbar_ctrl: int,
        xbar_od_mask: int,
        replay_drv_en: bool = False,
        replay_oe: int = 0,
        replay_val: int = 0,
        assert_irq_out: bool = False,
        assert_ext_trig_mask: int = 0,
    ) -> None:
        # Section 7.4.4 (SPEC-14): Core 1 overrides Core 0 cleanly per pin
        comb_val = ((c0_out & c0_omask & ~c1_omask) | (c1_out & c1_omask)) & 0xFF_FFFF
        c0_oe_en = c0_oe & (c0_oemask | c0_omask) & ~c1_omask
        c1_oe_en = c1_oe & (c1_oemask | c1_omask)
        comb_oe = (c0_oe_en | c1_oe_en) & 0xFF

        if replay_drv_en:
            comb_val = (comb_val & ~0xFF) | (replay_val & 0xFF)
            comb_oe = replay_oe & 0xFF

        bypass_pads = bool((xbar_ctrl >> 3) & 1)

        # Section 7.4.3(3) & 7.4.4: Apply XBAR_OD_MASK[7:0] first, then BYPASS_PADS forces uio_oe=0 & uo_out[7:2]=0
        next_uio_out = 0
        next_uio_oe = 0
        for i in range(8):
            val_b = (comb_val >> i) & 1
            oe_b = (comb_oe >> i) & 1
            if (xbar_od_mask >> i) & 1:
                if oe_b and val_b == 0:
                    next_uio_oe |= 1 << i
            else:
                next_uio_out |= val_b << i
                next_uio_oe |= oe_b << i

        if bypass_pads:
            next_uio_oe = 0
            proto_out = 0
        else:
            proto_out = ((comb_val >> 10) & 0x3F) | (assert_ext_trig_mask & 0x3F)

        status_irq = (
            1
            if (
                (next_core_irq_flags != 0)
                or c0_brkpt
                or c1_brkpt
                or c0_parity_err
                or c1_parity_err
                or trace_full
                or assert_irq_out
            )
            else 0
        )

        # uo_out[0] driven directly by pe_host_spi.miso_out_q (post-edge)
        self.uo_out = (self.miso_out_q & 1) | (status_irq << 1) | (proto_out << 2)
        self.uio_out = next_uio_out & 0xFF
        self.uio_oe = next_uio_oe & 0xFF
