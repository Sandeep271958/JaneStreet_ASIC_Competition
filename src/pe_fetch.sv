`default_nettype none

/**
 * 2-Cycle Registered-Boundary SRAM Instruction Fetch & 2-Word Skid FIFO (v3.1).
 *
 * Designed for IHP RM_IHPSG13_1P_512x32_c2_bm_bist (1-cycle synchronous read):
 *   - All SRAM inputs (A_ADDR, A_MEN, A_WEN, A_REN, A_DIN) are driven strictly
 *     from flip-flops; top-level / wrapper MUST gate .A_MEN(sram_men_q & ena).
 *   - SRAM A_DOUT[31:0] feeds only flip-flops (ir_q, skid0_q, skid1_q), keeping
 *     pin load strictly under the 0.064 pF Liberty cap limit with zero comb paths.
 *   - Exact 2-stage in-flight credit law in FETCH_RUN:
 *       skid_occ_q + sram_ren_q + sram_rd_s1_q == 2
 *     sustaining 60 MIPS sequential/.wrap throughput (0 bubbles) while guaranteeing
 *     zero dropped instructions under arbitrary stalls.
 */
module pe_fetch (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        ena,
    input  wire        core_en,
    input  wire        sw_rst,

    // Wrap bounds (up to 512 words)
    input  wire [8:0]  cfg_wrap_target,
    input  wire [8:0]  cfg_wrap_end,

    // Host IMEM write port (honored when !core_en / FETCH_IDLE)
    input  wire        imem_wr_en,
    input  wire [8:0]  imem_wr_addr,
    input  wire [31:0] imem_wr_data,

    // Core execution handshake (mutually exclusive 1-cycle pulses when ir_valid)
    input  wire        retire_seq,
    input  wire        branch_taken,
    input  wire [8:0]  branch_target,

    // Current instruction & hardware tag outputs
    output wire        ir_valid,
    output wire [31:0] ir_word,
    output wire [8:0]  ir_pc,
    output wire        ir_brkpt,
    output wire        ir_fault_arm,
    output wire        ir_trace_mark,
    output wire        ir_parity_err,
    output wire        fetch_stall,

    // Registered SRAM interface (top-level gates .A_MEN(sram_men_q & ena))
    output logic [8:0]  sram_addr_q,
    output logic        sram_men_q,
    output logic        sram_ren_q,
    output logic        sram_wen_q,
    output logic [31:0] sram_wdata_q,
    input  wire  [31:0] sram_dout,

    // Observability outputs for debug & formal verification
    output wire [1:0]  fetch_state_o,
    output wire [1:0]  skid_occ_o,
    output wire        sram_rd_s1_o,
    output wire [8:0]  skid_pc0_o,
    output wire [8:0]  skid_pc1_o,
    output wire [8:0]  sram_rd_s1_pc_o,
    output wire [8:0]  prefetch_pc_o,
    output wire [8:0]  refill_target_o,
    output wire [8:0]  resume_pc_o
`ifdef FORMAL
    ,
    output wire [31:0] skid0_o,
    output wire [31:0] skid1_o,
    output wire        ir_valid_q_o
