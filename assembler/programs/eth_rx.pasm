; ==============================================================================
; 10BASE-T Ethernet Manchester Receiver + HW CRC-32 (eth_rx.pasm)
;
; @timing role=rx target_rate_hz=10000000 div_int=3 half_bit_en=1 bit_clks=6
;
; Timing: 2 core ticks/bit @ DIV_INT=3, C*_PLSE_BIT_CLKS=6 (60.0 MHz -> 10.000 Mbps)
;         0 taken-branch refill bubbles at DIV_INT >= 3.
;
; Protocol Setup:
;   TX FIFO Word 0: (8 * (MAC_body_len + 4) - 2)  ; MAC+FCS bit count minus 2
;   RX Pin:         IN_BASE=0 (uio[0]=ETH_RXP), SET_BASE=10 (uo_out[2]=phase beacon)
;   PLSE_CFG:       tx_fsm_en=0, rx_fsm_en=1 (manchester_ieee LUT), half_bit_en=1, rx_init_st=0
;   SHIFT_CTRL:     in_shiftdir=1 (LSB-first), autopush=1, push_thresh=16
;   PLSE_CRC_POLY:  0xEDB88320 (reflected 0x04C11DB7), PLSE_CRC_INIT: 0xFFFFFFFF
;   PLSE_CRC_CTRL:  dir=1 (RX), reflect=1, reset=1, en=0, residue_sel=4 (0xDEBB20E3)
;   WIRE_MEM_CFG:   STREAM_RX packing received halfwords into u_sram_trace
;
; HW CRC-32 stays strictly OFF across all 64 Preamble/SFD bits (0x55*7 + 0xD5)
; and enables immediately after SFD bit 63; frame-end latches crc_mismatch_q
; against IEEE 802.3 magic residue 0xDEBB20E3.
; ==============================================================================
.program eth_rx
.origin 0

    PULL  BLOCK                 ; Load (8*(MAC_body + 4) - 2) bit count
    MOV   Y, OSR
    SET   X, 30                 ; Preamble bits 0..30 (31 bits, CRC OFF)
    SET   PINS, 1               ; Phase beacon uo_out[2]=1 at exact div_cnt==0
    WAIT  1 EXT_TRIG            ; Lock to captured bit 0
    SET   PINS, 0               ; Drop beacon at exact T_wake (div_cnt==0)
    SET   PLSE, 0b01000         ; Reset RX FSM / rx_phase_cnt=0 / line_err=0
    NOP                         ; Let H1 (q1=1) and H2 (q3=4) capture bit 0

pre_a:
    IN    PINS, 1               ; Preamble bits 0..30 (CRC OFF)
    JMP   X--, pre_a

    IN    PINS, 1               ; Preamble bit 31 (CRC OFF)
    SET   X, 30                 ; Preamble/SFD bits 32..62 (31 bits, CRC OFF)

pre_b:
    IN    PINS, 1               ; Preamble/SFD bits 32..62 (CRC OFF)
    JMP   X--, pre_b

    IN    PINS, 1               ; SFD bit 63 (CRC OFF)
    SET   PLSE, 0b00011         ; Reset & enable HW CRC-32 strictly AFTER 0xD5 SFD

body_loop:
    IN    PINS, 1               ; MAC + FCS bits 0..8*(N+4)-2 (CRC ON)
    JMP   Y--, body_loop

    IN    PINS, 1               ; Final FCS bit (updates HW CRC-32)
    SET   PLSE, 0b00000         ; Frame-end crc_en 1->0 latches verdict vs 0xDEBB20E3

done:
    JMP   done
