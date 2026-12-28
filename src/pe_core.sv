`default_nettype none

/* verilator lint_off DECLFILENAME */
/**
 * Pure-combinational, ena-free execute engine extracted from pe_core (BUG-50).
 *
 * Kept unparameterized so LibreLane SYNTH_KEEP_HIERARCHY_MODULES=["pe_core_exec"]
 * blocks Yosys/ABC from folding chip-enable (ena) into comb_execute or sharing
 * cross-die gates between Core 0 and Core 1.
 */
module pe_core_exec (
    input  wire        sw_rst,
    input  wire        raw_core_clk_en,
    input  wire        plse_hold,

    input  wire        act_parity,
    input  wire        act_brkpt,
    input  wire        act_fault,
    input  wire        act_tmark,

    input  wire [2:0]  inst_side,
    input  wire [4:0]  inst_delay,
    input  wire [3:0]  inst_op,
    input  wire [11:0] inst_opnd,
    input  wire [4:0]  eff_in_c,

    input  wire        sideset_en,
    input  wire        sideset_oe_en,
    input  wire [23:0] ss_mask_a_24,
    input  wire [23:0] ss_mask_b_24,
    input  wire [7:0]  ss_mask_oe_8,

    input  wire [4:0]  out_base,
    input  wire [4:0]  set_base,
    input  wire [3:0]  out_count,
    input  wire [3:0]  set_count,

    input  wire        autopull,
    input  wire        autopush,
    input  wire [4:0]  push_thresh,
    input  wire        cfg_chain_out_en,

    input  wire [4:0]  delay_cnt,
    input  wire [15:0] reg_x,
    input  wire [15:0] reg_y,
    input  wire [15:0] ts_anchor_q,
    input  wire [15:0] cfg_timestamp,

    input  wire        stalled_out,
    input  wire        exec_pending,
    input  wire [15:0] exec_instr,

    input  wire        irq_wait_armed,
    input  wire        wait_edge_armed_q,
    input  wire        prev_wait_val_q,

    input  wire        brkpt_hit_out,
    input  wire        brkpt_step_armed_q,
    input  wire        sram_parity_err_out,
    input  wire        rx_ovf_out,

    input  wire [23:0] pin_out_mask,
    input  wire [23:0] pin_out_val,
    input  wire [7:0]  pin_oe_mask_8,
    input  wire [7:0]  pin_oe_val_8,

    input  wire        pin_bit_sel,
    input  wire [15:0] rf_src_val,
    input  wire [7:0]  irq_flags_in,
    input  wire        ext_trig_in,
    input  wire        plse_pat_status,

    input  wire        plse_rx_en,
    input  wire        plse_rx_valid,

    input  wire [15:0] tx_rdata,
    input  wire        tx_fifo_empty,
    input  wire        rx_fifo_full,
    input  wire        peer_tx_fifo_full,

    input  wire [15:0] osr,
    input  wire        osr_empty_thresh,
    input  wire [15:0] osr_shifted_val,
    input  wire        osr_post_empty_thresh,
    input  wire        osr_pre_refill_en,

    input  wire [15:0] isr,
    input  wire [4:0]  isr_count,
    input  wire [15:0] isr_next_val,
    input  wire        isr_full_thresh,

    output logic [4:0]  next_delay,
    output logic [15:0] next_x,
    output logic [15:0] next_y,
    output logic [15:0] next_ts_anchor,
    output logic        next_stalled,
    output logic        next_exec_pending,
    output logic [15:0] next_exec_instr,
    output logic        next_irq_wait_armed,
    output logic        next_wait_edge_armed,
    output logic        next_prev_wait_val,
    output logic        next_brkpt_hit,
    output logic        next_brkpt_step_armed,
    output logic        next_parity_err,
    output logic        next_rx_ovf,

    output logic [23:0] next_pin_out_mask,
    output logic [23:0] next_pin_out_val,
    output logic [7:0]  next_pin_oe_mask_8,
    output logic [7:0]  next_pin_oe_val_8,

    output logic        retire_seq,
    output logic        branch_taken,
    output logic [8:0]  branch_target,

    output logic        raw_tx_pop,
    output logic        raw_rx_push,
    output logic [15:0] rx_wdata,
    output logic        raw_chain_tx_push,
    output logic [15:0] chain_tx_wdata,

    output logic        raw_osr_commit_shift,
    output logic        raw_osr_load_en,
    output logic [15:0] osr_load_data,

    output logic        raw_isr_commit_shift,
    output logic        raw_isr_clear_en,
    output logic        raw_isr_load_en,
    output logic [15:0] isr_load_data,
    output logic [4:0]  isr_load_cnt,

    output logic [7:0]  irq_set_mask,
    output logic [7:0]  irq_clr_mask,

    output logic        plse_tx_bit_valid,
    output logic        plse_tx_bit_val,
    output logic [4:0]  plse_tx_delay,
    output logic        plse_rx_sample_en,
    output logic        plse_rx_push_blk,
    output logic        plse_fault_arm,
    output logic        plse_set_bypass_valid,
    output logic [1:0]  plse_set_bypass_val,
    output logic        plse_inline_ctrl_valid,
    output logic [4:0]  plse_inline_ctrl_val,
    output logic        xbar_od_lsb_wr,
    output logic [4:0]  xbar_od_lsb_val,
    output logic        inj_ctrl_valid,
    output logic [2:0]  inj_ctrl_cmd,
    output logic [8:0]  inj_ctrl_arg,
    output logic        trace_trig_valid,
    output logic [1:0]  trace_trig_cmd,
    output logic        trace_mark_pulse,
    output logic        cdr_sync_reload_now,
    output logic        prng_step_pulse
);

    function automatic logic [15:0] bitrev16(input logic [15:0] v);
        integer b;
        for (b = 0; b < 16; b = b + 1) begin
            bitrev16[b] = v[15 - b];
        end
    endfunction

    logic        did_pre_pull;
    logic [15:0] mov_val;
    logic        wait_bit_val;
    logic        cdr_pin_val;
    logic        edge_hit;
    logic        taken;
    logic [2:0]  fidx;
    logic        pin_wr_to_out, pin_wr_to_oe, pin_wr_use_set;
    logic [3:0]  pin_wr_cnt;
    logic [14:0] pin_wr_raw15;
    logic [23:0] pin_wr_mask_24, pin_wr_val_24;
    logic [4:0]  pin_wr_base;
    logic [5:0]  pin_wr_end;
    integer      pb;

    // Dedicated 16-bit timestamp elapsed subtractor for TIME WAIT (off comb_shared_addsub critical path)
    wire [15:0] ts_elapsed = cfg_timestamp - ts_anchor_q;

    // Shared 16-bit add/sub across JMP (X-1/Y-1), TIME (+imm10), and ALU (ADD/SUB/CMP_EQ)
    logic [15:0] alu_b;
    always_comb begin : comb_alu_b
        case (inst_opnd[2:0])
            3'd0: alu_b = reg_x;
            3'd1: alu_b = reg_y;
            3'd2: alu_b = osr;
            3'd3: alu_b = isr;
            3'd4: alu_b = 16'd1;
            3'd5: alu_b = 16'd2;
            3'd6: alu_b = 16'd4;
            3'd7: alu_b = 16'd8;
        endcase
    end

    logic [15:0] add_a, add_b;
    logic        add_is_sub;
    always_comb begin : comb_shared_addsub
        case (inst_op)
            4'b0000: begin // JMP X-- / Y--
                add_a      = (inst_opnd[11:9] == 3'b010) ? reg_x : reg_y;
                add_b      = 16'd1;
                add_is_sub = 1'b1;
            end
            4'b1001: begin // TIME mode 2'b11: ts_anchor + imm10
                add_a      = ts_anchor_q;
                add_b      = {6'd0, inst_opnd[9:0]};
                add_is_sub = 1'b0;
            end
            default: begin // ALU ADD / SUB / CMP_EQ
                add_a      = rf_src_val;
                add_b      = alu_b;
                add_is_sub = (inst_opnd[11:9] == 3'b001) || (inst_opnd[11:9] == 3'b111);
            end
        endcase
    end
    wire [15:0] core_add_sub = add_a + (add_is_sub ? ~add_b : add_b) + {15'd0, add_is_sub};
    logic [15:0] alu_res;

    always_comb begin : comb_execute
        next_delay            = delay_cnt;
        next_x                = reg_x;
        next_y                = reg_y;
        next_ts_anchor        = ts_anchor_q;
        next_stalled          = stalled_out;
        next_exec_pending     = exec_pending;
        next_exec_instr       = exec_instr;
        next_irq_wait_armed   = irq_wait_armed;
        next_wait_edge_armed  = wait_edge_armed_q;
        next_prev_wait_val    = prev_wait_val_q;
        next_brkpt_hit        = brkpt_hit_out;
        next_brkpt_step_armed = brkpt_step_armed_q;
        next_parity_err       = sram_parity_err_out;
        next_rx_ovf           = rx_ovf_out;

        next_pin_out_mask  = pin_out_mask;
        next_pin_out_val   = pin_out_val;
        next_pin_oe_mask_8 = pin_oe_mask_8;
        next_pin_oe_val_8  = pin_oe_val_8;

        retire_seq            = 1'b0;
        branch_taken          = 1'b0;
        branch_target         = 9'd0;

        raw_tx_pop            = 1'b0;
        raw_rx_push           = 1'b0;
        rx_wdata              = isr;
        raw_chain_tx_push     = 1'b0;
        chain_tx_wdata        = isr;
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
        plse_rx_sample_en      = 1'b0;
        plse_rx_push_blk       = (autopush && isr_full_thresh && rx_fifo_full);
        plse_fault_arm         = 1'b0;
        plse_set_bypass_valid  = 1'b0;
        plse_set_bypass_val    = 2'b00;
        plse_inline_ctrl_valid = 1'b0;
        plse_inline_ctrl_val   = 5'd0;
        xbar_od_lsb_wr         = 1'b0;
        xbar_od_lsb_val        = 5'd0;
        inj_ctrl_valid         = 1'b0;
        inj_ctrl_cmd           = 3'd0;
        inj_ctrl_arg           = 9'd0;
        trace_trig_valid       = 1'b0;
        trace_trig_cmd         = 2'd0;
        trace_mark_pulse       = 1'b0;
        cdr_sync_reload_now    = 1'b0;
        prng_step_pulse        = 1'b0;

        did_pre_pull   = 1'b0;
        mov_val        = 16'd0;
        wait_bit_val   = 1'b0;
        cdr_pin_val    = 1'b0;
        edge_hit       = 1'b0;
        taken          = 1'b0;
        fidx           = 3'd0;
        pin_wr_to_out     = 1'b0;
        pin_wr_to_oe      = 1'b0;
        pin_wr_use_set    = 1'b0;
        pin_wr_cnt        = 4'd1;
        pin_wr_raw15      = 15'd0;
        pin_wr_mask_24    = 24'd0;
        pin_wr_base       = 5'd0;
        pin_wr_end        = 6'd0;
        pin_wr_val_24     = 24'd0;
        alu_res           = 16'd0;

        // All synchronous consumers (pe_core, pe_plse, pe_crossbar, pe_trace, pe_prng, pe_host_spi, pe_fetch) gate on ena; keep ena off comb_execute critical path.
        if (!sw_rst && raw_core_clk_en) begin
            if (plse_hold) begin
                next_stalled = 1'b1;
            end else if (delay_cnt != 5'd0) begin
                next_delay   = delay_cnt - 5'd1;
                next_stalled = 1'b0;
            end else if (act_parity) begin
                // S2 fail-safe: stall BEFORE side-set and opcode execution on SRAM parity error
                next_parity_err = 1'b1;
                next_stalled    = 1'b1;
            end else if (act_brkpt && !brkpt_step_armed_q) begin
                // Hardware Breakpoint tag [24]: stall prior to execution & assert IRQ
                next_brkpt_hit = 1'b1;
                next_stalled   = 1'b1;
            end else begin
                // Execute phase (retires `exec_instr` or `ir_word`)
                next_stalled = 1'b0;
                plse_fault_arm = act_fault;

                // 1. Concurrent 3-bit Dynamic OE Side-Set [23:21]
                if (sideset_en) begin
                    next_pin_out_mask  = next_pin_out_mask | ss_mask_a_24;
                    next_pin_out_val   = (next_pin_out_val & ~ss_mask_a_24) | (inst_side[2] ? ss_mask_a_24 : 24'd0);
                    next_pin_oe_mask_8 = next_pin_oe_mask_8 | ss_mask_a_24[7:0];
                    next_pin_oe_val_8  = next_pin_oe_val_8  | ss_mask_a_24[7:0];

                    next_pin_out_mask  = next_pin_out_mask | ss_mask_b_24;
                    next_pin_out_val   = (next_pin_out_val & ~ss_mask_b_24) | (inst_side[1] ? ss_mask_b_24 : 24'd0);
                    next_pin_oe_mask_8 = next_pin_oe_mask_8 | ss_mask_b_24[7:0];
                    next_pin_oe_val_8  = next_pin_oe_val_8  | ss_mask_b_24[7:0];
                end
                if (sideset_oe_en) begin
                    next_pin_oe_mask_8 = next_pin_oe_mask_8 | ss_mask_oe_8;
                    next_pin_oe_val_8  = (next_pin_oe_val_8 & ~ss_mask_oe_8) | (inst_side[0] ? ss_mask_oe_8 : 8'd0);
                end

                // Clear pending inline EXEC override by default once executed
                next_exec_pending = 1'b0;

                // 2. ISA v3.1 Opcode Execution
                case (inst_op)
                    4'b0000: begin : op_jmp
                        taken = 1'b0;
                        case (inst_opnd[11:9])
                            3'b000: taken = 1'b1;
                            3'b001: taken = (reg_x == 16'd0);
                            3'b010: begin
                                taken  = (reg_x != 16'd0);
                                next_x = core_add_sub;
                            end
                            3'b011: taken = (reg_y == 16'd0);
                            3'b100: begin
                                taken  = (reg_y != 16'd0);
                                next_y = core_add_sub;
                            end
                            3'b101: taken = (reg_x != reg_y);
                            3'b110: taken = pin_bit_sel;
                            3'b111: taken = !osr_empty_thresh;
                        endcase
                        if (taken) begin
                            branch_taken  = 1'b1;
                            branch_target = inst_opnd[8:0];
                        end
                    end

                    4'b0001: begin : op_wait
                        case (inst_opnd[10:8])
                            3'b000,
                            3'b001:  wait_bit_val = pin_bit_sel;
                            3'b010:  wait_bit_val = irq_flags_in[inst_opnd[2:0]];
                            3'b011:  wait_bit_val = ext_trig_in;
                            3'b100:  wait_bit_val = plse_pat_status;
                            default: wait_bit_val = 1'b0;
                        endcase
                        if (inst_opnd[7]) begin
                            // Edge wait (pol=1 rising 0->1, pol=0 falling 1->0)
                            if (!wait_edge_armed_q) begin
                                next_wait_edge_armed = 1'b1;
                                next_prev_wait_val   = wait_bit_val;
                                next_stalled         = 1'b1;
                            end else begin
                                edge_hit = inst_opnd[11] ? (!prev_wait_val_q && wait_bit_val)
                                                         : (prev_wait_val_q && !wait_bit_val);
                                if (edge_hit) begin
                                    next_wait_edge_armed = 1'b0;
                                end else begin
                                    next_prev_wait_val = wait_bit_val;
                                    next_stalled       = 1'b1;
                                end
                            end
                        end else begin
                            if (wait_bit_val != inst_opnd[11]) begin
                                next_stalled = 1'b1;
                            end
                        end
                    end

                    4'b0010: begin : op_in
                        if ((inst_opnd[11:9] == 3'b000) && (eff_in_c == 5'd1)) begin
                            plse_rx_sample_en = 1'b1;
                        end
                        if (plse_rx_en && (inst_opnd[11:9] == 3'b000) && (eff_in_c == 5'd1) && !plse_rx_valid) begin
                            // Advance RX FSM and latch line_err without shifting invalid symbol into ISR
                        end else if (autopush && isr_full_thresh) begin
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

                    4'b0011: begin : op_out
                        if (osr_pre_refill_en) begin
                            raw_tx_pop   = 1'b1;
                            did_pre_pull = 1'b1;
                        end else if (autopull && osr_empty_thresh && tx_fifo_empty) begin
                            next_stalled = 1'b1;
                        end

                        if (!next_stalled) begin
                            raw_osr_commit_shift = 1'b1;
                            case (inst_opnd[11:9])
                                3'b000: begin // PINS
                                    pin_wr_to_out     = 1'b1;
                                    pin_wr_use_set    = 1'b0;
                                    pin_wr_raw15      = osr_shifted_val[14:0];
                                    plse_tx_bit_valid = 1'b1;
                                    plse_tx_bit_val   = osr_shifted_val[0];
                                end
                                3'b001: next_x = osr_shifted_val;
                                3'b010: next_y = osr_shifted_val;
                                3'b011: ; // NULL
                                3'b100: begin // PINDIRS
                                    pin_wr_to_oe   = 1'b1;
                                    pin_wr_use_set = 1'b0;
                                    pin_wr_raw15   = {7'd0, osr_shifted_val[7:0]};
                                end
                                3'b101: begin // PC
                                    branch_taken  = 1'b1;
                                    branch_target = osr_shifted_val[8:0];
                                end
                                3'b110: begin // ISR
                                    raw_isr_load_en = 1'b1;
                                    isr_load_data   = osr_shifted_val;
                                    isr_load_cnt    = eff_in_c;
                                end
                                3'b111: begin // EXEC
                                    next_exec_pending = 1'b1;
                                    next_exec_instr   = osr_shifted_val;
                                end
                            endcase

                            if (!did_pre_pull && autopull && osr_post_empty_thresh && !tx_fifo_empty) begin
                                raw_osr_load_en = 1'b1;
                                osr_load_data   = tx_rdata;
                                raw_tx_pop      = 1'b1;
                            end
                        end
                    end

                    4'b0100: begin : op_push_pull
                        if (inst_opnd[11] == 1'b0) begin // PUSH ([10]=iffull, [9]=blk, [8]=chain)
                            if (inst_opnd[10] && (isr_count < ((push_thresh == 5'd0 || push_thresh > 5'd16) ? 5'd16 : push_thresh))) begin
                                // IFFULL condition not met -> no-op
                            end else if (inst_opnd[8] && cfg_chain_out_en) begin
                                // Zero-host chain_out directly into peer TX_FIFO
                                if (!peer_tx_fifo_full) begin
                                    raw_chain_tx_push = 1'b1;
                                    chain_tx_wdata    = isr;
                                    raw_isr_clear_en  = 1'b1;
                                end else if (!inst_opnd[9]) begin // noblock (blk==0)
                                    raw_isr_clear_en = 1'b1;
                                    next_rx_ovf      = 1'b1;
                                end else begin
                                    next_stalled = 1'b1;
                                end
                            end else if (!rx_fifo_full) begin
                                raw_rx_push      = 1'b1;
                                rx_wdata         = isr;
                                raw_isr_clear_en = 1'b1;
                            end else if (!inst_opnd[9]) begin // noblock (blk==0)
                                raw_isr_clear_en = 1'b1;
                                next_rx_ovf      = 1'b1;
                            end else begin
                                next_stalled = 1'b1;
                            end
                        end else begin // PULL ([10]=ifempty, [9]=blk; [8] reserved 0)
                            if (inst_opnd[10] && !osr_empty_thresh) begin
                                // IFEMPTY condition not met -> no-op
                            end else if (!tx_fifo_empty) begin
                                raw_osr_load_en = 1'b1;
                                osr_load_data   = tx_rdata;
                                raw_tx_pop      = 1'b1;
                            end else if (!inst_opnd[9]) begin // noblock (blk==0)
                                raw_osr_load_en = 1'b1;
                                osr_load_data   = reg_x;
                            end else begin
                                next_stalled = 1'b1;
                            end
                        end
                    end

                    4'b0101: begin : op_mov
                        mov_val = rf_src_val;
                        if (inst_opnd[3:0] == 4'd10) begin
                            prng_step_pulse = 1'b1;
                        end
                        case (inst_opnd[8:7])
                            2'b01:   mov_val = ~mov_val;
                            2'b10:   mov_val = bitrev16(mov_val);
                            2'b11:   mov_val = {mov_val[7:0], mov_val[15:8]};
                            default: mov_val = mov_val;
                        endcase
                        // MOV Y, Y (op=00) is NOP
                        if (!(inst_opnd[11:9] == 3'b010 && inst_opnd[8:7] == 2'b00 && inst_opnd[3:0] == 4'd2)) begin
                            case (inst_opnd[11:9])
                                3'b000: begin
                                    pin_wr_to_out         = 1'b1;
                                    pin_wr_use_set        = 1'b0;
                                    pin_wr_raw15          = mov_val[14:0];
                                    plse_set_bypass_valid = 1'b1;
                                    plse_set_bypass_val   = mov_val[1:0];
                                end
                                3'b001: next_x = mov_val;
                                3'b010: next_y = mov_val;
                                3'b011: begin
                                    next_exec_pending = 1'b1;
                                    next_exec_instr   = mov_val;
                                end
                                3'b100: begin
                                    branch_taken  = 1'b1;
                                    branch_target = mov_val[8:0];
                                end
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

                    4'b0110: begin : op_set
                        case (inst_opnd[11:9])
                            3'b000: begin // PINS
                                pin_wr_to_out         = 1'b1;
                                pin_wr_use_set        = 1'b1;
                                pin_wr_raw15          = {10'd0, inst_opnd[4:0]};
                                plse_set_bypass_valid = 1'b1;
                                plse_set_bypass_val   = inst_opnd[1:0];
                            end
                            3'b001: next_x = {11'd0, inst_opnd[4:0]};
                            3'b010: next_y = {11'd0, inst_opnd[4:0]};
                            3'b100: begin // PINDIRS
                                pin_wr_to_oe   = 1'b1;
                                pin_wr_use_set = 1'b1;
                                pin_wr_raw15   = {10'd0, inst_opnd[4:0]};
                            end
                            3'b110: begin // XBAR_OD_LSB
                                xbar_od_lsb_wr  = 1'b1;
                                xbar_od_lsb_val = inst_opnd[4:0];
                            end
                            3'b111: begin // PLSE inline control
                                plse_inline_ctrl_valid = 1'b1;
                                plse_inline_ctrl_val   = inst_opnd[4:0];
                            end
                            default: ;
                        endcase
                    end

                    4'b0111: begin : op_irq
                        fidx = inst_opnd[2:0];
                        if (inst_opnd[10]) begin
                            irq_clr_mask[fidx]  = 1'b1;
                            next_irq_wait_armed = 1'b0;
                        end else if (inst_opnd[11]) begin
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

                    4'b1000: begin : op_alu
                        case (inst_opnd[11:9]) // 8 ops (ADD/SUB share core_add_sub)
                            3'b000,
                            3'b001: alu_res = core_add_sub;
                            3'b010: alu_res = rf_src_val & alu_b;
                            3'b011: alu_res = rf_src_val | alu_b;
                            3'b100: alu_res = rf_src_val ^ alu_b;
                            3'b101: alu_res = {rf_src_val[14:0], 1'b0}; // SHL1
                            3'b110: alu_res = {1'b0, rf_src_val[15:1]}; // SHR1
                            3'b111: alu_res = (core_add_sub == 16'd0) ? 16'h0001 : 16'h0000; // CMP_EQ (shares core_add_sub)
                        endcase
                        case (inst_opnd[8:6]) // dst
                            3'b000: next_x = alu_res;
                            3'b001: next_y = alu_res;
                            3'b010: begin
                                raw_osr_load_en = 1'b1;
                                osr_load_data   = alu_res;
                            end
                            3'b011: begin
                                raw_isr_load_en = 1'b1;
                                isr_load_data   = alu_res;
                                isr_load_cnt    = 5'd0;
                            end
                            default: ; // NONE
                        endcase
                    end

                    4'b1001: begin : op_time
                        case (inst_opnd[11:10])
                            2'b00: next_ts_anchor = cfg_timestamp;
                            2'b01,
                            2'b10: begin
                                if (ts_elapsed < (inst_opnd[11] ? {6'd0, inst_opnd[9:0]} : reg_x)) begin
                                    next_stalled = 1'b1;
                                end
                            end
                            2'b11: next_ts_anchor = core_add_sub;
                        endcase
                    end

                    4'b1010: begin : op_cdr_sync
                        cdr_pin_val = pin_bit_sel;
                        if (!wait_edge_armed_q) begin
                            next_wait_edge_armed = 1'b1;
                            next_prev_wait_val   = cdr_pin_val;
                            next_stalled         = 1'b1;
                        end else begin
                            edge_hit = inst_opnd[10] ? (prev_wait_val_q != cdr_pin_val) :
                                       (inst_opnd[11] ? (!prev_wait_val_q && cdr_pin_val)
                                                      : (prev_wait_val_q && !cdr_pin_val));
                            if (edge_hit) begin
                                next_wait_edge_armed = 1'b0;
                                cdr_sync_reload_now  = 1'b1;
                            end else begin
                                next_prev_wait_val = cdr_pin_val;
                                next_stalled       = 1'b1;
                            end
                        end
                    end

                    4'b1011: begin : op_inj_ctrl
                        inj_ctrl_valid = 1'b1;
                        inj_ctrl_cmd   = inst_opnd[11:9];
                        inj_ctrl_arg   = inst_opnd[8:0];
                    end

                    4'b1100: begin : op_trace_trig
                        trace_trig_valid = 1'b1;
                        trace_trig_cmd   = inst_opnd[11:10];
                    end

                    default: ; // 1101..1111 NOP
                endcase

                // Thermometer pin mask decoder + shared single 24-bit value shifter
                pin_wr_cnt  = pin_wr_use_set ? ((set_count > 4'd5) ? 4'd5 : set_count) : out_count;
                pin_wr_base = pin_wr_use_set ? set_base : out_base;
                pin_wr_end  = {1'b0, pin_wr_base} + {2'b00, pin_wr_cnt};
                for (pb = 0; pb < 24; pb = pb + 1) begin
                    pin_wr_mask_24[pb] = (pb[4:0] >= pin_wr_base) && (pb[5:0] < pin_wr_end);
                end
                pin_wr_val_24 = (pin_wr_base < 5'd24)
                                ? (({9'd0, pin_wr_raw15} << pin_wr_base) & pin_wr_mask_24)
                                : 24'd0;
                if (pin_wr_to_out) begin
                    next_pin_out_mask = next_pin_out_mask | pin_wr_mask_24;
                    next_pin_out_val  = (next_pin_out_val & ~pin_wr_mask_24) | pin_wr_val_24;
                end
                if (pin_wr_to_oe) begin
                    next_pin_oe_mask_8 = next_pin_oe_mask_8 | pin_wr_mask_24[7:0];
                    next_pin_oe_val_8  = (next_pin_oe_val_8 & ~pin_wr_mask_24[7:0]) | pin_wr_val_24[7:0];
                end

                // Retirement, Trace Marker & Delay Update
                if (next_stalled) begin
                    next_delay        = 5'd0;
                    next_exec_pending = exec_pending;
                    next_exec_instr   = exec_instr;
                end else begin
                    next_delay = inst_delay;
                    if (act_brkpt) begin
                        next_brkpt_step_armed = 1'b0;
                    end
                    if (act_tmark) begin
                        trace_mark_pulse = 1'b1;
                    end
                    if (!branch_taken && !exec_pending) begin
                        retire_seq = 1'b1;
                    end
                end
            end
        end
    end

endmodule
/* verilator lint_on DECLFILENAME */

/**
 * Protocol Micro-Engine Core v3.1 (24-bit ISA + [31:24] Tags, 512x32 SRAM Fetch).
 *
 * Upgrades over v2.0 `pe_core.sv` per `docs/ARCHITECTURE.md` §3–§4:
 *   - Replaces 32x18 DFF IMEM + 32:1 mux with `pe_fetch` driving external
 *     512x32 IHP SRAM (`RM_IHPSG13_1P_512x32`) + 2-word prefetch Skid FIFO.
 *   - Implements 32-bit ISA v3.1:
 *       [31]    odd parity check -> `sram_parity_err_out`
 *       [26]    `TRACE_MARK`
 *       [25]    `FAULT_ARM`
 *       [24]    `BRKPT` (+ `dbg_step` single-step)
 *       [23:21] 3-bit Dynamic OE Side-Set
 *       [20:16] 5-bit Inline Delay (0..31 cycles)
 *       [15:12] 4-bit Opcode (`JMP, WAIT, IN, OUT, PUSH/PULL, MOV, SET, IRQ,
 *                             ALU, TIME, CDR_SYNC, INJ_CTRL, TRACE_TRIG, NOP`)
 *       [11:0]  12-bit Operand
 */
module pe_core #(
    parameter logic [4:0] DEFAULT_OUT_BASE = 5'd10,
    parameter logic [4:0] DEFAULT_IN_BASE  = 5'd0
) (
    input  wire        clk,
    /* verilator lint_off SYNCASYNCNET */
    input  wire        rst_n,
    /* verilator lint_on SYNCASYNCNET */
    input  wire        ena,
    input  wire        core_en,
    input  wire        sw_rst,
    input  wire        dbg_step,

    // Program memory write interface (from Host SPI, active when !core_en)
    input  wire        imem_wr_en,
    input  wire [8:0]  imem_wr_addr,
    input  wire [31:0] imem_wr_data,

    // Registered boundary interface to external 512x32 SRAM macro
    output wire [8:0]  imem_sram_addr,
    output wire        imem_sram_men,   // Top-level MUST gate .A_MEN(imem_sram_men & ena)
    output wire        imem_sram_ren,
    output wire        imem_sram_wen,
    output wire [31:0] imem_sram_wdata,
    input  wire [31:0] imem_sram_dout,

    // Configuration registers (from Host SPI)
    input  wire [15:0] cfg_div_int,
    input  wire [7:0]  cfg_div_frac,
    input  wire [15:0] cfg_wrap_target, // [8:0]=wrap_target, [13:9]=jmp_pin, [14]=ss_oe_en, [15]=cdr_en
    input  wire [15:0] cfg_wrap_end,    // [8:0]=wrap_end, [15:9]=cdr_phase_offs (signed 7-bit)
    input  wire [15:0] cfg_shift_ctrl,  // [4:0]=pull_th, [9:5]=push_th, [10]=autopull, [11]=autopush, [12]=out_dir, [13]=in_dir, [14]=ss_en, [15]=rx_destuff_en
    input  wire [15:0] cfg_pin_base,    // [4:0]=out_base, [9:5]=set_base, [14:10]=in_base
    input  wire [15:0] cfg_pin_side,    // [4:0]=ss_pin_a, [9:5]=ss_pin_b, [14:10]=ss_oe_pin
    input  wire [7:0]  cfg_pin_width,   // [3:0]=out_count, [7:4]=set_count
    input  wire        cfg_chain_out_en,// SYS_CTRL.chain_01 (Core0) / SYS_CTRL.chain_10 (Core1)

    // Host, Chain-In & Trace-Stream FIFO access (every FIFO stays strictly single-writer / single-reader)
    input  wire        host_tx_push,
    input  wire [15:0] host_tx_data,
    input  wire        chain_rx_push,
    input  wire [15:0] chain_rx_data,
    input  wire        stream_tx_push,
    input  wire [15:0] stream_tx_data,
    output wire        stream_tx_ack,
    input  wire        host_rx_pop,
    input  wire        stream_rx_pop,
    output wire        stream_rx_ack,
    output wire [15:0] host_rx_data,
    output wire        tx_fifo_full,
    output wire        tx_fifo_empty,
    output wire        rx_fifo_full,
    output wire        rx_fifo_empty,

    // Zero-host peer PUSH (dir=0, chain=1) output port
    input  wire        peer_tx_fifo_full,
    output logic       chain_tx_push,
    output logic [15:0] chain_tx_wdata,

    // Pin inputs, EXT_TRIG, PAT_MATCH, TIMESTAMP & inter-core IRQ
    input  wire [23:0] pin_in_filt,
    input  wire        ext_trig_in,
    input  wire [7:0]  irq_flags_in,
    input  wire [15:0] cfg_timestamp,
    output logic [7:0] irq_set_mask,
    output logic [7:0] irq_clr_mask,

    // U-PLSE & Sideband interfaces
    input  wire        plse_hold,
    input  wire [31:0] plse_crc_val,
    input  wire        plse_pat_status,
    input  wire        cdr_resync_pulse,
    input  wire [15:0] prng_lo_in,
    output logic       prng_step_pulse,
    input  wire        plse_rx_en,
    input  wire        plse_rx_bit,
    input  wire        plse_rx_valid,
    output wire        core_clk_en_out,
    output wire [15:0] last_eff_div_out,
    output logic       plse_rx_sample_en,
    output logic       plse_rx_push_blk,
    output logic       plse_tx_bit_valid,
    output logic       plse_tx_bit_val,
    output logic [4:0] plse_tx_delay,
    output logic       plse_fault_arm,
    output logic       plse_set_bypass_valid,
    output logic [1:0] plse_set_bypass_val,
    output logic       plse_inline_ctrl_valid,
    output logic [4:0] plse_inline_ctrl_val,
    output logic       xbar_od_lsb_wr,
    output logic [4:0] xbar_od_lsb_val,
    output logic       inj_ctrl_valid,
    output logic [2:0] inj_ctrl_cmd,
    output logic [8:0] inj_ctrl_arg,
    output logic       trace_trig_valid,
    output logic [1:0] trace_trig_cmd,
    output logic       trace_mark_pulse,

    // Pin drive outputs (registered state for loopback and combinational next-state for pad FFs)
    output logic [23:0] pin_out_mask,
    output logic [23:0] pin_out_val,
    output wire  [23:0] pin_oe_mask,
    output wire  [23:0] pin_oe_val,
    output logic [23:0] next_pin_out_mask,
    output logic [23:0] next_pin_out_val,
    output wire  [23:0] next_pin_oe_mask,
    output wire  [23:0] next_pin_oe_val,

    // Debug & Status outputs
    output logic        stalled_out,
    output wire         fetch_stall_out,
    output wire  [8:0]  pc_out,
    output logic        brkpt_hit_out,
    output logic        sram_parity_err_out,
    output logic        rx_ovf_out
);

    wire sw_rst_eff       = ena && sw_rst;
    wire imem_wr_en_eff   = ena && imem_wr_en;

    // -----------------------------------------------------------------------
    // 1. Decode Configuration Registers
    // -----------------------------------------------------------------------
    wire [8:0] wrap_target = cfg_wrap_target[8:0];
    wire [4:0] jmp_pin     = cfg_wrap_target[13:9];
    wire       sideset_oe_en = cfg_wrap_target[14];
    wire       cdr_en        = cfg_wrap_target[15];

    wire [8:0] wrap_end       = cfg_wrap_end[8:0];
    wire signed [6:0] cdr_trim = $signed(cfg_wrap_end[15:9]);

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

    // Signed-trim CDR reload: clamp((DIV_INT >> 1) + trim, 1, DIV_INT) - 1
    wire [15:0] div_int_eff = {cfg_div_int[15:1], cfg_div_int[0] | (cfg_div_int[15:1] == 15'd0)};
    wire signed [16:0] cdr_m1_sum =
        $signed({2'b00, div_int_eff[15:1]}) + $signed({{10{cdr_trim[6]}}, cdr_trim}) - 17'sd1;
    wire        cdr_upper_hit = (div_int_eff[15:7] == 9'd0) && (cdr_m1_sum[7:0] >= {1'b0, div_int_eff[6:0]});
    wire [15:0] cdr_reload_m1 =
        cdr_m1_sum[16] ? 16'd0 :
        cdr_upper_hit  ? {9'd0, div_int_eff[6:0] - 7'd1} :
                         cdr_m1_sum[15:0];

    // -----------------------------------------------------------------------
    // 2. 2-Cycle Registered-Boundary SRAM Fetch & 2-Word Skid FIFO (`pe_fetch`)
    // -----------------------------------------------------------------------
    logic        retire_seq;
    logic        branch_taken;
    logic [8:0]  branch_target;

    wire         ir_valid;
    wire [31:0]  ir_word;
    wire [8:0]   ir_pc;
    wire         ir_brkpt;
    wire         ir_fault_arm;
    wire         ir_trace_mark;
    wire         ir_parity_err;
    wire         fetch_stall_raw;

    wire [1:0]   fetch_state_unused;
    wire [1:0]   skid_occ_unused;
    wire         sram_rd_s1_unused;
    wire [8:0]   skid_pc0_unused, skid_pc1_unused, sram_rd_s1_pc_unused;
    wire [8:0]   prefetch_pc_unused, refill_target_unused, resume_pc_unused;
`ifdef FORMAL
    wire [31:0]  skid0_unused, skid1_unused;
    wire         ir_valid_q_unused;
