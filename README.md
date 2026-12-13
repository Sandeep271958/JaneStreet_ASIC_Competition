# Jane Street Protocol Emulator ASIC Competition

[![Process](https://img.shields.io/badge/Process-IHP%20130nm%20CMOS5L%20(ihp--sg13cmos5l)-blue.svg)](https://github.com/IHP-GmbH/IHP-Open-PDK)
[![Tiny Tapeout](https://img.shields.io/badge/Platform-Tiny%20Tapeout%20(8x4%20Tiles%20Final)-orange.svg)](https://tinytapeout.com)
[![Target Frequency](https://img.shields.io/badge/Target%20Clock-60%20MHz-green.svg)](#)
[![License](https://img.shields.io/badge/License-Apache%202.0-lightgrey.svg)](LICENSE)

An open-source, cycle-accurate, general-purpose **Protocol Emulator ASIC** (`tt_um_sandeep271958_uplse`) designed for the [Jane Street ASIC Competition](https://blog.janestreet.com/protocol-emulator-asic-competition/) ([Official FAQ](https://blog.janestreet.com/protocol-emulator-asic-competition/#faq)).

Implemented in **IHP's 130nm CMOS5L (`ihp-sg13cmos5l`)** process on the Tiny Tapeout platform (**8×4 tiles confirmed final** for March 2027, targeting **60.0 MHz** matched to the RP2350 carrier `120 MHz / 2`). Built using the official [TinyTapeout/ttihp-verilog-template](https://github.com/TinyTapeout/ttihp-verilog-template) (`main` branch).

> [!IMPORTANT]
> **Current Branch vs. Active Target Architecture (Dec 13, 2026):**
> - **`main` (Hardened v2.0 Silicon Baseline — `c920d92`):** 18-bit Dual Micro-Engine (`32×18` DFF IMEM) + 7-mode U-PLSE — **100% CI green** (`65.12 MHz` slow corner, `10/10` precheck, `20/20` GLS, `20/20` RTL, `9/9` SBY).
> - **`s2/t20-sram-smoke` (Verified `3 × 512×32` SRAM Physical Chassis — `277ea24`):** All three `RM_IHPSG13_1P_512x32_c2_bm_bist` macros hardened cleanly (`49022295334`: `0.02%` IR drop, `0` KLayout DRC, Netgen LVS match, `10/10` precheck, `3/3` GLS).
> - **Active Target Specification (`docs/ARCHITECTURE.md` v3.1 & `docs/IMPLEMENTATION_PLAN.md`):** Upgrading `main` across Sprints S2–S5 to `3 × 512×32` SRAM (`24-bit` ISA v3.1 + 2 KB RLE Logic Analyzer), 4-state loadable TX/RX FSM LUTs, RX CDR/destuffer/CRC-32, generic `XBAR_OD_MASK`/`PLSE_PAT_MATCH`, clean-room golden model, `sigrok-cli` GLS oracle, unbounded `mode prove` + negative controls, `>= 95%` mutation testing, and blind `drand` trial.

---

## 🚀 Key Highlights & Architectural Novelty (`main` v2.0 Silicon Baseline)

### 1. Dual Synchronous Micro-Engines (18-Bit ISA v2.0)
- **Deterministic Single-Cycle Execution:** Every instruction executes in 1 clock cycle plus an optional inline delay ($0–15$ cycles), eliminating jitter and branch bubbles.
- **Dedicated 3-Bit Side-Set with Dynamic Output Enable (OE):**
  `[17:15]` drives `Pin_A`, `Pin_B`, and dynamic `OE` concurrently with every opcode. Open-drain transitions (I2C SDA, 1-Wire DQ, SWD SWDIO) toggle between actively driving low and floating high-Z in the exact same cycle as clock generation without extra instructions.
- **16-Bit Datapath with Synchronous DFF Register Files:**
  Each core integrates a 32-word × 18-bit synchronous DFF instruction register file, 16-bit ISR/OSR with configurable autopush/autopull thresholds, scratch registers X and Y, and 4-word TX/RX FIFOs.

### 2. Universal Physical-Layer Shaper Engine (U-PLSE)
The central innovation of this architecture is the **U-PLSE** — a runtime-reconfigurable hardware engine between the core and pad crossbar that offloads wire-shaping tasks that break software PIOs:
- **Multi-Mode Line Coding:** Runtime selectable between Direct NRZ, NRZI, Inverted NRZI, Manchester (IEEE 802.3), Manchester (Thomas), Differential Manchester, and Return-to-Zero (RZ).
- **Programmable Bit-Stuffer / Destuffer:** Configurable run-length threshold $N \in [1, 7]$ with ones-only stuffing (USB: $N=6$, HDLC: $N=5$) or identical-polarity stuffing (CAN 2.0B: $N=5$).
- **Autonomous Core-Hold:** Freezes the micro-engine program counter during stuffed bit insertion/removal to preserve cycle-accurate stream alignment with zero software latency.
- **Programmable 16-Bit CRC/LFSR:** Runtime configurable polynomial, initial value, and bit-width ($5, 8, 15, 16$), covering USB CRC-5/16, CAN CRC-15, and CCITT CRC-16.
- **2-Stage Digital Deglitch Filter:** Majority-voting filter suppressing glitches on input pins.

### 3. Verification, Physical Design Status & AI Disclosure
- **Differential Co-Simulation:** Synthesizable RTL tested cycle-by-cycle against a bit-exact Python golden reference model (`test/sim_golden.py`) across Verilator and Cocotb in CI.
- **Terminal ASCII Waveforms:** Self-documenting timing expect-tests printed directly in CI logs adhering to Jane Street's published testing methodology.
- **Bounded Formal Verification (`formal/pe_formal.sby`):** SymbiYosys + Bitwuzla (`bmc` + `cover`) running in GitHub Actions CI across FIFO, U-PLSE, core, crossbar, and top-level SVA monitors (unbounded `mode prove` k-induction + 4 planted-bug negative controls scheduled in Sprint S2 `T2.2b` / Sprint S4 `T4.2`).
- **Physical Design & Timing Closure Status:**
  - **Sprint S1 Baseline (`main` `c920d92`, runs `48544934574` / `48544934424` / `48544934522`):** **100% CI green** (`test` `20/20` + SBY `9/9`, `docs`, `gds`, `precheck` `10/10`, `gl_test` `20/20`) — **`65.12 MHz`** post-RCX slow corner (`nom_slow_1p08V_125C`: `+1.3103 ns` setup, `nom_fast_1p32V_m40C`: `+0.1047 ns` hold, `0` setup/hold/slew/cap/KLayout-DRC/Netgen-LVS/Antenna/IR-drop violations, `27,513` cells / `30.98%` util, `0.03%` worst IR drop).
  - **Sprint S2 `T2.0`/`T2.1` (`s2/t20-sram-smoke` `277ea24`, runs `49022295334` / `49022295349` / `49022295323`):** **DONE** — `3 × RM_IHPSG13_1P_512x32_c2_bm_bist` physical chassis + IHP behavioral models passed `gds` (`45m26s`, `0.02%` IR drop, `0` KLayout DRC, Netgen LVS match), `precheck` (`10/10`), and `gl_test` (`3/3`). Now entering **`T2.2a`/`T2.2b`** to merge the SRAM chassis and build ISA v3.1 ([docs/TIMING_CLOSURE.md](docs/TIMING_CLOSURE.md), [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md)).
- **AI Usage Disclosure:** AI coding and verification assistants were used for RTL exploration, testbench expansion, and LibreLane log forensics; all architectural and physical claims are audited directly against executed CI artifacts, Verilator/Cocotb differential co-simulation, SymbiYosys formal runs, and OpenROAD/KLayout reports ([docs/JOURNAL.md](docs/JOURNAL.md), [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md)).

---

## 📊 Protocol Coverage & U-PLSE Configurations

| Protocol | U-PLSE Line Mode | Stuffing ($N$, Polarity) | CRC Engine | Target Timing / Baud @ 60 MHz | Demonstrated Feature |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **UART** | Direct NRZ | Disabled ($0$) | None | 9600 to 3.75 Mbaud | Full-duplex, fractional divider |
| **SPI** | Direct NRZ | Disabled ($0$) | None | Up to 15 Mbps (`<= 7.5 Mbps` ext w/ TT pad RT) | Modes 0, 1, 2, 3 via Side-Set |
| **I2C** | Direct NRZ | Disabled ($0$) | None | 100k / 400k / 1M | Dynamic OE, clock stretching, deglitch |
| **USB 1.5M** | NRZI | $N=6$, Ones-only | CRC-5 / CRC-16 | 1.5 Mbps (40 clk/bit) | Auto-stuffing, SE0 generation |
| **10BASE-T** | Manchester IEEE | Disabled ($0$) | CRC-32 (SW) | 10 Mbps (6 clk/bit, exact integer) | Mid-bit transition, differential drive |
| **CAN 2.0B** | Direct NRZ | $N=5$, Identical | CRC-15 (`0x4599`) | 500k / 1 Mbps (60 clk/bit) | Multi-master arbitration, stuff hold |
| **ARM SWD** | Direct NRZ | Disabled ($0$) | Parity | Up to 7.5–15 Mbps | Single-cycle OE turnaround |
| **Custom** | Reconfigurable | Reconfigurable | Reconfigurable | Any within bandwidth | Reprogrammable post-fabrication |

---

## 📁 Repository Structure

```
.
├── README.md               # Project overview, architecture highlights, and quickstart
├── info.yaml               # Tiny Tapeout project configuration (8x4 tiles, pinout)
├── docs/                   # Authoritative technical documentation
│   ├── ARCHITECTURE.md     # Target microarchitecture specification (v3.1 SRAM Protocol Workbench)
│   ├── IMPLEMENTATION_PLAN.md # Milestone-gated 6-phase execution roadmap
│   ├── JOURNAL.md          # Engineering progress log and design decision tracking
│   └── TIMING_CLOSURE.md   # Physical design diagnostics, constraints, and STA targets
├── src/                    # Synthesizable SystemVerilog / Verilog RTL
│   ├── tt_um_sandeep271958_uplse.v # Tiny Tapeout top-level harness wrapper
│   ├── pe_core.sv          # Micro-engine execution core (PC, decode, ALU, delay, side-set)
│   ├── pe_shifter.sv       # OSR / ISR shift registers with autopull/autopush
│   ├── pe_fifo.sv          # Synchronous 4-word FIFOs
│   ├── pe_plse.sv          # Universal Physical-Layer Shaper Engine (line/stuff/CRC)
│   ├── pe_crossbar.sv      # Registered 24-pin pad crossbar and dynamic OE drivers
│   └── pe_host_spi.sv      # External Host SPI slave interface & microcode loader
├── assembler/              # Custom microcode toolchain
│   ├── pasm.py             # Two-pass Python assembler for 18-bit ISA v2.0
│   └── programs/           # Microcode source programs (.pasm)
│       ├── uart_tx.pasm    # UART 8N1 transmitter
│       ├── spi_master.pasm # SPI Mode 0 master
│       ├── i2c_ctrl.pasm   # I2C controller with dynamic OE
│       ├── usb_ls_tx.pasm  # USB Low-Speed transmitter
│       ├── can_tx.pasm     # CAN 2.0B frame transmitter
│       └── eth_tx.pasm     # 10BASE-T Manchester transmitter
├── test/                   # Verification suite (Cocotb + pytest + Verilator)
│   ├── Makefile            # Simulation test runner (SIM=icarus / verilator, GATES=yes)
│   ├── sim_golden.py       # Bit-exact cycle-accurate Python golden reference model
│   ├── test_golden.py      # Golden simulator unit test suite
│   ├── test_core.py        # Micro-engine RTL execution tests
│   ├── test_plse.py        # U-PLSE line coding, bit-stuffing, and CRC tests
│   └── test_protocols.py   # Multi-protocol regression and runtime switching tests
└── formal/                 # Formal verification suite (SymbiYosys)
    ├── pe_formal.sby       # SBY formal model checking configuration
    └── assertions.sv       # SystemVerilog assertions for safety/liveness invariants
```

---

## 📅 Milestones & Deadlines

- **Competition Announcement:** September 10, 2026
- **Submission Deadline:** **January 18, 2027**
- **Fabrication Shuttle:** **March 2027** (IHP CMOS5L shuttle)
- **Confirmed Canvas Area:** **8×4 tiles** (32 tiles total, ~32,000 standard cells raw ceiling, ~0.96 mm²) — *confirmed final by Tiny Tapeout & Jane Street*
- **Official FAQ:** [https://blog.janestreet.com/protocol-emulator-asic-competition/#faq](https://blog.janestreet.com/protocol-emulator-asic-competition/#faq)

---

## 📖 Progress Tracking

All architectural decisions, simulation traces, and physical design metrics are logged in [docs/JOURNAL.md](docs/JOURNAL.md). Detailed execution milestones are defined in [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md).
