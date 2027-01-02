# RP2350 Host Wiring & Tiny Tapeout Demo Board Bring-Up Guide

The Tiny Tapeout Demo Board incorporates an onboard **RP2350 microcontroller** wired directly to the ASIC's 24-pin digital harness (`ui_in`, `uo_out`, `uio`). You can also wire an external RP2350 carrier header using the mapping below.

> **Important Silicon Notes (Competition FAQ):**
> - **Clock:** Configure the RP2350 carrier clock to **60.0 MHz** (`120 MHz / 2` integer PLL).
> - **Tile Deselection Power-Down:** Tiny Tapeout powers down unselected slots completely (state is not retained). Whenever selecting this tile or deasserting `rst_n`, wait at least 2 system clocks (`rst_sync_pipe` sync release) and reload `512x32` SRAM instruction memories + configuration registers from the RP2350.
> - **Host SPI Speed Limit:** Both `CS_N`, `SCLK`, and `MOSI` pass through 2-FF CDC synchronizers (`pe_host_spi.sv`); run SPI Mode 0 at **<= 4.0 MHz recommended (`5.0 MHz` max, `f_clk / 12`)** with `>= 4` system clocks (`>= 67 ns`) of `CS_N` setup before the first `SCLK` edge.

---

## 1. Host SPI & Control Pin Mapping

| ASIC Signal | Tiny Tapeout Pin | RP2350 GPIO | Direction | Function |
| :--- | :---: | :---: | :---: | :--- |
| `clk` | `clk` | Carrier PLL (`60.0 MHz`, `120 MHz / 2`) | RP2350 -> ASIC | System Clock |
| `rst_n` | `rst_n` | `GP20` (or Carrier Reset) | RP2350 -> ASIC | Active-Low Async-Assert / Sync-Release Reset |
| `ui_in[0]` | `HOST_CS_N` | `GP17` (`SPI0 CSn`) | RP2350 -> ASIC | Host SPI Chip Select (`>= 67 ns` setup) |
| `ui_in[1]` | `HOST_SCLK` | `GP18` (`SPI0 SCK`) | RP2350 -> ASIC | Host SPI Clock (`<= 4.0 MHz` rec / `5.0 MHz` max, Mode 0) |
| `ui_in[2]` | `HOST_MOSI` | `GP19` (`SPI0 TX`) | RP2350 -> ASIC | Host SPI Data Out |
| `uo_out[0]` | `HOST_MISO` | `GP16` (`SPI0 RX`) | ASIC -> RP2350 | Host SPI Data In (single-flop turnaround) |
| `uo_out[1]` | `STATUS_IRQ` | `GP21` (Optional IRQ input) | ASIC -> RP2350 | Active-High Inter-Core / Breakpoint / Trace Alert |

---

## 2. Protocol Target Pins (`24-Pin Harness`)

The silicon harness pins are protocol-neutral (`EXT_TRIG_IN`, `PROTO_IN[3:0]`, `PROTO_OUT[5:0]`, `PROTO_IO[7:0]`). Open-drain signaling is generic across all 8 bidirectional pins via **`XBAR_OD_MASK[7:0]` (`0x04`)** (and dynamically for `[4:0]` via `SET XBAR_OD_LSB`). Example bring-up Pmod assignments below show common protocol setups:

| Pin Index | ASIC Port | Neutral Pin Name | Example Pmod Assignment | Electrical Notes |
| :---: | :--- | :--- | :--- | :--- |
| `0` | `uio[0]` | `PROTO_IO[0]` | I2C Data (`SDA`) | Open-drain (`XBAR_OD_MASK[0]=1`), external 4.7 kΩ pull-up |
| `1` | `uio[1]` | `PROTO_IO[1]` | I2C Clock (`SCL`) | Open-drain (`XBAR_OD_MASK[1]=1`), external 4.7 kΩ pull-up |
| `2` | `uio[2]` | `PROTO_IO[2]` | USB LS/FS `D+` | Differential NRZI (`DIFF_OUT=1`), external series resistor |
| `3` | `uio[3]` | `PROTO_IO[3]` | USB LS/FS `D-` | External 1.5 kΩ pull-up on `D-` (LS) or `D+` (FS) |
| `4` | `uio[4]` | `PROTO_IO[4]` | 10BASE-T `TX+` / CAN TX | Manchester diff (`DIFF_OUT=1`) or CAN dominant (`XBAR_OD_MASK[4]=1`) |
| `5` | `uio[5]` | `PROTO_IO[5]` | 10BASE-T `TX-` / CAN RX | Complementary diff `TX-` or external CAN transceiver |
| `6` | `uio[6]` | `PROTO_IO[6]` | ARM SWD `SWDIO` | Bidirectional with single-cycle Dynamic OE side-set |
| `7` | `uio[7]` | `PROTO_IO[7]` | Auxiliary Bidir | General-purpose / probe / 1-Wire (`XBAR_OD_MASK[7]=1`) |
| `10` | `uo_out[2]` | `PROTO_OUT[0]` | UART TX | 3.3V push-pull output (`115200` baud: `DIV=65 + 27/256` @ 60 MHz) |
| `11` | `uo_out[3]` | `PROTO_OUT[1]` | SPI Master MOSI | 3.3V push-pull output |
| `12..15` | `uo_out[4:7]` | `PROTO_OUT[2:5]` | `SCLK`, `CS_N`, `SWCLK`, AUX | Configurable Side-Set / Core 1 outputs |
| `19..23` | `ui_in[3:7]` | `EXT_TRIG_IN`, `PROTO_IN[0:3]` | `EXT_TRIG_IN`, `UART_RX`, `SPI_MISO` | 3.3V digital inputs |

---

## 3. Zero-Wire Autonomous Silicon Bring-Up (`v3.6`)

> **Demo Board `ttboard` SDK Note:** In MicroPython on the Tiny Tapeout Demo Board, `ProtocolEmulatorHost.from_ttboard()` configures `tt.clock_project_PWM(60_000_000)` and **software bit-bangs** Mode-0 SPI over `tt.ui_in[2:0]` / `tt.uo_out[0]` while exposing `tt.uio` — distinct from hardware `SPI0` at `4.0 MHz` default in standalone Pico 2 mode (`pico/pico_host.c` / `_MachineSpiTransport`).

Upon receiving fabricated silicon on the Tiny Tapeout Demo Board:
1. Open the Tiny Tapeout Commander WebSerial terminal (or flash [`pico_host.c`](pico_host.c)).
2. Run [`pico_harness.py`](pico_harness.py)'s `asic.run_self_test()` (loads 32-bit v3.1 odd-parity `loopback_dual` programs into `512x32` SRAMs at `DIV_INT=3` and sets `XBAR_CTRL = 0x09` for `LOOPBACK_01 | BYPASS_PADS`).
3. Core 0 transmits `0xA55A` into Core 1 internally via the crossbar with IRQ synchronization, checking `C0_DBG_STATUS[12]` / `C1_DBG_STATUS[12]` (`sram_parity_err == 0`) and exact `0xA55A` receipt without a single external jumper wire.
