# Microarchitecture & ISA Specification v2.0

## 1. System Overview

The **Protocol Emulator ASIC** is a dual-core, wire-optimized programmable I/O processor with an integrated **Universal Physical-Layer Shaper Engine (U-PLSE)** — a fully programmable, runtime-reconfigurable hardware block that handles line coding (NRZI, Manchester, Differential Manchester, RZ), bit-stuffing (configurable run-length N), and CRC generation/checking for *any* wire protocol, not just USB or Ethernet.

**Process:** IHP 130nm CMOS5L (`sg13g2`)  
**Canvas:** 8×4 tiles (32 tiles, ~32k gates, ~0.96 mm²) — confirmed final  
**Target Shuttle:** March 2027 Tiny Tapeout CMOS5L

### 1.1 Why This Architecture Wins

The official FAQ states:
> *"Flexibility is the main thing: can the chip be reprogrammed to support protocols it wasn't designed for?"*

Our design answers this with two layers of programmability:
1. **Micro-Engine Layer:** A compact 18-bit ISA executes cycle-accurate pin manipulation via microcode.
2. **U-PLSE Layer:** Runtime-configurable hardware performs line coding, bit-stuffing, and CRC with zero software overhead.

No competing design combines both layers. PIO clones fail on line coding (no hardware support). Fixed-function accelerator designs fail on flexibility (hardcoded for one protocol). Our U-PLSE handles USB, CAN, HDLC, Ethernet, Token Ring, and future protocols with a single configurable block.

---

## 2. High-Level Block Diagram

```
+---------------------------------------------------------------------------------------------------+
|                           DUAL-CORE PROTOCOL EMULATOR ASIC (8x4 Tiles)                           |
+---------------------------------------------------------------------------------------------------+
|                                                                                                   |
|  +---------------------------------------------------------------------------------------------+  |
|  | HOST SPI SLAVE & CONTROL REGISTER FILE                                                      |  |
|  | Access: ui_in[0]=CS_N, ui_in[1]=SCLK, ui_in[2]=MOSI, uo_out[0]=MISO                        |  |
|  | Functions: Load program memory, write U-PLSE config, read status, fill/drain FIFOs           |  |
|  +---------------------------------------------------------------------------------------------+  |
|                           |                                               |                       |
|                           v                                               v                       |
|  +---------------------------------------------+ +---------------------------------------------+  |
|  | CORE 0: PROTOCOL MICRO-ENGINE               | | CORE 1: PROTOCOL MICRO-ENGINE               |  |
|  |                                             | |                                             |  |
|  | Program Store: 32 x 18-bit DFF Register File| | Program Store: 32 x 18-bit DFF Register File|  |
|  | Instruction Decoder: 18-bit (3-bit Opcode)  | | Instruction Decoder: 18-bit (3-bit Opcode)  |  |
|  | Datapath: 16-bit OSR & ISR (Autopull/push)  | | Datapath: 16-bit OSR & ISR (Autopull/push)  |  |
|  | Scratch Registers: X (16-bit), Y (16-bit)   | | Scratch Registers: X (16-bit), Y (16-bit)   |  |
|  | Inline Delay Counter: 4-bit (0-15 cycles)   | | Inline Delay Counter: 4-bit (0-15 cycles)   |  |
|  | Side-Set: 2 Pins + 1 Dynamic OE Control     | | Side-Set: 2 Pins + 1 Dynamic OE Control     |  |
|  | FIFOs: 4-word TX, 4-word RX (16-bit each)   | | FIFOs: 4-word TX, 4-word RX (16-bit each)   |  |
|  +---------------------------------------------+ +---------------------------------------------+  |
|                           |                                               |                       |
|                           v                                               v                       |
|  +---------------------------------------------+ +---------------------------------------------+  |
|  | U-PLSE 0 (Universal Phys-Layer Shaper)      | | U-PLSE 1 (Universal Phys-Layer Shaper)      |  |
|  |                                             | |                                             |  |
|  | A. Multi-Mode Line Encoder/Decoder          | | A. Multi-Mode Line Encoder/Decoder          |  |
|  |    Modes: Direct/NRZI/Manchester/DiffManch  | |    Modes: Direct/NRZI/Manchester/DiffManch  |  |
|  |           Return-to-Zero (RZ)               | |           Return-to-Zero (RZ)               |  |
|  |                                             | |                                             |  |
|  | B. Programmable Bit-Stuffer / Destuffer     | | B. Programmable Bit-Stuffer / Destuffer     |  |
|  |    Run-length N: 1-7 (6=USB, 5=CAN/HDLC)   | |    Run-length N: 1-7 (6=USB, 5=CAN/HDLC)   |  |
|  |    Polarity: Ones-only / Identical-bits     | |    Polarity: Ones-only / Identical-bits     |  |
|  |    Auto-Hold: Stalls core during stuff cycle | |    Auto-Hold: Stalls core during stuff cycle |  |
|  |                                             | |                                             |  |
|  | C. 16-bit CRC/LFSR Engine                   | | C. 16-bit CRC/LFSR Engine                   |  |
|  |    Polynomial: Programmable 16-bit           | |    Polynomial: Programmable 16-bit           |  |
|  |    Init Value: Programmable 16-bit           | |    Init Value: Programmable 16-bit           |  |
|  |    Covers: CRC-5, CRC-15, CRC-16, custom    | |    Covers: CRC-5, CRC-15, CRC-16, custom    |  |
|  |                                             | |                                             |  |
|  | D. Input Deglitch Filter (2-stage majority)  | | D. Input Deglitch Filter (2-stage majority)  |  |
|  +---------------------------------------------+ +---------------------------------------------+  |
|                           \                                               /                       |
|                            v                                             v                        |
|  +---------------------------------------------------------------------------------------------+  |
|  | REGISTERED 24-PIN CROSSBAR & TRI-STATE DRIVERS                                              |  |
|  | ui_in[7:0] (8 inputs) | uo_out[7:0] (8 outputs) | uio[7:0] (8 bidir, ind. OE per bit)       |  |
|  +---------------------------------------------------------------------------------------------+  |
+---------------------------------------------------------------------------------------------------+
```

