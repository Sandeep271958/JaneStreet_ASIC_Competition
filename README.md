# Jane Street Protocol Emulator ASIC Competition

[![Process](https://img.shields.io/badge/Process-IHP%20130nm%20CMOS5L%20(sg13g2)-blue.svg)](https://github.com/IHP-GmbH/IHP-Open-PDK)
[![Tiny Tapeout](https://img.shields.io/badge/Platform-Tiny%20Tapeout%20(8x4%20Tiles%20Final)-orange.svg)](https://tinytapeout.com)
[![Target Frequency](https://img.shields.io/badge/Target%20Clock-48%20MHz-green.svg)](#)
[![License](https://img.shields.io/badge/License-Apache%202.0-lightgrey.svg)](LICENSE)

An open-source, cycle-accurate, general-purpose **Protocol Emulator ASIC** designed for the [Jane Street ASIC Competition](https://blog.janestreet.com/protocol-emulator-asic-competition/) ([Official FAQ](https://blog.janestreet.com/protocol-emulator-asic-competition/#faq)).

Implemented in **IHP's 130nm CMOS5L (`sg13g2`)** process on the Tiny Tapeout shuttle platform (**8×4 tiles confirmed final** for March 2027). Built using the official [TinyTapeout/ttihp-verilog-template](https://github.com/TinyTapeout/ttihp-verilog-template) (`main` branch).

---

## 🚀 Key Highlights

1. **Dual Synchronous Micro-Engines:**
   - 18-bit single-cycle instruction execution with inline cycle delay (0–15 cycles).
   - Dedicated 16-bit Input Shift Register (ISR) and Output Shift Register (OSR) with autopush/autopull.
   - 2-bit concurrent Side-Set pin manipulation for zero-overhead clock/enable toggling.
2. **Inline Hardware Micro-Accelerators:**
   - **USB 1.5 Mbps:** Hardware NRZI line-encoding with automatic 6-ones bit-stuffing and SE0 generation.
   - **10BASE-T Ethernet:** Hardware Manchester encoder/decoder.
   - **Hardware CRC:** Configurable LFSR for CRC-5 / CRC-16 computation on the fly.
   - **Open-Drain / Glitch Filter:** Majority-voting digital deglitcher and automatic tri-state driver for I2C and 1-Wire.
3. **Rigorous Verification & Silicon Closure:**
   - Cocotb differential testing against a cycle-accurate Python golden reference model.
   - SymbiYosys formal verification proving safety invariants (FIFO underflow/overflow prevention and bounded wait states).
   - Multi-corner static timing closure (`slow_1p20v_125c`, `fast_1p32v_m40c`) on LibreLane / OpenLane 2.

---

## 📁 Repository Structure

```
.
├── README.md               # Project overview, specifications, and instructions
├── docs/                   # Detailed documentation and progress tracking
│   ├── ARCHITECTURE.md     # Microarchitecture, datapath, and 18-bit ISA specification
│   ├── JOURNAL.md          # Daily/weekly engineering journal and milestone tracking
│   └── TIMING_CLOSURE.md   # STA reports, corner analysis, and floorplanning notes
├── src/                    # Synthesizable SystemVerilog / Verilog RTL
│   ├── tt_um_top.v         # Tiny Tapeout top-level wrapper
│   ├── pe_core.sv          # Micro-engine execution core & datapath
│   ├── pe_shifter.sv       # OSR / ISR shift registers
│   ├── pe_fifo.sv          # Synchronous 4-word FIFOs
│   ├── pe_accelerator.sv   # NRZI, Manchester, and CRC micro-accelerator
│   └── pe_host_spi.sv      # External SPI host interface & microcode loader
├── test/                   # Verification suite (cocotb + pytest + Verilator)
│   ├── test_uart.py        # Microcode testbench for UART TX/RX
│   ├── test_spi.py         # Microcode testbench for SPI Master/Slave
│   ├── test_i2c.py         # Microcode testbench for I2C Controller/Target
│   └── test_usb.py         # Microcode testbench for USB 1.5M line shaper
├── assembler/              # Custom microcode toolchain
│   └── pasm.py             # Python assembler for the 18-bit microcode ISA
└── info.yaml               # Tiny Tapeout project configuration
```

---

## 📅 Milestones & Deadlines

- **Announcement:** September 10, 2026
- **Submission Deadline:** **January 18, 2027**
- **Target Tapeout Shuttle:** **March 2027** (IHP CMOS5L shuttle)
- **Confirmed Canvas Area:** **8×4 tiles** (32 tiles total, ~32,000 standard cells, ~0.96 mm²) — *confirmed final by Tiny Tapeout & Jane Street (Nov 2026)*
- **Official FAQ:** [https://blog.janestreet.com/protocol-emulator-asic-competition/#faq](https://blog.janestreet.com/protocol-emulator-asic-competition/#faq)

---

## 📖 Progress Tracking

All daily work, simulation traces, and physical design metrics are logged in [docs/JOURNAL.md](docs/JOURNAL.md).
