`default_nettype none

/**
 * Top-Level Tiny Tapeout Module for Jane Street Protocol Emulator ASIC (v3.1).
 * Process: IHP 130nm CMOS5L (ihp-sg13cmos5l)
 * Canvas:  8x4 Tiles (1724.16 x 710.64 um, Confirmed Final for March 2027 Shuttle)
 * Clock:   60.0 MHz (16.667 ns, matched to RP2350 120 MHz / 2 carrier)
 * Memory:  3 x RM_IHPSG13_1P_512x32_c2_bm_bist (Core0 IMEM, Core1 IMEM, Trace LA)
 */
module tt_um_sandeep271958_uplse (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // Bidirectional inputs
    output wire [7:0] uio_out,  // Bidirectional outputs
    output wire [7:0] uio_oe,   // Bidirectional output enables (1 = output, 0 = input)
    input  wire       ena,      // Tiny Tapeout enable signal (active high)
    input  wire       clk,      // System clock (nominal 60.0 MHz, RP2350 carrier)
    input  wire       rst_n     // System reset (active low)
);

    // -----------------------------------------------------------------------
    // 1. 2-FF Async-Assert / Sync-Release Reset Synchronizer & Global Timestamp
    // -----------------------------------------------------------------------
    /* verilator lint_off SYNCASYNCNET */
    (* keep *) logic [1:0] rst_sync_pipe;
    /* verilator lint_on SYNCASYNCNET */
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rst_sync_pipe <= 2'b00;
        end else begin
            rst_sync_pipe <= {rst_sync_pipe[0], 1'b1};
        end
    end
    /* verilator lint_off SYNCASYNCNET */
    wire rst_sync_n = rst_sync_pipe[1];
    /* verilator lint_on SYNCASYNCNET */

    logic [15:0] timestamp_q;
    always_ff @(posedge clk or negedge rst_sync_n) begin
        if (!rst_sync_n) begin
            timestamp_q <= 16'd0;
        end else if (ena) begin
            timestamp_q <= timestamp_q + 16'd1;
        end
    end

    // -----------------------------------------------------------------------
    // 2. Inter-Core IRQ Flags
    // -----------------------------------------------------------------------
    logic [7:0] irq_flags;
    wire  [7:0] c0_irq_set, c0_irq_clr;
    wire  [7:0] c1_irq_set, c1_irq_clr;
    wire  [7:0] irq_host_clr_mask;

    wire [7:0] next_core_irq_flags = (irq_flags | c0_irq_set | c1_irq_set) &
                                     ~(c0_irq_clr | c1_irq_clr);
    wire [7:0] next_irq_flags = next_core_irq_flags & ~irq_host_clr_mask;

    always_ff @(posedge clk or negedge rst_sync_n) begin
        if (!rst_sync_n) begin
            irq_flags <= 8'h00;
        end else if (ena) begin
            irq_flags <= next_irq_flags;
        end
    end

    // -----------------------------------------------------------------------
    // 3. Host SPI Slave & Unified Register File (0x00..0x3F)
    // -----------------------------------------------------------------------
    wire        core0_en, core1_en;
    wire        core0_sw_rst, core1_sw_rst;
    wire        chain_01, chain_10;
    wire        dbg_step_c0, dbg_step_c1;
    wire        spi_miso_out;

    wire        c0_stalled, c1_stalled;
    wire        c0_fetch_stall, c1_fetch_stall;
    wire        c0_tx_full, c0_tx_empty, c0_rx_full, c0_rx_empty;
    wire        c1_tx_full, c1_tx_empty, c1_rx_full, c1_rx_empty;
    wire [8:0]  c0_pc, c1_pc;
    wire        c0_brkpt_hit, c1_brkpt_hit;
    wire        c0_sram_parity_err, c1_sram_parity_err;
    wire        c0_rx_ovf, c1_rx_ovf;
    wire        c0_crc_mismatch, c1_crc_mismatch;
    wire [15:0] c0_rx_rdata, c1_rx_rdata;
    wire [31:0] c0_crc_val, c1_crc_val;

    wire        c0_xbar_od_lsb_wr, c1_xbar_od_lsb_wr;
    wire [4:0]  c0_xbar_od_lsb_val, c1_xbar_od_lsb_val;

    wire [15:0] wire_mem_cfg;
    wire        hw_clear_go_pulse;
    wire [7:0]  trace_ctrl;
    wire        trace_ctrl_wr_pulse;
    wire        trace_clr_pulse;
    wire [15:0] trace_trig_mask;
    wire [15:0] trace_trig_val;
    wire [8:0]  trace_rd_addr;
    wire        trace_rd_addr_wr_pulse;
    wire        trace_rd_pop;
    wire        trace_wr_en;
    wire [8:0]  trace_wr_addr;
    wire [31:0] trace_wr_data;
    wire [15:0] stream_len;
    wire [15:0] assert_ctrl;
    wire [5:0]  assert_idx;
    wire        assert_sel_cfg_wr_en, assert_thresh_wr_en, assert_status_wr_en;
    wire [31:0] assert_cfg_wdata, assert_sel_cfg_rdata, assert_thresh_rdata, assert_log;
    wire [15:0] assert_status_wdata, assert_status;
    wire        assert_freeze_la, assert_irq_out;
    wire        assert_halt_cores, assert_arm_fault, assert_hiz_active;
    wire        xbar_drive_fight;
    wire [5:0]  assert_ext_trig_mask;
    wire [15:0] assert_bus;
    wire        prng_seed_wr_en;
    wire [31:0] prng_seed_wdata, prng_val;
    wire        c0_prng_step, c1_prng_step, trace_replay_fuzz_step;
    wire [31:0] trace_rd_data;
    wire [8:0]  trace_wr_ptr;
    wire        trace_full;
    wire        trace_wrapped;
    wire        trace_armed;
    wire        trace_triggered;
    wire        trace_hw_clear_busy;
    wire        replay_active;
    wire [7:0]  replay_uio_oe;
    wire [7:0]  replay_uio_out;
    wire [15:0] trace_bus;
    wire        stream_tx_req;
    wire        stream_tx_core_sel;
    wire [15:0] stream_tx_data;
    wire        c0_stream_tx_ack, c1_stream_tx_ack;
    wire        stream_rx_req;
    wire        stream_rx_core_sel;
    wire        c0_stream_rx_ack, c1_stream_rx_ack;

    wire        c0_imem_wr_en, c1_imem_wr_en;
    wire [8:0]  c0_imem_wr_addr, c1_imem_wr_addr;
    wire [31:0] c0_imem_wr_data, c1_imem_wr_data;
    wire        c0_crc_res_wr_en, c1_crc_res_wr_en;

    wire        c0_fsm_wr_en, c1_fsm_wr_en;
    wire [4:0]  c0_fsm_wr_addr, c1_fsm_wr_addr;
    wire [5:0]  c0_fsm_wr_data, c1_fsm_wr_data;
    wire [5:0]  c0_fsm_rdata, c1_fsm_rdata;
    wire [15:0] c0_plse_bit_clks, c1_plse_bit_clks;
    wire        c0_line_err, c1_line_err;
    wire        c0_stuff_err, c1_stuff_err;
    wire        c0_cdr_resync_pulse, c1_cdr_resync_pulse;

    wire        c0_tx_push, c0_rx_pop, c1_tx_push, c1_rx_pop;
    wire [15:0] c0_tx_wdata, c1_tx_wdata;

    wire [7:0]  xbar_ctrl, xbar_od_mask;
    wire [15:0] c0_div_int, c1_div_int;
    wire [7:0]  c0_div_frac, c1_div_frac;
    wire [15:0] c0_wrap_target, c1_wrap_target;
    wire [15:0] c0_wrap_end, c1_wrap_end;
    wire [15:0] c0_shift_ctrl, c1_shift_ctrl;
    wire [15:0] c0_pin_base, c1_pin_base;
    wire [15:0] c0_pin_side, c1_pin_side;
    wire [7:0]  c0_pin_width, c1_pin_width;
    wire [15:0] c0_plse_cfg, c1_plse_cfg;
    wire        c0_plse_cfg_wr_pulse, c1_plse_cfg_wr_pulse;
    wire [31:0] c0_plse_poly, c1_plse_poly;
    wire [31:0] c0_plse_init, c1_plse_init;
    wire [7:0]  c0_plse_ctrl, c1_plse_ctrl;
    wire        c0_plse_ctrl_wr_pulse, c1_plse_ctrl_wr_pulse;
    wire        c0_plse_crc_rst, c1_plse_crc_rst;
    wire [7:0]  c0_plse_filt, c1_plse_filt;
    wire [15:0] c0_plse_pat_match, c1_plse_pat_match;
    wire [15:0] c0_fault_cfg, c1_fault_cfg;
    wire        c0_fault_cfg_wr_pulse, c1_fault_cfg_wr_pulse;

    // u_pe_trace drives u_sram_trace status, replay outputs, and streaming FIFOs

    pe_host_spi u_host_spi (
        .clk                     (clk),
        .rst_n                   (rst_sync_n),
        .ena                     (ena),
        .spi_cs_n                (ui_in[0]),
        .spi_sclk                (ui_in[1]),
        .spi_mosi                (ui_in[2]),
        .spi_miso_out            (spi_miso_out),
        .c0_stalled              (c0_stalled),
        .c1_stalled              (c1_stalled),
        .c0_fetch_stall          (c0_fetch_stall),
        .c1_fetch_stall          (c1_fetch_stall),
        .c0_tx_full              (c0_tx_full),
        .c0_tx_empty             (c0_tx_empty),
        .c0_rx_full              (c0_rx_full),
        .c0_rx_empty             (c0_rx_empty),
        .c1_tx_full              (c1_tx_full),
        .c1_tx_empty             (c1_tx_empty),
        .c1_rx_full              (c1_rx_full),
        .c1_rx_empty             (c1_rx_empty),
        .c0_pc                   (c0_pc),
        .c1_pc                   (c1_pc),
        .c0_brkpt_hit            (c0_brkpt_hit),
        .c1_brkpt_hit            (c1_brkpt_hit),
        .c0_stuff_err            (c0_stuff_err),
        .c1_stuff_err            (c1_stuff_err),
        .c0_line_err             (c0_line_err),
        .c1_line_err             (c1_line_err),
        .c0_sram_parity_err      (c0_sram_parity_err),
        .c1_sram_parity_err      (c1_sram_parity_err),
        .c0_rx_ovf               (c0_rx_ovf),
        .c1_rx_ovf               (c1_rx_ovf),
        .c0_crc_mismatch         (c0_crc_mismatch),
        .c1_crc_mismatch         (c1_crc_mismatch),
        .c0_rx_fifo_rdata        (c0_rx_rdata),
        .c1_rx_fifo_rdata        (c1_rx_rdata),
        .irq_flags               (irq_flags),
        .c0_crc_val              (c0_crc_val),
        .c1_crc_val              (c1_crc_val),
        .c0_xbar_od_lsb_wr       (c0_xbar_od_lsb_wr),
        .c0_xbar_od_lsb_val      (c0_xbar_od_lsb_val),
        .c1_xbar_od_lsb_wr       (c1_xbar_od_lsb_wr),
        .c1_xbar_od_lsb_val      (c1_xbar_od_lsb_val),
        .trace_wr_ptr            (trace_wr_ptr),
        .trace_full              (trace_full),
        .trace_wrapped           (trace_wrapped),
        .trace_armed             (trace_armed),
        .trace_triggered         (trace_triggered),
        .trace_hw_clear_busy     (trace_hw_clear_busy),
        .trace_rd_data           (trace_rd_data),
        .wire_mem_cfg            (wire_mem_cfg),
        .hw_clear_go_pulse       (hw_clear_go_pulse),
        .trace_ctrl              (trace_ctrl),
        .trace_ctrl_wr_pulse     (trace_ctrl_wr_pulse),
        .trace_clr_pulse         (trace_clr_pulse),
        .trace_trig_mask         (trace_trig_mask),
        .trace_trig_val          (trace_trig_val),
        .trace_rd_addr           (trace_rd_addr),
        .trace_rd_addr_wr_pulse  (trace_rd_addr_wr_pulse),
        .trace_rd_pop            (trace_rd_pop),
        .trace_wr_en             (trace_wr_en),
        .trace_wr_addr           (trace_wr_addr),
        .trace_wr_data           (trace_wr_data),
        .stream_len              (stream_len),
        .assert_ctrl             (assert_ctrl),
        .assert_idx              (assert_idx),
        .assert_sel_cfg_wr_en    (assert_sel_cfg_wr_en),
        .assert_thresh_wr_en     (assert_thresh_wr_en),
        .assert_cfg_wdata        (assert_cfg_wdata),
        .assert_status_wr_en     (assert_status_wr_en),
        .assert_status_wdata     (assert_status_wdata),
        .assert_sel_cfg_rdata    (assert_sel_cfg_rdata),
        .assert_thresh_rdata     (assert_thresh_rdata),
        .assert_halt_cores       (assert_halt_cores),
        .assert_status           (assert_status),
        .assert_log              (assert_log),
        .prng_seed_wr_en         (prng_seed_wr_en),
        .prng_seed_wdata         (prng_seed_wdata),
        .prng_val                (prng_val),
        .c0_imem_wr_en           (c0_imem_wr_en),
        .c0_imem_wr_addr         (c0_imem_wr_addr),
        .c0_imem_wr_data         (c0_imem_wr_data),
        .c1_imem_wr_en           (c1_imem_wr_en),
        .c1_imem_wr_addr         (c1_imem_wr_addr),
        .c1_imem_wr_data         (c1_imem_wr_data),
        .c0_crc_res_wr_en        (c0_crc_res_wr_en),
        .c1_crc_res_wr_en        (c1_crc_res_wr_en),
        .c0_fsm_wr_en            (c0_fsm_wr_en),
        .c0_fsm_wr_addr          (c0_fsm_wr_addr),
        .c0_fsm_wr_data          (c0_fsm_wr_data),
        .c0_fsm_rdata            (c0_fsm_rdata),
        .c1_fsm_wr_en            (c1_fsm_wr_en),
        .c1_fsm_wr_addr          (c1_fsm_wr_addr),
        .c1_fsm_wr_data          (c1_fsm_wr_data),
        .c1_fsm_rdata            (c1_fsm_rdata),
        .c0_tx_push              (c0_tx_push),
        .c0_tx_wdata             (c0_tx_wdata),
        .c0_rx_pop               (c0_rx_pop),
        .c1_tx_push              (c1_tx_push),
        .c1_tx_wdata             (c1_tx_wdata),
        .c1_rx_pop               (c1_rx_pop),
        .irq_host_clr_mask       (irq_host_clr_mask),
        .core0_en                (core0_en),
        .core1_en                (core1_en),
        .core0_sw_rst            (core0_sw_rst),
        .core1_sw_rst            (core1_sw_rst),
        .chain_01                (chain_01),
        .chain_10                (chain_10),
        .dbg_step_c0             (dbg_step_c0),
        .dbg_step_c1             (dbg_step_c1),
        .xbar_ctrl               (xbar_ctrl),
        .xbar_od_mask            (xbar_od_mask),
        .c0_div_int              (c0_div_int),
        .c0_div_frac             (c0_div_frac),
        .c0_wrap_target          (c0_wrap_target),
        .c0_wrap_end             (c0_wrap_end),
        .c0_shift_ctrl           (c0_shift_ctrl),
        .c0_pin_base             (c0_pin_base),
        .c0_pin_side             (c0_pin_side),
        .c0_pin_width            (c0_pin_width),
        .c0_plse_cfg             (c0_plse_cfg),
        .c0_plse_cfg_wr_pulse    (c0_plse_cfg_wr_pulse),
        .c0_plse_poly            (c0_plse_poly),
        .c0_plse_init            (c0_plse_init),
        .c0_plse_ctrl            (c0_plse_ctrl),
        .c0_plse_ctrl_wr_pulse   (c0_plse_ctrl_wr_pulse),
        .c0_plse_crc_reset_pulse (c0_plse_crc_rst),
        .c0_plse_filt            (c0_plse_filt),
        .c0_plse_pat_match       (c0_plse_pat_match),
        .c0_fault_cfg            (c0_fault_cfg),
        .c0_fault_cfg_wr_pulse   (c0_fault_cfg_wr_pulse),
        .c0_plse_bit_clks        (c0_plse_bit_clks),
        .c1_div_int              (c1_div_int),
        .c1_div_frac             (c1_div_frac),
        .c1_wrap_target          (c1_wrap_target),
        .c1_wrap_end             (c1_wrap_end),
        .c1_shift_ctrl           (c1_shift_ctrl),
        .c1_pin_base             (c1_pin_base),
        .c1_pin_side             (c1_pin_side),
        .c1_pin_width            (c1_pin_width),
        .c1_plse_cfg             (c1_plse_cfg),
        .c1_plse_cfg_wr_pulse    (c1_plse_cfg_wr_pulse),
        .c1_plse_poly            (c1_plse_poly),
        .c1_plse_init            (c1_plse_init),
        .c1_plse_ctrl            (c1_plse_ctrl),
        .c1_plse_ctrl_wr_pulse   (c1_plse_ctrl_wr_pulse),
        .c1_plse_crc_reset_pulse (c1_plse_crc_rst),
        .c1_plse_filt            (c1_plse_filt),
        .c1_plse_pat_match       (c1_plse_pat_match),
        .c1_fault_cfg            (c1_fault_cfg),
        .c1_fault_cfg_wr_pulse   (c1_fault_cfg_wr_pulse),
        .c1_plse_bit_clks        (c1_plse_bit_clks)
    );

    // -----------------------------------------------------------------------
    // 4. Dual Micro-Engine Cores (v3.1) & Dual 512x32 IMEM SRAM Macros
    // -----------------------------------------------------------------------
    wire [8:0]  c0_imem_sram_addr, c1_imem_sram_addr;
    wire        c0_imem_sram_men,  c1_imem_sram_men;
    wire        c0_imem_sram_ren,  c1_imem_sram_ren;
    wire        c0_imem_sram_wen,  c1_imem_sram_wen;
    wire [31:0] c0_imem_sram_wdata, c1_imem_sram_wdata;
    wire [31:0] c0_imem_sram_dout,  c1_imem_sram_dout;

    (* keep *)
    RM_IHPSG13_1P_512x32_c2_bm_bist u_sram_imem0 (
        .A_CLK       (clk),
        .A_MEN       (c0_imem_sram_men & ena),
        .A_WEN       (c0_imem_sram_wen),
        .A_REN       (c0_imem_sram_ren),
        .A_ADDR      (c0_imem_sram_addr),
        .A_DIN       (c0_imem_sram_wdata),
        .A_DLY       (1'b1),
        .A_DOUT      (c0_imem_sram_dout),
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

    (* keep *)
    RM_IHPSG13_1P_512x32_c2_bm_bist u_sram_imem1 (
        .A_CLK       (clk),
        .A_MEN       (c1_imem_sram_men & ena),
        .A_WEN       (c1_imem_sram_wen),
        .A_REN       (c1_imem_sram_ren),
        .A_ADDR      (c1_imem_sram_addr),
        .A_DIN       (c1_imem_sram_wdata),
        .A_DLY       (1'b1),
        .A_DOUT      (c1_imem_sram_dout),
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

    wire [23:0] c0_pin_in_raw, c1_pin_in_raw;
    wire [23:0] c0_pin_in_filt, c1_pin_in_filt;
    wire        ext_trig_sync;

    wire [23:0] c0_out_mask, c0_out_val, c0_oe_mask, c0_oe_val;
    wire [23:0] c0_next_out_mask, c0_next_out_val, c0_next_oe_mask, c0_next_oe_val;
    wire [23:0] c1_out_mask, c1_out_val, c1_oe_mask, c1_oe_val;
    wire [23:0] c1_next_out_mask, c1_next_out_val, c1_next_oe_mask, c1_next_oe_val;

    wire [23:0] c0_eff_reg_mask, c0_eff_reg_val;
    wire [7:0]  c0_eff_reg_oe;
    wire [23:0] c0_eff_next_mask, c0_eff_next_val, c0_eff_next_oe_mask, c0_eff_next_oe_val;
    wire [23:0] c1_eff_reg_mask, c1_eff_reg_val;
    wire [7:0]  c1_eff_reg_oe;
    wire [23:0] c1_eff_next_mask, c1_eff_next_val, c1_eff_next_oe_mask, c1_eff_next_oe_val;

    wire        c0_clk_en, c1_clk_en;
    wire [15:0] c0_eff_div, c1_eff_div;
    wire        c0_plse_hold, c1_plse_hold;
    wire        c0_pat_status, c1_pat_status;
    wire        c0_rx_en, c0_rx_bit, c0_rx_valid, c0_rx_sample_en, c0_rx_push_blk;
    wire        c1_rx_en, c1_rx_bit, c1_rx_valid, c1_rx_sample_en, c1_rx_push_blk;
    wire        c0_tx_pin_reg, c1_tx_pin_reg;
    wire        c0_peer_tx_in = c1_tx_pin_reg;
    wire        c1_peer_tx_in = c0_tx_pin_reg;
    wire        c0_tx_bit_valid, c0_tx_bit_val, c0_set_bypass_valid, c0_inline_ctrl_valid;
    wire [4:0]  c0_tx_delay;
    wire        c0_fault_arm;
    wire [1:0]  c0_set_bypass_val;
    wire [4:0]  c0_inline_ctrl_val;
    wire [2:0]  c0_inj_ctrl_cmd;
    wire [8:0]  c0_inj_ctrl_arg;
    wire        c0_inj_ctrl_valid, c0_trace_trig_valid, c0_trace_mark_pulse;
    wire [1:0]  c0_trace_trig_cmd;

    wire        c1_tx_bit_valid, c1_tx_bit_val, c1_set_bypass_valid, c1_inline_ctrl_valid;
    wire [4:0]  c1_tx_delay;
    wire        c1_fault_arm;
    wire [1:0]  c1_set_bypass_val;
    wire [4:0]  c1_inline_ctrl_val;
    wire [2:0]  c1_inj_ctrl_cmd;
    wire [8:0]  c1_inj_ctrl_arg;
    wire        c1_inj_ctrl_valid, c1_trace_trig_valid, c1_trace_mark_pulse;
    wire [1:0]  c1_trace_trig_cmd;

    wire        c0_chain_tx_push, c1_chain_tx_push;
    wire [15:0] c0_chain_tx_wdata, c1_chain_tx_wdata;

    pe_core #(
        .DEFAULT_OUT_BASE (5'd10),
        .DEFAULT_IN_BASE  (5'd0)
    ) u_core0 (
        .clk                    (clk),
        .rst_n                  (rst_sync_n),
        .ena                    (ena),
        .core_en                (core0_en),
        .sw_rst                 (core0_sw_rst),
        .dbg_step               (dbg_step_c0),
        .imem_wr_en             (c0_imem_wr_en),
        .imem_wr_addr           (c0_imem_wr_addr),
        .imem_wr_data           (c0_imem_wr_data),
        .imem_sram_addr         (c0_imem_sram_addr),
        .imem_sram_men          (c0_imem_sram_men),
        .imem_sram_ren          (c0_imem_sram_ren),
        .imem_sram_wen          (c0_imem_sram_wen),
        .imem_sram_wdata        (c0_imem_sram_wdata),
        .imem_sram_dout         (c0_imem_sram_dout),
        .cfg_div_int            (c0_div_int),
        .cfg_div_frac           (c0_div_frac),
        .cfg_wrap_target        (c0_wrap_target),
        .cfg_wrap_end           (c0_wrap_end),
        .cfg_shift_ctrl         (c0_shift_ctrl),
        .cfg_pin_base           (c0_pin_base),
        .cfg_pin_side           (c0_pin_side),
        .cfg_pin_width          (c0_pin_width),
        .cfg_chain_out_en       (chain_01),
        .host_tx_push           (c0_tx_push),
        .host_tx_data           (c0_tx_wdata),
        .chain_rx_push          (c1_chain_tx_push),
        .chain_rx_data          (c1_chain_tx_wdata),
        .stream_tx_push         (stream_tx_req && !stream_tx_core_sel),
        .stream_tx_data         (stream_tx_data),
        .stream_tx_ack          (c0_stream_tx_ack),
        .host_rx_pop            (c0_rx_pop),
        .stream_rx_pop          (stream_rx_req && !stream_rx_core_sel),
        .stream_rx_ack          (c0_stream_rx_ack),
        .host_rx_data           (c0_rx_rdata),
        .tx_fifo_full           (c0_tx_full),
        .tx_fifo_empty          (c0_tx_empty),
        .rx_fifo_full           (c0_rx_full),
        .rx_fifo_empty          (c0_rx_empty),
        .peer_tx_fifo_full      (c1_tx_full),
        .chain_tx_push          (c0_chain_tx_push),
        .chain_tx_wdata         (c0_chain_tx_wdata),
        .pin_in_filt            (c0_pin_in_filt),
        .ext_trig_in            (ext_trig_sync),
        .irq_flags_in           (irq_flags),
        .cfg_timestamp          (timestamp_q),
        .irq_set_mask           (c0_irq_set),
        .irq_clr_mask           (c0_irq_clr),
        .plse_hold              (c0_plse_hold),
        .plse_crc_val           (c0_crc_val),
        .plse_pat_status        (c0_pat_status),
        .cdr_resync_pulse       (c0_cdr_resync_pulse),
        .prng_lo_in             (prng_val[15:0]),
        .prng_step_pulse        (c0_prng_step),
        .plse_rx_en             (c0_rx_en),
        .plse_rx_bit            (c0_rx_bit),
        .plse_rx_valid          (c0_rx_valid),
        .core_clk_en_out        (c0_clk_en),
        .last_eff_div_out       (c0_eff_div),
        .plse_rx_sample_en      (c0_rx_sample_en),
        .plse_rx_push_blk       (c0_rx_push_blk),
        .plse_tx_bit_valid      (c0_tx_bit_valid),
        .plse_tx_bit_val        (c0_tx_bit_val),
        .plse_tx_delay          (c0_tx_delay),
        .plse_fault_arm         (c0_fault_arm),
        .plse_set_bypass_valid  (c0_set_bypass_valid),
        .plse_set_bypass_val    (c0_set_bypass_val),
        .plse_inline_ctrl_valid (c0_inline_ctrl_valid),
        .plse_inline_ctrl_val   (c0_inline_ctrl_val),
        .xbar_od_lsb_wr         (c0_xbar_od_lsb_wr),
        .xbar_od_lsb_val        (c0_xbar_od_lsb_val),
        .inj_ctrl_valid         (c0_inj_ctrl_valid),
        .inj_ctrl_cmd           (c0_inj_ctrl_cmd),
        .inj_ctrl_arg           (c0_inj_ctrl_arg),
        .trace_trig_valid       (c0_trace_trig_valid),
        .trace_trig_cmd         (c0_trace_trig_cmd),
        .trace_mark_pulse       (c0_trace_mark_pulse),
        .pin_out_mask           (c0_out_mask),
        .pin_out_val            (c0_out_val),
        .pin_oe_mask            (c0_oe_mask),
        .pin_oe_val             (c0_oe_val),
        .next_pin_out_mask      (c0_next_out_mask),
        .next_pin_out_val       (c0_next_out_val),
        .next_pin_oe_mask       (c0_next_oe_mask),
        .next_pin_oe_val        (c0_next_oe_val),
        .stalled_out            (c0_stalled),
        .fetch_stall_out        (c0_fetch_stall),
        .pc_out                 (c0_pc),
        .brkpt_hit_out          (c0_brkpt_hit),
        .sram_parity_err_out    (c0_sram_parity_err),
        .rx_ovf_out             (c0_rx_ovf)
    );

    // -----------------------------------------------------------------------
    // 5. Universal Physical-Layer Shaper Engines (U-PLSE v3.5)
    //    (4-State FSM LUTs, Signed-Trim RX CDR, RX Destuffer, TX+RX CRC-32)
    // -----------------------------------------------------------------------
    pe_plse u_plse0 (
        .clk                  (clk),
        .rst_n                (rst_sync_n),
        .ena                  (ena),
        .core_en              (core0_en),
        .sw_rst               (core0_sw_rst),
        .cfg_plse_cfg         (c0_plse_cfg),
        .plse_cfg_wr_pulse    (c0_plse_cfg_wr_pulse),
        .cfg_bit_clks         (c0_plse_bit_clks),
        .cfg_cdr_en           (c0_wrap_target[15]),
        .cfg_rx_destuff_en    (c0_shift_ctrl[15]),
        .cfg_crc_poly         (c0_plse_poly),
        .cfg_crc_init         (c0_plse_init),
        .cfg_crc_ctrl         (c0_plse_ctrl),
        .crc_ctrl_wr_pulse    (c0_plse_ctrl_wr_pulse),
        .crc_reset_pulse      (c0_plse_crc_rst),
        .crc_residue_wr_en    (c0_crc_res_wr_en),
        .crc_residue_wdata    (c0_imem_wr_data),
        .cfg_filt_ctrl        (c0_plse_filt),
        .cfg_pat_match        (c0_plse_pat_match),
        .cfg_fault_cfg        (c0_fault_cfg),
        .fault_cfg_wr_pulse   (c0_fault_cfg_wr_pulse),
        .ext_fault_arm        (assert_arm_fault),
        .fsm_wr_en            (c0_fsm_wr_en),
        .fsm_addr             (c0_fsm_wr_addr),
        .fsm_wr_data          (c0_fsm_wr_data),
        .fsm_rdata            (c0_fsm_rdata),
        .peer_tx_in           (c0_peer_tx_in),
        .core_clk_en          (c0_clk_en),
        .tx_bit_valid         (c0_tx_bit_valid),
        .tx_bit_val           (c0_tx_bit_val),
        .fault_arm_in         (c0_fault_arm),
        .inj_ctrl_valid       (c0_inj_ctrl_valid),
        .inj_ctrl_cmd         (c0_inj_ctrl_cmd),
        .set_bypass_valid     (c0_set_bypass_valid),
        .set_bypass_val       (c0_set_bypass_val),
        .inline_ctrl_valid    (c0_inline_ctrl_valid),
        .inline_ctrl_val      (c0_inline_ctrl_val),
        .out_base             (c0_pin_base[4:0]),
        .in_base              (c0_pin_base[14:10]),
        .set_count            ((c0_pin_width[7:4] == 4'd0) ? 4'd1 : c0_pin_width[7:4]),
        .rx_sample_en         (c0_rx_sample_en),
        .rx_push_blk          (c0_rx_push_blk),
        .core_out_mask        (c0_out_mask),
        .core_out_val         (c0_out_val),
        .core_oe_mask         (c0_oe_mask),
        .core_oe_val          (c0_oe_val),
        .core_next_out_mask   (c0_next_out_mask),
        .core_next_out_val    (c0_next_out_val),
        .core_next_oe_mask    (c0_next_oe_mask),
        .core_next_oe_val     (c0_next_oe_val),
        .pin_in_raw           (c0_pin_in_raw),
        .plse_hold            (c0_plse_hold),
        .crc_val_out          (c0_crc_val),
        .pat_status_out       (c0_pat_status),
        .pin_in_filt          (c0_pin_in_filt),
        .rx_en_out            (c0_rx_en),
        .rx_bit_out           (c0_rx_bit),
        .rx_valid_out         (c0_rx_valid),
        .line_err_out         (c0_line_err),
        .stuff_err_out        (c0_stuff_err),
        .crc_mismatch_out     (c0_crc_mismatch),
        .cdr_resync_pulse_out (c0_cdr_resync_pulse),
        .tx_pin_reg_out       (c0_tx_pin_reg),
        .eff_reg_oe_val       (c0_eff_reg_oe),
        .eff_reg_out_mask     (c0_eff_reg_mask),
        .eff_reg_out_val      (c0_eff_reg_val),
        .eff_next_out_mask    (c0_eff_next_mask),
        .eff_next_out_val     (c0_eff_next_val),
        .eff_next_oe_mask     (c0_eff_next_oe_mask),
        .eff_next_oe_val      (c0_eff_next_oe_val)
    );

    pe_core #(
        .DEFAULT_OUT_BASE (5'd12),
        .DEFAULT_IN_BASE  (5'd7)
    ) u_core1 (
        .clk                    (clk),
        .rst_n                  (rst_sync_n),
        .ena                    (ena),
        .core_en                (core1_en),
        .sw_rst                 (core1_sw_rst),
        .dbg_step               (dbg_step_c1),
        .imem_wr_en             (c1_imem_wr_en),
        .imem_wr_addr           (c1_imem_wr_addr),
        .imem_wr_data           (c1_imem_wr_data),
        .imem_sram_addr         (c1_imem_sram_addr),
        .imem_sram_men          (c1_imem_sram_men),
        .imem_sram_ren          (c1_imem_sram_ren),
        .imem_sram_wen          (c1_imem_sram_wen),
        .imem_sram_wdata        (c1_imem_sram_wdata),
        .imem_sram_dout         (c1_imem_sram_dout),
        .cfg_div_int            (c1_div_int),
        .cfg_div_frac           (c1_div_frac),
        .cfg_wrap_target        (c1_wrap_target),
        .cfg_wrap_end           (c1_wrap_end),
        .cfg_shift_ctrl         (c1_shift_ctrl),
        .cfg_pin_base           (c1_pin_base),
        .cfg_pin_side           (c1_pin_side),
        .cfg_pin_width          (c1_pin_width),
        .cfg_chain_out_en       (chain_10),
        .host_tx_push           (c1_tx_push),
        .host_tx_data           (c1_tx_wdata),
        .chain_rx_push          (c0_chain_tx_push),
        .chain_rx_data          (c0_chain_tx_wdata),
        .stream_tx_push         (stream_tx_req && stream_tx_core_sel),
        .stream_tx_data         (stream_tx_data),
        .stream_tx_ack          (c1_stream_tx_ack),
        .host_rx_pop            (c1_rx_pop),
        .stream_rx_pop          (stream_rx_req && stream_rx_core_sel),
        .stream_rx_ack          (c1_stream_rx_ack),
        .host_rx_data           (c1_rx_rdata),
        .tx_fifo_full           (c1_tx_full),
        .tx_fifo_empty          (c1_tx_empty),
        .rx_fifo_full           (c1_rx_full),
        .rx_fifo_empty          (c1_rx_empty),
        .peer_tx_fifo_full      (c0_tx_full),
        .chain_tx_push          (c1_chain_tx_push),
        .chain_tx_wdata         (c1_chain_tx_wdata),
        .pin_in_filt            (c1_pin_in_filt),
        .ext_trig_in            (ext_trig_sync),
        .irq_flags_in           (irq_flags),
        .cfg_timestamp          (timestamp_q),
        .irq_set_mask           (c1_irq_set),
        .irq_clr_mask           (c1_irq_clr),
        .plse_hold              (c1_plse_hold),
        .plse_crc_val           (c1_crc_val),
        .plse_pat_status        (c1_pat_status),
        .cdr_resync_pulse       (c1_cdr_resync_pulse),
        .prng_lo_in             (prng_val[15:0]),
        .prng_step_pulse        (c1_prng_step),
        .plse_rx_en             (c1_rx_en),
        .plse_rx_bit            (c1_rx_bit),
        .plse_rx_valid          (c1_rx_valid),
        .core_clk_en_out        (c1_clk_en),
        .last_eff_div_out       (c1_eff_div),
        .plse_rx_sample_en      (c1_rx_sample_en),
        .plse_rx_push_blk       (c1_rx_push_blk),
        .plse_tx_bit_valid      (c1_tx_bit_valid),
        .plse_tx_bit_val        (c1_tx_bit_val),
        .plse_tx_delay          (c1_tx_delay),
        .plse_fault_arm         (c1_fault_arm),
        .plse_set_bypass_valid  (c1_set_bypass_valid),
        .plse_set_bypass_val    (c1_set_bypass_val),
        .plse_inline_ctrl_valid (c1_inline_ctrl_valid),
        .plse_inline_ctrl_val   (c1_inline_ctrl_val),
        .xbar_od_lsb_wr         (c1_xbar_od_lsb_wr),
        .xbar_od_lsb_val        (c1_xbar_od_lsb_val),
        .inj_ctrl_valid         (c1_inj_ctrl_valid),
        .inj_ctrl_cmd           (c1_inj_ctrl_cmd),
        .inj_ctrl_arg           (c1_inj_ctrl_arg),
        .trace_trig_valid       (c1_trace_trig_valid),
        .trace_trig_cmd         (c1_trace_trig_cmd),
        .trace_mark_pulse       (c1_trace_mark_pulse),
        .pin_out_mask           (c1_out_mask),
        .pin_out_val            (c1_out_val),
        .pin_oe_mask            (c1_oe_mask),
        .pin_oe_val             (c1_oe_val),
        .next_pin_out_mask      (c1_next_out_mask),
        .next_pin_out_val       (c1_next_out_val),
        .next_pin_oe_mask       (c1_next_oe_mask),
        .next_pin_oe_val        (c1_next_oe_val),
        .stalled_out            (c1_stalled),
        .fetch_stall_out        (c1_fetch_stall),
        .pc_out                 (c1_pc),
        .brkpt_hit_out          (c1_brkpt_hit),
        .sram_parity_err_out    (c1_sram_parity_err),
        .rx_ovf_out             (c1_rx_ovf)
    );

    pe_plse u_plse1 (
        .clk                  (clk),
        .rst_n                (rst_sync_n),
        .ena                  (ena),
        .core_en              (core1_en),
        .sw_rst               (core1_sw_rst),
        .cfg_plse_cfg         (c1_plse_cfg),
        .plse_cfg_wr_pulse    (c1_plse_cfg_wr_pulse),
        .cfg_bit_clks         (c1_plse_bit_clks),
        .cfg_cdr_en           (c1_wrap_target[15]),
        .cfg_rx_destuff_en    (c1_shift_ctrl[15]),
        .cfg_crc_poly         (c1_plse_poly),
        .cfg_crc_init         (c1_plse_init),
        .cfg_crc_ctrl         (c1_plse_ctrl),
        .crc_ctrl_wr_pulse    (c1_plse_ctrl_wr_pulse),
        .crc_reset_pulse      (c1_plse_crc_rst),
        .crc_residue_wr_en    (c1_crc_res_wr_en),
        .crc_residue_wdata    (c1_imem_wr_data),
        .cfg_filt_ctrl        (c1_plse_filt),
        .cfg_pat_match        (c1_plse_pat_match),
        .cfg_fault_cfg        (c1_fault_cfg),
        .fault_cfg_wr_pulse   (c1_fault_cfg_wr_pulse),
        .ext_fault_arm        (assert_arm_fault),
        .fsm_wr_en            (c1_fsm_wr_en),
        .fsm_addr             (c1_fsm_wr_addr),
        .fsm_wr_data          (c1_fsm_wr_data),
        .fsm_rdata            (c1_fsm_rdata),
        .peer_tx_in           (c1_peer_tx_in),
        .core_clk_en          (c1_clk_en),
        .tx_bit_valid         (c1_tx_bit_valid),
        .tx_bit_val           (c1_tx_bit_val),
        .fault_arm_in         (c1_fault_arm),
        .inj_ctrl_valid       (c1_inj_ctrl_valid),
        .inj_ctrl_cmd         (c1_inj_ctrl_cmd),
        .set_bypass_valid     (c1_set_bypass_valid),
        .set_bypass_val       (c1_set_bypass_val),
        .inline_ctrl_valid    (c1_inline_ctrl_valid),
        .inline_ctrl_val      (c1_inline_ctrl_val),
        .out_base             (c1_pin_base[4:0]),
        .in_base              (c1_pin_base[14:10]),
        .set_count            ((c1_pin_width[7:4] == 4'd0) ? 4'd1 : c1_pin_width[7:4]),
        .rx_sample_en         (c1_rx_sample_en),
        .rx_push_blk          (c1_rx_push_blk),
        .core_out_mask        (c1_out_mask),
        .core_out_val         (c1_out_val),
        .core_oe_mask         (c1_oe_mask),
        .core_oe_val          (c1_oe_val),
        .core_next_out_mask   (c1_next_out_mask),
        .core_next_out_val    (c1_next_out_val),
        .core_next_oe_mask    (c1_next_oe_mask),
        .core_next_oe_val     (c1_next_oe_val),
        .pin_in_raw           (c1_pin_in_raw),
        .plse_hold            (c1_plse_hold),
        .crc_val_out          (c1_crc_val),
        .pat_status_out       (c1_pat_status),
        .pin_in_filt          (c1_pin_in_filt),
        .rx_en_out            (c1_rx_en),
        .rx_bit_out           (c1_rx_bit),
        .rx_valid_out         (c1_rx_valid),
        .line_err_out         (c1_line_err),
        .stuff_err_out        (c1_stuff_err),
        .crc_mismatch_out     (c1_crc_mismatch),
        .cdr_resync_pulse_out (c1_cdr_resync_pulse),
        .tx_pin_reg_out       (c1_tx_pin_reg),
        .eff_reg_oe_val       (c1_eff_reg_oe),
        .eff_reg_out_mask     (c1_eff_reg_mask),
        .eff_reg_out_val      (c1_eff_reg_val),
        .eff_next_out_mask    (c1_eff_next_mask),
        .eff_next_out_val     (c1_eff_next_val),
        .eff_next_oe_mask     (c1_eff_next_oe_mask),
        .eff_next_oe_val      (c1_eff_next_oe_val)
    );

    // -----------------------------------------------------------------------
    // 6. Tri-Modal 2 KB Wire Memory Controller (`pe_trace`) & `u_sram_trace`
    // -----------------------------------------------------------------------
    wire [8:0]  trace_sram_addr_q;
    wire        trace_sram_men_q;
    wire        trace_sram_ren_q;
    wire        trace_sram_wen_q;
    wire [31:0] trace_sram_din_q;
    wire [31:0] trace_sram_dout;

    pe_trace u_pe_trace (
        .clk                    (clk),
        .rst_n                  (rst_sync_n),
        .ena                    (ena),
        .wire_mem_cfg           (wire_mem_cfg),
        .hw_clear_go_pulse      (hw_clear_go_pulse),
        .trace_ctrl             (trace_ctrl),
        .trace_ctrl_wr_pulse    (trace_ctrl_wr_pulse),
        .trace_clr_pulse        (trace_clr_pulse),
        .trace_trig_mask        (trace_trig_mask),
        .trace_trig_val         (trace_trig_val),
        .trace_rd_addr          (trace_rd_addr),
        .trace_rd_addr_wr_pulse (trace_rd_addr_wr_pulse),
        .trace_rd_pop           (trace_rd_pop),
        .trace_wr_en            (trace_wr_en),
        .trace_wr_addr          (trace_wr_addr),
        .trace_wr_data          (trace_wr_data),
        .stream_len             (stream_len),
        .trace_wr_ptr           (trace_wr_ptr),
        .trace_full             (trace_full),
        .trace_wrapped          (trace_wrapped),
        .trace_armed            (trace_armed),
        .trace_triggered        (trace_triggered),
        .trace_hw_clear_busy    (trace_hw_clear_busy),
        .trace_rd_data          (trace_rd_data),
        .trace_bus              (trace_bus),
        .c0_trace_trig_valid    (c0_trace_trig_valid),
        .c0_trace_trig_cmd      (c0_trace_trig_cmd),
        .c0_trace_mark_pulse    (c0_trace_mark_pulse),
        .c1_trace_trig_valid    (c1_trace_trig_valid),
        .c1_trace_trig_cmd      (c1_trace_trig_cmd),
        .c1_trace_mark_pulse    (c1_trace_mark_pulse),
        .ext_freeze_la          (assert_freeze_la),
        .prng_val               (prng_val),
        .replay_fuzz_step       (trace_replay_fuzz_step),
        .replay_active          (replay_active),
        .replay_uio_oe          (replay_uio_oe),
        .replay_uio_out         (replay_uio_out),
        .stream_tx_req          (stream_tx_req),
        .stream_tx_core_sel     (stream_tx_core_sel),
        .stream_tx_data         (stream_tx_data),
        .c0_stream_tx_ack       (c0_stream_tx_ack),
        .c1_stream_tx_ack       (c1_stream_tx_ack),
        .stream_rx_req          (stream_rx_req),
        .stream_rx_core_sel     (stream_rx_core_sel),
        .c0_stream_rx_ack       (c0_stream_rx_ack),
        .c1_stream_rx_ack       (c1_stream_rx_ack),
        .c0_rx_rdata            (c0_rx_rdata),
        .c1_rx_rdata            (c1_rx_rdata),
        .sram_dout              (trace_sram_dout),
        .sram_addr_q            (trace_sram_addr_q),
        .sram_men_q             (trace_sram_men_q),
        .sram_ren_q             (trace_sram_ren_q),
        .sram_wen_q             (trace_sram_wen_q),
        .sram_din_q             (trace_sram_din_q)
    );

    (* keep *)
    RM_IHPSG13_1P_512x32_c2_bm_bist u_sram_trace (
        .A_CLK       (clk),
        .A_MEN       (trace_sram_men_q & ena),
        .A_WEN       (trace_sram_wen_q),
        .A_REN       (trace_sram_ren_q),
        .A_ADDR      (trace_sram_addr_q),
        .A_DIN       (trace_sram_din_q),
        .A_DLY       (1'b1),
        .A_DOUT      (trace_sram_dout),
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

    // -----------------------------------------------------------------------
    // 6b. 32-Bit Galois LFSR PRNG (`pe_prng`) & Temporal Assert Monitor (`pe_assert`)
    // -----------------------------------------------------------------------
    pe_prng u_pe_prng (
        .clk        (clk),
        .rst_n      (rst_sync_n),
        .ena        (ena),
        .seed_wr_en (prng_seed_wr_en),
        .seed_wdata (prng_seed_wdata),
        .step_en    (c0_prng_step | c1_prng_step | trace_replay_fuzz_step),
        .prng_val   (prng_val)
    );

    wire [7:0] c0_err_byte = {xbar_drive_fight, c0_crc_mismatch, c0_fetch_stall, c0_rx_ovf,
                              c0_sram_parity_err, c0_line_err, c0_stuff_err, c0_brkpt_hit};
    wire [7:0] c1_err_byte = {xbar_drive_fight, c1_crc_mismatch, c1_fetch_stall, c1_rx_ovf,
                              c1_sram_parity_err, c1_line_err, c1_stuff_err, c1_brkpt_hit};

    pe_assert u_pe_assert (
        .clk                  (clk),
        .rst_n                (rst_sync_n),
        .ena                  (ena),
        .sw_rst_both          (core0_sw_rst && core1_sw_rst),
        .assert_ctrl          (assert_ctrl),
        .assert_idx           (assert_idx),
        .sel_cfg_wr_en        (assert_sel_cfg_wr_en),
        .thresh_wr_en         (assert_thresh_wr_en),
        .cfg_wdata            (assert_cfg_wdata),
        .status_wr_en         (assert_status_wr_en),
        .status_wdata         (assert_status_wdata),
        .sel_cfg_rdata        (assert_sel_cfg_rdata),
        .thresh_rdata         (assert_thresh_rdata),
        .assert_status        (assert_status),
        .assert_log           (assert_log),
        .assert_bus           (assert_bus),
        .c0_eff_reg_val       (c0_eff_reg_val[15:0]),
        .c1_eff_reg_val       (c1_eff_reg_val[15:0]),
        .c0_err_byte          (c0_err_byte),
        .c1_err_byte          (c1_err_byte),
        .assert_halt_cores    (assert_halt_cores),
        .assert_arm_fault     (assert_arm_fault),
        .assert_hiz_active    (assert_hiz_active),
        .assert_freeze_la     (assert_freeze_la),
        .assert_irq_out       (assert_irq_out),
        .assert_ext_trig_mask (assert_ext_trig_mask)
    );

    // -----------------------------------------------------------------------
    // 7. Registered 24-Pin Crossbar
    // -----------------------------------------------------------------------
    pe_crossbar u_crossbar (
        .clk                  (clk),
        .rst_n                (rst_sync_n),
        .ena                  (ena),
        .xbar_ctrl            (xbar_ctrl),
        .xbar_od_mask         (xbar_od_mask),
        .irq_flags            (next_core_irq_flags),
        .alert_irq            (c0_brkpt_hit | c1_brkpt_hit | c0_sram_parity_err | c1_sram_parity_err | trace_full | assert_irq_out),
        .assert_hiz_active    (assert_hiz_active),
        .assert_ext_trig_mask (assert_ext_trig_mask),
        .spi_miso_out         (spi_miso_out),
        .ui_in                (ui_in),
        .uio_in               (uio_in),
        .c0_eff_mask          (c0_eff_reg_mask),
        .c0_eff_val           (c0_eff_reg_val),
        .c0_eff_oe_val        (c0_eff_reg_oe),
        .c1_eff_mask          (c1_eff_reg_mask),
        .c1_eff_val           (c1_eff_reg_val),
        .c1_eff_oe_val        (c1_eff_reg_oe),
        .c0_next_out_mask     (c0_eff_next_mask),
        .c0_next_out_val      (c0_eff_next_val),
        .c0_next_oe_mask      (c0_eff_next_oe_mask),
        .c0_next_oe_val       (c0_eff_next_oe_val),
        .c1_next_out_mask     (c1_eff_next_mask),
        .c1_next_out_val      (c1_eff_next_val),
        .c1_next_oe_mask      (c1_eff_next_oe_mask),
        .c1_next_oe_val       (c1_eff_next_oe_val),
        .replay_active        (replay_active),
        .replay_uio_oe        (replay_uio_oe),
        .replay_uio_out       (replay_uio_out),
        .c0_pin_in_raw        (c0_pin_in_raw),
        .c1_pin_in_raw        (c1_pin_in_raw),
        .ext_trig_sync        (ext_trig_sync),
        .trace_bus            (trace_bus),
        .assert_bus           (assert_bus),
        .drive_fight_err      (xbar_drive_fight),
        .uo_out               (uo_out),
        .uio_out              (uio_out),
        .uio_oe               (uio_oe)
    );

    wire _unused_m2 = &{
        c0_plse_cfg[15:14],
        c1_plse_cfg[15:14],
        c0_eff_div, c1_eff_div,
        c0_tx_delay, c1_tx_delay,
        c0_inj_ctrl_arg, c1_inj_ctrl_arg,
        c0_eff_reg_val[23:16], c1_eff_reg_val[23:16]
    };

`ifdef FORMAL
    pe_top_formal u_formal_top (
        .clk               (clk),
        .rst_n             (rst_n),
        .rst_sync_n        (rst_sync_n),
        .ena               (ena),
        .irq_flags         (irq_flags),
        .c0_irq_set        (c0_irq_set),
        .c1_irq_set        (c1_irq_set),
        .irq_host_clr_mask (irq_host_clr_mask)
    );
`endif

endmodule

`default_nettype wire
