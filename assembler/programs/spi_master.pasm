; ==============================================================================
; SPI Mode 0 Master (CPOL=0, CPHA=0) (spi_master.pasm)
;
; Side-Set [23:21]: Bit 23 = SCLK (Pin A), Bit 22 = CS_N (Pin B), Bit 21 = OE (1)
; Timing at DIV_INT=1 (60.0 MHz): 4 cycles/bit -> 15.0 Mbps SCLK (use DIV_INT>=2 / 7.5 Mbps on external TT Pmod given ~10 ns pad+mux RT)
;
; Pin Config:
;   OUT_BASE = SPI_MOSI (11), IN_BASE = EXT_IN0 (20), SS_PIN_A = AUX_OUT0 (12=SCLK)
;   SS_PIN_B = AUX_OUT1 (13=CS_N), OUT_SHIFTDIR = 0 (MSB-first), IN_SHIFTDIR = 0
;   Host pushes (byte << 8) into TX FIFO for 8-bit MSB-first transfer.
; ==============================================================================
.program spi_master
.origin 0

.wrap_target
idle:
    PULL  BLOCK         SIDE 0b011      ; SCLK=0, CS_N=1 (idle), pull 16b word into OSR
    SET   X, 7          SIDE 0b001      ; SCLK=0, CS_N=0 (assert chip select)

bit_loop:
    OUT   PINS, 1       SIDE 0b001  [1] ; Shift MOSI MSB with SCLK=0 (2 cycles)
    IN    PINS, 1       SIDE 0b101      ; Raise SCLK=1, sample MISO on rising edge (1 cycle)
    JMP   X--, bit_loop SIDE 0b101      ; Hold SCLK=1 for 2nd cycle (50% duty), loop 8x

    PUSH  BLOCK         SIDE 0b011      ; Deassert CS_N=1, push 8-bit RX byte to RX FIFO
.wrap
