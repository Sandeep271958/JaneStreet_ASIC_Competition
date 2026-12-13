// C ABI bridge exposing Verilator's Vtb_pe_core_v31_sram to Python ctypes.
#include "Vtb_pe_core_v31_sram.h"
#include "verilated.h"
#include <cstdint>

double sc_time_stamp() { return 0.0; }

struct TbStateOut {
    uint32_t pin_out_val;
    uint32_t pin_out_mask;
    uint32_t pin_oe_val;
    uint32_t pin_oe_mask;
    uint16_t reg_x;
    uint16_t reg_y;
    uint16_t host_rx_data;
    uint16_t chain_tx_wdata;
    uint16_t last_eff_div;
    uint16_t timestamp;
    uint16_t pc;
    uint16_t inj_ctrl_arg;
    uint8_t  flags;          // [0]=core_clk_en, [1]=stalled, [2]=fetch_stall, [3]=brkpt_hit, [4]=parity_err, [5]=rx_ovf, [6]=tx_empty, [7]=rx_empty
    uint8_t  sideband_flags; // [0]=chain_tx_push, [1]=inj_ctrl_valid, [2]=trace_trig_valid, [3]=trace_mark_pulse, [4]=xbar_od_lsb_wr, [5]=plse_tx_bit_valid, [6]=plse_tx_bit_val, [7]=plse_fault_arm
    uint8_t  inj_ctrl_cmd;
    uint8_t  trace_trig_cmd;
    uint8_t  xbar_od_lsb_val;
    uint8_t  plse_tx_delay;
    uint8_t  irq_set_mask;
    uint8_t  irq_clr_mask;
};

struct TbHandle {
    VerilatedContext* ctx;
    Vtb_pe_core_v31_sram* dut;
};

