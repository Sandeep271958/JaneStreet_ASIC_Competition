; ==============================================================================
; I2C Open-Drain Target with Address Receive & Dynamic OE ACK (i2c_target.pasm)
;
; Side-Set [23:21]: Bit 23 = unused, Bit 22 = unused, Bit 21 = SDA OE (Dynamic OE)
; Pin Config:
;   IN_BASE = 0 (PIN 0=I2C_SDA, PIN 1=I2C_SCL), OUT_BASE = 0, SET_BASE = 0
;   SS_OE_PIN = 0 (I2C_SDA), SIDESET_OE_EN = 1, IN_SHIFTDIR = 0 (MSB-first)
;   XBAR_OD_MASK = 0x03 (uio[1:0] open-drain)
; ==============================================================================
.program i2c_target
.origin 0

    SET   PINS, 1       SIDE 0b000      ; Release SDA High-Z

.wrap_target
wait_start:
    WAIT  1 PIN 1       SIDE 0b000      ; Ensure SCL is high
    WAIT  0 PIN 0       SIDE 0b000      ; Detect SDA falling edge while SCL=1 (START)
    WAIT  0 PIN 1       SIDE 0b000      ; Wait for SCL to fall before bit 7
    SET   X, 7          SIDE 0b000      ; 8-bit address/data frame

rx_loop:
    WAIT  1 PIN 1       SIDE 0b000      ; Wait for SCL rising edge
    IN    PINS, 1       SIDE 0b000      ; Sample SDA bit
    WAIT  0 PIN 1       SIDE 0b000      ; Wait for SCL falling edge
    JMP   X--, rx_loop  SIDE 0b000      ; Loop 8 bits

    PUSH  NOBLOCK       SIDE 0b000      ; Push received byte to RX FIFO
    SET   PINS, 0       SIDE 0b001      ; 9th cycle: actively assert SDA=0 (ACK!)
    WAIT  1 PIN 1       SIDE 0b001      ; Hold ACK while SCL rises
    WAIT  0 PIN 1       SIDE 0b001      ; Wait for SCL falling edge at end of ACK
    SET   PINS, 1       SIDE 0b000      ; Release SDA High-Z (OE=0)
.wrap
