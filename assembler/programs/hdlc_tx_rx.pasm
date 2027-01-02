; ==============================================================================
; Dual-Role HDLC Framer / Deframer (N=5 Stuffing + CRC-16/CCITT 0xF0B8)
; (hdlc_tx_rx.pasm)
;
; @timing role=tx target_rate_hz=1000000 div_int=15
;
; Single reusable program for BOTH roles (selected via TX FIFO Word 0):
;   Word 0 == 0 -> TX Mode: unstuffed 0x7E flag + N=5 stuffed payload &
;                           inverted CRC-16/CCITT (0x1021) + unstuffed 0x7E flag
;   Word 0 == 1 -> RX Mode: sync on 0x7E opening flag + HW N=5 destuffer +
;                           HW CRC-16/CCITT checking residue 0x0000F0B8
;
; Timing: 4 core ticks/bit @ DIV_INT=15 (60.0 MHz -> 1.000 Mbps, 0 bubbles)
;         Also runs at DIV_INT=3, C*_PLSE_BIT_CLKS=12 in fast loopback.
;
; U-PLSE Config:
;   PLSE_CFG      = stuff_n=5, stuff_pol=0 (ones-only), tx_fsm_en=0, rx_fsm_en=0
;   SHIFT_CTRL    = out_shiftdir=1, in_shiftdir=1, autopull=0, autopush=1 (push_th=16)
;                   RX sets rx_destuff_en=1 (bit 15)
;   PLSE_CRC_POLY = 0x00008408 (bitrev16(0x1021)), PLSE_CRC_INIT = 0x0000FFFF
;   PLSE_CRC_CTRL = TX: dir=0, reflect=1, xorout_inv=1
;                   RX: dir=1, reflect=1, residue_sel=3 (0x0000F0B8)
;   TX FIFO (TX): Word 0=0, Word 1=payload16
;   TX FIFO (RX): Word 0=1, Word 1=total_wire_bits-1 (payload+FCS+stuff bits)
; ==============================================================================
.program hdlc_tx_rx
.origin 0

    PULL  BLOCK                 ; Word 0: role selector (0 = TX, 1 = RX)
    OUT   X, 1
    JMP   !X, hdlc_tx
    JMP   hdlc_rx

; ----------------------------- HDLC TX ROLE -----------------------------------
hdlc_tx:
    SET   PINS, 1               ; Idle mark (all 1s)
    PULL  BLOCK                 ; Word 1: 16-bit payload (LSB-first)
    ; Opening flag 0x7E (0,1,1,1,1,1,1,0) emitted unstuffed via SET PINS (4 ticks/bit)
    SET   PINS, 0       [3]     ; bit 0 = 0
    SET   PINS, 1       [23]    ; bits 1..6 = 111111 (6 ones — unstuffed flag!)
    SET   PINS, 0       [3]     ; bit 7 = 0

tx_payload:
    SET   PLSE, 0b00011         ; Reset & enable HW CRC-16/CCITT
    SET   X, 14
pay_loop:
    OUT   PINS, 1       [2]     ; 4 ticks/bit (HW N=5 ones-only stuffing + plse_hold!)
    JMP   X--, pay_loop
    OUT   PINS, 1               ; Bit 15 (tick 0; updates HW CRC-16)
    MOV   OSR, CRC              ; Tick 1: load ~CRC-16 (via xorout_inv=1)
    SET   PLSE, 0b00000         ; Tick 2: disable CRC during FCS emission
    SET   X, 15                 ; Tick 3: 16 FCS bits

fcs_loop:
    OUT   PINS, 1       [2]     ; 4 ticks/bit (FCS is still HW N=5 stuffed!)
    JMP   X--, fcs_loop

    ; Closing flag 0x7E (0,1,1,1,1,1,1,0) emitted unstuffed via SET PINS
    SET   PINS, 0       [3]     ; bit 0 = 0
    SET   PINS, 1       [23]    ; bits 1..6 = 111111 (6 ones — unstuffed flag!)
    SET   PINS, 0       [3]     ; bit 7 = 0
    SET   PINS, 1       [7]     ; Return idle mark (1)
tx_done:
    JMP   tx_done

; ----------------------------- HDLC RX ROLE -----------------------------------
hdlc_rx:
    PULL  BLOCK                 ; Word 1: total wire bit count (payload+FCS+stuff) - 1
    MOV   Y, OSR
    SET   PLSE, 0b01000         ; Reset RX destuffer & line/stuff errors
    WAIT  0 PIN 0               ; Wait for opening 0x7E flag bit 0 (0)
    WAIT  1 PIN 0               ; Wait for opening 0x7E flag bit 1 (1)
    NOP                 [23]    ; Skip 6 ones (bits 1..6 = 24 ticks)
    WAIT  0 PIN 0       [5]     ; Closing edge of opening 0x7E flag bit 7 -> center of payload[0]
    SET   PLSE, 0b00011         ; Reset & enable HW CRC-16/CCITT (RX mode, 0xF0B8)

rx_loop:
    IN    PINS, 1       [2]     ; 4 ticks/bit: HW N=5 destuff + HW CRC-16 -> autopush
    JMP   Y--, rx_loop

    SET   PLSE, 0b00000         ; Frame-end crc_en 1->0 latches verdict vs 0x0000F0B8
rx_done:
    JMP   rx_done
