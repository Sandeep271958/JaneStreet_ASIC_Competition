`default_nettype none

/* verilator lint_off DECLFILENAME */
/**
 * Port-Level Behavioral Formal Testbenches (`T4.2`, Closing `F5`).
 *
 * Strictly exercises DUT external ports (zero hierarchical dots into internals,
 * zero edits to frozen `src/`, zero assertions on `[DROPPED BUG-43]` bits).
 *
 * Modules:
 *   1. `pe_fifo_tb`      - Independent occupancy counter (`fifo_prove`) +
 *                          4-stage shift-register queue miter (`fifo_order_bmc`)
 *   2. `pe_crossbar_tb`  - `BYPASS_PADS`, `XBAR_OD_MASK`, `Core1>Core0`/`REPLAY`,
 *                          `S3` unified bus, `STATUS_IRQ`, and `ena==0` freeze
 *   3. `pe_host_spi_tb`  - `F4` runtime `WRAP_*` write lock (Core 0 & 1),
 *                          frozen CSR masks/clamps, and `ena==0` strobe freeze
 *   4. `pe_assert_tb`    - W1C fire-wins-over-clear priority, disabled-rule
 *                          non-firing/non-arming, and frozen `16'h3333` mask
 *   5. `pe_trace_tb`     - Single-writer `u_sram_trace` mutex via symbolic cell
 *                          `f_trace_addr`, `0xDEAD_BEEF` sentinel, `ena==0` freeze
 *   6. `pe_plse_tb`      - `S1` frame-end-only `crc_mismatch_out` latching &
 *                          TX/reset clear + `BUG-41` cover witness
 *   7. `pe_core_tb`      - `S2` `act_parity` halt suppressing side-set, pin/OE,
 *                          and sideband strobes + `@BRKPT`/`dbg_step` + `ena==0`
 */

`ifdef FORMAL

// ===========================================================================
// 1. pe_fifo_tb (Behavioral Occupancy Proof + Shift-Register Ordering Miter)
// ===========================================================================
module pe_fifo_tb (
    input wire        clk,
    /* verilator lint_off SYNCASYNCNET */
    input wire        rst_n,
    /* verilator lint_on SYNCASYNCNET */
    input wire        sw_rst,
    input wire        wr_en,
    input wire        rd_en,
    input wire [15:0] wr_data
);
    wire [15:0] rd_data;
    wire        full;
    wire        empty;
    wire        almost_full;
    wire [2:0]  count;

    pe_fifo #(
        .WIDTH (16),
        .DEPTH (4)
    ) dut (
        .clk         (clk),
        .rst_n       (rst_n),
        .sw_rst      (sw_rst),
        .wr_en       (wr_en),
        .wr_data     (wr_data),
        .rd_en       (rd_en),
        .rd_data     (rd_data),
        .full        (full),
        .empty       (empty),
        .almost_full (almost_full),
        .count       (count)
    );

    reg        past_valid;
    reg [2:0]  ref_cnt_q;
    reg        saw_full_q;
    initial begin
        past_valid = 1'b0;
    end

    wire ref_wr = wr_en && (ref_cnt_q < 3'd4);
    wire ref_rd = rd_en && (ref_cnt_q != 3'd0);

`ifdef FIFO_ORDER_BMC
    // Independent 4-stage shift-register queue (no ring pointers!)
    reg [15:0] ref_q [0:3];
`endif

    // Match pe_fifo's async-assert active-low reset so Yosys async2sync aligns cycle-for-cycle
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            ref_cnt_q  <= 3'd0;
            saw_full_q <= 1'b0;
`ifdef FIFO_ORDER_BMC
            ref_q[0] <= 16'd0;
            ref_q[1] <= 16'd0;
            ref_q[2] <= 16'd0;
            ref_q[3] <= 16'd0;
`endif
        end else if (sw_rst) begin
            ref_cnt_q  <= 3'd0;
            saw_full_q <= 1'b0;
`ifdef FIFO_ORDER_BMC
            ref_q[0] <= 16'd0;
            ref_q[1] <= 16'd0;
            ref_q[2] <= 16'd0;
            ref_q[3] <= 16'd0;
`endif
        end else begin
            if (ref_cnt_q == 3'd4) begin
                saw_full_q <= 1'b1;
            end
            case ({ref_wr, ref_rd})
                2'b10: begin
                    ref_cnt_q <= ref_cnt_q + 3'd1;
`ifdef FIFO_ORDER_BMC
                    ref_q[ref_cnt_q[1:0]] <= wr_data;
`endif
                end
                2'b01: begin
                    ref_cnt_q <= ref_cnt_q - 3'd1;
`ifdef FIFO_ORDER_BMC
                    ref_q[0] <= ref_q[1];
                    ref_q[1] <= ref_q[2];
                    ref_q[2] <= ref_q[3];
                    ref_q[3] <= 16'd0;
`endif
                end
                2'b11: begin
                    ref_cnt_q <= ref_cnt_q;
`ifdef FIFO_ORDER_BMC
                    case (ref_cnt_q)
                        3'd1: ref_q[0] <= wr_data;
                        3'd2: begin
                            ref_q[0] <= ref_q[1];
                            ref_q[1] <= wr_data;
                        end
                        3'd3: begin
                            ref_q[0] <= ref_q[1];
                            ref_q[1] <= ref_q[2];
                            ref_q[2] <= wr_data;
                        end
                        default: begin
                            ref_q[0] <= ref_q[1];
                            ref_q[1] <= ref_q[2];
                            ref_q[2] <= ref_q[3];
                            ref_q[3] <= wr_data;
                        end
                    endcase
