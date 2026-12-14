# Jane Street Protocol Emulator ASIC Competition

[![Process](https://img.shields.io/badge/Process-IHP%20130nm%20CMOS5L%20(ihp--sg13cmos5l)-blue.svg)](https://github.com/IHP-GmbH/IHP-Open-PDK)
[![Tiny Tapeout](https://img.shields.io/badge/Platform-Tiny%20Tapeout%20(8x4%20Tiles%20Final)-orange.svg)](https://tinytapeout.com)
[![Target Frequency](https://img.shields.io/badge/Target%20Clock-60%20MHz-green.svg)](#)
[![Test & Formal CI](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/workflows/test.yaml/badge.svg)](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/workflows/test.yaml)
[![GDS & GLS CI](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/workflows/gds.yaml/badge.svg)](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/workflows/gds.yaml)
[![Docs CI](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/workflows/docs.yaml/badge.svg)](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/workflows/docs.yaml)
[![License](https://img.shields.io/badge/License-Apache%202.0-lightgrey.svg)](LICENSE)

An open-source, cycle-accurate, general-purpose **Protocol Emulator & Silicon Protocol Adjudicator ASIC** (`tt_um_sandeep271958_uplse`) designed for the [Jane Street ASIC Competition](https://blog.janestreet.com/protocol-emulator-asic-competition/) ([Official FAQ](https://blog.janestreet.com/protocol-emulator-asic-competition/#faq)).

Implemented in **IHP's 130nm CMOS5L (`ihp-sg13cmos5l`)** process on the Tiny Tapeout platform (**8×4 tiles confirmed final** for March 2027, `1724.16 × 710.64 µm` die / `1.208 mm²` core area, targeting **60.0 MHz** matched to the RP2350 carrier `120 MHz / 2`). Built using the official [TinyTapeout/ttihp-verilog-template](https://github.com/TinyTapeout/ttihp-verilog-template) (`main` branch).

> [!IMPORTANT]
> **Checkpoint Status (`T2.6` Hardened Foundation on `main` @ `v3.1-t26-green`, Dec 14, 2026):**
> - **Implemented & Hardened on `main` (`T2.0`–`T2.6` Complete, Tag `v3.1-t26-green`):** Dual-Core **32-bit ISA v3.1** (`24-bit` ISA + `[31:24]` hardware tags), **4-state 2-cycle SRAM Fetch FSM + 2-word Skid FIFO** (`pe_fetch.sv`), **`3 × RM_IHPSG13_1P_512x32_c2_bm_bist` foundry SRAM macros**, unified `0x00..0x3F` 2-FF CDC Host SPI (`<= 5.0 MHz`), generic `XBAR_OD_MASK[7:0]`, 2-FF external pad/reset synchronizers (`rst_sync_n`), **`Project.BufferSramBoundary`** (`228` north-face `buf_4` SRAM boundary buffers), and S2 `pe_plse` compatibility bridge (`src/tt_um_sandeep271958_uplse.v`).
> - **Verified `T2.6` Silicon Sign-Off (`49263969836` / `49263969875` / `49263969846`):** **`66.40 MHz`** post-RCX slow corner (`+1.6060 ns` setup, `+0.2714 ns` hold), `+0.2015 ns` fast hold, **`0` max-slew / `0` max-cap** across all `30,659` stdcells (`40.69%` stdcell / `52.43%` total util) and SRAM pins, `0` KLayout DRC / Netgen LVS / Antenna / Magic overlap, `100%` IR-drop connectivity (`0.551 mV` worst `VPWR` drop), **`10/10` `precheck`**, **`22/22` structural `gl_test`** (`6.17 ms` w/ behavioral SRAMs), **`22/22` Verilator + `22/22` Cocotb RTL**, **`4/4` clean-room `test_t25_clean_room.py`** (`106,100` active random cycles / `1,132,180` clock edges), and unbounded SymbiYosys **`mode prove`** k-induction on `pe_fetch`.
> - **Active Upgrade (`U-PLSE v3.5 "Silicon Protocol Adjudicator"`, Sprints `S3–S6` per [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md)):** `T3.2` (`tools/linecode_verify.py` Z3 line-code compiler) is complete on `s3/uplse-v31`; Sprint S3–S4 rolls out 4-state TX/RX Mealy FSM LUTs + `C0/C1_PLSE_BIT_CLKS` (`0x3E`/`0x3F`), signed-trim RX CDR / destuffer / TX+RX HW `CRC-32`, **Tri-Modal 2 KB Wire Memory** (`pe_trace.sv`: `CAPTURE` + `hw_clear_go`, `REPLAY` + `replay_fuzz_en`, `STREAM_TX`/`STREAM_RX` for full 1,526 B 10BASE-T MTU bursts), **4-Rule × 5-Type Hardware Temporal Assertion & `EQUIV` Miter Monitor** (`pe_assert.sv`), **32-bit Galois LFSR PRNG** (`pe_prng.sv` + `MOV PRNG_LO`, projected `~35,669` cells / `47.34%` stdcell / `57.76%` total util), and zero-cell verification multipliers (`tools/proto_infer.py`, `pasm.py --certify`, `formal/verify_lec.py`, `sigrok-cli` GLS oracle, stock OpenOCD `remote_bitbang` bridge, `>= 95%` mutation testing, and blind `drand` post-freeze trial).

---

## 🚀 Key Highlights & Architectural Novelty

### 1. Dual 60 MHz SRAM-Backed Micro-Engines (`pe_core.sv`, `pe_fetch.sv`, ISA v3.1 + `PRNG_LO`)
- **Foundry SRAM Instruction Stores (`512 × 32b` per Core):** Dual `RM_IHPSG13_1P_512x32_c2_bm_bist` macros (`16×` deeper than v2.0 `32×18` DFFs, zero-overhead `.wrap_target`/`.wrap`, single `CMD 10` burst loader) driven by a formally proved **4-state 2-cycle registered-boundary Fetch FSM + 2-word Skid FIFO** sustaining full `60 MIPS` sequential execution and `0` protocol-tick branch bubbles for `DIV_INT >= 3`.
- **24-Bit ISA v3.1 + `[31:24]` Hardware Instrumentation Tags:** 13 opcodes (`JMP` 9b, `WAIT` edge/`EXT_TRIG`/`PAT_MATCH`, `IN`, `OUT`, `PUSH`/`PULL` w/ single-writer `chain_out`, `MOV` w/ `ByteSwap`/`CRC_HI`/`TIMESTAMP` + read-only `PRNG_LO` in v3.5, `SET XBAR_OD_LSB`, `IRQ`, `ALU` 8 ops w/ `SHL1`/`SHR1`/`CMP_EQ`, wrap-safe 16b `TIME`, `CDR_SYNC`, `INJ_CTRL`, `TRACE_TRIG`) plus inline `[31]` odd-parity checking, `[26]` `TRACE_MARK`, `[25]` `FAULT_ARM`, `[24]` hardware `BRKPT` + single-step, `[23:21]` 3-bit Dynamic OE Side-Set, and `[20:16]` 5-bit cycle delay (`0..31`).
- **Dedicated 3-Bit Side-Set with Dynamic Output Enable (OE):** Drives `Pin_A`, `Pin_B`, and dynamic `OE` concurrently with every opcode for single-cycle open-drain/half-duplex turnarounds (I2C, 1-Wire, ARM SWD).

### 2. Universal Physical-Layer Shaper Engine (U-PLSE), Crossbar Hygiene & v3.5 Adjudicator Upgrades
- **Line Coding, Stuffing & Hardware CRC (S2 Bridge on `main`; S3 Full 4-State + RX/CRC-32 Upgrade):** Hardware NRZI / Inverted NRZI / IEEE & Thomas Manchester / Diff Manchester / RZ + `DIFF_OUT`, `N=1..7` ones-only (USB/HDLC) & identical-polarity (CAN) bit-stuffing with autonomous zero-jitter `plse_hold`, programmable CRC-5/8/15/16 (`CRC-32`, 4-state TX/RX Mealy FSMs + `C0/C1_PLSE_BIT_CLKS`, signed-trim RX CDR & destuffer in S3), and 2–5 stage consensus deglitch filter.
- **Tri-Modal 2 KB Wire Memory, Temporal Adjudicator & PRNG (v3.5 S3 Target):** Single-owner `u_sram_trace` supports `CAPTURE` (60 MHz 16-pin RLE LA + 512-cycle `hw_clear_go`), `REPLAY` (60 MHz waveform playback + PRNG jamming), and `STREAM_TX`/`STREAM_RX` (2 KB burst buffer for full 1,526 B 10BASE-T MTU frames); `pe_assert` adjudicates 4 programmable temporal/`EQUIV` miter rules off strictly registered `ext_bus[15:0]` + error flags; `pe_prng` provides a 32-bit Galois LFSR (`0x3D` `PRNG_SEED` / `MOV PRNG_LO`).
- **Generic Crossbar & Real-Silicon CDC:** `XBAR_OD_MASK[7:0]` open-drain control across `uio[7:0]`, generic `PLSE_PAT_MATCH`, internal loopback (`LOOPBACK_01`/`10`), zero-host `PUSH (chain=1)` bridging, mandatory 2-FF input synchronizers (`ui_in[7:3]`, `uio_in[7:0]`), 2-FF reset-release synchronizer (`rst_sync_n`), and 2-FF CDC Host SPI (`<= 5.0 MHz`, `f_clk/12`) with strict `ena == 0` gating including `.A_MEN(sram_men_q & ena)`.

### 3. Verification, Physical Design Sign-Off & AI Disclosure
- **Cycle-Exact & Clean-Room Differential Co-Simulation:** Tested against both our same-author golden simulator ([`test/sim_golden.py`](test/sim_golden.py)) and an **isolated clean-room reference model** ([`test/clean_golden.py`](test/clean_golden.py) authored strictly from [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) with zero access to `src/`). Across `Verilator 5.051` (`--x-initial unique`) and `Cocotb` + real behavioral `3× 512×32` IHP SRAM models: **`13/13`** golden/assembler (`pasm.py --check-bubbles`), **`4/4`** `test_t22b_fetch_core.py`, **`8/8`** `test_t23_top_v31.py`, **`22/22`** Verilator differential (`225,042` random cycles incl. uninit `X` SRAM + power-down reload), **`22/22`** Cocotb RTL, and **`4/4`** `test_t25_clean_room.py` (**`106,100` active randomized ISA v3.1 cycles / `1,132,180` total clock edges**, `0` mismatches).
- **Formal Verification (`SymbiYosys` / `Bitwuzla` + `Z3`):** Unbounded `k-induction` (`pe_fetch.sby`: `fetch_prove` + 5 `fetch_cover` witnesses) proves exact 2-stage SRAM Skid credit conservation (`skid_occ + sram_ren + sram_rd_s1 <= 2`), PC continuity, and end-to-end symbolic SRAM integrity, alongside `9/9` bounded `pe_formal.sby` (`bmc` + `cover`) formal assertions across FIFO, U-PLSE, Core, Crossbar, and Top, plus `tools/linecode_verify.py --z3` (`test_linecode_verify.py`). Sprint S4 adds full unbounded `k-induction` + 4 planted-bug negative controls, Yosys submodule LEC (`formal/verify_lec.py`), `sigrok-cli` + OpenOCD CI oracles, `>= 95%` mutation testing, and a blind `drand` post-freeze trial.
- **`T2.6` Physical Design & Silicon Sign-Off (`49263969836`):**
  - Custom `SramClassic` LibreLane 3.1 flow (`trim_sram_lef.py` + `Project.ExtendPowerStripes` + `Project.BufferSramBoundary` + `_netgen.json` backslash fix): closes **`66.40 MHz`** post-RCX slow corner (`+1.6060 ns` setup, `+0.2714 ns` hold), **`95.25 MHz`** typ, **`124.73 MHz`** fast (`+0.2015 ns` hold) with **`0` max-slew / `0` max-cap** across all `30,659` standard cells (`40.69%` stdcell / `52.43%` total util) and all SRAM pins, **`0` KLayout DRC** (`6,661,079` polygons), **`0` Netgen LVS**, **`0` Antenna / Magic overlaps**, **`100%` IR-drop connectivity** (`0.551 mV` worst `VPWR` drop), **`10/10` `precheck`**, and **`22/22` structural `gl_test`** (`6.17 ms` w/ behavioral SRAMs). See [`docs/TIMING_CLOSURE.md`](docs/TIMING_CLOSURE.md) §6.6.
- **AI Usage Disclosure & Empirical Bug Ledger:** AI coding and verification assistants were used for RTL exploration, testbench expansion, LibreLane log forensics, and clean-room cross-agent fuzzing; **10 real RTL/PD/CI defects (`BUG-01..BUG-10`)** and **24 spec contracts (`SPEC-01..24`)** caught and fixed prior to freeze are transparently cataloged in [`docs/AI_VERIFICATION_LOG.md`](docs/AI_VERIFICATION_LOG.md).

---

## 📊 Protocol Coverage & U-PLSE Configurations

| Protocol | U-PLSE Line Mode | Stuffing ($N$, Polarity) | CRC Engine | Target Timing / Baud @ 60 MHz | Demonstrated / Target Feature |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **UART** | Direct NRZ (LUT) | Disabled ($0$) | None | 9600 to 3.75 Mbaud | Full-duplex, fractional divider, signed-trim RX CDR (`S3`) |
| **SPI** | Direct NRZ (LUT) | Disabled ($0$) | None | `15 Mbps` Master / `<= 5.6 MHz` ext Slave | `15 Mbps` Master (1-cycle delayed MISO sample phase), `<= 7.5 Mbps` std half-bit, `~93.3 ns` ext Slave turnaround ceiling |
| **I2C** | Direct NRZ (LUT) | Disabled ($0$) | None | 100k / 400k / 1M | Dynamic OE, clock stretching, deglitch, `XBAR_OD_MASK` |
| **USB 1.5M** | NRZI (LUT) | $N=6$, Ones-only | HW CRC-5 / CRC-16 | 1.5 Mbps (40 clk/bit) | Auto-stuffing, RX destuff + CRC-16 (`S3`), `PLSE_PAT_MATCH` SE0 |
| **10BASE-T** | Manchester IEEE (LUT) | Disabled ($0$) | HW CRC-32 (`S3`) | 10 Mbps (6 clk/bit, exact integer) | Mid-bit transition, differential drive, `STREAM` 2 KB MTU buffer (`v3.5`) |
| **CAN 2.0B** | Direct NRZ (LUT) | $N=5$, Identical | HW CRC-15 (`0x4599`) | 500k / 1 Mbps (60 clk/bit) | `N=5` identical-bit stuffing + stuff hold, open-drain via `XBAR_OD_MASK` |
| **ARM SWD / JTAG** | Direct NRZ (LUT) | Disabled ($0$) | Parity / TAP | Up to 7.5–15 Mbps (Master) | Single-cycle OE turnaround, OpenOCD `remote_bitbang` (`S4`) |
| **Custom / Blind** | 4-State TX/RX LUTs | Reconfigurable | Reconfigurable | Any within bandwidth | Post-silicon reprogrammable + Z3 `linecode_verify.py` + `proto_infer.py` |

---

## 📁 Repository Structure

```text
.
├── README.md                        # Project overview, T2.6 signoff highlights, v3.5 roadmap & tree
├── info.yaml                        # Tiny Tapeout project config (8x4 tiles, protocol-neutral pins)
├── librelane_plugin_sram_pdn.py     # SramClassic flow + ExtendPowerStripes + BufferSramBoundary
├── buffer_sram_pins.tcl             # Post-CTS north-face buf_4 SRAM boundary insertion
├── odb_stripes.py                   # Foundry SRAM Metal4 PDN stripe alignment helper
├── trim_sram_lef.py                 # Temporary OpenROAD LEF phantom Metal4 OBS trim helper
├── docs/                            # Authoritative technical documentation
│   ├── ARCHITECTURE.md              # U-PLSE v3.5 target & T2.6-verified microarchitecture spec
│   ├── IMPLEMENTATION_PLAN.md       # Milestone-gated roadmap (S1–S2 DONE; S3–S6 v3.5 schedule)
│   ├── TIMING_CLOSURE.md            # Physical design forensics, constraints & STA signoff log
│   ├── AI_VERIFICATION_LOG.md       # Clean-room isolation protocol & empirical BUG-01..10 ledger
│   ├── info.md                      # Official Tiny Tapeout chip datasheet
│   └── JOURNAL.md                   # Engineering decision log & CI run ledger
├── src/                             # Synthesizable SystemVerilog / Verilog RTL & LibreLane cfg
│   ├── tt_um_sandeep271958_uplse.v  # Top wrapper (3x 512x32 SRAMs + rst_sync_n + S2 PLSE shim)
│   ├── pe_fetch.sv                  # 4-state 2-cycle registered SRAM fetch + 2-word Skid FIFO
│   ├── pe_core.sv                   # 32-bit ISA v3.1 micro-engine execution core + HW tags
│   ├── pe_shifter.sv / pe_fifo.sv   # 16-bit OSR/ISR shifters & synchronous 4-word FWFT FIFOs
│   ├── pe_plse.sv                   # Universal Physical-Layer Shaper Engine (S3 v3.5 upgrade next)
│   ├── pe_crossbar.sv               # 24-pin registered crossbar, 2-FF input sync & XBAR_OD_MASK
│   ├── pe_host_spi.sv               # 2-FF CDC Host SPI slave & unified 0x00..0x3F register file
│   ├── sram_bb.v / pdn_cfg.tcl      # Foundry SRAM blackbox (Yosys formal stub) & PDN hooks
│   └── config.json / constraint*.sdc# SramClassic 60 MHz signoff (16.667 ns) & P&R SDC
├── assembler/                       # Custom microcode toolchain
│   ├── pasm.py                      # Two-pass ISA v3.1 assembler + 2-cycle static bubble analyzer
│   └── programs/                    # 12 protocol microcode programs (.pasm)
├── pico/                            # RP2350 / RP2040 Host Bring-Up Kit
│   ├── pico_host.c                  # C SDK Host SPI driver (<= 5.0 MHz, 0x00..0x3F)
│   ├── pico_harness.py              # MicroPython test & waveform harness
│   └── pin_mapping.md               # Tiny Tapeout RP2350 carrier & standalone Pico pin mapping
├── test/                            # Verification suites (Verilator + Cocotb + Behavioral SRAMs)
│   ├── Makefile / requirements.txt  # Icarus/Verilator + IHP behavioral SRAM runner (RTL & GLS)
│   ├── sram_model/                  # RM_IHPSG13_1P_512x32_c2_bm_bist behavioral Verilog models
│   ├── sim_golden.py                # Same-author cycle-accurate v3.1 golden reference model
│   ├── clean_golden.py              # Isolated clean-room reference model (spec-only authored)
│   ├── test_t22b_fetch_core.py      # 2-cycle SRAM fetch, Skid FIFO & ISA v3.1 Verilator suite
│   ├── test_t23_top_v31.py          # Full SoC 0x00..0x3F SPI, chain_out & 3x SRAM integration
│   ├── test_t25_clean_room.py       # 106k+ random clean-room diff + X-SRAM power-cycle reload
│   ├── test_linecode_verify.py      # Unit & Z3 consistency tests for 4-state FSM compiler
│   └── test_{golden,core,plse,uart,spi,i2c,usb,protocols,sram_smoke}.py
├── formal/                          # Formal verification (SymbiYosys + Bitwuzla)
│   ├── pe_fetch.sby / pe_fetch_tb.sv# Unbounded mode prove (k-induction) + cover of Skid credit
│   └── pe_formal.sby / assertions.sv# Bounded safety & cover monitors across FIFO/PLSE/Core/Top
└── tools/                           # Sign-off & formal synthesis utilities
    ├── check_gds_signoff.py         # Strict CI signoff metrics gate (0 DRC/LVS/Slew/Cap/PDN)
    └── linecode_verify.py           # Z3/BFS formal 4-state line-code compiler & CDR drift prover
```

---

## 📅 Milestones & Deadlines

- **Competition Announcement:** September 10, 2026
- **Submission Deadline:** **January 18, 2027**
- **Fabrication Shuttle:** **March 2027** (IHP CMOS5L shuttle)
- **Confirmed Canvas Area:** **8×4 tiles** (`1724.16 × 710.64 µm` die, `1.208 mm²` core area; `T2.6` uses `52.43%` total area across `3× 512×32` SRAMs + `30,659` standard cells) — *confirmed final by Tiny Tapeout & Jane Street*
- **Official FAQ:** [https://blog.janestreet.com/protocol-emulator-asic-competition/#faq](https://blog.janestreet.com/protocol-emulator-asic-competition/#faq)

---

## 📖 Progress Tracking

All architectural decisions, simulation traces, and physical design metrics are logged in [docs/JOURNAL.md](docs/JOURNAL.md). Detailed execution milestones are defined in [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md).
