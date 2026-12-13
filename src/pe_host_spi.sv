`default_nettype none

/**
 * Host SPI Slave Interface & Memory-Mapped Control Register File.
 *
 * SPI Mode 0 with 2-FF CDC synchronizers on all async inputs (max <= 5.0 MHz, f_clk/12 @ 60 MHz):
 *   Byte 0: [CMD[7:6] | ADDR[5:0]]
 *     CMD 00: Read register (little-endian)
 *     CMD 01: Write register (little-endian: 1 byte for 8b regs, 2 bytes for 16b regs)
 *     CMD 10: Burst write 32x18 instruction memory (3 bytes/word, ADDR[5]=core_id, ADDR[4:0]=start_addr)
 *     CMD 11: Streaming FIFO write (2 bytes/word)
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

    // Live system status & readback inputs
    input  wire        c0_stalled,
    input  wire        c1_stalled,
    input  wire        c0_tx_full,
    input  wire        c0_tx_empty,
    input  wire        c0_rx_empty,
    input  wire        c1_tx_full,
    input  wire        c1_tx_empty,
    input  wire        c1_rx_empty,
    input  wire [15:0] c0_rx_fifo_rdata,
    input  wire [15:0] c1_rx_fifo_rdata,
    input  wire [7:0]  irq_flags,
    input  wire [15:0] c0_crc_val,
    input  wire [15:0] c1_crc_val,

    // Program memory write ports
    output logic        c0_imem_wr_en,
    output logic [4:0]  c0_imem_wr_addr,
    output logic [17:0] c0_imem_wr_data,
    output logic        c1_imem_wr_en,
    output logic [4:0]  c1_imem_wr_addr,
    output logic [17:0] c1_imem_wr_data,

    // FIFO host access pulses
    output logic        c0_tx_push,
    output logic [15:0] c0_tx_wdata,
    output logic        c0_rx_pop,
    output logic        c1_tx_push,
    output logic [15:0] c1_tx_wdata,
    output logic        c1_rx_pop,

    // IRQ clear pulse
    output logic [7:0]  irq_host_clr_mask,

    // Control registers
    output logic        core0_en,
    output logic        core1_en,
    output logic        core0_sw_rst,
    output logic        core1_sw_rst,
    output logic [15:0] c0_div_int,
    output logic [7:0]  c0_div_frac,
    output logic [15:0] c1_div_int,
    output logic [7:0]  c1_div_frac,
    output logic [7:0]  c0_plse_line,
    output logic        c0_plse_line_wr_pulse,
    output logic [15:0] c0_plse_poly,
    output logic [15:0] c0_plse_init,
    output logic [7:0]  c0_plse_ctrl,
    output logic        c0_plse_ctrl_wr_pulse,
    output logic        c0_plse_crc_reset_pulse,
    output logic [7:0]  c0_plse_filt,
    output logic [7:0]  c1_plse_line,
    output logic        c1_plse_line_wr_pulse,
    output logic [15:0] c1_plse_poly,
    output logic [15:0] c1_plse_init,
    output logic [7:0]  c1_plse_ctrl,
    output logic        c1_plse_ctrl_wr_pulse,
    output logic        c1_plse_crc_reset_pulse,
    output logic [7:0]  c1_plse_filt,
    output logic [15:0] xbar_pin_map,
    output logic [7:0]  xbar_ctrl,
    output logic [15:0] c0_exec_ctrl,
    output logic [15:0] c0_shift_ctrl,
    output logic [15:0] c0_pin_base,
    output logic [15:0] c0_pin_side,
    output logic [7:0]  c0_pin_width,
    output logic [15:0] c1_exec_ctrl,
    output logic [15:0] c1_shift_ctrl,
    output logic [15:0] c1_pin_base,
    output logic [15:0] c1_pin_side,
    output logic [7:0]  c1_pin_width
);

    localparam logic [5:0]
        REG_SYS_CTRL        = 6'h00,
        REG_SYS_STATUS      = 6'h01,
        REG_CORE0_DIV_INT   = 6'h02,
        REG_CORE0_DIV_FRAC  = 6'h03,
        REG_CORE1_DIV_INT   = 6'h04,
        REG_CORE1_DIV_FRAC  = 6'h05,
        REG_CORE0_PLSE_LINE = 6'h06,
        REG_CORE0_PLSE_POLY = 6'h07,
        REG_CORE0_PLSE_INIT = 6'h08,
        REG_CORE0_PLSE_CTRL = 6'h09,
        REG_CORE0_PLSE_FILT = 6'h0A,
        REG_CORE1_PLSE_LINE = 6'h0B,
        REG_CORE1_PLSE_POLY = 6'h0C,
        REG_CORE1_PLSE_INIT = 6'h0D,
        REG_CORE1_PLSE_CTRL = 6'h0E,
        REG_CORE1_PLSE_FILT = 6'h0F,
        REG_XBAR_PIN_MAP    = 6'h10,
        REG_XBAR_CTRL       = 6'h11,
        REG_CORE0_TX_FIFO   = 6'h12,
        REG_CORE0_RX_FIFO   = 6'h13,
        REG_CORE1_TX_FIFO   = 6'h14,
        REG_CORE1_RX_FIFO   = 6'h15,
        REG_CORE0_EXEC_CTRL = 6'h16,
        REG_CORE0_SHIFT_CTL = 6'h17,
        REG_CORE0_PIN_BASE  = 6'h18,
        REG_CORE0_PIN_SIDE  = 6'h19,
        REG_CORE0_PIN_WIDTH = 6'h1A,
        REG_CORE1_EXEC_CTRL = 6'h1B,
        REG_CORE1_SHIFT_CTL = 6'h1C,
        REG_CORE1_PIN_BASE  = 6'h1D,
        REG_CORE1_PIN_SIDE  = 6'h1E,
        REG_CORE1_PIN_WIDTH = 6'h1F,
        REG_IRQ_FLAGS       = 6'h20,
        REG_CORE0_CRC_VAL   = 6'h21,
        REG_CORE1_CRC_VAL   = 6'h22;

    wire [7:0] sys_status = {
        c1_rx_empty,
        c1_tx_empty,
        c1_tx_full,
        c0_rx_empty,
        c0_tx_empty,
        c0_tx_full,
        (core1_en && !c1_stalled),
        (core0_en && !c0_stalled)
    };

    function automatic logic is_reg_16bit(input logic [5:0] a);
        case (a)
            REG_CORE0_DIV_INT,
            REG_CORE1_DIV_INT,
            REG_CORE0_PLSE_POLY,
            REG_CORE0_PLSE_INIT,
            REG_CORE1_PLSE_POLY,
            REG_CORE1_PLSE_INIT,
            REG_XBAR_PIN_MAP,
            REG_CORE0_TX_FIFO,
            REG_CORE1_TX_FIFO,
            REG_CORE0_EXEC_CTRL,
            REG_CORE0_SHIFT_CTL,
            REG_CORE0_PIN_BASE,
            REG_CORE0_PIN_SIDE,
            REG_CORE1_EXEC_CTRL,
            REG_CORE1_SHIFT_CTL,
            REG_CORE1_PIN_BASE,
            REG_CORE1_PIN_SIDE: is_reg_16bit = 1'b1;
            default:            is_reg_16bit = 1'b0;
        endcase
    endfunction

    function automatic logic [15:0] read_reg_mux(input logic [5:0] a);
        case (a)
            REG_SYS_CTRL:        read_reg_mux = {14'd0, core1_en, core0_en};
            REG_SYS_STATUS:      read_reg_mux = {8'd0, sys_status};
            REG_CORE0_DIV_INT:   read_reg_mux = c0_div_int;
            REG_CORE0_DIV_FRAC:  read_reg_mux = {8'd0, c0_div_frac};
            REG_CORE1_DIV_INT:   read_reg_mux = c1_div_int;
            REG_CORE1_DIV_FRAC:  read_reg_mux = {8'd0, c1_div_frac};
            REG_CORE0_PLSE_LINE: read_reg_mux = {8'd0, c0_plse_line};
            REG_CORE0_PLSE_POLY: read_reg_mux = c0_plse_poly;
            REG_CORE0_PLSE_INIT: read_reg_mux = c0_plse_init;
            REG_CORE0_PLSE_CTRL: read_reg_mux = {8'd0, c0_plse_ctrl & 8'hBF};
            REG_CORE0_PLSE_FILT: read_reg_mux = {8'd0, c0_plse_filt};
            REG_CORE1_PLSE_LINE: read_reg_mux = {8'd0, c1_plse_line};
            REG_CORE1_PLSE_POLY: read_reg_mux = c1_plse_poly;
            REG_CORE1_PLSE_INIT: read_reg_mux = c1_plse_init;
            REG_CORE1_PLSE_CTRL: read_reg_mux = {8'd0, c1_plse_ctrl & 8'hBF};
            REG_CORE1_PLSE_FILT: read_reg_mux = {8'd0, c1_plse_filt};
            REG_XBAR_PIN_MAP:    read_reg_mux = xbar_pin_map;
            REG_XBAR_CTRL:       read_reg_mux = {8'd0, xbar_ctrl};
            REG_CORE0_RX_FIFO:   read_reg_mux = c0_rx_fifo_rdata;
            REG_CORE1_RX_FIFO:   read_reg_mux = c1_rx_fifo_rdata;
            REG_CORE0_EXEC_CTRL: read_reg_mux = c0_exec_ctrl;
            REG_CORE0_SHIFT_CTL: read_reg_mux = c0_shift_ctrl;
            REG_CORE0_PIN_BASE:  read_reg_mux = c0_pin_base;
            REG_CORE0_PIN_SIDE:  read_reg_mux = c0_pin_side;
            REG_CORE0_PIN_WIDTH: read_reg_mux = {8'd0, c0_pin_width};
            REG_CORE1_EXEC_CTRL: read_reg_mux = c1_exec_ctrl;
            REG_CORE1_SHIFT_CTL: read_reg_mux = c1_shift_ctrl;
            REG_CORE1_PIN_BASE:  read_reg_mux = c1_pin_base;
            REG_CORE1_PIN_SIDE:  read_reg_mux = c1_pin_side;
            REG_CORE1_PIN_WIDTH: read_reg_mux = {8'd0, c1_pin_width};
            REG_IRQ_FLAGS:       read_reg_mux = {8'd0, irq_flags};
            REG_CORE0_CRC_VAL:   read_reg_mux = c0_crc_val;
            REG_CORE1_CRC_VAL:   read_reg_mux = c1_crc_val;
            default:             read_reg_mux = 16'd0;
        endcase
    endfunction

    // SPI shift/state registers + 2-FF CDC synchronizers
    logic [1:0]  cs_n_sync_q;
    logic [1:0]  sclk_sync_q;
    logic [1:0]  mosi_sync_q;
    logic        prev_cs_n;
    logic        prev_sclk;
    logic [2:0]  bit_cnt;
    logic        header_done;
    logic        byte_parity;   // tracks idx[0] for 16-bit transfers
    logic [1:0]  imem_phase;    // 0, 1, 2 for 3-byte 18-bit imem words
    logic [4:0]  imem_ptr;
    logic [7:0]  mosi_shift;
    logic [7:0]  miso_shift;
    logic [1:0]  spi_cmd;
    logic [5:0]  spi_addr;
    logic [15:0] word_buf;
    logic        miso_bit_reg;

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
    logic [15:0] reg_wr_data;

    always_comb begin : comb_spi
        logic [7:0] mosi_next_byte;
        logic [7:0] tmp_miso;
        next_miso_bit   = miso_bit_reg;
        next_miso_shift = miso_shift;

        reg_wr_commit   = 1'b0;
        reg_wr_addr     = spi_addr;
        reg_wr_data     = word_buf;

        c0_imem_wr_en   = 1'b0;
        c0_imem_wr_addr = imem_ptr;
        c0_imem_wr_data = 18'd0;
        c1_imem_wr_en   = 1'b0;
        c1_imem_wr_addr = imem_ptr;
        c1_imem_wr_data = 18'd0;

        c0_tx_push      = 1'b0;
        c0_tx_wdata     = 16'd0;
        c0_rx_pop       = 1'b0;
        c1_tx_push      = 1'b0;
        c1_tx_wdata     = 16'd0;
        c1_rx_pop       = 1'b0;

        core0_sw_rst            = 1'b0;
        core1_sw_rst            = 1'b0;
        irq_host_clr_mask       = 8'h00;

        mosi_next_byte = {mosi_shift[6:0], mosi_s};
        tmp_miso       = miso_shift;

        if (cs_n_s) begin
            next_miso_bit = 1'b0;
        end else begin
            if (prev_cs_n) begin
                tmp_miso      = sys_status;
                next_miso_bit = sys_status[7];
            end

            if (ena && rising_sclk && bit_cnt == 3'd7) begin
                if (!header_done) begin
                    if (mosi_next_byte[7:6] == 2'b00) begin
                        if (mosi_next_byte[5:0] == REG_CORE0_RX_FIFO && !c0_rx_empty) begin
                            c0_rx_pop = 1'b1;
                        end else if (mosi_next_byte[5:0] == REG_CORE1_RX_FIFO && !c1_rx_empty) begin
                            c1_rx_pop = 1'b1;
                        end
                    end
                end else begin
                    if (spi_cmd == 2'b01) begin
                        if (!is_reg_16bit(spi_addr)) begin
                            reg_wr_commit = 1'b1;
                            reg_wr_data   = {8'd0, mosi_next_byte};
                        end else if (byte_parity == 1'b0) begin
                            reg_wr_commit = 1'b1;
                            reg_wr_data   = {mosi_next_byte, word_buf[7:0]};
                        end
                    end else if (spi_cmd == 2'b10 && imem_phase == 2'd2) begin
                        if (spi_addr[5] == 1'b0) begin
                            c0_imem_wr_en   = 1'b1;
                            c0_imem_wr_addr = imem_ptr;
                            c0_imem_wr_data = {mosi_next_byte[1:0], word_buf};
                        end else begin
                            c1_imem_wr_en   = 1'b1;
                            c1_imem_wr_addr = imem_ptr;
                            c1_imem_wr_data = {mosi_next_byte[1:0], word_buf};
                        end
                    end else if (spi_cmd == 2'b11 && byte_parity == 1'b0) begin
                        reg_wr_commit = 1'b1;
                        reg_wr_data   = {mosi_next_byte, word_buf[7:0]};
                    end
                end
            end

            if (falling_sclk) begin
                if (bit_cnt == 3'd0 && header_done) begin
                    if (spi_cmd == 2'b00) begin
                        // byte_parity == 1 right after byte 0 header (odd byte_idx) -> LSB
                        tmp_miso      = byte_parity ? word_buf[7:0] : word_buf[15:8];
                        next_miso_bit = tmp_miso[7];
                    end else begin
                        tmp_miso      = {tmp_miso[6:0], 1'b0};
                        next_miso_bit = tmp_miso[7];
                    end
                end else begin
                    tmp_miso      = {tmp_miso[6:0], 1'b0};
                    next_miso_bit = tmp_miso[7];
                end
            end
        end

        next_miso_shift = tmp_miso;

        if (ena && reg_wr_commit) begin
            if (reg_wr_addr == REG_CORE0_TX_FIFO) begin
                c0_tx_push  = 1'b1;
                c0_tx_wdata = reg_wr_data;
            end else if (reg_wr_addr == REG_CORE1_TX_FIFO) begin
                c1_tx_push  = 1'b1;
                c1_tx_wdata = reg_wr_data;
            end else if (reg_wr_addr == REG_SYS_CTRL) begin
                core0_sw_rst = reg_wr_data[2];
                core1_sw_rst = reg_wr_data[3];
            end else if (reg_wr_addr == REG_IRQ_FLAGS) begin
                irq_host_clr_mask = reg_wr_data[7:0];
            end
        end
    end

    // Registered MISO output drives uo_out[0] directly (bypasses secondary crossbar flop)
    assign spi_miso_out = miso_bit_reg;
    wire _unused_spi_msb = mosi_shift[7];

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cs_n_sync_q <= 2'b11;
            sclk_sync_q <= 2'b00;
            mosi_sync_q <= 2'b00;
            prev_cs_n   <= 1'b1;
            prev_sclk   <= 1'b0;
            bit_cnt     <= 3'd0;
            header_done <= 1'b0;
            byte_parity <= 1'b0;
            imem_phase  <= 2'd0;
            imem_ptr    <= 5'd0;
            mosi_shift  <= 8'd0;
            miso_shift  <= 8'd0;
            spi_cmd     <= 2'd0;
            spi_addr    <= 6'd0;
            word_buf    <= 16'd0;
            miso_bit_reg <= 1'b0;

            core0_en      <= 1'b0;
            core1_en      <= 1'b0;
            c0_div_int    <= 16'd1;
            c0_div_frac   <= 8'd0;
            c1_div_int    <= 16'd1;
            c1_div_frac   <= 8'd0;
            c0_plse_line  <= 8'd0;
            c0_plse_line_wr_pulse   <= 1'b0;
            c0_plse_poly  <= 16'h8005;
            c0_plse_init  <= 16'hFFFF;
            c0_plse_ctrl  <= 8'h00;
            c0_plse_ctrl_wr_pulse   <= 1'b0;
            c0_plse_crc_reset_pulse <= 1'b0;
            c0_plse_filt  <= 8'h00;
            c1_plse_line  <= 8'd0;
            c1_plse_line_wr_pulse   <= 1'b0;
            c1_plse_poly  <= 16'h8005;
            c1_plse_init  <= 16'hFFFF;
            c1_plse_ctrl  <= 8'h00;
            c1_plse_ctrl_wr_pulse   <= 1'b0;
            c1_plse_crc_reset_pulse <= 1'b0;
            c1_plse_filt  <= 8'h00;
            xbar_pin_map  <= 16'h0000;
            xbar_ctrl     <= 8'h00;
            c0_exec_ctrl  <= 16'h03E0;
            c0_shift_ctrl <= 16'h1210;
            c0_pin_base   <= 16'h014A;
            c0_pin_side   <= 16'h03FF;
            c0_pin_width  <= 8'h11;
            c1_exec_ctrl  <= 16'h03E0;
            c1_shift_ctrl <= 16'h1210;
            c1_pin_base   <= 16'h1D8C;
            c1_pin_side   <= 16'h03FF;
            c1_pin_width  <= 8'h11;
        end else if (ena) begin
            cs_n_sync_q             <= {cs_n_sync_q[0], spi_cs_n};
            sclk_sync_q             <= {sclk_sync_q[0], spi_sclk};
            mosi_sync_q             <= {mosi_sync_q[0], spi_mosi};
            prev_cs_n               <= cs_n_s;
            prev_sclk               <= sclk_s;
            miso_bit_reg            <= next_miso_bit;
            miso_shift              <= next_miso_shift;
            c0_plse_line_wr_pulse   <= 1'b0;
            c1_plse_line_wr_pulse   <= 1'b0;
            c0_plse_ctrl_wr_pulse   <= 1'b0;
            c1_plse_ctrl_wr_pulse   <= 1'b0;
            c0_plse_crc_reset_pulse <= 1'b0;
            c1_plse_crc_reset_pulse <= 1'b0;

            if (cs_n_s) begin
                bit_cnt     <= 3'd0;
                header_done <= 1'b0;
                byte_parity <= 1'b0;
                imem_phase  <= 2'd0;
                word_buf    <= 16'd0;
            end else begin
                if (prev_cs_n) begin
                    bit_cnt     <= 3'd0;
                    header_done <= 1'b0;
                    byte_parity <= 1'b0;
                    imem_phase  <= 2'd0;
                end else if (rising_sclk) begin
                    logic [7:0] mosi_byte;
                    mosi_byte  = {mosi_shift[6:0], mosi_s};
                    mosi_shift <= mosi_byte;

                    if (bit_cnt == 3'd7) begin
                        bit_cnt <= 3'd0;
                        if (!header_done) begin
                            header_done <= 1'b1;
                            byte_parity <= 1'b1; // Next byte is idx=1 (odd)
                            spi_cmd     <= mosi_byte[7:6];
                            spi_addr    <= mosi_byte[5:0];
                            imem_phase  <= 2'd0;
                            imem_ptr    <= mosi_byte[4:0];
                            if (mosi_byte[7:6] == 2'b00) begin
                                word_buf <= read_reg_mux(mosi_byte[5:0]);
                            end
                        end else begin
                            byte_parity <= ~byte_parity;
                            if (spi_cmd == 2'b01 && is_reg_16bit(spi_addr) && byte_parity == 1'b1) begin
                                word_buf[7:0] <= mosi_byte;
                            end else if (spi_cmd == 2'b11 && byte_parity == 1'b1) begin
                                word_buf[7:0] <= mosi_byte;
                            end else if (spi_cmd == 2'b10) begin
                                if (imem_phase == 2'd0) begin
                                    word_buf[7:0] <= mosi_byte;
                                    imem_phase    <= 2'd1;
                                end else if (imem_phase == 2'd1) begin
                                    word_buf[15:8] <= mosi_byte;
                                    imem_phase     <= 2'd2;
                                end else begin
                                    imem_phase <= 2'd0;
                                    imem_ptr   <= imem_ptr + 5'd1;
                                end
                            end
                        end
                    end else begin
                        bit_cnt <= bit_cnt + 3'd1;
                    end
                end
            end

            // Register write execution
            if (ena && reg_wr_commit) begin
                case (reg_wr_addr)
                    REG_SYS_CTRL: begin
                        core0_en     <= reg_wr_data[0];
                        core1_en     <= reg_wr_data[1];
                    end
                    REG_CORE0_DIV_INT:   c0_div_int   <= (reg_wr_data == 16'd0) ? 16'd1 : reg_wr_data;
                    REG_CORE0_DIV_FRAC:  c0_div_frac  <= reg_wr_data[7:0];
                    REG_CORE1_DIV_INT:   c1_div_int   <= (reg_wr_data == 16'd0) ? 16'd1 : reg_wr_data;
                    REG_CORE1_DIV_FRAC:  c1_div_frac  <= reg_wr_data[7:0];
                    REG_CORE0_PLSE_LINE: begin
                        c0_plse_line          <= reg_wr_data[7:0];
                        c0_plse_line_wr_pulse <= 1'b1;
                    end
                    REG_CORE0_PLSE_POLY: c0_plse_poly <= reg_wr_data;
                    REG_CORE0_PLSE_INIT: begin
                        c0_plse_init            <= reg_wr_data;
                        c0_plse_crc_reset_pulse <= 1'b1;
                    end
                    REG_CORE0_PLSE_CTRL: begin
                        c0_plse_ctrl            <= reg_wr_data[7:0] & 8'hBF;
                        c0_plse_ctrl_wr_pulse   <= 1'b1;
                        c0_plse_crc_reset_pulse <= reg_wr_data[6];
                    end
                    REG_CORE0_PLSE_FILT: c0_plse_filt <= reg_wr_data[7:0];
                    REG_CORE1_PLSE_LINE: begin
                        c1_plse_line          <= reg_wr_data[7:0];
                        c1_plse_line_wr_pulse <= 1'b1;
                    end
                    REG_CORE1_PLSE_POLY: c1_plse_poly <= reg_wr_data;
                    REG_CORE1_PLSE_INIT: begin
                        c1_plse_init            <= reg_wr_data;
                        c1_plse_crc_reset_pulse <= 1'b1;
                    end
                    REG_CORE1_PLSE_CTRL: begin
                        c1_plse_ctrl            <= reg_wr_data[7:0] & 8'hBF;
                        c1_plse_ctrl_wr_pulse   <= 1'b1;
                        c1_plse_crc_reset_pulse <= reg_wr_data[6];
                    end
                    REG_CORE1_PLSE_FILT: c1_plse_filt  <= reg_wr_data[7:0];
                    REG_XBAR_PIN_MAP:    xbar_pin_map  <= reg_wr_data;
                    REG_XBAR_CTRL:       xbar_ctrl     <= reg_wr_data[7:0];
                    REG_CORE0_EXEC_CTRL: c0_exec_ctrl  <= reg_wr_data;
                    REG_CORE0_SHIFT_CTL: c0_shift_ctrl <= reg_wr_data;
                    REG_CORE0_PIN_BASE:  c0_pin_base   <= reg_wr_data;
                    REG_CORE0_PIN_SIDE:  c0_pin_side   <= reg_wr_data;
                    REG_CORE0_PIN_WIDTH: c0_pin_width  <= reg_wr_data[7:0];
                    REG_CORE1_EXEC_CTRL: c1_exec_ctrl  <= reg_wr_data;
                    REG_CORE1_SHIFT_CTL: c1_shift_ctrl <= reg_wr_data;
                    REG_CORE1_PIN_BASE:  c1_pin_base   <= reg_wr_data;
                    REG_CORE1_PIN_SIDE:  c1_pin_side   <= reg_wr_data;
                    REG_CORE1_PIN_WIDTH: c1_pin_width  <= reg_wr_data[7:0];
                    default: ;
                endcase
            end
        end
    end

endmodule

`default_nettype wire
