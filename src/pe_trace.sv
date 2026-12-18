`default_nettype none

/**
 * Tri-Modal 2 KB Wire Memory Controller (`u_sram_trace`: RM_IHPSG13_1P_512x32_c2_bm_bist).
 *
 * Strictly drives every SRAM macro pin (`A_ADDR`, `A_DIN`, `A_WEN`, `A_REN`, `A_MEN`)
 * from flip-flops and captures `A_DOUT` strictly into near-macro flip-flops
 * (`trace_rd_buf_q`, `skid_buf_q[0:1]`, or the active-word registers `stx_word_q` /
 * `replay_*_q`), honoring all T2.6 physical invariants while sustaining 60 MHz
 * zero-bubble streaming across back-to-back single-cycle transitions.
 *
 * Modes (`wire_mem_cfg[1:0]`):
 *   2'b00 CAPTURE   : 16-pin 60 MHz RLE Logic Analyzer + circular pre/post-trig + hw_clear_go
 *   2'b01 REPLAY    : 60 MHz 2-word skid + active-word waveform / PRNG fuzz jamming onto uio[7:0]
 *   2'b10 STREAM_TX : 2 KB autonomous burst unpacker (u_sram_trace -> Core 0/1 TX_FIFO)
 *   2'b11 STREAM_RX : 2 KB autonomous burst packer (Core 0/1 RX_FIFO -> u_sram_trace)
 */
module pe_trace (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        ena,

    // Host SPI control & status registers (0x05..0x0B, 0x23)
    input  wire [15:0] wire_mem_cfg, // [1:0]=mode,[2]=core_sel,[3]=rpl_loop,[4]=fuzz,[15:8]=post_cnt
    input  wire        hw_clear_go_pulse,
    input  wire [7:0]  trace_ctrl,   // [0]=en,[1]=arm,[3]=wrap_en,[5:4]=trig_mode
    input  wire        trace_ctrl_wr_pulse,
    input  wire        trace_clr_pulse,
    input  wire [15:0] trace_trig_mask,
    input  wire [15:0] trace_trig_val,
    input  wire [8:0]  trace_rd_addr,
    input  wire        trace_rd_addr_wr_pulse,
    input  wire        trace_rd_pop,
    input  wire        trace_wr_en,
    input  wire [8:0]  trace_wr_addr,
    input  wire [31:0] trace_wr_data,
    input  wire [15:0] stream_len,   // [9:0]=word_count (0=512), [10]=odd_halfword_last

    // Status outputs to Host SPI & Crossbar
    output wire [8:0]  trace_wr_ptr,
    output wire        trace_full,
    output wire        trace_wrapped,
    output wire        trace_armed,
    output wire        trace_triggered,
    output wire        trace_hw_clear_busy,
    output wire [31:0] trace_rd_data,

    // Registered 16-bit external harness bus tap: {uo_out[7:2], ui_in_sync1[5:4], uio_in_sync1[7:0]}
    input  wire [15:0] trace_bus,

    // Core TRACE_TRIG / @TRACE signals
    input  wire        c0_trace_trig_valid,
    input  wire [1:0]  c0_trace_trig_cmd,
    input  wire        c0_trace_mark_pulse,
    input  wire        c1_trace_trig_valid,
    input  wire [1:0]  c1_trace_trig_cmd,
    input  wire        c1_trace_mark_pulse,

    // External temporal assertion freeze & PRNG hooks (T3.4c / T3.4d)
    input  wire        ext_freeze_la,
    input  wire [31:0] prng_val,

    // Crossbar REPLAY outputs onto uio[7:0]
    output wire        replay_active,
    output wire [7:0]  replay_uio_oe,
    output wire [7:0]  replay_uio_out,

    // Core TX/RX FIFO streaming ports
    output wire        stream_tx_req,
    output wire        stream_tx_core_sel,
    output wire [15:0] stream_tx_data,
    input  wire        c0_stream_tx_ack,
    input  wire        c1_stream_tx_ack,

    output wire        stream_rx_req,
    output wire        stream_rx_core_sel,
    input  wire        c0_stream_rx_ack,
    input  wire        c1_stream_rx_ack,
    input  wire [15:0] c0_rx_rdata,
    input  wire [15:0] c1_rx_rdata,

    // Registered boundary to 3rd foundry SRAM macro (u_sram_trace)
    input  wire [31:0] sram_dout,
    output logic [8:0] sram_addr_q,
    output logic       sram_men_q,
    output logic       sram_ren_q,
    output logic       sram_wen_q,
    output logic [31:0] sram_din_q
);

    localparam logic [1:0]
        MODE_CAPTURE   = 2'b00,
        MODE_REPLAY    = 2'b01,
        MODE_STREAM_TX = 2'b10,
        MODE_STREAM_RX = 2'b11;

    wire [1:0] mode            = wire_mem_cfg[1:0];
    wire       stream_core_sel = wire_mem_cfg[2];
    wire       replay_loop     = wire_mem_cfg[3];
    wire       replay_fuzz_en  = wire_mem_cfg[4];
    wire [7:0] post_trig_cnt   = wire_mem_cfg[15:8];

    wire       la_en           = trace_ctrl[0];
    wire       la_wrap_en      = trace_ctrl[3];
    wire [1:0] trig_mode       = trace_ctrl[5:4];

    wire [9:0] eff_len         = ((stream_len[9:0] == 10'd0) || stream_len[9]) ? 10'd512 : stream_len[9:0];
    wire       odd_last        = stream_len[10];

    // Persistent status registers
    logic [8:0]  wr_ptr_q;
    logic        la_full_q;
    logic        la_wrapped_q;
    logic        la_armed_q;
    logic        la_triggered_q;
    logic        hw_clear_busy_q;
    logic [9:0]  clear_cnt_q;
    logic [1:0]  prev_mode_q;

    // Host readback / write-followup pipe
    logic        trace_rd_pop_q;
    logic        host_prefetch_pending_q;
    logic        rd_dst_host_q;
    logic        rd_dst_host_s1_q;
    logic [31:0] trace_rd_buf_q;

    // CAPTURE registers
    logic [15:0] prev_bus_q;
    logic [13:0] delta_cnt_q;
    logic        seen_baseline_q;
    logic [7:0]  post_rem_q;

    // Shared 2-word prefetch skid FIFO for REPLAY & STREAM_TX
    logic [31:0] skid_buf_q [0:1];
    logic [1:0]  skid_occ_q;
    logic [9:0]  pref_addr_q;
    logic        pref_done_q;
    logic        rd_dst_skid_q;
    logic        rd_dst_skid_s1_q;

    // REPLAY state
    logic        replay_drv_en_q;
    logic [7:0]  replay_oe_q;
    logic [7:0]  replay_val_q;
    logic        rpl_active_q;
    logic [13:0] rpl_hold_cnt_q;
    logic [9:0]  rpl_idx_q;
    logic        rpl_last_done_q;

    // STREAM_TX state (dedicated active word register matching pe_fetch)
    logic [31:0] stx_word_q;
    logic        stx_valid_q;
    logic        stx_hi_half_q;
    logic [9:0]  stx_word_idx_q;

    // STREAM_RX state
    logic        srx_hi_half_q;
    logic [15:0] srx_lo_q;
    logic [9:0]  srx_word_idx_q;

    // Single-port SRAM mutex
    wire trace_busy = (la_en && !la_full_q) || hw_clear_busy_q;

    assign trace_wr_ptr        = wr_ptr_q;
    assign trace_full          = la_full_q;
    assign trace_wrapped       = la_wrapped_q;
    assign trace_armed         = la_armed_q;
    assign trace_triggered     = la_triggered_q;
    assign trace_hw_clear_busy = hw_clear_busy_q;
    assign trace_rd_data       = trace_busy ? 32'hDEAD_BEEF : trace_rd_buf_q;

    assign replay_active  = replay_drv_en_q && la_en && (mode == MODE_REPLAY) && !la_full_q && !hw_clear_busy_q;
    assign replay_uio_oe  = replay_oe_q;
    assign replay_uio_out = replay_val_q;

    // Active engine qualifiers (require mode stability across cycle)
    wire mode_stable  = (mode == prev_mode_q);
    wire cap_active   = la_en && !la_full_q && !hw_clear_busy_q && !trace_clr_pulse && mode_stable && (mode == MODE_CAPTURE);
    wire rpl_active   = la_en && !la_full_q && !hw_clear_busy_q && !trace_clr_pulse && mode_stable && (mode == MODE_REPLAY);
    wire stx_active   = la_en && !la_full_q && !hw_clear_busy_q && !trace_clr_pulse && mode_stable && (mode == MODE_STREAM_TX);
    wire srx_active   = la_en && !la_full_q && !hw_clear_busy_q && !trace_clr_pulse && mode_stable && (mode == MODE_STREAM_RX);

    // Core TRACE_TRIG / @TRACE decoding (gated strictly by cap_active)
    wire c0_mark_evt = cap_active && (c0_trace_mark_pulse || (c0_trace_trig_valid && (c0_trace_trig_cmd == 2'b00)));
    wire c1_mark_evt = cap_active && (c1_trace_mark_pulse || (c1_trace_trig_valid && (c1_trace_trig_cmd == 2'b00)));
    wire marker_any  = c0_mark_evt || c1_mark_evt;

    wire c0_arm_evt  = cap_active && c0_trace_trig_valid && (c0_trace_trig_cmd == 2'b01);
    wire c1_arm_evt  = cap_active && c1_trace_trig_valid && (c1_trace_trig_cmd == 2'b01);
    wire c0_trig_evt = cap_active && c0_trace_trig_valid && (c0_trace_trig_cmd == 2'b10);
    wire c1_trig_evt = cap_active && c1_trace_trig_valid && (c1_trace_trig_cmd == 2'b10);
    wire c0_stop_evt = cap_active && c0_trace_trig_valid && (c0_trace_trig_cmd == 2'b11);
    wire c1_stop_evt = cap_active && c1_trace_trig_valid && (c1_trace_trig_cmd == 2'b11);

    wire stop_cmd    = c0_stop_evt || (c1_stop_evt && !c0_trace_trig_valid);
    wire arm_cmd     = c0_arm_evt  || (c1_arm_evt  && !c0_trace_trig_valid);
    wire force_trig  = c0_trig_evt || (c1_trig_evt && !c0_trace_trig_valid);

    wire pat_match   = (trace_trig_mask != 16'd0) && ((trace_bus & trace_trig_mask) == (trace_trig_val & trace_trig_mask));

    logic trig_src_match;
    always_comb begin
        case (trig_mode)
            2'b00:   trig_src_match = (!la_wrap_en) || (la_armed_q && pat_match) || marker_any || force_trig || ext_freeze_la;
            2'b01:   trig_src_match = (la_armed_q && pat_match) || force_trig || ext_freeze_la;
            2'b10:   trig_src_match = marker_any || force_trig || ext_freeze_la;
            default: trig_src_match = (la_armed_q && pat_match) || marker_any || force_trig || ext_freeze_la;
        endcase
    end
    wire trig_fires = cap_active && !stop_cmd && !la_triggered_q && trig_src_match;

    // STREAM_TX handshake (pure FF-sourced request and data from stx_word_q)
    assign stream_tx_req      = stx_active && stx_valid_q;
    assign stream_tx_core_sel = stream_core_sel;
    assign stream_tx_data     = stx_hi_half_q ? stx_word_q[31:16] : stx_word_q[15:0];
    wire   stream_tx_ack      = stream_core_sel ? c1_stream_tx_ack : c0_stream_tx_ack;

    wire   stx_is_last_word   = stx_valid_q && ((stx_word_idx_q + 10'd1) == eff_len);
    wire   stx_last_half      = stx_hi_half_q || (stx_is_last_word && odd_last);
    wire   stx_need_load      = stx_active && (!stx_valid_q || (stream_tx_ack && stx_last_half && !stx_is_last_word));
    wire   stx_finishing      = stx_active && stx_valid_q && stream_tx_ack && stx_last_half && stx_is_last_word;

    // REPLAY pop and completion
    wire   rpl_need_next      = rpl_active && (!rpl_active_q || ((rpl_hold_cnt_q == 14'd0) && !rpl_last_done_q));
    wire   rpl_finishing      = rpl_active && rpl_active_q && (rpl_hold_cnt_q == 14'd0) && rpl_last_done_q;

    // Unified prefetch/skid stream handshakes (active word + 2-word skid FIFO matching pe_fetch)
    wire   eng_pref_active    = rpl_active || stx_active;
    wire   eng_want_consume   = (mode == MODE_REPLAY) ? rpl_need_next : stx_need_load;
    wire   stream_has_data    = (skid_occ_q != 2'd0) || (rd_dst_skid_s1_q && eng_pref_active);
    wire   will_consume_stream = eng_want_consume && stream_has_data;
    wire [31:0] consumed_word = (skid_occ_q != 2'd0) ? skid_buf_q[0] : sram_dout;

    wire   skid_pop           = will_consume_stream && (skid_occ_q != 2'd0);
    wire   skid_push          = rd_dst_skid_s1_q && eng_pref_active && !(will_consume_stream && (skid_occ_q == 2'd0));
    wire   eng_finishing      = (mode == MODE_REPLAY) ? rpl_finishing : stx_finishing;
    wire [2:0] inflight_cnt   = {1'b0, skid_occ_q} + {2'b00, rd_dst_skid_q} + {2'b00, rd_dst_skid_s1_q} - {2'b00, will_consume_stream};
    wire   eng_can_launch     = eng_pref_active && !pref_done_q && !eng_finishing && (inflight_cnt < 3'd2);

    // PRNG perturbation function for REPLAY fuzzing (prng_val wired to pe_prng in T3.4d)
    wire [13:0] rpl_raw_delta = consumed_word[29:16];
    wire [7:0]  rpl_raw_oe    = consumed_word[15:8];
    wire [7:0]  rpl_raw_val   = consumed_word[7:0];

    wire [7:0]  rpl_fuzz_val  = (replay_fuzz_en && (prng_val[7:4] == 4'hF))
                                ? (rpl_raw_val ^ (8'h01 << prng_val[2:0]))
                                : rpl_raw_val;
    wire [13:0] rpl_fuzz_delta = !replay_fuzz_en ? rpl_raw_delta :
                                 ((prng_val[11:9] == 3'b100) && (rpl_raw_delta > 14'd0))    ? (rpl_raw_delta - 14'd1) :
                                 ((prng_val[11:9] == 3'b101) && (rpl_raw_delta < 14'h3FFF)) ? (rpl_raw_delta + 14'd1) :
                                 rpl_raw_delta;

    // STREAM_RX handshake
    assign stream_rx_req      = srx_active;
    assign stream_rx_core_sel = stream_core_sel;
    wire        stream_rx_ack = stream_core_sel ? c1_stream_rx_ack : c0_stream_rx_ack;
    wire [15:0] srx_rdata     = stream_core_sel ? c1_rx_rdata      : c0_rx_rdata;

    wire _unused_trace = &{
        wire_mem_cfg[7:5],
        trace_ctrl[7:6], trace_ctrl[2],
        stream_len[15:11],
        prng_val[31:12], prng_val[8], prng_val[3],
        consumed_word[31:30]
    };

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            wr_ptr_q                <= 9'd0;
            la_full_q               <= 1'b0;
            la_wrapped_q            <= 1'b0;
            la_armed_q              <= 1'b0;
            la_triggered_q          <= 1'b0;
            hw_clear_busy_q         <= 1'b0;
            clear_cnt_q             <= 10'd0;
            prev_mode_q             <= 2'd0;

            trace_rd_pop_q          <= 1'b0;
            host_prefetch_pending_q <= 1'b0;
            rd_dst_host_q           <= 1'b0;
            rd_dst_host_s1_q        <= 1'b0;
            trace_rd_buf_q          <= 32'd0;

            prev_bus_q              <= 16'd0;
            delta_cnt_q             <= 14'd0;
            seen_baseline_q         <= 1'b0;
            post_rem_q              <= 8'd0;

            skid_buf_q[0]           <= 32'd0;
            skid_buf_q[1]           <= 32'd0;
            skid_occ_q              <= 2'd0;
            pref_addr_q             <= 10'd0;
            pref_done_q             <= 1'b0;
            rd_dst_skid_q           <= 1'b0;
            rd_dst_skid_s1_q        <= 1'b0;

            replay_drv_en_q         <= 1'b0;
            replay_oe_q             <= 8'd0;
            replay_val_q            <= 8'd0;
            rpl_active_q            <= 1'b0;
            rpl_hold_cnt_q          <= 14'd0;
            rpl_idx_q               <= 10'd0;
            rpl_last_done_q         <= 1'b0;

            stx_word_q              <= 32'd0;
            stx_valid_q             <= 1'b0;
            stx_hi_half_q           <= 1'b0;
            stx_word_idx_q          <= 10'd0;

            srx_hi_half_q           <= 1'b0;
            srx_lo_q                <= 16'd0;
            srx_word_idx_q          <= 10'd0;

            sram_addr_q             <= 9'd0;
            sram_men_q              <= 1'b0;
            sram_ren_q              <= 1'b0;
            sram_wen_q              <= 1'b0;
            sram_din_q              <= 32'd0;
        end else if (ena) begin
            prev_mode_q      <= mode;
            trace_rd_pop_q   <= trace_rd_pop;
            rd_dst_host_s1_q <= rd_dst_host_q;
            rd_dst_skid_s1_q <= rd_dst_skid_q;

            // Default single-cycle SRAM command outputs idle
            sram_men_q    <= 1'b0;
            sram_ren_q    <= 1'b0;
            sram_wen_q    <= 1'b0;
            rd_dst_host_q <= 1'b0;
            rd_dst_skid_q <= 1'b0;

            if (rd_dst_host_s1_q) begin
                trace_rd_buf_q <= sram_dout;
            end

            if (trace_ctrl_wr_pulse && trace_ctrl[1] && !trace_clr_pulse && !la_full_q && !la_triggered_q) begin
                la_armed_q <= 1'b1;
            end

            if (trace_clr_pulse) begin
                wr_ptr_q         <= 9'd0;
                la_full_q        <= 1'b0;
                la_wrapped_q     <= 1'b0;
                la_armed_q       <= 1'b0;
                la_triggered_q   <= 1'b0;
                delta_cnt_q      <= 14'd0;
                seen_baseline_q  <= 1'b0;
                post_rem_q       <= 8'd0;
                skid_occ_q       <= 2'd0;
                pref_addr_q      <= 10'd0;
                pref_done_q      <= 1'b0;
                rd_dst_skid_s1_q <= 1'b0;
                replay_drv_en_q  <= 1'b0;
                replay_oe_q      <= 8'd0;
                replay_val_q     <= 8'd0;
                rpl_active_q     <= 1'b0;
                rpl_hold_cnt_q   <= 14'd0;
                rpl_idx_q        <= 10'd0;
                rpl_last_done_q  <= 1'b0;
                stx_valid_q      <= 1'b0;
                stx_hi_half_q    <= 1'b0;
                stx_word_idx_q   <= 10'd0;
                srx_hi_half_q    <= 1'b0;
                srx_word_idx_q   <= 10'd0;
            end

            // ---------------------------------------------------------------
            // 1. Hardware 512-Word Auto-Clear (`hw_clear_go`)
            // ---------------------------------------------------------------
            if (hw_clear_busy_q) begin
                if (clear_cnt_q < 10'd512) begin
                    sram_men_q  <= 1'b1;
                    sram_wen_q  <= 1'b1;
                    sram_addr_q <= clear_cnt_q[8:0];
                    sram_din_q  <= 32'd0;
                    clear_cnt_q <= clear_cnt_q + 10'd1;
                end else begin
                    hw_clear_busy_q <= 1'b0;
                end
            end else if (hw_clear_go_pulse && !trace_busy) begin
                hw_clear_busy_q         <= 1'b1;
                clear_cnt_q             <= 10'd0;
                wr_ptr_q                <= 9'd0;
                la_full_q               <= 1'b0;
                la_wrapped_q            <= 1'b0;
                la_armed_q              <= 1'b0;
                la_triggered_q          <= 1'b0;
                trace_rd_buf_q          <= 32'd0;
                host_prefetch_pending_q <= 1'b0;
                rd_dst_host_s1_q        <= 1'b0;
                delta_cnt_q             <= 14'd0;
                seen_baseline_q         <= 1'b0;
                post_rem_q              <= 8'd0;
                skid_occ_q              <= 2'd0;
                pref_addr_q             <= 10'd0;
                pref_done_q             <= 1'b0;
                rd_dst_skid_s1_q        <= 1'b0;
                replay_drv_en_q         <= 1'b0;
                rpl_active_q            <= 1'b0;
                rpl_hold_cnt_q          <= 14'd0;
                rpl_idx_q               <= 10'd0;
                rpl_last_done_q         <= 1'b0;
                stx_valid_q             <= 1'b0;
                stx_hi_half_q           <= 1'b0;
                stx_word_idx_q          <= 10'd0;
                srx_hi_half_q           <= 1'b0;
                srx_word_idx_q          <= 10'd0;
            end else begin
                if (!rpl_active) begin
                    replay_drv_en_q <= 1'b0;
                    rpl_active_q    <= 1'b0;
                    rpl_hold_cnt_q  <= 14'd0;
                    rpl_idx_q       <= 10'd0;
                    rpl_last_done_q <= 1'b0;
                end
                if (!stx_active) begin
                    stx_valid_q    <= 1'b0;
                    stx_hi_half_q  <= 1'b0;
                    stx_word_idx_q <= 10'd0;
                end
                if (!eng_pref_active) begin
                    skid_occ_q       <= 2'd0;
                    pref_addr_q      <= 10'd0;
                    pref_done_q      <= 1'b0;
                    rd_dst_skid_s1_q <= 1'b0;
                end
                if (!srx_active) begin
                    srx_hi_half_q  <= 1'b0;
                    srx_word_idx_q <= 10'd0;
                end
                if (!cap_active) begin
                    seen_baseline_q <= 1'b0;
                    delta_cnt_q     <= 14'd0;
                end

                // -----------------------------------------------------------
                // 2. Host Read/Write Path (only when !trace_busy)
                // -----------------------------------------------------------
                if (!trace_busy) begin
                    if (trace_wr_en) begin
                        sram_men_q              <= 1'b1;
                        sram_wen_q              <= 1'b1;
                        sram_addr_q             <= trace_wr_addr;
                        sram_din_q              <= trace_wr_data;
                        host_prefetch_pending_q <= 1'b1;
                    end else if (trace_rd_addr_wr_pulse || trace_rd_pop_q || host_prefetch_pending_q) begin
                        sram_men_q              <= 1'b1;
                        sram_ren_q              <= 1'b1;
                        sram_addr_q             <= trace_rd_addr;
                        rd_dst_host_q           <= 1'b1;
                        host_prefetch_pending_q <= 1'b0;
                    end
                end

                // -----------------------------------------------------------
                // 3. Mode 00: CAPTURE (60 MHz RLE LA)
                // -----------------------------------------------------------
                if (cap_active) begin
                    if (stop_cmd) begin
                        la_full_q  <= 1'b1;
                        la_armed_q <= 1'b0;
                    end else begin
                        if (arm_cmd && !la_triggered_q) begin
                            la_armed_q <= 1'b1;
                        end

                        if (la_triggered_q || la_wrap_en || trig_fires) begin
                            logic       pin_chg;
                            logic       cap_event;
                            logic [1:0] cap_src;

                            pin_chg   = (!seen_baseline_q) || (trace_bus != prev_bus_q);
                            cap_event = trig_fires || marker_any || pin_chg || (delta_cnt_q == 14'h3FFF);

                            if (c0_mark_evt) begin
                                cap_src = 2'b01;
                            end else if (c1_mark_evt) begin
                                cap_src = 2'b10;
                            end else if (trig_fires || pin_chg) begin
                                cap_src = 2'b00;
                            end else begin
                                cap_src = 2'b11;
                            end

                            if (cap_event) begin
                                sram_men_q      <= 1'b1;
                                sram_wen_q      <= 1'b1;
                                sram_addr_q     <= wr_ptr_q;
                                sram_din_q      <= {cap_src, delta_cnt_q, trace_bus};
                                wr_ptr_q        <= wr_ptr_q + 9'd1;
                                if (wr_ptr_q == 9'd511) begin
                                    la_wrapped_q <= 1'b1;
                                end
                                prev_bus_q      <= trace_bus;
                                delta_cnt_q     <= 14'd0;
                                seen_baseline_q <= 1'b1;

                                if (trig_fires) begin
                                    la_triggered_q <= 1'b1;
                                    la_armed_q     <= 1'b0;
                                    if (la_wrap_en) begin
                                        if (post_trig_cnt == 8'd0) begin
                                            la_full_q <= 1'b1;
                                        end else begin
                                            post_rem_q <= post_trig_cnt;
                                        end
                                    end else if (wr_ptr_q == 9'd511) begin
                                        la_full_q <= 1'b1;
                                    end
                                end else if (la_wrap_en && la_triggered_q) begin
                                    post_rem_q <= post_rem_q - 8'd1;
                                    if (post_rem_q == 8'd1) begin
                                        la_full_q <= 1'b1;
                                    end
                                end else if (!la_wrap_en && (wr_ptr_q == 9'd511)) begin
                                    la_full_q  <= 1'b1;
                                    la_armed_q <= 1'b0;
                                end
                            end else begin
                                delta_cnt_q <= delta_cnt_q + 14'd1;
                            end
                        end else begin
                            prev_bus_q  <= trace_bus;
                            delta_cnt_q <= 14'd0;
                        end
                    end
                end

                // -----------------------------------------------------------
                // 4. Shared 2-Word Prefetch Skid Engine (REPLAY / STREAM_TX)
                // -----------------------------------------------------------
                if (eng_pref_active) begin
                    case ({skid_push, skid_pop})
                        2'b10: begin
                            skid_buf_q[skid_occ_q[0]] <= sram_dout;
                            skid_occ_q                <= skid_occ_q + 2'd1;
                        end
                        2'b01: begin
                            skid_buf_q[0] <= skid_buf_q[1];
                            skid_occ_q    <= skid_occ_q - 2'd1;
                        end
                        2'b11: begin
                            if (skid_occ_q == 2'd1) begin
                                skid_buf_q[0] <= sram_dout;
                            end else begin
                                skid_buf_q[0] <= skid_buf_q[1];
                                skid_buf_q[1] <= sram_dout;
                            end
                        end
                        default: ;
                    endcase

                    if (eng_can_launch) begin
                        sram_men_q    <= 1'b1;
                        sram_ren_q    <= 1'b1;
                        sram_addr_q   <= pref_addr_q[8:0];
                        rd_dst_skid_q <= 1'b1;
                        if ((pref_addr_q + 10'd1) >= eff_len) begin
                            if ((mode == MODE_REPLAY) && replay_loop) begin
                                pref_addr_q <= 10'd0;
                            end else begin
                                pref_done_q <= 1'b1;
                            end
                        end else begin
                            pref_addr_q <= pref_addr_q + 10'd1;
                        end
                    end
                end

                // -----------------------------------------------------------
                // 5. Mode 01: REPLAY Playback Logic
                // -----------------------------------------------------------
                if (rpl_active) begin
                    if (rpl_finishing) begin
                        la_full_q       <= 1'b1;
                        replay_drv_en_q <= 1'b0;
                        rpl_active_q    <= 1'b0;
                    end else if (will_consume_stream) begin
                        replay_drv_en_q <= 1'b1;
                        replay_oe_q     <= rpl_raw_oe;
                        replay_val_q    <= rpl_fuzz_val;
                        rpl_hold_cnt_q  <= rpl_fuzz_delta;
                        rpl_active_q    <= 1'b1;

                        wr_ptr_q <= wr_ptr_q + 9'd1;
                        if (wr_ptr_q == 9'd511) begin
                            la_wrapped_q <= 1'b1;
                        end

                        if ((rpl_idx_q + 10'd1) >= eff_len) begin
                            if (replay_loop) begin
                                rpl_idx_q    <= 10'd0;
                                la_wrapped_q <= 1'b1;
                            end else begin
                                rpl_last_done_q <= 1'b1;
                            end
                        end else begin
                            rpl_idx_q <= rpl_idx_q + 10'd1;
                        end
                    end else if (rpl_active_q && (rpl_hold_cnt_q != 14'd0)) begin
                        rpl_hold_cnt_q <= rpl_hold_cnt_q - 14'd1;
                    end
                end

                // -----------------------------------------------------------
                // 6. Mode 10: STREAM_TX Burst Unpacker
                // -----------------------------------------------------------
                if (stx_active) begin
                    if (stx_valid_q && stream_tx_ack) begin
                        if (!stx_last_half) begin
                            stx_hi_half_q <= 1'b1;
                        end else begin
                            stx_hi_half_q  <= 1'b0;
                            stx_word_idx_q <= stx_word_idx_q + 10'd1;
                            wr_ptr_q       <= wr_ptr_q + 9'd1;
                            if (wr_ptr_q == 9'd511) begin
                                la_wrapped_q <= 1'b1;
                            end
                            if (stx_is_last_word) begin
                                stx_valid_q <= 1'b0;
                                la_full_q   <= 1'b1;
                            end else if (will_consume_stream) begin
                                stx_word_q  <= consumed_word;
                                stx_valid_q <= 1'b1;
                            end else begin
                                stx_valid_q <= 1'b0;
                            end
                        end
                    end else if (!stx_valid_q && will_consume_stream) begin
                        stx_word_q    <= consumed_word;
                        stx_valid_q   <= 1'b1;
                        stx_hi_half_q <= 1'b0;
                    end
                end

                // -----------------------------------------------------------
                // 7. Mode 11: STREAM_RX Burst Packer
                // -----------------------------------------------------------
                if (srx_active && stream_rx_ack) begin
                    logic srx_last_word;
                    srx_last_word = ((srx_word_idx_q + 10'd1) == eff_len);
                    if (!srx_hi_half_q) begin
                        if (srx_last_word && odd_last) begin
                            sram_men_q     <= 1'b1;
                            sram_wen_q     <= 1'b1;
                            sram_addr_q    <= srx_word_idx_q[8:0];
                            sram_din_q     <= {16'd0, srx_rdata};
                            srx_word_idx_q <= srx_word_idx_q + 10'd1;
                            wr_ptr_q       <= wr_ptr_q + 9'd1;
                            if (wr_ptr_q == 9'd511) begin
                                la_wrapped_q <= 1'b1;
                            end
                            la_full_q <= 1'b1;
                        end else begin
                            srx_lo_q      <= srx_rdata;
                            srx_hi_half_q <= 1'b1;
                        end
                    end else begin
                        sram_men_q     <= 1'b1;
                        sram_wen_q     <= 1'b1;
                        sram_addr_q    <= srx_word_idx_q[8:0];
                        sram_din_q     <= {srx_rdata, srx_lo_q};
                        srx_hi_half_q  <= 1'b0;
                        srx_word_idx_q <= srx_word_idx_q + 10'd1;
                        wr_ptr_q       <= wr_ptr_q + 9'd1;
                        if (wr_ptr_q == 9'd511) begin
                            la_wrapped_q <= 1'b1;
                        end
                        if (srx_last_word) begin
                            la_full_q <= 1'b1;
                        end
                    end
                end
            end
        end
    end

`ifdef FORMAL
    reg past_valid_trace;
    initial past_valid_trace = 1'b0;
    always @(posedge clk) begin
        if (!past_valid_trace) begin
            assume (!rst_n);
        end
        past_valid_trace <= 1'b1;

        if (past_valid_trace) begin
            assert (skid_occ_q <= 2'd2);
            assert (({1'b0, skid_occ_q} + {2'b00, rd_dst_skid_q} + {2'b00, rd_dst_skid_s1_q}) <= 3'd2);
            assert (!(sram_ren_q && sram_wen_q));
            assert (!sram_ren_q || sram_men_q);
            assert (!sram_wen_q || sram_men_q);
            if (trace_busy) begin
                assert (trace_rd_data == 32'hDEAD_BEEF);
            end

            cover (cap_active && (wr_ptr_q >= 9'd2));
            cover (rpl_active && (skid_occ_q == 2'd2));
            cover (stx_active && (stx_word_idx_q >= 10'd1));
            cover ((mode == MODE_STREAM_RX) && la_full_q);
            cover (hw_clear_busy_q && (clear_cnt_q >= 10'd4));
        end
    end
`endif

endmodule

`default_nettype wire
