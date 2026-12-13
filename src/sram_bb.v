`default_nettype none

// Black-box declaration of the IHP 512x32 single-port SRAM macro for synthesis
// and Verilator lint. Excluded during simulation (-DSIM), where
// test/sram_model/RM_IHPSG13_1P_512x32_c2_bm_bist.v is compiled instead.
//
// Integration Contract (T2.2a/T2.2b):
//   - Always gate memory enable with chip enable: .A_MEN(sram_men_q & ena)
//     so dropping ena=0 while control flops freeze cannot repeat stale writes.
//   - Always tie A_DLY=1'b1 and all A_BIST_* inputs to 1'b0/'0.
//   - Drive A_DOUT directly into dedicated near-macro capture FFs (fanout 1).
`ifndef SIM
/* verilator lint_off UNDRIVEN */
/* verilator lint_off UNUSEDSIGNAL */
`ifndef FORMAL
(* blackbox *)
`endif
module RM_IHPSG13_1P_512x32_c2_bm_bist (
    input  wire        A_CLK,
    input  wire        A_MEN,
    input  wire        A_WEN,
    input  wire        A_REN,
    input  wire [8:0]  A_ADDR,
    input  wire [31:0] A_DIN,
    input  wire        A_DLY,
    output wire [31:0] A_DOUT,
    input  wire [31:0] A_BM,
    input  wire        A_BIST_CLK,
    input  wire        A_BIST_EN,
    input  wire        A_BIST_MEN,
    input  wire        A_BIST_WEN,
    input  wire        A_BIST_REN,
    input  wire [8:0]  A_BIST_ADDR,
    input  wire [31:0] A_BIST_DIN,
    input  wire [31:0] A_BIST_BM
);
`ifdef FORMAL
`ifdef YOSYS
    (* anyseq *) reg [31:0] formal_any_dout;
    assign A_DOUT = formal_any_dout;
`else
    assign A_DOUT = 32'd0;
`endif
`endif
endmodule
/* verilator lint_on UNUSEDSIGNAL */
/* verilator lint_on UNDRIVEN */
`endif
