`default_nettype none

/**
 * Top-Level Tiny Tapeout Module for Jane Street Protocol Emulator ASIC
 * Process: IHP 130nm CMOS5L (ihp-sg13cmos5l)
 * Canvas:  8x4 Tiles (Confirmed Final for March 2027 CMOS5L Shuttle)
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
    // 2-FF Async-Assert / Sync-Release Reset Synchronizer (T2.2a)
    // -----------------------------------------------------------------------
    // Asserts immediately when !rst_n (even without clk); releases synchronously
    // on posedge clk so reset deassertion is fully timed across the 60 MHz tree.
    (* keep *) logic [1:0] rst_sync_pipe;
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rst_sync_pipe <= 2'b00;
        end else begin
            rst_sync_pipe <= {rst_sync_pipe[0], 1'b1};
        end
    end
    wire rst_sync_n = rst_sync_pipe[1];

    // -----------------------------------------------------------------------
    // Inter-Core IRQ Flags & Synchronization
    // -----------------------------------------------------------------------
    logic [7:0] irq_flags;
    wire  [7:0] c0_irq_set, c0_irq_clr;
    wire  [7:0] c1_irq_set, c1_irq_clr;
    wire  [7:0] irq_host_clr_mask;

    wire [7:0] next_core_irq_flags = (irq_flags | c0_irq_set | c1_irq_set) &
                                     ~(c0_irq_clr | c1_irq_clr);
    wire [7:0] next_irq_flags = next_core_irq_flags & ~irq_host_clr_mask;

    always_ff @(posedge clk) begin
        if (!rst_sync_n) begin
            irq_flags <= 8'h00;
        end else if (ena) begin
            irq_flags <= next_irq_flags;
        end
    end

    // -----------------------------------------------------------------------
    // Host SPI Slave & Register File
    // -----------------------------------------------------------------------
    wire        core0_en, core1_en;
    wire        core0_sw_rst, core1_sw_rst;
    wire        spi_miso_out;

    wire        c0_stalled, c1_stalled;
    wire        c0_tx_full, c0_tx_empty, c0_rx_full, c0_rx_empty;
    wire        c1_tx_full, c1_tx_empty, c1_rx_full, c1_rx_empty;
    wire [4:0]  c0_pc_unused, c1_pc_unused;
    wire [15:0] c0_rx_rdata, c1_rx_rdata;
    wire [15:0] c0_crc_val, c1_crc_val;

    wire        c0_imem_wr_en, c1_imem_wr_en;
    wire [4:0]  c0_imem_wr_addr, c1_imem_wr_addr;
    wire [17:0] c0_imem_wr_data, c1_imem_wr_data;

    wire        c0_tx_push, c0_rx_pop, c1_tx_push, c1_rx_pop;
    wire [15:0] c0_tx_wdata, c1_tx_wdata;

    wire [15:0] c0_div_int, c1_div_int;
    wire [7:0]  c0_div_frac, c1_div_frac;
    wire [7:0]  c0_plse_line, c1_plse_line;
    wire        c0_plse_line_wr, c1_plse_line_wr;
    wire [15:0] c0_plse_poly, c1_plse_poly;
    wire [15:0] c0_plse_init, c1_plse_init;
    wire [7:0]  c0_plse_ctrl, c1_plse_ctrl;
    wire        c0_plse_ctrl_wr, c1_plse_ctrl_wr;
    wire        c0_plse_crc_rst, c1_plse_crc_rst;
    wire [7:0]  c0_plse_filt, c1_plse_filt;
    wire [15:0] xbar_pin_map;
    wire [7:0]  xbar_ctrl;
    wire [15:0] c0_exec_ctrl, c0_shift_ctrl, c0_pin_base, c0_pin_side;
    wire [7:0]  c0_pin_width;
    wire [15:0] c1_exec_ctrl, c1_shift_ctrl, c1_pin_base, c1_pin_side;
    wire [7:0]  c1_pin_width;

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
        .c0_tx_full              (c0_tx_full),
        .c0_tx_empty             (c0_tx_empty),
        .c0_rx_empty             (c0_rx_empty),
        .c1_tx_full              (c1_tx_full),
        .c1_tx_empty             (c1_tx_empty),
        .c1_rx_empty             (c1_rx_empty),
        .c0_rx_fifo_rdata        (c0_rx_rdata),
        .c1_rx_fifo_rdata        (c1_rx_rdata),
        .irq_flags               (irq_flags),
        .c0_crc_val              (c0_crc_val),
        .c1_crc_val              (c1_crc_val),
        .c0_imem_wr_en           (c0_imem_wr_en),
        .c0_imem_wr_addr         (c0_imem_wr_addr),
        .c0_imem_wr_data         (c0_imem_wr_data),
        .c1_imem_wr_en           (c1_imem_wr_en),
        .c1_imem_wr_addr         (c1_imem_wr_addr),
        .c1_imem_wr_data         (c1_imem_wr_data),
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
        .c0_div_int              (c0_div_int),
        .c0_div_frac             (c0_div_frac),
        .c1_div_int              (c1_div_int),
        .c1_div_frac             (c1_div_frac),
        .c0_plse_line            (c0_plse_line),
        .c0_plse_line_wr_pulse   (c0_plse_line_wr),
        .c0_plse_poly            (c0_plse_poly),
        .c0_plse_init            (c0_plse_init),
        .c0_plse_ctrl            (c0_plse_ctrl),
        .c0_plse_ctrl_wr_pulse   (c0_plse_ctrl_wr),
        .c0_plse_crc_reset_pulse (c0_plse_crc_rst),
        .c0_plse_filt            (c0_plse_filt),
        .c1_plse_line            (c1_plse_line),
        .c1_plse_line_wr_pulse   (c1_plse_line_wr),
        .c1_plse_poly            (c1_plse_poly),
        .c1_plse_init            (c1_plse_init),
        .c1_plse_ctrl            (c1_plse_ctrl),
        .c1_plse_ctrl_wr_pulse   (c1_plse_ctrl_wr),
        .c1_plse_crc_reset_pulse (c1_plse_crc_rst),
        .c1_plse_filt            (c1_plse_filt),
        .xbar_pin_map            (xbar_pin_map),
        .xbar_ctrl               (xbar_ctrl),
        .c0_exec_ctrl            (c0_exec_ctrl),
        .c0_shift_ctrl           (c0_shift_ctrl),
        .c0_pin_base             (c0_pin_base),
        .c0_pin_side             (c0_pin_side),
        .c0_pin_width            (c0_pin_width),
        .c1_exec_ctrl            (c1_exec_ctrl),
        .c1_shift_ctrl           (c1_shift_ctrl),
        .c1_pin_base             (c1_pin_base),
        .c1_pin_side             (c1_pin_side),
        .c1_pin_width            (c1_pin_width)
    );

    // -----------------------------------------------------------------------
    // Dual Micro-Engine Cores & Dual U-PLSE Engines
    // -----------------------------------------------------------------------
    wire [23:0] c0_pin_in_raw, c1_pin_in_raw;
    wire [23:0] c0_pin_in_filt, c1_pin_in_filt;
    wire [23:0] c0_out_mask, c0_out_val, c0_oe_mask, c0_oe_val;
    wire [23:0] c0_next_out_mask, c0_next_out_val, c0_next_oe_mask, c0_next_oe_val;
    wire [23:0] c1_out_mask, c1_out_val, c1_oe_mask, c1_oe_val;
    wire [23:0] c1_next_out_mask, c1_next_out_val, c1_next_oe_mask, c1_next_oe_val;

    wire [23:0] c0_eff_reg_mask, c0_eff_reg_val;
    wire [23:0] c0_eff_next_mask, c0_eff_next_val, c0_eff_next_oe_mask, c0_eff_next_oe_val;
    wire [23:0] c1_eff_reg_mask, c1_eff_reg_val;
    wire [23:0] c1_eff_next_mask, c1_eff_next_val, c1_eff_next_oe_mask, c1_eff_next_oe_val;

    wire        c0_clk_en, c1_clk_en;
    wire [15:0] c0_eff_div, c1_eff_div;
    wire        c0_plse_hold, c1_plse_hold;
    wire        c0_se0_status, c1_se0_status;
    wire        c0_tx_bit_valid, c0_tx_bit_val, c0_set_bypass_valid, c0_inline_ctrl_valid;
    wire [3:0]  c0_tx_delay;
    wire [1:0]  c0_set_bypass_val;
    wire [4:0]  c0_inline_ctrl_val;
    wire        c1_tx_bit_valid, c1_tx_bit_val, c1_set_bypass_valid, c1_inline_ctrl_valid;
    wire [3:0]  c1_tx_delay;
    wire [1:0]  c1_set_bypass_val;
    wire [4:0]  c1_inline_ctrl_val;

    pe_core #(
        .DEFAULT_OUT_BASE (5'd10),
        .DEFAULT_IN_BASE  (5'd0)
    ) u_core0 (
        .clk                    (clk),
        .rst_n                  (rst_sync_n),
        .ena                    (ena),
        .core_en                (core0_en),
        .sw_rst                 (core0_sw_rst),
        .imem_wr_en             (c0_imem_wr_en),
        .imem_wr_addr           (c0_imem_wr_addr),
        .imem_wr_data           (c0_imem_wr_data),
        .cfg_div_int            (c0_div_int),
        .cfg_div_frac           (c0_div_frac),
        .cfg_exec_ctrl          (c0_exec_ctrl),
        .cfg_shift_ctrl         (c0_shift_ctrl),
        .cfg_pin_base           (c0_pin_base),
        .cfg_pin_side           (c0_pin_side),
        .cfg_pin_width          (c0_pin_width),
        .host_tx_push           (c0_tx_push),
        .host_tx_data           (c0_tx_wdata),
        .host_rx_pop            (c0_rx_pop),
        .host_rx_data           (c0_rx_rdata),
        .tx_fifo_full           (c0_tx_full),
        .tx_fifo_empty          (c0_tx_empty),
        .rx_fifo_full           (c0_rx_full),
        .rx_fifo_empty          (c0_rx_empty),
        .pin_in_filt            (c0_pin_in_filt),
        .irq_flags_in           (irq_flags),
        .irq_set_mask           (c0_irq_set),
        .irq_clr_mask           (c0_irq_clr),
        .plse_hold              (c0_plse_hold),
        .plse_crc_val           (c0_crc_val),
        .plse_se0_status        (c0_se0_status),
        .core_clk_en_out        (c0_clk_en),
        .last_eff_div_out       (c0_eff_div),
        .plse_tx_bit_valid      (c0_tx_bit_valid),
        .plse_tx_bit_val        (c0_tx_bit_val),
        .plse_tx_delay          (c0_tx_delay),
        .plse_set_bypass_valid  (c0_set_bypass_valid),
        .plse_set_bypass_val    (c0_set_bypass_val),
        .plse_inline_ctrl_valid (c0_inline_ctrl_valid),
        .plse_inline_ctrl_val   (c0_inline_ctrl_val),
        .pin_out_mask           (c0_out_mask),
        .pin_out_val            (c0_out_val),
        .pin_oe_mask            (c0_oe_mask),
        .pin_oe_val             (c0_oe_val),
        .next_pin_out_mask      (c0_next_out_mask),
        .next_pin_out_val       (c0_next_out_val),
        .next_pin_oe_mask       (c0_next_oe_mask),
        .next_pin_oe_val        (c0_next_oe_val),
        .stalled_out            (c0_stalled),
        .pc_out                 (c0_pc_unused)
    );

    pe_plse u_plse0 (
        .clk                (clk),
        .rst_n              (rst_sync_n),
        .ena                (ena),
        .core_en            (core0_en),
        .sw_rst             (core0_sw_rst),
        .cfg_line_ctrl      (c0_plse_line),
        .line_ctrl_wr_pulse (c0_plse_line_wr),
        .cfg_crc_poly       (c0_plse_poly),
        .cfg_crc_init       (c0_plse_init),
        .cfg_crc_ctrl       (c0_plse_ctrl),
        .crc_ctrl_wr_pulse  (c0_plse_ctrl_wr),
        .crc_reset_pulse    (c0_plse_crc_rst),
        .cfg_filt_ctrl      (c0_plse_filt),
        .core_clk_en        (c0_clk_en),
        .last_eff_div       (c0_eff_div),
        .tx_bit_valid       (c0_tx_bit_valid),
        .tx_bit_val         (c0_tx_bit_val),
        .tx_delay           (c0_tx_delay),
        .set_bypass_valid   (c0_set_bypass_valid),
        .set_bypass_val     (c0_set_bypass_val),
        .inline_ctrl_valid  (c0_inline_ctrl_valid),
        .inline_ctrl_val    (c0_inline_ctrl_val),
        .out_base           (c0_pin_base[4:0]),
        .set_count          ((c0_pin_width[7:4] == 4'd0) ? 4'd1 : c0_pin_width[7:4]),
        .core_out_mask      (c0_out_mask),
        .core_out_val       (c0_out_val),
        .core_oe_mask       (c0_oe_mask),
        .core_oe_val        (c0_oe_val),
        .core_next_out_mask (c0_next_out_mask),
        .core_next_out_val  (c0_next_out_val),
        .core_next_oe_mask  (c0_next_oe_mask),
        .core_next_oe_val   (c0_next_oe_val),
        .pin_in_raw         (c0_pin_in_raw),
        .plse_hold          (c0_plse_hold),
        .crc_val_out        (c0_crc_val),
        .se0_status_out     (c0_se0_status),
        .pin_in_filt        (c0_pin_in_filt),
        .eff_reg_out_mask   (c0_eff_reg_mask),
        .eff_reg_out_val    (c0_eff_reg_val),
        .eff_next_out_mask  (c0_eff_next_mask),
        .eff_next_out_val   (c0_eff_next_val),
        .eff_next_oe_mask   (c0_eff_next_oe_mask),
        .eff_next_oe_val    (c0_eff_next_oe_val)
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
        .imem_wr_en             (c1_imem_wr_en),
        .imem_wr_addr           (c1_imem_wr_addr),
        .imem_wr_data           (c1_imem_wr_data),
        .cfg_div_int            (c1_div_int),
        .cfg_div_frac           (c1_div_frac),
        .cfg_exec_ctrl          (c1_exec_ctrl),
        .cfg_shift_ctrl         (c1_shift_ctrl),
        .cfg_pin_base           (c1_pin_base),
        .cfg_pin_side           (c1_pin_side),
        .cfg_pin_width          (c1_pin_width),
        .host_tx_push           (c1_tx_push),
        .host_tx_data           (c1_tx_wdata),
        .host_rx_pop            (c1_rx_pop),
        .host_rx_data           (c1_rx_rdata),
        .tx_fifo_full           (c1_tx_full),
        .tx_fifo_empty          (c1_tx_empty),
        .rx_fifo_full           (c1_rx_full),
        .rx_fifo_empty          (c1_rx_empty),
        .pin_in_filt            (c1_pin_in_filt),
        .irq_flags_in           (irq_flags),
        .irq_set_mask           (c1_irq_set),
        .irq_clr_mask           (c1_irq_clr),
        .plse_hold              (c1_plse_hold),
        .plse_crc_val           (c1_crc_val),
        .plse_se0_status        (c1_se0_status),
        .core_clk_en_out        (c1_clk_en),
        .last_eff_div_out       (c1_eff_div),
        .plse_tx_bit_valid      (c1_tx_bit_valid),
        .plse_tx_bit_val        (c1_tx_bit_val),
        .plse_tx_delay          (c1_tx_delay),
        .plse_set_bypass_valid  (c1_set_bypass_valid),
        .plse_set_bypass_val    (c1_set_bypass_val),
        .plse_inline_ctrl_valid (c1_inline_ctrl_valid),
        .plse_inline_ctrl_val   (c1_inline_ctrl_val),
        .pin_out_mask           (c1_out_mask),
        .pin_out_val            (c1_out_val),
        .pin_oe_mask            (c1_oe_mask),
        .pin_oe_val             (c1_oe_val),
        .next_pin_out_mask      (c1_next_out_mask),
        .next_pin_out_val       (c1_next_out_val),
        .next_pin_oe_mask       (c1_next_oe_mask),
        .next_pin_oe_val        (c1_next_oe_val),
        .stalled_out            (c1_stalled),
        .pc_out                 (c1_pc_unused)
    );

    pe_plse u_plse1 (
        .clk                (clk),
        .rst_n              (rst_sync_n),
        .ena                (ena),
        .core_en            (core1_en),
        .sw_rst             (core1_sw_rst),
        .cfg_line_ctrl      (c1_plse_line),
        .line_ctrl_wr_pulse (c1_plse_line_wr),
        .cfg_crc_poly       (c1_plse_poly),
        .cfg_crc_init       (c1_plse_init),
        .cfg_crc_ctrl       (c1_plse_ctrl),
        .crc_ctrl_wr_pulse  (c1_plse_ctrl_wr),
        .crc_reset_pulse    (c1_plse_crc_rst),
        .cfg_filt_ctrl      (c1_plse_filt),
        .core_clk_en        (c1_clk_en),
        .last_eff_div       (c1_eff_div),
        .tx_bit_valid       (c1_tx_bit_valid),
        .tx_bit_val         (c1_tx_bit_val),
        .tx_delay           (c1_tx_delay),
        .set_bypass_valid   (c1_set_bypass_valid),
        .set_bypass_val     (c1_set_bypass_val),
        .inline_ctrl_valid  (c1_inline_ctrl_valid),
        .inline_ctrl_val    (c1_inline_ctrl_val),
        .out_base           (c1_pin_base[4:0]),
        .set_count          ((c1_pin_width[7:4] == 4'd0) ? 4'd1 : c1_pin_width[7:4]),
        .core_out_mask      (c1_out_mask),
        .core_out_val       (c1_out_val),
        .core_oe_mask       (c1_oe_mask),
        .core_oe_val        (c1_oe_val),
        .core_next_out_mask (c1_next_out_mask),
        .core_next_out_val  (c1_next_out_val),
        .core_next_oe_mask  (c1_next_oe_mask),
        .core_next_oe_val   (c1_next_oe_val),
        .pin_in_raw         (c1_pin_in_raw),
        .plse_hold          (c1_plse_hold),
        .crc_val_out        (c1_crc_val),
        .se0_status_out     (c1_se0_status),
        .pin_in_filt        (c1_pin_in_filt),
        .eff_reg_out_mask   (c1_eff_reg_mask),
        .eff_reg_out_val    (c1_eff_reg_val),
        .eff_next_out_mask  (c1_eff_next_mask),
        .eff_next_out_val   (c1_eff_next_val),
        .eff_next_oe_mask   (c1_eff_next_oe_mask),
        .eff_next_oe_val    (c1_eff_next_oe_val)
    );

    // -----------------------------------------------------------------------
    // Registered 24-Pin Crossbar
    // -----------------------------------------------------------------------
    pe_crossbar u_crossbar (
        .clk              (clk),
        .rst_n            (rst_sync_n),
        .ena              (ena),
        .xbar_ctrl        (xbar_ctrl),
        .irq_flags        (next_core_irq_flags),
        .spi_miso_out     (spi_miso_out),
        .ui_in            (ui_in),
        .uio_in           (uio_in),
        .c0_eff_mask      (c0_eff_reg_mask),
        .c0_eff_val       (c0_eff_reg_val),
        .c1_eff_mask      (c1_eff_reg_mask),
        .c1_eff_val       (c1_eff_reg_val),
        .c0_next_out_mask (c0_eff_next_mask),
        .c0_next_out_val  (c0_eff_next_val),
        .c0_next_oe_mask  (c0_eff_next_oe_mask),
        .c0_next_oe_val   (c0_eff_next_oe_val),
        .c1_next_out_mask (c1_eff_next_mask),
        .c1_next_out_val  (c1_eff_next_val),
        .c1_next_oe_mask  (c1_eff_next_oe_mask),
        .c1_next_oe_val   (c1_eff_next_oe_val),
        .c0_pin_in_raw    (c0_pin_in_raw),
        .c1_pin_in_raw    (c1_pin_in_raw),
        .uo_out           (uo_out),
        .uio_out          (uio_out),
        .uio_oe           (uio_oe)
    );

    wire _unused_m2 = &{
        c0_rx_full, c1_rx_full, c0_pc_unused, c1_pc_unused, xbar_pin_map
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
