; ==============================================================================
; ARM Serial Wire Debug (SWD) Host with Single-Cycle Turnaround (swd_host.pasm)
;
; Side-Set [23:21]: Bit 23 = SWCLK (Pin A), Bit 22 = unused, Bit 21 = SWDIO OE
; Timing: 4 cycles per SWCLK period (50% duty).
; Pin Config:
;   OUT_BASE = SWD_DIO(6), SET_BASE = SWD_DIO(6), IN_BASE = SWD_DIO(6)
;   SS_PIN_A = AUX_OUT0(12=SWCLK), SS_PIN_B = UNMAPPED(31), SS_OE_PIN = SWD_DIO(6)
;   SIDESET_EN = 1, SIDESET_OE_EN = 1, OUT_SHIFTDIR = 1, IN_SHIFTDIR = 1 (LSB-first)
; ==============================================================================
.program swd_host
.origin 0

.wrap_target
start:
    PULL  BLOCK         SIDE 0b000      ; Pull 8-bit SWD Request Header (in low byte)
    SET   X, 7          SIDE 0b001      ; Drive SWDIO OE=1, SWCLK=0

req_loop:
    OUT   PINS, 1       SIDE 0b001  [1] ; Drive request bit on SWDIO with SWCLK=0
    JMP   X--, req_loop SIDE 0b101  [1] ; Raise SWCLK=1 (target samples) and loop 8x

    ; Single-cycle Turnaround (Trn): release SWDIO (SS_OE=0) on exact SWCLK falling edge!
    NOP                 SIDE 0b000  [1] ; SWCLK=0, SWDIO High-Z (OE=0)
    NOP                 SIDE 0b100  [1] ; SWCLK=1, SWDIO High-Z (Trn period)

    ; Sample 3-bit Target ACK response (001 = OK)
    SET   X, 2          SIDE 0b000  [1] ; SWCLK=0, OE=0
ack_loop:
    IN    PINS, 1       SIDE 0b100  [1] ; Sample SWDIO on SWCLK=1
    JMP   X--, ack_loop SIDE 0b000  [1] ; Drop SWCLK=0, repeat 3x

    ; Push 3-bit ACK (right-aligned via IN NULL, 13)
    IN    NULL, 13      SIDE 0b000
    PUSH  NOBLOCK       SIDE 0b000

    ; Second Turnaround (Trn) before Host resumes bus ownership for Write Data
    NOP                 SIDE 0b100  [1] ; SWCLK=1, OE=0
    PULL  BLOCK         SIDE 0b001      ; Pull 16-bit write payload, re-assert OE=1
    SET   X, 15         SIDE 0b001

data_loop:
    OUT   PINS, 1       SIDE 0b001  [1]
    JMP   X--, data_loop SIDE 0b101 [1]

    NOP                 SIDE 0b000  [1] ; Release bus idle
.wrap
