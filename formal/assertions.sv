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

        if (past_valid) begin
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
    input wire       clk,
    input wire       rst_n,
    input wire       ena,
    input wire       core_en,
    input wire       sw_rst,
    input wire [7:0] cfg_line_ctrl,
    input wire       line_ctrl_wr_pulse,
    input wire       core_clk_en,
    input wire [4:0] active_out_rem,
    input wire [4:0] hold_rem_ticks,
    input wire       stuffed_pending,
    input wire [2:0] stuff_cnt,
    input wire       plse_hold
);
    wire [2:0] stuff_n   = cfg_line_ctrl[5:3];
    wire       stuff_pol = cfg_line_ctrl[6];
    wire       _unused_f_plse = &{cfg_line_ctrl[7], cfg_line_ctrl[2:0]};

    reg past_valid;
    initial past_valid = 1'b0;

    always @(posedge clk) begin
        if (!past_valid) begin
            assume (!rst_n);
        end
        past_valid <= 1'b1;

`ifdef UNIT_PLSE_FORMAL
        // In unit-level pe_plse proof, model the pe_host_spi register-freeze and write-pulse contract:
        //   1. When !ena (outside reset), pe_host_spi freezes cfg_line_ctrl and line_ctrl_wr_pulse.
        //   2. cfg_line_ctrl only changes on a cycle where line_ctrl_wr_pulse is asserted.
        if (past_valid && !$past(!rst_n || sw_rst)) begin
            if (!$past(ena)) begin
                assume (cfg_line_ctrl == $past(cfg_line_ctrl));
                assume (line_ctrl_wr_pulse == $past(line_ctrl_wr_pulse));
            end else if (!line_ctrl_wr_pulse) begin
                assume (cfg_line_ctrl == $past(cfg_line_ctrl));
            end
        end
`endif

        if (past_valid) begin
            // Invariant 2a: Synchronous reset clears bit-stuff state and deasserts hold
            if ($past(!rst_n || sw_rst)) begin
                assert (stuff_cnt == 3'd0);
                assert (!stuffed_pending);
                assert (hold_rem_ticks == 5'd0);
            end else if (!line_ctrl_wr_pulse) begin
                // Invariant 2b: Bit-stuffer never allows more than N consecutive raw bits
                if (stuff_n != 3'd0) begin
                    assert (stuff_cnt <= stuff_n);
                end
                if (stuff_n > 3'd1 || (stuff_n == 3'd1 && !stuff_pol)) begin
                    assert (stuff_cnt < stuff_n);
                end
            end

            // Invariant 2c: Autonomous hold stalls core cleanly whenever stuffed bit is in flight
            if (ena && core_en && core_clk_en && (active_out_rem <= 5'd1) &&
                ((hold_rem_ticks != 5'd0) || stuffed_pending)) begin
                assert (plse_hold);
            end
        end

        cover (plse_hold);
        cover (stuffed_pending);
    end
endmodule

module pe_core_formal (
    input wire       clk,
    input wire       rst_n,
    input wire       ena,
    input wire       core_en,
    input wire       sw_rst,
    input wire [4:0] pc_out,
    input wire [3:0] delay_cnt,
    input wire       exec_pending,
    input wire       stalled_out,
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

        if (past_valid) begin
            // Invariant 3a: Program Counter always strictly inside 32-entry imem [0..31]
            assert ({1'b0, pc_out} < 6'd32);

            // Invariant 3b: Reset clears PC, delay, exec override, and stall state
            if ($past(!rst_n || sw_rst)) begin
                assert (pc_out == 5'd0);
                assert (delay_cnt == 4'd0);
                assert (!exec_pending);
                assert (!stalled_out);
            end

            // Invariant 4: Non-blocking instructions clear stall within 1 active core cycle
            if ($past(rst_n && !sw_rst && ena && core_en && core_clk_en && !plse_hold && (delay_cnt == 4'd0) && !next_stalled)) begin
                assert (!stalled_out);
            end
        end

        cover (stalled_out);
        cover (exec_pending);
    end
endmodule

module pe_crossbar_formal (
    input wire       clk,
    input wire       rst_n,
    input wire       ena,
    input wire [7:0] xbar_ctrl,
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

        if (past_valid) begin
            if ($past(!rst_n)) begin
                assert (uo_out[7:1] == 7'd0);
                assert (uio_out == 8'h00);
                assert (uio_oe == 8'h00);
            end else if ($past(ena)) begin
                // Invariant 5a: Open-drain I2C mode never actively drives SDA/SCL high
                if ($past(xbar_ctrl[4] && !xbar_ctrl[3])) begin
                    assert (uio_out[1:0] == 2'b00);
                end
                // Invariant 5b: Open-drain CAN mode only drives dominant 0 on uio[4]
                if ($past(xbar_ctrl[5] && !xbar_ctrl[3])) begin
                    assert (uio_out[4] == 1'b0);
                end
                // Invariant 5c: BYPASS_PADS suppresses external bidirectional & AUX drivers
                if ($past(xbar_ctrl[3])) begin
                    assert (uio_oe == 8'h00);
                    assert (uo_out[7:2] == 6'd0);
                end
            end
        end

        cover (xbar_ctrl[4] && !uio_oe[0]);
        cover (xbar_ctrl[5] && !uio_oe[4]);
        cover (xbar_ctrl[0] || xbar_ctrl[1]);
    end

    wire _unused_f_xbar = &{xbar_ctrl[7:6], xbar_ctrl[2], uo_out[0]};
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

        if (past_valid) begin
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
