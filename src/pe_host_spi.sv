`default_nettype none

/**
 * Host SPI Slave Interface & Unified Memory-Mapped Register File (v3.1, 0x00..0x3F).
 *
 * SPI Mode 0 with 2-FF CDC synchronizers on all async inputs (max <= 5.0 MHz, f_clk/12 @ 60 MHz):
 *   Byte 0: [CMD[7:6] | ADDR[5:0]]
 *     CMD 00: Read register (1, 2, or 4 bytes little-endian)
 *     CMD 01: Write register (1, 2, or 4 bytes little-endian)
 *     CMD 10: Burst write 512x32 SRAM (4 bytes/word LE;
 *             ADDR[5:4]=00 -> Core 0 IMEM, 10 -> Core 1 IMEM, 01 -> Trace SRAM)
 *     CMD 11: Burst streaming (ADDR[1:0]=00 -> C0 TX_FIFO 16b,
 *                              ADDR[1:0]=01 -> C1 TX_FIFO 16b,
 *                              ADDR[1:0]=10 -> TRACE_DATA 32b)
 */
module pe_host_spi (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        ena,

    // Physical SPI wires (asynchronous pad inputs; spi_miso_out is FF-registered directly)
    input  wire        spi_cs_n,
    input  wire        spi_sclk,
    input  wire        spi_mosi,
    output wire        spi_miso_out,

    // Live core, FIFO & error status inputs
    input  wire        c0_stalled,
    input  wire        c1_stalled,
    input  wire        c0_fetch_stall,
    input  wire        c1_fetch_stall,
    input  wire        c0_tx_full,
    input  wire        c0_tx_empty,
    input  wire        c0_rx_full,
    input  wire        c0_rx_empty,
    input  wire        c1_tx_full,
    input  wire        c1_tx_empty,
    input  wire        c1_rx_full,
    input  wire        c1_rx_empty,
    input  wire [8:0]  c0_pc,
    input  wire [8:0]  c1_pc,
    input  wire        c0_brkpt_hit,
    input  wire        c1_brkpt_hit,
    input  wire        c0_stuff_err,
    input  wire        c1_stuff_err,
    input  wire        c0_line_err,
    input  wire        c1_line_err,
    input  wire        c0_sram_parity_err,
    input  wire        c1_sram_parity_err,
    input  wire        c0_rx_ovf,
    input  wire        c1_rx_ovf,
    input  wire        c0_crc_mismatch,
    input  wire        c1_crc_mismatch,
    input  wire [15:0] c0_rx_fifo_rdata,
    input  wire [15:0] c1_rx_fifo_rdata,
    input  wire [7:0]  irq_flags,
    input  wire [31:0] c0_crc_val,
    input  wire [31:0] c1_crc_val,

    // Core SET XBAR_OD_LSB sideband updates
    input  wire        c0_xbar_od_lsb_wr,
    input  wire [4:0]  c0_xbar_od_lsb_val,
    input  wire        c1_xbar_od_lsb_wr,
    input  wire [4:0]  c1_xbar_od_lsb_val,

    // Trace & Wire Memory status & control (pe_trace / u_sram_trace)
    input  wire [8:0]   trace_wr_ptr,
    input  wire         trace_full,
    input  wire         trace_wrapped,
    input  wire         trace_armed,
    input  wire         trace_triggered,
    input  wire         trace_hw_clear_busy,
    input  wire [31:0]  trace_rd_data,
    output logic [15:0] wire_mem_cfg,
    output logic        hw_clear_go_pulse,
    output logic [7:0]  trace_ctrl,
    output logic        trace_ctrl_wr_pulse,
    output logic        trace_clr_pulse,
    output wire  [15:0] trace_trig_mask,
    output logic [15:0] trace_trig_val,
    output logic [8:0]  trace_rd_addr,
    output logic        trace_rd_addr_wr_pulse,
    output logic        trace_rd_pop,
    output logic        trace_wr_en,
    output logic [8:0]  trace_wr_addr,
    output logic [31:0] trace_wr_data,
    output logic [15:0] stream_len,

    // Temporal Assertion & PRNG interfaces (T3.4c / T3.4d)
    output logic [15:0] assert_ctrl,
    output wire  [5:0]  assert_idx,
    output logic        assert_sel_cfg_wr_en,
    output logic        assert_thresh_wr_en,
    output logic [31:0] assert_cfg_wdata,
    output logic        assert_status_wr_en,
    output logic [15:0] assert_status_wdata,
    input  wire  [31:0] assert_sel_cfg_rdata,
    input  wire  [31:0] assert_thresh_rdata,
    input  wire  [15:0] assert_status,
    input  wire  [31:0] assert_log,
    output logic        prng_seed_wr_en,
    output logic [31:0] prng_seed_wdata,
    input  wire  [31:0] prng_val,

    // Program memory write ports (512x32)
    output logic        c0_imem_wr_en,
    output logic [8:0]  c0_imem_wr_addr,
    output logic [31:0] c0_imem_wr_data,
    output logic        c1_imem_wr_en,
    output logic [8:0]  c1_imem_wr_addr,
    output logic [31:0] c1_imem_wr_data,

    // U-PLSE 4-state FSM LUT port
    output logic        c0_fsm_wr_en,
    output logic [4:0]  c0_fsm_wr_addr,
    output logic [5:0]  c0_fsm_wr_data,
    input  wire  [5:0]  c0_fsm_rdata,
    output logic        c1_fsm_wr_en,
    output logic [4:0]  c1_fsm_wr_addr,
    output logic [5:0]  c1_fsm_wr_data,
    input  wire  [5:0]  c1_fsm_rdata,

    // FIFO host access pulses
    output logic        c0_tx_push,
    output logic [15:0] c0_tx_wdata,
    output logic        c0_rx_pop,
    output logic        c1_tx_push,
    output logic [15:0] c1_tx_wdata,
    output logic        c1_rx_pop,

    // IRQ clear pulse & global/crossbar controls
    output logic [7:0]  irq_host_clr_mask,
    output logic        core0_en,
    output logic        core1_en,
    output logic        core0_sw_rst,
    output logic        core1_sw_rst,
    output logic        chain_01,
    output logic        chain_10,
    output logic        dbg_step_c0,
    output logic        dbg_step_c1,
    output logic [7:0]  xbar_ctrl,
    output logic [7:0]  xbar_od_mask,

    // Per-core control registers (non-zero defaults use *_raw_q ^ DEF for native RESET_B)
    output wire  [15:0] c0_div_int,
    output logic [7:0]  c0_div_frac,
    output logic [15:0] c0_wrap_target,
    output wire  [15:0] c0_wrap_end,
    output wire  [15:0] c0_shift_ctrl,
    output wire  [15:0] c0_pin_base,
    output wire  [15:0] c0_pin_side,
    output wire  [7:0]  c0_pin_width,
    output logic [15:0] c0_plse_cfg,
    output logic        c0_plse_cfg_wr_pulse,
    output wire  [31:0] c0_plse_poly,
    output wire  [31:0] c0_plse_init,
    output wire  [7:0]  c0_plse_ctrl,
    output logic        c0_plse_ctrl_wr_pulse,
    output logic        c0_plse_crc_reset_pulse,
    output logic [7:0]  c0_plse_filt,
    output logic [15:0] c0_plse_pat_match,
    output logic [15:0] c0_fault_cfg,
    output logic        c0_fault_cfg_wr_pulse,
    output wire  [15:0] c0_plse_bit_clks,

    output wire  [15:0] c1_div_int,
    output logic [7:0]  c1_div_frac,
    output logic [15:0] c1_wrap_target,
    output wire  [15:0] c1_wrap_end,
    output wire  [15:0] c1_shift_ctrl,
    output wire  [15:0] c1_pin_base,
    output wire  [15:0] c1_pin_side,
    output wire  [7:0]  c1_pin_width,
    output logic [15:0] c1_plse_cfg,
    output logic        c1_plse_cfg_wr_pulse,
    output wire  [31:0] c1_plse_poly,
    output wire  [31:0] c1_plse_init,
    output wire  [7:0]  c1_plse_ctrl,
    output logic        c1_plse_ctrl_wr_pulse,
    output logic        c1_plse_crc_reset_pulse,
    output logic [7:0]  c1_plse_filt,
    output logic [15:0] c1_plse_pat_match,
    output logic [15:0] c1_fault_cfg,
    output logic        c1_fault_cfg_wr_pulse,
    output wire  [15:0] c1_plse_bit_clks
);

    // Unified Collision-Free Register Map (0x00..0x3F)
    localparam logic [5:0]
        // Global, Crossbar, Trace & Debug (0x00..0x0F)
        REG_SYS_CTRL        = 6'h00,
        REG_SYS_STATUS      = 6'h01,
        REG_IRQ_FLAGS       = 6'h02,
        REG_XBAR_CTRL       = 6'h03,
        REG_XBAR_OD_MASK    = 6'h04,
        REG_WIRE_MEM_CFG    = 6'h05,
        REG_TRACE_CTRL      = 6'h06,
        REG_TRACE_STATUS    = 6'h07,
        REG_TRACE_TRIG_MASK = 6'h08,
        REG_TRACE_TRIG_VAL  = 6'h09,
        REG_TRACE_RD_ADDR   = 6'h0A,
        REG_TRACE_DATA      = 6'h0B,
        REG_C0_DBG_STATUS   = 6'h0C,
        REG_C1_DBG_STATUS   = 6'h0D,
        REG_CORE0_MEM_ADDR  = 6'h0E,
        REG_CORE1_MEM_ADDR  = 6'h0F,

        // Core 0 Bank (0x10..0x22)
        REG_C0_DIV_INT      = 6'h10,
        REG_C0_DIV_FRAC     = 6'h11,
        REG_C0_WRAP_TARGET  = 6'h12,
        REG_C0_WRAP_END     = 6'h13,
        REG_C0_SHIFT_CTRL   = 6'h14,
        REG_C0_PIN_BASE     = 6'h15,
        REG_C0_PIN_SIDE     = 6'h16,
        REG_C0_PIN_WIDTH    = 6'h17,
        REG_C0_PLSE_CFG     = 6'h18,
        REG_C0_CRC_POLY     = 6'h19,
        REG_C0_CRC_INIT     = 6'h1A,
        REG_C0_CRC_CTRL     = 6'h1B,
        REG_C0_CRC_VAL      = 6'h1C,
        REG_C0_PLSE_FILT    = 6'h1D,
        REG_C0_PAT_MATCH    = 6'h1E,
        REG_C0_FSM_PORT     = 6'h1F,
        REG_C0_FAULT_CFG    = 6'h20,
        REG_C0_TX_FIFO      = 6'h21,
        REG_C0_RX_FIFO      = 6'h22,

        // Core 1 Bank (0x28..0x3A)
        REG_C1_DIV_INT      = 6'h28,
        REG_C1_DIV_FRAC     = 6'h29,
        REG_C1_WRAP_TARGET  = 6'h2A,
        REG_C1_WRAP_END     = 6'h2B,
        REG_C1_SHIFT_CTRL   = 6'h2C,
        REG_C1_PIN_BASE     = 6'h2D,
        REG_C1_PIN_SIDE     = 6'h2E,
        REG_C1_PIN_WIDTH    = 6'h2F,
        REG_C1_PLSE_CFG     = 6'h30,
        REG_C1_CRC_POLY     = 6'h31,
        REG_C1_CRC_INIT     = 6'h32,
        REG_C1_CRC_CTRL     = 6'h33,
        REG_C1_CRC_VAL      = 6'h34,
        REG_C1_PLSE_FILT    = 6'h35,
        REG_C1_PAT_MATCH    = 6'h36,
        REG_C1_FSM_PORT     = 6'h37,
        REG_C1_FAULT_CFG    = 6'h38,
        REG_C1_TX_FIFO      = 6'h39,
        REG_C1_RX_FIFO      = 6'h3A,

        // v3.5 Wire Memory, Temporal Assertion, PRNG & Bit Period Registers (0x23..0x27, 0x3B..0x3F)
        REG_STREAM_LEN       = 6'h23,
        REG_ASSERT_CTRL      = 6'h24,
        REG_ASSERT_STATUS    = 6'h25,
        REG_ASSERT_SEL_CFG   = 6'h26,
        REG_ASSERT_THRESH    = 6'h27,
        REG_ASSERT_LOG       = 6'h3B,
        REG_ASSERT_IDX       = 6'h3C,
        REG_PRNG_SEED        = 6'h3D,
        REG_C0_PLSE_BIT_CLKS = 6'h3E,
        REG_C1_PLSE_BIT_CLKS = 6'h3F;

    logic [8:0] c0_mem_addr;
    logic [8:0] c1_mem_addr;

    wire any_core_err = c0_stuff_err | c1_stuff_err |
                        c0_line_err  | c1_line_err  |
                        c0_sram_parity_err | c1_sram_parity_err |
                        c0_rx_ovf    | c1_rx_ovf;

    wire [15:0] sys_status_16 = {
        any_core_err,
        trace_wrapped,
        trace_full,
        trace_armed,
        c1_rx_full,
        c1_rx_empty,
        c1_tx_full,
        c1_tx_empty,
        c0_rx_full,
        c0_rx_empty,
        c0_tx_full,
        c0_tx_empty,
        c1_stalled,
        c0_stalled,
        (core1_en && !c1_stalled),
        (core0_en && !c0_stalled)
    };

    wire trace_busy = (trace_ctrl[0] && !trace_full) || trace_hw_clear_busy;

    wire [15:0] trace_status_16 = {
        2'b00,
        trace_hw_clear_busy,
        trace_triggered,
        trace_armed,
        trace_wrapped,
        trace_full,
        trace_wr_ptr
    };

    wire [15:0] c0_dbg_status_16 = {
        c0_crc_mismatch,
        c0_fetch_stall,
        c0_rx_ovf,
        c0_sram_parity_err,
        c0_line_err,
        c0_stuff_err,
        c0_brkpt_hit,
        c0_pc
    };

    wire [15:0] c1_dbg_status_16 = {
        c1_crc_mismatch,
        c1_fetch_stall,
        c1_rx_ovf,
        c1_sram_parity_err,
        c1_line_err,
        c1_stuff_err,
        c1_brkpt_hit,
        c1_pc
    };

    // Returns last byte index (0 = 1-byte/8b, 1 = 2-byte/16b, 3 = 4-byte/32b)
    function automatic logic [1:0] reg_max_byte_idx(input logic [5:0] a);
        case (a)
            REG_TRACE_DATA,
            REG_ASSERT_SEL_CFG,
            REG_ASSERT_THRESH,
            REG_ASSERT_LOG,
            REG_PRNG_SEED,
            REG_C0_CRC_POLY,
            REG_C0_CRC_INIT,
            REG_C0_CRC_VAL,
            REG_C1_CRC_POLY,
            REG_C1_CRC_INIT,
            REG_C1_CRC_VAL:      reg_max_byte_idx = 2'd3;

            REG_SYS_STATUS,
            REG_WIRE_MEM_CFG,
            REG_STREAM_LEN,
            REG_ASSERT_CTRL,
            REG_ASSERT_STATUS,
            REG_TRACE_STATUS,
            REG_TRACE_TRIG_MASK,
            REG_TRACE_TRIG_VAL,
            REG_TRACE_RD_ADDR,
            REG_C0_DBG_STATUS,
            REG_C1_DBG_STATUS,
            REG_CORE0_MEM_ADDR,
            REG_CORE1_MEM_ADDR,
            REG_C0_DIV_INT,
            REG_C0_WRAP_TARGET,
            REG_C0_WRAP_END,
            REG_C0_SHIFT_CTRL,
            REG_C0_PIN_BASE,
            REG_C0_PIN_SIDE,
            REG_C0_PLSE_CFG,
            REG_C0_PAT_MATCH,
            REG_C0_FSM_PORT,
            REG_C0_FAULT_CFG,
            REG_C0_TX_FIFO,
            REG_C0_RX_FIFO,
            REG_C1_DIV_INT,
            REG_C1_WRAP_TARGET,
            REG_C1_WRAP_END,
            REG_C1_SHIFT_CTRL,
            REG_C1_PIN_BASE,
            REG_C1_PIN_SIDE,
            REG_C1_PLSE_CFG,
            REG_C1_PAT_MATCH,
            REG_C1_FSM_PORT,
            REG_C1_FAULT_CFG,
            REG_C1_TX_FIFO,
            REG_C1_RX_FIFO,
            REG_C0_PLSE_BIT_CLKS,
            REG_C1_PLSE_BIT_CLKS: reg_max_byte_idx = 2'd1;

            default:             reg_max_byte_idx = 2'd0;
        endcase
    endfunction

    function automatic logic [31:0] read_reg_mux(input logic [5:0] a);
        case (a)
            REG_SYS_CTRL:        read_reg_mux = {26'd0, chain_10, chain_01, 2'b00, core1_en, core0_en};
            REG_SYS_STATUS:      read_reg_mux = {16'd0, sys_status_16};
            REG_IRQ_FLAGS:       read_reg_mux = {24'd0, irq_flags};
            REG_XBAR_CTRL:       read_reg_mux = {24'd0, xbar_ctrl};
            REG_XBAR_OD_MASK:    read_reg_mux = {24'd0, xbar_od_mask};
            REG_WIRE_MEM_CFG:    read_reg_mux = {16'd0, wire_mem_cfg & 16'hFF1F};
            REG_TRACE_CTRL:      read_reg_mux = {24'd0, trace_ctrl};
            REG_TRACE_STATUS:    read_reg_mux = {16'd0, trace_status_16};
            REG_TRACE_TRIG_MASK: read_reg_mux = {16'd0, trace_trig_mask};
            REG_TRACE_TRIG_VAL:  read_reg_mux = {16'd0, trace_trig_val};
            REG_TRACE_RD_ADDR:   read_reg_mux = {23'd0, trace_rd_addr};
            REG_TRACE_DATA:      read_reg_mux = trace_rd_data;
            REG_C0_DBG_STATUS:   read_reg_mux = {16'd0, c0_dbg_status_16};
            REG_C1_DBG_STATUS:   read_reg_mux = {16'd0, c1_dbg_status_16};
            REG_CORE0_MEM_ADDR:  read_reg_mux = {23'd0, c0_mem_addr};
            REG_CORE1_MEM_ADDR:  read_reg_mux = {23'd0, c1_mem_addr};

            REG_C0_DIV_INT:      read_reg_mux = {16'd0, c0_div_int};
            REG_C0_DIV_FRAC:     read_reg_mux = {24'd0, c0_div_frac};
            REG_C0_WRAP_TARGET:  read_reg_mux = {16'd0, c0_wrap_target};
            REG_C0_WRAP_END:     read_reg_mux = {16'd0, c0_wrap_end};
            REG_C0_SHIFT_CTRL:   read_reg_mux = {16'd0, c0_shift_ctrl};
            REG_C0_PIN_BASE:     read_reg_mux = {16'd0, c0_pin_base};
            REG_C0_PIN_SIDE:     read_reg_mux = {16'd0, c0_pin_side};
            REG_C0_PIN_WIDTH:    read_reg_mux = {24'd0, c0_pin_width};
            REG_C0_PLSE_CFG:     read_reg_mux = {16'd0, c0_plse_cfg};
            REG_C0_CRC_POLY:     read_reg_mux = c0_plse_poly;
            REG_C0_CRC_INIT:     read_reg_mux = c0_plse_init;
            REG_C0_CRC_CTRL:     read_reg_mux = {24'd0, c0_plse_ctrl & 8'hBF};
            REG_C0_CRC_VAL:      read_reg_mux = c0_crc_val;
            REG_C0_PLSE_FILT:    read_reg_mux = {24'd0, c0_plse_filt};
            REG_C0_PAT_MATCH:    read_reg_mux = {16'd0, c0_plse_pat_match};
            REG_C0_FSM_PORT:     read_reg_mux = {26'd0, c0_fsm_rdata};
            REG_C0_FAULT_CFG:    read_reg_mux = {16'd0, c0_fault_cfg};
            REG_C0_RX_FIFO:      read_reg_mux = {16'd0, c0_rx_empty ? 16'd0 : c0_rx_fifo_rdata};

            REG_C1_DIV_INT:      read_reg_mux = {16'd0, c1_div_int};
            REG_C1_DIV_FRAC:     read_reg_mux = {24'd0, c1_div_frac};
            REG_C1_WRAP_TARGET:  read_reg_mux = {16'd0, c1_wrap_target};
            REG_C1_WRAP_END:     read_reg_mux = {16'd0, c1_wrap_end};
            REG_C1_SHIFT_CTRL:   read_reg_mux = {16'd0, c1_shift_ctrl};
            REG_C1_PIN_BASE:     read_reg_mux = {16'd0, c1_pin_base};
            REG_C1_PIN_SIDE:     read_reg_mux = {16'd0, c1_pin_side};
            REG_C1_PIN_WIDTH:    read_reg_mux = {24'd0, c1_pin_width};
            REG_C1_PLSE_CFG:     read_reg_mux = {16'd0, c1_plse_cfg};
            REG_C1_CRC_POLY:     read_reg_mux = c1_plse_poly;
            REG_C1_CRC_INIT:     read_reg_mux = c1_plse_init;
            REG_C1_CRC_CTRL:     read_reg_mux = {24'd0, c1_plse_ctrl & 8'hBF};
            REG_C1_CRC_VAL:      read_reg_mux = c1_crc_val;
            REG_C1_PLSE_FILT:    read_reg_mux = {24'd0, c1_plse_filt};
            REG_C1_PAT_MATCH:    read_reg_mux = {16'd0, c1_plse_pat_match};
            REG_C1_FSM_PORT:     read_reg_mux = {26'd0, c1_fsm_rdata};
            REG_C1_FAULT_CFG:    read_reg_mux = {16'd0, c1_fault_cfg};
            REG_C1_RX_FIFO:      read_reg_mux = {16'd0, c1_rx_empty ? 16'd0 : c1_rx_fifo_rdata};
            REG_STREAM_LEN:      read_reg_mux = {16'd0, stream_len & 16'h07FF};
            REG_ASSERT_CTRL:     read_reg_mux = {16'd0, assert_ctrl & 16'h3333};
            REG_ASSERT_STATUS:   read_reg_mux = {16'd0, assert_status};
            REG_ASSERT_SEL_CFG:  read_reg_mux = assert_sel_cfg_rdata;
            REG_ASSERT_THRESH:   read_reg_mux = assert_thresh_rdata;
            REG_ASSERT_LOG:      read_reg_mux = assert_log;
            REG_ASSERT_IDX:      read_reg_mux = {26'd0, assert_idx & 6'h3D};
            REG_PRNG_SEED:       read_reg_mux = prng_val;
            REG_C0_PLSE_BIT_CLKS: read_reg_mux = {16'd0, c0_plse_bit_clks};
            REG_C1_PLSE_BIT_CLKS: read_reg_mux = {16'd0, c1_plse_bit_clks};
            default:             read_reg_mux = 32'd0;
        endcase
    endfunction

    // SPI shift/state registers + 2-FF CDC synchronizers (zero-reset raw FFs for native RESET_B)
    logic [1:0]  cs_n_sync_raw_q;
    wire  [1:0]  cs_n_sync_q = cs_n_sync_raw_q ^ 2'b11;
    logic [1:0]  sclk_sync_q;
    logic [1:0]  mosi_sync_q;
    logic        prev_cs_n_raw_q;
    wire         prev_cs_n = ~prev_cs_n_raw_q;
    logic        prev_sclk;
    logic [2:0]  bit_cnt;
    logic        header_done;
    logic [1:0]  byte_idx;      // 0..3 little-endian payload byte index
    logic        trace_need_pop;
    logic [7:0]  mosi_shift;
    logic [7:0]  miso_shift;
    logic [1:0]  spi_cmd;
    logic [5:0]  spi_addr;
    logic [31:0] word_buf;
    logic        miso_bit_reg;

    // Raw zero-reset backing flops for non-zero default config registers
    localparam logic [15:0] DEF_DIV_INT    = 16'd1;
    localparam logic [15:0] DEF_WRAP_END   = 16'h001F;
    localparam logic [15:0] DEF_SHIFT_CTRL = 16'h1210;
    localparam logic [15:0] DEF_C0_PBASE   = 16'h014A;
    localparam logic [15:0] DEF_C1_PBASE   = 16'h1D8C;
    localparam logic [15:0] DEF_PIN_SIDE   = 16'h03FF;
    localparam logic [7:0]  DEF_PIN_WIDTH  = 8'h11;
    localparam logic [31:0] DEF_PLSE_POLY  = 32'h0000_8005;
    localparam logic [31:0] DEF_PLSE_INIT  = 32'h0000_FFFF;
    localparam logic [7:0]  DEF_PLSE_CTRL  = 8'h03;
    localparam logic [15:0] DEF_BIT_CLKS   = 16'd1;
    localparam logic [15:0] DEF_TRIG_MASK  = 16'hFFFF;
    localparam logic [5:0]  DEF_ASSERT_IDX = 6'h3C;

    logic [15:0] trace_trig_mask_raw_q;
    logic [5:0]  assert_idx_raw_q;
    logic [15:0] c0_div_int_raw_q,     c1_div_int_raw_q;
    logic [15:0] c0_wrap_end_raw_q,    c1_wrap_end_raw_q;
    logic [15:0] c0_shift_ctrl_raw_q,  c1_shift_ctrl_raw_q;
    logic [15:0] c0_pin_base_raw_q,    c1_pin_base_raw_q;
    logic [15:0] c0_pin_side_raw_q,    c1_pin_side_raw_q;
    logic [7:0]  c0_pin_width_raw_q,   c1_pin_width_raw_q;
    logic [31:0] c0_plse_poly_raw_q,   c1_plse_poly_raw_q;
    logic [31:0] c0_plse_init_raw_q,   c1_plse_init_raw_q;
    logic [7:0]  c0_plse_ctrl_raw_q,   c1_plse_ctrl_raw_q;
    logic [15:0] c0_plse_bit_clks_raw_q, c1_plse_bit_clks_raw_q;

    assign trace_trig_mask  = trace_trig_mask_raw_q ^ DEF_TRIG_MASK;
    assign assert_idx       = assert_idx_raw_q      ^ DEF_ASSERT_IDX;
    assign c0_div_int       = c0_div_int_raw_q      ^ DEF_DIV_INT;
    assign c1_div_int       = c1_div_int_raw_q      ^ DEF_DIV_INT;
    assign c0_wrap_end      = c0_wrap_end_raw_q     ^ DEF_WRAP_END;
    assign c1_wrap_end      = c1_wrap_end_raw_q     ^ DEF_WRAP_END;
    assign c0_shift_ctrl    = c0_shift_ctrl_raw_q   ^ DEF_SHIFT_CTRL;
    assign c1_shift_ctrl    = c1_shift_ctrl_raw_q   ^ DEF_SHIFT_CTRL;
    assign c0_pin_base      = c0_pin_base_raw_q     ^ DEF_C0_PBASE;
    assign c1_pin_base      = c1_pin_base_raw_q     ^ DEF_C1_PBASE;
    assign c0_pin_side      = c0_pin_side_raw_q     ^ DEF_PIN_SIDE;
    assign c1_pin_side      = c1_pin_side_raw_q     ^ DEF_PIN_SIDE;
    assign c0_pin_width     = c0_pin_width_raw_q    ^ DEF_PIN_WIDTH;
    assign c1_pin_width     = c1_pin_width_raw_q    ^ DEF_PIN_WIDTH;
    assign c0_plse_poly     = c0_plse_poly_raw_q    ^ DEF_PLSE_POLY;
    assign c1_plse_poly     = c1_plse_poly_raw_q    ^ DEF_PLSE_POLY;
    assign c0_plse_init     = c0_plse_init_raw_q    ^ DEF_PLSE_INIT;
    assign c1_plse_init     = c1_plse_init_raw_q    ^ DEF_PLSE_INIT;
    assign c0_plse_ctrl     = c0_plse_ctrl_raw_q    ^ DEF_PLSE_CTRL;
    assign c1_plse_ctrl     = c1_plse_ctrl_raw_q    ^ DEF_PLSE_CTRL;
    assign c0_plse_bit_clks = c0_plse_bit_clks_raw_q ^ DEF_BIT_CLKS;
    assign c1_plse_bit_clks = c1_plse_bit_clks_raw_q ^ DEF_BIT_CLKS;

    wire cs_n_s = cs_n_sync_q[1];
    wire sclk_s = sclk_sync_q[1];
    wire mosi_s = mosi_sync_q[1];

    wire rising_sclk  = !prev_sclk && sclk_s;
    wire falling_sclk = prev_sclk && !sclk_s;

    // Next-state combinational signals for SPI shift & reg write pulses
    logic        next_miso_bit;
    logic [7:0]  next_miso_shift;
    logic        reg_wr_commit;
    logic [5:0]  reg_wr_addr;
    logic [31:0] reg_wr_data;

    always_comb begin : comb_spi
        logic [7:0] mosi_next_byte;
        logic [7:0] tmp_miso;
        next_miso_bit   = miso_bit_reg;
        next_miso_shift = miso_shift;

        reg_wr_commit   = 1'b0;
        reg_wr_addr     = spi_addr;
        reg_wr_data     = word_buf;

        c0_imem_wr_en   = 1'b0;
        c0_imem_wr_addr = c0_mem_addr;
        c0_imem_wr_data = 32'd0;
        c1_imem_wr_en   = 1'b0;
        c1_imem_wr_addr = c1_mem_addr;
        c1_imem_wr_data = 32'd0;

        c0_fsm_wr_en    = 1'b0;
        c0_fsm_wr_addr  = c0_mem_addr[4:0];
        c0_fsm_wr_data  = 6'd0;
        c1_fsm_wr_en    = 1'b0;
        c1_fsm_wr_addr  = c1_mem_addr[4:0];
        c1_fsm_wr_data  = 6'd0;

        c0_tx_push      = 1'b0;
        c0_tx_wdata     = 16'd0;
        c0_rx_pop       = 1'b0;
        c1_tx_push      = 1'b0;
        c1_tx_wdata     = 16'd0;
        c1_rx_pop       = 1'b0;
        trace_rd_pop    = 1'b0;
        trace_wr_en     = 1'b0;
        trace_wr_addr   = trace_rd_addr;
        trace_wr_data   = 32'd0;

        core0_sw_rst        = 1'b0;
        core1_sw_rst        = 1'b0;
        dbg_step_c0         = 1'b0;
        dbg_step_c1         = 1'b0;
        irq_host_clr_mask   = 8'h00;
        assert_sel_cfg_wr_en = 1'b0;
        assert_thresh_wr_en  = 1'b0;
        assert_cfg_wdata     = reg_wr_data;
        assert_status_wr_en  = 1'b0;
        assert_status_wdata  = reg_wr_data[15:0];
        prng_seed_wr_en      = 1'b0;
        prng_seed_wdata      = reg_wr_data;

        mosi_next_byte = {mosi_shift[6:0], mosi_s};
        tmp_miso       = miso_shift;

        if (cs_n_s) begin
            next_miso_bit = 1'b0;
        end else begin
            if (prev_cs_n) begin
                tmp_miso      = sys_status_16[7:0];
                next_miso_bit = sys_status_16[7];
            end

            if (ena && rising_sclk) begin
                if (header_done && bit_cnt == 3'd0 && spi_cmd == 2'b11 && spi_addr[1:0] == 2'b10 &&
                    trace_need_pop && !trace_busy) begin
                    trace_rd_pop = 1'b1;
                end
                if (bit_cnt == 3'd7) begin
                    if (!header_done) begin
                        if (mosi_next_byte[7:6] == 2'b00) begin
                            if (mosi_next_byte[5:0] == REG_C0_RX_FIFO && !c0_rx_empty) begin
                                c0_rx_pop = 1'b1;
                            end else if (mosi_next_byte[5:0] == REG_C1_RX_FIFO && !c1_rx_empty) begin
                                c1_rx_pop = 1'b1;
                            end else if (mosi_next_byte[5:0] == REG_TRACE_DATA && !trace_busy) begin
                                trace_rd_pop = 1'b1;
                            end
                        end else if (mosi_next_byte[7:6] == 2'b11 && mosi_next_byte[1:0] == 2'b10 && !trace_busy) begin
                            trace_rd_pop = 1'b1;
                        end
                    end else begin
                        if (spi_cmd == 2'b01) begin
                            if (byte_idx == reg_max_byte_idx(spi_addr)) begin
                                reg_wr_commit = 1'b1;
                                case (byte_idx)
                                    2'd0: reg_wr_data = {24'd0, mosi_next_byte};
                                    2'd1: reg_wr_data = {16'd0, mosi_next_byte, word_buf[7:0]};
                                    2'd2: reg_wr_data = {8'd0,  mosi_next_byte, word_buf[15:0]};
                                    2'd3: reg_wr_data = {mosi_next_byte, word_buf[23:0]};
                                endcase
                            end
                        end else if (spi_cmd == 2'b10 && byte_idx == 2'd3) begin
                            case (spi_addr[5:4])
                                2'b00: begin
                                    c0_imem_wr_en   = 1'b1;
                                    c0_imem_wr_addr = c0_mem_addr;
                                    c0_imem_wr_data = {mosi_next_byte, word_buf[23:0]};
                                end
                                2'b10: begin
                                    c1_imem_wr_en   = 1'b1;
                                    c1_imem_wr_addr = c1_mem_addr;
                                    c1_imem_wr_data = {mosi_next_byte, word_buf[23:0]};
                                end
                                2'b01: begin
                                    if (!trace_busy) begin
                                        trace_wr_en   = 1'b1;
                                        trace_wr_addr = trace_rd_addr;
                                        trace_wr_data = {mosi_next_byte, word_buf[23:0]};
                                    end
                                end
                                default: ;
                            endcase
                        end else if (spi_cmd == 2'b11) begin
                            if (spi_addr[1:0] == 2'b00 && byte_idx == 2'd1) begin
                                c0_tx_push  = 1'b1;
                                c0_tx_wdata = {mosi_next_byte, word_buf[7:0]};
                            end else if (spi_addr[1:0] == 2'b01 && byte_idx == 2'd1) begin
                                c1_tx_push  = 1'b1;
                                c1_tx_wdata = {mosi_next_byte, word_buf[7:0]};
                            end
                        end
                    end
                end
            end

            if (falling_sclk) begin
                if (bit_cnt == 3'd0 && header_done &&
                    (spi_cmd == 2'b00 || (spi_cmd == 2'b11 && spi_addr[1:0] == 2'b10))) begin
                    case (byte_idx)
                        2'd0: tmp_miso = word_buf[7:0];
                        2'd1: tmp_miso = word_buf[15:8];
                        2'd2: tmp_miso = word_buf[23:16];
                        2'd3: tmp_miso = word_buf[31:24];
                    endcase
                    next_miso_bit = tmp_miso[7];
                end else begin
                    tmp_miso      = {tmp_miso[6:0], 1'b0};
                    next_miso_bit = tmp_miso[7];
                end
            end
        end

        next_miso_shift = tmp_miso;

        if (ena && reg_wr_commit) begin
            case (reg_wr_addr)
                REG_C0_TX_FIFO: begin
                    c0_tx_push  = 1'b1;
                    c0_tx_wdata = reg_wr_data[15:0];
                end
                REG_C1_TX_FIFO: begin
                    c1_tx_push  = 1'b1;
                    c1_tx_wdata = reg_wr_data[15:0];
                end
                REG_C0_FSM_PORT: begin
                    c0_fsm_wr_en   = 1'b1;
                    c0_fsm_wr_addr = c0_mem_addr[4:0];
                    c0_fsm_wr_data = reg_wr_data[5:0];
                end
                REG_C1_FSM_PORT: begin
                    c1_fsm_wr_en   = 1'b1;
                    c1_fsm_wr_addr = c1_mem_addr[4:0];
                    c1_fsm_wr_data = reg_wr_data[5:0];
                end
                REG_SYS_CTRL: begin
                    core0_sw_rst = reg_wr_data[2];
                    core1_sw_rst = reg_wr_data[3];
                    dbg_step_c0  = reg_wr_data[6];
                    dbg_step_c1  = reg_wr_data[7];
                end
                REG_IRQ_FLAGS: begin
                    irq_host_clr_mask = reg_wr_data[7:0];
                end
                REG_TRACE_DATA: begin
                    if (!trace_busy) begin
                        trace_wr_en   = 1'b1;
                        trace_wr_addr = trace_rd_addr;
                        trace_wr_data = reg_wr_data;
                    end
                end
                REG_ASSERT_STATUS: begin
                    assert_status_wr_en = 1'b1;
                    assert_status_wdata = reg_wr_data[15:0];
                end
                REG_ASSERT_SEL_CFG: begin
                    assert_sel_cfg_wr_en = 1'b1;
                    assert_cfg_wdata     = reg_wr_data;
                end
                REG_ASSERT_THRESH: begin
                    assert_thresh_wr_en = 1'b1;
                    assert_cfg_wdata    = reg_wr_data;
                end
                REG_PRNG_SEED: begin
                    prng_seed_wr_en = 1'b1;
                    prng_seed_wdata = reg_wr_data;
                end
                default: ;
            endcase
        end
    end

    // Registered MISO output drives uo_out[0] directly (bypasses secondary crossbar flop)
    assign spi_miso_out = miso_bit_reg;
    wire _unused_spi = &{mosi_shift[7], c0_mem_addr[8:5], c1_mem_addr[8:5]};

    // Shared 9-bit pointer incrementers & 16-bit non-zero clamp (bit-exact area reduction)
    wire [8:0]  trace_rd_addr_p1 = trace_rd_addr + 9'd1;
    wire [8:0]  c0_mem_addr_p1   = c0_mem_addr   + 9'd1;
    wire [8:0]  c1_mem_addr_p1   = c1_mem_addr   + 9'd1;
    wire [15:0] wr_data_nz16     = {reg_wr_data[15:1], reg_wr_data[0] | (reg_wr_data[15:1] == 15'd0)};

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            cs_n_sync_raw_q         <= 2'b00;
            sclk_sync_q             <= 2'b00;
            mosi_sync_q             <= 2'b00;
            prev_cs_n_raw_q         <= 1'b0;
            prev_sclk               <= 1'b0;
            bit_cnt                 <= 3'd0;
            header_done             <= 1'b0;
            byte_idx                <= 2'd0;
            trace_need_pop          <= 1'b0;
            mosi_shift              <= 8'd0;
            miso_shift              <= 8'd0;
            spi_cmd                 <= 2'd0;
            spi_addr                <= 6'd0;
            word_buf                <= 32'd0;
            miso_bit_reg            <= 1'b0;

            core0_en                <= 1'b0;
            core1_en                <= 1'b0;
            chain_01                <= 1'b0;
            chain_10                <= 1'b0;
            xbar_ctrl               <= 8'h00;
            xbar_od_mask            <= 8'h00;
            wire_mem_cfg            <= 16'h0000;
            hw_clear_go_pulse       <= 1'b0;
            trace_ctrl              <= 8'h00;
            trace_ctrl_wr_pulse     <= 1'b0;
            trace_clr_pulse         <= 1'b0;
            trace_trig_mask_raw_q   <= 16'h0000;
            trace_trig_val          <= 16'h0000;
            trace_rd_addr           <= 9'd0;
            trace_rd_addr_wr_pulse  <= 1'b0;
            stream_len              <= 16'h0000;
            assert_ctrl             <= 16'h0000;
            assert_idx_raw_q        <= 6'd0;
            c0_mem_addr             <= 9'd0;
            c1_mem_addr             <= 9'd0;

            c0_div_int_raw_q        <= 16'd0;
            c0_div_frac             <= 8'd0;
            c0_wrap_target          <= 16'h0000;
            c0_wrap_end_raw_q       <= 16'd0;
            c0_shift_ctrl_raw_q     <= 16'd0;
            c0_pin_base_raw_q       <= 16'd0;
            c0_pin_side_raw_q       <= 16'd0;
            c0_pin_width_raw_q      <= 8'd0;
            c0_plse_cfg             <= 16'h0000;
            c0_plse_cfg_wr_pulse    <= 1'b0;
            c0_plse_poly_raw_q      <= 32'd0;
            c0_plse_init_raw_q      <= 32'd0;
            c0_plse_ctrl_raw_q      <= 8'd0;
            c0_plse_ctrl_wr_pulse   <= 1'b0;
            c0_plse_crc_reset_pulse <= 1'b0;
            c0_plse_filt            <= 8'h00;
            c0_plse_pat_match       <= 16'h0000;
            c0_fault_cfg            <= 16'h0000;
            c0_fault_cfg_wr_pulse   <= 1'b0;
            c0_plse_bit_clks_raw_q  <= 16'd0;

            c1_div_int_raw_q        <= 16'd0;
            c1_div_frac             <= 8'd0;
            c1_wrap_target          <= 16'h0000;
            c1_wrap_end_raw_q       <= 16'd0;
            c1_shift_ctrl_raw_q     <= 16'd0;
            c1_pin_base_raw_q       <= 16'd0;
            c1_pin_side_raw_q       <= 16'd0;
            c1_pin_width_raw_q      <= 8'd0;
            c1_plse_cfg             <= 16'h0000;
            c1_plse_cfg_wr_pulse    <= 1'b0;
            c1_plse_poly_raw_q      <= 32'd0;
            c1_plse_init_raw_q      <= 32'd0;
            c1_plse_ctrl_raw_q      <= 8'd0;
            c1_plse_ctrl_wr_pulse   <= 1'b0;
            c1_plse_crc_reset_pulse <= 1'b0;
            c1_plse_filt            <= 8'h00;
            c1_plse_pat_match       <= 16'h0000;
            c1_fault_cfg            <= 16'h0000;
            c1_fault_cfg_wr_pulse   <= 1'b0;
            c1_plse_bit_clks_raw_q  <= 16'd0;
        end else if (ena) begin
            cs_n_sync_raw_q         <= {cs_n_sync_q[0], spi_cs_n} ^ 2'b11;
            sclk_sync_q             <= {sclk_sync_q[0], spi_sclk};
            mosi_sync_q             <= {mosi_sync_q[0], spi_mosi};
            prev_cs_n_raw_q         <= ~cs_n_s;
            prev_sclk               <= sclk_s;
            miso_bit_reg            <= next_miso_bit;
            miso_shift              <= next_miso_shift;

            hw_clear_go_pulse       <= 1'b0;
            trace_ctrl_wr_pulse     <= 1'b0;
            trace_clr_pulse         <= 1'b0;
            trace_rd_addr_wr_pulse  <= 1'b0;
            c0_plse_cfg_wr_pulse    <= 1'b0;
            c1_plse_cfg_wr_pulse    <= 1'b0;
            c0_plse_ctrl_wr_pulse   <= 1'b0;
            c1_plse_ctrl_wr_pulse   <= 1'b0;
            c0_plse_crc_reset_pulse <= 1'b0;
            c1_plse_crc_reset_pulse <= 1'b0;
            c0_fault_cfg_wr_pulse   <= 1'b0;
            c1_fault_cfg_wr_pulse   <= 1'b0;

            // Core SET XBAR_OD_LSB sideband (Host SPI write below takes precedence)
            if (c0_xbar_od_lsb_wr) begin
                xbar_od_mask[4:0] <= c0_xbar_od_lsb_val;
            end
            if (c1_xbar_od_lsb_wr) begin
                xbar_od_mask[4:0] <= c1_xbar_od_lsb_val;
            end

            if (cs_n_s) begin
                bit_cnt        <= 3'd0;
                header_done    <= 1'b0;
                byte_idx       <= 2'd0;
                trace_need_pop <= 1'b0;
                word_buf       <= 32'd0;
            end else begin
                if (prev_cs_n) begin
                    bit_cnt        <= 3'd0;
                    header_done    <= 1'b0;
                    byte_idx       <= 2'd0;
                    trace_need_pop <= 1'b0;
                end else if (rising_sclk) begin
                    logic [7:0] mosi_byte;
                    mosi_byte  = {mosi_shift[6:0], mosi_s};
                    mosi_shift <= mosi_byte;

                    if (header_done && bit_cnt == 3'd0 && spi_cmd == 2'b11 && spi_addr[1:0] == 2'b10 && trace_need_pop) begin
                        trace_need_pop <= 1'b0;
                        if (!trace_busy) begin
                            trace_rd_addr <= trace_rd_addr_p1;
                        end
                    end

                    if (bit_cnt == 3'd7) begin
                        bit_cnt <= 3'd0;
                        if (!header_done) begin
                            header_done <= 1'b1;
                            byte_idx    <= 2'd0;
                            spi_cmd     <= mosi_byte[7:6];
                            spi_addr    <= mosi_byte[5:0];
                            if (mosi_byte[7:6] == 2'b00) begin
                                word_buf <= read_reg_mux(mosi_byte[5:0]);
                                if (mosi_byte[5:0] == REG_TRACE_DATA && !trace_busy) begin
                                    trace_rd_addr <= trace_rd_addr_p1;
                                end else if (mosi_byte[5:0] == REG_C0_FSM_PORT) begin
                                    c0_mem_addr <= c0_mem_addr_p1;
                                end else if (mosi_byte[5:0] == REG_C1_FSM_PORT) begin
                                    c1_mem_addr <= c1_mem_addr_p1;
                                end
                            end else if (mosi_byte[7:6] == 2'b11 && mosi_byte[1:0] == 2'b10) begin
                                word_buf <= trace_rd_data;
                                if (!trace_busy) begin
                                    trace_rd_addr <= trace_rd_addr_p1;
                                end
                            end
                        end else begin
                            if (spi_cmd == 2'b00) begin
                                byte_idx <= byte_idx + 2'd1;
                            end else if (spi_cmd == 2'b01) begin
                                if (byte_idx == reg_max_byte_idx(spi_addr)) begin
                                    byte_idx <= 2'd0;
                                end else begin
                                    case (byte_idx)
                                        2'd0: word_buf[7:0]   <= mosi_byte;
                                        2'd1: word_buf[15:8]  <= mosi_byte;
                                        2'd2: word_buf[23:16] <= mosi_byte;
                                        default: ;
                                    endcase
                                    byte_idx <= byte_idx + 2'd1;
                                end
                            end else if (spi_cmd == 2'b10) begin
                                if (byte_idx == 2'd3) begin
                                    byte_idx <= 2'd0;
                                    case (spi_addr[5:4])
                                        2'b00: c0_mem_addr <= c0_mem_addr_p1;
                                        2'b10: c1_mem_addr <= c1_mem_addr_p1;
                                        2'b01: if (!trace_busy) trace_rd_addr <= trace_rd_addr_p1;
                                        default: ;
                                    endcase
                                end else begin
                                    case (byte_idx)
                                        2'd0: word_buf[7:0]   <= mosi_byte;
                                        2'd1: word_buf[15:8]  <= mosi_byte;
                                        2'd2: word_buf[23:16] <= mosi_byte;
                                        default: ;
                                    endcase
                                    byte_idx <= byte_idx + 2'd1;
                                end
                            end else if (spi_cmd == 2'b11) begin
                                if (spi_addr[1:0] == 2'b10) begin
                                    if (byte_idx == 2'd3) begin
                                        byte_idx       <= 2'd0;
                                        word_buf       <= trace_rd_data;
                                        trace_need_pop <= 1'b1;
                                    end else begin
                                        byte_idx <= byte_idx + 2'd1;
                                    end
                                end else begin
                                    if (byte_idx == 2'd1) begin
                                        byte_idx <= 2'd0;
                                    end else begin
                                        word_buf[7:0] <= mosi_byte;
                                        byte_idx      <= 2'd1;
                                    end
                                end
                            end
                        end
                    end else begin
                        bit_cnt <= bit_cnt + 3'd1;
                    end
                end
            end

            // Register write execution
            if (reg_wr_commit) begin
                case (reg_wr_addr)
                    REG_SYS_CTRL: begin
                        core0_en <= reg_wr_data[0];
                        core1_en <= reg_wr_data[1];
                        chain_01 <= reg_wr_data[4];
                        chain_10 <= reg_wr_data[5];
                    end
                    REG_XBAR_CTRL:       xbar_ctrl    <= reg_wr_data[7:0];
                    REG_XBAR_OD_MASK:    xbar_od_mask <= reg_wr_data[7:0];
                    REG_WIRE_MEM_CFG: begin
                        wire_mem_cfg      <= reg_wr_data[15:0] & 16'hFF1F;
                        hw_clear_go_pulse <= reg_wr_data[5];
                    end
                    REG_TRACE_CTRL: begin
                        trace_ctrl          <= reg_wr_data[7:0] & 8'h3B;
                        trace_ctrl_wr_pulse <= 1'b1;
                        trace_clr_pulse     <= reg_wr_data[2];
                    end
                    REG_TRACE_TRIG_MASK: trace_trig_mask_raw_q <= reg_wr_data[15:0] ^ DEF_TRIG_MASK;
                    REG_TRACE_TRIG_VAL:  trace_trig_val        <= reg_wr_data[15:0];
                    REG_TRACE_RD_ADDR: begin
                        trace_rd_addr          <= reg_wr_data[8:0];
                        trace_rd_addr_wr_pulse <= 1'b1;
                    end
                    REG_TRACE_DATA: begin
                        if (!trace_busy) begin
                            trace_rd_addr <= trace_rd_addr_p1;
                        end
                    end
                    REG_STREAM_LEN:      stream_len       <= reg_wr_data[15:0] & 16'h07FF;
                    REG_ASSERT_CTRL:     assert_ctrl      <= reg_wr_data[15:0] & 16'h3333;
                    REG_ASSERT_IDX:      assert_idx_raw_q <= (reg_wr_data[5:0] & 6'h3D) ^ DEF_ASSERT_IDX;
                    REG_CORE0_MEM_ADDR:  c0_mem_addr      <= reg_wr_data[8:0];
                    REG_CORE1_MEM_ADDR:  c1_mem_addr      <= reg_wr_data[8:0];

                    REG_C0_DIV_INT:      c0_div_int_raw_q    <= wr_data_nz16 ^ DEF_DIV_INT;
                    REG_C0_DIV_FRAC:     c0_div_frac         <= reg_wr_data[7:0];
                    REG_C0_WRAP_TARGET:  c0_wrap_target      <= reg_wr_data[15:0];
                    REG_C0_WRAP_END:     c0_wrap_end_raw_q   <= reg_wr_data[15:0] ^ DEF_WRAP_END;
                    REG_C0_SHIFT_CTRL:   c0_shift_ctrl_raw_q <= reg_wr_data[15:0] ^ DEF_SHIFT_CTRL;
                    REG_C0_PIN_BASE:     c0_pin_base_raw_q   <= reg_wr_data[15:0] ^ DEF_C0_PBASE;
                    REG_C0_PIN_SIDE:     c0_pin_side_raw_q   <= reg_wr_data[15:0] ^ DEF_PIN_SIDE;
                    REG_C0_PIN_WIDTH:    c0_pin_width_raw_q  <= reg_wr_data[7:0]  ^ DEF_PIN_WIDTH;
                    REG_C0_PLSE_CFG: begin
                        c0_plse_cfg          <= reg_wr_data[15:0];
                        c0_plse_cfg_wr_pulse <= 1'b1;
                    end
                    REG_C0_CRC_POLY:     c0_plse_poly_raw_q  <= reg_wr_data ^ DEF_PLSE_POLY;
                    REG_C0_CRC_INIT: begin
                        c0_plse_init_raw_q      <= reg_wr_data ^ DEF_PLSE_INIT;
                        c0_plse_crc_reset_pulse <= 1'b1;
                    end
                    REG_C0_CRC_CTRL: begin
                        c0_plse_ctrl_raw_q      <= (reg_wr_data[7:0] & 8'hBF) ^ DEF_PLSE_CTRL;
                        c0_plse_ctrl_wr_pulse   <= 1'b1;
                        c0_plse_crc_reset_pulse <= reg_wr_data[6];
                    end
                    REG_C0_PLSE_FILT:    c0_plse_filt      <= reg_wr_data[7:0];
                    REG_C0_PAT_MATCH:    c0_plse_pat_match <= reg_wr_data[15:0];
                    REG_C0_FSM_PORT:     c0_mem_addr       <= c0_mem_addr_p1;
                    REG_C0_FAULT_CFG: begin
                        c0_fault_cfg          <= reg_wr_data[15:0] & 16'hFFE0;
                        c0_fault_cfg_wr_pulse <= 1'b1;
                    end

                    REG_C1_DIV_INT:      c1_div_int_raw_q    <= wr_data_nz16 ^ DEF_DIV_INT;
                    REG_C1_DIV_FRAC:     c1_div_frac         <= reg_wr_data[7:0];
                    REG_C1_WRAP_TARGET:  c1_wrap_target      <= reg_wr_data[15:0];
                    REG_C1_WRAP_END:     c1_wrap_end_raw_q   <= reg_wr_data[15:0] ^ DEF_WRAP_END;
                    REG_C1_SHIFT_CTRL:   c1_shift_ctrl_raw_q <= reg_wr_data[15:0] ^ DEF_SHIFT_CTRL;
                    REG_C1_PIN_BASE:     c1_pin_base_raw_q   <= reg_wr_data[15:0] ^ DEF_C1_PBASE;
                    REG_C1_PIN_SIDE:     c1_pin_side_raw_q   <= reg_wr_data[15:0] ^ DEF_PIN_SIDE;
                    REG_C1_PIN_WIDTH:    c1_pin_width_raw_q  <= reg_wr_data[7:0]  ^ DEF_PIN_WIDTH;
                    REG_C1_PLSE_CFG: begin
                        c1_plse_cfg          <= reg_wr_data[15:0];
                        c1_plse_cfg_wr_pulse <= 1'b1;
                    end
                    REG_C1_CRC_POLY:     c1_plse_poly_raw_q  <= reg_wr_data ^ DEF_PLSE_POLY;
                    REG_C1_CRC_INIT: begin
                        c1_plse_init_raw_q      <= reg_wr_data ^ DEF_PLSE_INIT;
                        c1_plse_crc_reset_pulse <= 1'b1;
                    end
                    REG_C1_CRC_CTRL: begin
                        c1_plse_ctrl_raw_q      <= (reg_wr_data[7:0] & 8'hBF) ^ DEF_PLSE_CTRL;
                        c1_plse_ctrl_wr_pulse   <= 1'b1;
                        c1_plse_crc_reset_pulse <= reg_wr_data[6];
                    end
                    REG_C1_PLSE_FILT:    c1_plse_filt           <= reg_wr_data[7:0];
                    REG_C1_PAT_MATCH:    c1_plse_pat_match      <= reg_wr_data[15:0];
                    REG_C1_FSM_PORT:     c1_mem_addr            <= c1_mem_addr_p1;
                    REG_C1_FAULT_CFG: begin
                        c1_fault_cfg          <= reg_wr_data[15:0] & 16'hFFE0;
                        c1_fault_cfg_wr_pulse <= 1'b1;
                    end
                    REG_C0_PLSE_BIT_CLKS: c0_plse_bit_clks_raw_q <= wr_data_nz16 ^ DEF_BIT_CLKS;
                    REG_C1_PLSE_BIT_CLKS: c1_plse_bit_clks_raw_q <= wr_data_nz16 ^ DEF_BIT_CLKS;
                    default: ;
                endcase
            end
        end
    end

endmodule

`default_nettype wire
