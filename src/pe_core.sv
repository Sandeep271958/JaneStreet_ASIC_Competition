`default_nettype none

/**
 * Protocol Micro-Engine Core (18-bit ISA v2.0).
 *
 * Features:
 *   - 32 x 18-bit synchronous DFF instruction register file with 2-stage balanced read mux
 *   - 16.8 fixed-point fractional clock divider (first-order delta-sigma accumulator)
 *   - 4-bit inline delay counter & concurrent 3-bit Dynamic OE Side-Set [17:15]
 *   - Integrated 16-bit OSR/ISR shifter and 4-word TX/RX FIFOs
 *   - U-PLSE handshaking interface (plse_hold stall, bit-TX strobe, CRC readback)
 */
module pe_core #(
    parameter logic [4:0] DEFAULT_OUT_BASE = 5'd10,
    parameter logic [4:0] DEFAULT_IN_BASE  = 5'd0
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        ena,
    input  wire        core_en,
    input  wire        sw_rst,

    // Program memory write interface (from Host SPI)
    input  wire        imem_wr_en,
    input  wire [4:0]  imem_wr_addr,
    input  wire [17:0] imem_wr_data,

    // Configuration registers (from Host SPI)
    input  wire [15:0] cfg_div_int,
    input  wire [7:0]  cfg_div_frac,
    input  wire [15:0] cfg_exec_ctrl,   // [4:0]=wrap_target, [9:5]=wrap_end, [14:10]=jmp_pin, [15]=ss_oe_en
    input  wire [15:0] cfg_shift_ctrl,  // [4:0]=pull_th, [9:5]=push_th, [10]=autopull, [11]=autopush, [12]=out_dir, [13]=in_dir, [14]=ss_en
    input  wire [15:0] cfg_pin_base,    // [4:0]=out_base, [9:5]=set_base, [14:10]=in_base
    input  wire [15:0] cfg_pin_side,    // [4:0]=ss_pin_a, [9:5]=ss_pin_b, [14:10]=ss_oe_pin
    input  wire [7:0]  cfg_pin_width,   // [3:0]=out_count, [7:4]=set_count

    // Host FIFO access
    input  wire        host_tx_push,
    input  wire [15:0] host_tx_data,
    input  wire        host_rx_pop,
    output wire [15:0] host_rx_data,
    output wire        tx_fifo_full,
    output wire        tx_fifo_empty,
    output wire        rx_fifo_full,
    output wire        rx_fifo_empty,

    // Pin inputs (filtered by U-PLSE) and inter-core IRQ
    input  wire [23:0] pin_in_filt,
    input  wire [7:0]  irq_flags_in,
    output logic [7:0] irq_set_mask,
    output logic [7:0] irq_clr_mask,

    // U-PLSE interface
    input  wire        plse_hold,
    input  wire [15:0] plse_crc_val,
    input  wire        plse_se0_status,
    output wire        core_clk_en_out,
    output wire [15:0] last_eff_div_out,
    output logic       plse_tx_bit_valid,
    output logic       plse_tx_bit_val,
    output logic [3:0] plse_tx_delay,
    output logic       plse_set_bypass_valid,
    output logic [1:0] plse_set_bypass_val,
    output logic       plse_inline_ctrl_valid,
    output logic [4:0] plse_inline_ctrl_val,

    // Pin drive outputs (both registered state for loopback and combinational next-state for pad FFs)
    output logic [23:0] pin_out_mask,
    output logic [23:0] pin_out_val,
    output logic [23:0] pin_oe_mask,
    output logic [23:0] pin_oe_val,
    output logic [23:0] next_pin_out_mask,
    output logic [23:0] next_pin_out_val,
    output logic [23:0] next_pin_oe_mask,
    output logic [23:0] next_pin_oe_val,

    // Status
    output logic        stalled_out,
    output logic [4:0]  pc_out
);

    // Gate software reset and host access strobes on chip enable (T2.2a)
    wire sw_rst_eff       = ena && sw_rst;
    wire host_tx_push_eff = ena && host_tx_push;
    wire host_rx_pop_eff  = ena && host_rx_pop;

    // -----------------------------------------------------------------------
    // 1. Synchronous 32 x 18-bit Instruction Register File (2-stage read mux)
    // -----------------------------------------------------------------------
    logic [17:0] imem [0:31];

    integer im_i;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            for (im_i = 0; im_i < 32; im_i = im_i + 1) begin
                imem[im_i] <= 18'd0;
            end
        end else if (ena && imem_wr_en) begin
            imem[imem_wr_addr] <= imem_wr_data;
        end
    end

    // Balanced two-stage 32:1 mux (eight 4:1 stage-1 muxes -> one 8:1 stage-2 mux)
    logic [17:0] mux_stage1 [0:7];
    logic [17:0] imem_rdata;
    genvar g;
    generate
        for (g = 0; g < 8; g = g + 1) begin : gen_imem_mux1
            always_comb begin
                case (pc_out[1:0])
                    2'd0: mux_stage1[g] = imem[{g[2:0], 2'd0}];
                    2'd1: mux_stage1[g] = imem[{g[2:0], 2'd1}];
                    2'd2: mux_stage1[g] = imem[{g[2:0], 2'd2}];
                    2'd3: mux_stage1[g] = imem[{g[2:0], 2'd3}];
                endcase
            end
        end
    endgenerate

    always_comb begin : comb_imem_mux2
        case (pc_out[4:2])
            3'd0: imem_rdata = mux_stage1[0];
            3'd1: imem_rdata = mux_stage1[1];
            3'd2: imem_rdata = mux_stage1[2];
            3'd3: imem_rdata = mux_stage1[3];
            3'd4: imem_rdata = mux_stage1[4];
            3'd5: imem_rdata = mux_stage1[5];
            3'd6: imem_rdata = mux_stage1[6];
            3'd7: imem_rdata = mux_stage1[7];
        endcase
    end

    // -----------------------------------------------------------------------
    // 2. Unpacked Config Signals
    // -----------------------------------------------------------------------
    wire [4:0] wrap_target  = cfg_exec_ctrl[4:0];
    wire [4:0] wrap_end     = cfg_exec_ctrl[9:5];
    wire [4:0] jmp_pin      = cfg_exec_ctrl[14:10];
    wire       sideset_oe_en = cfg_exec_ctrl[15];

    wire [4:0] pull_thresh  = cfg_shift_ctrl[4:0];
    wire [4:0] push_thresh  = cfg_shift_ctrl[9:5];
    wire       autopull     = cfg_shift_ctrl[10];
    wire       autopush     = cfg_shift_ctrl[11];
    wire       out_shiftdir = cfg_shift_ctrl[12];
    wire       in_shiftdir  = cfg_shift_ctrl[13];
    wire       sideset_en   = cfg_shift_ctrl[14];

    wire [4:0] out_base     = cfg_pin_base[4:0];
    wire [4:0] set_base     = cfg_pin_base[9:5];
    wire [4:0] in_base      = cfg_pin_base[14:10];

    wire [4:0] ss_pin_a     = cfg_pin_side[4:0];
    wire [4:0] ss_pin_b     = cfg_pin_side[9:5];
    wire [4:0] ss_oe_pin    = cfg_pin_side[14:10];

    wire [3:0] out_count    = (cfg_pin_width[3:0] == 4'd0) ? 4'd1 : cfg_pin_width[3:0];
    wire [3:0] set_count    = (cfg_pin_width[7:4] == 4'd0) ? 4'd1 : cfg_pin_width[7:4];

    // -----------------------------------------------------------------------
    // 3. 16.8 Fixed-Point Fractional Clock Divider
    // -----------------------------------------------------------------------
    logic [15:0] div_cnt;
    logic [7:0]  frac_accum;
    logic [15:0] last_eff_div;

    wire [8:0]  div_accum_sum   = {1'b0, frac_accum} + {1'b0, cfg_div_frac};
    wire [15:0] cur_eff_div     = ((cfg_div_int == 16'd0) ? 16'd1 : cfg_div_int) + {15'd0, div_accum_sum[8]};
    wire        raw_core_clk_en = core_en && (div_cnt == 16'd0);
    wire        core_clk_en     = ena && raw_core_clk_en;

    assign core_clk_en_out  = raw_core_clk_en;
    assign last_eff_div_out = (div_cnt == 16'd0) ? cur_eff_div : last_eff_div;

    always_ff @(posedge clk) begin
        if (!rst_n || sw_rst_eff) begin
            div_cnt      <= 16'd0;
            frac_accum   <= 8'd0;
            last_eff_div <= 16'd1;
        end else if (ena && core_en) begin
            if (div_cnt == 16'd0) begin
                frac_accum   <= div_accum_sum[7:0];
                last_eff_div <= cur_eff_div;
                div_cnt      <= cur_eff_div - 16'd1;
            end else begin
                div_cnt <= div_cnt - 16'd1;
            end
        end
    end

    // -----------------------------------------------------------------------
    // 4. TX / RX FIFOs and 16-bit OSR / ISR Shifter
    // -----------------------------------------------------------------------
    logic        raw_tx_pop;
    wire  [15:0] tx_rdata;
    wire         tx_almost_full_unused;
    wire  [2:0]  tx_count_unused;
    logic        raw_rx_push;
    logic [15:0] rx_wdata;
    wire         rx_almost_full_unused;
    wire  [2:0]  rx_count_unused;

    wire tx_pop  = ena & raw_tx_pop;
    wire rx_push = ena & raw_rx_push;

    pe_fifo #(.WIDTH(16), .DEPTH(4)) u_tx_fifo (
        .clk         (clk),
        .rst_n       (rst_n),
        .sw_rst      (sw_rst_eff),
        .wr_en       (host_tx_push_eff),
        .wr_data     (host_tx_data),
        .rd_en       (tx_pop),
        .rd_data     (tx_rdata),
        .full        (tx_fifo_full),
        .empty       (tx_fifo_empty),
        .almost_full (tx_almost_full_unused),
        .count       (tx_count_unused)
    );

    pe_fifo #(.WIDTH(16), .DEPTH(4)) u_rx_fifo (
        .clk         (clk),
        .rst_n       (rst_n),
        .sw_rst      (sw_rst_eff),
        .wr_en       (rx_push),
        .wr_data     (rx_wdata),
        .rd_en       (host_rx_pop_eff),
        .rd_data     (host_rx_data),
        .full        (rx_fifo_full),
        .empty       (rx_fifo_empty),
        .almost_full (rx_almost_full_unused),
        .count       (rx_count_unused)
    );

    // Helper: bit-reverse 16 bits
    function automatic logic [15:0] bitrev16(input logic [15:0] v);
        integer b;
        for (b = 0; b < 16; b = b + 1) begin
            bitrev16[b] = v[15 - b];
        end
    endfunction

    // Helper: constant mask LUT from pin width (1..15)
    function automatic logic [15:0] width_to_mask16(input logic [3:0] cnt);
        case (cnt)
            4'd1:    width_to_mask16 = 16'h0001;
            4'd2:    width_to_mask16 = 16'h0003;
            4'd3:    width_to_mask16 = 16'h0007;
            4'd4:    width_to_mask16 = 16'h000F;
            4'd5:    width_to_mask16 = 16'h001F;
            4'd6:    width_to_mask16 = 16'h003F;
            4'd7:    width_to_mask16 = 16'h007F;
            4'd8:    width_to_mask16 = 16'h00FF;
            4'd9:    width_to_mask16 = 16'h01FF;
            4'd10:   width_to_mask16 = 16'h03FF;
            4'd11:   width_to_mask16 = 16'h07FF;
            4'd12:   width_to_mask16 = 16'h0FFF;
            4'd13:   width_to_mask16 = 16'h1FFF;
            4'd14:   width_to_mask16 = 16'h3FFF;
            default: width_to_mask16 = 16'h7FFF;
        endcase
    endfunction

    // Precompute shifted inputs and static write masks in parallel with imem read
    wire [23:0] pins_in_shifted_24 = (in_base < 5'd24) ? (pin_in_filt >> in_base) : 24'd0;
    wire [15:0] pins_in_base16     = pins_in_shifted_24[15:0];
    wire [23:0] out_pin_mask_24    = (out_base < 5'd24) ? ({8'd0, width_to_mask16(out_count)} << out_base) : 24'd0;
    wire [23:0] set_pin_mask_24    = (set_base < 5'd24) ? ({8'd0, width_to_mask16(set_count) & 16'h001F} << set_base) : 24'd0;

    logic [15:0] reg_x;
    logic [15:0] reg_y;
    logic [3:0]  delay_cnt;
    logic        exec_pending;
    logic [17:0] exec_instr;
    logic        irq_wait_armed;

    // Status word for IN/MOV STATUS
    wire [15:0] status_word = {
        11'd0,
        plse_se0_status,
        rx_fifo_full,
        rx_fifo_empty,
        tx_fifo_full,
        tx_fifo_empty
    };

    // Instruction decode signals
    wire [17:0] active_instr = exec_pending ? exec_instr : imem_rdata;
    wire [2:0]  inst_side    = active_instr[17:15];
    wire [3:0]  inst_delay   = active_instr[14:11];
    wire [2:0]  inst_op      = active_instr[10:8];
    wire [7:0]  inst_opnd    = active_instr[7:0];
    wire [4:0]  eff_in_c     = (inst_opnd[4:0] == 5'd0 || inst_opnd[4:0] > 5'd16) ? 5'd16 : inst_opnd[4:0];

    logic        osr_pre_refill_en;
    logic [4:0]  osr_shift_cnt;
    logic        raw_osr_commit_shift;
    logic        raw_osr_load_en;
    logic [15:0] osr_load_data;

    logic [4:0]  isr_shift_cnt;
    logic [15:0] isr_in_data;
    logic        raw_isr_commit_shift;
    logic        raw_isr_clear_en;
    logic        raw_isr_load_en;
    logic [15:0] isr_load_data;
    logic [4:0]  isr_load_cnt;

    wire osr_commit_shift = ena & raw_osr_commit_shift;
    wire osr_load_en      = ena & raw_osr_load_en;
    wire isr_commit_shift = ena & raw_isr_commit_shift;
    wire isr_clear_en     = ena & raw_isr_clear_en;
    wire isr_load_en      = ena & raw_isr_load_en;

    wire  [15:0] osr;
    wire  [4:0]  osr_count;
    wire         osr_empty_thresh;
    wire  [15:0] osr_shifted_val;
    wire         osr_post_empty_thresh;

    wire  [15:0] isr;
    wire  [4:0]  isr_count;
    wire  [15:0] isr_next_val;
    wire  [4:0]  isr_next_cnt;
    wire         isr_full_thresh;

    // Pre-shifter input muxing (separated from comb_execute to eliminate false loops)
    always_comb begin : comb_shifter_inputs
        osr_pre_refill_en = 1'b0;
        osr_shift_cnt     = inst_opnd[4:0];
        isr_shift_cnt     = inst_opnd[4:0];
        isr_in_data       = 16'd0;

        if (raw_core_clk_en && !plse_hold && (delay_cnt == 4'd0)) begin
            if (inst_op == 3'b011 && autopull && osr_empty_thresh && !tx_fifo_empty) begin
                osr_pre_refill_en = 1'b1;
            end
            if (inst_op == 3'b010) begin
                case (inst_opnd[7:5])
                    3'b000: isr_in_data = pins_in_base16;
                    3'b001: isr_in_data = reg_x;
                    3'b010: isr_in_data = reg_y;
                    3'b011: isr_in_data = 16'd0;
                    3'b100: isr_in_data = isr;
                    3'b101: isr_in_data = osr;
                    3'b110: isr_in_data = status_word;
                    3'b111: isr_in_data = plse_crc_val;
                endcase
            end
        end
    end

    pe_shifter u_shifter (
        .clk                   (clk),
        .rst_n                 (rst_n),
        .sw_rst                (sw_rst_eff),
        .pull_thresh           (pull_thresh),
        .push_thresh           (push_thresh),
        .out_shiftdir          (out_shiftdir),
        .in_shiftdir           (in_shiftdir),
        .osr_pre_refill_en     (osr_pre_refill_en),
        .osr_pre_refill_data   (tx_rdata),
        .osr_shift_cnt         (osr_shift_cnt),
        .osr_commit_shift      (osr_commit_shift),
        .osr_load_en           (osr_load_en),
        .osr_load_data         (osr_load_data),
        .isr_shift_cnt         (isr_shift_cnt),
        .isr_in_data           (isr_in_data),
        .isr_commit_shift      (isr_commit_shift),
        .isr_clear_en          (isr_clear_en),
        .isr_load_en           (isr_load_en),
        .isr_load_data         (isr_load_data),
        .isr_load_cnt          (isr_load_cnt),
        .osr                   (osr),
        .osr_count             (osr_count),
        .osr_empty_thresh      (osr_empty_thresh),
        .osr_shifted_val       (osr_shifted_val),
        .osr_post_empty_thresh (osr_post_empty_thresh),
        .isr                   (isr),
        .isr_count             (isr_count),
        .isr_next_val          (isr_next_val),
        .isr_next_cnt          (isr_next_cnt),
        .isr_full_thresh       (isr_full_thresh)
    );

    // -----------------------------------------------------------------------
    // 5. Architectural Registers & Decode / Execute Logic
    // -----------------------------------------------------------------------
    // Next-state control signals
    logic        next_stalled;
    logic [4:0]  next_pc;
    logic [3:0]  next_delay;
    logic [15:0] next_x;
    logic [15:0] next_y;
    logic        next_exec_pending;
    logic [17:0] next_exec_instr;
    logic        next_irq_wait_armed;

    always_comb begin : comb_execute
        logic [4:0]  fallthrough_pc;
        logic        did_pre_pull;
        logic [15:0] mov_val;
        logic        wait_bit_val;
        logic        taken;
        logic [2:0]  fidx;
        logic        pin_wr_to_out;
        logic        pin_wr_to_oe;
        logic        pin_wr_use_set;
        logic [15:0] pin_wr_raw16;
        logic [23:0] pin_wr_mask_24;
        logic [4:0]  pin_wr_base;
        logic [23:0] pin_wr_val_24;

        fallthrough_pc = (pc_out == wrap_end) ? wrap_target : (pc_out + 5'd1);

        next_stalled        = 1'b0;
        next_pc             = pc_out;
        next_delay          = delay_cnt;
        next_x              = reg_x;
        next_y              = reg_y;
        next_exec_pending   = exec_pending;
        next_exec_instr     = exec_instr;
        next_irq_wait_armed = irq_wait_armed;

        next_pin_out_mask = pin_out_mask;
        next_pin_out_val  = pin_out_val;
        next_pin_oe_mask  = pin_oe_mask;
        next_pin_oe_val   = pin_oe_val;

        raw_tx_pop            = 1'b0;
        raw_rx_push           = 1'b0;
        rx_wdata              = isr;
        raw_osr_commit_shift  = 1'b0;
        raw_osr_load_en       = 1'b0;
        osr_load_data         = 16'd0;

        raw_isr_commit_shift  = 1'b0;
        raw_isr_clear_en      = 1'b0;
        raw_isr_load_en       = 1'b0;
        isr_load_data         = 16'd0;
        isr_load_cnt          = 5'd0;

        irq_set_mask          = 8'd0;
        irq_clr_mask          = 8'd0;

        plse_tx_bit_valid      = 1'b0;
        plse_tx_bit_val        = 1'b0;
        plse_tx_delay          = inst_delay;
        plse_set_bypass_valid  = 1'b0;
        plse_set_bypass_val    = 2'b00;
        plse_inline_ctrl_valid = 1'b0;
        plse_inline_ctrl_val   = 5'd0;

        did_pre_pull   = 1'b0;
        mov_val        = 16'd0;
        wait_bit_val   = 1'b0;
        taken          = 1'b0;
        fidx           = 3'd0;
        pin_wr_to_out  = 1'b0;
        pin_wr_to_oe   = 1'b0;
        pin_wr_use_set = 1'b0;
        pin_wr_raw16   = 16'd0;
        pin_wr_mask_24 = 24'd0;
        pin_wr_base    = 5'd0;
        pin_wr_val_24  = 24'd0;

        if (raw_core_clk_en) begin
            if (plse_hold) begin
                next_stalled = 1'b1;
            end else if (delay_cnt != 4'd0) begin
                next_delay   = delay_cnt - 4'd1;
                next_stalled = 1'b0;
            end else begin
                // Execute phase
                next_exec_pending = 1'b0;
                next_pc           = fallthrough_pc;

                // 1. Concurrent Side-Set
                if (sideset_en) begin
                    if (ss_pin_a < 5'd24) begin
                        next_pin_out_mask[ss_pin_a] = 1'b1;
                        next_pin_out_val[ss_pin_a]  = inst_side[2];
                        next_pin_oe_mask[ss_pin_a]  = 1'b1;
                        next_pin_oe_val[ss_pin_a]   = 1'b1;
                    end
                    if (ss_pin_b < 5'd24) begin
                        next_pin_out_mask[ss_pin_b] = 1'b1;
                        next_pin_out_val[ss_pin_b]  = inst_side[1];
                        next_pin_oe_mask[ss_pin_b]  = 1'b1;
                        next_pin_oe_val[ss_pin_b]   = 1'b1;
                    end
                end
                if (sideset_oe_en) begin
                    if (ss_oe_pin < 5'd24) begin
                        next_pin_oe_mask[ss_oe_pin] = 1'b1;
                        next_pin_oe_val[ss_oe_pin]  = inst_side[0];
                    end
                end

                // 2. Opcode decode & execution
                case (inst_op)
                    3'b000: begin : op_jmp
                        taken = 1'b0;
                        case (inst_opnd[7:5])
                            3'b000: taken = 1'b1;
                            3'b001: taken = (reg_x == 16'd0);
                            3'b010: begin
                                taken  = (reg_x != 16'd0);
                                next_x = reg_x - 16'd1;
                            end
                            3'b011: taken = (reg_y == 16'd0);
                            3'b100: begin
                                taken  = (reg_y != 16'd0);
                                next_y = reg_y - 16'd1;
                            end
                            3'b101: taken = (reg_x != reg_y);
                            3'b110: taken = (jmp_pin < 5'd24) ? pin_in_filt[jmp_pin] : 1'b0;
                            3'b111: taken = !osr_empty_thresh;
                        endcase
                        if (taken) begin
                            next_pc = inst_opnd[4:0];
                        end
                    end

                    3'b001: begin : op_wait
                        case (inst_opnd[6:5])
                            2'b00: wait_bit_val = (inst_opnd[4:0] < 5'd24) ? pin_in_filt[inst_opnd[4:0]] : 1'b0;
                            2'b01: wait_bit_val = (inst_opnd[4:0] < 5'd24) ? pins_in_shifted_24[inst_opnd[4:0]] : 1'b0;
                            2'b10:   wait_bit_val = irq_flags_in[inst_opnd[2:0]];
                            default: wait_bit_val = 1'b0;
                        endcase
                        if (wait_bit_val != inst_opnd[7]) begin
                            next_stalled = 1'b1;
                        end
                    end

                    3'b010: begin : op_in
                        if (autopush && isr_full_thresh) begin
                            if (!rx_fifo_full) begin
                                raw_rx_push      = 1'b1;
                                rx_wdata         = isr_next_val;
                                raw_isr_clear_en = 1'b1;
                            end else begin
                                next_stalled = 1'b1;
                            end
                        end else begin
                            raw_isr_commit_shift = 1'b1;
                        end
                    end

                    3'b011: begin : op_out
                        if (osr_pre_refill_en) begin
                            raw_tx_pop   = 1'b1;
                            did_pre_pull = 1'b1;
                        end else if (autopull && osr_empty_thresh && tx_fifo_empty) begin
                            next_stalled = 1'b1;
                        end

                        if (!next_stalled) begin
                            raw_osr_commit_shift = 1'b1;
                            case (inst_opnd[7:5])
                                3'b000: begin // PINS
                                    pin_wr_to_out     = 1'b1;
                                    pin_wr_use_set    = 1'b0;
                                    pin_wr_raw16      = osr_shifted_val;
                                    plse_tx_bit_valid = 1'b1;
                                    plse_tx_bit_val   = osr_shifted_val[0];
                                end
                                3'b001: next_x = osr_shifted_val;
                                3'b010: next_y = osr_shifted_val;
                                3'b011: ; // NULL
                                3'b100: begin // PINDIRS
                                    pin_wr_to_oe   = 1'b1;
                                    pin_wr_use_set = 1'b0;
                                    pin_wr_raw16   = osr_shifted_val;
                                end
                                3'b101: next_pc = osr_shifted_val[4:0];
                                3'b110: begin
                                    raw_isr_load_en = 1'b1;
                                    isr_load_data   = osr_shifted_val;
                                    isr_load_cnt    = eff_in_c;
                                end
                                3'b111: begin
                                    next_exec_pending = 1'b1;
                                    next_exec_instr   = {2'b00, osr_shifted_val};
                                end
                            endcase

                            if (!did_pre_pull && autopull && osr_post_empty_thresh && !tx_fifo_empty) begin
                                raw_osr_load_en = 1'b1;
                                osr_load_data   = tx_rdata;
                                raw_tx_pop      = 1'b1;
                            end
                        end
                    end

                    3'b100: begin : op_push_pull
                        if (inst_opnd[7] == 1'b0) begin // PUSH
                            if (inst_opnd[6] && (isr_count < ((push_thresh == 5'd0 || push_thresh > 5'd16) ? 5'd16 : push_thresh))) begin
                                // IFFULL not met -> no-op
                            end else if (!rx_fifo_full) begin
                                raw_rx_push      = 1'b1;
                                rx_wdata         = isr;
                                raw_isr_clear_en = 1'b1;
                            end else if (inst_opnd[5]) begin // NOBLOCK
                                raw_isr_clear_en = 1'b1;
                            end else begin
                                next_stalled = 1'b1;
                            end
                        end else begin // PULL
                            if (inst_opnd[6] && !osr_empty_thresh) begin
                                // IFEMPTY not met -> no-op
                            end else if (!tx_fifo_empty) begin
                                raw_osr_load_en = 1'b1;
                                osr_load_data   = tx_rdata;
                                raw_tx_pop      = 1'b1;
                            end else if (inst_opnd[5]) begin // NOBLOCK
                                raw_osr_load_en = 1'b1;
                                osr_load_data   = reg_x;
                            end else begin
                                next_stalled = 1'b1;
                            end
                        end
                    end

                    3'b101: begin : op_mov
                        case (inst_opnd[2:0])
                            3'b000: mov_val = pins_in_base16;
                            3'b001: mov_val = reg_x;
                            3'b010: mov_val = reg_y;
                            3'b011: mov_val = 16'd0;
                            3'b100: mov_val = status_word;
                            3'b101: mov_val = isr;
                            3'b110: mov_val = osr;
                            3'b111: mov_val = plse_crc_val;
                        endcase
                        case (inst_opnd[4:3])
                            2'b01:   mov_val = ~mov_val;
                            2'b10:   mov_val = bitrev16(mov_val);
                            default: mov_val = mov_val;
                        endcase
                        // MOV Y, Y (op=00) is NOP
                        if (!(inst_opnd[7:5] == 3'b010 && inst_opnd[4:3] == 2'b00 && inst_opnd[2:0] == 3'b010)) begin
                            case (inst_opnd[7:5])
                                3'b000: begin
                                    pin_wr_to_out         = 1'b1;
                                    pin_wr_use_set        = 1'b0;
                                    pin_wr_raw16          = mov_val;
                                    plse_set_bypass_valid = 1'b1;
                                    plse_set_bypass_val   = mov_val[1:0];
                                end
                                3'b001: next_x = mov_val;
                                3'b010: next_y = mov_val;
                                3'b011: begin
                                    next_exec_pending = 1'b1;
                                    next_exec_instr   = {2'b00, mov_val};
                                end
                                3'b100: next_pc = mov_val[4:0];
                                3'b101: begin
                                    raw_isr_load_en = 1'b1;
                                    isr_load_data   = mov_val;
                                    isr_load_cnt    = 5'd0;
                                end
                                3'b110: begin
                                    raw_osr_load_en = 1'b1;
                                    osr_load_data   = mov_val;
                                end
                                default: ;
                            endcase
                        end
                    end

                    3'b110: begin : op_set
                        case (inst_opnd[7:5])
                            3'b000: begin // PINS
                                pin_wr_to_out         = 1'b1;
                                pin_wr_use_set        = 1'b1;
                                pin_wr_raw16          = {11'd0, inst_opnd[4:0]};
                                plse_set_bypass_valid = 1'b1;
                                plse_set_bypass_val   = inst_opnd[1:0];
                            end
                            3'b001: next_x = {11'd0, inst_opnd[4:0]};
                            3'b010: next_y = {11'd0, inst_opnd[4:0]};
                            3'b100: begin // PINDIRS
                                pin_wr_to_oe   = 1'b1;
                                pin_wr_use_set = 1'b1;
                                pin_wr_raw16   = {11'd0, inst_opnd[4:0]};
                            end
                            3'b111: begin // PLSE inline control
                                plse_inline_ctrl_valid = 1'b1;
                                plse_inline_ctrl_val   = inst_opnd[4:0];
                            end
                            default: ;
                        endcase
                    end

                    3'b111: begin : op_irq
                        fidx = inst_opnd[2:0];
                        if (inst_opnd[6]) begin
                            irq_clr_mask[fidx]  = 1'b1;
                            next_irq_wait_armed = 1'b0;
                        end else if (inst_opnd[7]) begin
                            if (!irq_wait_armed) begin
                                irq_set_mask[fidx]  = 1'b1;
                                next_irq_wait_armed = 1'b1;
                                next_stalled        = 1'b1;
                            end else if (irq_flags_in[fidx]) begin
                                next_stalled        = 1'b1;
                            end else begin
                                next_irq_wait_armed = 1'b0;
                            end
                        end else begin
                            irq_set_mask[fidx] = 1'b1;
                        end
                    end
                endcase

                // Shared 24-pin dynamic write shifter (replaces 5 per-opcode decoders)
                pin_wr_mask_24 = pin_wr_use_set ? set_pin_mask_24 : out_pin_mask_24;
                pin_wr_base    = pin_wr_use_set ? set_base        : out_base;
                pin_wr_val_24  = (pin_wr_base < 5'd24) ? (({8'd0, pin_wr_raw16} << pin_wr_base) & pin_wr_mask_24) : 24'd0;
                if (pin_wr_to_out) begin
                    next_pin_out_mask = next_pin_out_mask | pin_wr_mask_24;
                    next_pin_out_val  = (next_pin_out_val & ~pin_wr_mask_24) | pin_wr_val_24;
                end
                if (pin_wr_to_oe) begin
                    next_pin_oe_mask = next_pin_oe_mask | pin_wr_mask_24;
                    next_pin_oe_val  = (next_pin_oe_val & ~pin_wr_mask_24) | pin_wr_val_24;
                end

                if (next_stalled) begin
                    next_pc    = pc_out;
                    next_delay = 4'd0;
                end else begin
                    next_delay = inst_delay;
                end
            end
        end
    end

    always_ff @(posedge clk) begin
        if (!rst_n || sw_rst_eff) begin
            pc_out         <= 5'd0;
            delay_cnt      <= 4'd0;
            reg_x          <= 16'd0;
            reg_y          <= 16'd0;
            exec_pending   <= 1'b0;
            exec_instr     <= 18'd0;
            irq_wait_armed <= 1'b0;
            stalled_out    <= 1'b0;
            pin_out_mask   <= 24'd0;
            pin_out_val    <= 24'd0;
            pin_oe_mask    <= 24'd0;
            pin_oe_val     <= 24'd0;
        end else if (core_clk_en) begin
            pc_out         <= next_pc;
            delay_cnt      <= next_delay;
            reg_x          <= next_x;
            reg_y          <= next_y;
            exec_pending   <= next_exec_pending;
            exec_instr     <= next_exec_instr;
            irq_wait_armed <= next_irq_wait_armed;
            stalled_out    <= next_stalled;
            pin_out_mask   <= next_pin_out_mask;
            pin_out_val    <= next_pin_out_val;
            pin_oe_mask    <= next_pin_oe_mask;
            pin_oe_val     <= next_pin_oe_val;
        end
    end

    // Suppress unused default parameters and reserved control bit warnings
    wire _unused_core = &{
        DEFAULT_OUT_BASE, DEFAULT_IN_BASE,
        cfg_shift_ctrl[15], cfg_pin_base[15], cfg_pin_side[15],
        osr_count, isr_next_cnt,
        tx_almost_full_unused, tx_count_unused,
        rx_almost_full_unused, rx_count_unused
    };

`ifdef FORMAL
    pe_core_formal u_formal_core (
        .clk          (clk),
        .rst_n        (rst_n),
        .ena          (ena),
        .core_en      (core_en),
        .sw_rst       (sw_rst_eff),
        .pc_out       (pc_out),
        .delay_cnt    (delay_cnt),
        .exec_pending (exec_pending),
        .stalled_out  (stalled_out),
        .plse_hold    (plse_hold),
        .core_clk_en  (core_clk_en),
        .next_stalled (ena ? next_stalled : 1'b0)
    );
`endif

endmodule

`default_nettype wire
