`timescale 1ns/1ps
`include "../rtl/fifo_params.vh"

// Dedicated empty-read (underflow) policy checker for
// syncfifo-06-und-hold-or-zero.
//
// The same stimulus string is compiled/run twice:
//   -DUND_POLICY_SEL=0  -> UND_POLICY=und_hold_last  (empty window keeps the
//                          last legal dequeued byte)
//   -DUND_POLICY_SEL=1  -> UND_POLICY=und_drive_zero (empty window drives 0)
//
// Two independent queues live in this testbench:
//   q=A (甲) and q=B (乙). They share clk/rst_n only; each has its own
//   enables, expected words, legal-dequeue counter and empty-read counter.
//   Empty reads on A can therefore never be summed into B's scoreboard.
//
// Alignment for real pops is unchanged from tb_sync_fifo: sample rd_data at
// #1 after the setup edge (the head word the next edge will dequeue), then
// pulse rd_en. Empty-read windows are held bursts; every sample is recorded
// with its simulation time so the Python waveform checker can cross-check the
// VCD marker/word stream cycle by cycle.
module tb_und_empty;
    localparam integer DATA_W = `FIFO_DATA_W;
    localparam integer DEPTH  = `FIFO_DEPTH;
    localparam integer ADDR_W = `FIFO_ADDR_W;

    `ifndef UND_POLICY_SEL
      `define UND_POLICY_SEL 0
    `endif
    localparam integer POLICY = `UND_POLICY_SEL;

    `ifndef UND_VCD
      `define UND_VCD "data/runs/tb_und_empty.vcd"
    `endif

    reg clk;
    reg rst_n;
    initial clk = 1'b0;
    always #5 clk = ~clk;

    // ---------------- queue A (甲) ----------------
    reg                   wr_en_a;
    reg  [DATA_W-1:0]     wr_data_a;
    reg                   rd_en_a;
    wire [DATA_W-1:0]     rd_data_a;
    wire                  full_a, empty_a, af_a, ae_a;
    wire [ADDR_W:0]       level_a;
    wire                  und_win_a, rd_fire_a;

    sync_fifo #(
        .DATA_W(DATA_W),
        .DEPTH(DEPTH),
        .ADDR_W(ADDR_W),
        .AF_LEVEL(`FIFO_AF_LEVEL),
        .AE_LEVEL(`FIFO_AE_LEVEL),
        .UND_POLICY(POLICY)
    ) dut_a (
        .clk(clk), .rst_n(rst_n),
        .wr_en(wr_en_a), .wr_data(wr_data_a),
        .rd_en(rd_en_a), .rd_data(rd_data_a),
        .full(full_a), .empty(empty_a),
        .almost_full(af_a), .almost_empty(ae_a),
        .level(level_a),
        .und_win(und_win_a), .rd_fire(rd_fire_a)
    );

    // ---------------- queue B (乙) ----------------
    reg                   wr_en_b;
    reg  [DATA_W-1:0]     wr_data_b;
    reg                   rd_en_b;
    wire [DATA_W-1:0]     rd_data_b;
    wire                  full_b, empty_b, af_b, ae_b;
    wire [ADDR_W:0]       level_b;
    wire                  und_win_b, rd_fire_b;

    sync_fifo #(
        .DATA_W(DATA_W),
        .DEPTH(DEPTH),
        .ADDR_W(ADDR_W),
        .AF_LEVEL(`FIFO_AF_LEVEL),
        .AE_LEVEL(`FIFO_AE_LEVEL),
        .UND_POLICY(POLICY)
    ) dut_b (
        .clk(clk), .rst_n(rst_n),
        .wr_en(wr_en_b), .wr_data(wr_data_b),
        .rd_en(rd_en_b), .rd_data(rd_data_b),
        .full(full_b), .empty(empty_b),
        .almost_full(af_b), .almost_empty(ae_b),
        .level(level_b),
        .und_win(und_win_b), .rd_fire(rd_fire_b)
    );

    // ---------------- bookkeeping ----------------
    integer err_a, err_b;
    integer legal_a, ecnt_a;   // legal dequeues / empty-window cycles, A
    integer legal_b, ecnt_b;    // same, B

    initial begin
        $dumpfile(`UND_VCD);
        $dumpvars(0, tb_und_empty);
    end

    // Push one byte using the same handshake as tb_sync_fifo.push_byte.
    task automatic push_q;
        input integer        q;
        input [DATA_W-1:0]   d;
        begin
            @(posedge clk);
            #1;
            if (q == 0) begin
                if (full_a) begin
                    $display("UND_FAIL q=A push rejected at full d=%02h level=%0d", d, level_a);
                    err_a = err_a + 1;
                end else begin
                    wr_en_a = 1'b1;
                    wr_data_a = d;
                    @(posedge clk);
                    #1;
                    wr_en_a = 1'b0;
                end
            end else begin
                if (full_b) begin
                    $display("UND_FAIL q=B push rejected at full d=%02h level=%0d", d, level_b);
                    err_b = err_b + 1;
                end else begin
                    wr_en_b = 1'b1;
                    wr_data_b = d;
                    @(posedge clk);
                    #1;
                    wr_en_b = 1'b0;
                end
            end
        end
    endtask

    // Legal pop with the unchanged alignment; compare the head word sampled
    // before the pop edge against the expected byte.
    task automatic pop_expect_q;
        input integer        q;
        input integer        ep;
        input integer        idx;
        input [DATA_W-1:0]   exp;
        reg   [DATA_W-1:0]   saw;
        reg                  ok;
        begin
            @(posedge clk);
            #1;
            if (q == 0) begin
                if (empty_a) begin
                    $display("UND_FAIL q=A ep=%0d idx=%0d pop issued while empty", ep, idx);
                    err_a = err_a + 1;
                end else begin
                    saw = rd_data_a;
                    ok  = (saw === exp);
                    if (!ok) begin
                        $display("UND_FAIL q=A ep=%0d idx=%0d got=%02h exp=%02h",
                                 ep, idx, saw, exp);
                        err_a = err_a + 1;
                    end
                    $display("UND_POP q=A ep=%0d idx=%0d rd=%02h exp=%02h ok=%0d",
                             ep, idx, saw, exp, ok);
                    rd_en_a = 1'b1;
                    @(posedge clk);
                    #1;
                    rd_en_a = 1'b0;
                    legal_a = legal_a + 1;
                end
            end else begin
                if (empty_b) begin
                    $display("UND_FAIL q=B ep=%0d idx=%0d pop issued while empty", ep, idx);
                    err_b = err_b + 1;
                end else begin
                    saw = rd_data_b;
                    ok  = (saw === exp);
                    if (!ok) begin
                        $display("UND_FAIL q=B ep=%0d idx=%0d got=%02h exp=%02h",
                                 ep, idx, saw, exp);
                        err_b = err_b + 1;
                    end
                    $display("UND_POP q=B ep=%0d idx=%0d rd=%02h exp=%02h ok=%0d",
                             ep, idx, saw, exp, ok);
                    rd_en_b = 1'b1;
                    @(posedge clk);
                    #1;
                    rd_en_b = 1'b0;
                    legal_b = legal_b + 1;
                end
            end
        end
    endtask

    // Hold rd_en for k consecutive cycles while empty: a burst of empty reads.
    // Every post-edge sample must obey the selected policy and the window
    // marker must be high while the legal-pop strobe stays low.
    task automatic burst_empty_q;
        input integer        q;
        input integer        ep;
        input integer        k;
        input [DATA_W-1:0]   last_byte;
        integer              j;
        reg   [DATA_W-1:0]   s;
        begin
            @(posedge clk);
            #1;
            if (q == 0) begin
                if (!empty_a) begin
                    $display("UND_FAIL q=A ep=%0d empty burst start but empty=0 level=%0d",
                             ep, level_a);
                    err_a = err_a + 1;
                end
                rd_en_a = 1'b1;
            end else begin
                if (!empty_b) begin
                    $display("UND_FAIL q=B ep=%0d empty burst start but empty=0 level=%0d",
                             ep, level_b);
                    err_b = err_b + 1;
                end
                rd_en_b = 1'b1;
            end

            for (j = 0; j < k; j = j + 1) begin
                @(posedge clk);
                #1;
                if (q == 0) begin
                    s = rd_data_a;
                    if (und_win_a !== 1'b1) begin
                        $display("UND_FAIL q=A ep=%0d j=%0d und_win missing", ep, j);
                        err_a = err_a + 1;
                    end
                    if (rd_fire_a !== 1'b0) begin
                        $display("UND_FAIL q=A ep=%0d j=%0d empty read produced rd_fire", ep, j);
                        err_a = err_a + 1;
                    end
                    if (empty_a !== 1'b1 || level_a != 0) begin
                        $display("UND_FAIL q=A ep=%0d j=%0d empty/level drifted empty=%b level=%0d",
                                 ep, j, empty_a, level_a);
                        err_a = err_a + 1;
                    end
                    // The captured last legal word must exist in the hold reg
                    // under both policies (the zero mux only shapes the port).
                    if (dut_a.last_rd !== last_byte) begin
                        $display("UND_FAIL q=A ep=%0d j=%0d last_rd=%02h exp=%02h",
                                 ep, j, dut_a.last_rd, last_byte);
                        err_a = err_a + 1;
                    end
                    if (POLICY == `FIFO_UND_HOLD_LAST) begin
                        if (s !== last_byte) begin
                            $display("UND_FAIL q=A hold-window rd=%02h must stick to last=%02h",
                                     s, last_byte);
                            err_a = err_a + 1;
                        end
                    end else begin
                        if (s !== {DATA_W{1'b0}}) begin
                            $display("UND_FAIL q=A zero-window rd=%02h must be 00", s);
                            err_a = err_a + 1;
                        end
                    end
                    $display("UND_ESAMPLE q=A ep=%0d idx=%0d t=%0d rd=%02h win=%1b fire=%1b empty=%1b",
                             ep, j, $time, s, und_win_a, rd_fire_a, empty_a);
                    ecnt_a = ecnt_a + 1;
                end else begin
                    s = rd_data_b;
                    if (und_win_b !== 1'b1) begin
                        $display("UND_FAIL q=B ep=%0d j=%0d und_win missing", ep, j);
                        err_b = err_b + 1;
                    end
                    if (rd_fire_b !== 1'b0) begin
                        $display("UND_FAIL q=B ep=%0d j=%0d empty read produced rd_fire", ep, j);
                        err_b = err_b + 1;
                    end
                    if (empty_b !== 1'b1 || level_b != 0) begin
                        $display("UND_FAIL q=B ep=%0d j=%0d empty/level drifted empty=%b level=%0d",
                                 ep, j, empty_b, level_b);
                        err_b = err_b + 1;
                    end
                    if (dut_b.last_rd !== last_byte) begin
                        $display("UND_FAIL q=B ep=%0d j=%0d last_rd=%02h exp=%02h",
                                 ep, j, dut_b.last_rd, last_byte);
                        err_b = err_b + 1;
                    end
                    if (POLICY == `FIFO_UND_HOLD_LAST) begin
                        if (s !== last_byte) begin
                            $display("UND_FAIL q=B hold-window rd=%02h must stick to last=%02h",
                                     s, last_byte);
                            err_b = err_b + 1;
                        end
                    end else begin
                        if (s !== {DATA_W{1'b0}}) begin
                            $display("UND_FAIL q=B zero-window rd=%02h must be 00", s);
                            err_b = err_b + 1;
                        end
                    end
                    $display("UND_ESAMPLE q=B ep=%0d idx=%0d t=%0d rd=%02h win=%1b fire=%1b empty=%1b",
                             ep, j, $time, s, und_win_b, rd_fire_b, empty_b);
                    ecnt_b = ecnt_b + 1;
                end
            end

            if (q == 0) rd_en_a = 1'b0;
            else        rd_en_b = 1'b0;
            #1;
            $display("UND_EBURST q=%s ep=%0d k=%0d", (q == 0) ? "A" : "B", ep, k);
        end
    endtask

    // Queue A trajectory: drain C0..C4, six empty reads; then refill
    // E0..E2 after the empty window, drain again, two more empty reads. The
    // second drain's count must not include any earlier empty-read cycle.
    task automatic run_queue_a;
        integer i;
        begin
            $display("UND_EP q=A ep=1 fill_n=5 base=c0 last=c4 burst_k=6");
            for (i = 0; i < 5; i = i + 1)
                push_q(0, 8'hC0 + i[7:0]);
            for (i = 0; i < 5; i = i + 1)
                pop_expect_q(0, 1, i, 8'hC0 + i[7:0]);
            burst_empty_q(0, 1, 6, 8'hC4);

            $display("UND_EP q=A ep=2 fill_n=3 base=e0 last=e2 burst_k=2");
            for (i = 0; i < 3; i = i + 1)
                push_q(0, 8'hE0 + i[7:0]);
            for (i = 0; i < 3; i = i + 1)
                pop_expect_q(0, 2, i, 8'hE0 + i[7:0]);
            burst_empty_q(0, 2, 2, 8'hE2);

            $display("UND_COUNT q=A legal=%0d empty=%0d", legal_a, ecnt_a);
        end
    endtask

    // Queue B trajectory runs concurrently with A and uses different data and
    // lengths: 10..13 drained (last 0x13) + four empty reads; then 70..71
    // drained (last 0x71) + two empty reads.
    task automatic run_queue_b;
        integer i;
        begin
            $display("UND_EP q=B ep=1 fill_n=4 base=10 last=13 burst_k=4");
            for (i = 0; i < 4; i = i + 1)
                push_q(1, 8'h10 + i[7:0]);
            for (i = 0; i < 4; i = i + 1)
                pop_expect_q(1, 1, i, 8'h10 + i[7:0]);
            burst_empty_q(1, 1, 4, 8'h13);

            $display("UND_EP q=B ep=2 fill_n=2 base=70 last=71 burst_k=2");
            for (i = 0; i < 2; i = i + 1)
                push_q(1, 8'h70 + i[7:0]);
            for (i = 0; i < 2; i = i + 1)
                pop_expect_q(1, 2, i, 8'h70 + i[7:0]);
            burst_empty_q(1, 2, 2, 8'h71);

            $display("UND_COUNT q=B legal=%0d empty=%0d", legal_b, ecnt_b);
        end
    endtask

    initial begin
        clk    = 1'b0;
        rst_n  = 1'b0;
        wr_en_a = 1'b0; wr_data_a = 8'h00; rd_en_a = 1'b0;
        wr_en_b = 1'b0; wr_data_b = 8'h00; rd_en_b = 1'b0;
        err_a = 0; err_b = 0;
        legal_a = 0; ecnt_a = 0;
        legal_b = 0; ecnt_b = 0;
        repeat (4) @(posedge clk);
        rst_n = 1'b1;
        @(posedge clk);
        #1;

        fork
            run_queue_a();
            run_queue_b();
        join

        #2;
        if (err_a == 0 && err_b == 0) begin
            $display("UND_PASS policy_code=%0d errors=0 A_legal=%0d A_empty=%0d B_legal=%0d B_empty=%0d",
                     POLICY, legal_a, ecnt_a, legal_b, ecnt_b);
        end else begin
            $display("UND_FAIL policy_code=%0d errors=%0d A_err=%0d B_err=%0d",
                     POLICY, err_a + err_b, err_a, err_b);
        end
        $finish;
    end
endmodule
