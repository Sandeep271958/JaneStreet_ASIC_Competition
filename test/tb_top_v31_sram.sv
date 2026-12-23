`default_nettype none

/**
 * T2.3 Integration Test Harness: Full `tt_um_sandeep271958_uplse` top-level
 * compiled against real IHP `RM_IHPSG13_1P_512x32_c2_bm_bist` behavioral SRAM
 * macros (`-DSIM -DFUNCTIONAL`).
 */
module tb_top_v31_sram (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        ena,
    input  wire [7:0]  ui_in,
    input  wire [7:0]  uio_in,
    output wire [7:0]  uo_out,
    output wire [7:0]  uio_out,
    output wire [7:0]  uio_oe,

    // Simulation-only u_sram_trace pre-seed & timestamp inspection (pre-T3.4 pe_trace)
    input  wire        trace_seed_en,
    input  wire [8:0]  trace_seed_addr,
    input  wire [31:0] trace_seed_data,
    output wire [15:0] dbg_timestamp,
    /* verilator lint_off SYNCASYNCNET */
    output wire        dbg_rst_sync_n
    /* verilator lint_on SYNCASYNCNET */
);

    tt_um_sandeep271958_uplse u_dut (
        .ui_in   (ui_in),
        .uo_out  (uo_out),
        .uio_in  (uio_in),
        .uio_out (uio_out),
        .uio_oe  (uio_oe),
        .ena     (ena),
        .clk     (clk),
        .rst_n   (rst_n)
    );

    wire _unused_tb = &{1'b0, trace_seed_en, trace_seed_addr, trace_seed_data};

    assign dbg_timestamp  = u_dut.timestamp_q;
    assign dbg_rst_sync_n = u_dut.rst_sync_n;

endmodule

`default_nettype wire
