; ==============================================================================
; USB Low-Speed (1.5 Mbps) Packet Transmitter (usb_ls_tx.pasm)
;
; Packet format:
;   TX FIFO Word 0: {PID[7:0], SYNC=0x80}  (16 bits, CRC disabled)
;   TX FIFO Word 1: Payload 16-bit word     (16 bits, hardware CRC-16 enabled)
;   Hardware appends bitwise-inverted CRC-16 via `MOV OSR, ~CRC`
;   EOP: 2 bit-times SE0 (D+=0, D-=0), followed by 1 bit-time J-state (D+=0, D-=1)
;
; Timing: 4 core ticks per USB bit (DIV_INT = 10 at 60.0 MHz -> 40 sys_clks/bit = 1.500 Mbps)
; U-PLSE Config (v3.1/v3.5):
;   PLSE_CFG  = tx_fsm_en=1 (NRZI LUT), stuff_n=6, stuff_pol=0, diff_out=1 (`C*_PLSE_BIT_CLKS` = ticks/bit)
;   CRC_POLY  = 0x0000A001 (bitrev16(0x8005)), CRC_INIT = 0x0000FFFF, CRC_CTRL = 0x20 (reflect=1, host-aligned)
;   OUT_BASE  = 2 (PROTO_IO[2]=D+, PROTO_IO[3]=D-), SET_BASE = 2, SET_COUNT = 2, OUT_SHIFTDIR = 1 (LSB-first)
; ==============================================================================
.program usb_ls_tx
.origin 0

    SET   PINS, 2               ; Idle J-state (D+=0, D-=1)

.wrap_target
start:
    PULL  BLOCK                 ; Wait for {PID, SYNC} header word
    SET   PLSE, 0b00001         ; Reset CRC accumulator, keep CRC disabled during SYNC+PID
    SET   X, 14                 ; Loop bits 0..14 (15 iterations * 4 ticks)

hdr_loop:
    OUT   PINS, 1       [2]     ; Bit ticks 0..2
    JMP   X--, hdr_loop         ; Bit tick 3

    ; Bit 15 of header + zero-gap transition to payload
    OUT   PINS, 1               ; Header bit 15 (tick 0)
    PULL  BLOCK                 ; Fetch 16-bit payload word (tick 1)
    SET   PLSE, 0b00011         ; Reset & enable CRC-16 for payload (tick 2)
    SET   X, 14                 ; Payload loop bits 0..14 (tick 3)

data_loop:
    OUT   PINS, 1       [2]     ; Payload bit ticks 0..2 (U-PLSE auto-holds on 6 ones)
    JMP   X--, data_loop        ; Payload bit tick 3

    ; Bit 15 of payload + zero-gap latch of inverted hardware CRC-16
    OUT   PINS, 1               ; Payload bit 15 (tick 0; updates CRC-16)
    MOV   OSR, ~CRC             ; Load bitwise-inverted CRC-16 into OSR (tick 1)
    SET   PLSE, 0b00000         ; Disable CRC accumulation while shifting CRC out (tick 2)
    SET   X, 15                 ; 16 CRC bits (tick 3)

crc_loop:
    OUT   PINS, 1       [2]     ; CRC bit ticks 0..2 (still NRZI + bit-stuffed!)
    JMP   X--, crc_loop         ; CRC bit tick 3

    ; End-of-Packet (EOP): 2 bit-times SE0 (8 ticks) + 1 bit-time J-state (4 ticks)
    SET   PINS, 0       [7]     ; SE0 (D+=0, D-=0)
    SET   PINS, 2       [3]     ; J-state idle (D+=0, D-=1)
.wrap
