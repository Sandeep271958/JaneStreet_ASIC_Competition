`default_nettype none

/**
 * 2-Rule x 5-Type On-Chip Hardware Temporal Assertion & EQUIV Miter Monitor (`T3.4c` / `T3.5`).
 *
 * Strictly observes already-registered crossbar bus `assert_bus[15:0]`
 * ({uo_out[7:0], uio_in_sync1[7:0]}), registered peer-core outputs
 * `c0_eff_reg_val[15:0]` / `c1_eff_reg_val[15:0]`, and registered error bytes
 * `c*_err_byte` — zero combinational taps into `c*_next_*` (`T2.6` Invariant #4).
 *
 * Rule types (`sel_cfg[2:0]`):
 *   3'b000 FORBID_STATE     : masked 8b bus slice persists >= thresh_lo cycles
 *   3'b001 PULSE_WINDOW     : active pulse width < thresh_lo or > thresh_hi
 *   3'b010 DEADLINE_REQ_ACK : event A without event B within thresh_lo cycles
 *   3'b011 PHY_ERR_TRAP     : rising edge on masked Core 0/1/OR registered error byte
 *   3'b100 EQUIV_MITER      : external DUT pin vs aligned (0..3 clk) peer golden pin
 *   3'b101..3'b111          : reserved (never fires, active_armed = 0)
 */
module pe_assert (
    input  wire        clk,
`ifdef FORMAL
    /* verilator lint_off SYNCASYNCNET */
`endif
    input  wire        rst_n,
`ifdef FORMAL
    /* verilator lint_on SYNCASYNCNET */
