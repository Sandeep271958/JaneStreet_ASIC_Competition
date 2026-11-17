# Implementation Plan — U-PLSE Protocol Emulator ASIC

**Target Platform:** Tiny Tapeout IHP 130nm CMOS5L (`sg13g2`) Shuttle (8×4 Canvas Confirmed Final)  
**Submission Deadline:** **January 18, 2027**  
**Fabrication Shuttle:** **March 2027**  
**Author:** Mourya Sai Sandeep (Silicon Engineer — Physical Design)  

---

## 1. Plan Overview & Execution Principles

This document defines the **close-ended, milestone-gated execution roadmap** for the Jane Street Protocol Emulator ASIC. Each milestone has strictly defined deliverables, automated verification checks, and measurable exit gates.

> [!IMPORTANT]
> **Plan Invariance Rule:** This plan is 100% close-ended. The only trigger for modifying this plan is an official update or clarification issued by the Jane Street competition conductors (Benjamin Devlin & Anish Singhani). No speculative scope changes are permitted.

---

## 2. Milestone Roadmap (M0 through M5 + Freeze)

```
+---------------------------------------------------------------------------------------------------+
|                                     6-MILESTONE DEPENDENCY GRAPH                                  |
+---------------------------------------------------------------------------------------------------+
|                                                                                                   |
|  [M0: Toolchain & Golden Sim]                                                                     |
|   (pasm.py, sim_golden.py, proof .pasm programs)                                                  |
|         │                                                                                         |
|         ▼                                                                                         |
|  [M1: Core Micro-Engine RTL]                                                                      |
|   (pe_core, pe_shifter, pe_fifo, pe_host_spi, pe_crossbar)                                        |
|         │                                                                                         |
|         ▼                                                                                         |
|  [M2: U-PLSE Hardware Engine RTL]                                                                 |
|   (pe_plse: Multi-mode line coder, programmable bit-stuffer with auto-hold, 16-bit CRC/LFSR)      |
|         │                                                                                         |
|         ▼                                                                                         |
|  [M3: Protocol Firmware Suite & Differential Regressions]                                         |
|   (UART, SPI, I2C, USB LS, 10BASE-T, CAN 2.0B, SWD, dual-core self-test loopback)                |
|         │                                                                                         |
|         ▼                                                                                         |
|  [M4: Formal Verification & Physical Design GDS Hardening]                                        |
|   (SymbiYosys SVA proofs with Z3, LibreLane/OpenLane 2 multi-corner STA closure on sg13g2)        |
|         │                                                                                         |
|         ▼                                                                                         |
|  [M5: Gate-Level Simulation (GLS), Final Write-up & Submission]                                   |
|   (SDF back-annotated timing simulation, docs/info.md, annotated KLayout die render)              |
|         │                                                                                         |
|         ▼                                                                                         |
|  [HARD FREEZE: January 18, 2027]                                                                  |
|   (Zero commits after deadline; repository public on GitHub with passing CI)                     |
|                                                                                                   |
+---------------------------------------------------------------------------------------------------+
```

---

## 3. Milestone Details & Exit Gates

### Milestone 0: Assembler Toolchain & Cycle-Accurate Golden Sim
**Dates:** November 17 – November 24, 2026  
**Primary Focus:** Toolchain foundation and reference model before writing RTL.

#### Deliverables:
1. `assembler/pasm.py`: Two-pass Python assembler for 18-bit ISA v2.0:
   - Full support for all 8 opcodes: `JMP`, `WAIT`, `IN`, `OUT`, `PUSH/PULL`, `MOV`, `SET`, `IRQ`.
   - Independent 3-bit Side-Set field (`[17:15]` = `Pin_A`, `Pin_B`, `Dynamic_OE`).
   - Independent 4-bit Delay field (`[14:11]` = 0–15 cycles).
   - Label resolution, integer immediate evaluation, `.define` macros, `.origin` directives, and comments.
