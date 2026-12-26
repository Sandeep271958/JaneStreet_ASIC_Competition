`default_nettype none

/**
 * Registered 24-Pin Crossbar, Loopback Mux, and Glitch-Free Pad Boundary.
 *
 * Registers uo_out[7:1], uio_out[7:0], and uio_oe[7:0] on posedge clk directly
 * from core/U-PLSE next-state outputs; uo_out[0] (HOST_MISO) bypasses this
 * secondary register stage and is driven directly from pe_host_spi.miso_bit_reg
 * to minimize round-trip read turnaround latency.
 */
module pe_crossbar (
    input  wire        clk,
`ifdef FORMAL
    /* verilator lint_off SYNCASYNCNET */
`endif
    input  wire        rst_n,
`ifdef FORMAL
    /* verilator lint_on SYNCASYNCNET */
`endif
    input  wire        ena,

    // Control registers
    input  wire [7:0]  xbar_ctrl,   // [0]=LP01, [1]=LP10, [2]=IRQ_LP, [3]=BYPASS_PADS, [4]=CHAIN_CLR
    input  wire [7:0]  xbar_od_mask, // Generic per-pin open-drain mask across uio[7:0]
    input  wire [7:0]  irq_flags,
    input  wire        alert_irq,    // Breakpoint / parity / trace-full / assert alert OR'd onto STATUS_IRQ
    input  wire        assert_hiz_active, // Registered reflex Hi-Z release for uio_oe
    input  wire [5:0]  assert_ext_trig_mask, // Registered 1-clk PROTO_OUT scope trigger
    input  wire        spi_miso_out,

    // External physical pad inputs
    input  wire [7:0]  ui_in,
    input  wire [7:0]  uio_in,

    // Registered core outputs (used for internal loopback into the peer core & overlap check)
    input  wire [23:0] c0_eff_mask,
    input  wire [23:0] c0_eff_val,
    input  wire [7:0]  c0_eff_oe_val,
    input  wire [23:0] c1_eff_mask,
    input  wire [23:0] c1_eff_val,
    input  wire [7:0]  c1_eff_oe_val,

    // Combinational next-state core/U-PLSE outputs (registered at pad boundary)
    input  wire [23:0] c0_next_out_mask,
    input  wire [23:0] c0_next_out_val,
    input  wire [23:0] c0_next_oe_mask,
    input  wire [23:0] c0_next_oe_val,

    input  wire [23:0] c1_next_out_mask,
    input  wire [23:0] c1_next_out_val,
    input  wire [23:0] c1_next_oe_mask,
    input  wire [23:0] c1_next_oe_val,

    // pe_trace REPLAY mode uio[7:0] override (before XBAR_OD_MASK & BYPASS_PADS)
    input  wire        replay_active,
    input  wire [7:0]  replay_uio_oe,
    input  wire [7:0]  replay_uio_out,

    // Internal input buses routed to Core 0 and Core 1 (through U-PLSE deglitch)
    output wire [23:0] c0_pin_in_raw,
    output wire [23:0] c1_pin_in_raw,
    output wire        ext_trig_sync,
    output wire [15:0] trace_bus,
    output wire [15:0] assert_bus,
    output wire        drive_fight_err,

    // Registered Tiny Tapeout physical pad outputs
    output wire [7:0]  uo_out,
    output logic [7:0] uio_out,
    output logic [7:0] uio_oe
);

    // 2-FF metastability synchronizers on asynchronous external pad inputs
    // (ui_in[7:0] and uio_in[7:0]). Synchronous internal loopback (LOOPBACK_01 /
    // LOOPBACK_10) bypasses these external synchronizers directly via c0/c1_eff_val.
    (* keep *) logic [7:0] ui_in_sync0_q,  ui_in_sync1_q;
    (* keep *) logic [7:0] uio_in_sync0_q, uio_in_sync1_q;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            ui_in_sync0_q  <= 8'h00;
            ui_in_sync1_q  <= 8'h00;
            uio_in_sync0_q <= 8'h00;
            uio_in_sync1_q <= 8'h00;
        end else if (ena) begin
            ui_in_sync0_q  <= ui_in;
            ui_in_sync1_q  <= ui_in_sync0_q;
            uio_in_sync0_q <= uio_in;
            uio_in_sync1_q <= uio_in_sync0_q;
        end
    end

    wire [23:0] ext_bus = {ui_in_sync1_q, uo_out, uio_in_sync1_q};
    assign ext_trig_sync = ui_in_sync1_q[3];
    // S3: Unified observation bus exposes PROTO_IN[1:0] and removes MISO/IRQ self-observation
    assign trace_bus     = {ext_bus[15:10], ext_bus[21:20], ext_bus[7:0]};
    assign assert_bus    = trace_bus;

    // Internal self-test loopback routing (bypasses external 2-FF sync on peer-driven pins)
    assign c1_pin_in_raw = xbar_ctrl[0] ? ((ext_bus & ~c0_eff_mask) | (c0_eff_val & c0_eff_mask)) : ext_bus;
    assign c0_pin_in_raw = xbar_ctrl[1] ? ((ext_bus & ~c1_eff_mask) | (c1_eff_val & c1_eff_mask)) : ext_bus;

    // Pad output combining (Core 1 overrides Core 0 on pin overlap)
    wire [23:0] comb_val = (c0_next_out_val & c0_next_out_mask & ~c1_next_out_mask) |
                           (c1_next_out_val & c1_next_out_mask);

    wire [23:0] c0_oe_en = c0_next_oe_val & (c0_next_oe_mask | c0_next_out_mask) & ~c1_next_out_mask;
    wire [23:0] c1_oe_en = c1_next_oe_val & (c1_next_oe_mask | c1_next_out_mask);
    wire [23:0] comb_oe  = c0_oe_en | c1_oe_en;

    logic [7:1] next_uo_out_hi;
    logic [7:1] uo_out_r;
    logic [7:0] next_uio_out;
    logic [7:0] next_uio_oe;

    always_comb begin : comb_pad_drivers
        next_uo_out_hi      = comb_val[15:9];
        next_uo_out_hi[7:2] = comb_val[15:10] | assert_ext_trig_mask;
        next_uo_out_hi[1]   = (irq_flags != 8'd0) || alert_irq;

        next_uio_out = replay_active ? replay_uio_out : comb_val[7:0];
        next_uio_oe  = replay_active ? replay_uio_oe  : comb_oe[7:0];

        // Generic per-pin open-drain modulation across uio[7:0]
        for (int i = 0; i < 8; i = i + 1) begin
            if (xbar_od_mask[i]) begin
                if (next_uio_out[i]) next_uio_oe[i] = 1'b0;
                next_uio_out[i] = 1'b0;
            end
        end

        // Registered reflex hiz_on_hit releases bidirectional pads without blanking PROTO_OUT
        if (assert_hiz_active) begin
            next_uio_oe = 8'h00;
        end

        // BYPASS_PADS suppresses protocol pad toggling during internal self-test
        if (xbar_ctrl[3]) begin
            next_uio_oe         = 8'h00;
            next_uo_out_hi[7:2] = 6'd0;
        end
    end

    // (d') Strictly registered per-pin push-pull drive-fight (6-cycle static debounce)
    //      & internal dual-core push-pull / dedicated-output mask-overlap detector
    logic [7:0] prev_uio_oe_q, prev_uio_out_q;
    logic [2:0] df_cnt_q [0:7];
    logic       ext_drive_fight_q;
    logic       int_mask_overlap_q;
    logic [7:0] per_pin_df_hit;

    always_comb begin : comb_drive_fight
        logic pin_static;
        logic pin_pp_mm;
        for (int i = 0; i < 8; i = i + 1) begin
            pin_static = (uio_oe[i] == prev_uio_oe_q[i]) && (uio_out[i] == prev_uio_out_q[i]);
            pin_pp_mm  = uio_oe[i] && !xbar_od_mask[i] && (uio_out[i] != uio_in_sync1_q[i]);
            per_pin_df_hit[i] = pin_static && pin_pp_mm && (df_cnt_q[i] >= 3'd5);
        end
    end

    assign drive_fight_err = ext_drive_fight_q | int_mask_overlap_q;

    wire _unused_xbar = &{xbar_ctrl[7:4], xbar_ctrl[2], comb_val[23:16], comb_val[8], comb_oe[23:8]};

    assign uo_out = {uo_out_r, spi_miso_out};

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            uo_out_r           <= 7'h00;
            uio_out            <= 8'h00;
            uio_oe             <= 8'h00;
            prev_uio_oe_q      <= 8'h00;
            prev_uio_out_q     <= 8'h00;
            ext_drive_fight_q  <= 1'b0;
            int_mask_overlap_q <= 1'b0;
            for (int i = 0; i < 8; i = i + 1) begin
                df_cnt_q[i] <= 3'd0;
            end
        end else if (ena) begin
            uo_out_r       <= next_uo_out_hi;
            uio_out        <= next_uio_out;
            uio_oe         <= next_uio_oe;
            prev_uio_oe_q  <= uio_oe;
            prev_uio_out_q <= uio_out;
            for (int i = 0; i < 8; i = i + 1) begin
                if ((uio_oe[i] == prev_uio_oe_q[i]) && (uio_out[i] == prev_uio_out_q[i]) &&
                    uio_oe[i] && !xbar_od_mask[i] && (uio_out[i] != uio_in_sync1_q[i])) begin
                    df_cnt_q[i] <= (df_cnt_q[i] == 3'd7) ? 3'd7 : (df_cnt_q[i] + 3'd1);
                end else begin
                    df_cnt_q[i] <= 3'd0;
                end
            end
            ext_drive_fight_q  <= |per_pin_df_hit;
            int_mask_overlap_q <= |(c0_eff_mask[15:10] & c1_eff_mask[15:10]) ||
                                  |(c0_eff_oe_val & c1_eff_oe_val & ~xbar_od_mask);
        end
    end

`ifdef FORMAL
    pe_crossbar_formal u_formal_crossbar (
        .clk               (clk),
        .rst_n             (rst_n),
        .ena               (ena),
        .xbar_ctrl         (xbar_ctrl),
        .xbar_od_mask      (xbar_od_mask),
        .assert_hiz_active (assert_hiz_active),
        .ext_drive_fight_q (ext_drive_fight_q),
        .uo_out            (uo_out),
        .uio_out           (uio_out),
        .uio_oe            (uio_oe)
    );
`endif

endmodule

`default_nettype wire
