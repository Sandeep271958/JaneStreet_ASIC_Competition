# Raspberry Pi Pico (RP2040) Host Wiring & Tiny Tapeout Bring-Up Guide

The Tiny Tapeout Demo Board incorporates an onboard **RP2040 microcontroller** wired directly to the ASIC's 24-pin digital harness (`ui_in`, `uo_out`, `uio`). You can also wire an external Raspberry Pi Pico directly to an FPGA or Tiny Tapeout carrier header using the mapping below.

---

## 1. Host SPI & Control Pin Mapping

| ASIC Signal | Tiny Tapeout Pin | RP2040 / Pico GPIO | Direction | Function |
| :--- | :---: | :---: | :---: | :--- |
| `clk` | `clk` | Carrier PLL (`48 MHz` / `40 MHz`) | RP2040 -> ASIC | System Clock |
| `rst_n` | `rst_n` | `GP20` (or Carrier Reset) | RP2040 -> ASIC | Active-Low Reset |
| `ui_in[0]` | `HOST_CS_N` | `GP17` (`SPI0 CSn`) | RP2040 -> ASIC | Host SPI Chip Select |
| `ui_in[1]` | `HOST_SCLK` | `GP18` (`SPI0 SCK`) | RP2040 -> ASIC | Host SPI Clock (up to 24 MHz) |
| `ui_in[2]` | `HOST_MOSI` | `GP19` (`SPI0 TX`) | RP2040 -> ASIC | Host SPI Data Out |
| `uo_out[0]` | `HOST_MISO` | `GP16` (`SPI0 RX`) | ASIC -> RP2040 | Host SPI Data In |
| `uo_out[1]` | `STATUS_IRQ` | `GP21` (Optional IRQ input) | ASIC -> RP2040 | Active-High Inter-Core IRQ Alert |

---

## 2. Protocol Target Pins (`24-Pin Harness`)

| Pin Index | ASIC Port | Signal Name | Protocol Use Case | Electrical Notes |
| :---: | :--- | :--- | :--- | :--- |
| `0` | `uio[0]` | `I2C_SDA` | I2C Data | Open-drain (`XBAR_CTRL[4]=1`), 4.7 kΩ external pull-up |
| `1` | `uio[1]` | `I2C_SCL` | I2C Clock | Open-drain (`XBAR_CTRL[4]=1`), 4.7 kΩ external pull-up |
| `2` | `uio[2]` | `USB_DP` | USB Low-Speed D+ | Differential NRZI (`DIFF_OUT=1`) |
| `3` | `uio[3]` | `USB_DM` | USB Low-Speed D- | 1.5 kΩ pull-up on D- for LS USB detection |
| `4` | `uio[4]` | `ETH_TXP` / `CAN_TX` | 10BASE-T TX+ / CAN TX | Manchester diff (`DIFF_OUT=1`) or CAN dominant-only (`XBAR_CTRL[5]=1`) |
| `5` | `uio[5]` | `ETH_TXN` / `CAN_RX` | 10BASE-T TX- / CAN RX | Complementary diff TX- or CAN bus monitor |
| `6` | `uio[6]` | `SWD_DIO` | ARM SWD Data | Bidirectional with single-cycle Dynamic OE turnaround |
| `7` | `uio[7]` | `GPIO_GENERIC` | Auxiliary Bidir | General-purpose / probe trigger |
| `10` | `uo_out[2]` | `UART_TX` | UART TX | 3.3V CMOS output (`115200` baud default target) |
| `11` | `uo_out[3]` | `SPI_MOSI` | SPI Master MOSI | Push-pull output |
| `12..15` | `uo_out[4:7]` | `AUX_OUT[0:3]` | `SCLK`, `CS_N`, `SWCLK`, etc. | Configurable Side-Set / Core 1 outputs |
| `19..23` | `ui_in[3:7]` | `TRIGGER_IN`, `EXT_IN[0:3]` | `UART_RX`, `SPI_MISO`, trigger | 3.3V digital inputs |

---

## 3. Zero-Wire Autonomous Silicon Bring-Up

Upon receiving fabricated silicon on the Tiny Tapeout Demo Board:
1. Open the Tiny Tapeout Commander WebSerial terminal (or flash `pico_host.c`).
2. Run `asic.run_self_test()` (sets `XBAR_CTRL = 0x09` for `LOOPBACK_01 | BYPASS_PADS`).
3. Core 0 transmits `0xA55A` into Core 1 internally via the crossbar with IRQ synchronization — verifying both 32×18 instruction stores, shift registers, FIFOs, and pad crossbar without a single external jumper wire.