2. `test/sim_golden.py`: Bit-exact, cycle-accurate Python reference model of the micro-engine datapath and U-PLSE:
   - Step-by-step cycle execution matching hardware timing determinism.
   - Models ISR, OSR, X, Y, FIFOs, side-set, delay counter, U-PLSE line coding, and bit-stuff auto-hold.
   - Built-in ASCII waveform generator for Jane Street style terminal expect-tests.
3. Proof-of-concept assembly programs (`assembler/programs/`):
   - `uart_tx.pasm`: 115200 baud 8N1 transmission (416.67 cycles/bit at 48 MHz).
   - `spi_master.pasm`: SPI Mode 0 master using side-set clocking (12 Mbps at 48 MHz).
   - `i2c_ctrl.pasm`: I2C controller demonstrating Dynamic OE Side-Set open-drain modulation.
4. `test/test_golden.py`: Unit test regression asserting correct pin transitions across all proof programs.

#### Exit Gate:
- `pasm.py` cleanly assembles all 8 opcodes, side-set combinations, and delay values.
- `sim_golden.py` passes 100% of tests in `pytest test/test_golden.py -v`.
- Terminal ASCII waveforms print cleanly to stdout.

---

### Milestone 1: Core Micro-Engine RTL & Differential Testbench
**Dates:** November 25 – December 03, 2026  
**Primary Focus:** Hardware execution datapath and differential co-simulation.

#### Deliverables:
1. `src/pe_core.sv`: Micro-engine execution core:
   - 32-word × 18-bit synchronous DFF instruction register file.
   - Single-cycle instruction fetch, decode, and execute unit.
   - 16.8 fixed-point fractional clock divider for jitter-free arbitrary baud rates.
   - 4-bit inline delay counter and 3-bit side-set output drivers (Pin A, Pin B, Dynamic OE).
   - Inter-core IRQ synchronization flags (set, clr, wait).
   - `plse_hold` input stall port (freezes PC and delay counter during bit-stuffing).
2. `src/pe_shifter.sv`: 16-bit ISR and OSR with bidirectional shifting and configurable autopush/autopull thresholds.
3. `src/pe_fifo.sv`: Parameterized synchronous FIFO (4 words × 16 bits) with full, empty, almost-full flags.
4. `src/pe_crossbar.sv`: Registered 24-pin pad crossbar with dynamic output-enable modulation and autonomous internal self-test loopback (Core 0 TX $\to$ Core 1 RX).
5. `src/pe_host_spi.sv`: External Host SPI slave interface (CS_N, SCLK, MOSI, MISO) with memory-mapped register file for loading instruction memory, configuring U-PLSE, and streaming FIFO data.
6. `test/test_core.py`: Cocotb differential testbench running RTL against `sim_golden.py` over 10,000+ randomized instructions.
7. `test/Makefile`: Automated test runner supporting `SIM=icarus` and `SIM=verilator`.

#### Exit Gate:
- 10,000+ randomized cycles execute with 100% bit-exact pin agreement between RTL and golden model.
- Zero lint or syntax warnings under Verilator (`-Wall --lint-only`).
- Zero uninitialized (`x`/`z`) signals on active datapath nets.

---

### Milestone 2: U-PLSE Hardware Engine RTL
**Dates:** December 04 – December 12, 2026  
**Primary Focus:** Physical-layer line shaper, bit-stuffing with auto-hold, and hardware CRC.

#### Deliverables:
1. `src/pe_plse.sv`: Synthesizable Universal Physical-Layer Shaper Engine:
   - **Multi-Mode Line Coder:** Runtime selectable between Direct, NRZI, Inverted NRZI, Manchester (IEEE 802.3), Manchester (Thomas), Differential Manchester, and Return-to-Zero (RZ).
   - **Programmable Bit-Stuffer / Destuffer:** Run-length threshold $N \in [1, 7]$ with ones-only or identical-bit polarity and autonomous `plse_hold` core stall generation.
   - **Programmable 16-Bit CRC/LFSR:** Configurable polynomial, initial value, and width ($5, 8, 15, 16$).
   - **Digital Deglitch Filter:** 2-stage majority-voting noise suppression.
