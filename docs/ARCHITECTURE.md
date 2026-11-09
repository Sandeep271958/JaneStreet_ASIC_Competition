# Microarchitecture & ISA Specification

## 1. System Overview

The **Protocol Emulator ASIC** is a domain-specific, dual-core programmable I/O processor implemented in the **IHP 130nm CMOS5L (`sg13g2`)** open-source PDK. It targets the Tiny Tapeout 8×4 tile canvas (32 standard tiles, ~32k logic gates, ~0.96 mm²), confirmed as final for the March 2027 CMOS5L shuttle.

### High-Level Block Diagram

```
+--------------------------------------------------------------------------------+
| Host Control Interface (SPI Slave & Register File via ui_in / uio)             |
+--------------------------------------------------------------------------------+
        |                                       |
        v                                       v
+-------------------------------+       +-------------------------------+
| State Machine 0 (SM0 Core)    |       | State Machine 1 (SM1 Core)    |
| - 18-bit Instruction Decoder  |       | - 18-bit Instruction Decoder  |
| - 16-bit OSR & ISR Shifters   |       | - 16-bit OSR & ISR Shifters   |
| - Scratch Regs X & Y          |       | - Scratch Regs X & Y          |
| - Inline Delay Counter (0-15) |       | - Inline Delay Counter (0-15) |
| - 4-word TX / RX FIFOs        |       | - 4-word TX / RX FIFOs        |
+-------------------------------+       +-------------------------------+
        |                                       |
        v                                       v
+-------------------------------+       +-------------------------------+
| SM0 Line Shaper / Accelerator |       | SM1 Line Shaper / Accelerator |
| - NRZI Encoder + Bit Stuffer  |       | - NRZI Encoder + Bit Stuffer  |
| - Manchester Encoder / Decoder|       | - Manchester Encoder / Decoder|
| - 16-bit Configurable LFSR/CRC|       | - 16-bit Configurable LFSR/CRC|
| - 2-cycle Deglitch / Filter   |       | - 2-cycle Deglitch / Filter   |
+-------------------------------+       +-------------------------------+
        \                                       /
         \                                     /
          v                                   v
+-------------------------------------------------------------------------------+
| Programmable Pad Crossbar (Muxes between internal signals & Tiny Tapeout pads) |
| - 8 Dedicated Inputs  : ui_in[7:0]                                            |
| - 8 Dedicated Outputs : uo_out[7:0]                                           |
| - 8 Bidirectional I/O : uio_in[7:0], uio_out[7:0], uio_oe[7:0]                |
+-------------------------------------------------------------------------------+
```

---

## 2. Instruction Set Architecture (ISA)

Each instruction is an **18-bit word** executing in **1 clock cycle** plus an optional inline delay:

```
Bit:   17  16 | 15  14  13  12 | 11  10  9 | 8   7   6 | 5   4   3   2   1   0
Field: SIDESET | DELAY (0-15) |  OPCODE   | CONDITION |       OPERAND
```

### Instruction Set Summary

| Opcode | Mnemonic | Format | Description |
| :---: | :---: | :---: | :--- |
| `000` | `JMP` | `JMP [cond] <target>` | Branch to target address if condition is met |
| `001` | `WAIT` | `WAIT <pol> <src> <index>` | Stall core until pin or flag matches polarity |
| `010` | `IN` | `IN <src>, <count>` | Shift 1 to 16 bits into ISR from specified source |
| `011` | `OUT` | `OUT <dst>, <count>` | Shift 1 to 16 bits from OSR to specified destination |
| `100` | `PUSH` | `PUSH [noblock]` | Transfer ISR to RX FIFO (blocks if full unless noblock) |
| `101` | `PULL` | `PULL [noblock]` | Transfer TX FIFO to OSR (blocks if empty unless noblock) |
| `110` | `MOV` | `MOV <dst>, <src> [op]` | Move data between registers; optional invert/reverse |
| `111` | `SET` | `SET <dst>, <data>` | Write immediate value (0–31) to destination |

---

## 3. Inline Micro-Accelerators

1. **USB 1.5 Mbps Accelerator:**
   - Automatically performs NRZI line coding ($0 \implies \text{toggle}$, $1 \implies \text{hold}$).
   - Automatically inserts a stuffed $0$ after six consecutive $1$s.
   - Detects and asserts Single-Ended Zero (SE0) for End-of-Packet (EOP).
2. **Manchester Accelerator (10BASE-T Ethernet):**
   - Transmits bit transition in the center of every bit period.
3. **Hardware CRC Generator:**
   - Inline polynomial evaluation for USB (CRC-5/16) and custom framing.
4. **Input Glitch Filter:**
   - 2-stage majority voting logic to suppress bounce on open-drain lines (e.g., I2C `SDA`).

---

## 4. Physical Design Targets (IHP 130nm CMOS5L)

- **Tile Area:** 8×4 tiles (32 tiles total, ~32k standard cells, ~0.96 mm² gross area). Confirmed final by Tiny Tapeout.
- **Target Core Frequency:** 48 MHz (optimized for integer division to 1.5 Mbps USB and standard UART bauds).
- **Hold Margin:** $+0.25\text{ ns}$ minimum to protect fast-corner shift register paths.
- **Max Slew:** $< 1.2\text{ ns}$ on high-fanout instruction decode networks.
