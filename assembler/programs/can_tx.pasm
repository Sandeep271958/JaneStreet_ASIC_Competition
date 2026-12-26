; ==============================================================================
; CAN 2.0B Frame Transmitter (can_tx.pasm)
;
; Frame format (MSB-first, 4 core ticks per CAN bit; DIV_INT=15 @ 60.0 MHz = 1.000 Mbps):
;   TX FIFO Word 0: SOF(0) + 11-bit ID + RTR + IDE + r0 + DLC[3] (16 bits)
;   TX FIFO Word 1: DLC[2:0] + 13 payload bits (16 bits)
;   Hardware appends 15-bit CRC-15 (0x4599) via `MOV OSR, CRC`, bit-stuffed by U-PLSE
;   Trailing Delimiter + ACK + EOF: 10 recessive '1' bits via SET PINS (unstuffed)
;
; U-PLSE Config (v3.1/v3.5):
;   PLSE_CFG = stuff_n=5, stuff_pol=1 [identical-polarity], tx_fsm_en=0 (raw NRZ)
;   CRC_POLY = 0x8B320000 (0x4599 << 17), CRC_INIT = 0x00000000, CRC_CTRL = 0x00 (normal, host-aligned)
;   OUT_BASE = 4 (PROTO_IO[4]), SET_BASE = 4, XBAR_OD_MASK = 0x10 (open-drain CAN), OUT_SHIFTDIR = 0 (MSB-first)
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

    OUT   PINS, 1               ; Bit 15 of Word 1 (tick 0; finalizes CRC-15 in [31:17])
    MOV   OSR, CRC_HI           ; Load host-aligned CRC-15 [31:17] into OSR[15:1] (tick 1)
    NOP                         ; Already MSB-aligned at bit 15 for MSB-first shift (tick 2)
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