2. Microcode proof programs:
   - `assembler/programs/usb_ls_tx.pasm`: USB Low-Speed packet transmission (NRZI + 6-ones stuffing + CRC-16).
   - `assembler/programs/can_tx.pasm`: CAN 2.0B frame transmission (5-identical-bit stuffing + CRC-15).
   - `assembler/programs/eth_tx.pasm`: 10BASE-T Ethernet Manchester packet transmission.
3. `test/test_plse.py`: Cocotb test suite exercising every line mode, bit-stuffing corner, and CRC polynomial.

#### Exit Gate:
- Bit-stuffing produces zero consecutive runs exceeding $N$ across exhaustive data patterns ($0\text{x}00$ through $0\text{xFF}$).
- Auto-hold stalls the core for exactly 1 bit time without clock phase drift.
- CRC engine matches standard Python reference CRC libraries (`crcmod`) for USB CRC-5, USB CRC-16, CAN CRC-15, and CCITT CRC-16 over 1,000 random payloads.

---

### Milestone 3: Protocol Firmware Suite & Differential Regressions
**Dates:** December 13 – December 22, 2026  
**Primary Focus:** Comprehensive protocol demonstration and dual-core self-test.

#### Deliverables:
1. Complete microcode library (`assembler/programs/`):
   - `uart_rx.pasm`: UART receiver with 1.5-bit start bit center-sampling.
   - `spi_slave.pasm`: SPI slave responding to master transfers.
   - `i2c_target.pasm`: I2C target with address match, ACK generation, and clock stretching.
   - `usb_ls_rx.pasm`: USB Low-Speed receiver with NRZI decoding, destuffing, and CRC verification.
   - `swd_host.pasm`: ARM Serial Wire Debug host with single-cycle turnaround via Dynamic OE.
   - `loopback_dual.pasm`: Dual-core self-test program (Core 0 TX $\to$ Core 1 RX with IRQ handshake).
2. Automated Cocotb test suite (`test/`):
   - `test_uart.py`: Multi-baud loopback and framing error tolerance.
   - `test_spi.py`: Modes 0, 1, 2, 3 full-duplex transfers.
   - `test_i2c.py`: Controller and target interaction with clock stretching.
   - `test_usb.py`: USB Low-Speed enumeration handshake (GET_DESCRIPTOR).
   - `test_protocols.py`: Runtime protocol switching (UART session $\to$ SPI reconfig $\to$ I2C session in single run).
3. Raspberry Pi Pico (RP2040) Host Interfacing & Bring-up Suite (`pico/`):
   - `pico/pico_host.c`: Ultra-low-latency C host driver using Pico SDK to load microcode, write registers, and stream FIFO data over SPI.
   - `pico/pico_harness.py`: MicroPython script for interactive testing via Tiny Tapeout Commander WebSerial.
   - `pico/pin_mapping.md`: Pinout and wiring guide for connecting a Raspberry Pi Pico to the ASIC / Tiny Tapeout demo board.

#### Exit Gate:
- 100% pass rate across all Cocotb test suites.
- Dual-core hardware loopback self-test completes cleanly via internal IRQ flags.
- Statement and toggle code coverage $\ge 90\%$ across all RTL modules.

---

### Milestone 4: Formal Verification & Physical Design GDS Hardening
**Dates:** December 23 – January 04, 2027  
**Primary Focus:** SVA mathematical proofs and LibreLane GDSII compilation.

#### Deliverables:
1. `formal/pe_formal.sby`: SymbiYosys configuration running SMT solvers (Z3 / Boolector).
2. `formal/assertions.sv`: SystemVerilog Assertions proving:
   - FIFO occupancy invariant: count $\le$ DEPTH under arbitrary read/write sequences.
   - U-PLSE bit-stuff invariant: consecutive matching bits $\le N$ for all $N \in [1, 7]$.
   - Program counter bound invariant: PC $\in [0, 31]$ always.
   - Deadlock freedom: no reachable state where both cores are permanently stalled.
