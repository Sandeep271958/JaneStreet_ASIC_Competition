`default_nettype none

/* verilator lint_off DECLFILENAME */
/**
 * Lean pure-combinational, ena-free execute engine extracted from pe_core (BUG-50/BUG-51).
 *
 * Kept unparameterized so LibreLane SYNTH_KEEP_HIERARCHY_MODULES=["pe_core_exec"]
 * blocks Yosys/ABC from folding chip-enable (ena) into comb_execute or sharing
 * cross-die gates between Core 0 and Core 1, while emitting only write-enables
 * and a shared 16-bit wb_data bus (eliminating double hold-muxes and insbuf bloat).
 */
module pe_core_exec (
    input  wire        sw_rst,
    input  wire        raw_core_clk_en,
    input  wire        plse_hold,
    input  wire        delay_nz,

    input  wire        act_parity,
    input  wire        act_brkpt,
    input  wire        act_fault,
    input  wire        act_tmark,

    input  wire [3:0]  inst_op,
    input  wire [11:0] inst_opnd,
    input  wire [4:0]  eff_in_c,

    input  wire        autopull,
    input  wire        autopush,
    input  wire [4:0]  push_thresh,
    input  wire        cfg_chain_out_en,

    input  wire [15:0] reg_x,
    input  wire [15:0] reg_y,
    input  wire [15:0] ts_anchor_q,
    input  wire [15:0] cfg_timestamp,

    input  wire        stalled_out,
    input  wire        exec_pending,

    input  wire        irq_wait_armed,
    input  wire        wait_edge_armed_q,
    input  wire        prev_wait_val_q,

    input  wire        brkpt_hit_out,
    input  wire        brkpt_step_armed_q,
    input  wire        sram_parity_err_out,
    input  wire        rx_ovf_out,

    input  wire        pin_bit_sel,
    input  wire [15:0] rf_src_val,
    input  wire [7:0]  irq_flags_in,
    input  wire        ext_trig_in,
    input  wire        plse_pat_status,

    input  wire        plse_rx_en,
    input  wire        plse_rx_valid,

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
    input  wire        isr_full_thresh,

    output logic [15:0] wb_data,
    output logic        we_x,
    output logic        we_y,
    output logic        we_ts_anchor,
    output logic        we_exec_instr,
    output logic        delay_dec_en,
    output logic        exec_apply_ss,

    output logic        pin_wr_to_out,
    output logic        pin_wr_to_oe,
    output logic        pin_wr_use_set,

    output logic        next_stalled,
    output logic        next_exec_pending,
    output logic        next_irq_wait_armed,
    output logic        next_wait_edge_armed,
    output logic        next_prev_wait_val,
    output logic        next_brkpt_hit,
    output logic        next_brkpt_step_armed,
    output logic        next_parity_err,
    output logic        next_rx_ovf,

    output logic        retire_seq,
    output logic        branch_taken,
    output logic        branch_from_wb,

    output logic        raw_tx_pop,
    output logic        raw_rx_push,
    output logic        rx_wdata_use_next,
    output logic        raw_chain_tx_push,

    output logic        raw_osr_commit_shift,
    output logic        raw_osr_load_en,
    output logic        osr_load_from_tx,

    output logic        raw_isr_commit_shift,
    output logic        raw_isr_clear_en,
    output logic        raw_isr_load_en,
    output logic        isr_load_use_eff_c,

    output logic        irq_do_set,
    output logic        irq_do_clr,

    output logic        plse_tx_bit_valid,
    output logic        plse_rx_sample_en,
    output logic        plse_fault_arm,
    output logic        plse_set_bypass_valid,
    output logic        plse_inline_ctrl_valid,
    output logic        xbar_od_lsb_wr,
    output logic        inj_ctrl_valid,
    output logic        trace_trig_valid,
    output logic        trace_mark_pulse,
    output logic        cdr_sync_reload_now,
    output logic        prng_step_pulse
);

    logic        did_pre_pull;
    logic        wait_bit_val;
    logic        cdr_pin_val;
    logic        edge_hit;
    logic        taken;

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
        wb_data                = 16'd0;
        we_x                   = 1'b0;
        we_y                   = 1'b0;
        we_ts_anchor           = 1'b0;
        we_exec_instr          = 1'b0;
        delay_dec_en           = 1'b0;
        exec_apply_ss          = 1'b0;

        pin_wr_to_out          = 1'b0;
        pin_wr_to_oe           = 1'b0;
        pin_wr_use_set         = 1'b0;

        next_stalled           = stalled_out;
        next_exec_pending      = exec_pending;
        next_irq_wait_armed    = irq_wait_armed;
        next_wait_edge_armed   = wait_edge_armed_q;
        next_prev_wait_val     = prev_wait_val_q;
        next_brkpt_hit         = brkpt_hit_out;
        next_brkpt_step_armed  = brkpt_step_armed_q;
        next_parity_err        = sram_parity_err_out;
        next_rx_ovf            = rx_ovf_out;

        retire_seq             = 1'b0;
        branch_taken           = 1'b0;
        branch_from_wb         = 1'b0;

        raw_tx_pop             = 1'b0;
        raw_rx_push            = 1'b0;
        rx_wdata_use_next      = 1'b0;
        raw_chain_tx_push      = 1'b0;

        raw_osr_commit_shift   = 1'b0;
        raw_osr_load_en        = 1'b0;
        osr_load_from_tx       = 1'b0;

        raw_isr_commit_shift   = 1'b0;
        raw_isr_clear_en       = 1'b0;
        raw_isr_load_en        = 1'b0;
        isr_load_use_eff_c     = 1'b0;

        irq_do_set             = 1'b0;
        irq_do_clr             = 1'b0;

        plse_tx_bit_valid      = 1'b0;
        plse_rx_sample_en      = 1'b0;
        plse_fault_arm         = 1'b0;
        plse_set_bypass_valid  = 1'b0;
        plse_inline_ctrl_valid = 1'b0;
        xbar_od_lsb_wr         = 1'b0;
        inj_ctrl_valid         = 1'b0;
        trace_trig_valid       = 1'b0;
        trace_mark_pulse       = 1'b0;
        cdr_sync_reload_now    = 1'b0;
        prng_step_pulse        = 1'b0;

        did_pre_pull           = 1'b0;
        wait_bit_val           = 1'b0;
        cdr_pin_val            = 1'b0;
        edge_hit               = 1'b0;
        taken                  = 1'b0;
        alu_res                = 16'd0;

        // All synchronous consumers gate on ena; keep ena completely outside pe_core_exec.
        if (!sw_rst && raw_core_clk_en) begin
            if (plse_hold) begin
                next_stalled = 1'b1;
            end else if (delay_nz) begin
                delay_dec_en = 1'b1;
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
                exec_apply_ss     = 1'b1;
                next_stalled      = 1'b0;
                plse_fault_arm    = act_fault;
                next_exec_pending = 1'b0;

                // ISA v3.1 Opcode Execution
                case (inst_op)
                    4'b0000: begin : op_jmp
                        taken = 1'b0;
                        case (inst_opnd[11:9])
                            3'b000: taken = 1'b1;
                            3'b001: taken = (reg_x == 16'd0);
                            3'b010: begin
                                taken   = (reg_x != 16'd0);
                                we_x    = 1'b1;
                                wb_data = core_add_sub;
                            end
                            3'b011: taken = (reg_y == 16'd0);
                            3'b100: begin
                                taken   = (reg_y != 16'd0);
                                we_y    = 1'b1;
                                wb_data = core_add_sub;
                            end
                            3'b101: taken = (reg_x != reg_y);
                            3'b110: taken = pin_bit_sel;
                            3'b111: taken = !osr_empty_thresh;
                        endcase
                        if (taken) begin
                            branch_taken   = 1'b1;
                            branch_from_wb = 1'b0;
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
                                raw_rx_push       = 1'b1;
                                rx_wdata_use_next = 1'b1;
                                raw_isr_clear_en  = 1'b1;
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
                                    plse_tx_bit_valid = 1'b1;
                                end
                                3'b001: begin
                                    we_x    = 1'b1;
                                    wb_data = osr_shifted_val;
                                end
                                3'b010: begin
                                    we_y    = 1'b1;
                                    wb_data = osr_shifted_val;
                                end
                                3'b011: ; // NULL
                                3'b100: begin // PINDIRS
                                    pin_wr_to_oe   = 1'b1;
                                    pin_wr_use_set = 1'b0;
                                end
                                3'b101: begin // PC
                                    branch_taken   = 1'b1;
                                    branch_from_wb = 1'b1;
                                end
                                3'b110: begin // ISR
                                    raw_isr_load_en    = 1'b1;
                                    isr_load_use_eff_c = 1'b1;
                                    wb_data            = osr_shifted_val;
                                end
                                3'b111: begin // EXEC
                                    next_exec_pending = 1'b1;
                                    we_exec_instr     = 1'b1;
                                    wb_data           = osr_shifted_val;
                                end
                            endcase

                            if (!did_pre_pull && autopull && osr_post_empty_thresh && !tx_fifo_empty) begin
                                raw_osr_load_en  = 1'b1;
                                osr_load_from_tx = 1'b1;
                                raw_tx_pop       = 1'b1;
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
                                    raw_isr_clear_en  = 1'b1;
                                end else if (!inst_opnd[9]) begin // noblock (blk==0)
                                    raw_isr_clear_en = 1'b1;
                                    next_rx_ovf      = 1'b1;
                                end else begin
                                    next_stalled = 1'b1;
                                end
                            end else if (!rx_fifo_full) begin
                                raw_rx_push      = 1'b1;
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
                                raw_osr_load_en  = 1'b1;
                                osr_load_from_tx = 1'b1;
                                raw_tx_pop       = 1'b1;
                            end else if (!inst_opnd[9]) begin // noblock (blk==0)
                                raw_osr_load_en  = 1'b1;
                                osr_load_from_tx = 1'b0;
                                wb_data          = reg_x;
                            end else begin
                                next_stalled = 1'b1;
                            end
                        end
                    end

                    4'b0101: begin : op_mov
                        if (inst_opnd[3:0] == 4'd10) begin
                            prng_step_pulse = 1'b1;
                        end
                        // MOV Y, Y (op=00) is NOP
                        if (!(inst_opnd[11:9] == 3'b010 && inst_opnd[8:7] == 2'b00 && inst_opnd[3:0] == 4'd2)) begin
                            case (inst_opnd[11:9])
                                3'b000: begin
                                    pin_wr_to_out         = 1'b1;
                                    pin_wr_use_set        = 1'b0;
                                    plse_set_bypass_valid = 1'b1;
                                end
                                3'b001: begin
                                    we_x    = 1'b1;
                                    wb_data = rf_src_val;
                                end
                                3'b010: begin
                                    we_y    = 1'b1;
                                    wb_data = rf_src_val;
                                end
                                3'b011: begin
                                    next_exec_pending = 1'b1;
                                    we_exec_instr     = 1'b1;
                                    wb_data           = rf_src_val;
                                end
                                3'b100: begin
                                    branch_taken   = 1'b1;
                                    branch_from_wb = 1'b1;
                                end
                                3'b101: begin
                                    raw_isr_load_en    = 1'b1;
                                    isr_load_use_eff_c = 1'b0;
                                    wb_data            = rf_src_val;
                                end
                                3'b110: begin
                                    raw_osr_load_en  = 1'b1;
                                    osr_load_from_tx = 1'b0;
                                    wb_data          = rf_src_val;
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
                                plse_set_bypass_valid = 1'b1;
                            end
                            3'b001: begin
                                we_x    = 1'b1;
                                wb_data = {11'd0, inst_opnd[4:0]};
                            end
                            3'b010: begin
                                we_y    = 1'b1;
                                wb_data = {11'd0, inst_opnd[4:0]};
                            end
                            3'b100: begin // PINDIRS
                                pin_wr_to_oe   = 1'b1;
                                pin_wr_use_set = 1'b1;
                            end
                            3'b110: begin // XBAR_OD_LSB
                                xbar_od_lsb_wr = 1'b1;
                            end
                            3'b111: begin // PLSE inline control
                                plse_inline_ctrl_valid = 1'b1;
                            end
                            default: ;
                        endcase
                    end

                    4'b0111: begin : op_irq
                        if (inst_opnd[10]) begin
                            irq_do_clr          = 1'b1;
                            next_irq_wait_armed = 1'b0;
                        end else if (inst_opnd[11]) begin
                            if (!irq_wait_armed) begin
                                irq_do_set          = 1'b1;
                                next_irq_wait_armed = 1'b1;
                                next_stalled        = 1'b1;
                            end else if (irq_flags_in[inst_opnd[2:0]]) begin
                                next_stalled        = 1'b1;
                            end else begin
                                next_irq_wait_armed = 1'b0;
                            end
                        end else begin
                            irq_do_set = 1'b1;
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
                            3'b000: begin
                                we_x    = 1'b1;
                                wb_data = alu_res;
                            end
                            3'b001: begin
                                we_y    = 1'b1;
                                wb_data = alu_res;
                            end
                            3'b010: begin
                                raw_osr_load_en  = 1'b1;
                                osr_load_from_tx = 1'b0;
                                wb_data          = alu_res;
                            end
                            3'b011: begin
                                raw_isr_load_en    = 1'b1;
                                isr_load_use_eff_c = 1'b0;
                                wb_data            = alu_res;
                            end
                            default: ; // NONE
                        endcase
                    end

                    4'b1001: begin : op_time
                        case (inst_opnd[11:10])
                            2'b00: begin
                                we_ts_anchor = 1'b1;
                                wb_data      = cfg_timestamp;
                            end
                            2'b01,
                            2'b10: begin
                                if (ts_elapsed < (inst_opnd[11] ? {6'd0, inst_opnd[9:0]} : reg_x)) begin
                                    next_stalled = 1'b1;
                                end
                            end
                            2'b11: begin
                                we_ts_anchor = 1'b1;
                                wb_data      = core_add_sub;
                            end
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
                    end

                    4'b1100: begin : op_trace_trig
                        trace_trig_valid = 1'b1;
                    end

                    default: ; // 1101..1111 NOP
                endcase

                // Retirement & Trace Marker Update
                if (next_stalled) begin
                    next_exec_pending = exec_pending;
                    we_exec_instr     = 1'b0;
                end else begin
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
    output wire        chain_tx_push,
    output wire  [15:0] chain_tx_wdata,

    // Pin inputs, EXT_TRIG, PAT_MATCH, TIMESTAMP & inter-core IRQ
    input  wire [23:0] pin_in_filt,
    input  wire        ext_trig_in,
    input  wire [7:0]  irq_flags_in,
    input  wire [15:0] cfg_timestamp,
    output wire  [7:0] irq_set_mask,
    output wire  [7:0] irq_clr_mask,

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
    output wire        plse_rx_push_blk,
    output logic       plse_tx_bit_valid,
    output wire        plse_tx_bit_val,
    output wire  [4:0] plse_tx_delay,
    output logic       plse_fault_arm,
    output logic       plse_set_bypass_valid,
    output wire  [1:0] plse_set_bypass_val,
    output logic       plse_inline_ctrl_valid,
    output wire  [4:0] plse_inline_ctrl_val,
    output logic       xbar_od_lsb_wr,
    output wire  [4:0] xbar_od_lsb_val,
    output logic       inj_ctrl_valid,
    output wire  [2:0] inj_ctrl_cmd,
    output wire  [8:0] inj_ctrl_arg,
    output logic       trace_trig_valid,
    output wire  [1:0] trace_trig_cmd,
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
    wire [4:0]  eff_in_c     = {inst_opnd[4] || (inst_opnd[3:0] == 4'd0),
                                inst_opnd[4] ? 4'd0 : inst_opnd[3:0]};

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

    function automatic logic [15:0] bitrev16_core(input logic [15:0] v);
        integer b;
        for (b = 0; b < 16; b = b + 1) begin
            bitrev16_core[b] = v[15 - b];
        end
    endfunction

    // Apply MOV transform outside pe_core_exec so PINS/PINDIRS, branch_target, and
    // plse_set_bypass_val stay completely off core_add_sub (BUG-52).
    wire [1:0]   mov_op_eff = (inst_op == 4'b0101) ? inst_opnd[8:7] : 2'b00;
    logic [15:0] exec_rf_src_val;
    always_comb begin : comb_exec_rf_src
        case (mov_op_eff)
            2'b01:   exec_rf_src_val = ~rf_src_val;
            2'b10:   exec_rf_src_val = bitrev16_core(rf_src_val);
            2'b11:   exec_rf_src_val = {rf_src_val[7:0], rf_src_val[15:8]};
            default: exec_rf_src_val = rf_src_val;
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
    // 6. Lean Write-Enable Execute Engine (ena-free synthesis boundary, BUG-51)
    // -----------------------------------------------------------------------
    wire [15:0] wb_data;
    wire        we_x, we_y, we_ts_anchor, we_exec_instr;
    wire        delay_dec_en, exec_apply_ss;
    wire        pin_wr_to_out, pin_wr_to_oe, pin_wr_use_set;

    wire        next_stalled;
    wire        next_exec_pending;
    wire        next_irq_wait_armed;
    wire        next_wait_edge_armed;
    wire        next_prev_wait_val;
    wire        next_brkpt_hit;
    wire        next_brkpt_step_armed;
    wire        next_parity_err;
    wire        next_rx_ovf;

    wire        branch_from_wb;
    wire        raw_chain_tx_push;
    wire        rx_wdata_use_next;
    wire        osr_load_from_tx;
    wire        isr_load_use_eff_c;
    wire        irq_do_set, irq_do_clr;

    pe_core_exec u_exec (
        .sw_rst                 (sw_rst),
        .raw_core_clk_en        (raw_core_clk_en),
        .plse_hold              (plse_hold),
        .delay_nz               (delay_cnt != 5'd0),
        .act_parity             (act_parity),
        .act_brkpt              (act_brkpt),
        .act_fault              (act_fault),
        .act_tmark              (act_tmark),
        .inst_op                (inst_op),
        .inst_opnd              (inst_opnd),
        .eff_in_c               (eff_in_c),
        .autopull               (autopull),
        .autopush               (autopush),
        .push_thresh            (push_thresh),
        .cfg_chain_out_en       (cfg_chain_out_en),
        .reg_x                  (reg_x),
        .reg_y                  (reg_y),
        .ts_anchor_q            (ts_anchor_q),
        .cfg_timestamp          (cfg_timestamp),
        .stalled_out            (stalled_out),
        .exec_pending           (exec_pending),
        .irq_wait_armed         (irq_wait_armed),
        .wait_edge_armed_q      (wait_edge_armed_q),
        .prev_wait_val_q        (prev_wait_val_q),
        .brkpt_hit_out          (brkpt_hit_out),
        .brkpt_step_armed_q     (brkpt_step_armed_q),
        .sram_parity_err_out    (sram_parity_err_out),
        .rx_ovf_out             (rx_ovf_out),
        .pin_bit_sel            (pin_bit_sel),
        .rf_src_val             (exec_rf_src_val),
        .irq_flags_in           (irq_flags_in),
        .ext_trig_in            (ext_trig_in),
        .plse_pat_status        (plse_pat_status),
        .plse_rx_en             (plse_rx_en),
        .plse_rx_valid          (plse_rx_valid),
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
        .isr_full_thresh        (isr_full_thresh),
        .wb_data                (wb_data),
        .we_x                   (we_x),
        .we_y                   (we_y),
        .we_ts_anchor           (we_ts_anchor),
        .we_exec_instr          (we_exec_instr),
        .delay_dec_en           (delay_dec_en),
        .exec_apply_ss          (exec_apply_ss),
        .pin_wr_to_out          (pin_wr_to_out),
        .pin_wr_to_oe           (pin_wr_to_oe),
        .pin_wr_use_set         (pin_wr_use_set),
        .next_stalled           (next_stalled),
        .next_exec_pending      (next_exec_pending),
        .next_irq_wait_armed    (next_irq_wait_armed),
        .next_wait_edge_armed   (next_wait_edge_armed),
        .next_prev_wait_val     (next_prev_wait_val),
        .next_brkpt_hit         (next_brkpt_hit),
        .next_brkpt_step_armed  (next_brkpt_step_armed),
        .next_parity_err        (next_parity_err),
        .next_rx_ovf            (next_rx_ovf),
        .retire_seq             (retire_seq),
        .branch_taken           (branch_taken),
        .branch_from_wb         (branch_from_wb),
        .raw_tx_pop             (raw_tx_pop),
        .raw_rx_push            (raw_rx_push),
        .rx_wdata_use_next      (rx_wdata_use_next),
        .raw_chain_tx_push      (raw_chain_tx_push),
        .raw_osr_commit_shift   (raw_osr_commit_shift),
        .raw_osr_load_en        (raw_osr_load_en),
        .osr_load_from_tx       (osr_load_from_tx),
        .raw_isr_commit_shift   (raw_isr_commit_shift),
        .raw_isr_clear_en       (raw_isr_clear_en),
        .raw_isr_load_en        (raw_isr_load_en),
        .isr_load_use_eff_c     (isr_load_use_eff_c),
        .irq_do_set             (irq_do_set),
        .irq_do_clr             (irq_do_clr),
        .plse_tx_bit_valid      (plse_tx_bit_valid),
        .plse_rx_sample_en      (plse_rx_sample_en),
        .plse_fault_arm         (plse_fault_arm),
        .plse_set_bypass_valid  (plse_set_bypass_valid),
        .plse_inline_ctrl_valid (plse_inline_ctrl_valid),
        .xbar_od_lsb_wr         (xbar_od_lsb_wr),
        .inj_ctrl_valid         (inj_ctrl_valid),
        .trace_trig_valid       (trace_trig_valid),
        .trace_mark_pulse       (trace_mark_pulse),
        .cdr_sync_reload_now    (cdr_sync_reload_now),
        .prng_step_pulse        (prng_step_pulse)
    );

    // Adder-free fast writeback for PINS/PINDIRS, OUT/MOV PC, and PLSE set-bypass (BUG-52)
    wire [14:0] fast_pin_data = (inst_op == 4'b0110) ? {10'd0, inst_opnd[4:0]} :
                                (inst_op == 4'b0101) ? exec_rf_src_val[14:0] :
                                                       osr_shifted_val[14:0];

    // Lightweight decoded outputs (kept outside pe_core_exec to avoid insbuf & boundary bloat)
    assign branch_target        = branch_taken ? (branch_from_wb ? fast_pin_data[8:0] : inst_opnd[8:0]) : 9'd0;
    assign rx_wdata             = rx_wdata_use_next ? isr_next_val : isr;
    assign chain_tx_push        = raw_chain_tx_push;
    assign chain_tx_wdata       = isr;
    assign osr_load_data        = osr_load_from_tx ? tx_rdata : wb_data;
    assign isr_load_data        = wb_data;
    assign isr_load_cnt         = (raw_isr_load_en && isr_load_use_eff_c) ? eff_in_c : 5'd0;
    assign irq_set_mask         = irq_do_set ? (8'd1 << inst_opnd[2:0]) : 8'd0;
    assign irq_clr_mask         = irq_do_clr ? (8'd1 << inst_opnd[2:0]) : 8'd0;
    assign plse_tx_bit_val      = plse_tx_bit_valid ? osr_shifted_val[0] : 1'b0;
    assign plse_tx_delay        = inst_delay;
    assign plse_rx_push_blk     = (autopush && isr_full_thresh && rx_fifo_full);
    assign plse_set_bypass_val  = plse_set_bypass_valid ? fast_pin_data[1:0] : 2'd0;
    assign plse_inline_ctrl_val = plse_inline_ctrl_valid ? inst_opnd[4:0] : 5'd0;
    assign xbar_od_lsb_val      = xbar_od_lsb_wr ? inst_opnd[4:0] : 5'd0;
    assign inj_ctrl_cmd         = inj_ctrl_valid ? inst_opnd[11:9] : 3'd0;
    assign inj_ctrl_arg         = inj_ctrl_valid ? inst_opnd[8:0] : 9'd0;
    assign trace_trig_cmd       = trace_trig_valid ? inst_opnd[11:10] : 2'd0;

    // Side-set + thermometer pin mask decoder + shared 24-bit value shifter (outside keep_hierarchy)
    always_comb begin : comb_pin_apply
        logic [3:0]  pin_wr_cnt;
        logic [4:0]  pin_wr_base;
        logic [5:0]  pin_wr_end;
        logic [23:0] pin_wr_mask_24;
        logic [23:0] pin_wr_val_24;
        integer      pb;

        next_pin_out_mask  = pin_out_mask;
        next_pin_out_val   = pin_out_val;
        next_pin_oe_mask_8 = pin_oe_mask_8;
        next_pin_oe_val_8  = pin_oe_val_8;

        pin_wr_cnt     = pin_wr_use_set ? ((set_count > 4'd5) ? 4'd5 : set_count) : out_count;
        pin_wr_base    = pin_wr_use_set ? set_base : out_base;
        pin_wr_end     = {1'b0, pin_wr_base} + {2'b00, pin_wr_cnt};
        pin_wr_mask_24 = 24'd0;
        pin_wr_val_24  = 24'd0;

        if (exec_apply_ss) begin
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

            // 2. Shared thermometer pin mask & 24-bit write shifter
            for (pb = 0; pb < 24; pb = pb + 1) begin
                pin_wr_mask_24[pb] = (pb[4:0] >= pin_wr_base) && (pb[5:0] < pin_wr_end);
            end
            pin_wr_val_24 = (pin_wr_base < 5'd24)
                            ? (({9'd0, fast_pin_data} << pin_wr_base) & pin_wr_mask_24)
                            : 24'd0;
            if (pin_wr_to_out) begin
                next_pin_out_mask = next_pin_out_mask | pin_wr_mask_24;
                next_pin_out_val  = (next_pin_out_val & ~pin_wr_mask_24) | pin_wr_val_24;
            end
            if (pin_wr_to_oe) begin
                next_pin_oe_mask_8 = next_pin_oe_mask_8 | pin_wr_mask_24[7:0];
                next_pin_oe_val_8  = (next_pin_oe_val_8 & ~pin_wr_mask_24[7:0]) | pin_wr_val_24[7:0];
            end
        end
    end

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
            end else begin
                brkpt_hit_out      <= next_brkpt_hit;
                brkpt_step_armed_q <= next_brkpt_step_armed;
            end

            if (delay_dec_en) begin
                delay_cnt <= delay_cnt - 5'd1;
            end else if (exec_apply_ss) begin
                delay_cnt <= next_stalled ? 5'd0 : inst_delay;
            end

            if (we_x)          reg_x       <= wb_data;
            if (we_y)          reg_y       <= wb_data;
            if (we_ts_anchor)  ts_anchor_q <= wb_data;
            if (we_exec_instr) exec_instr  <= wb_data;

            exec_pending        <= next_exec_pending;
            irq_wait_armed      <= next_irq_wait_armed;
            wait_edge_armed_q   <= next_wait_edge_armed;
            prev_wait_val_q     <= next_prev_wait_val;
            sram_parity_err_out <= next_parity_err;
            rx_ovf_out          <= next_rx_ovf;
            stalled_out         <= next_stalled;

            if (exec_apply_ss) begin
                pin_out_mask  <= next_pin_out_mask;
                pin_out_val   <= next_pin_out_val;
                pin_oe_mask_8 <= next_pin_oe_mask_8;
                pin_oe_val_8  <= next_pin_oe_val_8;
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