---

## 3. The 18-Bit Instruction Set Architecture (ISA)

### 3.1 Instruction Word Format

Every instruction is an **18-bit word** that executes in exactly **1 clock cycle** plus an optional inline delay (0–15 additional cycles):

```
Bit:  17  16  15 | 14  13  12  11 | 10   9   8 | 7   6   5   4   3   2   1   0
      ─────────── ─────────────── ──────────── ───────────────────────────────
      SIDE-SET    |   DELAY       |  OPCODE    |           OPERAND
       [17:15]    |   [14:11]     |  [10:8]    |            [7:0]
       3 bits     |   4 bits      |  3 bits    |           8 bits
```

### 3.2 Side-Set Field [17:15] — 3 Bits (Executes Concurrently With Every Instruction)

| Bit | Function | Description |
| :---: | :--- | :--- |
| 17 | `SS_PIN_A` | Drive configured Side-Set Pin A to this value |
| 16 | `SS_PIN_B` | Drive configured Side-Set Pin B to this value |
| 15 | `SS_OE` | Dynamic Output Enable: `1` = actively drive pad, `0` = release to high-impedance |

**Novel Feature — Dynamic OE Side-Set:**  
In protocols requiring open-drain or half-duplex bidirectional signaling (I2C SDA, 1-Wire DQ, SWD SWDIO), the output enable bit toggles between actively driving low and releasing to external pull-up **in the same cycle as data/clock manipulation**, without consuming a separate instruction.

Example — I2C SDA release + SCL clock edge in a single instruction:
```
; Side-Set Pin A = SCL, Side-Set Pin B = SDA, OE controls SDA tristate
; SS[17:15] = 1_X_0 → SCL=High, SDA released (high-Z), OE=0
OUT PINS, 1  [1]  side 0b100   ; shift 1 bit to SDA, release SDA to float, SCL=1
```

### 3.3 Delay Field [14:11] — 4 Bits

Encodes 0 to 15 additional clock cycles of delay **after** the instruction completes execution. Total instruction time = `1 + DELAY` cycles.

### 3.4 Opcode Table

