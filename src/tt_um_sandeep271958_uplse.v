`default_nettype none

/**
 * T2.0 Physical De-Risking Smoke Top-Level (3 x RM_IHPSG13_1P_512x32_c2_bm_bist)
 * Branch: s2/t20-sram-smoke
 * Validates ExtendPowerStripes, 100% IRDropReport, KLayout DRC, Netgen LVS,
 * Tiny Tapeout precheck, and gl_test across all 3 foundry macros on 8x4 tiles.
 */
module tt_um_sandeep271958_uplse (
    input  wire [7:0] ui_in,    // [1:0]=cmd, [3:2]=bank(0..2), [5:4]=lane(0..3), [6]=addr[8]
    output wire [7:0] uo_out,   // Registered read byte selected by bank_r_q & lane_r_q
    input  wire [7:0] uio_in,   // addr[7:0] on CMD_ADDR, data[7:0] on CMD_WRITE
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);

    localparam [1:0] CMD_READ  = 2'b00;
    localparam [1:0] CMD_ADDR  = 2'b01;
    localparam [1:0] CMD_WRITE = 2'b10;
    localparam [1:0] CMD_SEL   = 2'b11;

    reg  [8:0]  addr_q;
    reg  [1:0]  bank_q;
    reg  [1:0]  bank_r_q;
    reg  [1:0]  lane_r_q;
    reg  [31:0] din_q;
    reg  [31:0] bm_q;
    reg  [2:0]  men_q;
    reg  [2:0]  wen_q;
    reg  [2:0]  ren_q;
    reg  [2:0]  rd_d1_q;

    reg  [31:0] dout0_q;
    reg  [31:0] dout1_q;
    reg  [31:0] dout2_q;

    wire [31:0] sram_dout0;
    wire [31:0] sram_dout1;
    wire [31:0] sram_dout2;

    wire [1:0] cmd_w  = ui_in[1:0];
    wire [1:0] bank_w = ui_in[3:2];
    wire [1:0] lane_w = ui_in[5:4];
    wire [31:0] byte_mask_w = 32'h0000_00FF << {lane_w, 3'b000};
    wire [2:0] bank_onehot_w = (bank_w == 2'd0) ? 3'b001 :
                               (bank_w == 2'd1) ? 3'b010 :
                               (bank_w == 2'd2) ? 3'b100 : 3'b000;
    wire [2:0] bank_q_onehot_w = (bank_q == 2'd0) ? 3'b001 :
                                 (bank_q == 2'd1) ? 3'b010 :
                                 (bank_q == 2'd2) ? 3'b100 : 3'b000;

    always @(posedge clk) begin
        if (!rst_n) begin
            addr_q   <= 9'd0;
            bank_q   <= 2'd0;
            bank_r_q <= 2'd0;
            lane_r_q <= 2'd0;
            din_q    <= 32'd0;
            bm_q     <= 32'd0;
            men_q    <= 3'b000;
            wen_q    <= 3'b000;
            ren_q    <= 3'b000;
            rd_d1_q  <= 3'b000;
            dout0_q  <= 32'd0;
            dout1_q  <= 32'd0;
            dout2_q  <= 32'd0;
        end else if (ena) begin
            rd_d1_q <= men_q & ren_q;
            if (rd_d1_q[0]) dout0_q <= sram_dout0;
            if (rd_d1_q[1]) dout1_q <= sram_dout1;
            if (rd_d1_q[2]) dout2_q <= sram_dout2;

            men_q <= 3'b000;
            wen_q <= 3'b000;
            ren_q <= 3'b000;

            case (cmd_w)
                CMD_ADDR: begin
                    addr_q <= {ui_in[6], uio_in};
                    bank_q <= bank_w;
                end
                CMD_WRITE: begin
                    men_q <= bank_q_onehot_w;
                    wen_q <= bank_q_onehot_w;
                    din_q <= {4{uio_in}};
                    bm_q  <= byte_mask_w;
                end
                CMD_READ: begin
                    men_q    <= bank_onehot_w;
                    ren_q    <= bank_onehot_w;
                    bank_r_q <= bank_w;
                    lane_r_q <= lane_w;
                end
                CMD_SEL: begin
                    bank_r_q <= bank_w;
                    lane_r_q <= lane_w;
                end
                default: begin
                end
            endcase
        end
    end

    RM_IHPSG13_1P_512x32_c2_bm_bist u_sram_imem0 (
        .A_CLK      (clk),
        .A_MEN      (men_q[0]),
        .A_WEN      (wen_q[0]),
        .A_REN      (ren_q[0]),
        .A_ADDR     (addr_q),
        .A_DIN      (din_q),
        .A_DLY      (1'b1),
        .A_DOUT     (sram_dout0),
        .A_BM       (bm_q),
        .A_BIST_CLK (1'b0),
        .A_BIST_EN  (1'b0),
        .A_BIST_MEN (1'b0),
        .A_BIST_WEN (1'b0),
        .A_BIST_REN (1'b0),
        .A_BIST_ADDR(9'd0),
        .A_BIST_DIN (32'd0),
        .A_BIST_BM  (32'd0)
    );

    RM_IHPSG13_1P_512x32_c2_bm_bist u_sram_trace (
        .A_CLK      (clk),
        .A_MEN      (men_q[1]),
        .A_WEN      (wen_q[1]),
        .A_REN      (ren_q[1]),
        .A_ADDR     (addr_q),
        .A_DIN      (din_q),
        .A_DLY      (1'b1),
        .A_DOUT     (sram_dout1),
        .A_BM       (bm_q),
        .A_BIST_CLK (1'b0),
        .A_BIST_EN  (1'b0),
        .A_BIST_MEN (1'b0),
        .A_BIST_WEN (1'b0),
        .A_BIST_REN (1'b0),
        .A_BIST_ADDR(9'd0),
        .A_BIST_DIN (32'd0),
        .A_BIST_BM  (32'd0)
    );

    RM_IHPSG13_1P_512x32_c2_bm_bist u_sram_imem1 (
        .A_CLK      (clk),
        .A_MEN      (men_q[2]),
        .A_WEN      (wen_q[2]),
        .A_REN      (ren_q[2]),
        .A_ADDR     (addr_q),
        .A_DIN      (din_q),
        .A_DLY      (1'b1),
        .A_DOUT     (sram_dout2),
        .A_BM       (bm_q),
        .A_BIST_CLK (1'b0),
        .A_BIST_EN  (1'b0),
        .A_BIST_MEN (1'b0),
        .A_BIST_WEN (1'b0),
        .A_BIST_REN (1'b0),
        .A_BIST_ADDR(9'd0),
        .A_BIST_DIN (32'd0),
        .A_BIST_BM  (32'd0)
    );

    wire [31:0] sel_word_w = (bank_r_q == 2'd0) ? dout0_q :
                             (bank_r_q == 2'd1) ? dout1_q :
                             (bank_r_q == 2'd2) ? dout2_q : 32'd0;

    assign uo_out  = sel_word_w[{lane_r_q, 3'b000} +: 8];
    assign uio_out = 8'h00;
    assign uio_oe  = 8'h00;

    wire _unused = &{ui_in[7], 1'b0};

endmodule
