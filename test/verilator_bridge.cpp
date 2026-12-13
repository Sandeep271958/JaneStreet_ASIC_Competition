// Lightweight C ABI bridge exposing Verilator's Vtt_um_sandeep271958_uplse to Python ctypes.
#include "Vtt_um_sandeep271958_uplse.h"
#include "verilated.h"
#if VM_COVERAGE
#include "verilated_cov.h"
#endif
#include <cstdint>

double sc_time_stamp() { return 0.0; }

extern "C" {

struct SimHandle {
    VerilatedContext* ctx;
    Vtt_um_sandeep271958_uplse* dut;
};

void* sim_create() {
    auto* h = new SimHandle();
    h->ctx = new VerilatedContext();
    h->dut = new Vtt_um_sandeep271958_uplse(h->ctx);
    h->dut->clk = 0;
    // Generate a clean initial 1->0 edge on rst_n so async-assert rst_sync_pipe
    // clears deterministically at t=0 even under --x-initial unique.
    h->dut->rst_n = 1;
    h->dut->ena = 1;
    h->dut->ui_in = 0;
    h->dut->uio_in = 0;
    h->dut->eval();
    h->dut->rst_n = 0;
    h->dut->eval();
    return h;
}

void sim_destroy(void* ptr) {
    auto* h = static_cast<SimHandle*>(ptr);
    if (h) {
        h->dut->final();
        delete h->dut;
        delete h->ctx;
        delete h;
    }
}

void sim_write_coverage(void* ptr, const char* filename) {
    auto* h = static_cast<SimHandle*>(ptr);
#if VM_COVERAGE
    if (h && h->ctx && filename) {
        h->ctx->coveragep()->write(filename);
    }
#else
    (void)h;
    (void)filename;
#endif
}

void sim_set_inputs(void* ptr, uint8_t rst_n, uint8_t ena, uint8_t ui_in, uint8_t uio_in) {
    auto* h = static_cast<SimHandle*>(ptr);
    h->dut->rst_n = rst_n & 1;
    h->dut->ena = ena & 1;
    h->dut->ui_in = ui_in;
    h->dut->uio_in = uio_in;
    h->dut->eval();
}

void sim_step_clock(void* ptr, uint8_t rst_n, uint8_t ena, uint8_t ui_in, uint8_t uio_in) {
    auto* h = static_cast<SimHandle*>(ptr);
    h->dut->rst_n = rst_n & 1;
    h->dut->ena = ena & 1;
    h->dut->ui_in = ui_in;
    h->dut->uio_in = uio_in;

    // Falling half-cycle then rising clock edge
    h->dut->clk = 0;
    h->dut->eval();
    h->ctx->timeInc(1);

    h->dut->clk = 1;
    h->dut->eval();
    h->ctx->timeInc(1);

    h->dut->clk = 0;
    h->dut->eval();
}

uint32_t sim_get_outputs(void* ptr) {
    auto* h = static_cast<SimHandle*>(ptr);
    return (static_cast<uint32_t>(h->dut->uo_out) & 0xFFu) |
           ((static_cast<uint32_t>(h->dut->uio_out) & 0xFFu) << 8) |
           ((static_cast<uint32_t>(h->dut->uio_oe) & 0xFFu) << 16);
}

} // extern "C"