| Opcode [10:8] | Mnemonic | Operand Format [7:0] | Description |
| :---: | :---: | :--- | :--- |
| `000` | **JMP** | `[7:5]=cond, [4:0]=addr` | Conditional branch to `addr` (0–31) |
| `001` | **WAIT** | `[7]=pol, [6:5]=src, [4:0]=idx` | Stall until pin/flag equals polarity |
| `010` | **IN** | `[7:5]=src, [4:0]=count` | Shift `count` bits into ISR from source |
| `011` | **OUT** | `[7:5]=dst, [4:0]=count` | Shift `count` bits from OSR to destination |
| `100` | **PUSH/PULL** | `[7]=dir, [6]=cond, [5]=blk` | Transfer ISR→RX FIFO or TX FIFO→OSR |
| `101` | **MOV** | `[7:5]=dst, [4:3]=op, [2:0]=src` | Move with optional invert/bit-reverse |
| `110` | **SET** | `[7:5]=dst, [4:0]=data` | Load immediate (0–31) to destination |
| `111` | **IRQ** | `[7]=wait, [6]=clr, [4:0]=idx` | Set/clear/wait inter-engine sync flags |

### 3.5 Detailed Instruction Encoding

#### `JMP` — Conditional Branch (Opcode `000`)
| Condition [7:5] | Mnemonic | Semantics |
| :---: | :--- | :--- |
| `000` | (always) | Unconditional jump |
| `001` | `!X` | Jump if X == 0 |
| `010` | `X--` | Jump if X != 0, then post-decrement X |
| `011` | `!Y` | Jump if Y == 0 |
| `100` | `Y--` | Jump if Y != 0, then post-decrement Y |
| `101` | `X!=Y` | Jump if X != Y |
| `110` | `PIN` | Jump if input pin (configured) is high |
| `111` | `!OSRE` | Jump if OSR is not empty (shift count != 0) |

#### `WAIT` — Stall Until Condition (Opcode `001`)
- `[7]` = Polarity: `0` = wait for low, `1` = wait for high
- `[6:5]` = Source: `00` = GPIO pin, `01` = designated input pin, `10` = IRQ flag
- `[4:0]` = Pin/flag index (0–31)

#### `IN` — Shift Into ISR (Opcode `010`)
Sources `[7:5]`: `000`=PINS, `001`=X, `010`=Y, `011`=NULL(zeros), `100`=ISR, `101`=OSR, `110`=STATUS, `111`=CRC  
Count `[4:0]`: 1–32 bits (value `0` encodes 32)  
Autopush triggers when ISR shift count reaches configured threshold.

#### `OUT` — Shift From OSR (Opcode `011`)
Destinations `[7:5]`: `000`=PINS, `001`=X, `010`=Y, `011`=NULL, `100`=PINDIRS, `101`=PC, `110`=ISR, `111`=EXEC  
Count `[4:0]`: 1–32 bits (value `0` encodes 32)  
Autopull refills OSR from TX FIFO when shift count reaches configured threshold.

#### `PUSH` / `PULL` (Opcode `100`)
- `[7]` = Direction: `0` = PUSH (ISR → RX FIFO), `1` = PULL (TX FIFO → OSR)
- `[6]` = Conditional: `0` = always, `1` = only if full (PUSH) / only if empty (PULL)
- `[5]` = Blocking: `0` = block until FIFO ready, `1` = no-block (skip if not ready)

#### `MOV` — Register Transfer (Opcode `101`)
Destinations `[7:5]`: `000`=PINS, `001`=X, `010`=Y, `011`=EXEC, `100`=PC, `101`=ISR, `110`=OSR  
Operations `[4:3]`: `00`=None, `01`=Invert(~), `10`=Bit-Reverse  
Sources `[2:0]`: `000`=PINS, `001`=X, `010`=Y, `011`=NULL, `100`=STATUS, `101`=ISR, `110`=OSR, `111`=CRC

#### `SET` — Load Immediate (Opcode `110`)
Destinations `[7:5]`: `000`=PINS, `001`=X, `010`=Y, `100`=PINDIRS, `111`=PLSE (inline CRC reset/enable & SE0 control)  
Data `[4:0]`: 5-bit immediate value (0–31)

