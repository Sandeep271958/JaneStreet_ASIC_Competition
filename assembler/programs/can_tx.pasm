; ==============================================================================
; CAN 2.0B Frame Transmitter (can_tx.pasm)
;
; Frame format (MSB-first, 4 core ticks per CAN bit; DIV_INT=15 @ 60.0 MHz = 1.000 Mbps):
;   TX FIFO Word 0: SOF(0) + 11-bit ID + RTR + IDE + r0 + DLC[3] (16 bits)
;   TX FIFO Word 1: DLC[2:0] + 13 payload bits (16 bits)
;   Hardware appends 15-bit CRC-15 (0x4599) via `MOV OSR, CRC`, bit-stuffed by U-PLSE
;   Trailing Delimiter + ACK + EOF: 10 recessive '1' bits via SET PINS (unstuffed)
;
; U-PLSE Config:
;   PLSE_LINE = 0x68 (DIFF_OUT=0, STUFF_N=5, STUFF_POL=1 [identical], LINE_MODE=DIRECT)
;   PLSE_POLY = 0x4599, PLSE_INIT = 0x0000, PLSE_CTRL = 0x0F (width=15, reflect=0)
;   OUT_BASE = ETH_TXP(4), SET_BASE = ETH_TXP(4), OUT_SHIFTDIR = 0 (MSB-first)
; ==============================================================================
.program can_tx
.origin 0

    SET   PINS, 1               ; Bus idle recessive (1)

.wrap_target
start:
    PULL  BLOCK                 ; Word 0 (SOF + Arbitration + Control)
    SET   PLSE, 0b00011         ; Reset & enable CRC-15
    SET   X, 14

w0_loop:
    OUT   PINS, 1       [2]     ; Bits 0..14 (4 ticks/bit)
    JMP   X--, w0_loop

    OUT   PINS, 1               ; Bit 15 of Word 0 (tick 0)
    PULL  BLOCK                 ; Word 1 (Control + Data, tick 1)
    NOP                         ; Tick 2
    SET   X, 14                 ; Tick 3

w1_loop:
    OUT   PINS, 1       [2]     ; Bits 0..14 of Word 1 (4 ticks/bit)
    JMP   X--, w1_loop

    OUT   PINS, 1               ; Bit 15 of Word 1 (tick 0; finalizes CRC-15)
    MOV   OSR, CRC              ; Load 15-bit CRC-15 into OSR[14:0] (tick 1)
    OUT   NULL, 1               ; Align OSR[14] to MSB bit 15 for MSB-first shift (tick 2)
    SET   X, 14                 ; 15 CRC bits (tick 3)

crc_loop:
    OUT   PINS, 1       [2]     ; Shift CRC-15 bits (U-PLSE performs 5-identical stuffing)
    JMP   X--, crc_loop

    ; CRC Delimiter (1) + ACK Slot (1) + ACK Delimiter (1) + 7 EOF bits (1) = 10 bit-times (40 ticks)
    SET   PLSE, 0b00000         ; Disable CRC update
    SET   PINS, 1       [15]    ; 4 bit-times recessive (unstuffed via SET PINS)
    NOP                 [15]    ; +4 bit-times
    NOP                 [7]     ; +2 bit-times = 10 bit-times total
.wrap
