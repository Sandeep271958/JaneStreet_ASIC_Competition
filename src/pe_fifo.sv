`default_nettype none

/**
 * Parameterized Synchronous FIFO (Default: 4 words x 16 bits).
 * Combinational first-word fall-through (rd_data = mem[rd_ptr]) allows
 * single-cycle autopull/autopush in pe_core without pipeline bubbles.
 */
module pe_fifo #(
    parameter int WIDTH = 16,
    parameter int DEPTH = 4
) (
    input  wire              clk,
`ifdef FORMAL
    /* verilator lint_off SYNCASYNCNET */
`endif
    input  wire              rst_n,
`ifdef FORMAL
    /* verilator lint_on SYNCASYNCNET */
`endif
    input  wire              sw_rst,
    input  wire              wr_en,
    input  wire [WIDTH-1:0]  wr_data,
    input  wire              rd_en,
    output wire [WIDTH-1:0]  rd_data,
    output wire              full,
    output wire              empty,
    output wire              almost_full,
    output logic [2:0]       count
);

    localparam int ADDR_W = $clog2(DEPTH);

    logic [WIDTH-1:0] mem [0:DEPTH-1];
    logic [ADDR_W-1:0] wr_ptr;
    logic [ADDR_W-1:0] rd_ptr;

    assign empty       = (count == 3'd0);
    assign full        = (count == DEPTH[2:0]);
    assign almost_full = (count >= (DEPTH[2:0] - 3'd1));
    assign rd_data     = mem[rd_ptr];

    wire do_wr = wr_en && !full;
    wire do_rd = rd_en && !empty;

    integer i;
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wr_ptr <= {ADDR_W{1'b0}};
            rd_ptr <= {ADDR_W{1'b0}};
            count  <= 3'd0;
            for (i = 0; i < DEPTH; i = i + 1) begin
                mem[i] <= {WIDTH{1'b0}};
            end
        end else if (sw_rst) begin
            wr_ptr <= {ADDR_W{1'b0}};
            rd_ptr <= {ADDR_W{1'b0}};
            count  <= 3'd0;
            for (i = 0; i < DEPTH; i = i + 1) begin
                mem[i] <= {WIDTH{1'b0}};
            end
        end else begin
            if (do_wr) begin
                mem[wr_ptr] <= wr_data;
                wr_ptr      <= wr_ptr + {{(ADDR_W-1){1'b0}}, 1'b1};
            end
            if (do_rd) begin
                rd_ptr <= rd_ptr + {{(ADDR_W-1){1'b0}}, 1'b1};
            end
            case ({do_wr, do_rd})
                2'b10:   count <= count + 3'd1;
                2'b01:   count <= count - 3'd1;
                default: count <= count;
            endcase
        end
    end

`ifdef FORMAL
    pe_fifo_formal #(
        .DEPTH  (DEPTH),
        .ADDR_W (ADDR_W)
    ) u_formal_fifo (
        .clk         (clk),
        .rst_n       (rst_n),
        .sw_rst      (sw_rst),
        .wr_en       (wr_en),
        .rd_en       (rd_en),
        .full        (full),
        .empty       (empty),
        .almost_full (almost_full),
        .count       (count),
        .wr_ptr      (wr_ptr),
        .rd_ptr      (rd_ptr)
    );
`endif

endmodule

`default_nettype wire