#### `IRQ` — Inter-Engine Synchronization (Opcode `111`)
- `[7]` = Wait: if `1`, stall until the targeted flag is cleared by the other core
- `[6]` = Clear: `0` = set flag, `1` = clear flag
- `[4:0]` = Flag index (0–7 usable, bits 0–3 for Core 0, bits 4–7 for Core 1)

Cores can synchronize TX/RX handshakes, trigger coordinated protocol phases, or implement hardware loopback (Core 0 TX → Core 1 RX) for self-test.

---

## 4. The Universal Physical-Layer Shaper Engine (U-PLSE)

### 4.1 Architecture

Each core has a dedicated U-PLSE instance positioned between the core's output pin drivers and the physical pad crossbar. The U-PLSE is **not controlled by instructions** — it is configured via memory-mapped control registers written through the Host SPI interface at any time, including at runtime between protocol sessions.

```
Core OSR → [OUT PINS] → U-PLSE TX Path → Pad Crossbar → Physical Pin
Physical Pin → Pad Crossbar → U-PLSE RX Path → [IN PINS] → Core ISR
```

### 4.2 U-PLSE Control Registers (Per Core, Written via Host SPI)

#### Register 0: `PLSE_LINE_CTRL` (8-bit)

| Bits | Field | Description |
| :---: | :--- | :--- |
| `[2:0]` | `LINE_MODE` | Line coding mode (see table below) |
| `[5:3]` | `STUFF_N` | Bit-stuff run-length threshold (0=disabled, 1–7) |
| `[6]` | `STUFF_POL` | `0`=stuff after N consecutive 1s only; `1`=stuff after N identical bits (either polarity) |
| `[7]` | `DIFF_OUT` | `0`=single-ended output; `1`=complementary differential pair output (pins A and ~A) |

#### Line Coding Modes (`LINE_MODE` [2:0])

| Value | Mode | Encoding Rule | Used By |
| :---: | :--- | :--- | :--- |
| `000` | **DIRECT** | Pass-through (NRZ, no transformation) | UART, SPI, I2C, JTAG, SWD |
| `001` | **NRZI** | Toggle on `0`, hold on `1` | USB Low-Speed / Full-Speed |
| `010` | **NRZI_INV** | Toggle on `1`, hold on `0` | Some proprietary protocols |
| `011` | **MANCHESTER_IEEE** | `1`→Low-to-High, `0`→High-to-Low (IEEE 802.3) | 10BASE-T Ethernet |
| `100` | **MANCHESTER_THOMAS** | `1`→High-to-Low, `0`→Low-to-High | Many industrial buses |
| `101` | **DIFF_MANCHESTER** | Transition at start of every bit; additional mid-bit transition encodes `0` | Token Ring (IEEE 802.5) |
| `110` | **RZ** | Return-to-Zero (pulse in first half, zero in second half) | Clock recovery, optical |
| `111` | Reserved | | |

#### Register 1: `PLSE_CRC_POLY` (16-bit)
Programmable CRC generator polynomial. Standard values:
- USB CRC-5: `0x0005` ($x^5 + x^2 + 1$)
- CAN CRC-15: `0x4599` ($x^{15} + x^{14} + x^{10} + x^8 + x^7 + x^4 + x^3 + 1$)
- USB CRC-16: `0x8005` ($x^{16} + x^{15} + x^2 + 1$)
- HDLC CRC-16/CCITT: `0x1021` ($x^{16} + x^{12} + x^5 + 1$)

#### Register 2: `PLSE_CRC_INIT` (16-bit)
CRC register initial value (e.g., `0xFFFF` for USB CRC-16, `0x0000` for CAN CRC-15).

#### Register 3: `PLSE_CRC_CTRL` (8-bit)

| Bits | Field | Description |
| :---: | :--- | :--- |
| `[3:0]` | `CRC_WIDTH` | Active CRC width in bits (5, 8, 15, 16) |
| `[4]` | `CRC_EN` | `1`=enable CRC computation on outgoing/incoming data |
| `[5]` | `CRC_REFLECT` | `1`=bit-reverse input data before CRC computation |
| `[6]` | `CRC_RESET` | Write `1` to reset CRC accumulator to `CRC_INIT` |
| `[7]` | `CRC_DIR` | `0`=TX (compute CRC on output), `1`=RX (check CRC on input) |

