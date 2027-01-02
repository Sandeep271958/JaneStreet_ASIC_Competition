; ==============================================================================
; IEEE 1149.1 JTAG Host Controller (jtag_host.pasm)
;
; Compatible with both standalone IDCODE verification and OpenOCD
; `adapter driver remote_bitbang` TCP bridge (`tools/bench/openocd_bridge.py`).
;
; Pin Config:
;   OUT_BASE = 4 (uio[4]=TCK, uio[5]=TMS, uio[6]=TDI)
;   SET_BASE = 4, PIN_WIDTH = 0x33 (out_count=3, set_count=3)
;   IN_BASE  = 20 (ui_in[4]=TDO)
;   SHIFT_CTRL = out_shiftdir=1 (LSB-first), in_shiftdir=1 (LSB-first)
;
; TX FIFO Word: {13'b0, TDI, TMS, TCK}
; RX FIFO Word: {TDO, 15'b0} (sampled after 2-FF input synchronizer settles)
; ==============================================================================
.program jtag_host
.origin 0

    SET   PINDIRS, 7            ; Drive uio[6:4] = {TDI, TMS, TCK} as outputs

.wrap_target
    PULL  BLOCK                 ; Wait for {TDI, TMS, TCK} command from host
    OUT   PINS, 3               ; Update {TDI, TMS, TCK} atomically
    NOP                 [2]     ; Wait for external TDO + 2-FF input sync
    IN    PINS, 1               ; Sample TDO into ISR[15]
    PUSH  NOBLOCK               ; Return TDO sample to Host SPI RX_FIFO
.wrap