`endif
    input  wire        ena,
    input  wire        sw_rst_both,

    // Host SPI control & config registers (0x24..0x27, 0x3B..0x3C)
    input  wire [15:0] assert_ctrl,   // [1:0]=en,[3:2]=halt_cores,[5:4]=freeze_la,[7:6]=arm_fault,[9:8]=irq,[11:10]=hiz,[13:12]=ext_trig,[14]=chain_r0_to_r1
    input  wire [5:0]  assert_idx,    // [0]=rule_sel,[1]=rsv,[5:2]=ext_trig_pin_sel
    input  wire        sel_cfg_wr_en,
    input  wire        thresh_wr_en,
    input  wire [31:0] cfg_wdata,
    input  wire        status_wr_en,
    input  wire [15:0] status_wdata,

    output wire [31:0] sel_cfg_rdata,
    output wire [31:0] thresh_rdata,
    output wire [15:0] assert_status,
    output wire [31:0] assert_log,

    // Strictly registered observation inputs
    input  wire [15:0] assert_bus,     // {uo_out[7:2], ui_in_sync1[5:4], uio_in_sync1[7:0]}
    input  wire [15:0] c0_eff_reg_val,
    input  wire [15:0] c1_eff_reg_val,
    input  wire [7:0]  c0_err_byte,    // {drv_fight, crc_mis, fetch_st, rx_ovf, par_err, line_err, stuff_err, brkpt}
    input  wire [7:0]  c1_err_byte,

    // Hit action & strictly registered reflex outputs
    output wire        assert_halt_cores,
    output wire        assert_arm_fault,
    output wire        assert_hiz_active,
    output wire        assert_freeze_la,
    output wire        assert_irq_out,
    output wire [5:0]  assert_ext_trig_mask
);

    localparam logic [2:0]
        TYPE_FORBID_STATE     = 3'b000,
        TYPE_PULSE_WINDOW     = 3'b001,
        TYPE_DEADLINE_REQ_ACK = 3'b010,
        TYPE_PHY_ERR_TRAP     = 3'b011,
        TYPE_EQUIV_MITER      = 3'b100;

    wire        idx_sel      = assert_idx[0];
    wire [3:0]  trig_pin_sel = assert_idx[5:2];

    logic [31:0] sel_cfg_q [0:1];
    logic [31:0] thresh_q  [0:1];

    logic [1:0]  armed_q;
    logic [15:0] cnt_q     [0:1];
    logic [1:0]  prev_valid_q;
    logic [1:0]  prev_a_q;
    logic [1:0]  prev_b_q;
    logic [2:0]  miter_pipe_q [0:1];

    logic [1:0]  rule_fired_sticky_q;
    logic [7:0]  total_violation_count_q;
    logic        log_locked_q;
    logic [31:0] assert_log_q;
    logic        assert_halt_cores_q;
    logic        assert_arm_fault_q;

    // Indexed config readbacks (reserved bit [3] of ASSERT_SEL_CFG always reads 0)
    assign sel_cfg_rdata = sel_cfg_q[idx_sel] & 32'hFFFF_FFF7;
    assign thresh_rdata  = thresh_q[idx_sel];

    wire [1:0]  rule_fire;
    wire [1:0]  rule_active_armed;
    wire [13:0] rule_delta [0:1];

    assign assert_status = {total_violation_count_q, 2'b00, rule_active_armed, 2'b00, rule_fired_sticky_q};
    assign assert_log    = assert_log_q;

    // Per-rule evaluation & runtime state machines
    genvar i;
    generate
        for (i = 0; i < 2; i = i + 1) begin : gen_rule
            localparam logic RULE_ID = i[0];
            wire        r_en      = (i == 0) ? assert_ctrl[0]
                                             : (assert_ctrl[1] && (!assert_ctrl[14] || rule_fired_sticky_q[0]));
            /* verilator lint_off UNUSEDSIGNAL */
            wire [31:0] r_cfg     = sel_cfg_q[i];
            /* verilator lint_on UNUSEDSIGNAL */
            wire [2:0]  r_type    = r_cfg[2:0];
            wire [3:0]  r_pin_a   = r_cfg[7:4];
            wire [3:0]  r_pin_b   = r_cfg[11:8];
            wire [3:0]  r_opt     = r_cfg[15:12];
            wire [7:0]  r_mask    = r_cfg[23:16];
            wire [7:0]  r_val     = r_cfg[31:24];
            wire [15:0] r_tlo     = thresh_q[i][15:0];
            wire [15:0] r_thi     = thresh_q[i][31:16];

            wire [15:0] r_cnt_p1  = (cnt_q[i] == 16'hFFFF) ? 16'hFFFF : (cnt_q[i] + 16'd1);
            wire [15:0] r_eff_tlo = {r_tlo[15:1], r_tlo[0] | (r_tlo[15:1] == 15'd0)};
            wire        r_sig_a   = assert_bus[r_pin_a];
            wire [15:0] r_bus_b_src = (r_type == TYPE_EQUIV_MITER)
                                      ? (r_opt[2] ? c1_eff_reg_val : c0_eff_reg_val)
                                      : assert_bus;
            wire        r_sig_b     = r_bus_b_src[r_pin_b];

            // FORBID_STATE signals
            wire [7:0]  fs_slice  = r_opt[3] ? assert_bus[15:8] : assert_bus[7:0];

            // PULSE_WINDOW signals
            wire        pw_act    = r_opt[0] ? r_sig_a : ~r_sig_a;

            // DEADLINE_REQ_ACK event decoder
            logic       dl_evt_a;
            logic       dl_evt_b;
            always_comb begin
                case (r_opt[1:0])
                    2'b00:   dl_evt_a = prev_valid_q[i] && prev_a_q[i] && !r_sig_a;
                    2'b01:   dl_evt_a = prev_valid_q[i] && !prev_a_q[i] && r_sig_a;
                    2'b10:   dl_evt_a = !r_sig_a;
                    default: dl_evt_a = r_sig_a;
                endcase
                case (r_opt[3:2])
                    2'b00:   dl_evt_b = prev_valid_q[i] && prev_b_q[i] && !r_sig_b;
                    2'b01:   dl_evt_b = prev_valid_q[i] && !prev_b_q[i] && r_sig_b;
                    2'b10:   dl_evt_b = !r_sig_b;
                    default: dl_evt_b = r_sig_b;
                endcase
            end

            // PHY_ERR_TRAP signals
            logic [7:0] pe_err_sel;
            always_comb begin
                case (r_opt[1:0])
                    2'b00:   pe_err_sel = c0_err_byte;
                    2'b01:   pe_err_sel = c1_err_byte;
                    2'b10:   pe_err_sel = c0_err_byte | c1_err_byte;
                    default: pe_err_sel = 8'h00;
                endcase
            end

            // Shared 8-bit masked equality comparator (FORBID_STATE / PHY_ERR_TRAP / EQUIV_MITER)
            logic [7:0] cmp8_src;
            always_comb begin
                case (r_type)
                    TYPE_FORBID_STATE: cmp8_src = fs_slice;
                    TYPE_PHY_ERR_TRAP: cmp8_src = pe_err_sel;
                    default:           cmp8_src = assert_bus[7:0];
                endcase
            end
            wire cmp8_mask_nz = (r_mask != 8'h00);
            wire cmp8_eq      = ((cmp8_src & r_mask) == (r_val & r_mask));
            wire fs_match     = cmp8_mask_nz && cmp8_eq;
            wire pe_match     = r_opt[2]
                                ? (cmp8_mask_nz && cmp8_eq)
                                : ((pe_err_sel & r_mask) != 8'h00);

            // EQUIV_MITER signals (shares r_sig_b & cmp8_*)
            wire em_ref_bit = r_sig_b;
            logic em_aligned_ref;
            always_comb begin
                case (r_opt[1:0])
                    2'b00:   em_aligned_ref = em_ref_bit;
                    2'b01:   em_aligned_ref = miter_pipe_q[i][0];
                    2'b10:   em_aligned_ref = miter_pipe_q[i][1];
                    default: em_aligned_ref = miter_pipe_q[i][2];
                endcase
            end
            wire em_primed   = (|cnt_q[i][15:2]) || (cnt_q[i][1:0] >= r_opt[1:0]);
            wire em_qual_lvl = !cmp8_mask_nz || cmp8_eq;
            wire em_qual     = r_opt[3] ? (prev_valid_q[i] && em_qual_lvl && !prev_b_q[i]) : em_qual_lvl;
            wire em_hit      = em_primed && em_qual && (r_sig_a != em_aligned_ref);

            // Shared single 16-bit '<' comparator across PULSE_WINDOW & DEADLINE_REQ_ACK
            logic [15:0] lt_a;
            logic [15:0] lt_b;
            always_comb begin
                if (r_type == TYPE_PULSE_WINDOW) begin
                    if (pw_act) begin
                        lt_a = r_thi;
                        lt_b = r_cnt_p1;
                    end else begin
                        lt_a = cnt_q[i];
                        lt_b = r_tlo;
                    end
                end else begin
                    lt_a = r_cnt_p1;
                    lt_b = r_eff_tlo;
                end
            end
            wire lt_res = (lt_a < lt_b);

            logic        r_fire;
            logic [15:0] r_delta_raw;
            logic        r_active;
            logic        n_armed;
            logic [15:0] n_cnt;
            logic        n_prev_valid;
            logic        n_prev_a;
            logic        n_prev_b;
            logic [2:0]  n_miter_pipe;

            always_comb begin
                r_fire       = 1'b0;
                r_delta_raw  = 16'd0;
                r_active     = 1'b0;
                n_armed      = 1'b0;
                n_cnt        = 16'd0;
                n_prev_valid = 1'b0;
                n_prev_a     = 1'b0;
                n_prev_b     = 1'b0;
                n_miter_pipe = 3'd0;

                if (r_en) begin
                    case (r_type)
                        TYPE_FORBID_STATE: begin
                            r_active = armed_q[i];
                            if (fs_match) begin
                                n_armed = 1'b1;
                                n_cnt   = r_cnt_p1;
                                if ((r_cnt_p1 == r_eff_tlo) && (cnt_q[i] != 16'hFFFF)) begin
                                    r_fire      = 1'b1;
                                    r_delta_raw = r_eff_tlo;
                                end
                            end else begin
                                n_armed = 1'b0;
                                n_cnt   = 16'd0;
                            end
                        end

                        TYPE_PULSE_WINDOW: begin
                            r_active     = armed_q[i];
                            n_armed      = armed_q[i];
                            n_cnt        = cnt_q[i];
                            n_prev_b     = prev_b_q[i];
                            n_prev_a     = pw_act;
                            n_prev_valid = 1'b1;

                            if (!armed_q[i]) begin
                                if (prev_valid_q[i] && pw_act && !prev_a_q[i]) begin
                                    n_armed  = 1'b1;
                                    n_cnt    = 16'd1;
                                    n_prev_b = 1'b0;
                                end
                            end else if (pw_act) begin
                                n_cnt = r_cnt_p1;
                                if ((r_thi != 16'd0) && !prev_b_q[i] && lt_res) begin
                                    r_fire      = 1'b1;
                                    r_delta_raw = r_cnt_p1;
                                    n_prev_b    = 1'b1;
                                end
                            end else begin
                                if (!prev_b_q[i] && lt_res) begin
                                    r_fire      = 1'b1;
                                    r_delta_raw = cnt_q[i];
                                end
                                n_armed  = 1'b0;
                                n_cnt    = 16'd0;
                                n_prev_b = 1'b0;
                            end
                        end

                        TYPE_DEADLINE_REQ_ACK: begin
                            r_active     = armed_q[i];
                            n_armed      = armed_q[i];
                            n_cnt        = cnt_q[i];
                            n_prev_a     = r_sig_a;
                            n_prev_b     = r_sig_b;
                            n_prev_valid = 1'b1;

                            if (!armed_q[i]) begin
                                if (dl_evt_a && !dl_evt_b) begin
                                    n_armed = 1'b1;
                                    n_cnt   = 16'd0;
                                end
                            end else if (dl_evt_b) begin
                                n_armed = 1'b0;
                                n_cnt   = 16'd0;
                            end else if (!lt_res) begin
                                r_fire      = 1'b1;
                                r_delta_raw = r_cnt_p1;
                                n_armed     = 1'b0;
                                n_cnt       = 16'd0;
                            end else begin
                                n_cnt = r_cnt_p1;
                            end
                        end

                        TYPE_PHY_ERR_TRAP: begin
                            r_active    = 1'b1;
                            r_fire      = pe_match && !prev_a_q[i];
                            r_delta_raw = 16'd0;
                            n_prev_a    = pe_match;
                        end

                        TYPE_EQUIV_MITER: begin
                            r_active     = em_primed;
                            r_fire       = em_hit && !prev_a_q[i];
                            r_delta_raw  = cnt_q[i];
                            n_miter_pipe = {miter_pipe_q[i][1:0], em_ref_bit};
                            n_prev_a     = em_hit;
                            n_prev_b     = em_qual_lvl;
                            n_prev_valid = 1'b1;
                            n_cnt        = r_cnt_p1;
                        end

                        default: begin
                            r_active = 1'b0;
                            r_fire   = 1'b0;
                        end
                    endcase
                end
            end

            assign rule_fire[i]         = r_fire;
            assign rule_active_armed[i] = r_active;
            assign rule_delta[i]        = (|r_delta_raw[15:14]) ? 14'h3FFF : r_delta_raw[13:0];

            always_ff @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    sel_cfg_q[i]    <= 32'd0;
                    thresh_q[i]     <= 32'd0;
                    armed_q[i]      <= 1'b0;
                    cnt_q[i]        <= 16'd0;
                    prev_valid_q[i] <= 1'b0;
                    prev_a_q[i]     <= 1'b0;
                    prev_b_q[i]     <= 1'b0;
                    miter_pipe_q[i] <= 3'd0;
                end else if (ena) begin
                    if (sel_cfg_wr_en && (idx_sel == RULE_ID)) begin
                        sel_cfg_q[i] <= cfg_wdata & 32'hFFFF_FFF7;
                    end
                    if (thresh_wr_en && (idx_sel == RULE_ID)) begin
                        thresh_q[i] <= cfg_wdata;
                    end
                    armed_q[i]      <= n_armed;
                    cnt_q[i]        <= n_cnt;
                    prev_valid_q[i] <= n_prev_valid;
                    prev_a_q[i]     <= n_prev_a;
                    prev_b_q[i]     <= n_prev_b;
                    miter_pipe_q[i] <= n_miter_pipe;
                end
            end
        end
    endgenerate

    // Hit actions, registered reflex hooks & first-violation log snapshot (Rule 0 > Rule 1)
    wire [1:0] fire_eff         = ena ? rule_fire : 2'b00;
    assign assert_halt_cores    = assert_halt_cores_q;
    assign assert_arm_fault     = assert_arm_fault_q;
    assign assert_hiz_active    = |(rule_fired_sticky_q & assert_ctrl[11:10]);
    assign assert_freeze_la     = |(fire_eff & assert_ctrl[5:4]);
    assign assert_irq_out       = |(rule_fired_sticky_q & assert_ctrl[9:8]);
    assign assert_ext_trig_mask = ((|(fire_eff & assert_ctrl[13:12])) && (trig_pin_sel <= 4'd5))
                                  ? (6'd1 << trig_pin_sel[2:0])
                                  : 6'd0;

    wire [1:0]  first_fire_id    = rule_fire[0] ? 2'd0 : 2'd1;
    wire [13:0] first_fire_delta = rule_fire[0] ? rule_delta[0] : rule_delta[1];

    wire [1:0] fire_cnt = {1'b0, rule_fire[0]} + {1'b0, rule_fire[1]};
    wire [8:0] viol_sum = {1'b0, total_violation_count_q} + {7'd0, fire_cnt};
    wire [7:0] viol_sat = viol_sum[8] ? 8'hFF : viol_sum[7:0];

    wire [1:0] sticky_after_w1c = status_wr_en
                                  ? (rule_fired_sticky_q & ~status_wdata[1:0])
                                  : rule_fired_sticky_q;
    wire       w1c_clears_all   = status_wr_en && (status_wdata[1:0] != 2'd0) &&
                                  ((rule_fired_sticky_q & ~status_wdata[1:0]) == 2'd0);

    wire _unused_assert = &{
        assert_ctrl[15],
        assert_idx[1],
        status_wdata[7:2]
    };

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rule_fired_sticky_q     <= 2'd0;
            total_violation_count_q <= 8'd0;
            log_locked_q            <= 1'b0;
            assert_log_q            <= 32'd0;
            assert_halt_cores_q     <= 1'b0;
            assert_arm_fault_q      <= 1'b0;
        end else if (ena) begin
            // New rule fire wins over W1C clear on the same bit
            rule_fired_sticky_q <= sticky_after_w1c | rule_fire;
            assert_halt_cores_q <= |(rule_fire & assert_ctrl[3:2]);
            assert_arm_fault_q  <= |(rule_fire & assert_ctrl[7:6]);

            if (sw_rst_both || (status_wr_en && (status_wdata[15:8] == 8'hFF))) begin
                total_violation_count_q <= 8'd0;
            end else begin
                total_violation_count_q <= viol_sat;
            end

            if (rule_fire != 2'd0) begin
                if (!log_locked_q) begin
                    assert_log_q <= {assert_bus, first_fire_delta, first_fire_id};
                    log_locked_q <= 1'b1;
                end
            end else if (w1c_clears_all) begin
                log_locked_q <= 1'b0;
            end
        end
    end

`ifdef FORMAL
    reg past_valid_assert;
    initial past_valid_assert = 1'b0;

    wire [2:0] f_type0 = sel_cfg_q[0][2:0];
    wire [2:0] f_type1 = sel_cfg_q[1][2:0];

    always @(posedge clk) begin
        if (!past_valid_assert) begin
            assume (!rst_n);
        end
        past_valid_assert <= 1'b1;

        // Output safety invariants
        if ((trig_pin_sel > 4'd5) || ((fire_eff & assert_ctrl[13:12]) == 2'd0)) begin
            assert (assert_ext_trig_mask == 6'd0);
        end
        if (!ena) begin
            assert (!assert_freeze_la);
            assert (assert_ext_trig_mask == 6'd0);
        end
        // Disabled rules (including Rule 1 blocked by chain_r0_to_r1) can never fire
        assert ((rule_fire & ~assert_ctrl[1:0]) == 2'd0);
        if (assert_ctrl[14] && !rule_fired_sticky_q[0]) begin
            assert (!rule_fire[1]);
        end

        if (!rst_n) begin
            assert (rule_fired_sticky_q == 2'd0);
            assert (total_violation_count_q == 8'd0);
            assert (!log_locked_q);
            assert (assert_log_q == 32'd0);
            assert (!assert_halt_cores_q);
            assert (!assert_arm_fault_q);
        end else if (past_valid_assert) begin
            if ($past(!rst_n)) begin
                assert (rule_fired_sticky_q == 2'd0);
                assert (total_violation_count_q == 8'd0);
                assert (!log_locked_q);
                assert (assert_log_q == 32'd0);
                assert (!assert_halt_cores_q);
                assert (!assert_arm_fault_q);
            end else if ($past(!ena)) begin
                assert (rule_fired_sticky_q == $past(rule_fired_sticky_q));
                assert (total_violation_count_q == $past(total_violation_count_q));
                assert (log_locked_q == $past(log_locked_q));
                assert (assert_log_q == $past(assert_log_q));
                assert (assert_halt_cores_q == $past(assert_halt_cores_q));
                assert (assert_arm_fault_q == $past(assert_arm_fault_q));
            end else begin
                // Locked log preserves snapshot across subsequent violations
                if ($past(log_locked_q)) begin
                    assert (assert_log_q == $past(assert_log_q));
                end
                // Violation count never wraps downward except on explicit clear
                if (!$past(sw_rst_both || (status_wr_en && (status_wdata[15:8] == 8'hFF)))) begin
                    assert (total_violation_count_q >= $past(total_violation_count_q));
                end
            end
        end

        cover (past_valid_assert && ena && rule_fire[0] && (f_type0 == TYPE_FORBID_STATE));
        cover (past_valid_assert && ena && rule_fire[1] && (f_type1 == TYPE_PULSE_WINDOW));
        cover (past_valid_assert && ena && rule_fire[0] && (f_type0 == TYPE_DEADLINE_REQ_ACK));
        cover (past_valid_assert && ena && rule_fire[1] && (f_type1 == TYPE_PHY_ERR_TRAP));
        cover (past_valid_assert && ena && rule_fire[0] && (f_type0 == TYPE_EQUIV_MITER));
        cover (past_valid_assert && assert_freeze_la);
        cover (past_valid_assert && assert_irq_out);
        cover (past_valid_assert && assert_halt_cores);
        cover (past_valid_assert && assert_arm_fault);
        cover (past_valid_assert && assert_hiz_active);
        cover (past_valid_assert && assert_ctrl[14] && rule_fired_sticky_q[0] && rule_fire[1]);
        cover (past_valid_assert && (assert_ext_trig_mask != 6'd0));
        cover (past_valid_assert && ena && log_locked_q && w1c_clears_all && (rule_fire == 2'd0));
    end
`endif

endmodule

`default_nettype wire
