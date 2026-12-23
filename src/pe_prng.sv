`default_nettype none

/**
 * 32-Bit Maximal-Length Galois LFSR PRNG (`T3.4d`, `x^32 + x^22 + x^2 + x + 1`).
 *
 * - Period: 2^32 - 1 (mask 32'hE000_0200, verified primitive over GF(2)).
 * - Resets on hardware `!rst_n` to 32'hACE1_1337 (persists across `core*_sw_rst`).
 * - Writing 32'd0 to `PRNG_SEED` (0x3D) automatically reloads 32'hACE1_1337
 *   so the LFSR can never enter the absorbing all-zero state.
 * - Seed write takes priority over `step_en` on the same cycle; freezes on `!ena`.
 */
module pe_prng (
    input  wire        clk,
`ifdef FORMAL
    /* verilator lint_off SYNCASYNCNET */
`endif
    input  wire        rst_n,
`ifdef FORMAL
    /* verilator lint_on SYNCASYNCNET */
`endif
    input  wire        ena,
    input  wire        seed_wr_en,
    input  wire [31:0] seed_wdata,
    input  wire        step_en,
    output wire [31:0] prng_val
);

    localparam logic [31:0] PRNG_DEFAULT_SEED = 32'hACE1_1337;
    localparam logic [31:0] PRNG_GALOIS_MASK  = 32'hE000_0200;

    // Store raw zero-reset FFs so native IHP sg13cmos5l_dfrbpq_1.RESET_B maps cleanly
    logic [31:0] lfsr_raw_q;
    wire  [31:0] lfsr_q    = lfsr_raw_q ^ PRNG_DEFAULT_SEED;
    wire  [31:0] lfsr_next = {1'b0, lfsr_q[31:1]} ^ (lfsr_q[0] ? PRNG_GALOIS_MASK : 32'd0);

    assign prng_val = lfsr_q;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            lfsr_raw_q <= 32'd0;
        end else if (ena) begin
            if (seed_wr_en) begin
                lfsr_raw_q <= (seed_wdata == 32'd0) ? 32'd0 : (seed_wdata ^ PRNG_DEFAULT_SEED);
            end else if (step_en) begin
                lfsr_raw_q <= lfsr_next ^ PRNG_DEFAULT_SEED;
            end
        end
    end

`ifdef FORMAL
    reg past_valid_prng;
    initial past_valid_prng = 1'b0;

    always @(posedge clk) begin
        if (!past_valid_prng) begin
            assume (!rst_n);
        end
        past_valid_prng <= 1'b1;

        // 1-inductive non-zero lockup immunity
        assert (lfsr_q != 32'd0);

        if (!rst_n) begin
            assert (lfsr_q == PRNG_DEFAULT_SEED);
        end else if (past_valid_prng) begin
            if ($past(!rst_n)) begin
                assert (lfsr_q == PRNG_DEFAULT_SEED);
            end else if ($past(!ena)) begin
                assert (lfsr_q == $past(lfsr_q));
            end else if ($past(seed_wr_en && (seed_wdata == 32'd0))) begin
                assert (lfsr_q == PRNG_DEFAULT_SEED);
            end else if ($past(seed_wr_en && (seed_wdata != 32'd0))) begin
                assert (lfsr_q == $past(seed_wdata));
            end else if ($past(step_en)) begin
                assert (lfsr_q == $past(lfsr_next));
            end else begin
                assert (lfsr_q == $past(lfsr_q));
            end
        end

        cover (past_valid_prng && ena && seed_wr_en && (seed_wdata == 32'd0));
        cover (past_valid_prng && ena && step_en && (lfsr_q != PRNG_DEFAULT_SEED));
    end
`endif

endmodule

`default_nettype wire
