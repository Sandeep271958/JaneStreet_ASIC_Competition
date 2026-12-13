; ==============================================================================
; I2C Open-Drain Controller (START + 8-bit Write + ACK Sample + STOP) (i2c_ctrl.pasm)
;
; Demonstrates Dynamic OE Side-Set (Bit 21 = SS_OE) + Clock Stretching (WAIT 1 PIN 1).
; Side-Set [23:21]: Bit 23 = SCL (open-drain), Bit 22 = unused, Bit 21 = SDA OE
;
; Pin Config:
;   OUT_BASE = I2C_SDA (0), SET_BASE = I2C_SDA (0), IN_BASE = I2C_SDA (0)
;   SS_PIN_A = I2C_SCL (1), SS_PIN_B = UNMAPPED (31), SS_OE_PIN = I2C_SDA (0)
;   OUT_SHIFTDIR = 0 (MSB-first), XBAR_OD_MASK = 0x03 (uio[1:0] open-drain)
;   Host pushes (byte << 8) into TX FIFO. RX FIFO receives 1-bit ACK (0=ACK, 1=NACK).
; ==============================================================================
.program i2c_ctrl
.origin 0

    SET   PINS, 1       SIDE 0b100      ; Bus idle: SCL=1 (High-Z), SDA=1 (High-Z)

.wrap_target
start:
    PULL  BLOCK         SIDE 0b100      ; Wait for byte to transmit
    SET   PINS, 0       SIDE 0b101  [3] ; START: Pull SDA low while SCL stays high
    SET   X, 7          SIDE 0b001  [3] ; Drop SCL=0, initialize 8-bit counter

bit_loop:
    OUT   PINS, 1       SIDE 0b001  [3] ; Drive SDA bit while SCL=0
    NOP                 SIDE 0b101  [1] ; Release SCL=1
    WAIT  1 PIN 1       SIDE 0b101      ; Clock-stretch guard: pause if slave holds SCL low
    NOP                 SIDE 0b101  [1] ; Hold SCL=1
    JMP   X--, bit_loop SIDE 0b001  [1] ; Drop SCL=0 and loop 8 bits

    ; 9th clock cycle: release SDA (SS_OE=0) in same cycle to listen for ACK/NACK
    NOP                 SIDE 0b000  [3] ; SCL=0, SDA High-Z (OE=0)
    NOP                 SIDE 0b100  [1] ; SCL=1, SDA High-Z
    WAIT  1 PIN 1       SIDE 0b100      ; Clock-stretch guard during ACK
    IN    PINS, 1       SIDE 0b100  [1] ; Sample SDA ACK bit (0=ACK, 1=NACK)
    PUSH  NOBLOCK       SIDE 0b000  [1] ; Drop SCL=0, push ACK to RX FIFO

    ; STOP condition: SDA low -> high while SCL is high
    SET   PINS, 0       SIDE 0b001  [3] ; SCL=0, SDA=0 (OE=1)
    NOP                 SIDE 0b101  [3] ; SCL=1, SDA=0
    SET   PINS, 1       SIDE 0b100  [3] ; STOP: Release SDA=1 while SCL=1
.wrap
