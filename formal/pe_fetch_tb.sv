`default_nettype none

`ifdef FORMAL

/**
 * Unbounded k-Induction Formal Testbench for `pe_fetch` + `pe_host_spi` (`T4.2` / `F4`).
 *
 * Instantiates the real `pe_host_spi` register file driving `pe_fetch` so that
 * `cfg_wrap_target` and `cfg_wrap_end` carry ZERO unenforceable static assumptions.
 * Models a symbolic 512x32 1-cycle synchronous SRAM (`RM_IHPSG13_1P_512x32`)
 * with an arbitrary tracked word at `f_const_addr`, proving:
 *   0. F4 Hardware Interlock: `WRAP_TARGET` and `WRAP_END` cannot change while
 *      `core0_en == 1` (or while `ena == 0`).
 *   1. Exact 2-stage in-flight credit conservation:
 *        skid_occ_q + sram_ren_q + sram_rd_s1_q == 2  (in FETCH_RUN)
 *   2. Bounded Skid occupancy (`<= 2`) and zero dropped instructions across
 *      arbitrary stalls, branches, wrap loops, and ena==0 freezes.
 *   3. Exact PC continuity chain across ir_q, skid_fifo[0:1], A_DOUT, and A_ADDR.
 *   4. End-to-end SRAM data integrity into skid_fifo and ir_q.
 */
