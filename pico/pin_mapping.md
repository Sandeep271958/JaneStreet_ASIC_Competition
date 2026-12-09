# Raspberry Pi Pico / RP2350 Host Wiring & Tiny Tapeout Bring-Up Guide

The Tiny Tapeout Demo Board incorporates an onboard **RP2350 microcontroller** wired directly to the ASIC's 24-pin digital harness (`ui_in`, `uo_out`, `uio`). You can also wire an external RP2350/RP2040 carrier header using the mapping below.

---

## 1. Host SPI & Control Pin Mapping

| ASIC Signal | Tiny Tapeout Pin | RP2350 GPIO | Direction | Function |
| :--- | :---: | :---: | :---: | :--- |
| `clk` | `clk` | Carrier PLL (`60.0 MHz`, `120 MHz / 2`) | RP2350 -> ASIC | System Clock |
| `rst_n` | `rst_n` | `GP20` (or Carrier Reset) | RP2350 -> ASIC | Active-Low Reset |
| `ui_in[0]` | `HOST_CS_N` | `GP17` (`SPI0 CSn`) | RP2350 -> ASIC | Host SPI Chip Select |
| `ui_in[1]` | `HOST_SCLK` | `GP18` (`SPI0 SCK`) | RP2350 -> ASIC | Host SPI Clock (`<= 5.0 MHz`, `f_clk/12`) |
| `ui_in[2]` | `HOST_MOSI` | `GP19` (`SPI0 TX`) | RP2350 -> ASIC | Host SPI Data Out |
| `uo_out[0]` | `HOST_MISO` | `GP16` (`SPI0 RX`) | ASIC -> RP2350 | Host SPI Data In |
| `uo_out[1]` | `STATUS_IRQ` | `GP21` (Optional IRQ input) | ASIC -> RP2350 | Active-High Inter-Core IRQ Alert |

---

## 2. Protocol Target Pins (`24-Pin Harness`)

The silicon harness pins are protocol-neutral (`EXT_TRIG_IN`, `PROTO_IN[3:0]`, `PROTO_OUT[5:0]`, `PROTO_IO[7:0]`). Example bring-up harness assignments below show typical Pmod wiring:

| Pin Index | ASIC Port | Neutral Pin Name | Example Protocol Harness Use Case | Electrical Notes |
| :---: | :--- | :--- | :--- | :--- |
| `0` | `uio[0]` | `PROTO_IO[0]` | I2C Data (`SDA`) | Open-drain (`XBAR_CTRL[4]=1`), 4.7 kΩ external pull-up |
| `1` | `uio[1]` | `PROTO_IO[1]` | I2C Clock (`SCL`) | Open-drain (`XBAR_CTRL[4]=1`), 4.7 kΩ external pull-up |
| `2` | `uio[2]` | `PROTO_IO[2]` | USB LS/FS `D+` | Differential NRZI (`DIFF_OUT=1`) |
| `3` | `uio[3]` | `PROTO_IO[3]` | USB LS/FS `D-` | 1.5 kΩ pull-up on `D-` for LS USB detection |
| `4` | `uio[4]` | `PROTO_IO[4]` | 10BASE-T `TX+` / CAN TX | Manchester diff (`DIFF_OUT=1`) or CAN dominant-only (`XBAR_CTRL[5]=1`) |
| `5` | `uio[5]` | `PROTO_IO[5]` | 10BASE-T `TX-` / CAN RX | Complementary diff `TX-` or CAN bus transceiver |
| `6` | `uio[6]` | `PROTO_IO[6]` | ARM SWD `SWDIO` | Bidirectional with single-cycle Dynamic OE turnaround |
| `7` | `uio[7]` | `PROTO_IO[7]` | Auxiliary Bidir | General-purpose / probe trigger |
| `10` | `uo_out[2]` | `PROTO_OUT[0]` | UART TX | 3.3V CMOS output (`115200` baud: `DIV=65 + 27/256` @ 60 MHz) |
| `11` | `uo_out[3]` | `PROTO_OUT[1]` | SPI Master MOSI | Push-pull output |
| `12..15` | `uo_out[4:7]` | `PROTO_OUT[2:5]` | `SCLK`, `CS_N`, `SWCLK`, etc. | Configurable Side-Set / Core 1 outputs |
| `19..23` | `ui_in[3:7]` | `EXT_TRIG_IN`, `PROTO_IN[0:3]` | `UART_RX`, `SPI_MISO`, trigger | 3.3V digital inputs |

---

## 3. Zero-Wire Autonomous Silicon Bring-Up

Upon receiving fabricated silicon on the Tiny Tapeout Demo Board:
1. Open the Tiny Tapeout Commander WebSerial terminal (or flash `pico_host.c`).
2. Run `asic.run_self_test()` (sets `XBAR_CTRL = 0x09` for `LOOPBACK_01 | BYPASS_PADS`).
3. Core 0 transmits `0xA55A` into Core 1 internally via the crossbar with IRQ synchronization — verifying both 32×18 instruction stores, shift registers, FIFOs, and pad crossbar without a single external jumper wire.
