; ==============================================================================
; UART 8N1 Transmitter (uart_tx.pasm)
;
; Timing: 8 core execution ticks per bit cell (LSB first).
; Example at 60.0 MHz for 115200 baud:
;   DIV_INT = 65, DIV_FRAC = 27  ->  65.10546875 sys_clks/tick * 8 = 520.844 clks/bit
;   Actual baud = 115197.7 baud (-0.0020% error)
;
; Pin Config:
;   OUT_BASE = UART_TX (10), SET_BASE = UART_TX (10), OUT_SHIFTDIR = 1 (LSB-first)
; ==============================================================================
.program uart_tx
.origin 0

    SET   PINS, 1               ; Drive TX idle high (1)

.wrap_target
start:
    PULL  BLOCK                 ; Wait for byte in TX FIFO (holds TX=1; 1 tick of stop/idle)
    SET   PINS, 0       [6]     ; Start bit = 0 for 7 ticks
    SET   X, 7                  ; Bit loop counter = 7 (8th tick of start bit)

bit_loop:
    OUT   PINS, 1       [6]     ; Shift 1 LSB data bit to TX for 7 ticks
    JMP   X--, bit_loop         ; 8th tick of data bit; repeat 8 times

    SET   PINS, 1       [6]     ; Stop bit = 1 for 7 ticks (+1 tick at PULL = 8 ticks total)
.wrap
