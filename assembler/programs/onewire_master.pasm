; ==============================================================================
; 1-Wire Standard-Speed Bidirectional Master + Maxim CRC-8 (onewire_master.pasm)
;
; @timing role=open_drain target_rate_hz=15625 div_int=120
;
; Timing: DIV_INT = 120 @ 60.0 MHz -> EXACT 2.000 us per core tick!
;   - Reset LOW:       500 us (250 ticks)
;   - Presence sample:  70 us after release (target pulls LOW 30..150 us)
;   - Write-0 slot:     62 us LOW + 10 us HIGH (72 us slot)
;   - Write-1 slot:      6 us LOW + 66 us HIGH (72 us slot)
;   - Read slot:         4 us LOW -> Hi-Z -> sample at 14 us -> 72 us slot
;
; Pin / CRC Config:
;   OUT_BASE = 0, SET_BASE = 0, IN_BASE = 0, XBAR_OD_MASK = 0x01 (uio[0] open-drain)
;   SHIFT_CTRL    = out_shiftdir=1 (LSB-first), in_shiftdir=1 (LSB-first), autopull=1, autopush=1
;   PLSE_CRC_POLY = 0x0000008C (reflected Maxim 0x31), PLSE_CRC_INIT = 0x00000000
;   PLSE_CRC_CTRL = dir=1 (RX), reflect=1, reset=1, en=0, residue_sel=0 (0x00000000)
;
; TX FIFO Setup:
;   Word 0: tx_bit_count - 1   (e.g., 7 for 1 command byte, 71 for Match ROM + 64b ROM)
;   Words 1..: TX payload words (LSB-first)
;   RX phase reads 16 bits (1 data byte + 1 Maxim CRC-8 byte) checked by HW CRC-8.
; ==============================================================================
.program onewire_master
.origin 0

    SET   PINS, 1               ; Idle high (Hi-Z under XBAR_OD_MASK=0x01)
    SET   PINDIRS, 1            ; Enable open-drain driver (drives low when out=0)

.wrap_target
start:
    PULL  BLOCK                 ; Word 0: tx_bit_count - 1
    MOV   Y, OSR
    PULL  BLOCK                 ; Word 1: TX command/payload word (LSB-first)
    SET   PINS, 1       [9]     ; 20 us idle high before reset

    ; --- Reset Pulse (500 us LOW) ---
    SET   PINS, 0
    SET   X, 24
rst_lo:
    NOP                 [8]
    JMP   X--, rst_lo

    ; --- Release HIGH & Sample Presence Pulse at +70 us ---
    SET   PINS, 1       [31]    ; +64 us HIGH
    NOP                 [2]     ; +6 us = +70 us
    IN    PINS, 1               ; Sample Presence (0 = slave present, 1 = absent)
    PUSH  NOBLOCK               ; Push presence bit (in ISR[15]) to RX FIFO
    SET   X, 20
rst_hi:
    NOP                 [8]
    JMP   X--, rst_hi           ; Complete ~480 us recovery high

    ; --- TX Command/ROM Write Slots (Y+1 bits, LSB-first) ---
tx_slot:
    OUT   X, 1
    JMP   !X, write_zero
    SET   PINS, 0       [2]     ; Write-1: 6 us LOW
    SET   PINS, 1       [31]    ; 64 us HIGH
    JMP   Y--, tx_slot  [1]     ; +2 us = 66 us HIGH
    JMP   rx_init
write_zero:
    SET   PINS, 0       [30]    ; Write-0: 62 us LOW
    SET   PINS, 1       [3]     ; 8 us HIGH
    JMP   Y--, tx_slot  [1]     ; +2 us = 10 us HIGH

    ; --- RX Read Time Slots + Hardware Maxim CRC-8 Check ---
rx_init:
    SET   Y, 15                 ; Default 16 RX bits (1 data byte + 1 Maxim CRC-8)
    SET   PLSE, 0b00011         ; Reset & enable HW Maxim CRC-8 (RX mode)

rx_slot:
    SET   PINS, 0       [1]     ; 4 us LOW read initiation pulse
    SET   PINS, 1       [4]     ; Release Hi-Z, wait 10 us (+14 us from falling edge)
    IN    PINS, 1               ; Sample slave bit (steps HW Maxim CRC-8 -> autopush=16)
    NOP                 [27]    ; Wait remaining 56 us of 72 us slot
    JMP   Y--, rx_slot

    SET   PLSE, 0b00000         ; Frame-end crc_en 1->0 latches Maxim CRC-8 verdict vs 0x0
    SET   PINS, 1       [15]
.wrap
