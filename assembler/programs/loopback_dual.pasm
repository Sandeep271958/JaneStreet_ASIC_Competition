; ==============================================================================
; Dual-Core Self-Test Loopback Program (loopback_dual.pasm)
;
; Demonstrates autonomous zero-wire verification via Crossbar LOOPBACK_01 + IRQ.
; Part A (Core 0 TX): Waits for Core 1 readiness via IRQ 0, then shifts 16-bit
;   word from TX FIFO at 4 cycles/bit on UART_TX (pin 10).
; ==============================================================================
.program loopback_dual
.origin 0

    SET   PINS, 1               ; Idle high
.wrap_target
    PULL  BLOCK                 ; Pull 16-bit self-test pattern
    IRQ   WAIT 0                ; Signal Core 1 RX armed and wait for clear
    SET   X, 15
tx_loop:
    OUT   PINS, 1       [2]     ; Drive bit for 3 cycles
    JMP   X--, tx_loop          ; +1 cycle = 4 cycles/bit
    SET   PINS, 1       [3]     ; Return idle
.wrap