`endif

    pe_fetch u_fetch (
        .clk             (clk),
        .rst_n           (rst_n),
        .ena             (ena),
        .core_en         (core_en),
        .sw_rst          (sw_rst_eff),
        .cfg_wrap_target (wrap_target),
        .cfg_wrap_end    (wrap_end),
        .imem_wr_en      (imem_wr_en_eff),
        .imem_wr_addr    (imem_wr_addr),
        .imem_wr_data    (imem_wr_data),
        .retire_seq      (retire_seq),
        .branch_taken    (branch_taken),
        .branch_target   (branch_target),
        .ir_valid        (ir_valid),
        .ir_word         (ir_word),
        .ir_pc           (ir_pc),
        .ir_brkpt        (ir_brkpt),
        .ir_fault_arm    (ir_fault_arm),
        .ir_trace_mark   (ir_trace_mark),
        .ir_parity_err   (ir_parity_err),
        .fetch_stall     (fetch_stall_raw),
        .sram_addr_q     (imem_sram_addr),
        .sram_men_q      (imem_sram_men),
        .sram_ren_q      (imem_sram_ren),
        .sram_wen_q      (imem_sram_wen),
        .sram_wdata_q    (imem_sram_wdata),
        .sram_dout       (imem_sram_dout),
        .fetch_state_o   (fetch_state_unused),
        .skid_occ_o      (skid_occ_unused),
        .sram_rd_s1_o    (sram_rd_s1_unused),
        .skid_pc0_o      (skid_pc0_unused),
        .skid_pc1_o      (skid_pc1_unused),
        .sram_rd_s1_pc_o (sram_rd_s1_pc_unused),
        .prefetch_pc_o   (prefetch_pc_unused),
        .refill_target_o (refill_target_unused),
        .resume_pc_o     (resume_pc_unused)
`ifdef FORMAL
        ,
        .skid0_o         (skid0_unused),
        .skid1_o         (skid1_unused),
        .ir_valid_q_o    (ir_valid_q_unused)
