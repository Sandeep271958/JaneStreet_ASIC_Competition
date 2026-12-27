`default_nettype none

/**
 * Formal SVA Invariants for the Dual-Core U-PLSE Protocol Emulator ASIC.
 *
 * Proved via SymbiYosys (`smtbmc bitwuzla`, see `formal/pe_formal.sby`):
 *   1. FIFO Non-Overflow / Non-Underflow (`pe_fifo_formal`)
 *   2. U-PLSE Bit-Stuffing Bound & Zero-Drop Hold (`pe_plse_formal`)
 *   3. Micro-Engine PC Bound & Synchronous Reset Integrity (`pe_core_formal`)
 *   4. Execution Deadlock Freedom & Host IRQ Recovery (`pe_core_formal` / `pe_top_formal`)
 *   5. Open-Drain / Pad-Bypass Safety Invariants (`pe_crossbar_formal`)
 */

`ifdef FORMAL

module pe_fifo_formal #(
    parameter DEPTH  = 4,
    parameter ADDR_W = 2
) (
    input wire              clk,
    input wire              rst_n,
    input wire              sw_rst,
    input wire              wr_en,
    input wire              rd_en,
    input wire              full,
    input wire              empty,
    input wire              almost_full,
    input wire [2:0]        count,
    input wire [ADDR_W-1:0] wr_ptr,
    input wire [ADDR_W-1:0] rd_ptr
);
    reg past_valid;
    initial past_valid = 1'b0;

    always @(posedge clk) begin
        if (!past_valid) begin
            assume (!rst_n);
        end
        past_valid <= 1'b1;

        if (!rst_n) begin
            assert (count == 3'd0);
            assert (wr_ptr == {ADDR_W{1'b0}});
            assert (rd_ptr == {ADDR_W{1'b0}});
        end else if (past_valid) begin
            // Invariant 1a: Occupancy count strictly within [0, DEPTH]
            assert (count <= DEPTH[2:0]);
            assert (empty == (count == 3'd0));
            assert (full == (count == DEPTH[2:0]));
            assert (almost_full == (count >= (DEPTH[2:0] - 3'd1)));

            // Invariant 1b: Synchronous hardware or software reset zeroes pointers & count
            if ($past(!rst_n || sw_rst)) begin
                assert (count == 3'd0);
                assert (wr_ptr == {ADDR_W{1'b0}});
                assert (rd_ptr == {ADDR_W{1'b0}});
            end else begin
                // Invariant 1c: Write to full FIFO without simultaneous read cannot overflow
                if ($past(full && wr_en && !rd_en)) begin
                    assert (count == DEPTH[2:0]);
                    assert (wr_ptr == $past(wr_ptr));
                end
                // Invariant 1d: Read from empty FIFO without simultaneous write cannot underflow
                if ($past(empty && rd_en && !wr_en)) begin
                    assert (count == 3'd0);
                    assert (rd_ptr == $past(rd_ptr));
                end
            end
        end

        cover (full);
        cover (empty && past_valid);
    end
endmodule

module pe_plse_formal (
    input wire        clk,
    input wire        rst_n,
    input wire        ena,
    input wire        core_en,
    input wire        sw_rst,
    input wire [15:0] cfg_plse_cfg,
    input wire        plse_cfg_wr_pulse,
    input wire [15:0] cfg_bit_clks,
    input wire        cfg_rx_destuff_en,
    input wire [7:0]  cfg_filt_ctrl,
    input wire [15:0] cfg_pat_match,
    input wire [7:0]  pin_in_filt_low,
    input wire        pat_status_out,
    input wire        active_tx,
    input wire [15:0] bit_phase_cnt,
    input wire        stuffed_pending,
    input wire        stuff_hold_active,
    input wire [2:0]  stuff_cnt,
    input wire        rx_line_err_q,
    input wire [2:0]  rx_stuff_cnt,
    input wire        rx_expect_stuff,
    input wire        rx_stuff_err_q,
    input wire        rx_valid_out,
    input wire        crc_mismatch_q,
    input wire        cdr_resync_pulse_out,
    input wire        fault_armed_q,
    input wire        fault_flip_pending_q,
    input wire        skip_stuff_pending_q,
    input wire        plse_hold
);
    wire [2:0] stuff_n   = cfg_plse_cfg[3:1];
    wire       stuff_pol = cfg_plse_cfg[4];
    wire       _unused_f_plse = &{cfg_plse_cfg[15:5], cfg_plse_cfg[0], cfg_filt_ctrl[7:4], cfg_filt_ctrl[2:0]};

    wire [15:0] eff_bit_clks   = (cfg_bit_clks == 16'd0) ? 16'd1 : cfg_bit_clks;
    wire [15:0] bit_end_thresh = eff_bit_clks - 16'd1;
    wire        bit_at_end     = active_tx && (bit_phase_cnt >= bit_end_thresh);

    reg past_valid;
    initial past_valid = 1'b0;

    always @(posedge clk) begin
        if (!past_valid) begin
            assume (!rst_n);
        end
        past_valid <= 1'b1;

`ifdef UNIT_PLSE_FORMAL
        // In unit-level pe_plse proof, model the pe_host_spi register-freeze and write-pulse contract:
        //   1. When !ena (outside reset), pe_host_spi freezes cfg_plse_cfg and plse_cfg_wr_pulse.
        //   2. cfg_plse_cfg only changes on a cycle where plse_cfg_wr_pulse is asserted.
        if (past_valid && !$past(!rst_n || sw_rst)) begin
            if (!$past(ena)) begin
                assume (cfg_plse_cfg == $past(cfg_plse_cfg));
                assume (plse_cfg_wr_pulse == $past(plse_cfg_wr_pulse));
            end else if (!plse_cfg_wr_pulse) begin
                assume (cfg_plse_cfg == $past(cfg_plse_cfg));
            end
        end
`endif

        // Always enforce generic PLSE_PAT_MATCH contract (zero hardcoded uio[2:3] shortcut)
        if (!cfg_filt_ctrl[3] || (cfg_pat_match[7:0] == 8'h00)) begin
            assert (!pat_status_out);
        end else begin
            assert (pat_status_out ==
                    ((pin_in_filt_low & cfg_pat_match[7:0]) == (cfg_pat_match[15:8] & cfg_pat_match[7:0])));
        end

        if (!rst_n) begin
            assert (stuff_cnt == 3'd0);
            assert (!stuffed_pending);
            assert (!stuff_hold_active);
            assert (!rx_line_err_q);
            assert (rx_stuff_cnt == 3'd0);
            assert (!rx_expect_stuff);
            assert (!rx_stuff_err_q);
            assert (!crc_mismatch_q);
            assert (!fault_armed_q);
            assert (!fault_flip_pending_q);
            assert (!skip_stuff_pending_q);
        end else if (past_valid) begin
            // Invariant 2a: Synchronous reset clears bit-stuff/destuff state, RX errs, faults, and hold
            if ($past(!rst_n)) begin
                assert (!fault_armed_q);
            end
            if ($past(!rst_n || sw_rst)) begin
                assert (stuff_cnt == 3'd0);
                assert (!stuffed_pending);
                assert (!stuff_hold_active);
                assert (!rx_line_err_q);
                assert (rx_stuff_cnt == 3'd0);
                assert (!rx_expect_stuff);
                assert (!rx_stuff_err_q);
                assert (!crc_mismatch_q);
                assert (!fault_flip_pending_q);
                assert (!skip_stuff_pending_q);
            end else if (!plse_cfg_wr_pulse) begin
                // Invariant 2b: Bit-stuffer & destuffer never allow more than N consecutive raw bits
                if (stuff_n != 3'd0) begin
                    assert (stuff_cnt <= stuff_n);
                    assert (rx_stuff_cnt <= stuff_n);
                end
                if (stuff_n > 3'd1 || (stuff_n == 3'd1 && !stuff_pol)) begin
                    assert (stuff_cnt < stuff_n);
                    assert (rx_stuff_cnt < stuff_n);
                end
            end

            // Destuffer always suppresses RX bit delivery on expected stuff bit positions
            if (cfg_rx_destuff_en && (stuff_n != 3'd0) && rx_expect_stuff) begin
                assert (!rx_valid_out);
            end

            // Invariant 2c: Autonomous hold stalls core cleanly whenever stuffed bit is in flight
            if (ena && core_en && ((bit_at_end && stuffed_pending) || (stuff_hold_active && !(bit_at_end && !stuffed_pending)))) begin
                assert (plse_hold);
            end
            if (!active_tx && !stuff_hold_active) begin
                assert (!plse_hold);
            end
        end

        cover (plse_hold);
        cover (stuffed_pending);
        cover (rx_expect_stuff);
        cover (rx_stuff_err_q);
        cover (crc_mismatch_q);
        cover (cdr_resync_pulse_out);
        cover (pat_status_out);
        cover (fault_flip_pending_q);
        cover (skip_stuff_pending_q);
    end
endmodule

module pe_core_formal (
    input wire       clk,
    input wire       rst_n,
    input wire       ena,
    input wire       core_en,
    input wire       sw_rst,
    input wire [8:0] pc_out,
    input wire [4:0] delay_cnt,
    input wire       exec_pending,
    input wire       stalled_out,
    input wire       brkpt_hit_out,
    input wire       sram_parity_err_out,
    input wire       rx_ovf_out,
    input wire       plse_hold,
    input wire       core_clk_en,
    input wire       next_stalled
);
    reg past_valid;
    initial past_valid = 1'b0;

    always @(posedge clk) begin
        if (!past_valid) begin
            assume (!rst_n);
        end
        past_valid <= 1'b1;

        if (!rst_n) begin
            assert (pc_out == 9'd0);
            assert (delay_cnt == 5'd0);
            assert (!exec_pending);
            assert (!stalled_out);
            assert (!brkpt_hit_out);
            assert (!sram_parity_err_out);
            assert (!rx_ovf_out);
        end else if (past_valid) begin
            // Invariant 3a: Synchronous reset clears PC, delay, exec, stall, and error flags
            if ($past(!rst_n || sw_rst)) begin
                assert (pc_out == 9'd0);
                assert (delay_cnt == 5'd0);
                assert (!exec_pending);
                assert (!stalled_out);
                assert (!brkpt_hit_out);
                assert (!sram_parity_err_out);
                assert (!rx_ovf_out);
            end else if ($past(!ena)) begin
                // Invariant 3b: Chip deselection (ena == 0) freezes all architectural state
                assert (pc_out == $past(pc_out));
                assert (delay_cnt == $past(delay_cnt));
                assert (exec_pending == $past(exec_pending));
                assert (stalled_out == $past(stalled_out));
                assert (sram_parity_err_out == $past(sram_parity_err_out));
                assert (rx_ovf_out == $past(rx_ovf_out));
            end

            // Invariant 4: Non-blocking instructions clear stall within 1 active core cycle
            if ($past(rst_n && !sw_rst && ena && core_en && core_clk_en && !plse_hold && (delay_cnt == 5'd0) && !next_stalled)) begin
                assert (!stalled_out);
            end
        end

        cover (core_en && stalled_out);
        cover (core_en && exec_pending);
        cover (core_en && brkpt_hit_out);
        cover (core_en && sram_parity_err_out);
        cover (core_en && (pc_out != 9'd0));
    end
endmodule

module pe_crossbar_formal (
    input wire       clk,
    input wire       rst_n,
    input wire       ena,
    input wire [7:0] xbar_ctrl,
    input wire [7:0] xbar_od_mask,
    input wire       assert_hiz_active,
    input wire       uo_mask_overlap,
    input wire       drive_fight_err,
    input wire [7:0] uo_out,
    input wire [7:0] uio_out,
    input wire [7:0] uio_oe
);
    reg past_valid;
    initial past_valid = 1'b0;

    always @(posedge clk) begin
        if (!past_valid) begin
            assume (!rst_n);
        end
        past_valid <= 1'b1;

        if (!rst_n) begin
            assert (uo_out[7:1] == 7'd0);
            assert (uio_out == 8'h00);
            assert (uio_oe == 8'h00);
            assert (!drive_fight_err);
        end else if (past_valid) begin
            if ($past(!rst_n)) begin
                assert (uo_out[7:1] == 7'd0);
                assert (uio_out == 8'h00);
                assert (uio_oe == 8'h00);
                assert (!drive_fight_err);
            end else if ($past(ena)) begin
                // Invariant 5a: Generic open-drain mask never actively drives masked uio pins high
                if ($past(!xbar_ctrl[3])) begin
                    assert ((uio_out & $past(xbar_od_mask)) == 8'h00);
                end
                // Invariant 5b: BYPASS_PADS suppresses external bidirectional & AUX drivers
                if ($past(xbar_ctrl[3])) begin
                    assert (uio_oe == 8'h00);
                    assert (uo_out[7:2] == 6'd0);
                end
                // Invariant 5c: Registered reflex hiz_on_hit releases uio_oe cleanly
                if ($past(assert_hiz_active)) begin
                    assert (uio_oe == 8'h00);
                end
                // Invariant 5d: All-open-drain mask never asserts uio dual-core contention when uo_out masks don't overlap
                if ($past((xbar_od_mask == 8'hFF) && !uo_mask_overlap)) begin
                    assert (!drive_fight_err);
                end
            end
        end

        cover ((xbar_od_mask != 8'h00) && ((~uio_oe & xbar_od_mask) != 8'h00));
        cover (xbar_ctrl[0] || xbar_ctrl[1]);
        cover (assert_hiz_active && (uio_oe == 8'h00));
        cover (drive_fight_err);
    end

    wire _unused_f_xbar = &{xbar_ctrl[7:4], xbar_ctrl[2], uo_out[0]};
endmodule

module pe_top_formal (
    input wire       clk,
    /* verilator lint_off SYNCASYNCNET */
    input wire       rst_n,
    /* verilator lint_on SYNCASYNCNET */
    input wire       rst_sync_n,
    input wire       ena,
    input wire [7:0] irq_flags,
    input wire [7:0] c0_irq_set,
    input wire [7:0] c1_irq_set,
    input wire [7:0] irq_host_clr_mask
);
    reg past_valid;
    initial past_valid = 1'b0;

    always @(posedge clk) begin
        if (!past_valid) begin
            assume (!rst_n);
        end
        past_valid <= 1'b1;

        // Async-assert reset synchronizer must hold rst_sync_n low whenever !rst_n
        if (!rst_n) begin
            assert (!rst_sync_n);
        end

        if (!rst_sync_n) begin
            assert (irq_flags == 8'h00);
        end else if (past_valid) begin
            // Synchronized hardware reset clears all shared inter-core IRQ flags
            if ($past(!rst_sync_n)) begin
                assert (irq_flags == 8'h00);
            end else if ($past(!ena)) begin
                // Deselecting chip (ena==0) freezes IRQ flags cleanly
                assert (irq_flags == $past(irq_flags));
            end else if ($past(ena && (irq_host_clr_mask == 8'hFF) && (c0_irq_set == 8'h00) && (c1_irq_set == 8'h00))) begin
                // Host W1C clears sticky IRQ flags cleanly on the committed edge
                assert (irq_flags == 8'h00);
            end
        end

        cover (rst_sync_n && past_valid);
    end
endmodule

`endif

`default_nettype wire