`endif
);

    localparam logic [1:0]
        FETCH_IDLE    = 2'd0,
        FETCH_REFILL1 = 2'd1,
        FETCH_REFILL2 = 2'd2,
        FETCH_RUN     = 2'd3;

    function automatic logic [8:0] seq_next_pc(
        input logic [8:0] pc,
        input logic [8:0] wt,
        input logic [8:0] we
    );
        seq_next_pc = (pc == we) ? wt : (pc + 9'd1);
    endfunction

    logic [1:0]  fetch_state_q;
    logic [31:0] ir_q;
    logic [8:0]  ir_pc_q;
    logic        ir_valid_q;

    logic [31:0] skid0_q;
    logic [31:0] skid1_q;
    logic [8:0]  skid_pc0_q;
    logic [8:0]  skid_pc1_q;
    logic [1:0]  skid_occ_q;

    logic        sram_rd_s1_q;
    logic [8:0]  sram_rd_s1_pc_q;
    logic [8:0]  prefetch_pc_q;
    logic [8:0]  refill_target_q;
    logic [8:0]  resume_pc_q;

    wire sw_rst_eff = ena && sw_rst;

    // 2-stage in-flight credit check in FETCH_RUN:
    // Keep skid_occ_q + sram_ren_q + sram_rd_s1_q == 2 after retirement.
    wire [2:0] credits_after_retire =
        ({1'b0, skid_occ_q} + {2'b00, sram_ren_q} + {2'b00, sram_rd_s1_q}) - {2'b00, retire_seq};
    wire launch_next = (credits_after_retire < 3'd2);

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            fetch_state_q   <= FETCH_IDLE;
            ir_q            <= 32'd0;
            ir_pc_q         <= 9'd0;
            ir_valid_q      <= 1'b0;
            skid0_q         <= 32'd0;
            skid1_q         <= 32'd0;
            skid_pc0_q      <= 9'd0;
            skid_pc1_q      <= 9'd0;
            skid_occ_q      <= 2'd0;
            sram_addr_q     <= 9'd0;
            sram_men_q      <= 1'b0;
            sram_ren_q      <= 1'b0;
            sram_wen_q      <= 1'b0;
            sram_wdata_q    <= 32'd0;
            sram_rd_s1_q    <= 1'b0;
            sram_rd_s1_pc_q <= 9'd0;
            prefetch_pc_q   <= 9'd0;
            refill_target_q <= 9'd0;
            resume_pc_q     <= 9'd0;
        end else if (sw_rst_eff) begin
            fetch_state_q   <= FETCH_IDLE;
            ir_q            <= 32'd0;
            ir_pc_q         <= 9'd0;
            ir_valid_q      <= 1'b0;
            skid0_q         <= 32'd0;
            skid1_q         <= 32'd0;
            skid_pc0_q      <= 9'd0;
            skid_pc1_q      <= 9'd0;
            skid_occ_q      <= 2'd0;
            sram_addr_q     <= 9'd0;
            sram_men_q      <= 1'b0;
            sram_ren_q      <= 1'b0;
            sram_wen_q      <= 1'b0;
            sram_wdata_q    <= 32'd0;
            sram_rd_s1_q    <= 1'b0;
            sram_rd_s1_pc_q <= 9'd0;
            prefetch_pc_q   <= 9'd0;
            refill_target_q <= 9'd0;
            resume_pc_q     <= 9'd0;
        end else if (ena) begin
            sram_wdata_q <= imem_wr_data;
            case (fetch_state_q)
                FETCH_IDLE: begin
                    ir_valid_q   <= 1'b0;
                    skid_occ_q   <= 2'd0;
                    sram_rd_s1_q <= 1'b0;
                    if (core_en) begin
                        sram_addr_q     <= resume_pc_q;
                        sram_men_q      <= 1'b1;
                        sram_ren_q      <= 1'b1;
                        sram_wen_q      <= 1'b0;
                        refill_target_q <= resume_pc_q;
                        prefetch_pc_q   <= seq_next_pc(resume_pc_q, cfg_wrap_target, cfg_wrap_end);
                        fetch_state_q   <= FETCH_REFILL1;
                    end else if (imem_wr_en) begin
                        sram_addr_q  <= imem_wr_addr;
                        sram_men_q   <= 1'b1;
                        sram_wen_q   <= 1'b1;
                        sram_ren_q   <= 1'b0;
                    end else begin
                        sram_men_q <= 1'b0;
                        sram_ren_q <= 1'b0;
                        sram_wen_q <= 1'b0;
                    end
                end

                FETCH_REFILL1: begin
                    if (!core_en) begin
                        fetch_state_q <= FETCH_IDLE;
                        resume_pc_q   <= refill_target_q;
                        ir_valid_q    <= 1'b0;
                        skid_occ_q    <= 2'd0;
                        sram_men_q    <= 1'b0;
                        sram_ren_q    <= 1'b0;
                        sram_wen_q    <= 1'b0;
                        sram_rd_s1_q  <= 1'b0;
                    end else begin
                        sram_rd_s1_q    <= 1'b1;
                        sram_rd_s1_pc_q <= sram_addr_q;
                        sram_addr_q     <= prefetch_pc_q;
                        sram_men_q      <= 1'b1;
                        sram_ren_q      <= 1'b1;
                        sram_wen_q      <= 1'b0;
                        prefetch_pc_q   <= seq_next_pc(prefetch_pc_q, cfg_wrap_target, cfg_wrap_end);
                        fetch_state_q   <= FETCH_REFILL2;
                    end
                end

                FETCH_REFILL2: begin
                    if (!core_en) begin
                        fetch_state_q <= FETCH_IDLE;
                        resume_pc_q   <= refill_target_q;
                        ir_valid_q    <= 1'b0;
                        skid_occ_q    <= 2'd0;
                        sram_men_q    <= 1'b0;
                        sram_ren_q    <= 1'b0;
                        sram_wen_q    <= 1'b0;
                        sram_rd_s1_q  <= 1'b0;
                    end else begin
                        ir_q            <= sram_dout;
                        ir_pc_q         <= sram_rd_s1_pc_q;
                        ir_valid_q      <= 1'b1;
                        skid_occ_q      <= 2'd0;
                        sram_rd_s1_q    <= 1'b1;
                        sram_rd_s1_pc_q <= sram_addr_q;
                        sram_addr_q     <= prefetch_pc_q;
                        sram_men_q      <= 1'b1;
                        sram_ren_q      <= 1'b1;
                        sram_wen_q      <= 1'b0;
                        prefetch_pc_q   <= seq_next_pc(prefetch_pc_q, cfg_wrap_target, cfg_wrap_end);
                        fetch_state_q   <= FETCH_RUN;
                    end
                end

                FETCH_RUN: begin
                    if (!core_en) begin
                        fetch_state_q <= FETCH_IDLE;
                        resume_pc_q   <= ir_pc_q;
                        ir_valid_q    <= 1'b0;
                        skid_occ_q    <= 2'd0;
                        sram_men_q    <= 1'b0;
                        sram_ren_q    <= 1'b0;
                        sram_wen_q    <= 1'b0;
                        sram_rd_s1_q  <= 1'b0;
                    end else if (branch_taken) begin
                        ir_valid_q      <= 1'b0;
                        skid_occ_q      <= 2'd0;
                        sram_rd_s1_q    <= 1'b0;
                        sram_addr_q     <= branch_target;
                        sram_men_q      <= 1'b1;
                        sram_ren_q      <= 1'b1;
                        sram_wen_q      <= 1'b0;
                        refill_target_q <= branch_target;
                        prefetch_pc_q   <= seq_next_pc(branch_target, cfg_wrap_target, cfg_wrap_end);
                        fetch_state_q   <= FETCH_REFILL1;
                    end else begin
                        sram_rd_s1_q    <= sram_ren_q;
                        sram_rd_s1_pc_q <= sram_addr_q;

                        if (launch_next) begin
                            sram_addr_q   <= prefetch_pc_q;
                            sram_men_q    <= 1'b1;
                            sram_ren_q    <= 1'b1;
                            sram_wen_q    <= 1'b0;
                            prefetch_pc_q <= seq_next_pc(prefetch_pc_q, cfg_wrap_target, cfg_wrap_end);
                        end else begin
                            sram_men_q <= 1'b0;
                            sram_ren_q <= 1'b0;
                            sram_wen_q <= 1'b0;
                        end

                        case ({retire_seq, sram_rd_s1_q})
                            2'b00: begin
                                // Stall with no arriving SRAM data: hold ir_q and skid_fifo
                            end
                            2'b01: begin
                                // Stall while A_DOUT delivers an instruction: push into skid FIFO
                                if (skid_occ_q == 2'd0) begin
                                    skid0_q    <= sram_dout;
                                    skid_pc0_q <= sram_rd_s1_pc_q;
                                    skid_occ_q <= 2'd1;
                                end else if (skid_occ_q == 2'd1) begin
                                    skid1_q    <= sram_dout;
                                    skid_pc1_q <= sram_rd_s1_pc_q;
                                    skid_occ_q <= 2'd2;
                                end
                            end
                            2'b10: begin
                                // Retire sequential with no arriving SRAM data: pop skid0 -> ir_q
                                if (skid_occ_q != 2'd0) begin
                                    ir_q       <= skid0_q;
                                    ir_pc_q    <= skid_pc0_q;
                                    skid0_q    <= skid1_q;
                                    skid_pc0_q <= skid_pc1_q;
                                    skid_occ_q <= skid_occ_q - 2'd1;
                                end
                            end
                            2'b11: begin
                                // Retire sequential while A_DOUT delivers data
                                if (skid_occ_q == 2'd0) begin
                                    ir_q       <= sram_dout;
                                    ir_pc_q    <= sram_rd_s1_pc_q;
                                    skid_occ_q <= 2'd0;
                                end else if (skid_occ_q == 2'd1) begin
                                    ir_q       <= skid0_q;
                                    ir_pc_q    <= skid_pc0_q;
                                    skid0_q    <= sram_dout;
                                    skid_pc0_q <= sram_rd_s1_pc_q;
                                    skid_occ_q <= 2'd1;
                                end else begin
                                    // Unreachable under credit invariant; preserve skid0->ir_q
                                    ir_q       <= skid0_q;
                                    ir_pc_q    <= skid_pc0_q;
                                    skid0_q    <= skid1_q;
                                    skid_pc0_q <= skid_pc1_q;
                                    skid_occ_q <= 2'd1;
                                end
                            end
                        endcase
                    end
                end
            endcase
        end
    end

    assign ir_valid        = ir_valid_q && (fetch_state_q == FETCH_RUN);
    assign ir_word         = ir_q;
    assign ir_pc           = ir_pc_q;
    assign ir_brkpt        = ir_q[24];
    assign ir_fault_arm    = ir_q[25];
    assign ir_trace_mark   = ir_q[26];
    assign ir_parity_err   = ir_valid && !(^ir_q);
    assign fetch_stall     = core_en && !ir_valid;

    assign fetch_state_o   = fetch_state_q;
    assign skid_occ_o      = skid_occ_q;
    assign sram_rd_s1_o    = sram_rd_s1_q;
    assign skid_pc0_o      = skid_pc0_q;
    assign skid_pc1_o      = skid_pc1_q;
    assign sram_rd_s1_pc_o = sram_rd_s1_pc_q;
    assign prefetch_pc_o   = prefetch_pc_q;
    assign refill_target_o = refill_target_q;
    assign resume_pc_o     = resume_pc_q;
`ifdef FORMAL
    assign skid0_o         = skid0_q;
    assign skid1_o         = skid1_q;
    assign ir_valid_q_o    = ir_valid_q;
`endif

endmodule

`default_nettype wire
