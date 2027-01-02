; ==============================================================================
; Classical CAN 2.0B Arbitration + Receiver + Hardware CRC-15 (can_rx_arb.pasm)
;
; @timing role=open_drain target_rate_hz=1000000 div_int=10
;
; Timing: EXACT 6 core ticks/bit @ DIV_INT=10 (60.0 MHz -> 60 sys_clks/bit = 1.000 Mbps)
;         0 taken-branch refill bubbles at DIV_INT >= 3.
;
; TX FIFO Protocol Setup:
;   Word 0: (cand_id11 << 5)      ; 11-bit candidate standard ID MSB-aligned in [15:5]
;   Word 1: remaining_wire_bits-1 ; Stuffed wire bits AFTER 12-bit SOF+ID through CRC bit 14
;
; Pin / U-PLSE Config (RX mode with open-drain arbitration drive):
;   OUT_BASE = 5, SET_BASE = 5, IN_BASE = 5, JMP_PIN = 5, XBAR_OD_MASK = 0x30 (when paired w/ C0 uio[4])
;   SHIFT_CTRL     = rx_destuff_en=1, out_shiftdir=0 (MSB), in_shiftdir=0 (MSB), autopush=1, push_th=16
;   PLSE_CFG       = tx_fsm_en=0, stuff_n=5, stuff_pol=1 (identical-pol), rx_fsm_en=0
;   PLSE_CRC_POLY  = 0x8B320000 (0x4599 << 17), PLSE_CRC_INIT = 0x00000000
;   PLSE_CRC_CTRL  = dir=1 (RX), reflect=0, reset=1, en=0, residue_sel=0 (0x00000000)
;   Note: SET PINS bypasses TX bit-stuffer/plse_hold while IN PINS, 1 drives
;         the real HW N=5 identical-polarity RX destuffer + HW CRC-15 engine!
; ==============================================================================
.program can_rx_arb
.origin 0

    SET   PINS, 1               ; Bus idle recessive (Hi-Z under XBAR_OD_MASK)
    PULL  BLOCK                 ; Word 0: candidate 11-bit arbitration ID in [15:5]
    WAIT  1 PIN 0               ; Ensure bus idle recessive before arming

.wrap_target
wait_sof:
    WAIT  0 PIN 0               ; T=0: trigger on SOF falling edge (dominant 0)
    SET   PLSE, 0b01011         ; T=1: reset destuffer & reset+enable HW CRC-15
    NOP                         ; T=2: settle to mid-SOF sample point
    IN    PINS, 1               ; T=3: sample SOF (0) into destuffer + HW CRC-15
    SET   X, 10                 ; T=4: 11 standard ID bits (ID10..ID0)
    NOP                         ; T=5: end of SOF bit cell

arb_loop:
    OUT   Y, 1                  ; T=0: load next candidate ID bit (MSB-first)
    JMP   !Y, drive_dom         ; T=1: branch if candidate bit == 0 (dominant)
    SET   PINS, 1               ; T=2: release recessive 1 (Hi-Z)
    IN    PINS, 1               ; T=3: sample resolved bus bit (destuff + CRC-15)
    JMP   PIN, arb_next         ; T=4: bus == 1 -> still winning arbitration
    JMP   !X, rx_won_lost       ; T=5: lost on last ID bit (bus stayed recessive)
    JMP   X--, rx_id_first      ; T=6 (next bit T=0) -> rx_id_first at T=1

drive_dom:
    SET   PINS, 0               ; T=2: drive dominant 0
    IN    PINS, 1               ; T=3: sample dominant 0 (destuff + CRC-15)
    NOP                         ; T=4: pad to exact 6 ticks/bit

arb_next:
    JMP   X--, arb_loop         ; T=5: loop across all 11 ID bits
    JMP   rx_won

rx_won_lost:
    PULL  NOBLOCK               ; T=0: load remaining stuffed wire bit count (-1)
    MOV   Y, OSR                ; T=1
    NOP                         ; T=2
    JMP   rx_body               ; T=3 -> body IN at T=4

rx_id_first:
    NOP                         ; T=1
    IN    PINS, 1       [1]     ; T=2..3: sample next ID bit cleanly at T=2
    JMP   X--, rx_id_tail       ; T=4 -> lands rx_id_tail at T=5
    JMP   rx_won

rx_id_tail:
    NOP                 [2]     ; T=5,0,1
    IN    PINS, 1       [1]     ; T=2..3: exact 6 ticks/bit
    JMP   X--, rx_id_tail       ; T=4

rx_won:
    PULL  NOBLOCK               ; T=5: load remaining stuffed wire bit count (-1)
    MOV   Y, OSR                ; T=0
    NOP                         ; T=1

rx_body:
    IN    PINS, 1       [4]     ; Exact 6 ticks/bit (HW N=5 destuff + HW CRC-15)
    JMP   Y--, rx_body

    ; CRC Delimiter bit-time (recessive 1): freeze CRC-15 & latch crc_mismatch_q vs 0x0
    SET   PLSE, 0b00000         ; T=2: frame-end crc_en 1->0 latches HW CRC-15 verdict
    PUSH  NOBLOCK               ; T=3: flush partial trailing bits in ISR
    MOV   X, CRC_HI             ; T=4: read CRC-15 residue (0x0000 on valid frame)
    JMP   !X, send_ack          ; T=5: drive dominant ACK=0 iff HW CRC-15 == 0
    SET   PINS, 1       [7]     ; Bad CRC: leave ACK slot recessive (no ACK)
    JMP   eof_wait

send_ack:
    SET   PINS, 0       [5]     ; Exact 6-tick dominant ACK=0 slot (60 clks @ 1 Mbps)
    SET   PINS, 1       [5]     ; ACK Delimiter recessive (1)

eof_wait:
    NOP                 [31]    ; Wait out 7-bit EOF recessive interval
.wrap
