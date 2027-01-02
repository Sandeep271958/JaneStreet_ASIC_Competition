; ==============================================================================
; USB Low-Speed (1.5 Mbps) Differential NRZI Receiver (usb_ls_rx.pasm)
;
; Uses U-PLSE hardware RX pipeline (zero raw-GPIO sampling):
;   - 4-state NRZI RX Mealy LUT (`rx_fsm_en=1`, `half_bit_en=0`, `rx_init_st=1`)
;   - Hardware N=6 ones-only RX bit-destuffer (`SHIFT_CTRL[15]=1`, `stuff_n=6`)
;   - Hardware CRC-16 (`0x8005` reflected `0xA001`, `residue_sel=2` = `0xB001`)
;   - Generic `PLSE_PAT_MATCH` SE0 end-of-packet detector (`STATUS[4]`)
;
; Timing: 4 core ticks per USB bit (0 taken-branch refill bubbles at DIV_INT >= 3):
;   - Nominal 1.500 Mbps @ 60.0 MHz: DIV_INT=10, C*_PLSE_BIT_CLKS=40 (40 clks/bit)
;   - Fast loopback @ 60.0 MHz:      DIV_INT=3,  C*_PLSE_BIT_CLKS=12 (12 clks/bit)
;
; Register Config (Core 1):
;   PLSE_CFG       = tx_fsm_en=0, stuff_n=6, stuff_pol=0, rx_fsm_en=1, half_bit_en=0, rx_init_st=1
;   SHIFT_CTRL     = rx_destuff_en=1, in_shiftdir=1 (LSB-first), autopush=1, push_thresh=16
;   PLSE_FILT      = (2 << 4) | 0x08   (rx_pin_sel=2 -> uio[2]=D+, pat_en=1)
;   PLSE_PAT_MATCH = 0x000C            (match uio[3:2] == 2'b00 SE0)
;   PLSE_CRC_POLY  = 0x0000A001, PLSE_CRC_INIT = 0x0000FFFF
;   PLSE_CRC_CTRL  = dir=1, reflect=1, reset=1, en=0, residue_sel=2 (0xB001)
;   Note: Push PID via explicit PUSH NOBLOCK (right-aligned in low byte), then
;         autopush collects 16-bit payload + 16-bit FCS cleanly.
; ==============================================================================
.program usb_ls_rx
.origin 0

wait_sop:
    WAIT  0 PIN 0               ; Wait for bus idle J-state (D+ == 0)
    WAIT  1 PIN 0       [2]     ; Trigger on SYNC K-state edge (D+ == 1), finish bit 0
    NOP                 [25]    ; Skip SYNC bits 1..6 and enter SYNC bit 7 (K-state)
    SET   Y, 16                 ; STATUS[4] mask (0x0010) for PLSE_PAT_MATCH (SE0)
    SET   PLSE, 0b01000         ; Reset NRZI RX FSM (rx_init_st=1), destuffer & phase=0
    SET   X, 6                  ; 7 loop iterations (PID bits 0..6); PID bit 7 unrolled
    NOP                 [1]     ; Advance past rx_mid_pt for PID bit 0 center sample

pid_loop:
    IN    PINS, 1       [2]     ; Sample PID[0..6] via NRZI RX LUT (CRC off)
    JMP   X--, pid_loop

    IN    PINS, 1               ; Sample PID[7] (CRC off)
    IN    NULL, 8               ; Right-align 8-bit PID in ISR[7:0]; autopush=16 pushes PID & clears ISR
    NOP                         ; Keep exact 4-tick cadence to payload bit 0
    SET   PLSE, 0b00011         ; Reset & enable HW CRC-16 strictly after PID

.wrap_target
rx_loop:
    ALU   AND, X, STATUS, Y     ; Tick 0: test SE0 via PLSE_PAT_MATCH (STATUS[4])
    JMP   !X, sample_bit        ; Tick 1: continue while not SE0
    JMP   eop_done              ; SE0 detected -> close frame & check CRC-16
sample_bit:
    IN    PINS, 1       [1]     ; Ticks 2..3: NRZI -> N=6 destuff -> HW CRC-16 -> ISR
.wrap

eop_done:
    SET   PLSE, 0b00000         ; Frame-end crc_en 1->0 latches verdict vs 0xB001
    WAIT  0 PAT_MATCH           ; Wait for SE0 -> J-state release
    JMP   wait_sop
