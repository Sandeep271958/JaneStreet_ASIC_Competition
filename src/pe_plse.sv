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
 *   - Programmable 16-bit CRC/LFSR Engine (`CRC-5/8/15/16` w/ reflection;
 *     expanded to TX+RX CRC-32 in S3 `T3.3`).
 *   - 2..5 stage digital majority/consensus deglitch filter on protocol inputs.
 */
module pe_plse (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        ena,
    input  wire        core_en,
    input  wire        sw_rst,

    // Configuration registers & SPI write pulses
    input  wire [15:0] cfg_plse_cfg,      // [0]=tx_fsm_en, [3:1]=stuff_n, [4]=stuff_pol, [5]=diff_out, [6]=rx_fsm_en, [7]=half_bit_en, [9:8]=init_state, [11:10]=cdr_edge_mode, [13:12]=rx_init_st
    input  wire        plse_cfg_wr_pulse,
    input  wire [15:0] cfg_bit_clks,      // Explicit system clocks per bit (0 clamps to 1)
    input  wire [15:0] cfg_crc_poly,
    input  wire [15:0] cfg_crc_init,
    input  wire [7:0]  cfg_crc_ctrl,      // [7]=dir, [5]=reflect, [4]=en, [3:0]=width (0/16,5,8,15)
    input  wire        crc_ctrl_wr_pulse,
    input  wire        crc_reset_pulse,
    input  wire [7:0]  cfg_filt_ctrl,     // [7:4]=rx_pin_sel, [3]=se0_detect, [2:1]=depth, [0]=deglitch_en

    // Loadable 4-state TX/RX Mealy FSM LUT port (`PLSE_FSM_PORT`)
    input  wire        fsm_wr_en,
    input  wire [4:0]  fsm_addr,
    input  wire [5:0]  fsm_wr_data,
    output logic [5:0] fsm_rdata,

    // Peer core loopback TX signal (selectable via rx_pin_sel = 4'd13)
    input  wire        peer_tx_in,

    // Core handshaking
    input  wire        core_clk_en,
    input  wire        tx_bit_valid,
    input  wire        tx_bit_val,
    input  wire        set_bypass_valid,
    input  wire [1:0]  set_bypass_val,
    input  wire        inline_ctrl_valid,
    input  wire [4:0]  inline_ctrl_val,
    input  wire [4:0]  out_base,
    input  wire [3:0]  set_count,
    input  wire        rx_sample_en,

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
    output wire        rx_en_out,
    output wire        rx_bit_out,
    output wire        rx_valid_out,
    output wire        line_err_out,

    // Effective outputs after U-PLSE shaping (registered for loopback, next-state for pad FFs)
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

    wire       tx_fsm_en   = cfg_plse_cfg[0];
    wire [2:0] stuff_n     = cfg_plse_cfg[3:1];
    wire       stuff_pol   = cfg_plse_cfg[4];
    wire       diff_out    = cfg_plse_cfg[5];
    wire       rx_fsm_en   = cfg_plse_cfg[6];
    wire       half_bit_en = cfg_plse_cfg[7];
    wire [1:0] init_state  = cfg_plse_cfg[9:8];
    wire [1:0] rx_init_st  = cfg_plse_cfg[13:12];

    wire [3:0] crc_width   = cfg_crc_ctrl[3:0];
    wire       crc_reflect = cfg_crc_ctrl[5];
    wire       crc_dir     = cfg_crc_ctrl[7];

    wire       deglitch_en  = cfg_filt_ctrl[0];
    wire [1:0] filter_depth = cfg_filt_ctrl[2:1];
    wire       se0_detect   = cfg_filt_ctrl[3];
    wire [3:0] rx_pin_sel   = cfg_filt_ctrl[7:4];

    wire shaping_active = tx_fsm_en || (stuff_n != 3'd0) || diff_out;

    wire [15:0] eff_bit_clks   = (cfg_bit_clks == 16'd0) ? 16'd1 : cfg_bit_clks;
    wire [15:0] bit_end_thresh = eff_bit_clks - 16'd1;
    wire [15:0] half_pt        = eff_bit_clks >> 1;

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
    // 3. Loadable 4-State TX (8 x 6b) & RX (16 x 5b) Mealy FSM LUTs
    // -----------------------------------------------------------------------
    // Reset ONLY on hardware !rst_n (persists cleanly across sw_rst!).
    logic [5:0] tx_fsm_lut [0:7];   // [5:4]=sym_h2, [3:2]=sym_h1, [1:0]=next_state
    logic [4:0] rx_fsm_lut [0:15];  // [4]=line_err, [3]=bit_valid, [2]=decoded_bit, [1:0]=next_state

    wire [3:0] rx_lut_rw_idx = {fsm_addr[4], fsm_addr[2:0]};

    always_ff @(posedge clk) begin
        integer li;
        if (!rst_n) begin
            for (li = 0; li < 4; li = li + 1) begin
                tx_fsm_lut[li * 2 + 0] <= {SYM_0, SYM_0, 2'd0};
                tx_fsm_lut[li * 2 + 1] <= {SYM_1, SYM_1, 2'd0};
            end
            for (li = 0; li < 4; li = li + 1) begin
                rx_fsm_lut[li * 4 + 0] <= 5'b0_1_0_00; // (h2=0, h1=0) -> valid 0
                rx_fsm_lut[li * 4 + 1] <= 5'b1_0_0_00; // (h2=0, h1=1) -> line_err
                rx_fsm_lut[li * 4 + 2] <= 5'b1_0_0_00; // (h2=1, h1=0) -> line_err
                rx_fsm_lut[li * 4 + 3] <= 5'b0_1_1_00; // (h2=1, h1=1) -> valid 1
            end
        end else if (ena && fsm_wr_en) begin
            if (fsm_addr < 5'd8) begin
                tx_fsm_lut[fsm_addr[2:0]] <= fsm_wr_data;
            end else if (fsm_addr < 5'd24) begin
                rx_fsm_lut[rx_lut_rw_idx] <= fsm_wr_data[4:0];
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
    // 4. Shaper, Bit-Stuffer, 4-State TX/RX FSM, Sub-Bit Counters & CRC
    // -----------------------------------------------------------------------
    logic        crc_en_reg;
    logic [1:0]  tx_fsm_state, cur_sym_h2_q;
    logic [2:0]  stuff_cnt;
    logic        last_bit;
    logic        active_tx, force_raw;
    logic        tx_p, tx_n, tx_oe;
    logic [15:0] bit_phase_cnt;
    logic        stuffed_pending, stuffed_bit_val;
    logic        stuff_hold_active;

    logic [1:0]  rx_fsm_state;
    logic [15:0] rx_phase_cnt;
    logic        rx_h1_q, rx_mid_q, rx_h2_q;
    logic        rx_line_err_q;

    // Next-state signals
    logic        next_crc_en;
    logic [15:0] next_crc_val;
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

    // Pure-FF / cfg_bit_clks hold handshake (isolated from ena and core_clk_en combinational loops)
    wire bit_at_end   = active_tx && (bit_phase_cnt >= bit_end_thresh);
    wire stuff_launch = core_en && bit_at_end && stuffed_pending;
    wire stuff_done   = core_en && bit_at_end && stuff_hold_active && !stuffed_pending;

    always_comb begin : comb_plse_hold
        plse_hold = core_en && (stuff_launch || (stuff_hold_active && !stuff_done));
    end

    // RX input wire selection + adaptive 25% / 50% / 75% sampling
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
    wire        eff_rx_h1  = (rx_phase_cnt == rx_q1_pt)  ? rx_wire_filt : rx_h1_q;
    wire        eff_rx_mid = (rx_phase_cnt == rx_mid_pt) ? rx_wire_filt : rx_mid_q;
    wire        eff_rx_h2  = (rx_phase_cnt == rx_q3_pt)  ? rx_wire_filt : rx_h2_q;

    wire [3:0] rx_lut_idx   = half_bit_en ? {rx_fsm_state, eff_rx_h2, eff_rx_h1}
                                          : {rx_fsm_state, eff_rx_mid, eff_rx_mid};
    wire [4:0] rx_lut_entry = rx_fsm_lut[rx_lut_idx];

    assign rx_en_out    = rx_fsm_en;
    assign rx_bit_out   = rx_lut_entry[2];
    assign rx_valid_out = rx_lut_entry[3];
    assign line_err_out = rx_line_err_q;

    always_comb begin : comb_plse
        logic [15:0] crc_mask;
        logic        crc_was_reset;
        logic        accept_en;
        logic        accept_bit;
        logic        accept_is_stuffed;
        logic [5:0]  tx_entry;
        logic [1:0]  h1_sym;
        logic        sym_p, sym_n, sym_oe;

        crc_mask      = crc_mask_w;
        crc_was_reset = 1'b0;

        next_crc_en            = crc_en_reg;
        next_crc_val           = crc_val_out;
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

        accept_en         = 1'b0;
        accept_bit        = 1'b0;
        accept_is_stuffed = 1'b0;
        tx_entry          = 6'd0;
        h1_sym            = SYM_0;
        sym_p             = 1'b0;
        sym_n             = 1'b0;
        sym_oe            = 1'b1;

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
        end
        if (crc_ctrl_wr_pulse) begin
            next_crc_en = cfg_crc_ctrl[4];
        end
        if (crc_reset_pulse) begin
            next_crc_val  = cfg_crc_init & crc_mask;
            crc_was_reset = 1'b1;
        end

        if (core_en) begin
            // 1. Sub-bit TX line coder tick (second half-bit transition when half_bit_en=1)
            if (active_tx) begin
                next_bit_phase_cnt = (bit_phase_cnt < bit_end_thresh) ? (bit_phase_cnt + 16'd1) : bit_phase_cnt;
                if (half_bit_en && (eff_bit_clks >= 16'd2) && (bit_phase_cnt == (half_pt - 16'd1))) begin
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

            // 3. RX adaptive bit-cell sampler & FSM transition
            if (rx_fsm_en) begin
                if (rx_phase_cnt == rx_q1_pt)  next_rx_h1  = rx_wire_filt;
                if (rx_phase_cnt == rx_mid_pt) next_rx_mid = rx_wire_filt;
                if (rx_phase_cnt == rx_q3_pt)  next_rx_h2  = rx_wire_filt;

                if (rx_sample_en) begin
                    next_rx_phase_cnt = 16'd0;
                    next_rx_fsm_state = rx_lut_entry[1:0];
                    if (rx_lut_entry[4]) begin
                        next_rx_line_err = 1'b1;
                    end
                end else begin
                    next_rx_phase_cnt = (rx_phase_cnt < bit_end_thresh) ? (rx_phase_cnt + 16'd1) : rx_phase_cnt;
                end
            end

            // 4. Process core instruction side effects when not held
            if (core_clk_en && !plse_hold) begin
                if (inline_ctrl_valid) begin
                    if (inline_ctrl_val[0]) begin
                        next_crc_val  = cfg_crc_init & crc_mask;
                        crc_was_reset = 1'b1;
                    end
                    next_crc_en = inline_ctrl_val[1];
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
                    end
                    if (inline_ctrl_val[3]) begin
                        next_rx_fsm_state = rx_init_st;
                        next_rx_phase_cnt = 16'd0;
                        next_rx_h1        = 1'b0;
                        next_rx_mid       = 1'b0;
                        next_rx_h2        = 1'b0;
                        next_rx_line_err  = 1'b0;
                    end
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
                    if (shaping_active) begin
                        accept_en         = 1'b1;
                        accept_bit        = tx_bit_val;
                        accept_is_stuffed = 1'b0;
                    end else if (next_crc_en && !crc_dir) begin
                        next_crc_val = crc_was_reset
                            ? step_crc_fn(next_crc_val, tx_bit_val, cfg_crc_poly, crc_width, crc_reflect)
                            : (tx_bit_val ? crc_step_1_w : crc_step_0_w);
                    end
                end
            end

            // 5. Execute accept_tx_bit (from OUT PINS or stuffed-bit injector)
            if (accept_en) begin
                next_force_raw     = 1'b0;
                next_active_tx     = 1'b1;
                next_bit_phase_cnt = 16'd0;

                if (!accept_is_stuffed && next_crc_en && !crc_dir) begin
                    next_crc_val = crc_was_reset
                        ? step_crc_fn(next_crc_val, accept_bit, cfg_crc_poly, crc_width, crc_reflect)
                        : (accept_bit ? crc_step_1_w : crc_step_0_w);
                end

                if (tx_fsm_en) begin
                    tx_entry           = tx_fsm_lut[{tx_fsm_state, accept_bit}];
                    next_tx_fsm_state  = tx_entry[1:0];
                    h1_sym             = tx_entry[3:2];
                    next_cur_sym_h2    = tx_entry[5:4];
                end else begin
                    h1_sym             = accept_bit ? SYM_1 : SYM_0;
                    next_cur_sym_h2    = h1_sym;
                end

                decode_tx_sym(h1_sym, diff_out, sym_p, sym_n, sym_oe);
                next_tx_p  = sym_p;
                next_tx_n  = sym_n;
                next_tx_oe = sym_oe;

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
            eff_next_oe_val   = next_tx_oe
                              ? (core_next_oe_val | ovr_oe_mask)
                              : (core_next_oe_val & ~ovr_oe_mask);
        end else begin
            eff_next_out_mask = core_next_out_mask;
            eff_next_out_val  = core_next_out_val;
            eff_next_oe_mask  = core_next_oe_mask;
            eff_next_oe_val   = core_next_oe_val;
        end
    end

    wire sw_rst_eff = ena && sw_rst;

    integer fi;
    always_ff @(posedge clk) begin
        if (!rst_n || sw_rst_eff) begin
            crc_en_reg        <= 1'b0;
            crc_val_out       <= cfg_crc_init & crc_mask_w;
            tx_fsm_state      <= init_state;
            cur_sym_h2_q      <= SYM_0;
            stuff_cnt         <= 3'd0;
            last_bit          <= 1'b0;
            active_tx         <= 1'b0;
            force_raw         <= 1'b0;
            tx_p              <= 1'b0;
            tx_n              <= diff_out ? 1'b1 : 1'b0;
            tx_oe             <= 1'b1;
            bit_phase_cnt     <= 16'd0;
            stuffed_pending   <= 1'b0;
            stuffed_bit_val   <= 1'b0;
            stuff_hold_active <= 1'b0;
            rx_fsm_state      <= rx_init_st;
            rx_phase_cnt      <= 16'd0;
            rx_h1_q           <= 1'b0;
            rx_mid_q          <= 1'b0;
            rx_h2_q           <= 1'b0;
            rx_line_err_q     <= 1'b0;
            filt_reg_low      <= 8'd0;
            filt_reg_high     <= 5'd0;
            for (fi = 0; fi < 8; fi = fi + 1) filt_hist_low[fi]  <= 4'd0;
            for (fi = 0; fi < 5; fi = fi + 1) filt_hist_high[fi] <= 4'd0;
        end else if (ena) begin
            crc_en_reg        <= next_crc_en;
            crc_val_out       <= next_crc_val;
            tx_fsm_state      <= next_tx_fsm_state;
            cur_sym_h2_q      <= next_cur_sym_h2;
            stuff_cnt         <= next_stuff_cnt;
            last_bit          <= next_last_bit;
            active_tx         <= next_active_tx;
            force_raw         <= next_force_raw;
            tx_p              <= next_tx_p;
            tx_n              <= next_tx_n;
            tx_oe             <= next_tx_oe;
            bit_phase_cnt     <= next_bit_phase_cnt;
            stuffed_pending   <= next_stuffed_pending;
            stuffed_bit_val   <= next_stuffed_bit_val;
            stuff_hold_active <= next_stuff_hold_active;
            rx_fsm_state      <= next_rx_fsm_state;
            rx_phase_cnt      <= next_rx_phase_cnt;
            rx_h1_q           <= next_rx_h1;
            rx_mid_q          <= next_rx_mid;
            rx_h2_q           <= next_rx_h2;
            rx_line_err_q     <= next_rx_line_err;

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
        end
    end

    wire _unused_plse = &{
        cfg_plse_cfg[15:14],
        cfg_plse_cfg[11:10],
        cfg_crc_ctrl[6],
        inline_ctrl_val[4],
        core_oe_mask,
        core_oe_val
    };

`ifdef FORMAL
    pe_plse_formal u_formal_plse (
        .clk               (clk),
        .rst_n             (rst_n),
        .ena               (ena),
        .core_en           (core_en),
        .sw_rst            (sw_rst_eff),
        .cfg_plse_cfg      (cfg_plse_cfg),
        .plse_cfg_wr_pulse (plse_cfg_wr_pulse),
        .cfg_bit_clks      (cfg_bit_clks),
        .active_tx         (active_tx),
        .bit_phase_cnt     (bit_phase_cnt),
        .stuffed_pending   (stuffed_pending),
        .stuff_hold_active (stuff_hold_active),
        .stuff_cnt         (stuff_cnt),
        .rx_line_err_q     (rx_line_err_q),
        .plse_hold         (plse_hold)
    );
`endif

endmodule

`default_nettype wire
