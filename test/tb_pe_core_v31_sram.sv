`default_nettype none

/**
 * T2.2b Integration Test Harness: `pe_core_v31` + real IHP `RM_IHPSG13_1P_512x32_c2_bm_bist`
 * behavioral SRAM macro.
 */
module tb_pe_core_v31_sram (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        ena,
    input  wire        core_en,
    input  wire        sw_rst,
    input  wire        dbg_step,

    // Host IMEM write port
    input  wire        imem_wr_en,
    input  wire [8:0]  imem_wr_addr,
    input  wire [31:0] imem_wr_data,

    // Config registers
    input  wire [15:0] cfg_div_int,
    input  wire [7:0]  cfg_div_frac,
    input  wire [15:0] cfg_wrap_target,
    input  wire [15:0] cfg_wrap_end,
    input  wire [15:0] cfg_shift_ctrl,
    input  wire [15:0] cfg_pin_base,
    input  wire [15:0] cfg_pin_side,
    input  wire [7:0]  cfg_pin_width,
    input  wire        cfg_chain_out_en,

    // FIFO / Chain / Status stimulus
    input  wire        host_tx_push,
    input  wire [15:0] host_tx_data,
    input  wire        chain_rx_push,
    input  wire [15:0] chain_rx_data,
    input  wire        host_rx_pop,
    input  wire        peer_tx_fifo_full,

    input  wire [23:0] pin_in_filt,
    input  wire        ext_trig_in,
    input  wire [7:0]  irq_flags_in,
    input  wire        ts_load_en,
    input  wire [15:0] ts_load_val,

    input  wire        plse_hold,
    input  wire [31:0] plse_crc_val,
    input  wire        plse_pat_status,
    input  wire        cdr_resync_pulse,

    // Outputs
    output wire [15:0] host_rx_data,
    output wire        tx_fifo_full,
    output wire        tx_fifo_empty,
    output wire        rx_fifo_full,
    output wire        rx_fifo_empty,
    output wire        chain_tx_push,
    output wire [15:0] chain_tx_wdata,
    output wire [7:0]  irq_set_mask,
    output wire [7:0]  irq_clr_mask,
    output wire        core_clk_en_out,
    output wire [15:0] last_eff_div_out,
    output wire        plse_tx_bit_valid,
    output wire        plse_tx_bit_val,
    output wire [4:0]  plse_tx_delay,
    output wire        plse_fault_arm,
    output wire        plse_set_bypass_valid,
    output wire [1:0]  plse_set_bypass_val,
    output wire        plse_inline_ctrl_valid,
    output wire [4:0]  plse_inline_ctrl_val,
    output wire        xbar_od_lsb_wr,
    output wire [4:0]  xbar_od_lsb_val,
    output wire        inj_ctrl_valid,
    output wire [2:0]  inj_ctrl_cmd,
    output wire [8:0]  inj_ctrl_arg,
    output wire        trace_trig_valid,
    output wire [1:0]  trace_trig_cmd,
    output wire        trace_mark_pulse,
    output wire [23:0] pin_out_mask,
    output wire [23:0] pin_out_val,
    output wire [23:0] pin_oe_mask,
    output wire [23:0] pin_oe_val,
    output wire        stalled_out,
    output wire        fetch_stall_out,
    output wire [8:0]  pc_out,
    output wire        brkpt_hit_out,
    output wire        sram_parity_err_out,
    output wire        rx_ovf_out,
    output wire [15:0] timestamp_out,
    output wire [15:0] dbg_reg_x_out,
    output wire [15:0] dbg_reg_y_out
);

    logic [15:0] timestamp_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            timestamp_q <= 16'd0;
        end else if (ts_load_en) begin
            timestamp_q <= ts_load_val;
        end else if (ena) begin
            timestamp_q <= timestamp_q + 16'd1;
        end
    end
    assign timestamp_out = timestamp_q;

    wire [8:0]  imem_sram_addr;
    wire        imem_sram_men;
    wire        imem_sram_ren;
    wire        imem_sram_wen;
    wire [31:0] imem_sram_wdata;
    wire [31:0] imem_sram_dout;

    wire [23:0] next_pin_out_mask_unused, next_pin_out_val_unused;
    wire [23:0] next_pin_oe_mask_unused, next_pin_oe_val_unused;
    wire        plse_rx_sample_en_unused, plse_rx_push_blk_unused;
    wire        stream_tx_ack_unused, stream_rx_ack_unused;
    wire        prng_step_pulse_unused;

    pe_core #(
        .DEFAULT_OUT_BASE (5'd10),
        .DEFAULT_IN_BASE  (5'd0)
    ) u_core (
        .clk                    (clk),
        .rst_n                  (rst_n),
        .ena                    (ena),
        .core_en                (core_en),
        .sw_rst                 (sw_rst),
        .dbg_step               (dbg_step),
        .imem_wr_en             (imem_wr_en),
        .imem_wr_addr           (imem_wr_addr),
        .imem_wr_data           (imem_wr_data),
        .imem_sram_addr         (imem_sram_addr),
        .imem_sram_men          (imem_sram_men),
        .imem_sram_ren          (imem_sram_ren),
        .imem_sram_wen          (imem_sram_wen),
        .imem_sram_wdata        (imem_sram_wdata),
        .imem_sram_dout         (imem_sram_dout),
        .cfg_div_int            (cfg_div_int),
        .cfg_div_frac           (cfg_div_frac),
        .cfg_wrap_target        (cfg_wrap_target),
        .cfg_wrap_end           (cfg_wrap_end),
        .cfg_shift_ctrl         (cfg_shift_ctrl),
        .cfg_pin_base           (cfg_pin_base),
        .cfg_pin_side           (cfg_pin_side),
        .cfg_pin_width          (cfg_pin_width),
        .cfg_chain_out_en       (cfg_chain_out_en),
        .host_tx_push           (host_tx_push),
        .host_tx_data           (host_tx_data),
        .chain_rx_push          (chain_rx_push),
        .chain_rx_data          (chain_rx_data),
        .stream_tx_push         (1'b0),
        .stream_tx_data         (16'd0),
        .stream_tx_ack          (stream_tx_ack_unused),
        .host_rx_pop            (host_rx_pop),
        .stream_rx_pop          (1'b0),
        .stream_rx_ack          (stream_rx_ack_unused),
        .host_rx_data           (host_rx_data),
        .tx_fifo_full           (tx_fifo_full),
        .tx_fifo_empty          (tx_fifo_empty),
        .rx_fifo_full           (rx_fifo_full),
        .rx_fifo_empty          (rx_fifo_empty),
        .peer_tx_fifo_full      (peer_tx_fifo_full),
        .chain_tx_push          (chain_tx_push),
        .chain_tx_wdata         (chain_tx_wdata),
        .pin_in_filt            (pin_in_filt),
        .ext_trig_in            (ext_trig_in),
        .irq_flags_in           (irq_flags_in),
        .cfg_timestamp          (timestamp_q),
        .irq_set_mask           (irq_set_mask),
        .irq_clr_mask           (irq_clr_mask),
        .plse_hold              (plse_hold),
        .plse_crc_val           (plse_crc_val),
        .plse_pat_status        (plse_pat_status),
        .cdr_resync_pulse       (cdr_resync_pulse),
        .prng_lo_in             (16'h1337),
        .prng_step_pulse        (prng_step_pulse_unused),
        .plse_rx_en             (1'b0),
        .plse_rx_bit            (1'b0),
        .plse_rx_valid          (1'b0),
        .core_clk_en_out        (core_clk_en_out),
        .last_eff_div_out       (last_eff_div_out),
        .plse_rx_sample_en      (plse_rx_sample_en_unused),
        .plse_rx_push_blk       (plse_rx_push_blk_unused),
        .plse_tx_bit_valid      (plse_tx_bit_valid),
        .plse_tx_bit_val        (plse_tx_bit_val),
        .plse_tx_delay          (plse_tx_delay),
        .plse_fault_arm         (plse_fault_arm),
        .plse_set_bypass_valid  (plse_set_bypass_valid),
        .plse_set_bypass_val    (plse_set_bypass_val),
        .plse_inline_ctrl_valid (plse_inline_ctrl_valid),
        .plse_inline_ctrl_val   (plse_inline_ctrl_val),
        .xbar_od_lsb_wr         (xbar_od_lsb_wr),
        .xbar_od_lsb_val        (xbar_od_lsb_val),
        .inj_ctrl_valid         (inj_ctrl_valid),
        .inj_ctrl_cmd           (inj_ctrl_cmd),
        .inj_ctrl_arg           (inj_ctrl_arg),
        .trace_trig_valid       (trace_trig_valid),
        .trace_trig_cmd         (trace_trig_cmd),
        .trace_mark_pulse       (trace_mark_pulse),
        .pin_out_mask           (pin_out_mask),
        .pin_out_val            (pin_out_val),
        .pin_oe_mask            (pin_oe_mask),
        .pin_oe_val             (pin_oe_val),
        .next_pin_out_mask      (next_pin_out_mask_unused),
        .next_pin_out_val       (next_pin_out_val_unused),
        .next_pin_oe_mask       (next_pin_oe_mask_unused),
        .next_pin_oe_val        (next_pin_oe_val_unused),
        .stalled_out            (stalled_out),
        .fetch_stall_out        (fetch_stall_out),
        .pc_out                 (pc_out),
        .brkpt_hit_out          (brkpt_hit_out),
        .sram_parity_err_out    (sram_parity_err_out),
        .rx_ovf_out             (rx_ovf_out)
    );

    assign dbg_reg_x_out = u_core.reg_x;
    assign dbg_reg_y_out = u_core.reg_y;

    // Real IHP 512x32 SRAM behavioral macro with ena gating contract (.A_MEN(men & ena))
    RM_IHPSG13_1P_512x32_c2_bm_bist u_sram_imem0 (
        .A_CLK       (clk),
        .A_MEN       (imem_sram_men & ena),
        .A_WEN       (imem_sram_wen),
        .A_REN       (imem_sram_ren),
        .A_ADDR      (imem_sram_addr),
        .A_DIN       (imem_sram_wdata),
        .A_DLY       (1'b1),
        .A_DOUT      (imem_sram_dout),
        .A_BM        (32'hFFFF_FFFF),
        .A_BIST_CLK  (1'b0),
        .A_BIST_EN   (1'b0),
        .A_BIST_MEN  (1'b0),
        .A_BIST_WEN  (1'b0),
        .A_BIST_REN  (1'b0),
        .A_BIST_ADDR (9'd0),
        .A_BIST_DIN  (32'd0),
        .A_BIST_BM   (32'd0)
    );

    wire _unused_tb = &{
        next_pin_out_mask_unused, next_pin_out_val_unused,
        next_pin_oe_mask_unused, next_pin_oe_val_unused,
        plse_rx_sample_en_unused, prng_step_pulse_unused
    };

endmodule

`default_nettype wire