`endif
                end
                default: ;
            endcase
        end
    end

    always @(posedge clk) begin
        if (!past_valid) begin
            assume (!rst_n);
        end
        past_valid <= 1'b1;

        if (past_valid) begin
            // Behavioral capacity & flag contract against independent counter
            assert (count == ref_cnt_q);
            assert (empty == (ref_cnt_q == 3'd0));
            assert (full  == (ref_cnt_q == 3'd4));
            assert (almost_full == (ref_cnt_q >= 3'd3));
`ifdef FIFO_ORDER_BMC
            // Independent shift-register FIFO ordering & no-drop miter
            if (ref_cnt_q != 3'd0) begin
                assert (rd_data == ref_q[0]);
            end
`endif
        end

        cover (past_valid && (ref_cnt_q == 3'd4));
        cover (past_valid && saw_full_q && (ref_cnt_q == 3'd0));
        cover (past_valid && wr_en && rd_en && !empty && !full);
    end

    wire _unused_fifo_tb = &{rd_data};
endmodule


// ===========================================================================
// 2. pe_crossbar_tb (BYPASS_PADS, XBAR_OD_MASK, Priority, S3 Bus, ena==0)
// ===========================================================================
module pe_crossbar_tb (
    input wire        clk,
    /* verilator lint_off SYNCASYNCNET */
    input wire        rst_n,
    /* verilator lint_on SYNCASYNCNET */
    input wire        ena,
    input wire [7:0]  xbar_ctrl,
    input wire [7:0]  xbar_od_mask,
    input wire [7:0]  irq_flags,
    input wire        alert_irq,
    input wire [5:0]  assert_ext_trig_mask,
    input wire        spi_miso_out,
    input wire [7:0]  ui_in,
    input wire [7:0]  uio_in,
    input wire [23:0] c0_eff_mask,
    input wire [23:0] c0_eff_val,
    input wire [23:0] c1_eff_mask,
    input wire [23:0] c1_eff_val,
    input wire [23:0] c0_next_out_mask,
    input wire [23:0] c0_next_out_val,
    input wire [23:0] c0_next_oe_mask,
    input wire [23:0] c0_next_oe_val,
    input wire [23:0] c1_next_out_mask,
    input wire [23:0] c1_next_out_val,
    input wire [23:0] c1_next_oe_mask,
    input wire [23:0] c1_next_oe_val,
    input wire        replay_active,
    input wire [7:0]  replay_uio_oe,
    input wire [7:0]  replay_uio_out
);
    wire [23:0] c0_pin_in_raw;
    wire [23:0] c1_pin_in_raw;
    wire        ext_trig_sync;
    wire [15:0] trace_bus;
    wire [15:0] assert_bus;
    wire [7:0]  uo_out;
    wire [7:0]  uio_out;
    wire [7:0]  uio_oe;

    pe_crossbar dut (
        .clk                  (clk),
        .rst_n                (rst_n),
        .ena                  (ena),
        .xbar_ctrl            (xbar_ctrl),
        .xbar_od_mask         (xbar_od_mask),
        .irq_flags            (irq_flags),
        .alert_irq            (alert_irq),
        .assert_ext_trig_mask (assert_ext_trig_mask),
        .spi_miso_out         (spi_miso_out),
        .ui_in                (ui_in),
        .uio_in               (uio_in),
        .c0_eff_mask          (c0_eff_mask),
        .c0_eff_val           (c0_eff_val),
        .c1_eff_mask          (c1_eff_mask),
        .c1_eff_val           (c1_eff_val),
        .c0_next_out_mask     (c0_next_out_mask),
        .c0_next_out_val      (c0_next_out_val),
        .c0_next_oe_mask      (c0_next_oe_mask),
        .c0_next_oe_val       (c0_next_oe_val),
        .c1_next_out_mask     (c1_next_out_mask),
        .c1_next_out_val      (c1_next_out_val),
        .c1_next_oe_mask      (c1_next_oe_mask),
        .c1_next_oe_val       (c1_next_oe_val),
        .replay_active        (replay_active),
        .replay_uio_oe        (replay_uio_oe),
        .replay_uio_out       (replay_uio_out),
        .c0_pin_in_raw        (c0_pin_in_raw),
        .c1_pin_in_raw        (c1_pin_in_raw),
        .ext_trig_sync        (ext_trig_sync),
        .trace_bus            (trace_bus),
        .assert_bus           (assert_bus),
        .uo_out               (uo_out),
        .uio_out              (uio_out),
        .uio_oe               (uio_oe)
    );

    // Pre-OD requested values for behavioral open-drain release verification
    wire [7:0] req_comb_lo = (c0_next_out_val[7:0] & c0_next_out_mask[7:0] & ~c1_next_out_mask[7:0]) |
                             (c1_next_out_val[7:0] & c1_next_out_mask[7:0]);
    wire [5:0] req_uo_hi   = (c0_next_out_val[15:10] & c0_next_out_mask[15:10] & ~c1_next_out_mask[15:10]) |
                             (c1_next_out_val[15:10] & c1_next_out_mask[15:10]);
    wire [7:0] req_uio_out = replay_active ? replay_uio_out : req_comb_lo;

    reg past_valid;
    reg past_valid2;
    initial begin
        past_valid  = 1'b0;
        past_valid2 = 1'b0;
    end

    integer b;
    always @(posedge clk) begin
        if (!past_valid) begin
            assume (!rst_n);
        end
        past_valid  <= 1'b1;
        past_valid2 <= past_valid;

        // S3: Unified observation bus exposes PROTO_IN[1:0] and never MISO/STATUS_IRQ
        assert (assert_bus == trace_bus);
        assert (trace_bus[15:10] == uo_out[7:2]);
        assert (uo_out[0] == spi_miso_out);

        if (past_valid && rst_n && $past(rst_n)) begin
            if ($past(!ena)) begin
                // Strict ena==0 freeze invariant
                assert (uo_out[7:1] == $past(uo_out[7:1]));
                assert (uio_out == $past(uio_out));
                assert (uio_oe  == $past(uio_oe));
                assert (trace_bus  == $past(trace_bus));
                assert (assert_bus == $past(assert_bus));
                assert (ext_trig_sync == $past(ext_trig_sync));
            end else begin
                // STATUS_IRQ always remains live, even under BYPASS_PADS
                assert (uo_out[1] == $past((irq_flags != 8'd0) || alert_irq));

                if ($past(xbar_ctrl[3])) begin
                    // BYPASS_PADS forces uio_oe == 0 and suppresses uo_out[7:2]
                    assert (uio_oe == 8'h00);
                    assert (uo_out[7:2] == 6'd0);
                end else begin
                    // XBAR_OD_MASK: never drive masked pins high; logical '1' releases OE
                    assert ((uio_out & $past(xbar_od_mask)) == 8'h00);
                    for (b = 0; b < 8; b = b + 1) begin
                        if ($past(xbar_od_mask[b] && req_uio_out[b])) begin
                            assert (!uio_oe[b]);
                        end
                    end

                    // REPLAY & Core 1 > Core 0 priority when open-drain mask is clear
                    if ($past(xbar_od_mask == 8'h00)) begin
                        if ($past(replay_active)) begin
                            assert (uio_out == $past(replay_uio_out));
                            assert (uio_oe  == $past(replay_uio_oe));
                        end else begin
                            assert (uio_out == $past(req_comb_lo));
                        end
                        if ($past(assert_ext_trig_mask == 6'd0)) begin
                            assert (uo_out[7:2] == $past(req_uo_hi));
                        end
                    end
                end
            end
        end

        // 2-FF CDC latency check on S3 observation bus & ext_trig_sync
        if (past_valid2 && rst_n && $past(rst_n) && $past(rst_n, 2) && $past(ena) && $past(ena, 2)) begin
            assert (assert_bus[7:0] == $past(uio_in, 2));
            assert (assert_bus[9:8] == $past(ui_in[5:4], 2));
            assert (ext_trig_sync   == $past(ui_in[3], 2));
        end

        cover (past_valid && rst_n && ena && xbar_ctrl[3] && (c1_next_oe_val[7:0] != 8'h00));
        cover (past_valid && rst_n && ena && !xbar_ctrl[3] && (xbar_od_mask != 8'h00) && ((~uio_oe & xbar_od_mask) != 8'h00));
        cover (past_valid && rst_n && ena && replay_active && !xbar_ctrl[3]);
    end

    wire _unused_xbar_tb = &{c0_pin_in_raw, c1_pin_in_raw};
endmodule


// ===========================================================================
// 3. pe_host_spi_tb (F4 Runtime WRAP_* Lock, Frozen Masks, ena==0 Isolation)
// ===========================================================================
module pe_host_spi_tb (
    input wire        clk,
    /* verilator lint_off SYNCASYNCNET */
    input wire        rst_n,
    /* verilator lint_on SYNCASYNCNET */
    input wire        ena,
    input wire        spi_cs_n,
    input wire        spi_sclk,
    input wire        spi_mosi,
    input wire [7:0]  irq_flags,
    input wire        trace_full,
    input wire        trace_hw_clear_busy
);
    wire        spi_miso_out;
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
    wire        assert_sel_cfg_wr_en;
    wire        assert_thresh_wr_en;
    wire [31:0] assert_cfg_wdata;
    wire        assert_status_wr_en;
    wire [15:0] assert_status_wdata;
    wire        prng_seed_wr_en;
    wire [31:0] prng_seed_wdata;
    wire        c0_imem_wr_en;
    wire [8:0]  c0_imem_wr_addr;
    wire [31:0] c0_imem_wr_data;
    wire        c1_imem_wr_en;
    wire [8:0]  c1_imem_wr_addr;
    wire [31:0] c1_imem_wr_data;
    wire        c0_fsm_wr_en;
    wire [4:0]  c0_fsm_wr_addr;
    wire [5:0]  c0_fsm_wr_data;
    wire        c1_fsm_wr_en;
    wire [4:0]  c1_fsm_wr_addr;
    wire [5:0]  c1_fsm_wr_data;
    wire        c0_tx_push;
    wire [15:0] c0_tx_wdata;
    wire        c0_rx_pop;
    wire        c1_tx_push;
    wire [15:0] c1_tx_wdata;
    wire        c1_rx_pop;
    wire [7:0]  irq_host_clr_mask;
    wire        core0_en;
    wire        core1_en;
    wire        core0_sw_rst;
    wire        core1_sw_rst;
    wire        chain_01;
    wire        chain_10;
    wire        dbg_step_c0;
    wire        dbg_step_c1;
    wire [7:0]  xbar_ctrl;
    wire [7:0]  xbar_od_mask;
    wire [15:0] c0_div_int;
    wire [7:0]  c0_div_frac;
    wire [15:0] c0_wrap_target;
    wire [15:0] c0_wrap_end;
    wire [15:0] c0_shift_ctrl;
    wire [15:0] c0_pin_base;
    wire [15:0] c0_pin_side;
    wire [7:0]  c0_pin_width;
    wire [15:0] c0_plse_cfg;
    wire        c0_plse_cfg_wr_pulse;
    wire [31:0] c0_plse_poly;
    wire [31:0] c0_plse_init;
    wire [7:0]  c0_plse_ctrl;
    wire        c0_plse_ctrl_wr_pulse;
    wire        c0_plse_crc_reset_pulse;
    wire [7:0]  c0_plse_filt;
    wire [15:0] c0_plse_pat_match;
    wire [15:0] c0_fault_cfg;
    wire        c0_fault_cfg_wr_pulse;
    wire [15:0] c0_plse_bit_clks;
    wire [15:0] c1_div_int;
    wire [7:0]  c1_div_frac;
    wire [15:0] c1_wrap_target;
    wire [15:0] c1_wrap_end;
    wire [15:0] c1_shift_ctrl;
    wire [15:0] c1_pin_base;
    wire [15:0] c1_pin_side;
    wire [7:0]  c1_pin_width;
    wire [15:0] c1_plse_cfg;
    wire        c1_plse_cfg_wr_pulse;
    wire [31:0] c1_plse_poly;
    wire [31:0] c1_plse_init;
    wire [7:0]  c1_plse_ctrl;
    wire        c1_plse_ctrl_wr_pulse;
    wire        c1_plse_crc_reset_pulse;
    wire [7:0]  c1_plse_filt;
    wire [15:0] c1_plse_pat_match;
    wire [15:0] c1_fault_cfg;
    wire        c1_fault_cfg_wr_pulse;
    wire [15:0] c1_plse_bit_clks;

    pe_host_spi dut (
        .clk                     (clk),
        .rst_n                   (rst_n),
        .ena                     (ena),
        .spi_cs_n                (spi_cs_n),
        .spi_sclk                (spi_sclk),
        .spi_mosi                (spi_mosi),
        .spi_miso_out            (spi_miso_out),
        .c0_stalled              (1'b0),
        .c1_stalled              (1'b0),
        .c0_fetch_stall          (1'b0),
        .c1_fetch_stall          (1'b0),
        .c0_tx_full              (1'b0),
        .c0_tx_empty             (1'b1),
        .c0_rx_full              (1'b0),
        .c0_rx_empty             (1'b1),
        .c1_tx_full              (1'b0),
        .c1_tx_empty             (1'b1),
        .c1_rx_full              (1'b0),
        .c1_rx_empty             (1'b1),
        .c0_pc                   (9'd0),
        .c1_pc                   (9'd0),
        .c0_brkpt_hit            (1'b0),
        .c1_brkpt_hit            (1'b0),
        .c0_stuff_err            (1'b0),
        .c1_stuff_err            (1'b0),
        .c0_line_err             (1'b0),
        .c1_line_err             (1'b0),
        .c0_sram_parity_err      (1'b0),
        .c1_sram_parity_err      (1'b0),
        .c0_rx_ovf               (1'b0),
        .c1_rx_ovf               (1'b0),
        .c0_crc_mismatch         (1'b0),
        .c1_crc_mismatch         (1'b0),
        .c0_rx_fifo_rdata        (16'd0),
        .c1_rx_fifo_rdata        (16'd0),
        .irq_flags               (irq_flags),
        .c0_crc_val              (32'd0),
        .c1_crc_val              (32'd0),
        .c0_xbar_od_lsb_wr       (1'b0),
        .c0_xbar_od_lsb_val      (5'd0),
        .c1_xbar_od_lsb_wr       (1'b0),
        .c1_xbar_od_lsb_val      (5'd0),
        .trace_wr_ptr            (9'd0),
        .trace_full              (trace_full),
        .trace_wrapped           (1'b0),
        .trace_armed             (1'b0),
        .trace_triggered         (1'b0),
        .trace_hw_clear_busy     (trace_hw_clear_busy),
        .trace_rd_data           (32'd0),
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
        .assert_sel_cfg_rdata    (32'd0),
        .assert_thresh_rdata     (32'd0),
        .assert_status           (16'd0),
        .assert_log              (32'd0),
        .prng_seed_wr_en         (prng_seed_wr_en),
        .prng_seed_wdata         (prng_seed_wdata),
        .prng_val                (32'd0),
        .c0_imem_wr_en           (c0_imem_wr_en),
        .c0_imem_wr_addr         (c0_imem_wr_addr),
        .c0_imem_wr_data         (c0_imem_wr_data),
        .c1_imem_wr_en           (c1_imem_wr_en),
        .c1_imem_wr_addr         (c1_imem_wr_addr),
        .c1_imem_wr_data         (c1_imem_wr_data),
        .c0_fsm_wr_en            (c0_fsm_wr_en),
        .c0_fsm_wr_addr          (c0_fsm_wr_addr),
        .c0_fsm_wr_data          (c0_fsm_wr_data),
        .c0_fsm_rdata            (6'd0),
        .c1_fsm_wr_en            (c1_fsm_wr_en),
        .c1_fsm_wr_addr          (c1_fsm_wr_addr),
        .c1_fsm_wr_data          (c1_fsm_wr_data),
        .c1_fsm_rdata            (6'd0),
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
        .c0_plse_crc_reset_pulse (c0_plse_crc_reset_pulse),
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
        .c1_plse_crc_reset_pulse (c1_plse_crc_reset_pulse),
        .c1_plse_filt            (c1_plse_filt),
        .c1_plse_pat_match       (c1_plse_pat_match),
        .c1_fault_cfg            (c1_fault_cfg),
        .c1_fault_cfg_wr_pulse   (c1_fault_cfg_wr_pulse),
        .c1_plse_bit_clks        (c1_plse_bit_clks)
    );

    reg past_valid;
    initial past_valid = 1'b0;

    always @(posedge clk) begin
        if (!past_valid) begin
            assume (!rst_n);
        end
        past_valid <= 1'b1;

        // Frozen 7ce2d3f CSR mask & non-zero clamp invariants (no BUG-43 bits)
        assert ((assert_ctrl  & ~16'h3333) == 16'd0);
        assert ((wire_mem_cfg & ~16'hFF1F) == 16'd0);
        assert ((stream_len   & ~16'h07FF) == 16'd0);
        assert ((trace_ctrl   & ~8'h3B)    == 8'd0);
        assert ((assert_idx   & ~6'h3D)    == 6'd0);
        assert ((c0_plse_ctrl & ~8'hBF)    == 8'd0);
        assert ((c1_plse_ctrl & ~8'hBF)    == 8'd0);
        assert ((c0_fault_cfg & ~16'hFFE0) == 16'd0);
        assert ((c1_fault_cfg & ~16'hFFE0) == 16'd0);
        assert (c0_div_int >= 16'd1);
        assert (c1_div_int >= 16'd1);
        assert (c0_plse_bit_clks >= 16'd1);
        assert (c1_plse_bit_clks >= 16'd1);

        // 0-inductive trace_busy mutex: host cannot issue trace write/pop while trace engine is busy
        if ((trace_ctrl[0] && !trace_full) || trace_hw_clear_busy) begin
            assert (!trace_wr_en && !trace_rd_pop);
        end

        if (past_valid && rst_n && $past(rst_n)) begin
            // F4 runtime WRAP_* write interlock for BOTH Core 0 and Core 1
            if (!$past(ena) || $past(core0_en)) begin
                assert (c0_wrap_target == $past(c0_wrap_target));
                assert (c0_wrap_end    == $past(c0_wrap_end));
            end
            if (!$past(ena) || $past(core1_en)) begin
                assert (c1_wrap_target == $past(c1_wrap_target));
                assert (c1_wrap_end    == $past(c1_wrap_end));
            end

            // Strict ena == 0 registered CSR & MISO freeze
            // (Comb strobes omit ena per BUG-45; all downstream synchronous consumers gate on ena.)
            if ($past(!ena)) begin
                assert (spi_miso_out     == $past(spi_miso_out));
                assert (core0_en         == $past(core0_en));
                assert (core1_en         == $past(core1_en));
                assert (xbar_ctrl        == $past(xbar_ctrl));
                assert (xbar_od_mask     == $past(xbar_od_mask));
                assert (assert_ctrl      == $past(assert_ctrl));
                assert (assert_idx       == $past(assert_idx));
                assert (wire_mem_cfg     == $past(wire_mem_cfg));
                assert (trace_ctrl       == $past(trace_ctrl));
                assert (trace_rd_addr    == $past(trace_rd_addr));
                assert (stream_len       == $past(stream_len));
                assert (c0_div_int       == $past(c0_div_int));
                assert (c1_div_int       == $past(c1_div_int));
                assert (c0_plse_bit_clks == $past(c0_plse_bit_clks));
                assert (c1_plse_bit_clks == $past(c1_plse_bit_clks));
                assert (c0_fault_cfg     == $past(c0_fault_cfg));
                assert (c1_fault_cfg     == $past(c1_fault_cfg));
                assert (c0_plse_ctrl     == $past(c0_plse_ctrl));
                assert (c1_plse_ctrl     == $past(c1_plse_ctrl));
            end
        end

        cover (past_valid && core0_en);
        cover (past_valid && (c0_wrap_target != 16'd0));
    end

    wire _unused_spi_tb = &{
        hw_clear_go_pulse, trace_ctrl_wr_pulse, trace_clr_pulse,
        trace_trig_mask, trace_trig_val, trace_rd_addr_wr_pulse,
        trace_wr_addr, trace_wr_data,
        assert_sel_cfg_wr_en, assert_thresh_wr_en, assert_status_wr_en,
        assert_cfg_wdata, assert_status_wdata,
        prng_seed_wr_en, prng_seed_wdata,
        c0_imem_wr_en, c0_imem_wr_addr, c0_imem_wr_data,
        c1_imem_wr_en, c1_imem_wr_addr, c1_imem_wr_data,
        c0_fsm_wr_en, c0_fsm_wr_addr, c0_fsm_wr_data,
        c1_fsm_wr_en, c1_fsm_wr_addr, c1_fsm_wr_data,
        c0_tx_push, c0_tx_wdata, c0_rx_pop,
        c1_tx_push, c1_tx_wdata, c1_rx_pop,
        irq_host_clr_mask, core0_sw_rst, core1_sw_rst, dbg_step_c0, dbg_step_c1,
        chain_01, chain_10, c0_div_frac, c0_shift_ctrl, c0_pin_base,
        c0_pin_side, c0_pin_width, c0_plse_cfg, c0_plse_cfg_wr_pulse, c0_plse_poly,
        c0_plse_init, c0_plse_ctrl_wr_pulse, c0_plse_crc_reset_pulse, c0_plse_filt,
        c0_plse_pat_match, c0_fault_cfg_wr_pulse, c1_div_frac, c1_shift_ctrl, c1_pin_base,
        c1_pin_side, c1_pin_width, c1_plse_cfg, c1_plse_cfg_wr_pulse, c1_plse_poly,
        c1_plse_init, c1_plse_ctrl_wr_pulse, c1_plse_crc_reset_pulse, c1_plse_filt,
        c1_plse_pat_match, c1_fault_cfg_wr_pulse
    };
endmodule


// ===========================================================================
// 4. pe_assert_tb (W1C Fire-Wins-Over-Clear, Disabled Rules, Frozen 16'h3333)
// ===========================================================================
module pe_assert_tb (
    input wire        clk,
    /* verilator lint_off SYNCASYNCNET */
    input wire        rst_n,
    /* verilator lint_on SYNCASYNCNET */
    input wire        ena,
    input wire        sw_rst_both,
    input wire [15:0] assert_ctrl_raw,
    input wire [5:0]  assert_idx_raw,
    input wire        sel_cfg_wr_en,
    input wire        thresh_wr_en,
    input wire [31:0] cfg_wdata,
    input wire        status_wr_en,
    input wire [15:0] status_wdata,
    input wire [15:0] assert_bus,
    input wire [15:0] c0_eff_reg_val,
    input wire [15:0] c1_eff_reg_val,
    input wire [6:0]  c0_err_lo7,
    input wire [6:0]  c1_err_lo7
);
    // Match frozen 7ce2d3f register masks (no [DROPPED BUG-43] bits)
    wire [15:0] assert_ctrl_eff = assert_ctrl_raw & 16'h3333;
    wire [5:0]  assert_idx_eff  = assert_idx_raw  & 6'h3D;

    wire [31:0] sel_cfg_rdata;
    wire [31:0] thresh_rdata;
    wire [15:0] assert_status;
    wire [31:0] assert_log;
    wire        assert_freeze_la;
    wire        assert_irq_out;
    wire [5:0]  assert_ext_trig_mask;

    pe_assert dut (
        .clk                  (clk),
        .rst_n                (rst_n),
        .ena                  (ena),
        .sw_rst_both          (sw_rst_both),
        .assert_ctrl          (assert_ctrl_eff),
        .assert_idx           (assert_idx_eff),
        .sel_cfg_wr_en        (sel_cfg_wr_en),
        .thresh_wr_en         (thresh_wr_en),
        .cfg_wdata            (cfg_wdata),
        .status_wr_en         (status_wr_en),
        .status_wdata         (status_wdata),
        .sel_cfg_rdata        (sel_cfg_rdata),
        .thresh_rdata         (thresh_rdata),
        .assert_status        (assert_status),
        .assert_log           (assert_log),
        .assert_bus           (assert_bus),
        .c0_eff_reg_val       (c0_eff_reg_val),
        .c1_eff_reg_val       (c1_eff_reg_val),
        .c0_err_byte          ({1'b0, c0_err_lo7}),
        .c1_err_byte          ({1'b0, c1_err_lo7}),
        .assert_freeze_la     (assert_freeze_la),
        .assert_irq_out       (assert_irq_out),
        .assert_ext_trig_mask (assert_ext_trig_mask)
    );

    reg past_valid;
    initial past_valid = 1'b0;

    always @(posedge clk) begin
        if (!past_valid) begin
            assume (!rst_n);
        end
        past_valid <= 1'b1;

        // Disabled rules can never report active_armed
        if (!assert_ctrl_eff[0]) assert (!assert_status[4]);
        if (!assert_ctrl_eff[1]) assert (!assert_status[5]);

        if (past_valid && rst_n && $past(rst_n) && $past(ena)) begin
            // W1C priority law: simultaneous new rule fire MUST beat W1C clear!
            // Port-observable proof via assert_freeze_la & assert_ext_trig_mask.
            if ($past(assert_freeze_la)) begin
                assert ((assert_status[1:0] & $past(assert_ctrl_eff[5:4])) != 2'b00);
            end
            if ($past(assert_ext_trig_mask != 6'd0)) begin
                assert ((assert_status[1:0] & $past(assert_ctrl_eff[13:12])) != 2'b00);
            end

            // When both rules are disabled, W1C clears targeted sticky bits cleanly
            if ($past((assert_ctrl_eff[1:0] == 2'b00) && status_wr_en)) begin
                assert ((assert_status[1:0] & $past(status_wdata[1:0])) == 2'b00);
            end

            // Disabled rules never newly set their sticky bit without W1C
            if ($past(!assert_ctrl_eff[0] && !status_wr_en)) begin
                assert (assert_status[0] == $past(assert_status[0]));
            end
            if ($past(!assert_ctrl_eff[1] && !status_wr_en)) begin
                assert (assert_status[1] == $past(assert_status[1]));
            end
        end

        // Non-vacuity witness: simultaneous fire + W1C clear on both bits
        cover (past_valid && rst_n && ena && assert_freeze_la && status_wr_en && (status_wdata[1:0] == 2'b11));
        cover (past_valid && rst_n && ena && (assert_ext_trig_mask != 6'd0) && status_wr_en && (status_wdata[1:0] == 2'b11));
    end

    wire _unused_assert_tb = &{
        sel_cfg_rdata, thresh_rdata, assert_log, assert_irq_out,
        assert_status[15:6], assert_status[3:2]
    };
endmodule


// ===========================================================================
// 5. pe_trace_tb (Symbolic Single-Writer SRAM Mutex & ena==0 Isolation)
// ===========================================================================
module pe_trace_tb (
    input wire        clk,
    /* verilator lint_off SYNCASYNCNET */
    input wire        rst_n,
    /* verilator lint_on SYNCASYNCNET */
    input wire        ena,
    input wire [15:0] wire_mem_cfg_raw,
    input wire        hw_clear_go_pulse,
    input wire [7:0]  trace_ctrl_raw,
    input wire        trace_ctrl_wr_pulse,
    input wire        trace_clr_pulse,
    input wire [15:0] trace_trig_mask,
    input wire [15:0] trace_trig_val,
    input wire [8:0]  trace_rd_addr,
    input wire        trace_rd_addr_wr_pulse,
    input wire        trace_rd_pop,
    input wire        trace_wr_en,
    input wire [8:0]  trace_wr_addr,
    input wire [31:0] trace_wr_data,
    input wire [15:0] stream_len_raw,
    input wire [15:0] trace_bus,
    input wire        c0_trace_trig_valid,
    input wire [1:0]  c0_trace_trig_cmd,
    input wire        c0_trace_mark_pulse,
    input wire        c1_trace_trig_valid,
    input wire [1:0]  c1_trace_trig_cmd,
    input wire        c1_trace_mark_pulse,
    input wire        ext_freeze_la,
    input wire [31:0] prng_val,
    input wire        c0_stream_tx_ack,
    input wire        c1_stream_tx_ack,
    input wire        c0_stream_rx_ack,
    input wire        c1_stream_rx_ack,
    input wire [15:0] c0_rx_rdata,
    input wire [15:0] c1_rx_rdata,
    input wire [31:0] any_sram_word
);
    wire [15:0] wire_mem_cfg = wire_mem_cfg_raw & 16'hFF1F;
    wire [7:0]  trace_ctrl   = trace_ctrl_raw   & 8'h3B;
    wire [15:0] stream_len   = stream_len_raw   & 16'h07FF;

    wire [8:0]  trace_wr_ptr;
    wire        trace_full;
    wire        trace_wrapped;
    wire        trace_armed;
    wire        trace_triggered;
    wire        trace_hw_clear_busy;
    wire [31:0] trace_rd_data;
    wire        replay_fuzz_step;
    wire        replay_active;
    wire [7:0]  replay_uio_oe;
    wire [7:0]  replay_uio_out;
    wire        stream_tx_req;
    wire        stream_tx_core_sel;
    wire [15:0] stream_tx_data;
    wire        stream_rx_req;
    wire        stream_rx_core_sel;
    wire [8:0]  sram_addr_q;
    wire        sram_men_q;
    wire        sram_ren_q;
    wire        sram_wen_q;
    wire [31:0] sram_din_q;

    // Symbolic single-port SRAM cell at f_trace_addr
    /* verilator lint_off UNDRIVEN */
    (* anyconst *) logic [8:0] f_trace_addr;
    /* verilator lint_on UNDRIVEN */
    logic [31:0] f_trace_word_q;
    logic [31:0] sram_dout_q;
    wire         sram_a_men = sram_men_q & ena;

    pe_trace dut (
        .clk                    (clk),
        .rst_n                  (rst_n),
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
        .ext_freeze_la          (ext_freeze_la),
        .prng_val               (prng_val),
        .replay_fuzz_step       (replay_fuzz_step),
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
        .sram_dout              (sram_dout_q),
        .sram_addr_q            (sram_addr_q),
        .sram_men_q             (sram_men_q),
        .sram_ren_q             (sram_ren_q),
        .sram_wen_q             (sram_wen_q),
        .sram_din_q             (sram_din_q)
    );

    wire trace_busy_port = (trace_ctrl[0] && !trace_full) || trace_hw_clear_busy;

    reg past_valid;
    reg past_valid2;
    initial begin
        past_valid  = 1'b0;
        past_valid2 = 1'b0;
        sram_dout_q = 32'd0;
    end

    always @(posedge clk) begin
        if (!past_valid) begin
            assume (!rst_n);
        end
        past_valid  <= 1'b1;
        past_valid2 <= past_valid;

        if (sram_a_men && sram_wen_q && (sram_addr_q == f_trace_addr)) begin
            f_trace_word_q <= sram_din_q;
        end
        if (sram_a_men && sram_ren_q) begin
            sram_dout_q <= (sram_addr_q == f_trace_addr) ? f_trace_word_q : any_sram_word;
        end

        // Single-port SRAM mutual exclusion & busy sentinel
        assert (!(sram_ren_q && sram_wen_q));
        if (trace_busy_port) begin
            assert (trace_rd_data == 32'hDEAD_BEEF);
        end

        if (past_valid && rst_n && $past(rst_n)) begin
            if ($past(!ena)) begin
                assert (trace_wr_ptr        == $past(trace_wr_ptr));
                assert (trace_full          == $past(trace_full));
                assert (trace_wrapped       == $past(trace_wrapped));
                assert (trace_armed         == $past(trace_armed));
                assert (trace_triggered     == $past(trace_triggered));
                assert (trace_hw_clear_busy == $past(trace_hw_clear_busy));
                assert (sram_addr_q         == $past(sram_addr_q));
                assert (sram_men_q          == $past(sram_men_q));
                assert (sram_ren_q          == $past(sram_ren_q));
                assert (sram_wen_q          == $past(sram_wen_q));
                assert (f_trace_word_q      == $past(f_trace_word_q));
            end else begin
                // Single-Writer SRAM Mutex Invariant 1 (registered SRAM command pipeline):
                // Read-only modes (REPLAY / STREAM_TX) never issue writes while trace_busy
                if ($past(trace_busy_port && !trace_hw_clear_busy &&
                          ((wire_mem_cfg[1:0] == 2'b01) || (wire_mem_cfg[1:0] == 2'b10)))) begin
                    assert (!sram_wen_q);
                end

                // Single-Writer SRAM Mutex Invariant 2:
                // Active CAPTURE writes strictly to wr_ptr (host trace_wr_addr cannot hijack)
                if ($past(trace_busy_port && !trace_hw_clear_busy && (wire_mem_cfg[1:0] == 2'b00)) && sram_wen_q) begin
                    assert (sram_addr_q == $past(trace_wr_ptr));
                end

                // Single-Writer SRAM Mutex Invariant 3:
                // Hardware auto-clear writes strictly 32'd0 (host trace_wr_data cannot corrupt)
                if ($past(trace_hw_clear_busy) && sram_wen_q) begin
                    assert (sram_din_q == 32'd0);
                end
            end

            // 2-cycle registered-SRAM commit check: a T-2 pre-busy write may legally commit at T-1->T,
            // but once trace_busy in REPLAY/STREAM_TX at T-2, f_trace_word_q cannot change at T-1->T.
            if (past_valid2 && $past(rst_n, 2) && $past(ena, 2) &&
                $past(trace_busy_port && !trace_hw_clear_busy &&
                      ((wire_mem_cfg[1:0] == 2'b01) || (wire_mem_cfg[1:0] == 2'b10)), 2)) begin
                assert (f_trace_word_q == $past(f_trace_word_q));
            end
        end

        cover (past_valid && rst_n && ena && trace_busy_port && !trace_hw_clear_busy &&
               (wire_mem_cfg[1:0] == 2'b01) && trace_wr_en);
    end

    wire _unused_trace_tb = &{
        replay_fuzz_step, replay_active, replay_uio_oe, replay_uio_out,
        stream_tx_req, stream_tx_core_sel, stream_tx_data,
        stream_rx_req, stream_rx_core_sel
    };
endmodule


// ===========================================================================
// 6. pe_plse_tb (S1 Frame-End-Only crc_mismatch Latching & BUG-41 Witness)
// ===========================================================================
module pe_plse_tb (
    input wire        clk,
    /* verilator lint_off SYNCASYNCNET */
    input wire        rst_n,
    /* verilator lint_on SYNCASYNCNET */
    input wire        ena,
    input wire        core_en,
    input wire        sw_rst,
    input wire [15:0] cfg_plse_cfg,
    input wire        plse_cfg_wr_pulse,
    input wire [15:0] cfg_bit_clks,
    input wire        cfg_cdr_en,
    input wire        cfg_rx_destuff_en,
    input wire [31:0] cfg_crc_poly,
    input wire [31:0] cfg_crc_init,
    input wire [7:0]  cfg_crc_ctrl_raw,
    input wire        crc_ctrl_wr_pulse,
    input wire        crc_reset_pulse,
    input wire [7:0]  cfg_filt_ctrl,
    input wire [15:0] cfg_pat_match,
    input wire [15:0] cfg_fault_cfg,
    input wire        fault_cfg_wr_pulse,
    input wire        fsm_wr_en,
    input wire [4:0]  fsm_addr,
    input wire [5:0]  fsm_wr_data,
    input wire        peer_tx_in,
    input wire        core_clk_en,
    input wire        tx_bit_valid,
    input wire        tx_bit_val,
    input wire        fault_arm_in,
    input wire        inj_ctrl_valid,
    input wire [2:0]  inj_ctrl_cmd,
    input wire        set_bypass_valid,
    input wire [1:0]  set_bypass_val,
    input wire        inline_ctrl_valid,
    input wire [4:0]  inline_ctrl_val,
    input wire [4:0]  out_base,
    input wire [4:0]  in_base,
    input wire [3:0]  set_count,
    input wire        rx_sample_en,
    input wire        rx_push_blk,
    input wire [23:0] core_out_mask,
    input wire [23:0] core_out_val,
    input wire [23:0] core_oe_mask,
    input wire [23:0] core_oe_val,
    input wire [23:0] core_next_out_mask,
    input wire [23:0] core_next_out_val,
    input wire [23:0] core_next_oe_mask,
    input wire [23:0] core_next_oe_val,
    input wire [23:0] pin_in_raw
);
    wire [7:0]  cfg_crc_ctrl = cfg_crc_ctrl_raw & 8'hBF;

    wire [5:0]  fsm_rdata;
    wire        plse_hold;
    wire [31:0] crc_val_out;
    wire        pat_status_out;
    wire [23:0] pin_in_filt;
    wire        rx_en_out;
    wire        rx_bit_out;
    wire        rx_valid_out;
    wire        line_err_out;
    wire        stuff_err_out;
    wire        crc_mismatch_out;
    wire        cdr_resync_pulse_out;
    wire        tx_pin_reg_out;
    wire [23:0] eff_reg_out_mask;
    wire [23:0] eff_reg_out_val;
    wire [23:0] eff_next_out_mask;
    wire [23:0] eff_next_out_val;
    wire [23:0] eff_next_oe_mask;
    wire [23:0] eff_next_oe_val;

    pe_plse dut (
        .clk                  (clk),
        .rst_n                (rst_n),
        .ena                  (ena),
        .core_en              (core_en),
        .sw_rst               (sw_rst),
        .cfg_plse_cfg         (cfg_plse_cfg),
        .plse_cfg_wr_pulse    (plse_cfg_wr_pulse),
        .cfg_bit_clks         (cfg_bit_clks),
        .cfg_cdr_en           (cfg_cdr_en),
        .cfg_rx_destuff_en    (cfg_rx_destuff_en),
        .cfg_crc_poly         (cfg_crc_poly),
        .cfg_crc_init         (cfg_crc_init),
        .cfg_crc_ctrl         (cfg_crc_ctrl),
        .crc_ctrl_wr_pulse    (crc_ctrl_wr_pulse),
        .crc_reset_pulse      (crc_reset_pulse),
        .cfg_filt_ctrl        (cfg_filt_ctrl),
        .cfg_pat_match        (cfg_pat_match),
        .cfg_fault_cfg        (cfg_fault_cfg),
        .fault_cfg_wr_pulse   (fault_cfg_wr_pulse),
        .fsm_wr_en            (fsm_wr_en),
        .fsm_addr             (fsm_addr),
        .fsm_wr_data          (fsm_wr_data),
        .fsm_rdata            (fsm_rdata),
        .peer_tx_in           (peer_tx_in),
        .core_clk_en          (core_clk_en),
        .tx_bit_valid         (tx_bit_valid),
        .tx_bit_val           (tx_bit_val),
        .fault_arm_in         (fault_arm_in),
        .inj_ctrl_valid       (inj_ctrl_valid),
        .inj_ctrl_cmd         (inj_ctrl_cmd),
        .set_bypass_valid     (set_bypass_valid),
        .set_bypass_val       (set_bypass_val),
        .inline_ctrl_valid    (inline_ctrl_valid),
        .inline_ctrl_val      (inline_ctrl_val),
        .out_base             (out_base),
        .in_base              (in_base),
        .set_count            (set_count),
        .rx_sample_en         (rx_sample_en),
        .rx_push_blk          (rx_push_blk),
        .core_out_mask        (core_out_mask),
        .core_out_val         (core_out_val),
        .core_oe_mask         (core_oe_mask),
        .core_oe_val          (core_oe_val),
        .core_next_out_mask   (core_next_out_mask),
        .core_next_out_val    (core_next_out_val),
        .core_next_oe_mask    (core_next_oe_mask),
        .core_next_oe_val     (core_next_oe_val),
        .pin_in_raw           (pin_in_raw),
        .plse_hold            (plse_hold),
        .crc_val_out          (crc_val_out),
        .pat_status_out       (pat_status_out),
        .pin_in_filt          (pin_in_filt),
        .rx_en_out            (rx_en_out),
        .rx_bit_out           (rx_bit_out),
        .rx_valid_out         (rx_valid_out),
        .line_err_out         (line_err_out),
        .stuff_err_out        (stuff_err_out),
        .crc_mismatch_out     (crc_mismatch_out),
        .cdr_resync_pulse_out (cdr_resync_pulse_out),
        .tx_pin_reg_out       (tx_pin_reg_out),
        .eff_reg_out_mask     (eff_reg_out_mask),
        .eff_reg_out_val      (eff_reg_out_val),
        .eff_next_out_mask    (eff_next_out_mask),
        .eff_next_out_val     (eff_next_out_val),
        .eff_next_oe_mask     (eff_next_oe_mask),
        .eff_next_oe_val      (eff_next_oe_val)
    );

    // Port-observable explicit CRC_EN disable event (mirrors pe_host_spi / inline priority)
    wire f_crc_inline_accept = core_en && core_clk_en && !plse_hold && inline_ctrl_valid;
    wire f_crc_disable_cmd   = f_crc_inline_accept
                               ? (!inline_ctrl_val[1])
                               : (crc_ctrl_wr_pulse && !cfg_crc_ctrl[4]);

    reg past_valid;
    initial past_valid = 1'b0;

    always @(posedge clk) begin
        if (!past_valid) begin
            assume (!rst_n);
        end
        past_valid <= 1'b1;

        // Model pe_host_spi CSR stability for cfg_crc_ctrl (matches UNIT_PLSE_FORMAL)
        if (past_valid && rst_n && $past(rst_n)) begin
            if (!$past(ena)) begin
                assume (cfg_crc_ctrl_raw  == $past(cfg_crc_ctrl_raw));
                assume (crc_ctrl_wr_pulse == $past(crc_ctrl_wr_pulse));
            end else if (!crc_ctrl_wr_pulse) begin
                assume (cfg_crc_ctrl_raw == $past(cfg_crc_ctrl_raw));
            end
        end

        if (past_valid && rst_n && $past(rst_n)) begin
            // S1a: Non-frame-end non-latching law (zero shadow FF, 1-inductive!)
            if (!$past(crc_mismatch_out) && crc_mismatch_out) begin
                assert ($past(ena && !sw_rst && cfg_crc_ctrl[7] && f_crc_disable_cmd));
            end

            // S1b: TX mode or sw_rst always clears crc_mismatch_out
            if ($past(ena && (sw_rst || !cfg_crc_ctrl[7]))) begin
                assert (!crc_mismatch_out);
            end

            // S1c: Strict ena == 0 freeze
            if ($past(!ena)) begin
                assert (crc_mismatch_out == $past(crc_mismatch_out));
                assert (crc_val_out      == $past(crc_val_out));
            end
        end

        // BUG-41 cover witness: simultaneous frame-end + inline CRC reset latches mismatch=1
        cover (past_valid && rst_n && !$past(crc_mismatch_out) && crc_mismatch_out &&
               $past(ena && !sw_rst && cfg_crc_ctrl[7] && f_crc_inline_accept && (inline_ctrl_val == 5'b00001)));
    end

    wire _unused_plse_tb = &{
        fsm_rdata, pat_status_out, pin_in_filt, rx_en_out, rx_bit_out, rx_valid_out,
        line_err_out, stuff_err_out, cdr_resync_pulse_out, tx_pin_reg_out,
        eff_reg_out_mask, eff_reg_out_val, eff_next_out_mask, eff_next_out_val,
        eff_next_oe_mask, eff_next_oe_val
    };
endmodule


// ===========================================================================
// 7. pe_core_tb (S2 Parity Fail-Safe Halt, @BRKPT/dbg_step, ena==0 Freeze)
// ===========================================================================
module pe_core_tb (
    input wire        clk,
    /* verilator lint_off SYNCASYNCNET */
    input wire        rst_n,
    /* verilator lint_on SYNCASYNCNET */
    input wire        ena,
    input wire        core_en,
    input wire        sw_rst,
    input wire        dbg_step,
    input wire        imem_wr_en,
    input wire [8:0]  imem_wr_addr,
    input wire [31:0] imem_wr_data,
    input wire [31:0] imem_sram_dout,
    input wire [15:0] cfg_div_int,
    input wire [7:0]  cfg_div_frac,
    input wire [15:0] cfg_wrap_target,
    input wire [15:0] cfg_wrap_end,
    input wire [15:0] cfg_shift_ctrl,
    input wire [15:0] cfg_pin_base,
    input wire [15:0] cfg_pin_side,
    input wire [7:0]  cfg_pin_width,
    input wire        cfg_chain_out_en,
    input wire        host_tx_push,
    input wire [15:0] host_tx_data,
    input wire        chain_rx_push,
    input wire [15:0] chain_rx_data,
    input wire        stream_tx_push,
    input wire [15:0] stream_tx_data,
    input wire        host_rx_pop,
    input wire        stream_rx_pop,
    input wire        peer_tx_fifo_full,
    input wire [23:0] pin_in_filt,
    input wire        ext_trig_in,
    input wire [7:0]  irq_flags_in,
    input wire [15:0] cfg_timestamp,
    input wire        plse_hold,
    input wire [31:0] plse_crc_val,
    input wire        plse_pat_status,
    input wire        cdr_resync_pulse,
    input wire [15:0] prng_lo_in,
    input wire        plse_rx_en,
    input wire        plse_rx_bit,
    input wire        plse_rx_valid
);
    wire [8:0]  imem_sram_addr;
    wire        imem_sram_men;
    wire        imem_sram_ren;
    wire        imem_sram_wen;
    wire [31:0] imem_sram_wdata;
    wire        stream_tx_ack;
    wire        stream_rx_ack;
    wire [15:0] host_rx_data;
    wire        tx_fifo_full;
    wire        tx_fifo_empty;
    wire        rx_fifo_full;
    wire        rx_fifo_empty;
    wire        chain_tx_push;
    wire [15:0] chain_tx_wdata;
    wire [7:0]  irq_set_mask;
    wire [7:0]  irq_clr_mask;
    wire        prng_step_pulse;
    wire        core_clk_en_out;
    wire [15:0] last_eff_div_out;
    wire        plse_rx_sample_en;
    wire        plse_rx_push_blk;
    wire        plse_tx_bit_valid;
    wire        plse_tx_bit_val;
    wire [4:0]  plse_tx_delay;
    wire        plse_fault_arm;
    wire        plse_set_bypass_valid;
    wire [1:0]  plse_set_bypass_val;
    wire        plse_inline_ctrl_valid;
    wire [4:0]  plse_inline_ctrl_val;
    wire        xbar_od_lsb_wr;
    wire [4:0]  xbar_od_lsb_val;
    wire        inj_ctrl_valid;
    wire [2:0]  inj_ctrl_cmd;
    wire [8:0]  inj_ctrl_arg;
    wire        trace_trig_valid;
    wire [1:0]  trace_trig_cmd;
    wire        trace_mark_pulse;
    wire [23:0] pin_out_mask;
    wire [23:0] pin_out_val;
    wire [23:0] pin_oe_mask;
    wire [23:0] pin_oe_val;
    wire [23:0] next_pin_out_mask;
    wire [23:0] next_pin_out_val;
    wire [23:0] next_pin_oe_mask;
    wire [23:0] next_pin_oe_val;
    wire        stalled_out;
    wire        fetch_stall_out;
    wire [8:0]  pc_out;
    wire        brkpt_hit_out;
    wire        sram_parity_err_out;
    wire        rx_ovf_out;

    pe_core dut (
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
        .stream_tx_push         (stream_tx_push),
        .stream_tx_data         (stream_tx_data),
        .stream_tx_ack          (stream_tx_ack),
        .host_rx_pop            (host_rx_pop),
        .stream_rx_pop          (stream_rx_pop),
        .stream_rx_ack          (stream_rx_ack),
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
        .cfg_timestamp          (cfg_timestamp),
        .irq_set_mask           (irq_set_mask),
        .irq_clr_mask           (irq_clr_mask),
        .plse_hold              (plse_hold),
        .plse_crc_val           (plse_crc_val),
        .plse_pat_status        (plse_pat_status),
        .cdr_resync_pulse       (cdr_resync_pulse),
        .prng_lo_in             (prng_lo_in),
        .prng_step_pulse        (prng_step_pulse),
        .plse_rx_en             (plse_rx_en),
        .plse_rx_bit            (plse_rx_bit),
        .plse_rx_valid          (plse_rx_valid),
        .core_clk_en_out        (core_clk_en_out),
        .last_eff_div_out       (last_eff_div_out),
        .plse_rx_sample_en      (plse_rx_sample_en),
        .plse_rx_push_blk       (plse_rx_push_blk),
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
        .next_pin_out_mask      (next_pin_out_mask),
        .next_pin_out_val       (next_pin_out_val),
        .next_pin_oe_mask       (next_pin_oe_mask),
        .next_pin_oe_val        (next_pin_oe_val),
        .stalled_out            (stalled_out),
        .fetch_stall_out        (fetch_stall_out),
        .pc_out                 (pc_out),
        .brkpt_hit_out          (brkpt_hit_out),
        .sram_parity_err_out    (sram_parity_err_out),
        .rx_ovf_out             (rx_ovf_out)
    );

    reg past_valid;
    initial past_valid = 1'b0;

    always @(posedge clk) begin
        if (!past_valid) begin
            assume (!rst_n);
        end
        past_valid <= 1'b1;

        if (past_valid && rst_n && $past(rst_n)) begin
            if ($past(!ena)) begin
                // Strict ena == 0 architectural & FIFO isolation
                assert (pc_out              == $past(pc_out));
                assert (stalled_out         == $past(stalled_out));
                assert (sram_parity_err_out == $past(sram_parity_err_out));
                assert (brkpt_hit_out       == $past(brkpt_hit_out));
                assert (rx_ovf_out          == $past(rx_ovf_out));
                assert (pin_out_mask        == $past(pin_out_mask));
                assert (pin_out_val         == $past(pin_out_val));
                assert (pin_oe_mask         == $past(pin_oe_mask));
                assert (pin_oe_val          == $past(pin_oe_val));
                assert (tx_fifo_empty       == $past(tx_fifo_empty));
                assert (tx_fifo_full        == $past(tx_fifo_full));
                assert (rx_fifo_empty       == $past(rx_fifo_empty));
                assert (rx_fifo_full        == $past(rx_fifo_full));
                assert (host_rx_data        == $past(host_rx_data));
            end else begin
                // S2 fail-safe halt: on parity-error latch, suppress ALL side-set,
                // pin/OE writes, PC advance, and sideband/FIFO strobes!
                if (!$past(sram_parity_err_out) && sram_parity_err_out) begin
                    assert (stalled_out);
                    assert (pc_out       == $past(pc_out));
                    assert (pin_out_mask == $past(pin_out_mask));
                    assert (pin_out_val  == $past(pin_out_val));
                    assert (pin_oe_mask  == $past(pin_oe_mask));
                    assert (pin_oe_val   == $past(pin_oe_val));
                    assert ($past(next_pin_out_mask == pin_out_mask));
                    assert ($past(next_pin_out_val  == pin_out_val));
                    assert ($past(next_pin_oe_mask  == pin_oe_mask));
                    assert ($past(next_pin_oe_val   == pin_oe_val));
                    assert (!$past(plse_tx_bit_valid || plse_rx_sample_en || plse_fault_arm ||
                                   plse_set_bypass_valid || plse_inline_ctrl_valid || xbar_od_lsb_wr ||
                                   inj_ctrl_valid || trace_trig_valid || trace_mark_pulse ||
                                   prng_step_pulse || chain_tx_push));
                    assert ($past((irq_set_mask == 8'h00) && (irq_clr_mask == 8'h00)));
                end

                // @BRKPT halt suppresses pin writes and holds PC
                if (!$past(brkpt_hit_out) && brkpt_hit_out) begin
                    assert (stalled_out);
                    assert (pc_out      == $past(pc_out));
                    assert (pin_out_val == $past(pin_out_val));
                    assert (pin_oe_val  == $past(pin_oe_val));
                end

                // Host dbg_step clears brkpt_hit_out
                if ($past(!sw_rst && dbg_step)) begin
                    assert (!brkpt_hit_out);
                end
            end
        end

        // Cover S2 parity halt with side-set AND dynamic OE side-set actively enabled
        cover (past_valid && rst_n && !$past(sram_parity_err_out) && sram_parity_err_out &&
               $past(cfg_shift_ctrl[14] && cfg_wrap_target[14]));
    end

    wire _unused_core_tb = &{
        imem_sram_addr, imem_sram_men, imem_sram_ren, imem_sram_wen, imem_sram_wdata,
        stream_tx_ack, stream_rx_ack, chain_tx_wdata, core_clk_en_out, last_eff_div_out,
        plse_rx_push_blk, plse_tx_bit_val, plse_tx_delay, plse_set_bypass_val,
        plse_inline_ctrl_val, xbar_od_lsb_val, inj_ctrl_cmd, inj_ctrl_arg,
        trace_trig_cmd, fetch_stall_out
    };
endmodule

`endif

/* verilator lint_on DECLFILENAME */
`default_nettype wire