`endif
    );

    assign pc_out = ir_pc;

    // -----------------------------------------------------------------------
    // 3. 16.8 Fixed-Point Fractional Clock Divider + CDR Reload
    // -----------------------------------------------------------------------
    logic [15:0] div_cnt;
    logic [7:0]  frac_accum;
    logic [15:0] last_eff_div_raw_q;
    wire  [15:0] last_eff_div = last_eff_div_raw_q ^ 16'd1;

    logic [4:0]  delay_cnt;
    logic        exec_pending;
    logic [15:0] exec_instr;

    wire need_ir_now     = (delay_cnt == 5'd0) && !exec_pending;
    wire fetch_stall     = core_en && (div_cnt == 16'd0) && need_ir_now && !ir_valid;
    wire raw_core_clk_en = core_en && (div_cnt == 16'd0) && (!need_ir_now || ir_valid);

    wire [8:0]  div_accum_sum = {1'b0, frac_accum} + {1'b0, cfg_div_frac};
    wire [15:0] cur_eff_div   = div_int_eff + {15'd0, div_accum_sum[8]};

    assign fetch_stall_out  = fetch_stall;
    assign core_clk_en_out  = raw_core_clk_en;
    assign last_eff_div_out = (div_cnt == 16'd0) ? cur_eff_div : last_eff_div;

    logic cdr_sync_reload_now;
    wire [15:0] div_sub_out = ((div_cnt == 16'd0) ? div_int_eff : div_cnt) - 16'd1;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            div_cnt            <= 16'd0;
            frac_accum         <= 8'd0;
            last_eff_div_raw_q <= 16'd0;
        end else if (sw_rst_eff) begin
            div_cnt            <= 16'd0;
            frac_accum         <= 8'd0;
            last_eff_div_raw_q <= 16'd0;
        end else if (ena && core_en) begin
            if ((cdr_en && cdr_resync_pulse) || (raw_core_clk_en && cdr_sync_reload_now)) begin
                div_cnt            <= cdr_reload_m1;
                last_eff_div_raw_q <= cur_eff_div ^ 16'd1;
            end else if (fetch_stall) begin
                // Hold divider at zero while waiting for SRAM refill (REFILL1/2)
                div_cnt <= 16'd0;
            end else if (div_cnt == 16'd0) begin
                frac_accum         <= div_accum_sum[7:0];
                last_eff_div_raw_q <= cur_eff_div ^ 16'd1;
                div_cnt            <= div_accum_sum[8] ? div_int_eff : div_sub_out;
            end else begin
                div_cnt <= div_sub_out;
            end
        end
    end

    // -----------------------------------------------------------------------
    // 4. TX / RX FIFOs and 16-bit OSR / ISR Shifters
    // -----------------------------------------------------------------------
    logic        raw_tx_pop;
    wire  [15:0] tx_rdata;
    wire         tx_almost_full_unused;
    wire  [2:0]  tx_count_unused;
    logic        raw_rx_push;
    logic [15:0] rx_wdata;
    wire         rx_almost_full_unused;
    wire  [2:0]  rx_count_unused;

    wire [15:0] tx_wr_data = chain_rx_push ? chain_rx_data :
                             (host_tx_push ? host_tx_data : stream_tx_data);
    wire tx_pop            = ena && raw_tx_pop;
    wire rx_push           = ena && raw_rx_push;

    // pe_trace gates its entire always_ff on ena; keep ena off stream_*_ack -> wr_ptr_p1 path.
    assign stream_tx_ack   = stream_tx_push && !tx_fifo_full && !host_tx_push && !chain_rx_push;
    assign stream_rx_ack   = stream_rx_pop  && !rx_fifo_empty && !host_rx_pop;
    wire tx_wr_en          = ena && (host_tx_push || chain_rx_push || stream_tx_ack);
    wire rx_rd_en          = ena && (host_rx_pop  || stream_rx_ack);

    pe_fifo #(.WIDTH(16), .DEPTH(4)) u_tx_fifo (
        .clk         (clk),
        .rst_n       (rst_n),
        .sw_rst      (sw_rst_eff),
        .wr_en       (tx_wr_en),
        .wr_data     (tx_wr_data),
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
        .rd_en       (rx_rd_en),
        .rd_data     (host_rx_data),
        .full        (rx_fifo_full),
        .empty       (rx_fifo_empty),
        .almost_full (rx_almost_full_unused),
        .count       (rx_count_unused)
    );

    wire [23:0] pins_in_shifted_24 = (in_base < 5'd24) ? (pin_in_filt >> in_base) : 24'd0;
    wire [15:0] pins_in_base16     = pins_in_shifted_24[15:0];
    wire [23:0] ss_mask_a_24       = (ss_pin_a  < 5'd24) ? (24'd1 << ss_pin_a) : 24'd0;
    wire [23:0] ss_mask_b_24       = (ss_pin_b  < 5'd24) ? (24'd1 << ss_pin_b) : 24'd0;
    wire [7:0]  ss_mask_oe_8       = (ss_oe_pin < 5'd8)  ? (8'd1 << ss_oe_pin[2:0]) : 8'd0;

    // Internal 8-bit OE storage (only uio_oe[7:0] exists physically on pad boundary)
    logic [7:0] pin_oe_mask_8;
    logic [7:0] pin_oe_val_8;
    logic [7:0] next_pin_oe_mask_8;
    logic [7:0] next_pin_oe_val_8;
    assign pin_oe_mask      = {16'd0, pin_oe_mask_8};
    assign pin_oe_val       = {16'd0, pin_oe_val_8};
    assign next_pin_oe_mask = {16'd0, next_pin_oe_mask_8};
    assign next_pin_oe_val  = {16'd0, next_pin_oe_val_8};

    // -----------------------------------------------------------------------
    // 5. Execution & Status Registers + Instruction Decode (ISA v3.1)
    // -----------------------------------------------------------------------
    logic [15:0] reg_x;
    logic [15:0] reg_y;
    logic [15:0] ts_anchor_q;
    logic        irq_wait_armed;
    logic        wait_edge_armed_q;
    logic        prev_wait_val_q;
    logic        brkpt_step_armed_q;

    wire [15:0] status_word = {
        8'd0,
        rx_ovf_out,
        sram_parity_err_out,
        brkpt_hit_out,
        plse_pat_status,
        rx_fifo_full,
        rx_fifo_empty,
        tx_fifo_full,
        tx_fifo_empty
    };

    wire [23:0] active_instr = exec_pending ? {8'd0, exec_instr} : ir_word[23:0];
    wire        act_brkpt    = !exec_pending && ir_brkpt;
    wire        act_fault    = !exec_pending && ir_fault_arm;
    wire        act_tmark    = !exec_pending && ir_trace_mark;
    wire        act_parity   = !exec_pending && ir_parity_err;

    wire [2:0]  inst_side    = active_instr[23:21];
    wire [4:0]  inst_delay   = active_instr[20:16];
    wire [3:0]  inst_op      = active_instr[15:12];
    wire [11:0] inst_opnd    = active_instr[11:0];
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

    wire osr_commit_shift = ena && raw_osr_commit_shift;
    wire osr_load_en      = ena && raw_osr_load_en;
    wire isr_commit_shift = ena && raw_isr_commit_shift;
    wire isr_clear_en     = ena && raw_isr_clear_en;
    wire isr_load_en      = ena && raw_isr_load_en;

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

    // Shared single 24:1 pin input mux across JMP PIN, WAIT GPIO/IN_PIN, and CDR_SYNC
    wire [5:0] wait_in_idx = {1'b0, in_base} + {1'b0, inst_opnd[4:0]};
    wire [5:0] pin_bit_idx = (inst_op == 4'b0000) ? {1'b0, jmp_pin} :
                             ((inst_op == 4'b0001) && (inst_opnd[10:8] == 3'b001)) ? wait_in_idx :
                             {1'b0, inst_opnd[4:0]};
    wire       pin_bit_sel = (pin_bit_idx < 6'd24) ? pin_in_filt[pin_bit_idx[4:0]] : 1'b0;

    // Shared single 11:1 x 16-bit register-file source mux across MOV, IN, and ALU srcA
    logic [3:0]  rf_src_sel;
    logic [15:0] rf_src_val;
    always_comb begin : comb_rf_src_mux
        case (inst_op)
            4'b0101: rf_src_sel = inst_opnd[3:0]; // MOV src
            4'b0010: begin                        // IN src
                case (inst_opnd[11:9])
                    3'b000: rf_src_sel = 4'd0;    // PINS
                    3'b001: rf_src_sel = 4'd1;    // X
                    3'b010: rf_src_sel = 4'd2;    // Y
                    3'b011: rf_src_sel = 4'd3;    // NULL
                    3'b100: rf_src_sel = 4'd5;    // ISR
                    3'b101: rf_src_sel = 4'd6;    // OSR
                    3'b110: rf_src_sel = 4'd4;    // STATUS
                    3'b111: rf_src_sel = 4'd7;    // CRC_LO
                endcase
            end
            4'b1000: begin                        // ALU srcA
                case (inst_opnd[5:3])
                    3'd0: rf_src_sel = 4'd1;      // X
                    3'd1: rf_src_sel = 4'd2;      // Y
                    3'd2: rf_src_sel = 4'd6;      // OSR
                    3'd3: rf_src_sel = 4'd5;      // ISR
                    3'd4: rf_src_sel = 4'd3;      // NULL
                    3'd5: rf_src_sel = 4'd7;      // CRC_LO
                    3'd6: rf_src_sel = 4'd4;      // STATUS
                    3'd7: rf_src_sel = 4'd9;      // TIMESTAMP
                endcase
            end
            default: rf_src_sel = 4'd3;
        endcase
        case (rf_src_sel)
            4'd0:    rf_src_val = pins_in_base16;
            4'd1:    rf_src_val = reg_x;
            4'd2:    rf_src_val = reg_y;
            4'd3:    rf_src_val = 16'd0;
            4'd4:    rf_src_val = status_word;
            4'd5:    rf_src_val = isr;
            4'd6:    rf_src_val = osr;
            4'd7:    rf_src_val = plse_crc_val[15:0];
            4'd8:    rf_src_val = plse_crc_val[31:16];
            4'd9:    rf_src_val = cfg_timestamp;
            4'd10:   rf_src_val = prng_lo_in;
            default: rf_src_val = 16'd0;
        endcase
    end

    always_comb begin : comb_shifter_inputs
        osr_pre_refill_en = autopull && osr_empty_thresh && !tx_fifo_empty;
        osr_shift_cnt     = inst_opnd[4:0];
        isr_shift_cnt     = inst_opnd[4:0];
        isr_in_data       = (plse_rx_en && (eff_in_c == 5'd1) && (inst_opnd[11:9] == 3'b000))
                            ? {15'd0, plse_rx_bit}
                            : rf_src_val;
    end

    pe_shifter u_shifter (
        .clk                   (clk),
        .rst_n                 (rst_n),
        .sw_rst                (sw_rst_eff),
        .is_in_op              (inst_op == 4'b0010),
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
    // 6. Combinational Instruction Execution Engine (ISA v3.1, ena-free boundary)
    // -----------------------------------------------------------------------
    logic [4:0]  next_delay;
    logic [15:0] next_x, next_y, next_ts_anchor;
    logic        next_stalled;
    logic        next_exec_pending;
    logic [15:0] next_exec_instr;
    logic        next_irq_wait_armed;
    logic        next_wait_edge_armed;
    logic        next_prev_wait_val;
    logic        next_brkpt_hit;
    logic        next_brkpt_step_armed;
    logic        next_parity_err;
    logic        next_rx_ovf;
    logic        raw_chain_tx_push;

    pe_core_exec u_exec (
        .sw_rst                 (sw_rst),
        .raw_core_clk_en        (raw_core_clk_en),
        .plse_hold              (plse_hold),
        .act_parity             (act_parity),
        .act_brkpt              (act_brkpt),
        .act_fault              (act_fault),
        .act_tmark              (act_tmark),
        .inst_side              (inst_side),
        .inst_delay             (inst_delay),
        .inst_op                (inst_op),
        .inst_opnd              (inst_opnd),
        .eff_in_c               (eff_in_c),
        .sideset_en             (sideset_en),
        .sideset_oe_en          (sideset_oe_en),
        .ss_mask_a_24           (ss_mask_a_24),
        .ss_mask_b_24           (ss_mask_b_24),
        .ss_mask_oe_8           (ss_mask_oe_8),
        .out_base               (out_base),
        .set_base               (set_base),
        .out_count              (out_count),
        .set_count              (set_count),
        .autopull               (autopull),
        .autopush               (autopush),
        .push_thresh            (push_thresh),
        .cfg_chain_out_en       (cfg_chain_out_en),
        .delay_cnt              (delay_cnt),
        .reg_x                  (reg_x),
        .reg_y                  (reg_y),
        .ts_anchor_q            (ts_anchor_q),
        .cfg_timestamp          (cfg_timestamp),
        .stalled_out            (stalled_out),
        .exec_pending           (exec_pending),
        .exec_instr             (exec_instr),
        .irq_wait_armed         (irq_wait_armed),
        .wait_edge_armed_q      (wait_edge_armed_q),
        .prev_wait_val_q        (prev_wait_val_q),
        .brkpt_hit_out          (brkpt_hit_out),
        .brkpt_step_armed_q     (brkpt_step_armed_q),
        .sram_parity_err_out    (sram_parity_err_out),
        .rx_ovf_out             (rx_ovf_out),
        .pin_out_mask           (pin_out_mask),
        .pin_out_val            (pin_out_val),
        .pin_oe_mask_8          (pin_oe_mask_8),
        .pin_oe_val_8           (pin_oe_val_8),
        .pin_bit_sel            (pin_bit_sel),
        .rf_src_val             (rf_src_val),
        .irq_flags_in           (irq_flags_in),
        .ext_trig_in            (ext_trig_in),
        .plse_pat_status        (plse_pat_status),
        .plse_rx_en             (plse_rx_en),
        .plse_rx_valid          (plse_rx_valid),
        .tx_rdata               (tx_rdata),
        .tx_fifo_empty          (tx_fifo_empty),
        .rx_fifo_full           (rx_fifo_full),
        .peer_tx_fifo_full      (peer_tx_fifo_full),
        .osr                    (osr),
        .osr_empty_thresh       (osr_empty_thresh),
        .osr_shifted_val        (osr_shifted_val),
        .osr_post_empty_thresh  (osr_post_empty_thresh),
        .osr_pre_refill_en      (osr_pre_refill_en),
        .isr                    (isr),
        .isr_count              (isr_count),
        .isr_next_val           (isr_next_val),
        .isr_full_thresh        (isr_full_thresh),
        .next_delay             (next_delay),
        .next_x                 (next_x),
        .next_y                 (next_y),
        .next_ts_anchor         (next_ts_anchor),
        .next_stalled           (next_stalled),
        .next_exec_pending      (next_exec_pending),
        .next_exec_instr        (next_exec_instr),
        .next_irq_wait_armed    (next_irq_wait_armed),
        .next_wait_edge_armed   (next_wait_edge_armed),
        .next_prev_wait_val     (next_prev_wait_val),
        .next_brkpt_hit         (next_brkpt_hit),
        .next_brkpt_step_armed  (next_brkpt_step_armed),
        .next_parity_err        (next_parity_err),
        .next_rx_ovf            (next_rx_ovf),
        .next_pin_out_mask      (next_pin_out_mask),
        .next_pin_out_val       (next_pin_out_val),
        .next_pin_oe_mask_8     (next_pin_oe_mask_8),
        .next_pin_oe_val_8      (next_pin_oe_val_8),
        .retire_seq             (retire_seq),
        .branch_taken           (branch_taken),
        .branch_target          (branch_target),
        .raw_tx_pop             (raw_tx_pop),
        .raw_rx_push            (raw_rx_push),
        .rx_wdata               (rx_wdata),
        .raw_chain_tx_push      (raw_chain_tx_push),
        .chain_tx_wdata         (chain_tx_wdata),
        .raw_osr_commit_shift   (raw_osr_commit_shift),
        .raw_osr_load_en        (raw_osr_load_en),
        .osr_load_data          (osr_load_data),
        .raw_isr_commit_shift   (raw_isr_commit_shift),
        .raw_isr_clear_en       (raw_isr_clear_en),
        .raw_isr_load_en        (raw_isr_load_en),
        .isr_load_data          (isr_load_data),
        .isr_load_cnt           (isr_load_cnt),
        .irq_set_mask           (irq_set_mask),
        .irq_clr_mask           (irq_clr_mask),
        .plse_tx_bit_valid      (plse_tx_bit_valid),
        .plse_tx_bit_val        (plse_tx_bit_val),
        .plse_tx_delay          (plse_tx_delay),
        .plse_rx_sample_en      (plse_rx_sample_en),
        .plse_rx_push_blk       (plse_rx_push_blk),
        .plse_fault_arm         (plse_fault_arm),
        .plse_set_bypass_valid  (plse_set_bypass_valid),
        .plse_set_bypass_val    (plse_set_bypass_val),
        .plse_inline_ctrl_valid (plse_inline_ctrl_valid),
        .plse_inline_ctrl_val   (plse_inline_ctrl_val),
        .xbar_od_lsb_wr         (xbar_od_lsb_wr),
        .xbar_od_lsb_val        (xbar_od_lsb_val),
        .inj_ctrl_valid         (inj_ctrl_valid),
        .inj_ctrl_cmd           (inj_ctrl_cmd),
        .inj_ctrl_arg           (inj_ctrl_arg),
        .trace_trig_valid       (trace_trig_valid),
        .trace_trig_cmd         (trace_trig_cmd),
        .trace_mark_pulse       (trace_mark_pulse),
        .cdr_sync_reload_now    (cdr_sync_reload_now),
        .prng_step_pulse        (prng_step_pulse)
    );

    assign chain_tx_push = raw_chain_tx_push;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            delay_cnt           <= 5'd0;
            reg_x               <= 16'd0;
            reg_y               <= 16'd0;
            ts_anchor_q         <= 16'd0;
            exec_pending        <= 1'b0;
            irq_wait_armed      <= 1'b0;
            wait_edge_armed_q   <= 1'b0;
            prev_wait_val_q     <= 1'b0;
            brkpt_hit_out       <= 1'b0;
            brkpt_step_armed_q  <= 1'b0;
            sram_parity_err_out <= 1'b0;
            rx_ovf_out          <= 1'b0;
            stalled_out         <= 1'b0;
            pin_out_mask        <= 24'd0;
            pin_out_val         <= 24'd0;
            pin_oe_mask_8       <= 8'd0;
            pin_oe_val_8        <= 8'd0;
        end else if (sw_rst_eff) begin
            delay_cnt           <= 5'd0;
            reg_x               <= 16'd0;
            reg_y               <= 16'd0;
            ts_anchor_q         <= 16'd0;
            exec_pending        <= 1'b0;
            irq_wait_armed      <= 1'b0;
            wait_edge_armed_q   <= 1'b0;
            prev_wait_val_q     <= 1'b0;
            brkpt_hit_out       <= 1'b0;
            brkpt_step_armed_q  <= 1'b0;
            sram_parity_err_out <= 1'b0;
            rx_ovf_out          <= 1'b0;
            stalled_out         <= 1'b0;
            pin_out_mask        <= 24'd0;
            pin_out_val         <= 24'd0;
            pin_oe_mask_8       <= 8'd0;
            pin_oe_val_8        <= 8'd0;
        end else if (ena) begin
            // Latch host single-step pulse across divider ticks so dbg_step is never missed
            if (dbg_step) begin
                brkpt_step_armed_q <= 1'b1;
                brkpt_hit_out      <= 1'b0;
            end

            if (raw_core_clk_en) begin
                delay_cnt           <= next_delay;
                reg_x               <= next_x;
                reg_y               <= next_y;
                ts_anchor_q         <= next_ts_anchor;
                exec_pending        <= next_exec_pending;
                exec_instr          <= next_exec_instr;
                irq_wait_armed      <= next_irq_wait_armed;
                wait_edge_armed_q   <= next_wait_edge_armed;
                prev_wait_val_q     <= next_prev_wait_val;
                if (!dbg_step) begin
                    brkpt_hit_out      <= next_brkpt_hit;
                    brkpt_step_armed_q <= next_brkpt_step_armed;
                end
                sram_parity_err_out <= next_parity_err;
                rx_ovf_out          <= next_rx_ovf;
                stalled_out         <= next_stalled;
                pin_out_mask        <= next_pin_out_mask;
                pin_out_val         <= next_pin_out_val;
                pin_oe_mask_8       <= next_pin_oe_mask_8;
                pin_oe_val_8        <= next_pin_oe_val_8;
            end
        end
    end

    wire _unused_core_v31 = &{
        DEFAULT_OUT_BASE, DEFAULT_IN_BASE,
        cfg_shift_ctrl[15], cfg_pin_base[15], cfg_pin_side[15],
        ir_word[31:24],
        pins_in_shifted_24[23:16],
        osr_count, isr_next_cnt,
        fetch_stall_raw,
        tx_almost_full_unused, tx_count_unused,
        rx_almost_full_unused, rx_count_unused,
        fetch_state_unused, skid_occ_unused, sram_rd_s1_unused,
        skid_pc0_unused, skid_pc1_unused, sram_rd_s1_pc_unused,
        prefetch_pc_unused, refill_target_unused, resume_pc_unused
`ifdef FORMAL
        , skid0_unused, skid1_unused, ir_valid_q_unused
`endif
    };

`ifdef FORMAL
    pe_core_formal u_formal_core (
        .clk                 (clk),
        .rst_n               (rst_n),
        .ena                 (ena),
        .core_en             (core_en),
        .sw_rst              (sw_rst_eff),
        .pc_out              (pc_out),
        .delay_cnt           (delay_cnt),
        .exec_pending        (exec_pending),
        .stalled_out         (stalled_out),
        .brkpt_hit_out       (brkpt_hit_out),
        .sram_parity_err_out (sram_parity_err_out),
        .rx_ovf_out          (rx_ovf_out),
        .plse_hold           (plse_hold),
        .core_clk_en         (raw_core_clk_en),
        .next_stalled        (next_stalled)
    );
`endif

endmodule

`default_nettype wire
