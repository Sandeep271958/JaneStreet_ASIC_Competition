; ==============================================================================
; I2C Open-Drain Target + Multi-Byte SMBus PEC HW CRC-8 (i2c_target.pasm)
;
; @timing role=open_drain target_rate_hz=400000
;
; Side-Set [23:21]: Bit 23 = unused, Bit 22 = unused, Bit 21 = SDA OE (Dynamic OE)
; Pin Config:
;   IN_BASE = 0 (PIN 0=I2C_SDA, PIN 1=I2C_SCL), OUT_BASE = 0, SET_BASE = 0
;   SS_OE_PIN = 0 (I2C_SDA), SIDESET_OE_EN = 1, IN_SHIFTDIR = 0 (MSB-first)
;   XBAR_OD_MASK = 0x03 (uio[1:0] open-drain)
;
; Mode Selection (100% backward-compatible with single-byte I2C tests):
;   - Empty TX FIFO:  PULL NOBLOCK loads X=0 -> receives 1 byte + drives ACK=0.
;   - TX FIFO = N-1:  Receives N bytes (e.g., N=4 for SMBus Addr+Cmd+Data+PEC),
;                     drives ACK=0 after every byte, and runs HW CRC-8 (0x07,
;                     init=0x00, reflect=0, residue_sel=0) across all N bytes!
; ==============================================================================
.program i2c_target
.origin 0

    SET   PINS, 1       SIDE 0b000      ; Release SDA High-Z

.wrap_target
wait_start:
    SET   X, 0          SIDE 0b000      ; Default 1-byte mode if TX FIFO is empty
    PULL  NOBLOCK       SIDE 0b000      ; Optional (N-1) byte count from host
    MOV   Y, OSR        SIDE 0b000      ; Y = remaining bytes after first byte
    WAIT  1 PIN 1       SIDE 0b000      ; Ensure SCL is high
    WAIT  0 PIN 0       SIDE 0b000      ; Detect SDA falling edge while SCL=1 (START)
    SET   PLSE, 0b00011 SIDE 0b000      ; Reset & enable HW CRC-8 (SMBus PEC)
    WAIT  0 PIN 1       SIDE 0b000      ; Wait for SCL to fall before bit 7

next_byte:
    SET   X, 7          SIDE 0b000      ; 8-bit address/data/PEC frame

rx_loop:
    WAIT  1 PIN 1       SIDE 0b000      ; Wait for SCL rising edge
    IN    PINS, 1       SIDE 0b000      ; Sample SDA bit (steps HW CRC-8)
    WAIT  0 PIN 1       SIDE 0b000      ; Wait for SCL falling edge
    JMP   X--, rx_loop  SIDE 0b000      ; Loop 8 bits

    PUSH  NOBLOCK       SIDE 0b000      ; Push received byte to RX FIFO
    SET   PINS, 0       SIDE 0b001      ; 9th cycle: actively assert SDA=0 (ACK!)
    WAIT  1 PIN 1       SIDE 0b001      ; Hold ACK while SCL rises
    WAIT  0 PIN 1       SIDE 0b001      ; Wait for SCL falling edge at end of ACK
    SET   PINS, 1       SIDE 0b000      ; Release SDA High-Z (OE=0)
    JMP   Y--, next_byte SIDE 0b000     ; Continue for multi-byte SMBus frames
    SET   PLSE, 0b00000 SIDE 0b000      ; Frame-end crc_en 1->0 latches PEC verdict!
    WAIT  1 PIN 1       SIDE 0b000      ; Wait for STOP SCL high
    WAIT  1 PIN 0       SIDE 0b000      ; Wait for STOP SDA rising edge (bus idle)
.wrap
