; ==============================================================================
; USB Low-Speed Differential Receiver (usb_ls_rx.pasm)
;
; Locks onto J->K SYNC edge, aligns to bit center, and captures 2-bit {D-, D+}
; differential symbols at 4 core ticks/bit (DIV_INT=10 @ 60.0 MHz = 40 clks/bit = 1.500 Mbps):
;   2'b10 = J-state, 2'b01 = K-state, 2'b00 = SE0 (EOP)
;
; Pin Config (v3.1/v3.5):
;   IN_BASE = 2 (PROTO_IO[2]=D+, PROTO_IO[3]=D-)
;   SHIFT_CTRL: rx_destuff_en=1, autopush=1, push_thresh=16, in_shiftdir=1 (LSB-first)
;   PLSE_FILT = 0x29 (rx_pin_sel=2, pat_en=1, deglitch_en=1), PLSE_PAT_MATCH = 0x000C (SE0 on uio[3:2]=00)
; ==============================================================================
.program usb_ls_rx
.origin 0

    WAIT  0 PIN 0               ; Wait for bus idle J-state (D+ == 0)
    WAIT  1 PIN 0       [1]     ; Trigger on SYNC K-state edge (D+ == 1), align to bit center

.wrap_target
    IN    PINS, 2       [3]     ; Sample {D-, D+} every 4 ticks; autopush every 8 symbols
.wrap
