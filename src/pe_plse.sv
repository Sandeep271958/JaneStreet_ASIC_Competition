`default_nettype none

/**
 * Universal Physical-Layer Shaper Engine (U-PLSE v3.1 / v3.5 Clean-Slate).
 *
 * Runtime-reconfigurable physical layer pipeline per micro-engine core:
 *   - Loadable 4-State TX (8 x 6-bit) and RX (16 x 5-bit) Mealy FSM LUTs via
 *     `PLSE_FSM_PORT` (`0x1F` / `0x37`), with 4 physical symbols (`0`, `1`,
 *     `Hi-Z`, `SE0/0V`) and zero-multiplier explicit `C*_PLSE_BIT_CLKS`.
 *   - Composable Hardware Bit-Stuffer (`N = 1..7`, ones-only or identical-polarity)
 *     with autonomous `plse_hold` core stall during stuffed bit emission.
 *   - RX 25%/50%/75% Adaptive Bit-Cell Sampler & `line_err` Detector.
 *   - Programmable 32-bit CRC/LFSR Engine (`CRC-5/8/15/16/32` w/ reflection,
 *     symmetric TX dir=0 & RX dir=1 checking, and `crc_mismatch_out`).
 *   - Signed-Trim Edge-Resync RX CDR (`>= +-2.5%` clock skew) & HW Bit-Destuffer (`stuff_err_out`).
 *   - Generic `PLSE_PAT_MATCH` (`pat_status_out`) & Deterministic Fault Triggers (`FAULT_CFG` / `INJ_CTRL` / `@FAULT`).
 *   - 2..5 stage digital majority/consensus deglitch filter on protocol inputs.
 */
module pe_plse (
    input  wire        clk,
    /* verilator lint_off SYNCASYNCNET */
    input  wire        rst_n,
    /* verilator lint_on SYNCASYNCNET */
    input  wire        ena,
    input  wire        core_en,
    input  wire        sw_rst,

    // Configuration registers & SPI write pulses
    input  wire [15:0] cfg_plse_cfg,      // [0]=tx_fsm_en, [3:1]=stuff_n, [4]=stuff_pol, [5]=diff_out, [6]=rx_fsm_en, [7]=half_bit_en, [9:8]=init_state, [11:10]=cdr_edge_mode, [13:12]=rx_init_st
    input  wire        plse_cfg_wr_pulse,
    input  wire [15:0] cfg_bit_clks,      // Explicit system clocks per bit (0 clamps to 1)
    input  wire        cfg_cdr_en,        // WRAP_TARGET[15]: enable RX edge-resync CDR
    input  wire        cfg_rx_destuff_en, // SHIFT_CTRL[15]: enable HW RX bit-destuffer
    input  wire [31:0] cfg_crc_poly,
    input  wire [31:0] cfg_crc_init,
    input  wire [7:0]  cfg_crc_ctrl,      // [7]=dir (0=TX,1=RX), [6]=reset(W1P), [5]=reflect, [4]=en, [3]=xorout_inv, [2:0]=residue_sel
    input  wire        crc_ctrl_wr_pulse,
    input  wire        crc_reset_pulse,
    input  wire [7:0]  cfg_filt_ctrl,     // [7:4]=rx_pin_sel, [3]=pat_en, [2:1]=depth, [0]=deglitch_en
    input  wire [15:0] cfg_pat_match,     // [15:8]=match_val, [7:0]=mask over uio[7:0]
    input  wire [15:0] cfg_fault_cfg,     // [15:8]=bit_idx, [7]=arm, [6:5]=fault_mode (00=none,01=invert_1_bit,10=skip_stuff,11=corrupt_crc)
    input  wire        fault_cfg_wr_pulse,
    input  wire        ext_fault_arm,

    // Loadable 4-state TX/RX Mealy FSM LUT port (`PLSE_FSM_PORT`)
    input  wire        fsm_wr_en,
    input  wire [4:0]  fsm_addr,
    input  wire [5:0]  fsm_wr_data,
    output logic [5:0] fsm_rdata,

    // Peer core loopback TX signal (selectable via rx_pin_sel = 4'd13)
    input  wire        peer_tx_in,

    // Core handshaking & fault trigger strobes
    input  wire        core_clk_en,
    input  wire        tx_bit_valid,
    input  wire        tx_bit_val,
    input  wire        fault_arm_in,
    input  wire        inj_ctrl_valid,
    input  wire [2:0]  inj_ctrl_cmd,
    input  wire        set_bypass_valid,
    input  wire [1:0]  set_bypass_val,
    input  wire        inline_ctrl_valid,
    input  wire [4:0]  inline_ctrl_val,
    input  wire [4:0]  out_base,
    input  wire [4:0]  in_base,
    input  wire [3:0]  set_count,
    input  wire        rx_sample_en,
    input  wire        rx_push_blk,

    // Core raw pin outputs (registered and next-state)
    input  wire [23:0] core_out_mask,
    input  wire [23:0] core_out_val,
    input  wire [23:0] core_oe_mask,
    input  wire [23:0] core_oe_val,
    input  wire [23:0] core_next_out_mask,
    input  wire [23:0] core_next_out_val,
    input  wire [23:0] core_next_oe_mask,
    input  wire [23:0] core_next_oe_val,

    // Physical / loopback input bus
    input  wire [23:0] pin_in_raw,

    // Outputs to Core & Crossbar
    output logic        plse_hold,
    output wire  [31:0] crc_val_out,
    output wire         pat_status_out,
    output logic [23:0] pin_in_filt,
    output wire         rx_en_out,
    output wire         rx_bit_out,
    output wire         rx_valid_out,
    output wire         line_err_out,
    output wire         stuff_err_out,
    output wire         crc_mismatch_out,
    output wire         cdr_resync_pulse_out,

    // Effective outputs after U-PLSE shaping (registered for loopback, next-state for pad FFs)
    output wire         tx_pin_reg_out,
    output wire  [7:0]  eff_reg_oe_val,
    output logic [23:0] eff_reg_out_mask,
    output logic [23:0] eff_reg_out_val,
    output logic [23:0] eff_next_out_mask,
    output logic [23:0] eff_next_out_val,
    output logic [23:0] eff_next_oe_mask,
    output logic [23:0] eff_next_oe_val
);

    localparam logic [1:0]
        SYM_0   = 2'b00,
        SYM_1   = 2'b01,
        SYM_HIZ = 2'b10,
        SYM_SE0 = 2'b11;

    wire       tx_fsm_en     = cfg_plse_cfg[0];
    wire [2:0] stuff_n       = cfg_plse_cfg[3:1];
    wire       stuff_pol     = cfg_plse_cfg[4];
    wire       diff_out      = cfg_plse_cfg[5];
    wire       rx_fsm_en     = cfg_plse_cfg[6];
    wire       half_bit_en   = cfg_plse_cfg[7];
    wire [1:0] init_state    = cfg_plse_cfg[9:8];
    wire [1:0] cdr_edge_mode = cfg_plse_cfg[11:10];
    wire [1:0] rx_init_st    = cfg_plse_cfg[13:12];

    wire [2:0] crc_res_sel    = cfg_crc_ctrl[2:0];
    wire       crc_xorout_inv = cfg_crc_ctrl[3];
    wire       crc_reflect    = cfg_crc_ctrl[5];
    wire       crc_dir        = cfg_crc_ctrl[7];

    wire       deglitch_en  = cfg_filt_ctrl[0];
    wire [1:0] filter_depth = cfg_filt_ctrl[2:1];
    wire       pat_en       = cfg_filt_ctrl[3];
    wire [3:0] rx_pin_sel   = cfg_filt_ctrl[7:4];

    wire [7:0] pat_mask     = cfg_pat_match[7:0];
    wire [7:0] pat_val      = cfg_pat_match[15:8];
    wire [1:0] fault_mode   = cfg_fault_cfg[6:5];
    wire [7:0] fault_bit_idx = cfg_fault_cfg[15:8];

    wire shaping_active = tx_fsm_en || (stuff_n != 3'd0) || diff_out;

    // Preserve bit[15:1] directly when non-zero; only clamp bit[0] to 1 when cfg_bit_clks == 0
    wire [15:0] eff_bit_clks   = {cfg_bit_clks[15:1], cfg_bit_clks[0] | (cfg_bit_clks[15:1] == 15'd0)};
    wire [15:0] bit_end_thresh = eff_bit_clks - 16'd1;
    wire        tx_half_m1_en  = |cfg_bit_clks[15:1];

    // -----------------------------------------------------------------------
    // 1. TX Symbol Decoder (Host-Aligned Universal 1-32b CRC Needs Zero Width Muxes)
    // -----------------------------------------------------------------------
    function automatic void decode_tx_sym(
        input  logic [1:0] sym,
        input  logic       is_diff,
        output logic       p_out,
        output logic       n_out,
        output logic       oe_out
    );
        case (sym)
            SYM_0: begin
                p_out  = 1'b0;
                n_out  = is_diff ? 1'b1 : 1'b0;
                oe_out = 1'b1;
            end
            SYM_1: begin
                p_out  = 1'b1;
                n_out  = 1'b0;
                oe_out = 1'b1;
            end
            SYM_HIZ: begin
                p_out  = 1'b0;
                n_out  = 1'b0;
                oe_out = 1'b0;
            end
            SYM_SE0: begin
                p_out  = 1'b0;
                n_out  = 1'b0;
                oe_out = 1'b1;
            end
        endcase
    endfunction

    // -----------------------------------------------------------------------
    // 2. Digital Deglitch Filter (uio[7:0] and ui_in[7:3] = 13 protocol inputs)
    // -----------------------------------------------------------------------
    logic [3:0] filt_hist_low  [0:7];
    logic [3:0] filt_hist_high [0:4];
    logic [7:0] filt_reg_low;
    logic [4:0] filt_reg_high;

    function automatic void compute_filt_choices(
        input  logic [3:0] hist4,
        input  logic       prev_out,
        input  logic [1:0] depth_sel,
        output logic       val_if0,
        output logic       val_if1
    );
        // Minimal majority/consensus SOP equations (eliminates arithmetic carry chains)
        case (depth_sel)
            2'b00: begin
                val_if0 = hist4[0] & prev_out;
                val_if1 = hist4[0] | prev_out;
            end
            2'b01: begin
                val_if0 = hist4[1] & hist4[0];
                val_if1 = hist4[1] | hist4[0];
            end
            2'b10: begin
                val_if0 = hist4[2] & hist4[1] & hist4[0];
                val_if1 = (hist4[2] & hist4[1]) | (hist4[2] & hist4[0]) | (hist4[1] & hist4[0]);
            end
            2'b11: begin
                val_if0 = (hist4[3] & hist4[2] & (hist4[1] | hist4[0])) |
                          (hist4[1] & hist4[0] & (hist4[3] | hist4[2]));
                val_if1 = ((hist4[3] | hist4[2]) & (hist4[1] | hist4[0])) |
                          (hist4[3] & hist4[2]) | (hist4[1] & hist4[0]);
            end
        endcase
    endfunction

    logic [7:0] next_filt_low;
    logic [4:0] next_filt_high;

    always_comb begin : comb_deglitch
        integer p;
        logic   f0, f1;
        pin_in_filt = pin_in_raw;
        for (p = 0; p < 8; p = p + 1) begin
            compute_filt_choices(filt_hist_low[p], filt_reg_low[p], filter_depth, f0, f1);
            next_filt_low[p] = pin_in_raw[p] ? f1 : f0;
            if (deglitch_en) begin
                pin_in_filt[p] = next_filt_low[p];
            end
        end
        for (p = 0; p < 5; p = p + 1) begin
            compute_filt_choices(filt_hist_high[p], filt_reg_high[p], filter_depth, f0, f1);
            next_filt_high[p] = pin_in_raw[19 + p] ? f1 : f0;
            if (deglitch_en) begin
                pin_in_filt[19 + p] = next_filt_high[p];
            end
        end
    end

    // Generic programmable pattern match over filtered uio[7:0] (zero hardcoded pin shortcuts)
    assign pat_status_out = pat_en && (pat_mask != 8'h00) &&
                            ((pin_in_filt[7:0] & pat_mask) == (pat_val & pat_mask));

    // -----------------------------------------------------------------------
    // 3. Loadable 4-State TX (8 x 6b) & RX (16 x 5b) Mealy FSM LUTs
    // -----------------------------------------------------------------------
    // Reset ONLY on hardware !rst_n (persists cleanly across sw_rst!).
    // Store raw zero-reset FFs XORed with constant defaults so every LUT FF
    // maps to native IHP sg13cmos5l_dfrbpq_1.RESET_B (no $_DFF_PN1_ / tiehi).
    function automatic logic [5:0] tx_lut_def(input logic idx0);
        tx_lut_def = idx0 ? {SYM_1, SYM_1, 2'd0} : {SYM_0, SYM_0, 2'd0};
    endfunction

    function automatic logic [4:0] rx_lut_def(input logic [1:0] idx_lo);
        case (idx_lo)
            2'd0:    rx_lut_def = 5'b0_1_0_00; // (h2=0, h1=0) -> valid 0
            2'd3:    rx_lut_def = 5'b0_1_1_00; // (h2=1, h1=1) -> valid 1
            default: rx_lut_def = 5'b1_0_0_00; // (h2=0, h1=1) or (1,0) -> line_err
        endcase
    endfunction

    logic [5:0] tx_fsm_lut_raw [0:7];
    logic [4:0] rx_fsm_lut_raw [0:15];
    wire  [5:0] tx_fsm_lut     [0:7];   // [5:4]=sym_h2, [3:2]=sym_h1, [1:0]=next_state
    wire  [4:0] rx_fsm_lut     [0:15];  // [4]=line_err, [3]=bit_valid, [2]=decoded_bit, [1:0]=next_state

    genvar gi;
    generate
        for (gi = 0; gi < 8; gi = gi + 1) begin : gen_tx_lut_def
            localparam logic TIDX0 = gi[0];
            assign tx_fsm_lut[gi] = tx_fsm_lut_raw[gi] ^ tx_lut_def(TIDX0);
        end
        for (gi = 0; gi < 16; gi = gi + 1) begin : gen_rx_lut_def
            localparam logic [1:0] RIDX_LO = gi[1:0];
            assign rx_fsm_lut[gi] = rx_fsm_lut_raw[gi] ^ rx_lut_def(RIDX_LO);
        end
    endgenerate

    wire [3:0] rx_lut_rw_idx = {fsm_addr[4], fsm_addr[2:0]};

    always_ff @(posedge clk or negedge rst_n) begin
        integer li;
        if (!rst_n) begin
            for (li = 0; li < 8; li = li + 1) begin
                tx_fsm_lut_raw[li] <= 6'd0;
            end
            for (li = 0; li < 16; li = li + 1) begin
                rx_fsm_lut_raw[li] <= 5'd0;
            end
        end else if (ena && fsm_wr_en) begin
            if (fsm_addr < 5'd8) begin
                tx_fsm_lut_raw[fsm_addr[2:0]] <= fsm_wr_data ^ tx_lut_def(fsm_addr[0]);
            end else if (fsm_addr < 5'd24) begin
                rx_fsm_lut_raw[rx_lut_rw_idx] <= fsm_wr_data[4:0] ^ rx_lut_def(rx_lut_rw_idx[1:0]);
            end
        end
    end

    always_comb begin : comb_fsm_read
        if (fsm_addr < 5'd8) begin
            fsm_rdata = tx_fsm_lut[fsm_addr[2:0]];
        end else if (fsm_addr < 5'd24) begin
            fsm_rdata = {1'b0, rx_fsm_lut[rx_lut_rw_idx]};
        end else begin
            fsm_rdata = 6'd0;
        end
    end

    // -----------------------------------------------------------------------
    // 4. Shaper, TX Bit-Stuffer, 4-State TX/RX FSM, CDR, RX Destuffer & Host-Aligned CRC
    // -----------------------------------------------------------------------
    logic [31:0] crc_reg_q;
    logic        crc_mismatch_q;
    logic        crc_en_reg;
    logic        rx_crc_inv_q;
    logic [1:0]  tx_fsm_state, cur_sym_h2_q;
    logic [2:0]  stuff_cnt;
    logic        last_bit;
    logic        active_tx, force_raw;
    logic        tx_p, tx_n, tx_oe_raw_q;
    wire         tx_oe = ~tx_oe_raw_q;
    logic [15:0] bit_phase_cnt;
    logic        stuffed_pending, stuffed_bit_val;
    logic        stuff_hold_active;

    logic [1:0]  rx_fsm_state;
    logic [15:0] rx_phase_cnt;
    logic        rx_h1_q, rx_mid_q, rx_h2_q;
    logic        rx_line_err_q;

    logic        prev_rx_wire_q, rx_cdr_armed_q;
    logic [2:0]  rx_stuff_cnt;
    logic        rx_last_bit, rx_expect_stuff, rx_expect_val;
    logic        rx_stuff_err_q;

    // Deterministic TX fault injection state
    logic [7:0]  tx_bit_idx_q;
    logic        fault_armed_q;
    logic        fault_flip_pending_q;
    logic        skip_stuff_pending_q;
    logic        raw_invert_q;

    // Next-state signals
    logic        next_crc_en;
    logic        next_rx_crc_inv;
    logic [31:0] next_crc_val;
    logic        next_crc_mismatch;
    logic [1:0]  next_tx_fsm_state, next_cur_sym_h2;
    logic [2:0]  next_stuff_cnt;
    logic        next_last_bit;
    logic        next_active_tx, next_force_raw;
    logic        next_tx_p, next_tx_n, next_tx_oe;
    logic [15:0] next_bit_phase_cnt;
    logic        next_stuffed_pending, next_stuffed_bit_val;
    logic        next_stuff_hold_active;

    logic [1:0]  next_rx_fsm_state;
    logic [15:0] next_rx_phase_cnt;
    logic        next_rx_h1, next_rx_mid, next_rx_h2;
    logic        next_rx_line_err;

    logic [2:0]  next_rx_stuff_cnt;
    logic        next_rx_last_bit, next_rx_expect_stuff, next_rx_expect_val;
    logic        next_rx_stuff_err;

    logic [7:0]  next_tx_bit_idx;
    logic        next_fault_armed;
    logic        next_fault_flip_pending;
    logic        next_skip_stuff_pending;
    logic        next_raw_invert;

    // Host-aligned universal 1-32b CRC output (TX optional all-ones invert)
    assign crc_val_out = (!crc_dir && crc_xorout_inv) ? ~crc_reg_q : crc_reg_q;

    // Per-core 3-bit RX expected residue preset LUT (0 FFs, 0 cross-die wires; BUG-42)
    logic [31:0] crc_exp_residue_w;
    always_comb begin : comb_crc_residue_lut
        case (crc_res_sel)
            3'b001:  crc_exp_residue_w = 32'h0000_0006; // USB-LS Token CRC-5
            3'b010:  crc_exp_residue_w = 32'h0000_B001; // USB-LS Data CRC-16
            3'b011:  crc_exp_residue_w = 32'h0000_F0B8; // HDLC / X.25 / PPP / CCITT CRC-16
            3'b100:  crc_exp_residue_w = 32'hDEBB_20E3; // 10BASE-T Ethernet / IEEE 802.3 CRC-32
            default: crc_exp_residue_w = 32'h0000_0000; // CAN-15, CAN-FD 17/21, I3C, BLE, FlexRay, or rx_crc_inv
        endcase
    end

    // Single unified 32-bit host-aligned CRC Shannon step unit
    wire [31:0] crc_base_w   = crc_reset_pulse ? cfg_crc_init : crc_reg_q;
    wire        crc_fb0_w    = crc_reflect ? crc_base_w[0] : crc_base_w[31];
    wire [31:0] crc_shf_w    = crc_reflect ? {1'b0, crc_base_w[31:1]} : {crc_base_w[30:0], 1'b0};
    wire [31:0] crc_peff_w   = cfg_crc_poly;
    wire [31:0] crc_corrupt_bit_w = crc_reflect ? 32'h0000_0001 : 32'h8000_0000;
    wire        crc_rst_inline_w  = core_en && core_clk_en && !plse_hold && inline_ctrl_valid && inline_ctrl_val[0];

    // Precompute fault index comparison directly from FF state
    wire fault_idx_hit_pre_w = fault_cfg_wr_pulse
                               ? (cfg_fault_cfg[7] && (fault_bit_idx == 8'd0))
                               : (ext_fault_arm ? (fault_bit_idx == 8'd0)
                                                : (fault_armed_q && (tx_bit_idx_q == fault_bit_idx)));

    // Pure-FF / cfg_bit_clks hold handshake + shared bit_phase increment/compare
    wire [15:0] bit_phase_p1 = bit_phase_cnt + 16'd1;
    wire        bit_lt_end   = (bit_phase_cnt < bit_end_thresh);
    wire        bit_at_end   = active_tx && !bit_lt_end;
    wire        stuff_launch = core_en && bit_at_end && stuffed_pending;
    wire        stuff_done   = core_en && bit_at_end && stuff_hold_active && !stuffed_pending;

    always_comb begin : comb_plse_hold
        plse_hold = core_en && (stuff_launch || (stuff_hold_active && !stuff_done));
    end

    // RX input wire selection + adaptive 25% / 50% / 75% sampling + CDR edge resync
    logic rx_wire_filt;
    always_comb begin : comb_rx_mux
        case (rx_pin_sel)
            4'd0:    rx_wire_filt = pin_in_filt[0];
            4'd1:    rx_wire_filt = pin_in_filt[1];
            4'd2:    rx_wire_filt = pin_in_filt[2];
            4'd3:    rx_wire_filt = pin_in_filt[3];
            4'd4:    rx_wire_filt = pin_in_filt[4];
            4'd5:    rx_wire_filt = pin_in_filt[5];
            4'd6:    rx_wire_filt = pin_in_filt[6];
            4'd7:    rx_wire_filt = pin_in_filt[7];
            4'd8:    rx_wire_filt = pin_in_filt[19];
            4'd9:    rx_wire_filt = pin_in_filt[20];
            4'd10:   rx_wire_filt = pin_in_filt[21];
            4'd11:   rx_wire_filt = pin_in_filt[22];
            4'd12:   rx_wire_filt = pin_in_filt[23];
            4'd13:   rx_wire_filt = peer_tx_in;
            default: rx_wire_filt = 1'b0;
        endcase
    end

    wire [15:0] rx_q1_pt   = eff_bit_clks >> 2;
    wire [15:0] rx_mid_pt  = eff_bit_clks >> 1;
    wire [15:0] rx_q3_pt   = (eff_bit_clks >> 1) + (eff_bit_clks >> 2);
    wire [16:0] rx_idle_thresh_17 = {1'b0, eff_bit_clks} + {3'b0, eff_bit_clks[15:2]};
    wire [15:0] rx_idle_thresh    = (rx_idle_thresh_17 > 17'h0FFFF) ? 16'hFFFF : rx_idle_thresh_17[15:0];

    wire rx_rise     = rx_cdr_armed_q && !prev_rx_wire_q &&  rx_wire_filt;
    wire rx_fall     = rx_cdr_armed_q &&  prev_rx_wire_q && !rx_wire_filt;
    wire rx_any      = rx_cdr_armed_q && (prev_rx_wire_q != rx_wire_filt);
    wire rx_edge_raw = (cdr_edge_mode == 2'b01) ? rx_rise :
                       (cdr_edge_mode == 2'b10) ? rx_fall : rx_any;
    wire in_mid_win  = (rx_phase_cnt > rx_q1_pt) && (rx_phase_cnt <= rx_q3_pt);
    wire rx_is_idle  = (rx_phase_cnt >= rx_idle_thresh);
    wire cdr_edge_qual = !half_bit_en ? rx_edge_raw :
                         (cdr_edge_mode == 2'b11) ? (rx_edge_raw && (!in_mid_win || rx_is_idle)) :
                                                    (rx_edge_raw && ( in_mid_win || rx_is_idle));
    assign cdr_resync_pulse_out = core_en && cfg_cdr_en && cdr_edge_qual;

    wire        eff_rx_h1  = (rx_phase_cnt == rx_q1_pt)  ? rx_wire_filt : rx_h1_q;
    wire        eff_rx_mid = (cfg_cdr_en && !half_bit_en)
                             ? rx_wire_filt
                             : ((rx_phase_cnt == rx_mid_pt) ? rx_wire_filt : rx_mid_q);
    wire        eff_rx_h2  = (rx_phase_cnt == rx_q3_pt)  ? rx_wire_filt : rx_h2_q;

    wire [3:0] rx_lut_idx   = half_bit_en ? {rx_fsm_state, eff_rx_h2, eff_rx_h1}
                                          : {rx_fsm_state, eff_rx_mid, eff_rx_mid};
    wire [4:0] rx_lut_entry = rx_fsm_lut[rx_lut_idx];

    wire rx_in_base_bit = (in_base < 5'd24) ? pin_in_filt[in_base] : 1'b0;
    wire rx_pre_bit     = rx_fsm_en ? rx_lut_entry[2] : rx_in_base_bit;
    wire rx_pre_valid   = rx_fsm_en ? rx_lut_entry[3] : 1'b1;
    wire destuff_active = cfg_rx_destuff_en && (stuff_n != 3'd0);

    assign rx_en_out        = rx_fsm_en || cfg_rx_destuff_en;
    assign rx_bit_out       = rx_pre_bit;
    assign rx_valid_out     = (destuff_active && rx_expect_stuff) ? 1'b0 : rx_pre_valid;
    assign line_err_out     = rx_line_err_q;
    assign stuff_err_out    = rx_stuff_err_q;
    assign crc_mismatch_out = crc_mismatch_q;

    // Decoupled RX sample strobes: RX CRC / valid-symbol path does not loop through plse_rx_valid -> pe_core
    wire rx_sample_en_eff   = rx_sample_en && (!rx_push_blk || !rx_valid_out);
    wire rx_crc_sample_en_w = rx_sample_en && !rx_push_blk && rx_valid_out;

    always_comb begin : comb_plse
        logic        crc_in_bit;
        logic [31:0] crc_step_w;
        logic        accept_en;
        logic        accept_bit;
        logic        accept_is_stuffed;
        logic [5:0]  tx_entry;
        logic [1:0]  h1_sym;
        logic        sym_p, sym_n, sym_oe;
        logic [7:0]  cur_tx_bit_idx;
        logic        cur_fault_armed;
        logic        cur_flip_pending;
        logic        cur_skip_pending;
        logic        fault_idx_hit;
        logic        fault_mode_trig;
        logic        fault_do_invert;
        logic        fault_do_corrupt;
        logic        fault_skip_arm_now;
        logic        fsm_tx_bit;
        logic        skip_stuff_eff;

        cur_tx_bit_idx   = (fault_cfg_wr_pulse || ext_fault_arm) ? 8'd0 : tx_bit_idx_q;
        cur_fault_armed  = fault_cfg_wr_pulse ? cfg_fault_cfg[7] : (ext_fault_arm ? 1'b1 : fault_armed_q);
        cur_flip_pending = fault_cfg_wr_pulse ? 1'b0             : fault_flip_pending_q;
        cur_skip_pending = (fault_cfg_wr_pulse || plse_cfg_wr_pulse) ? 1'b0 : skip_stuff_pending_q;

        next_crc_en            = crc_en_reg;
        next_rx_crc_inv        = rx_crc_inv_q;
        next_crc_val           = crc_reg_q;
        next_crc_mismatch      = crc_mismatch_q;
        next_tx_fsm_state      = tx_fsm_state;
        next_cur_sym_h2        = cur_sym_h2_q;
        next_stuff_cnt         = stuff_cnt;
        next_last_bit          = last_bit;
        next_active_tx         = active_tx;
        next_force_raw         = force_raw;
        next_tx_p              = tx_p;
        next_tx_n              = tx_n;
        next_tx_oe             = tx_oe;
        next_bit_phase_cnt     = bit_phase_cnt;
        next_stuffed_pending   = stuffed_pending;
        next_stuffed_bit_val   = stuffed_bit_val;
        next_stuff_hold_active = stuff_hold_active;

        next_rx_fsm_state      = rx_fsm_state;
        next_rx_phase_cnt      = rx_phase_cnt;
        next_rx_h1             = rx_h1_q;
        next_rx_mid            = rx_mid_q;
        next_rx_h2             = rx_h2_q;
        next_rx_line_err       = rx_line_err_q;

        next_rx_stuff_cnt      = rx_stuff_cnt;
        next_rx_last_bit       = rx_last_bit;
        next_rx_expect_stuff   = rx_expect_stuff;
        next_rx_expect_val     = rx_expect_val;
        next_rx_stuff_err      = rx_stuff_err_q;

        next_tx_bit_idx         = cur_tx_bit_idx;
        next_fault_armed        = cur_fault_armed;
        next_fault_flip_pending = cur_flip_pending;
        next_skip_stuff_pending = cur_skip_pending;
        next_raw_invert         = fault_cfg_wr_pulse ? 1'b0 : raw_invert_q;

        accept_en          = 1'b0;
        accept_bit         = 1'b0;
        accept_is_stuffed  = 1'b0;
        crc_in_bit         = 1'b0;
        crc_step_w         = 32'd0;
        tx_entry           = 6'd0;
        h1_sym             = SYM_0;
        sym_p              = 1'b0;
        sym_n              = 1'b0;
        sym_oe             = 1'b1;
        fault_idx_hit      = 1'b0;
        fault_mode_trig    = 1'b0;
        fault_do_invert    = 1'b0;
        fault_do_corrupt   = 1'b0;
        fault_skip_arm_now = 1'b0;
        fsm_tx_bit         = 1'b0;
        skip_stuff_eff     = 1'b0;

        // SPI register sync pulses
        if (plse_cfg_wr_pulse) begin
            next_tx_fsm_state      = init_state;
            next_cur_sym_h2        = SYM_0;
            next_stuff_cnt         = 3'd0;
            next_last_bit          = 1'b0;
            next_stuffed_pending   = 1'b0;
            next_stuff_hold_active = 1'b0;
            next_rx_fsm_state      = rx_init_st;
            next_rx_phase_cnt      = 16'd0;
            next_rx_h1             = 1'b0;
            next_rx_mid            = 1'b0;
            next_rx_h2             = 1'b0;
            next_rx_line_err       = 1'b0;
            next_rx_stuff_cnt      = 3'd0;
            next_rx_last_bit       = 1'b0;
            next_rx_expect_stuff   = 1'b0;
            next_rx_expect_val     = 1'b0;
            next_rx_stuff_err      = 1'b0;
        end
        if (crc_ctrl_wr_pulse) begin
            next_crc_en     = cfg_crc_ctrl[4];
            next_rx_crc_inv = 1'b0;
        end
        if (crc_reset_pulse) begin
            next_crc_val    = cfg_crc_init;
            next_rx_crc_inv = 1'b0;
        end

        if (core_en) begin
            // 1. Sub-bit TX line coder tick (second half-bit transition when half_bit_en=1)
            if (active_tx) begin
                next_bit_phase_cnt = bit_lt_end ? bit_phase_p1 : bit_phase_cnt;
                if (half_bit_en && tx_half_m1_en && (bit_phase_p1 == {1'b0, cfg_bit_clks[15:1]})) begin
                    decode_tx_sym(cur_sym_h2_q, diff_out, sym_p, sym_n, sym_oe);
                    next_tx_p  = sym_p;
                    next_tx_n  = sym_n;
                    next_tx_oe = sym_oe;
                end
            end

            // 2. Autonomous stuffed-bit launch / completion
            if (stuff_launch) begin
                next_stuffed_pending   = 1'b0;
                next_stuff_hold_active = 1'b1;
                accept_en              = 1'b1;
                accept_bit             = stuffed_bit_val;
                accept_is_stuffed      = 1'b1;
            end else if (stuff_done) begin
                next_stuff_hold_active = 1'b0;
            end

            // 3. RX adaptive bit-cell sampler, CDR phase anchor, FSM, destuffer & RX CRC
            if (rx_fsm_en || cfg_cdr_en) begin
                if (rx_fsm_en) begin
                    if (rx_phase_cnt == rx_q1_pt)  next_rx_h1  = rx_wire_filt;
                    if (rx_phase_cnt == rx_mid_pt) next_rx_mid = rx_wire_filt;
                    if (rx_phase_cnt == rx_q3_pt)  next_rx_h2  = rx_wire_filt;
                end

                if (cdr_resync_pulse_out) begin
                    if (half_bit_en && (cdr_edge_mode != 2'b11)) begin
                        next_rx_phase_cnt = rx_mid_pt + 16'd1;
                    end else begin
                        next_rx_phase_cnt = 16'd1;
                    end
                end else if (rx_sample_en_eff) begin
                    next_rx_phase_cnt = 16'd0;
                end else begin
                    next_rx_phase_cnt = (!rx_is_idle) ? (rx_phase_cnt + 16'd1) : rx_phase_cnt;
                end
            end

            // Process inline PLSE control BEFORE RX CRC step when SET PLSE executes on a cycle
            if (core_clk_en && !plse_hold && inline_ctrl_valid) begin
                if (inline_ctrl_val[0]) begin
                    next_crc_val  = cfg_crc_init;
                end
                next_crc_en     = inline_ctrl_val[1];
                next_rx_crc_inv = inline_ctrl_val[4];
                if (inline_ctrl_val[2]) begin
                    next_force_raw         = 1'b1;
                    next_active_tx         = 1'b0;
                    next_stuff_cnt         = 3'd0;
                    next_stuffed_pending   = 1'b0;
                    next_stuff_hold_active = 1'b0;
                    next_tx_p              = 1'b0;
                    next_tx_n              = 1'b0;
                    next_tx_oe             = 1'b1;
                    next_tx_fsm_state      = init_state;
                    next_raw_invert        = 1'b0;
                end
                if (inline_ctrl_val[3]) begin
                    next_rx_fsm_state    = rx_init_st;
                    next_rx_phase_cnt    = 16'd0;
                    next_rx_h1           = 1'b0;
                    next_rx_mid          = 1'b0;
                    next_rx_h2           = 1'b0;
                    next_rx_line_err     = 1'b0;
                    next_rx_stuff_cnt    = 3'd0;
                    next_rx_last_bit     = 1'b0;
                    next_rx_expect_stuff = 1'b0;
                    next_rx_expect_val   = 1'b0;
                    next_rx_stuff_err    = 1'b0;
                end
            end

            // RX sample processing (FSM state advance, destuffing, and RX CRC tap)
            if (rx_sample_en_eff) begin
                if (rx_fsm_en) begin
                    next_rx_fsm_state = rx_lut_entry[1:0];
                    if (rx_lut_entry[4]) begin
                        next_rx_line_err = 1'b1;
                    end
                end

                if (destuff_active && rx_pre_valid) begin
                    if (rx_expect_stuff) begin
                        if (rx_pre_bit != rx_expect_val) begin
                            next_rx_stuff_err = 1'b1;
                        end
                        next_rx_expect_stuff = 1'b0;
                        if (!stuff_pol) begin
                            next_rx_stuff_cnt = 3'd0;
                        end else begin
                            next_rx_stuff_cnt = 3'd1;
                            next_rx_last_bit  = rx_pre_bit;
                        end
                    end else begin
                        if (!stuff_pol) begin
                            if (rx_pre_bit) begin
                                if ((rx_stuff_cnt + 3'd1) >= stuff_n) begin
                                    next_rx_expect_stuff = 1'b1;
                                    next_rx_expect_val   = 1'b0;
                                    next_rx_stuff_cnt    = 3'd0;
                                end else begin
                                    next_rx_stuff_cnt = rx_stuff_cnt + 3'd1;
                                end
                            end else begin
                                next_rx_stuff_cnt = 3'd0;
                            end
                        end else begin
                            if ((rx_stuff_cnt == 3'd0) || (rx_pre_bit != rx_last_bit)) begin
                                next_rx_stuff_cnt = 3'd1;
                                next_rx_last_bit  = rx_pre_bit;
                            end else if ((rx_stuff_cnt + 3'd1) >= stuff_n) begin
                                next_rx_expect_stuff = 1'b1;
                                next_rx_expect_val   = rx_pre_bit ^ 1'b1;
                                next_rx_stuff_cnt    = 3'd0;
                            end else begin
                                next_rx_stuff_cnt = rx_stuff_cnt + 3'd1;
                            end
                        end
                    end
                end
            end
            // 4. Process core TX instruction side effects & INJ_CTRL when not held
            if (core_clk_en && !plse_hold) begin
                if (inj_ctrl_valid) begin
                    case (inj_ctrl_cmd)
                        3'b000: begin // DISARM
                            next_fault_armed        = 1'b0;
                            next_tx_bit_idx         = 8'd0;
                            next_fault_flip_pending = 1'b0;
                            next_skip_stuff_pending = 1'b0;
                        end
                        3'b001: begin // ARM_1SHOT
                            next_fault_armed = 1'b1;
                            next_tx_bit_idx  = 8'd0;
                        end
                        3'b011: begin // FLIP_NEXT_BIT
                            next_fault_flip_pending = 1'b1;
                        end
                        default: ; // 010 RSV (no-op) & unused
                    endcase
                end

                if (set_bypass_valid) begin
                    next_raw_invert = 1'b0;
                end
                if (set_bypass_valid && shaping_active) begin
                    next_force_raw         = 1'b1;
                    next_active_tx         = 1'b0;
                    next_stuff_cnt         = 3'd0;
                    next_stuffed_pending   = 1'b0;
                    next_stuff_hold_active = 1'b0;
                    next_tx_oe             = 1'b1;
                    next_tx_fsm_state      = init_state;
                    if (diff_out && (set_count > 4'd1) && (set_bypass_val == 2'b00)) begin
                        next_tx_p = 1'b0;
                        next_tx_n = 1'b0;
                    end else begin
                        next_tx_p = set_bypass_val[0];
                        next_tx_n = (set_count > 4'd1) ? set_bypass_val[1] : (diff_out ? ~set_bypass_val[0] : 1'b0);
                    end
                end

                if (tx_bit_valid) begin
                    fault_idx_hit      = fault_idx_hit_pre_w;
                    fault_mode_trig    = (fault_mode != 2'b00) && (fault_idx_hit || fault_arm_in);
                    fault_do_invert    = cur_flip_pending || (fault_mode_trig && (fault_mode == 2'b01));
                    fault_do_corrupt   = fault_mode_trig && (fault_mode == 2'b11);
                    fault_skip_arm_now = fault_mode_trig && (fault_mode == 2'b10);

                    if (fault_idx_hit) begin
                        next_fault_armed = 1'b0;
                    end
                    if (cur_flip_pending) begin
                        next_fault_flip_pending = 1'b0;
                    end
                    if (fault_skip_arm_now) begin
                        next_skip_stuff_pending = 1'b1;
                    end
                    next_tx_bit_idx = (cur_tx_bit_idx == 8'hFF) ? 8'hFF : (cur_tx_bit_idx + 8'd1);

                    if (shaping_active) begin
                        accept_en         = 1'b1;
                        accept_bit        = tx_bit_val;
                        accept_is_stuffed = 1'b0;
                        next_raw_invert   = 1'b0;
                    end else begin
                        next_raw_invert = fault_do_invert;
                    end
                end
            end

            // Single unified 32-bit CRC step unit (shared across RX, unshaped TX, and shaped TX)
            crc_in_bit = crc_dir ? (rx_pre_bit ^ next_rx_crc_inv) : (accept_en ? accept_bit : tx_bit_val);
            crc_step_w = crc_shf_w ^ ((crc_fb0_w ^ crc_in_bit) ? crc_peff_w : 32'd0);

            if (rx_crc_sample_en_w && next_crc_en && crc_dir) begin
                next_crc_val = crc_step_w;
            end else if (core_clk_en && !plse_hold && tx_bit_valid && !shaping_active) begin
                if (next_crc_en && !crc_dir) begin
                    next_crc_val = crc_step_w;
                end
                if (fault_do_corrupt && !crc_dir) begin
                    next_crc_val = next_crc_val ^ crc_corrupt_bit_w;
                end
            end

            // 5. Execute accept_tx_bit (from OUT PINS or stuffed-bit injector)
            if (accept_en) begin
                next_force_raw     = 1'b0;
                next_active_tx     = 1'b1;
                next_bit_phase_cnt = 16'd0;

                if (!accept_is_stuffed) begin
                    if (next_crc_en && !crc_dir) begin
                        next_crc_val = crc_step_w;
                    end
                    if (fault_do_corrupt && !crc_dir) begin
                        next_crc_val = next_crc_val ^ crc_corrupt_bit_w;
                    end
                end

                // Apply 1-bit wire inversion fault cleanly after CRC tap & bit-stuffer phase
                fsm_tx_bit = accept_is_stuffed ? accept_bit : (accept_bit ^ fault_do_invert);

                if (tx_fsm_en) begin
                    tx_entry           = tx_fsm_lut[{tx_fsm_state, fsm_tx_bit}];
                    next_tx_fsm_state  = tx_entry[1:0];
                    h1_sym             = tx_entry[3:2];
                    next_cur_sym_h2    = tx_entry[5:4];
                end else begin
                    h1_sym             = fsm_tx_bit ? SYM_1 : SYM_0;
                    next_cur_sym_h2    = h1_sym;
                end

                decode_tx_sym(h1_sym, diff_out, sym_p, sym_n, sym_oe);
                next_tx_p  = sym_p;
                next_tx_n  = sym_n;
                next_tx_oe = sym_oe;

                if (!accept_is_stuffed && (stuff_n != 3'd0)) begin
                    skip_stuff_eff = cur_skip_pending || fault_skip_arm_now;
                    if (!stuff_pol) begin
                        if (accept_bit) begin
                            if ((stuff_cnt + 3'd1) >= stuff_n) begin
                                if (skip_stuff_eff) begin
                                    next_stuffed_pending    = 1'b0;
                                    next_stuff_cnt          = 3'd0;
                                    next_skip_stuff_pending = 1'b0;
                                end else begin
                                    next_stuffed_pending = 1'b1;
                                    next_stuffed_bit_val = 1'b0;
                                    next_stuff_cnt       = 3'd0;
                                end
                            end else begin
                                next_stuff_cnt = stuff_cnt + 3'd1;
                            end
                        end else begin
                            next_stuff_cnt = 3'd0;
                        end
                    end else begin
                        if (stuff_cnt == 3'd0 || (accept_bit != last_bit)) begin
                            next_stuff_cnt = 3'd1;
                            next_last_bit  = accept_bit;
                        end else if ((stuff_cnt + 3'd1) >= stuff_n) begin
                            if (skip_stuff_eff) begin
                                next_stuffed_pending    = 1'b0;
                                next_stuff_cnt          = 3'd0;
                                next_skip_stuff_pending = 1'b0;
                            end else begin
                                next_stuffed_pending = 1'b1;
                                next_stuffed_bit_val = accept_bit ^ 1'b1;
                                next_last_bit        = accept_bit ^ 1'b1;
                                next_stuff_cnt       = 3'd1;
                            end
                        end else begin
                            next_stuff_cnt = stuff_cnt + 3'd1;
                        end
                    end
                end
            end
        end

        // S1: Sticky RX frame-end CRC verdict (latch ONLY on crc_en 1->0 in RX mode).
        // BUG-38b / BUG-41 / BUG-42: Compare pure FFs crc_reg_q (pre-reset final value) vs per-core
        // constant residue preset LUT; frame-end verdict wins over same-cycle CRC reset (SET PLSE[0],
        // PLSE_CRC_CTRL[6], or PLSE_CRC_INIT write), and clear applies on non-frame-end cycles.
        if (crc_dir && crc_en_reg && !next_crc_en) begin
            next_crc_mismatch = (crc_reg_q != crc_exp_residue_w) ? 1'b1 : crc_mismatch_q;
        end else if (!crc_dir || crc_reset_pulse || crc_rst_inline_w) begin
            next_crc_mismatch = 1'b0;
        end
    end

    // Separate always_comb blocks for registered loopback vs next-state pad FFs (avoids false loops)
    wire [23:0] plse_mask_24    = (out_base < 5'd24) ? (24'd1 << out_base) : 24'd0;
    wire [23:0] plse_mask_p1_24 = {plse_mask_24[22:0], 1'b0};
    wire [7:0]  core_reg_oe_8   = core_oe_val[7:0] & (core_oe_mask[7:0] | core_out_mask[7:0]);
    wire [7:0]  ovr_oe_reg_8    = plse_mask_24[7:0] | (diff_out ? plse_mask_p1_24[7:0] : 8'd0);

    // Direct 1-bit registered loopback output on out_base (avoids 24-bit barrel-shift + 24:1 mux across chip)
    assign tx_pin_reg_out = (shaping_active && (active_tx || force_raw))
                          ? tx_p
                          : ((out_base < 5'd24) ? (raw_invert_q ^ core_out_val[out_base]) : 1'b0);

    assign eff_reg_oe_val = (shaping_active && (active_tx || force_raw))
                          ? (tx_oe ? (core_reg_oe_8 | ovr_oe_reg_8) : (core_reg_oe_8 & ~ovr_oe_reg_8))
                          : core_reg_oe_8;

    always_comb begin : comb_eff_reg_pins
        logic [23:0] ovr_mask;
        ovr_mask = plse_mask_24 | (diff_out ? plse_mask_p1_24 : 24'd0);
        if (shaping_active && (active_tx || force_raw)) begin
            eff_reg_out_mask = core_out_mask | ovr_mask;
            eff_reg_out_val  = (core_out_val & ~ovr_mask)
                             | (tx_p ? plse_mask_24 : 24'd0)
                             | ((diff_out && tx_n) ? plse_mask_p1_24 : 24'd0);
        end else begin
            eff_reg_out_mask = core_out_mask;
            eff_reg_out_val  = raw_invert_q ? (core_out_val ^ plse_mask_24) : core_out_val;
        end
    end

    always_comb begin : comb_eff_next_pins
        logic [23:0] ovr_mask;
        logic [23:0] ovr_oe_mask;
        ovr_mask    = plse_mask_24 | (diff_out ? plse_mask_p1_24 : 24'd0);
        ovr_oe_mask = {16'd0, ovr_mask[7:0]};
        if (shaping_active && (next_active_tx || next_force_raw)) begin
            eff_next_out_mask = core_next_out_mask | ovr_mask;
            eff_next_out_val  = (core_next_out_val & ~ovr_mask)
                              | (next_tx_p ? plse_mask_24 : 24'd0)
                              | ((diff_out && next_tx_n) ? plse_mask_p1_24 : 24'd0);
            eff_next_oe_mask  = core_next_oe_mask | ovr_oe_mask;
            eff_next_oe_val   = next_tx_oe
                              ? (core_next_oe_val | ovr_oe_mask)
                              : (core_next_oe_val & ~ovr_oe_mask);
        end else begin
            eff_next_out_mask = core_next_out_mask;
            eff_next_out_val  = next_raw_invert ? (core_next_out_val ^ plse_mask_24) : core_next_out_val;
            eff_next_oe_mask  = core_next_oe_mask;
            eff_next_oe_val   = core_next_oe_val;
        end
    end

    wire sw_rst_eff = ena && sw_rst;

    integer fi;
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            crc_mismatch_q       <= 1'b0;
            crc_en_reg           <= 1'b0;
            rx_crc_inv_q         <= 1'b0;
            cur_sym_h2_q         <= SYM_0;
            stuff_cnt            <= 3'd0;
            last_bit             <= 1'b0;
            active_tx            <= 1'b0;
            force_raw            <= 1'b0;
            tx_p                 <= 1'b0;
            tx_oe_raw_q          <= 1'b0;
            bit_phase_cnt        <= 16'd0;
            stuffed_pending      <= 1'b0;
            stuffed_bit_val      <= 1'b0;
            stuff_hold_active    <= 1'b0;
            rx_phase_cnt         <= 16'd0;
            rx_h1_q              <= 1'b0;
            rx_mid_q             <= 1'b0;
            rx_h2_q              <= 1'b0;
            rx_line_err_q        <= 1'b0;
            prev_rx_wire_q       <= 1'b0;
            rx_cdr_armed_q       <= 1'b0;
            rx_stuff_cnt         <= 3'd0;
            rx_last_bit          <= 1'b0;
            rx_expect_stuff      <= 1'b0;
            rx_expect_val        <= 1'b0;
            rx_stuff_err_q       <= 1'b0;
            tx_bit_idx_q         <= 8'd0;
            fault_armed_q        <= 1'b0;
            fault_flip_pending_q <= 1'b0;
            skip_stuff_pending_q <= 1'b0;
            raw_invert_q         <= 1'b0;
            filt_reg_low         <= 8'd0;
            filt_reg_high        <= 5'd0;
            for (fi = 0; fi < 8; fi = fi + 1) filt_hist_low[fi]  <= 4'd0;
            for (fi = 0; fi < 5; fi = fi + 1) filt_hist_high[fi] <= 4'd0;
        end else if (sw_rst_eff) begin
            crc_mismatch_q       <= 1'b0;
            crc_en_reg           <= 1'b0;
            rx_crc_inv_q         <= 1'b0;
            cur_sym_h2_q         <= SYM_0;
            stuff_cnt            <= 3'd0;
            last_bit             <= 1'b0;
            active_tx            <= 1'b0;
            force_raw            <= 1'b0;
            tx_p                 <= 1'b0;
            tx_oe_raw_q          <= 1'b0;
            bit_phase_cnt        <= 16'd0;
            stuffed_pending      <= 1'b0;
            stuffed_bit_val      <= 1'b0;
            stuff_hold_active    <= 1'b0;
            rx_phase_cnt         <= 16'd0;
            rx_h1_q              <= 1'b0;
            rx_mid_q             <= 1'b0;
            rx_h2_q              <= 1'b0;
            rx_line_err_q        <= 1'b0;
            prev_rx_wire_q       <= 1'b0;
            rx_cdr_armed_q       <= 1'b0;
            rx_stuff_cnt         <= 3'd0;
            rx_last_bit          <= 1'b0;
            rx_expect_stuff      <= 1'b0;
            rx_expect_val        <= 1'b0;
            rx_stuff_err_q       <= 1'b0;
            tx_bit_idx_q         <= 8'd0;
            fault_armed_q        <= cfg_fault_cfg[7];
            fault_flip_pending_q <= 1'b0;
            skip_stuff_pending_q <= 1'b0;
            raw_invert_q         <= 1'b0;
            filt_reg_low         <= 8'd0;
            filt_reg_high        <= 5'd0;
            for (fi = 0; fi < 8; fi = fi + 1) filt_hist_low[fi]  <= 4'd0;
            for (fi = 0; fi < 5; fi = fi + 1) filt_hist_high[fi] <= 4'd0;
        end else if (ena) begin
            crc_mismatch_q       <= next_crc_mismatch;
            crc_en_reg           <= next_crc_en;
            rx_crc_inv_q         <= next_rx_crc_inv;
            cur_sym_h2_q         <= next_cur_sym_h2;
            stuff_cnt            <= next_stuff_cnt;
            last_bit             <= next_last_bit;
            active_tx            <= next_active_tx;
            force_raw            <= next_force_raw;
            tx_p                 <= next_tx_p;
            tx_oe_raw_q          <= ~next_tx_oe;
            bit_phase_cnt        <= next_bit_phase_cnt;
            stuffed_pending      <= next_stuffed_pending;
            stuffed_bit_val      <= next_stuffed_bit_val;
            stuff_hold_active    <= next_stuff_hold_active;
            rx_phase_cnt         <= next_rx_phase_cnt;
            rx_h1_q              <= next_rx_h1;
            rx_mid_q             <= next_rx_mid;
            rx_h2_q              <= next_rx_h2;
            rx_line_err_q        <= next_rx_line_err;
            rx_stuff_cnt         <= next_rx_stuff_cnt;
            rx_last_bit          <= next_rx_last_bit;
            rx_expect_stuff      <= next_rx_expect_stuff;
            rx_expect_val        <= next_rx_expect_val;
            rx_stuff_err_q       <= next_rx_stuff_err;
            tx_bit_idx_q         <= next_tx_bit_idx;
            fault_armed_q        <= next_fault_armed;
            fault_flip_pending_q <= next_fault_flip_pending;
            skip_stuff_pending_q <= next_skip_stuff_pending;
            raw_invert_q         <= next_raw_invert;

            if (core_en) begin
                prev_rx_wire_q <= rx_wire_filt;
                rx_cdr_armed_q <= plse_cfg_wr_pulse ? 1'b0 : 1'b1;
                for (fi = 0; fi < 8; fi = fi + 1) begin
                    filt_hist_low[fi] <= {filt_hist_low[fi][2:0], pin_in_raw[fi]};
                    filt_reg_low[fi]  <= next_filt_low[fi];
                end
                for (fi = 0; fi < 5; fi = fi + 1) begin
                    filt_hist_high[fi] <= {filt_hist_high[fi][2:0], pin_in_raw[19 + fi]};
                    filt_reg_high[fi]  <= next_filt_high[fi];
                end
            end else begin
                rx_cdr_armed_q <= 1'b0;
            end
        end
    end

    // Dynamic reset values (37 FFs) stay synchronous to avoid unmapped $_DFF_PN1_
    always_ff @(posedge clk) begin
        if (!rst_n || sw_rst_eff) begin
            crc_reg_q    <= cfg_crc_init;
            tx_fsm_state <= init_state;
            tx_n         <= diff_out ? 1'b1 : 1'b0;
            rx_fsm_state <= rx_init_st;
        end else if (ena) begin
            crc_reg_q    <= next_crc_val;
            tx_fsm_state <= next_tx_fsm_state;
            tx_n         <= next_tx_n;
            rx_fsm_state <= next_rx_fsm_state;
        end
    end

    wire _unused_plse = &{
        cfg_plse_cfg[15:14],
        cfg_crc_ctrl[6],
        cfg_fault_cfg[4:0],
        core_oe_mask[23:8],
        core_oe_val[23:8]
    };

`ifdef FORMAL
    pe_plse_formal u_formal_plse (
        .clk                  (clk),
        .rst_n                (rst_n),
        .ena                  (ena),
        .core_en              (core_en),
        .sw_rst               (sw_rst_eff),
        .cfg_plse_cfg         (cfg_plse_cfg),
        .plse_cfg_wr_pulse    (plse_cfg_wr_pulse),
        .cfg_bit_clks         (cfg_bit_clks),
        .cfg_rx_destuff_en    (cfg_rx_destuff_en),
        .cfg_filt_ctrl        (cfg_filt_ctrl),
        .cfg_pat_match        (cfg_pat_match),
        .pin_in_filt_low      (pin_in_filt[7:0]),
        .pat_status_out       (pat_status_out),
        .active_tx            (active_tx),
        .bit_phase_cnt        (bit_phase_cnt),
        .stuffed_pending      (stuffed_pending),
        .stuff_hold_active    (stuff_hold_active),
        .stuff_cnt            (stuff_cnt),
        .rx_line_err_q        (rx_line_err_q),
        .rx_stuff_cnt         (rx_stuff_cnt),
        .rx_expect_stuff      (rx_expect_stuff),
        .rx_stuff_err_q       (rx_stuff_err_q),
        .rx_valid_out         (rx_valid_out),
        .crc_mismatch_q       (crc_mismatch_q),
        .cdr_resync_pulse_out (cdr_resync_pulse_out),
        .fault_armed_q        (fault_armed_q),
        .fault_flip_pending_q (fault_flip_pending_q),
        .skip_stuff_pending_q (skip_stuff_pending_q),
        .plse_hold            (plse_hold)
    );
`endif

endmodule

`default_nettype wire