extern "C" {

void* tb_create() {
    auto* h = new TbHandle();
    h->ctx = new VerilatedContext();
    h->dut = new Vtb_pe_core_v31_sram(h->ctx);
    h->dut->clk = 0;
    h->dut->rst_n = 0;
    h->dut->ena = 1;
    h->dut->core_en = 0;
    h->dut->sw_rst = 0;
    h->dut->dbg_step = 0;
    h->dut->imem_wr_en = 0;
    h->dut->imem_wr_addr = 0;
    h->dut->imem_wr_data = 0;
    h->dut->cfg_div_int = 1;
    h->dut->cfg_div_frac = 0;
    h->dut->cfg_wrap_target = 0;
    h->dut->cfg_wrap_end = 511;
    h->dut->cfg_shift_ctrl = 0x1010;
    h->dut->cfg_pin_base = 0;
    h->dut->cfg_pin_side = 0;
    h->dut->cfg_pin_width = 0x11;
    h->dut->cfg_chain_out_en = 0;
    h->dut->host_tx_push = 0;
    h->dut->host_tx_data = 0;
    h->dut->chain_rx_push = 0;
    h->dut->chain_rx_data = 0;
    h->dut->host_rx_pop = 0;
    h->dut->peer_tx_fifo_full = 0;
    h->dut->pin_in_filt = 0;
    h->dut->ext_trig_in = 0;
    h->dut->irq_flags_in = 0;
    h->dut->ts_load_en = 0;
    h->dut->ts_load_val = 0;
    h->dut->plse_hold = 0;
    h->dut->plse_crc_val = 0;
    h->dut->plse_pat_status = 0;
    h->dut->cdr_resync_pulse = 0;
    h->dut->eval();
    return h;
}

void tb_destroy(void* ptr) {
    auto* h = static_cast<TbHandle*>(ptr);
    if (h) {
        h->dut->final();
        delete h->dut;
        delete h->ctx;
        delete h;
    }
}

void tb_set_ctrl(void* ptr, uint8_t rst_n, uint8_t ena, uint8_t core_en, uint8_t sw_rst, uint8_t dbg_step) {
    auto* d = static_cast<TbHandle*>(ptr)->dut;
    d->rst_n = rst_n & 1;
    d->ena = ena & 1;
    d->core_en = core_en & 1;
    d->sw_rst = sw_rst & 1;
    d->dbg_step = dbg_step & 1;
}

void tb_set_imem_wr(void* ptr, uint8_t wr_en, uint16_t addr, uint32_t data) {
    auto* d = static_cast<TbHandle*>(ptr)->dut;
    d->imem_wr_en = wr_en & 1;
    d->imem_wr_addr = addr & 0x1FF;
    d->imem_wr_data = data;
}

void tb_set_cfg(
    void* ptr,
    uint16_t div_int,
    uint8_t  div_frac,
    uint16_t wrap_target,
    uint16_t wrap_end,
    uint16_t shift_ctrl,
    uint16_t pin_base,
    uint16_t pin_side,
    uint8_t  pin_width,
    uint8_t  chain_out_en
) {
    auto* d = static_cast<TbHandle*>(ptr)->dut;
    d->cfg_div_int = div_int;
    d->cfg_div_frac = div_frac;
    d->cfg_wrap_target = wrap_target;
    d->cfg_wrap_end = wrap_end;
    d->cfg_shift_ctrl = shift_ctrl;
    d->cfg_pin_base = pin_base;
    d->cfg_pin_side = pin_side;
    d->cfg_pin_width = pin_width;
    d->cfg_chain_out_en = chain_out_en & 1;
}

void tb_set_io(
    void* ptr,
    uint8_t  host_tx_push,
    uint16_t host_tx_data,
    uint8_t  chain_rx_push,
    uint16_t chain_rx_data,
    uint8_t  host_rx_pop,
    uint8_t  peer_tx_fifo_full,
    uint32_t pin_in_filt,
    uint8_t  ext_trig_in,
    uint8_t  irq_flags_in,
    uint8_t  ts_load_en,
    uint16_t ts_load_val,
    uint8_t  plse_hold,
    uint32_t plse_crc_val,
    uint8_t  plse_pat_status,
    uint8_t  cdr_resync_pulse
) {
    auto* d = static_cast<TbHandle*>(ptr)->dut;
    d->host_tx_push = host_tx_push & 1;
    d->host_tx_data = host_tx_data;
    d->chain_rx_push = chain_rx_push & 1;
    d->chain_rx_data = chain_rx_data;
    d->host_rx_pop = host_rx_pop & 1;
    d->peer_tx_fifo_full = peer_tx_fifo_full & 1;
    d->pin_in_filt = pin_in_filt & 0xFFFFFFu;
    d->ext_trig_in = ext_trig_in & 1;
    d->irq_flags_in = irq_flags_in;
    d->ts_load_en = ts_load_en & 1;
    d->ts_load_val = ts_load_val;
    d->plse_hold = plse_hold & 1;
    d->plse_crc_val = plse_crc_val;
    d->plse_pat_status = plse_pat_status & 1;
    d->cdr_resync_pulse = cdr_resync_pulse & 1;
}

void tb_eval_only(void* ptr) {
    static_cast<TbHandle*>(ptr)->dut->eval();
}

void tb_step_clock(void* ptr) {
    auto* h = static_cast<TbHandle*>(ptr);
    h->dut->clk = 0;
    h->dut->eval();
    h->ctx->timeInc(1);
    h->dut->clk = 1;
    h->dut->eval();
    h->ctx->timeInc(1);
    h->dut->clk = 0;
    h->dut->eval();
}

void tb_get_state(void* ptr, TbStateOut* out) {
    auto* d = static_cast<TbHandle*>(ptr)->dut;
    out->pin_out_val = d->pin_out_val;
    out->pin_out_mask = d->pin_out_mask;
    out->pin_oe_val = d->pin_oe_val;
    out->pin_oe_mask = d->pin_oe_mask;
    out->reg_x = d->dbg_reg_x_out;
    out->reg_y = d->dbg_reg_y_out;
    out->host_rx_data = d->host_rx_data;
    out->chain_tx_wdata = d->chain_tx_wdata;
    out->last_eff_div = d->last_eff_div_out;
    out->timestamp = d->timestamp_out;
    out->pc = d->pc_out;
    out->inj_ctrl_arg = d->inj_ctrl_arg;
    out->flags =
        ((d->core_clk_en_out & 1u) << 0) |
        ((d->stalled_out & 1u) << 1) |
        ((d->fetch_stall_out & 1u) << 2) |
        ((d->brkpt_hit_out & 1u) << 3) |
        ((d->sram_parity_err_out & 1u) << 4) |
        ((d->rx_ovf_out & 1u) << 5) |
        ((d->tx_fifo_empty & 1u) << 6) |
        ((d->rx_fifo_empty & 1u) << 7);
    out->sideband_flags =
        ((d->chain_tx_push & 1u) << 0) |
        ((d->inj_ctrl_valid & 1u) << 1) |
        ((d->trace_trig_valid & 1u) << 2) |
        ((d->trace_mark_pulse & 1u) << 3) |
        ((d->xbar_od_lsb_wr & 1u) << 4) |
        ((d->plse_tx_bit_valid & 1u) << 5) |
        ((d->plse_tx_bit_val & 1u) << 6) |
        ((d->plse_fault_arm & 1u) << 7);
    out->inj_ctrl_cmd = d->inj_ctrl_cmd;
    out->trace_trig_cmd = d->trace_trig_cmd;
    out->xbar_od_lsb_val = d->xbar_od_lsb_val;
    out->plse_tx_delay = d->plse_tx_delay;
    out->irq_set_mask = d->irq_set_mask;
    out->irq_clr_mask = d->irq_clr_mask;
}

} // extern "C"
