; ==============================================================================
; UART 8N1 Receiver with 1.5-Bit Start Center-Sampling (uart_rx.pasm)
;
; Timing: 8 core ticks per bit cell (matches uart_tx.pasm baud clock).
; Framing Error Guard: Verifies Stop bit == 1 via JMP PIN before pushing byte.
;
; Pin Config:
;   IN_BASE = RX pin (e.g. UART_TX=10 in loopback or EXT_IN0=20)
;   JMP_PIN = same RX pin, IN_SHIFTDIR = 1 (LSB-first)
; ==============================================================================
.program uart_rx
.origin 0

    WAIT  1 PIN 0               ; Ensure bus is idle-high before arming

.wrap_target
start:
    WAIT  0 PIN 0       [7]     ; Detect Start bit falling edge (ticks 0..7 = 8 ticks)
    SET   X, 7          [3]     ; Advance +4 ticks to exact center of D0 (tick 12)

bit_loop:
    IN    PINS, 1       [6]     ; Sample bit center, hold 7 ticks
    JMP   X--, bit_loop         ; Tick 8; loop 8 times for D0..D7

    JMP   PIN, frame_ok         ; Check Stop bit center == 1 (framing error guard)
    WAIT  1 PIN 0               ; Framing error: wait for line high and discard
    JMP   start

frame_ok:
    IN    NULL, 8               ; Right-align 8-bit byte from ISR[15:8] to ISR[7:0]
    PUSH  NOBLOCK               ; Push received byte to RX FIFO (no-block keeps phase)
.wrap
