`default_nettype none

/**
 * Top-Level Tiny Tapeout Module for Jane Street Protocol Emulator ASIC
 * Process: IHP 130nm CMOS5L (sg13g2)
 * Canvas:  8x4 Tiles (Confirmed Final for March 2027 CMOS5L Shuttle)
 */
module tt_um_top (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // Bidirectional inputs
    output wire [7:0] uio_out,  // Bidirectional outputs
    output wire [7:0] uio_oe,   // Bidirectional output enables (1 = output, 0 = input)
    input  wire       ena,      // Tiny Tapeout enable signal (active high)
    input  wire       clk,      // System clock (nominal 48 MHz)
    input  wire       rst_n     // System reset (active low)
);

    // Initial pass-through / tie-off stub
    assign uo_out  = 8'h00;
    assign uio_out = 8'h00;
    assign uio_oe  = 8'h00;

    // Suppress unused input warnings in initial stub
    wire _unused = &{ui_in, uio_in, ena, clk, rst_n};

endmodule
