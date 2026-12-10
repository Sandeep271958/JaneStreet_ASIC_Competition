`default_nettype none

/**
 * Universal Physical-Layer Shaper Engine (U-PLSE).
 *
 * Runtime-reconfigurable physical layer pipeline per micro-engine core:
 *   - Multi-Mode Line Coder: Direct, NRZI, NRZI_INV, Manchester (IEEE 802.3),
 *     Manchester (Thomas), Differential Manchester, Return-to-Zero (RZ), and
 *     complementary differential pair generation (DIFF_OUT).
 *   - Programmable Bit-Stuffer: N=1..7 with ones-only (USB/HDLC) or identical-
 *     polarity (CAN 2.0B) modes and autonomous plse_hold core stall.
 *   - Programmable 16-bit CRC/LFSR Engine: widths 5, 8, 15, 16 with reflection.
 *   - 2..5 stage digital majority/consensus deglitch filter on protocol inputs.
 */
module pe_plse (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        ena,
    input  wire        core_en,
    input  wire        sw_rst,

    // Configuration registers & SPI write pulses
    input  wire [7:0]  cfg_line_ctrl,     // [7]=diff_out, [6]=stuff_pol, [5:3]=stuff_n, [2:0]=line_mode
    input  wire        line_ctrl_wr_pulse,
    input  wire [15:0] cfg_crc_poly,
    input  wire [15:0] cfg_crc_init,
    input  wire [7:0]  cfg_crc_ctrl,      // [7]=dir, [5]=reflect, [4]=en, [3:0]=width (0/16,5,8,15)
    input  wire        crc_ctrl_wr_pulse,
    input  wire        crc_reset_pulse,
    input  wire [7:0]  cfg_filt_ctrl,     // [3]=se0_detect, [2:1]=depth, [0]=deglitch_en

    // Core handshaking
    input  wire        core_clk_en,
    input  wire [15:0] last_eff_div,
    input  wire        tx_bit_valid,
    input  wire        tx_bit_val,
    input  wire [3:0]  tx_delay,
    input  wire        set_bypass_valid,
    input  wire [1:0]  set_bypass_val,
    input  wire        inline_ctrl_valid,
    input  wire [4:0]  inline_ctrl_val,
    input  wire [4:0]  out_base,
    input  wire [3:0]  set_count,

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
    output logic       plse_hold,
    output logic [15:0] crc_val_out,
    output wire        se0_status_out,
    output logic [23:0] pin_in_filt,

    // Effective outputs after U-PLSE shaping (registered for loopback, next-state for pad FFs)
    output logic [23:0] eff_reg_out_mask,
    output logic [23:0] eff_reg_out_val,
    output logic [23:0] eff_next_out_mask,
    output logic [23:0] eff_next_out_val,
    output logic [23:0] eff_next_oe_mask,
    output logic [23:0] eff_next_oe_val
);

    localparam logic [2:0]
        MODE_DIRECT            = 3'b000,
        MODE_NRZI              = 3'b001,
        MODE_NRZI_INV          = 3'b010,
        MODE_MANCHESTER_IEEE   = 3'b011,
        MODE_MANCHESTER_THOMAS = 3'b100,
        MODE_DIFF_MANCHESTER   = 3'b101,
        MODE_RZ                = 3'b110;

    wire [2:0] line_mode   = cfg_line_ctrl[2:0];
    wire [2:0] stuff_n     = cfg_line_ctrl[5:3];
    wire       stuff_pol   = cfg_line_ctrl[6];
    wire       diff_out    = cfg_line_ctrl[7];

    wire [3:0] crc_width   = cfg_crc_ctrl[3:0];
    wire       crc_reflect = cfg_crc_ctrl[5];
    wire       crc_dir     = cfg_crc_ctrl[7];

    wire       deglitch_en  = cfg_filt_ctrl[0];
    wire [1:0] filter_depth = cfg_filt_ctrl[2:1];
    wire       se0_detect   = cfg_filt_ctrl[3];

    wire shaping_active = (line_mode != MODE_DIRECT) || (stuff_n != 3'd0) || diff_out;

    // -----------------------------------------------------------------------
    // 1. CRC/LFSR Helper Functions
    // -----------------------------------------------------------------------
    function automatic logic [15:0] get_crc_mask(input logic [3:0] w);
        case (w)
            4'd5:    get_crc_mask = 16'h001F;
            4'd8:    get_crc_mask = 16'h00FF;
            4'd15:   get_crc_mask = 16'h7FFF;
            default: get_crc_mask = 16'hFFFF;
        endcase
    endfunction

    function automatic logic [15:0] get_rpoly(input logic [15:0] poly, input logic [3:0] w);
        integer k;
        get_rpoly = 16'd0;
        case (w)
            4'd5:  for (k = 0; k < 5;  k = k + 1) get_rpoly[k] = poly[4  - k];
            4'd8:  for (k = 0; k < 8;  k = k + 1) get_rpoly[k] = poly[7  - k];
            4'd15: for (k = 0; k < 15; k = k + 1) get_rpoly[k] = poly[14 - k];
            default: for (k = 0; k < 16; k = k + 1) get_rpoly[k] = poly[15 - k];
        endcase
    endfunction

    function automatic logic [15:0] step_crc_fn(
        input logic [15:0] cur_crc,
        input logic        bit_in,
        input logic [15:0] poly,
        input logic [3:0]  w,
        input logic        reflect
    );
        logic [15:0] mask;
        logic [15:0] rpoly;
        logic        fb;
        mask = get_crc_mask(w);
        if (reflect) begin
            rpoly = get_rpoly(poly, w);
            fb    = cur_crc[0] ^ bit_in;
            step_crc_fn = ((cur_crc >> 1) & mask) ^ (fb ? rpoly : 16'd0);
        end else begin
            case (w)
                4'd5:    fb = cur_crc[4]  ^ bit_in;
                4'd8:    fb = cur_crc[7]  ^ bit_in;
                4'd15:   fb = cur_crc[14] ^ bit_in;
                default: fb = cur_crc[15] ^ bit_in;
            endcase
            step_crc_fn = ((cur_crc << 1) & mask) ^ (fb ? (poly & mask) : 16'd0);
        end
    endfunction

    // -----------------------------------------------------------------------
    // 2. Digital Deglitch Filter (uio[7:0] and ui_in[7:3] = 13 protocol inputs)
    // -----------------------------------------------------------------------
    // Precompute filter outcomes for 0 and 1 purely from FF state so the
    // combinational path from pin_in_raw[p] shrinks to a single 2:1 mux.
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
        logic [2:0] ones2, ones3, ones4;
        case (depth_sel)
            2'b00: begin
                val_if0 = hist4[0] ? prev_out : 1'b0;
                val_if1 = hist4[0] ? 1'b1     : prev_out;
            end
            2'b01: begin
                ones2   = {2'b0, hist4[0]} + {2'b0, hist4[1]};
                val_if0 = (ones2 >= 3'd2);
                val_if1 = (ones2 >= 3'd1);
            end
            2'b10: begin
                ones3   = {2'b0, hist4[0]} + {2'b0, hist4[1]} + {2'b0, hist4[2]};
                val_if0 = (ones3 >= 3'd3);
                val_if1 = (ones3 >= 3'd2);
            end
            2'b11: begin
                ones4   = {2'b0, hist4[0]} + {2'b0, hist4[1]} + {2'b0, hist4[2]} + {2'b0, hist4[3]};
                val_if0 = (ones4 >= 3'd3);
                val_if1 = (ones4 >= 3'd2);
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

    assign se0_status_out = se0_detect && !pin_in_filt[2] && !pin_in_filt[3];

    // -----------------------------------------------------------------------
    // 3. Shaper, Bit-Stuffer, Sub-bit Counter & CRC State Machine
    // -----------------------------------------------------------------------
    logic        crc_en_reg;
    logic        nrzi_state, dm_state;
    logic [2:0]  stuff_cnt;
    logic        last_bit;
    logic        active_tx, force_raw;
    logic        tx_p, tx_n;
    logic [15:0] bit_phase_cnt, bit_total_clks;
    // Deferred 16x5 multiplier operand registers (breaks combinational mul out of pe_core->pe_plse path)
    logic        mul_pending_q;
    logic [15:0] mul_div_q;
    logic [4:0]  mul_bt_q;
    logic        cur_raw_bit;
    logic        stuffed_pending, stuffed_bit_val;
    logic [4:0]  active_out_ticks, active_out_rem;
    logic [4:0]  hold_rem_ticks;
    logic [4:0]  last_bit_ticks, ticks_since_tx;
    logic        seen_first_bit, just_stuffed;

    // Next-state registers
    logic        next_crc_en;
    logic [15:0] next_crc_val;
    logic        next_nrzi, next_dm;
    logic [2:0]  next_stuff_cnt;
    logic        next_last_bit;
    logic        next_active_tx, next_force_raw;
    logic        next_tx_p, next_tx_n;
    logic [15:0] next_bit_phase_cnt, next_bit_total_clks;
    logic        next_mul_pending;
    logic [15:0] next_mul_div;
    logic [4:0]  next_mul_bt;
    logic        next_cur_raw_bit;
    logic        next_stuffed_pending, next_stuffed_bit_val;
    logic [4:0]  next_active_out_ticks, next_active_out_rem;
    logic [4:0]  next_hold_rem_ticks;
    logic [4:0]  next_last_bit_ticks, next_ticks_since_tx;
    logic        next_seen_first_bit, next_just_stuffed;

    // Precompute CRC next-values for bit=0/1 purely from registered state (Shannon expansion)
    wire [15:0] crc_mask_w   = get_crc_mask(crc_width);
    wire [15:0] crc_rpoly_w  = get_rpoly(cfg_crc_poly, crc_width);
    wire        crc_msb_w    = (crc_width == 4'd5)  ? crc_val_out[4]  :
                               (crc_width == 4'd8)  ? crc_val_out[7]  :
                               (crc_width == 4'd15) ? crc_val_out[14] : crc_val_out[15];
    wire        crc_fb0_w    = crc_reflect ? crc_val_out[0] : crc_msb_w;
    wire [15:0] crc_shf_w    = crc_reflect ? ((crc_val_out >> 1) & crc_mask_w) : ((crc_val_out << 1) & crc_mask_w);
    wire [15:0] crc_peff_w   = crc_reflect ? crc_rpoly_w : (cfg_crc_poly & crc_mask_w);
    wire [15:0] crc_step_0_w = crc_shf_w ^ (crc_fb0_w ? crc_peff_w : 16'd0);
    wire [15:0] crc_step_1_w = crc_shf_w ^ ((!crc_fb0_w) ? crc_peff_w : 16'd0);

    // Compute bit_total_clks on the cycle AFTER accept_en directly from registered operands
    wire [15:0] mul_prod_raw_w = mul_div_q * {11'd0, mul_bt_q};
    wire [15:0] mul_prod_nz_w  = (mul_prod_raw_w == 16'd0) ? 16'd1 : mul_prod_raw_w;
    wire [15:0] eff_total_clks = mul_pending_q ? mul_prod_nz_w : bit_total_clks;

    // Independent combinational hold computation (isolated from ena to eliminate input-delay cone)
    logic [4:0] new_out_rem_w;
    always_comb begin : comb_plse_hold
        new_out_rem_w = active_out_rem;
        plse_hold     = 1'b0;
        if (core_en && core_clk_en) begin
            if (active_out_rem != 5'd0) begin
                new_out_rem_w = active_out_rem - 5'd1;
            end
            if (new_out_rem_w == 5'd0) begin
                if (hold_rem_ticks != 5'd0 || stuffed_pending) begin
                    plse_hold = 1'b1;
                end
            end
        end
    end

    always_comb begin : comb_plse
        logic [15:0] crc_mask;
        logic        crc_was_reset;
        logic        accept_en;
        logic        accept_bit;
        logic        accept_is_stuffed;
        logic [4:0]  accept_bt;
        logic [15:0] half_pt;
        logic        first_half_p;
        logic        second_half_p;
        logic [15:0] eff_div_nz;
        logic [4:0]  bt;
        logic [4:0]  measured_bt;

        crc_mask      = crc_mask_w;
        crc_was_reset = 1'b0;
        eff_div_nz    = (last_eff_div == 16'd0) ? 16'd1 : last_eff_div;
        half_pt       = 16'd1;
        first_half_p  = 1'b0;
        second_half_p = tx_p;
        bt            = 5'd1;
        measured_bt   = 5'd1;

        next_crc_en           = crc_en_reg;
        next_crc_val          = crc_val_out;
        next_nrzi             = nrzi_state;
        next_dm               = dm_state;
        next_stuff_cnt        = stuff_cnt;
        next_last_bit         = last_bit;
        next_active_tx        = active_tx;
        next_force_raw        = force_raw;
        next_tx_p             = tx_p;
        next_tx_n             = tx_n;
        next_bit_phase_cnt    = bit_phase_cnt;
        next_bit_total_clks   = eff_total_clks;
        next_mul_pending      = 1'b0;
        next_mul_div          = mul_div_q;
        next_mul_bt           = mul_bt_q;
        next_cur_raw_bit      = cur_raw_bit;
        next_stuffed_pending  = stuffed_pending;
        next_stuffed_bit_val  = stuffed_bit_val;
        next_active_out_ticks = active_out_ticks;
        next_active_out_rem   = active_out_rem;
        next_hold_rem_ticks   = hold_rem_ticks;
        next_last_bit_ticks   = last_bit_ticks;
        next_ticks_since_tx   = ticks_since_tx;
        next_seen_first_bit   = seen_first_bit;
        next_just_stuffed     = just_stuffed;

        accept_en         = 1'b0;
        accept_bit        = 1'b0;
        accept_is_stuffed = 1'b0;
        accept_bt         = active_out_ticks;

        // SPI register sync pulses
        if (line_ctrl_wr_pulse) begin
            next_nrzi           = 1'b0;
            next_dm             = 1'b0;
            next_stuff_cnt      = 3'd0;
            next_last_bit       = 1'b0;
            next_last_bit_ticks = 5'd1;
            next_ticks_since_tx = 5'd0;
            next_seen_first_bit = 1'b0;
            next_just_stuffed   = 1'b0;
        end
        if (crc_ctrl_wr_pulse) begin
            next_crc_en = cfg_crc_ctrl[4];
        end
        if (crc_reset_pulse) begin
            next_crc_val  = cfg_crc_init & crc_mask;
            crc_was_reset = 1'b1;
        end

        if (core_en) begin
            // 1. Sub-bit line coder clock tick (Manchester / Diff Manchester / RZ)
            if (active_tx) begin
                next_bit_phase_cnt = bit_phase_cnt + 16'd1;
                half_pt = (eff_total_clks >> 1);
                if (half_pt == 16'd0) half_pt = 16'd1;
                if (next_bit_phase_cnt == half_pt) begin
                    case (line_mode)
                        MODE_MANCHESTER_IEEE:   second_half_p = cur_raw_bit ? 1'b1 : 1'b0;
                        MODE_MANCHESTER_THOMAS: second_half_p = cur_raw_bit ? 1'b0 : 1'b1;
                        MODE_DIFF_MANCHESTER: begin
                            if (!cur_raw_bit) next_dm = dm_state ^ 1'b1;
                            second_half_p = next_dm;
                        end
                        MODE_RZ: second_half_p = 1'b0;
                        default: second_half_p = tx_p;
                    endcase
                    if (line_mode == MODE_MANCHESTER_IEEE ||
                        line_mode == MODE_MANCHESTER_THOMAS ||
                        line_mode == MODE_DIFF_MANCHESTER ||
                        line_mode == MODE_RZ) begin
                        next_tx_p = second_half_p;
                        next_tx_n = diff_out ? ~second_half_p : 1'b0;
                    end
                end
            end

            // 2. Core bit boundary & autonomous bit-stuff hold
            if (core_clk_en) begin
                next_active_out_rem = new_out_rem_w;

                if (new_out_rem_w == 5'd0) begin
                    if (hold_rem_ticks != 5'd0) begin
                        next_hold_rem_ticks = hold_rem_ticks - 5'd1;
                    end else if (stuffed_pending) begin
                        next_stuffed_pending = 1'b0;
                        next_just_stuffed    = 1'b1;
                        next_hold_rem_ticks  = (active_out_ticks > 5'd0) ? (active_out_ticks - 5'd1) : 5'd0;
                        accept_en            = 1'b1;
                        accept_bit           = stuffed_bit_val;
                        accept_is_stuffed    = 1'b1;
                        accept_bt            = active_out_ticks;
                    end
                end

                if (!plse_hold && seen_first_bit && !just_stuffed) begin
                    next_ticks_since_tx = (ticks_since_tx >= 5'd16) ? 5'd16 : (ticks_since_tx + 5'd1);
                end

                // 3. Process core instruction side effects when not held
                if (!plse_hold) begin
                    if (inline_ctrl_valid) begin
                        if (inline_ctrl_val[0]) begin
                            next_crc_val  = cfg_crc_init & crc_mask;
                            crc_was_reset = 1'b1;
                        end
                        next_crc_en = inline_ctrl_val[1];
                        if (inline_ctrl_val[2]) begin
                            next_force_raw       = 1'b1;
                            next_active_tx       = 1'b0;
                            next_stuff_cnt       = 3'd0;
                            next_stuffed_pending = 1'b0;
                            next_hold_rem_ticks  = 5'd0;
                            next_last_bit_ticks  = 5'd1;
                            next_ticks_since_tx  = 5'd0;
                            next_seen_first_bit  = 1'b0;
                            next_just_stuffed    = 1'b0;
                            next_tx_p            = 1'b0;
                            next_tx_n            = 1'b0;
                            next_nrzi            = 1'b0;
                        end
                    end

                    if (set_bypass_valid && shaping_active) begin
                        next_force_raw       = 1'b1;
                        next_active_tx       = 1'b0;
                        next_stuff_cnt       = 3'd0;
                        next_stuffed_pending = 1'b0;
                        next_hold_rem_ticks  = 5'd0;
                        next_last_bit_ticks  = 5'd1;
                        next_ticks_since_tx  = 5'd0;
                        next_seen_first_bit  = 1'b0;
                        next_just_stuffed    = 1'b0;
                        if (diff_out && (set_count > 4'd1) && (set_bypass_val == 2'b00)) begin
                            next_tx_p = 1'b0;
                            next_tx_n = 1'b0;
                            next_nrzi = 1'b0;
                        end else begin
                            next_tx_p = set_bypass_val[0];
                            next_tx_n = (set_count > 4'd1) ? set_bypass_val[1] : (diff_out ? ~set_bypass_val[0] : 1'b0);
                            next_nrzi = set_bypass_val[0];
                        end
                    end

                    if (tx_bit_valid) begin
                        if (shaping_active) begin
                            bt = {1'b0, tx_delay} + 5'd1;
                            if (seen_first_bit && !just_stuffed && (next_ticks_since_tx != 5'd0)) begin
                                measured_bt = next_ticks_since_tx;
                            end else if (just_stuffed) begin
                                measured_bt = (last_bit_ticks > bt) ? last_bit_ticks : bt;
                            end else begin
                                measured_bt = bt;
                            end
                            next_last_bit_ticks   = measured_bt;
                            next_seen_first_bit   = 1'b1;
                            next_just_stuffed     = 1'b0;
                            next_ticks_since_tx   = 5'd0;
                            bt                    = (bt > measured_bt) ? bt : measured_bt;
                            next_active_out_ticks = bt;
                            next_active_out_rem   = bt;
                            accept_en             = 1'b1;
                            accept_bit            = tx_bit_val;
                            accept_is_stuffed     = 1'b0;
                            accept_bt             = bt;
                        end else if (next_crc_en && !crc_dir) begin
                            next_crc_val = crc_was_reset
                                ? step_crc_fn(next_crc_val, tx_bit_val, cfg_crc_poly, crc_width, crc_reflect)
                                : (tx_bit_val ? crc_step_1_w : crc_step_0_w);
                        end
                    end
                end
            end

            // 4. Execute accept_tx_bit (from OUT PINS or stuffed-bit injector)
            if (accept_en) begin
                next_force_raw     = 1'b0;
                next_active_tx     = 1'b1;
                next_cur_raw_bit   = accept_bit;
                next_mul_pending   = 1'b1;
                next_mul_div       = eff_div_nz;
                next_mul_bt        = (accept_bt == 5'd0) ? 5'd1 : accept_bt;
                next_bit_phase_cnt = 16'd0;

                if (!accept_is_stuffed && next_crc_en && !crc_dir) begin
                    next_crc_val = crc_was_reset
                        ? step_crc_fn(next_crc_val, accept_bit, cfg_crc_poly, crc_width, crc_reflect)
                        : (accept_bit ? crc_step_1_w : crc_step_0_w);
                end

                case (line_mode)
                    MODE_DIRECT: first_half_p = accept_bit;
                    MODE_NRZI: begin
                        if (!accept_bit) next_nrzi = nrzi_state ^ 1'b1;
                        first_half_p = next_nrzi;
                    end
                    MODE_NRZI_INV: begin
                        if (accept_bit) next_nrzi = nrzi_state ^ 1'b1;
                        first_half_p = next_nrzi;
                    end
                    MODE_MANCHESTER_IEEE:   first_half_p = accept_bit ? 1'b0 : 1'b1;
                    MODE_MANCHESTER_THOMAS: first_half_p = accept_bit ? 1'b1 : 1'b0;
                    MODE_DIFF_MANCHESTER: begin
                        next_dm      = dm_state ^ 1'b1;
                        first_half_p = next_dm;
                    end
                    MODE_RZ: first_half_p = accept_bit;
                    default: first_half_p = accept_bit;
                endcase

                next_tx_p = first_half_p;
                next_tx_n = diff_out ? ~first_half_p : 1'b0;

                if (!accept_is_stuffed && (stuff_n != 3'd0)) begin
                    if (!stuff_pol) begin
                        if (accept_bit) begin
                            if ((stuff_cnt + 3'd1) >= stuff_n) begin
                                next_stuffed_pending = 1'b1;
                                next_stuffed_bit_val = 1'b0;
                                next_stuff_cnt       = 3'd0;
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
                            next_stuffed_pending = 1'b1;
                            next_stuffed_bit_val = accept_bit ^ 1'b1;
                            next_last_bit        = accept_bit ^ 1'b1;
                            next_stuff_cnt       = 3'd1;
                        end else begin
                            next_stuff_cnt = stuff_cnt + 3'd1;
                        end
                    end
                end
            end
        end
    end

    // Separate always_comb blocks for registered loopback vs next-state pad FFs (avoids false loops)
    // Shared one-hot 24-pin masks avoid redundant adders and variable bit-select decoders.
    wire [23:0] plse_mask_24    = (out_base < 5'd24) ? (24'd1 << out_base) : 24'd0;
    wire [23:0] plse_mask_p1_24 = {plse_mask_24[22:0], 1'b0};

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
            eff_reg_out_val  = core_out_val;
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
            eff_next_oe_val   = core_next_oe_val  | ovr_oe_mask;
        end else begin
            eff_next_out_mask = core_next_out_mask;
            eff_next_out_val  = core_next_out_val;
            eff_next_oe_mask  = core_next_oe_mask;
            eff_next_oe_val   = core_next_oe_val;
        end
    end

    integer fi;
    always_ff @(posedge clk) begin
        if (!rst_n || sw_rst) begin
            crc_en_reg       <= 1'b0;
            crc_val_out      <= cfg_crc_init & crc_mask_w;
            nrzi_state       <= 1'b0;
            dm_state         <= 1'b0;
            stuff_cnt        <= 3'd0;
            last_bit         <= 1'b0;
            active_tx        <= 1'b0;
            force_raw        <= 1'b0;
            tx_p             <= 1'b0;
            tx_n             <= diff_out ? 1'b1 : 1'b0;
            bit_phase_cnt    <= 16'd0;
            bit_total_clks   <= 16'd1;
            mul_pending_q    <= 1'b0;
            mul_div_q        <= 16'd1;
            mul_bt_q         <= 5'd1;
            cur_raw_bit      <= 1'b0;
            stuffed_pending  <= 1'b0;
            stuffed_bit_val  <= 1'b0;
            active_out_ticks <= 5'd1;
            active_out_rem   <= 5'd0;
            hold_rem_ticks   <= 5'd0;
            last_bit_ticks   <= 5'd1;
            ticks_since_tx   <= 5'd0;
            seen_first_bit   <= 1'b0;
            just_stuffed     <= 1'b0;
            filt_reg_low     <= 8'd0;
            filt_reg_high    <= 5'd0;
            for (fi = 0; fi < 8; fi = fi + 1) filt_hist_low[fi]  <= 4'd0;
            for (fi = 0; fi < 5; fi = fi + 1) filt_hist_high[fi] <= 4'd0;
        end else if (ena) begin
            crc_en_reg       <= next_crc_en;
            crc_val_out      <= next_crc_val;
            nrzi_state       <= next_nrzi;
            dm_state         <= next_dm;
            stuff_cnt        <= next_stuff_cnt;
            last_bit         <= next_last_bit;
            active_tx        <= next_active_tx;
            force_raw        <= next_force_raw;
            tx_p             <= next_tx_p;
            tx_n             <= next_tx_n;
            bit_phase_cnt    <= next_bit_phase_cnt;
            bit_total_clks   <= next_bit_total_clks;
            mul_pending_q    <= next_mul_pending;
            mul_div_q        <= next_mul_div;
            mul_bt_q         <= next_mul_bt;
            cur_raw_bit      <= next_cur_raw_bit;
            stuffed_pending  <= next_stuffed_pending;
            stuffed_bit_val  <= next_stuffed_bit_val;
            active_out_ticks <= next_active_out_ticks;
            active_out_rem   <= next_active_out_rem;
            hold_rem_ticks   <= next_hold_rem_ticks;
            last_bit_ticks   <= next_last_bit_ticks;
            ticks_since_tx   <= next_ticks_since_tx;
            seen_first_bit   <= next_seen_first_bit;
            just_stuffed     <= next_just_stuffed;

            if (core_en) begin
                for (fi = 0; fi < 8; fi = fi + 1) begin
                    filt_hist_low[fi] <= {filt_hist_low[fi][2:0], pin_in_raw[fi]};
                    filt_reg_low[fi]  <= next_filt_low[fi];
                end
                for (fi = 0; fi < 5; fi = fi + 1) begin
                    filt_hist_high[fi] <= {filt_hist_high[fi][2:0], pin_in_raw[19 + fi]};
                    filt_reg_high[fi]  <= next_filt_high[fi];
                end
            end
        end else begin
            // Preserve synchronous SPI pulse sensitivity even while ena=0 and retire any pending mul
            mul_pending_q  <= 1'b0;
            bit_total_clks <= eff_total_clks;
            if (line_ctrl_wr_pulse) begin
                nrzi_state     <= 1'b0;
                dm_state       <= 1'b0;
                stuff_cnt      <= 3'd0;
                last_bit       <= 1'b0;
                last_bit_ticks <= 5'd1;
                ticks_since_tx <= 5'd0;
                seen_first_bit <= 1'b0;
                just_stuffed   <= 1'b0;
            end
            if (crc_ctrl_wr_pulse) begin
                crc_en_reg <= cfg_crc_ctrl[4];
            end
            if (crc_reset_pulse) begin
                crc_val_out <= cfg_crc_init & crc_mask_w;
            end
        end
    end

    wire _unused_plse = &{cfg_crc_ctrl[6], cfg_filt_ctrl[7:4], inline_ctrl_val[4:3], core_oe_mask, core_oe_val};

`ifdef FORMAL
    pe_plse_formal u_formal_plse (
        .clk                (clk),
        .rst_n              (rst_n),
        .ena                (ena),
        .core_en            (core_en),
        .sw_rst             (sw_rst),
        .cfg_line_ctrl      (cfg_line_ctrl),
        .line_ctrl_wr_pulse (line_ctrl_wr_pulse),
        .core_clk_en        (core_clk_en),
        .active_out_rem     (active_out_rem),
        .hold_rem_ticks     (hold_rem_ticks),
        .stuffed_pending    (stuffed_pending),
        .stuff_cnt          (stuff_cnt),
        .plse_hold          (plse_hold)
    );
`endif

endmodule

`default_nettype wire
