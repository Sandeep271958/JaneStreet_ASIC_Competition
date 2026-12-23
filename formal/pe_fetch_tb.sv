`default_nettype none

`ifdef FORMAL

/**
 * Unbounded k-Induction Formal Testbench for `pe_fetch` (T2.2b).
 *
 * Models a symbolic 512x32 1-cycle synchronous SRAM (`RM_IHPSG13_1P_512x32`)
 * with an arbitrary tracked word at `f_const_addr`, proving:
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
    input wire        core_en,
    input wire        sw_rst,
    input wire [8:0]  cfg_wrap_target,
    input wire [8:0]  cfg_wrap_end,
    input wire        imem_wr_en,
    input wire [8:0]  imem_wr_addr,
    input wire [31:0] imem_wr_data,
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

    // Gated SRAM memory enable contract (.A_MEN(sram_men_q & ena))
    wire sram_a_men = sram_men_q & ena;

    pe_fetch dut (
        .clk             (clk),
        .rst_n           (rst_n),
        .ena             (ena),
        .core_en         (core_en),
        .sw_rst          (sw_rst),
        .cfg_wrap_target (cfg_wrap_target),
        .cfg_wrap_end    (cfg_wrap_end),
        .imem_wr_en      (imem_wr_en),
        .imem_wr_addr    (imem_wr_addr),
        .imem_wr_data    (imem_wr_data),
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

    // Execution handshake & wrap stability assumptions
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

    always @(posedge clk) begin
        // Wrap bounds stay static while core execution is active (SPI config contract)
        if (past_valid && (fetch_state_o != FETCH_IDLE)) begin
            assume (cfg_wrap_target == $past(cfg_wrap_target));
            assume (cfg_wrap_end == $past(cfg_wrap_end));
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
        if (!rst_n || (ena && sw_rst)) begin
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
            // 1. Synchronous reset & sw_rst invariants
            if ($past(!rst_n || (ena && sw_rst))) begin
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

        // Meaningful liveness/reachability cover witnesses
        cover (past_valid && skid_occ_o == 2'd2);
        cover (past_valid && fetch_state_o == FETCH_RUN && ir_pc == cfg_wrap_end && (cfg_wrap_end != cfg_wrap_target));
        cover (past_valid && fetch_state_o == FETCH_RUN && branch_taken);
        cover (past_valid && saw_full_skid_q && (consec_retires_q >= 3'd4));
        cover (past_valid && (fetch_state_o == FETCH_RUN) && ir_brkpt && ir_fault_arm && ir_trace_mark && ir_parity_err);
    end

    wire _unused_tb = &{fetch_stall};

endmodule

`endif

`default_nettype wire
