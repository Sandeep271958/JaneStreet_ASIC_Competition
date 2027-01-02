; ==============================================================================
; SPI Mode 0 Slave (CPOL=0, CPHA=0) (spi_slave.pasm)
;
; @timing role=sync_slave max_rate_hz=5600000
;
; External-pad reactive turnaround at 60.0 MHz is ~93.3 ns (~5.6 sys_clk cycles),
; capping external synchronous SPI slave operation at <= 5.6 MHz (e.g., 5.0 MHz
; = 12 sys_clks/bit -> 6 clks/half-bit).
;
; Pin Config:
;   IN_BASE = 11 (PIN 0=MOSI[11], PIN 1=SCLK[12], PIN 2=CS_N[13])
;   OUT_BASE = 14 (AUX_OUT2=MISO), OUT_SHIFTDIR = 0 (MSB-first), IN_SHIFTDIR = 0
;   Note: Run spi_master at DIV_INT >= 2 so 5-cycle slave loop tracks every SCLK edge.
; ==============================================================================
.program spi_slave
.origin 0

.wrap_target
wait_cs:
    PULL  NOBLOCK               ; Load response word into OSR (or X if FIFO empty)
    WAIT  0 PIN 2               ; Wait for CS_N active low
    SET   X, 7                  ; 8-bit transfer

bit_loop:
    OUT   PINS, 1               ; Drive next MISO MSB while SCLK=0
    WAIT  1 PIN 1               ; Wait for SCLK rising edge
    IN    PINS, 1               ; Sample MOSI on SCLK rising edge
    WAIT  0 PIN 1               ; Wait for SCLK falling edge
    JMP   X--, bit_loop         ; Repeat 8 times

    PUSH  NOBLOCK               ; Push received MOSI byte to RX FIFO
    WAIT  1 PIN 2               ; Wait for CS_N deasserted high
.wrap
