// C ABI bridge exposing Verilator's Vtb_top_v31_sram to Python ctypes.
#include "Vtb_top_v31_sram.h"
#include "verilated.h"
#include <cstdint>

double sc_time_stamp() { return 0.0; }

struct TbTopHandle {
    VerilatedContext* ctx;
    Vtb_top_v31_sram* dut;
};

struct TbTopOut {
    uint16_t dbg_timestamp;
    uint8_t  uo_out;
    uint8_t  uio_out;
    uint8_t  uio_oe;
    uint8_t  dbg_rst_sync_n;
};

extern "C" {

void* tb_top_create() {
    auto* h = new TbTopHandle();
    h->ctx = new VerilatedContext();
    h->dut = new Vtb_top_v31_sram(h->ctx);
    h->dut->clk = 0;
    h->dut->rst_n = 0;
    h->dut->ena = 1;
    h->dut->ui_in = 0x01; // CS_N = 1
    h->dut->uio_in = 0x00;
    h->dut->trace_seed_en = 0;
    h->dut->trace_seed_addr = 0;
    h->dut->trace_seed_data = 0;
    h->dut->eval();
    return h;
}

void tb_top_destroy(void* ptr) {
    auto* h = static_cast<TbTopHandle*>(ptr);
    if (h) {
        h->dut->final();
        delete h->dut;
        delete h->ctx;
        delete h;
    }
}

void tb_top_set_inputs(void* ptr, uint8_t rst_n, uint8_t ena, uint8_t ui_in, uint8_t uio_in) {
    auto* d = static_cast<TbTopHandle*>(ptr)->dut;
    d->rst_n = rst_n & 1;
    d->ena = ena & 1;
    d->ui_in = ui_in;
    d->uio_in = uio_in;
}

void tb_top_set_trace_seed(void* ptr, uint8_t en, uint16_t addr, uint32_t data) {
    auto* d = static_cast<TbTopHandle*>(ptr)->dut;
    d->trace_seed_en = en & 1;
    d->trace_seed_addr = addr & 0x1FFu;
    d->trace_seed_data = data;
}

void tb_top_eval_only(void* ptr) {
    static_cast<TbTopHandle*>(ptr)->dut->eval();
}

void tb_top_step_clock(void* ptr) {
    auto* h = static_cast<TbTopHandle*>(ptr);
    h->dut->clk = 0;
    h->dut->eval();
    h->ctx->timeInc(1);
    h->dut->clk = 1;
    h->dut->eval();
    h->ctx->timeInc(1);
    h->dut->clk = 0;
    h->dut->eval();
}

void tb_top_get_state(void* ptr, TbTopOut* out) {
    auto* d = static_cast<TbTopHandle*>(ptr)->dut;
    out->dbg_timestamp = d->dbg_timestamp;
    out->uo_out = d->uo_out;
    out->uio_out = d->uio_out;
    out->uio_oe = d->uio_oe;
    out->dbg_rst_sync_n = d->dbg_rst_sync_n & 1;
}

} // extern "C"
