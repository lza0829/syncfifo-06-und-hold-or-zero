// Top-level synchronous queue: storage + pointers + occupancy lamps.
//
// Empty-read (underflow) policy is selected by UND_POLICY:
//   `FIFO_UND_HOLD_LAST (0, default): an empty-read window keeps the last legal
//                                     dequeued byte on rd_data;
//   `FIFO_UND_DRIVE_ZERO (1):         every empty-window read drives rd_data 0.
// Non-empty pop alignment is unchanged: rd_data still comes straight from the
// synchronous queue memory at the read head. und_win marks cycles where a pop
// is requested while empty (the empty-read window); rd_fire marks accepted
// legal pops (rd_en & ~empty). The two strobes are mutually exclusive and can
// be used by the scoreboard / waveform checker to avoid counting empty reads
// as dequeues.
`include "fifo_params.vh"

module sync_fifo #(
    parameter integer DATA_W   = `FIFO_DATA_W,
    parameter integer DEPTH    = `FIFO_DEPTH,
    parameter integer ADDR_W   = `FIFO_ADDR_W,
    parameter integer AF_LEVEL = `FIFO_AF_LEVEL,
    parameter integer AE_LEVEL = `FIFO_AE_LEVEL,
    parameter integer UND_POLICY = `FIFO_UND_POLICY_DEFAULT
) (
    input  wire                 clk,
    input  wire                 rst_n,
    input  wire                 wr_en,
    input  wire [DATA_W-1:0]    wr_data,
    input  wire                 rd_en,
    output wire [DATA_W-1:0]    rd_data,
    output wire                 full,
    output wire                 empty,
    output wire                 almost_full,
    output wire                 almost_empty,
    output wire [ADDR_W:0]      level,
    // Empty-read window marker: rd_en asserted while the queue is empty.
    output wire                 und_win,
    // Legal pop strobe: rd_en accepted by the pointer logic (rd_en & ~empty).
    output wire                 rd_fire
);
    wire [ADDR_W-1:0] wptr;
    wire [ADDR_W-1:0] rptr;
    wire              we;
    wire              ptr_full;
    wire              ptr_empty;
    wire [DATA_W-1:0] mem_rdata;

    assign we = wr_en & ~ptr_full;

    fifo_ptr #(
        .DEPTH(DEPTH),
        .ADDR_W(ADDR_W)
    ) u_ptr (
        .clk   (clk),
        .rst_n (rst_n),
        .push  (wr_en),
        .pop   (rd_en),
        .wptr  (wptr),
        .rptr  (rptr),
        .count (level),
        .full  (ptr_full),
        .empty (ptr_empty)
    );

    fifo_mem #(
        .DATA_W(DATA_W),
        .DEPTH (DEPTH),
        .ADDR_W(ADDR_W)
    ) u_mem (
        .clk   (clk),
        .we    (we),
        .waddr (wptr),
        .wdata (wr_data),
        .raddr (rptr),
        .rdata (mem_rdata)
    );

    // ---- Empty-read policy and window markers -----------------------------
    // Exact hardware truth for the two pop-request outcomes. fifo_ptr gates
    // its pointer advance with the same condition, so rd_fire is the actual
    // legal-dequeue strobe and und_win is the empty-read window.
    assign rd_fire = rd_en & ~ptr_empty;
    assign und_win = rd_en &  ptr_empty;

    // Hold the byte of the most recent legal dequeue. On a legal pop the read
    // head still presents the dequeued word at the clock edge, so capturing
    // mem_rdata here records exactly the last valid out bytes. This is a
    // clocked register with synchronous-ish async reset: it never infers a
    // latch.
    reg [DATA_W-1:0] last_rd;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)
            last_rd <= {DATA_W{1'b0}};
        else if (rd_fire)
            last_rd <= mem_rdata;
    end

    // Read-port mux. The ternary assigns rd_data in every branch (empty and
    // non-empty, both policy codes), so synthesis sees a pure combinational
    // mux with no latch. Non-empty cycles keep the original memory-read
    // alignment; only empty windows are policy-shaped.
    assign rd_data = ptr_empty
                   ? ((UND_POLICY == `FIFO_UND_DRIVE_ZERO)
                        ? {DATA_W{1'b0}}
                        : last_rd)
                   : mem_rdata;

    fifo_flags #(
        .ADDR_W  (ADDR_W),
        .DEPTH   (DEPTH),
        .AF_LEVEL(AF_LEVEL),
        .AE_LEVEL(AE_LEVEL)
    ) u_flags (
        .level        (level),
        .full         (full),
        .empty        (empty),
        .almost_full  (almost_full),
        .almost_empty (almost_empty)
    );
endmodule