3. LibreLane / OpenLane 2 configuration and hardening:
   - Configured for IHP 130nm CMOS5L (`sg13g2`) under the confirmed **8×4 tile canvas**.
   - Floorplan with horizontal dataflow and core placement utilization at $48\% \pm 3\%$.
   - Multi-corner static timing closure across `slow_1p20v_125c` and `fast_1p32v_m40c`.
4. `docs/TIMING_CLOSURE.md`: Complete STA sign-off report with actual setup and hold slacks.

#### Exit Gate:
- All 4 formal proofs pass with zero counterexamples.
- GDSII passes DRC with zero violations (`drc_count == 0`).
- GDSII passes LVS with zero netlist mismatches (`lvs_count == 0`).
- Zero antenna violations (`antenna_count == 0`).
- Setup slack $\ge +1.50\text{ ns}$ at `slow_1p20v_125c`.
- Hold slack $\ge +0.25\text{ ns}$ at `fast_1p32v_m40c`.
- GitHub Actions `gds` workflow passes green.

---

### Milestone 5: Gate-Level Simulation (GLS), Final Write-up & Submission
**Dates:** January 05 – January 15, 2027  
**Primary Focus:** Silicon validation, technical write-up, and tapeout readiness.

#### Deliverables:
1. Post-layout Gate-Level Simulation (GLS):
   - Full regression test run with back-annotated SDF timing delays (`make GATES=yes`).
   - Validates that clock skew and gate delays do not violate cycle determinism.
2. `docs/info.md`: Comprehensive submission write-up:
   - Motivation and architectural novelty (U-PLSE vs RP2040 PIO vs fixed accelerators).
   - 18-bit ISA v2.0 formal specification and Dynamic OE Side-Set explanation.
   - Verification methodology (differential co-simulation, ASCII expect-tests, formal proofs).
   - Protocol configuration guide and example microcode traces.
   - KLayout annotated die render identifying core, U-PLSE, FIFO, and crossbar macros.
3. Final project release:
   - Clean, publication-quality repository on GitHub under Apache 2.0 license.
   - Verified `info.yaml` with `tiles: "8x4"` and top module `tt_um_top`.
   - Verified all GitHub Actions workflows (`gds`, `test`, `docs`) pass green.

#### Exit Gate:
- GLS passes 100% of regression tests with SDF back-annotation.
- All GitHub Actions workflows green.
- Public GitHub repository fully synchronized.

---

## 4. HARD FREEZE: January 18, 2027

- Absolute deadline for competition submission.
- Zero commits after this date.
- Submission form submitted on Jane Street competition portal with public repository link.

---

## 5. Risk Management Matrix

| Risk Event | Severity | Probability | Automated Mitigation Strategy |
| :--- | :---: | :---: | :--- |
| **Logic gate count exceeds target density** | High | Low | 8×4 canvas provides ~16,000 usable cells. Current gate budget is ~12,500 cells (21.9% safety margin). If needed, reduce FIFO depth from 4 to 2 words per core. |
| **Setup timing violation on decode tree** | Medium | Low | Synthesize 32:1 multiplexer as balanced 2-stage tree with `sg13g2_buf_4` buffers. Current path delay is $<6.0\text{ ns}$, giving $>14\text{ ns}$ slack at 48 MHz. |
| **Hold timing violation on shift registers** | Medium | Medium | Mandate CTS skew $<200\text{ ps}$ in OpenROAD and auto-insert `sg13g2_dlygate4sd2_1` delay cells on back-to-back shift flop paths. |
| **Formal BMC proof timeout** | Low | Low | Bound BMC search depth to 40 cycles. Core properties (FIFO bounds, bit-stuffer invariant) resolve in $<20$ steps under Z3. |
| **Simulator incompatibility** | Low | Low | Maintain dual-simulator Makefile supporting both Icarus Verilog (`iverilog`) and Verilator (`verilator`). |