#### Register 4: `PLSE_FILTER_CTRL` (8-bit)

| Bits | Field | Description |
| :---: | :--- | :--- |
| `[0]` | `DEGLITCH_EN` | `1`=enable 2-stage majority-voting input deglitch filter |
| `[2:1]` | `FILTER_DEPTH` | Number of sample stages: `00`=2, `01`=3, `10`=4, `11`=5 |
| `[3]` | `SE0_DETECT` | `1`=enable USB Single-Ended-Zero detection (both D+/D- low) |

### 4.3 U-PLSE Protocol Configuration Examples

| Protocol | `LINE_MODE` | `STUFF_N` | `STUFF_POL` | `CRC_POLY` | `CRC_WIDTH` | Notes |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| UART / SPI / I2C | `000` (Direct) | `0` (off) | — | — | — | Pure pass-through |
| USB Low-Speed TX | `001` (NRZI) | `6` | `0` (1s only) | `0x8005` | 16 | NRZI + 6-ones stuff + CRC-16 |
| USB Low-Speed RX | `001` (NRZI) | `6` | `0` | `0x8005` | 16 | NRZI decode + destuff + CRC check |
| CAN Bus 2.0B TX | `000` (Direct) | `5` | `1` (identical) | `0x4599` | 15 | NRZ + 5-identical stuff + CRC-15 |
| HDLC / SDLC TX | `000` (Direct) | `5` | `0` (1s only) | `0x1021` | 16 | NRZ + 5-ones stuff + CRC-CCITT |
| 10BASE-T Ethernet TX | `011` (Manchester) | `0` (off) | — | — | — | Manchester only (CRC-32 in SW) |
| Token Ring | `101` (Diff Manch) | `0` (off) | — | — | — | Differential Manchester |
| Custom / Future | Any | Any | Any | Any | Any | Fully programmable |

### 4.4 Automatic Core Hold During Bit-Stuffing