module pe_fetch_tb (
    input wire        clk,
    /* verilator lint_off SYNCASYNCNET */
    input wire        rst_n,
    /* verilator lint_on SYNCASYNCNET */
    input wire        ena,
    input wire        spi_cs_n,
    input wire        spi_sclk,
    input wire        spi_mosi,
    input wire        retire_seq,
    input wire        branch_taken,
    input wire [8:0]  branch_target,
    input wire [31:0] any_sram_word
);
    localparam logic [1:0]
        FETCH_IDLE    = 2'd0,
        FETCH_REFILL1 = 2'd1,
        FETCH_REFILL2 = 2'd2,
        FETCH_RUN     = 2'd3;

    function automatic logic [8:0] seq_next(
        input logic [8:0] pc,
        input logic [8:0] wt,
        input logic [8:0] we
    );
        seq_next = (pc == we) ? wt : (pc + 9'd1);
    endfunction

    // Symbolic tracked memory address & unconstrained symbolic initial data
    /* verilator lint_off UNDRIVEN */
    (* anyconst *) logic [8:0]  f_const_addr;
    /* verilator lint_on UNDRIVEN */

    logic [31:0] f_model_data_q;
    logic [31:0] sram_dout_q;

    // Real Host SPI register-file outputs driving pe_fetch (zero wrap assumptions!)
    wire        core0_en;
    wire        core0_sw_rst;
    wire [15:0] c0_wrap_target_full;
    wire [15:0] c0_wrap_end_full;
    wire        c0_imem_wr_en;
    wire [8:0]  c0_imem_wr_addr;
    wire [31:0] c0_imem_wr_data;

    wire [8:0]  cfg_wrap_target = c0_wrap_target_full[8:0];
    wire [8:0]  cfg_wrap_end    = c0_wrap_end_full[8:0];

    // Unused pe_host_spi outputs terminated cleanly for -Wall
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
    wire        core1_en;
    wire        core1_sw_rst;
    wire        chain_01;
    wire        chain_10;
    wire        dbg_step_c0;
    wire        dbg_step_c1;
    wire [7:0]  xbar_ctrl;
    wire [7:0]  xbar_od_mask;
    wire [15:0] c0_div_int;
    wire [7:0]  c0_div_frac;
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

    // pe_fetch outputs
    wire        ir_valid;
    wire [31:0] ir_word;
    wire [8:0]  ir_pc;
    wire        ir_brkpt;
    wire        ir_fault_arm;
    wire        ir_trace_mark;
    wire        ir_parity_err;
    wire        fetch_stall;
    wire [8:0]  sram_addr_q;
    wire        sram_men_q;
    wire        sram_ren_q;
    wire        sram_wen_q;
    wire [31:0] sram_wdata_q;
    wire [1:0]  fetch_state_o;
    wire [1:0]  skid_occ_o;
    wire        sram_rd_s1_o;
    wire [8:0]  skid_pc0_o;
    wire [8:0]  skid_pc1_o;
    wire [8:0]  sram_rd_s1_pc_o;
    wire [8:0]  prefetch_pc_o;
    wire [8:0]  refill_target_o;
    wire [8:0]  resume_pc_o;
    wire [31:0] skid0_o;
    wire [31:0] skid1_o;
    wire        ir_valid_q_o;

    pe_host_spi u_spi (
        .clk                     (clk),
        .rst_n                   (rst_n),
        .ena                     (ena),
        .spi_cs_n                (spi_cs_n),
        .spi_sclk                (spi_sclk),
        .spi_mosi                (spi_mosi),
        .spi_miso_out            (spi_miso_out),
        .c0_stalled              (1'b0),
        .c1_stalled              (1'b0),
        .c0_fetch_stall          (fetch_stall),
        .c1_fetch_stall          (1'b0),
        .c0_tx_full              (1'b0),
        .c0_tx_empty             (1'b1),
        .c0_rx_full              (1'b0),
        .c0_rx_empty             (1'b1),
        .c1_tx_full              (1'b0),
        .c1_tx_empty             (1'b1),
        .c1_rx_full              (1'b0),
        .c1_rx_empty             (1'b1),
        .c0_pc                   (ir_pc),
        .c1_pc                   (9'd0),
        .c0_brkpt_hit            (1'b0),
        .c1_brkpt_hit            (1'b0),
        .c0_stuff_err            (1'b0),
        .c1_stuff_err            (1'b0),
        .c0_line_err             (1'b0),
        .c1_line_err             (1'b0),
        .c0_sram_parity_err      (ir_parity_err),
        .c1_sram_parity_err      (1'b0),
        .c0_rx_ovf               (1'b0),
        .c1_rx_ovf               (1'b0),
        .c0_crc_mismatch         (1'b0),
        .c1_crc_mismatch         (1'b0),
        .c0_rx_fifo_rdata        (16'd0),
        .c1_rx_fifo_rdata        (16'd0),
        .irq_flags               (8'd0),
        .c0_crc_val              (32'd0),
        .c1_crc_val              (32'd0),
        .c0_xbar_od_lsb_wr       (1'b0),
        .c0_xbar_od_lsb_val      (5'd0),
        .c1_xbar_od_lsb_wr       (1'b0),
        .c1_xbar_od_lsb_val      (5'd0),
        .trace_wr_ptr            (9'd0),
        .trace_full              (1'b0),
        .trace_wrapped           (1'b0),
        .trace_armed             (1'b0),
        .trace_triggered         (1'b0),
        .trace_hw_clear_busy     (1'b0),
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
        .c0_wrap_target          (c0_wrap_target_full),
        .c0_wrap_end             (c0_wrap_end_full),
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

    // Gated SRAM memory enable contract (.A_MEN(sram_men_q & ena))
    wire sram_a_men = sram_men_q & ena;

    pe_fetch dut (
        .clk             (clk),
        .rst_n           (rst_n),
        .ena             (ena),
        .core_en         (core0_en),
        .sw_rst          (core0_sw_rst),
        .cfg_wrap_target (cfg_wrap_target),
        .cfg_wrap_end    (cfg_wrap_end),
        .imem_wr_en      (c0_imem_wr_en),
        .imem_wr_addr    (c0_imem_wr_addr),
        .imem_wr_data    (c0_imem_wr_data),
        .retire_seq      (retire_seq),
        .branch_taken    (branch_taken),
        .branch_target   (branch_target),
        .ir_valid        (ir_valid),
        .ir_word         (ir_word),
        .ir_pc           (ir_pc),
        .ir_brkpt        (ir_brkpt),
        .ir_fault_arm    (ir_fault_arm),
        .ir_trace_mark   (ir_trace_mark),
        .ir_parity_err   (ir_parity_err),
        .fetch_stall     (fetch_stall),
        .sram_addr_q     (sram_addr_q),
        .sram_men_q      (sram_men_q),
        .sram_ren_q      (sram_ren_q),
        .sram_wen_q      (sram_wen_q),
        .sram_wdata_q    (sram_wdata_q),
        .sram_dout       (sram_dout_q),
        .fetch_state_o   (fetch_state_o),
        .skid_occ_o      (skid_occ_o),
        .sram_rd_s1_o    (sram_rd_s1_o),
        .skid_pc0_o      (skid_pc0_o),
        .skid_pc1_o      (skid_pc1_o),
        .sram_rd_s1_pc_o (sram_rd_s1_pc_o),
        .prefetch_pc_o   (prefetch_pc_o),
        .refill_target_o (refill_target_o),
        .resume_pc_o     (resume_pc_o),
        .skid0_o         (skid0_o),
        .skid1_o         (skid1_o),
        .ir_valid_q_o    (ir_valid_q_o)
    );

    // Track single-port SRAM writes/reads to symbolic address f_const_addr
    reg past_valid;
    initial past_valid = 1'b0;
    initial begin
        sram_dout_q = 32'd0;
    end

    always @(posedge clk) begin
        past_valid <= 1'b1;

        if (sram_a_men && sram_wen_q && (sram_addr_q == f_const_addr)) begin
            f_model_data_q <= sram_wdata_q;
        end

        if (sram_a_men && sram_ren_q) begin
            if (sram_addr_q == f_const_addr) begin
                sram_dout_q <= f_model_data_q;
            end else begin
                sram_dout_q <= any_sram_word;
            end
        end
    end

    // Minimal reset & core execution handshake assumptions (ZERO wrap assumptions!)
    always @(*) begin
        if (!past_valid) begin
            assume (!rst_n);
        end
        // Handshake pulses are mutually exclusive and only occur when ir_valid
        assume (!(retire_seq && branch_taken));
        if (retire_seq || branch_taken) begin
            assume (ir_valid);
        end
    end

    wire [8:0] pc0 = ir_pc;
    wire [8:0] pc1 = seq_next(pc0, cfg_wrap_target, cfg_wrap_end);
    wire [8:0] pc2 = seq_next(pc1, cfg_wrap_target, cfg_wrap_end);
    wire [8:0] pc3 = seq_next(pc2, cfg_wrap_target, cfg_wrap_end);

    wire [8:0] rpc1 = seq_next(refill_target_o, cfg_wrap_target, cfg_wrap_end);
    wire [8:0] rpc2 = seq_next(rpc1, cfg_wrap_target, cfg_wrap_end);

    reg [2:0] consec_retires_q;
    reg       saw_full_skid_q;
    always @(posedge clk) begin
        if (!rst_n || (ena && core0_sw_rst)) begin
            consec_retires_q <= 3'd0;
            saw_full_skid_q  <= 1'b0;
        end else if (ena) begin
            if (retire_seq) begin
                consec_retires_q <= (consec_retires_q == 3'd7) ? 3'd7 : (consec_retires_q + 3'd1);
            end else begin
                consec_retires_q <= 3'd0;
            end
            if (skid_occ_o == 2'd2) begin
                saw_full_skid_q <= 1'b1;
            end
        end
    end

    always @(posedge clk) begin
        if (!rst_n) begin
            assert (fetch_state_o == FETCH_IDLE);
            assert (!ir_valid);
            assert (!ir_valid_q_o);
            assert (skid_occ_o == 2'd0);
            assert (!sram_rd_s1_o);
            assert (!sram_men_q);
            assert (!sram_ren_q);
            assert (!sram_wen_q);
            assert (resume_pc_o == 9'd0);
        end else if (past_valid) begin
            // 0. F4 Hardware Interlock: WRAP_TARGET and WRAP_END cannot change while core0_en == 1 (or !ena)
            if ($past(rst_n) && (!$past(ena) || $past(core0_en))) begin
                assert (c0_wrap_target_full == $past(c0_wrap_target_full));
                assert (c0_wrap_end_full    == $past(c0_wrap_end_full));
                assert (cfg_wrap_target     == $past(cfg_wrap_target));
                assert (cfg_wrap_end        == $past(cfg_wrap_end));
            end

            // 1. Synchronous reset & sw_rst invariants
            if ($past(!rst_n || (ena && core0_sw_rst))) begin
                assert (fetch_state_o == FETCH_IDLE);
                assert (!ir_valid);
                assert (!ir_valid_q_o);
                assert (skid_occ_o == 2'd0);
                assert (!sram_rd_s1_o);
                assert (!sram_men_q);
                assert (!sram_ren_q);
                assert (!sram_wen_q);
                assert (resume_pc_o == 9'd0);
            end else if ($past(!ena)) begin
                // 2. Strict ena==0 freeze invariant (including .A_MEN(sram_men_q & ena)==0)
                assert (fetch_state_o == $past(fetch_state_o));
                assert (skid_occ_o == $past(skid_occ_o));
                assert (sram_ren_q == $past(sram_ren_q));
                assert (sram_rd_s1_o == $past(sram_rd_s1_o));
                assert (ir_pc == $past(ir_pc));
                assert (ir_word == $past(ir_word));
                assert (sram_dout_q == $past(sram_dout_q));
            end

            // 3. No simultaneous read & write on single-port SRAM
            assert (!(sram_ren_q && sram_wen_q));
            if (!ena) begin
                assert (!sram_a_men);
            end

            // 4. State-by-state self-inductive pipeline & credit invariants
            assert (skid_occ_o <= 2'd2);

            case (fetch_state_o)
                FETCH_IDLE: begin
                    assert (!ir_valid_q_o);
                    assert (skid_occ_o == 2'd0);
                    assert (!sram_rd_s1_o);
                    assert (!sram_ren_q);
                end

                FETCH_REFILL1: begin
                    assert (!ir_valid_q_o);
                    assert (skid_occ_o == 2'd0);
                    assert (!sram_rd_s1_o);
                    assert (sram_men_q && sram_ren_q && !sram_wen_q);
                    assert (sram_addr_q == refill_target_o);
                    assert (prefetch_pc_o == rpc1);
                end

                FETCH_REFILL2: begin
                    assert (!ir_valid_q_o);
                    assert (skid_occ_o == 2'd0);
                    assert (sram_rd_s1_o);
                    assert (sram_men_q && sram_ren_q && !sram_wen_q);
                    assert (sram_rd_s1_pc_o == refill_target_o);
                    assert (sram_addr_q == rpc1);
                    assert (prefetch_pc_o == rpc2);
                    if (sram_rd_s1_pc_o == f_const_addr) begin
                        assert (sram_dout_q == f_model_data_q);
                    end
                end

                FETCH_RUN: begin
                    // Exact 2-stage credit conservation law:
                    //   skid_occ_q + sram_ren_q + sram_rd_s1_q == 2
                    assert (ir_valid_q_o);
                    assert (ir_valid);
                    assert (!sram_wen_q);
                    assert (sram_men_q == sram_ren_q);
                    assert (({1'b0, skid_occ_o} + {2'b00, sram_ren_q} + {2'b00, sram_rd_s1_o}) == 3'd2);
                    assert (!(skid_occ_o == 2'd2 && sram_rd_s1_o));
                    assert (!(skid_occ_o == 2'd2 && sram_ren_q));
                    assert (prefetch_pc_o == pc3);

                    // Exact PC chain continuity across all 4 reachable credit tuples
                    if (skid_occ_o == 2'd0) begin
                        assert (sram_rd_s1_o && sram_ren_q);
                        assert (sram_rd_s1_pc_o == pc1);
                        assert (sram_addr_q == pc2);
                    end else if (skid_occ_o == 2'd1) begin
                        assert (skid_pc0_o == pc1);
                        if (sram_rd_s1_o) begin
                            assert (!sram_ren_q);
                            assert (sram_rd_s1_pc_o == pc2);
                        end else begin
                            assert (sram_ren_q);
                            assert (sram_addr_q == pc2);
                        end
                    end else begin
                        assert (!sram_rd_s1_o && !sram_ren_q);
                        assert (skid_pc0_o == pc1);
                        assert (skid_pc1_o == pc2);
                    end

                    // End-to-end symbolic SRAM data integrity
                    if (ir_pc == f_const_addr) begin
                        assert (ir_word == f_model_data_q);
                    end
                    if ((skid_occ_o >= 2'd1) && (skid_pc0_o == f_const_addr)) begin
                        assert (skid0_o == f_model_data_q);
                    end
                    if ((skid_occ_o == 2'd2) && (skid_pc1_o == f_const_addr)) begin
                        assert (skid1_o == f_model_data_q);
                    end
                    if (sram_rd_s1_o && (sram_rd_s1_pc_o == f_const_addr)) begin
                        assert (sram_dout_q == f_model_data_q);
                    end
                end
            endcase
        end

        // Meaningful liveness/reachability cover witnesses (driven over real SPI)
        cover (past_valid && skid_occ_o == 2'd2);
        cover (past_valid && fetch_state_o == FETCH_RUN && ir_pc == cfg_wrap_end && (cfg_wrap_end != cfg_wrap_target));
        cover (past_valid && fetch_state_o == FETCH_RUN && branch_taken);
        cover (past_valid && saw_full_skid_q && (consec_retires_q >= 3'd4));
        cover (past_valid && (fetch_state_o == FETCH_RUN) && ir_brkpt && ir_fault_arm && ir_trace_mark && ir_parity_err);
    end

    wire _unused_tb = &{
        spi_miso_out, wire_mem_cfg, hw_clear_go_pulse, trace_ctrl, trace_ctrl_wr_pulse,
        trace_clr_pulse, trace_trig_mask, trace_trig_val, trace_rd_addr, trace_rd_addr_wr_pulse,
        trace_rd_pop, trace_wr_en, trace_wr_addr, trace_wr_data, stream_len, assert_ctrl,
        assert_idx, assert_sel_cfg_wr_en, assert_thresh_wr_en, assert_cfg_wdata,
        assert_status_wr_en, assert_status_wdata, prng_seed_wr_en, prng_seed_wdata,
        c1_imem_wr_en, c1_imem_wr_addr, c1_imem_wr_data, c0_fsm_wr_en, c0_fsm_wr_addr,
        c0_fsm_wr_data, c1_fsm_wr_en, c1_fsm_wr_addr, c1_fsm_wr_data, c0_tx_push,
        c0_tx_wdata, c0_rx_pop, c1_tx_push, c1_tx_wdata, c1_rx_pop, irq_host_clr_mask,
        core1_en, core1_sw_rst, chain_01, chain_10, dbg_step_c0, dbg_step_c1, xbar_ctrl,
        xbar_od_mask, c0_div_int, c0_div_frac, c0_shift_ctrl, c0_pin_base, c0_pin_side,
        c0_pin_width, c0_plse_cfg, c0_plse_cfg_wr_pulse, c0_plse_poly, c0_plse_init,
        c0_plse_ctrl, c0_plse_ctrl_wr_pulse, c0_plse_crc_reset_pulse, c0_plse_filt,
        c0_plse_pat_match, c0_fault_cfg, c0_fault_cfg_wr_pulse, c0_plse_bit_clks,
        c1_div_int, c1_div_frac, c1_wrap_target, c1_wrap_end, c1_shift_ctrl, c1_pin_base,
        c1_pin_side, c1_pin_width, c1_plse_cfg, c1_plse_cfg_wr_pulse, c1_plse_poly,
        c1_plse_init, c1_plse_ctrl, c1_plse_ctrl_wr_pulse, c1_plse_crc_reset_pulse,
        c1_plse_filt, c1_plse_pat_match, c1_fault_cfg, c1_fault_cfg_wr_pulse, c1_plse_bit_clks
    };

endmodule

`endif

`default_nettype wire
