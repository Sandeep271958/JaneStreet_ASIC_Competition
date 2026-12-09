; ==============================================================================
; 10BASE-T Ethernet Manchester Transmitter (eth_tx.pasm)
;
; Timing: 1 core tick per Ethernet bit:
;   At 60.0 MHz with DIV_INT=6 -> 6 sys_clks/bit (3 clks/half-bit) = 100 ns/bit = 10.000 Mbps!
;   U-PLSE automatically emits mid-bit IEEE 802.3 Manchester transition at cycle 3 (50 ns)
;   and complementary differential pair on ETH_TXP (uio[4]) and ETH_TXN (uio[5]).
;
; U-PLSE Config:
;   PLSE_LINE = 0x83 (DIFF_OUT=1, STUFF_N=0, LINE_MODE=MANCHESTER_IEEE)
;   OUT_BASE = ETH_TXP(4), SET_BASE = ETH_TXP(4), SET_COUNT = 2
;   SHIFT_CTRL: autopull=1, pull_thresh=16, out_shiftdir=1 (LSB-first per IEEE 802.3)
; ==============================================================================
.program eth_tx
.origin 0

    SET   PINS, 0               ; Differential TP_IDL (ETH_TXP=0, ETH_TXN=0)

.wrap_target
    OUT   PINS, 1               ; Stream 1 raw bit/tick; autopull stalls cleanly when FIFO empty
.wrap
