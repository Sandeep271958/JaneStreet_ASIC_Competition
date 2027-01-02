; ==============================================================================
; MIPI I3C SDR Controller — 12.0 MHz PP Write / 4.615 MHz Asym-tLOW Read
; (i3c_sdr_ctrl.pasm)
;
; @timing role=i3c_write target_rate_hz=12000000 div_int=1
;
; Strictly Controller Mode only @ 60.0 MHz (DIV_INT = 1, 0 branch bubbles):
;   - Open-drain 0x7E broadcast header + ACK via `SET XBAR_OD_LSB, 0x03`
;   - Dynamic push-pull switch via `SET XBAR_OD_LSB, 0x00`
;   - Unrolled 12.000 MHz PP SDR Write: 5 clks/bit (tLOW=50.0 ns, tHIGH=33.33 ns < 50 ns)
;   - Unrolled  4.615 MHz Asym-tLOW Read: 13 clks/bit (tLOW=183.3 ns >> 65.3 ns T-bit,
;                                                     tHIGH=33.33 ns < 50 ns)
;   - Hardware CRC-5 (poly=0x05, init=0x1F) tracked on SDR payload bytes
;
; Pin Config:
;   OUT_BASE = 0 (SDA), SET_BASE = 0 (SDA), IN_BASE = 0 (SDA)
;   SS_PIN_A = 1 (SCL), SS_PIN_B = 31 (unmapped), SS_OE_PIN = 0 (SDA)
;   SHIFT_CTRL = ss_en=1, out_shiftdir=0 (MSB), in_shiftdir=0 (MSB), push_th=16
;   WRAP_TARGET.ss_oe_en = 1
;   Side-Set [23:21]: {SCL, unused, SDA_OE}
;
; TX FIFO Setup:
;   Word 0: (0x7E << 8)        ; Open-drain broadcast addr + W (0x7E << 1 | 0 = 0xFC)
;   Word 1: (data_byte << 8) | (tbit_odd_parity << 7)  ; 9-bit SDR write word
; ==============================================================================
.program i3c_sdr_ctrl
.origin 0

    SET   XBAR_OD_LSB, 0x03 SIDE 0b100  ; Open-drain uio[1:0] (SCL=1, SDA=Hi-Z)
    SET   PINS, 1           SIDE 0b100  ; Idle high

.wrap_target
start:
    PULL  BLOCK             SIDE 0b100  ; Word 0: open-drain header byte (MSB [15:8])
    ; START condition: SDA low while SCL high (open-drain)
    SET   PINS, 0           SIDE 0b101 [3]
    SET   X, 7              SIDE 0b001 [3]

hdr_od_loop:
    OUT   PINS, 1           SIDE 0b001 [5]  ; Open-drain 0x7E header (~3.75 MHz)
    NOP                     SIDE 0b101 [5]
    JMP   X--, hdr_od_loop  SIDE 0b001 [2]

    ; 9th bit: ACK slot (release SDA open-drain, sample target ACK)
    NOP                     SIDE 0b000 [5]
    NOP                     SIDE 0b100 [3]
    IN    PINS, 1           SIDE 0b100 [1]
    PUSH  NOBLOCK           SIDE 0b000 [1]

    ; Switch live to Push-Pull for 12.000 MHz SDR Write (5 clks/bit, unrolled!)
    PULL  BLOCK             SIDE 0b001  ; Word 1: {data[7:0], T_bit, 7'b0}
    SET   XBAR_OD_LSB, 0x00 SIDE 0b001  ; Push-pull uio[1:0]!
    SET   PLSE, 0b00011     SIDE 0b001  ; Enable HW CRC-5 on SDR write payload

    ; --- Unrolled 8 SDR Write bits + T-bit @ 12.000 MHz (tLOW=3, tHIGH=2) ---
    OUT   PINS, 1           SIDE 0b001 [2]  ; bit 7: tLOW = 50.0 ns
    NOP                     SIDE 0b101 [1]  ; bit 7: tHIGH = 33.33 ns (< 50 ns)
    OUT   PINS, 1           SIDE 0b001 [2]  ; bit 6
    NOP                     SIDE 0b101 [1]
    OUT   PINS, 1           SIDE 0b001 [2]  ; bit 5
    NOP                     SIDE 0b101 [1]
    OUT   PINS, 1           SIDE 0b001 [2]  ; bit 4
    NOP                     SIDE 0b101 [1]
    OUT   PINS, 1           SIDE 0b001 [2]  ; bit 3
    NOP                     SIDE 0b101 [1]
    OUT   PINS, 1           SIDE 0b001 [2]  ; bit 2
    NOP                     SIDE 0b101 [1]
    OUT   PINS, 1           SIDE 0b001 [2]  ; bit 1
    NOP                     SIDE 0b101 [1]
    OUT   PINS, 1           SIDE 0b001 [2]  ; bit 0
    NOP                     SIDE 0b101 [1]
    SET   PLSE, 0b00000     SIDE 0b001      ; Freeze HW CRC-5 before T-bit
    OUT   PINS, 1           SIDE 0b001 [1]  ; T-bit (tLOW = 50.0 ns total)
    NOP                     SIDE 0b101 [1]  ; T-bit (tHIGH = 33.33 ns)

    ; --- Unrolled 8 SDR Read bits + T-bit @ 4.615 MHz (tLOW=11, tHIGH=2) ---
    ; tLOW = 183.3 ns >> 65.3 ns T-bit pad+2FF turnaround budget!
    NOP                     SIDE 0b000 [9]  ; rd bit 7: release SDA, wait >65.3 ns
    IN    PINS, 1           SIDE 0b000      ; sample rd bit 7 (end of tLOW=183.3 ns)
    NOP                     SIDE 0b100 [1]  ; tHIGH = 33.33 ns
    NOP                     SIDE 0b000 [9]  ; rd bit 6
    IN    PINS, 1           SIDE 0b000
    NOP                     SIDE 0b100 [1]
    NOP                     SIDE 0b000 [9]  ; rd bit 5
    IN    PINS, 1           SIDE 0b000
    NOP                     SIDE 0b100 [1]
    NOP                     SIDE 0b000 [9]  ; rd bit 4
    IN    PINS, 1           SIDE 0b000
    NOP                     SIDE 0b100 [1]
    NOP                     SIDE 0b000 [9]  ; rd bit 3
    IN    PINS, 1           SIDE 0b000
    NOP                     SIDE 0b100 [1]
    NOP                     SIDE 0b000 [9]  ; rd bit 2
    IN    PINS, 1           SIDE 0b000
    NOP                     SIDE 0b100 [1]
    NOP                     SIDE 0b000 [9]  ; rd bit 1
    IN    PINS, 1           SIDE 0b000
    NOP                     SIDE 0b100 [1]
    NOP                     SIDE 0b000 [9]  ; rd bit 0
    IN    PINS, 1           SIDE 0b000
    NOP                     SIDE 0b100 [1]
    NOP                     SIDE 0b000 [9]  ; rd T-bit (end-of-data / parity)
    IN    PINS, 1           SIDE 0b000
    NOP                     SIDE 0b100 [1]
    PUSH  NOBLOCK           SIDE 0b000      ; Push 9-bit {rd_data[7:0], T_bit}

    ; Restore Open-Drain mode and emit I3C STOP
    SET   XBAR_OD_LSB, 0x03 SIDE 0b001 [2]
    SET   PINS, 0           SIDE 0b001 [2]
    NOP                     SIDE 0b101 [3]
    SET   PINS, 1           SIDE 0b100 [3]
.wrap
