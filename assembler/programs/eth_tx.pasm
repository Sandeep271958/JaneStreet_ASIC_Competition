; ==============================================================================
; 10BASE-T Ethernet Manchester Transmitter (eth_tx.pasm)
;
; Timing: 1 core tick per Ethernet bit:
;   At 60.0 MHz with DIV_INT=6 -> 6 sys_clks/bit (3 clks/half-bit) = 100 ns/bit = 10.000 Mbps!
;   U-PLSE automatically emits mid-bit IEEE 802.3 Manchester transition at cycle 3 (50 ns)
;   and complementary differential pair on PROTO_IO[4] (TX+) and PROTO_IO[5] (TX-).
;
; U-PLSE Config (v3.1/v3.5):
;   PLSE_CFG = diff_out=1, tx_fsm_en=1 (Manchester IEEE 4-state LUT via PLSE_FSM_PORT), stuff_n=0
;   OUT_BASE = 4 (PROTO_IO[4]), SET_BASE = 4, SET_COUNT = 2
;   SHIFT_CTRL: autopull=1, pull_thresh=16, out_shiftdir=1 (LSB-first per IEEE 802.3)
; ==============================================================================
.program eth_tx
.origin 0

    SET   PINS, 0               ; Differential TP_IDL (ETH_TXP=0, ETH_TXN=0)

.wrap_target
    OUT   PINS, 1               ; Stream 1 raw bit/tick; autopull stalls cleanly when FIFO empty
.wrap
