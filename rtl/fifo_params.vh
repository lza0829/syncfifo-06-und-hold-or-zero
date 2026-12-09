// Shared sizing and empty-read (underflow) policy codes for the sync queue stack.
`ifndef FIFO_PARAMS_VH
`define FIFO_PARAMS_VH
`define FIFO_DATA_W   8
`define FIFO_DEPTH    16
`define FIFO_ADDR_W   4
`define FIFO_AF_LEVEL 12
`define FIFO_AE_LEVEL 4

// Empty-read window policy (task syncfifo-06-und-hold-or-zero).
//   FIFO_UND_HOLD_LAST 0 : while empty, rd_data keeps the last legal dequeued
//                          byte; empty reads are never dequeues.
//   FIFO_UND_DRIVE_ZERO 1 : every empty-window read drives rd_data to all 0;
//                          the held last word must never appear on the port.
`define FIFO_UND_HOLD_LAST  0
`define FIFO_UND_DRIVE_ZERO 1
`define FIFO_UND_POLICY_DEFAULT `FIFO_UND_HOLD_LAST
`endif
