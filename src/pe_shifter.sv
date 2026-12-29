`default_nettype none

/**
 * 16-bit Bidirectional Shift Registers (OSR & ISR) with Configurable
 * Autopull/Autopush Thresholds and Pre-Refill Support.
 */
module pe_shifter (
    input  wire        clk,
    /* verilator lint_off SYNCASYNCNET */
    input  wire        rst_n,
    /* verilator lint_on SYNCASYNCNET */
    input  wire        sw_rst,

    // Configuration
    input  wire        is_in_op,        // 1 when executing IN (shares barrel shifters across IN/OUT)
    input  wire [4:0]  pull_thresh,
    input  wire [4:0]  push_thresh,
    input  wire        out_shiftdir,    // 1 = right (LSB-first), 0 = left (MSB-first)
    input  wire        in_shiftdir,     // 1 = right (LSB-first), 0 = left (MSB-first)

    // OSR combinational preview / shift control
    input  wire        osr_pre_refill_en,
    input  wire [15:0] osr_pre_refill_data,
    input  wire [4:0]  osr_shift_cnt,   // 1..16 (0 encodes 32 -> 16 on 16b datapath)
    input  wire        osr_commit_shift,
    input  wire        osr_load_en,
    input  wire [15:0] osr_load_data,

    // ISR combinational preview / shift control
    input  wire [4:0]  isr_shift_cnt,   // 1..16 (0 encodes 32 -> 16 on 16b datapath)
    input  wire [15:0] isr_in_data,
    input  wire        isr_commit_shift,
    input  wire        isr_clear_en,
    input  wire        isr_load_en,
    input  wire [15:0] isr_load_data,
    input  wire [4:0]  isr_load_cnt,

    // Outputs
    output logic [15:0] osr,
    output logic [4:0]  osr_count,
    output wire         osr_empty_thresh,
    output logic [15:0] osr_shifted_val,
    output wire         osr_post_empty_thresh,

    output logic [15:0] isr,
    output logic [4:0]  isr_count,
    output logic [15:0] isr_next_val,
    output logic [4:0]  isr_next_cnt,
    output wire         isr_full_thresh
);

    function automatic logic [15:0] mask_lut(input logic [4:0] cnt);
        case (cnt)
            5'd1:    mask_lut = 16'h0001;
            5'd2:    mask_lut = 16'h0003;
            5'd3:    mask_lut = 16'h0007;
            5'd4:    mask_lut = 16'h000F;
            5'd5:    mask_lut = 16'h001F;
            5'd6:    mask_lut = 16'h003F;
            5'd7:    mask_lut = 16'h007F;
            5'd8:    mask_lut = 16'h00FF;
            5'd9:    mask_lut = 16'h01FF;
            5'd10:   mask_lut = 16'h03FF;
            5'd11:   mask_lut = 16'h07FF;
            5'd12:   mask_lut = 16'h0FFF;
            5'd13:   mask_lut = 16'h1FFF;
            5'd14:   mask_lut = 16'h3FFF;
            5'd15:   mask_lut = 16'h7FFF;
            default: mask_lut = 16'hFFFF;
        endcase
    endfunction

    function automatic logic [15:0] bitrev16(input logic [15:0] v);
        integer b;
        for (b = 0; b < 16; b = b + 1) begin
            bitrev16[b] = v[15 - b];
        end
    endfunction

    wire [4:0] eff_pull_th = (pull_thresh == 5'd0 || pull_thresh > 5'd16) ? 5'd16 : pull_thresh;
    wire [4:0] eff_push_th = (push_thresh == 5'd0 || push_thresh > 5'd16) ? 5'd16 : push_thresh;

    assign osr_empty_thresh = (osr_count >= eff_pull_th);

    // Direct 0..31 -> 1..16 clamp; comp_c = -eff_c[3:0] eliminates serial eff_c[3:0] -> eff_c[4] -> comp_c (BUG-52)
    wire [3:0] osr_eff_lo = osr_shift_cnt[4] ? 4'd0 : osr_shift_cnt[3:0];
    wire [4:0] eff_osr_c  = {osr_shift_cnt[4] || (osr_shift_cnt[3:0] == 4'd0), osr_eff_lo};
    wire [3:0] isr_eff_lo = isr_shift_cnt[4] ? 4'd0 : isr_shift_cnt[3:0];
    wire [4:0] eff_isr_c  = {isr_shift_cnt[4] || (isr_shift_cnt[3:0] == 4'd0), isr_eff_lo};
    wire [4:0] eff_c      = is_in_op ? eff_isr_c : eff_osr_c;
    wire [3:0] comp_c     = 4'd0 - eff_c[3:0];

    wire [15:0] active_osr     = osr_pre_refill_en ? osr_pre_refill_data : osr;
    wire [4:0]  active_osr_cnt = osr_pre_refill_en ? 5'd0                : osr_count;

    // Shared mask LUT + 2 unified right barrel shifters (12 -> 4 16b shifters across 2 cores)
    wire [15:0] shared_mask    = mask_lut(eff_c);
    wire        main_dir       = is_in_op ? in_shiftdir : out_shiftdir;
    wire [15:0] main_raw       = is_in_op ? isr : active_osr;
    wire [15:0] main_rev_in    = main_dir ? main_raw : bitrev16(main_raw);
    wire [15:0] main_shr       = eff_c[4] ? 16'h0000 : (main_rev_in >> eff_c[3:0]);
    wire [15:0] main_shifted   = main_dir ? main_shr : bitrev16(main_shr);

    wire [15:0] osr_comp_shr   = active_osr >> comp_c;
    wire [15:0] isr_comp_shl   = isr_in_data << comp_c;

    logic [15:0] osr_after_shift;
    logic [4:0]  osr_after_cnt;

    always_comb begin : comb_osr_shift
        logic [5:0] osr_sum;
        osr_shifted_val = out_shiftdir ? (active_osr & shared_mask) : osr_comp_shr;
        osr_after_shift = main_shifted;
        osr_sum         = {1'b0, active_osr_cnt} + {1'b0, eff_osr_c};
        osr_after_cnt   = (osr_sum >= 6'd16) ? 5'd16 : osr_sum[4:0];
    end

    assign osr_post_empty_thresh = (osr_after_cnt >= eff_pull_th);

    always_comb begin : comb_isr_shift
        logic [5:0] isr_sum;
        isr_next_val = main_shifted | (in_shiftdir ? isr_comp_shl : (isr_in_data & shared_mask));
        isr_sum      = {1'b0, isr_count} + {1'b0, eff_isr_c};
        isr_next_cnt = (isr_sum >= 6'd16) ? 5'd16 : isr_sum[4:0];
    end

    assign isr_full_thresh = (isr_next_cnt >= eff_push_th);

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            osr       <= 16'h0000;
            isr       <= 16'h0000;
            isr_count <= 5'd0;
        end else if (sw_rst) begin
            osr       <= 16'h0000;
            isr       <= 16'h0000;
            isr_count <= 5'd0;
        end else begin
            // OSR register update
            if (osr_load_en) begin
                osr <= osr_load_data;
            end else if (osr_commit_shift) begin
                osr <= osr_after_shift;
            end

            // ISR register update
            if (isr_clear_en) begin
                isr       <= 16'h0000;
                isr_count <= 5'd0;
            end else if (isr_load_en) begin
                isr       <= isr_load_data;
                isr_count <= isr_load_cnt;
            end else if (isr_commit_shift) begin
                isr       <= isr_next_val;
                isr_count <= isr_next_cnt;
            end
        end
    end

    // Dynamic reset value (eff_pull_th) stays synchronous to map cleanly without $_DFF_PN1_
    always_ff @(posedge clk) begin
        if (!rst_n || sw_rst) begin
            osr_count <= eff_pull_th;
        end else if (osr_load_en) begin
            osr_count <= 5'd0;
        end else if (osr_commit_shift) begin
            osr_count <= osr_after_cnt;
        end
    end

endmodule

`default_nettype wire