When the U-PLSE inserts a stuffed bit into the output stream, it asserts a `plse_hold` signal to the micro-engine. This stalls the program counter for exactly 1 bit-time (determined by the core's clock divider), ensuring the data stream remains cycle-accurate. The core does not need to know *when* stuffing occurs — the U-PLSE handles it autonomously.

**Formal Safety Invariant:** When `STUFF_N > 0`, the hardware guarantees that no output bitstream ever contains more than `STUFF_N` consecutive matching bits. This is proven by SymbiYosys bounded model checking.

---

## 5. Physical Design Targets (IHP 130nm CMOS5L)

| Parameter | Target Value |
| :--- | :--- |
| **Canvas** | 8×4 tiles (32 tiles, ~0.96 mm²) — confirmed final |
| **Core Frequency** | 48 MHz primary (configurable via Tiny Tapeout carrier PLL) |
| **Instruction Store** | 32 words × 18-bit synchronous DFF register file per core |
| **Datapath Width** | 16-bit (ISR, OSR, X, Y, FIFOs) |
| **FIFO Depth** | 4 words × 16-bit (TX and RX per core) |
| **Program Memory** | Synchronous DFF array (no latches — robust CI/timing closure) |
| **Core Utilization** | Target 48% ± 3% |
| **Setup Slack** | ≥ +1.50 ns at `slow_1p20v_125c` |
| **Hold Slack** | ≥ +0.25 ns at `fast_1p32v_m40c` |
| **Max Transition** | < 1.2 ns on high-fanout decode nets |

### 5.1 Gate Budget Estimate (8×4 Canvas)

| Block | Estimated Gates | % of Usable Budget (~16k) |
| :--- | :---: | :---: |
| Core 0 (decoder + ALU + regs + clkdiv) | ~2,600 | 16.3% |
| Core 1 (decoder + ALU + regs + clkdiv) | ~2,600 | 16.3% |
| Program Store (2 × 32×18 DFF) | ~1,200 | 7.5% |
| FIFOs (4 × 4×16 DFF) | ~600 | 3.8% |
| U-PLSE 0 (line coder + stuffer + CRC) | ~800 | 5.0% |
| U-PLSE 1 (line coder + stuffer + CRC) | ~800 | 5.0% |
| Host SPI + Control Register File | ~1,100 | 6.9% |
| Pad Crossbar + Deglitch + Loopback | ~700 | 4.4% |
| CTS Buffers + Hold Fixes | ~2,500 | 15.6% |
| **Total** | **~12,900** | **80.6%** |
| **Remaining Margin** | **~3,100** | **19.4%** |

---

## 6. Fractional Clock Divider (16.8 Fixed-Point)

In real-world protocol emulation, baud rates often do not divide cleanly into the primary system clock (48 MHz). For example, 115200 baud requires $48,000,000 / 115,200 = 416.667$ cycles per bit. An integer divider of 416 incurs a $+0.16\%$ timing error, which accumulates over long frames.

To eliminate timing jitter and cumulative error, each micro-engine core incorporates an independent **16.8 fixed-point fractional clock divider**:

$$\text{Effective Divisor} = \text{DIV\_INT} + \frac{\text{DIV\_FRAC}}{256}$$

### 6.1 Hardware Implementation
The divider uses an 8-bit first-order delta-sigma fractional accumulator:
- On each rising clock edge: `accum[8:0] <= accum[7:0] + DIV_FRAC`.
- When `accum` overflows (`accum[8] == 1`), the integer counter reload value is incremented by 1 for that cycle:
  $$\text{Reload Count} = \text{DIV\_INT} + \text{accum}[8]$$
- The core execution clock enable strobe (`core_clk_en`) asserts when the integer counter reaches zero.

This enables exact sub-cycle baud rate generation for **any** communication standard:
- **115200 Baud:** $\text{DIV} = 416 + \frac{171}{256} = 416.668$ cycles ($\text{Error} = 0.0002\%$).
- **MIDI (31250 Baud):** $\text{DIV} = 1536 + \frac{0}{256} = 1536$ cycles ($\text{Error} = 0.00\%$).
- **DMX512 (250 kBaud):** $\text{DIV} = 192 + \frac{0}{256} = 192$ cycles ($\text{Error} = 0.00\%$).

---

## 7. Crossbar Loopback & Autonomous Self-Test Mode

To facilitate rapid silicon bring-up and enable Jane Street judges to verify the chip on the Tiny Tapeout demo board with zero external patch wiring, the pad crossbar includes an **Internal Self-Test Loopback Engine**:

```
+---------------------------------------------------------------------------------+
|                         CROSSBAR INTERNAL LOOPBACK PATHS                        |
+---------------------------------------------------------------------------------+
| Core 0 Output Path ────[ Mux ]───► Physical Pad Pin (Normal Mode)               |
|                           │                                                     |
|                           └──[ Loopback Enable ]──► Core 1 Input Path (Self-Test)|
|                                                                                 |
| Core 1 Output Path ────[ Mux ]───► Physical Pad Pin (Normal Mode)               |
|                           │                                                     |
|                           └──[ Loopback Enable ]──► Core 0 Input Path (Self-Test)|
+---------------------------------------------------------------------------------+
```

### Self-Test Control Register (`XBAR_CTRL`, Register `0x08`)
- Bit 0: `LOOPBACK_01` — Routes Core 0 TX directly to Core 1 RX internally.
- Bit 1: `LOOPBACK_10` — Routes Core 1 TX directly to Core 0 RX internally.
- Bit 2: `IRQ_LOOPBACK` — Connects Core 0 IRQ flags directly to Core 1 trigger inputs.
- Bit 3: `BYPASS_PADS` — Suppresses external pad toggling during self-test to prevent bus contention.

With `LOOPBACK_01` enabled, the host can load a UART or SPI transmitter into Core 0 and a receiver into Core 1. The two engines execute in full hardware loopback with zero external wires, verifying instruction decoding, U-PLSE shaping, FIFO transfers, and inter-engine synchronization autonomously.

---

## 8. Host SPI Slave Protocol & Register Map

The ASIC provides a standard SPI slave interface operating on dedicated inputs `ui_in[0]` (`CS_N`), `ui_in[1]` (`SCLK`), `ui_in[2]` (`MOSI`), and output `uo_out[0]` (`MISO`). The interface operates synchronously at SPI speeds up to 24 MHz ($f_{clk}/2$).

### 8.1 SPI Packet Format
Every SPI transaction consists of an 8-bit Command/Address byte followed by payload bytes:

```
MOSI: [ CMD[7:6] | ADDR[5:0] ] [ DATA_BYTE_0 ] [ DATA_BYTE_1 ] ...
MISO: [      STATUS_BYTE     ] [ READ_BYTE_0 ] [ READ_BYTE_1 ] ...
```

- **Command Field (`CMD[7:6]`):**
  - `00`: Read Register
  - `01`: Write Register
  - `10`: Write Program Memory (Burst write into 32×18 DFF array)
  - `11`: Read/Write FIFO Data Stream (Streaming push/pop)

### 8.2 Memory-Mapped Register Map

| Address | Register Name | Width | Access | Functional Description |
| :---: | :--- | :---: | :---: | :--- |
| `0x00` | `SYS_CTRL` | 8-bit | R/W | Core enable, soft reset, and clock gating controls. |
| `0x01` | `SYS_STATUS` | 8-bit | RO | Core run/stall states, FIFO empty/full flags. |
| `0x02` | `CORE0_DIV_INT` | 16-bit | R/W | Core 0 integer clock divider reload value. |
| `0x03` | `CORE0_DIV_FRAC`| 8-bit | R/W | Core 0 fractional clock divider reload value. |
| `0x04` | `CORE1_DIV_INT` | 16-bit | R/W | Core 1 integer clock divider reload value. |
| `0x05` | `CORE1_DIV_FRAC`| 8-bit | R/W | Core 1 fractional clock divider reload value. |
| `0x06` | `CORE0_PLSE_LINE`| 8-bit | R/W | Core 0 U-PLSE line mode, stuff threshold, polarity. |
| `0x07` | `CORE0_PLSE_POLY`| 16-bit | R/W | Core 0 U-PLSE CRC generator polynomial. |
| `0x08` | `CORE0_PLSE_INIT`| 16-bit | R/W | Core 0 U-PLSE CRC initial seed value. |
| `0x09` | `CORE0_PLSE_CTRL`| 8-bit | R/W | Core 0 U-PLSE CRC width, enable, reflection, reset. |
| `0x0A` | `CORE0_PLSE_FILT`| 8-bit | R/W | Core 0 U-PLSE input deglitch filter configuration. |
| `0x0B` | `CORE1_PLSE_LINE`| 8-bit | R/W | Core 1 U-PLSE line mode, stuff threshold, polarity. |
| `0x0C` | `CORE1_PLSE_POLY`| 16-bit | R/W | Core 1 U-PLSE CRC generator polynomial. |
| `0x0D` | `CORE1_PLSE_INIT`| 16-bit | R/W | Core 1 U-PLSE CRC initial seed value. |
| `0x0E` | `CORE1_PLSE_CTRL`| 8-bit | R/W | Core 1 U-PLSE CRC width, enable, reflection, reset. |
| `0x0F` | `CORE1_PLSE_FILT`| 8-bit | R/W | Core 1 U-PLSE input deglitch filter configuration. |
| `0x10` | `XBAR_PIN_MAP` | 16-bit | R/W | Dynamic mapping of core pin indices to physical pads. |
| `0x11` | `XBAR_CTRL` | 8-bit | R/W | Loopback self-test enables and open-drain overrides. |
| `0x12` | `CORE0_TX_FIFO` | 16-bit | WO | Push word to Core 0 TX FIFO. |
| `0x13` | `CORE0_RX_FIFO` | 16-bit | RO | Pop word from Core 0 RX FIFO. |
| `0x14` | `CORE1_TX_FIFO` | 16-bit | WO | Push word to Core 1 TX FIFO. |
| `0x15` | `CORE1_RX_FIFO` | 16-bit | RO | Pop word from Core 1 RX FIFO. |
| `0x16` | `CORE0_EXEC_CTRL` | 16-bit | R/W | Core 0 `wrap_target[4:0]`, `wrap_end[9:5]`, `jmp_pin[14:10]`, `sideset_oe_en[15]`. |
| `0x17` | `CORE0_SHIFT_CTRL` | 16-bit | R/W | Core 0 `pull_thresh`, `push_thresh`, `autopull`, `autopush`, shift dirs, `sideset_en`. |
| `0x18` | `CORE0_PIN_BASE` | 16-bit | R/W | Core 0 5-bit `out_base[4:0]`, `set_base[9:5]`, `in_base[14:10]` (24-pin index). |
| `0x19` | `CORE0_PIN_SIDE` | 16-bit | R/W | Core 0 5-bit `ss_pin_a[4:0]`, `ss_pin_b[9:5]`, `ss_oe_pin[14:10]`. |
| `0x1A` | `CORE0_PIN_WIDTH` | 8-bit | R/W | Core 0 `out_count[3:0]`, `set_count[7:4]`. |
| `0x1B` | `CORE1_EXEC_CTRL` | 16-bit | R/W | Core 1 wrap bounds, `jmp_pin`, and `sideset_oe_en`. |
| `0x1C` | `CORE1_SHIFT_CTRL` | 16-bit | R/W | Core 1 shift thresholds, autopull/autopush, shift directions, `sideset_en`. |
| `0x1D` | `CORE1_PIN_BASE` | 16-bit | R/W | Core 1 `out_base`, `set_base`, `in_base`. |
| `0x1E` | `CORE1_PIN_SIDE` | 16-bit | R/W | Core 1 `ss_pin_a`, `ss_pin_b`, `ss_oe_pin`. |
| `0x1F` | `CORE1_PIN_WIDTH` | 8-bit | R/W | Core 1 `out_count`, `set_count`. |
| `0x20` | `IRQ_FLAGS` | 8-bit | R/W1C | Inter-core IRQ sync flags `[7:0]` (write 1 to clear). |
| `0x21` | `CORE0_CRC_VAL` | 16-bit | RO | Core 0 live U-PLSE CRC accumulator readback. |
| `0x22` | `CORE1_CRC_VAL` | 16-bit | RO | Core 1 live U-PLSE CRC accumulator readback. |

---

## 9. Native Raspberry Pi Pico (RP2040) Test Harness Architecture

The **Raspberry Pi Pico (RP2040)** serves as our official physical host interface and bring-up harness.

### 9.1 Strategic Alignment with Tiny Tapeout Demo Board
The official Tiny Tapeout Demo / Carrier Board (TT04 through TT08+) **incorporates an onboard RP2040 microcontroller** as its native motherboard controller. The RP2040 generates the clock, toggles resets, configures tile multiplexers, and bridges SPI/UART communication over USB-C.

By developing a dedicated RP2040 Host Harness:
1. **Zero-Friction Silicon Bring-Up:** When Jane Street judges test winning chips on the Tiny Tapeout demo board, our C / MicroPython driver runs **natively on the demo board's RP2040** without requiring any external hardware!
2. **Pre-Silicon Hardware-in-the-Loop (HIL) Testing:** The standalone Raspberry Pi Pico can be wired directly to an FPGA or logic analyzer running our synthesizable RTL, providing real physical packet generation, CRC verification, and latency profiling prior to tapeout.

### 9.2 Host Driver Architecture (`pico/`)
```
+---------------------------------------------------------------------------------+
|                       RP2040 HOST INTERFACE ARCHITECTURE                        |
+---------------------------------------------------------------------------------+
| Host PC (USB-C) ◄───► [RP2040 / Pico] ◄───(Host SPI)───► [Protocol Emulator ASIC]|
|                       - Pico SDK C Driver                 - Program Memory       |
|                       - WebSerial / MicroPython           - Control Registers    |
|                       - Interactive Test CLI              - Dual-Core FIFOs      |
+---------------------------------------------------------------------------------+
```
The repository includes:
- `pico/pico_host.c`: Ultra-low-latency C host driver using the official Raspberry Pi Pico SDK.
- `pico/pico_harness.py`: MicroPython script compatible with the Tiny Tapeout WebSerial Commander.
- `pico/cli.py`: Host command-line utility for assembling microcode, flashing the ASIC, and running live protocol benchmarking over USB.
