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
> **Checkpoint Status (`T3.5` Physical Reality Checkpoint #2 SIGNED OFF GREEN — Tag `v3.5-t35-green` → `b025bc6` (silicon/RTL commit `5f22321`), Runs `51819115355` / `51819115444` / `51819115408`, Dec 25, 2026):**
> - **Prior S2 Silicon Foundation (`T2.0`–`T2.6`, Tag `v3.1-t26-green`, Run `49263969836`):** Dual-Core **32-bit ISA v3.1**, **4-state 2-cycle SRAM Fetch FSM + 2-word Skid FIFO** (`pe_fetch.sv`), **`3 × RM_IHPSG13_1P_512x32_c2_bm_bist` foundry SRAM macros**, unified `0x00..0x3F` 2-FF CDC Host SPI (`<= 5.0 MHz`), generic `XBAR_OD_MASK[7:0]`, `rst_sync_n` + 2-FF input syncs, and **`Project.BufferSramBoundary`**. Closed **`66.40 MHz`** slow (`+1.6060 ns` setup), `+0.2015 ns` fast hold, `0` slew/cap/DRC/LVS/Antenna/Overlap (`30,659` stdcells, `52.43%` total util), `100%` IR-drop (`0.551 mV`), `precheck` **PASS**, `22/22` `gl_test`, `106.1k`-cycle clean-room diff (`clean_golden.py`), and unbounded `pe_fetch` `mode prove` k-induction.
> - **Intermediate Hardened Checkpoint (`s3/uplse-v31` @ `T3.4a-GDS`, Commit `930afaf`, Runs `50148582413` / `50148582429` / `50148582402`):** Closed **`64.03 MHz`** slow (`+0.9761 ns` setup), `+0.1577 ns` fast hold, `0` slew/cap/DRC/LVS/Antenna/Overlap, `100%` IR-drop (`0.604 mV`), `34,430` stdcells (`56.24%` total util), `precheck` **PASS**, and `36/36` structural `gl_test` **PASS**.
> - **Feature-Complete U-PLSE v3.5 SIGNED OFF GREEN on `main` (`T3.5`, Tag `v3.5-t35-green` → `b025bc6` (silicon/RTL commit `5f22321`), Runs `51819115355` / `51819115444` / `51819115408`):** Includes programmable **4-state TX (`8×6b`) & RX (`16×5b`) Mealy FSM LUTs** (`PLSE_FSM_PORT`) + Z3 formal prover ([`tools/linecode_verify.py`](tools/linecode_verify.py)) + **`C0/C1_PLSE_BIT_CLKS`**, **signed-trim RX CDR (`>= ±3.0%` skew)**, **HW RX destuffer**, **symmetric TX+RX `CRC-5/8/15/16/32`**, generic **`XBAR_OD_MASK`/`PLSE_PAT_MATCH`**, deterministic fault triggers (`FAULT_CFG`/`INJ_CTRL`/`@FAULT`), **Upgrade #1 Tri-Modal 2 KB Wire Memory** (`src/pe_trace.sv`), **Upgrade #2 2-Rule × 5-Type Temporal Assertion & `EQUIV_MITER` Monitor** (`src/pe_assert.sv`, scaled `4 → 2` slots in `BUG-20`), and **Upgrade #3 32-bit Galois LFSR PRNG** (`src/pe_prng.sv`, `0x3D` `PRNG_SEED` / `MOV PRNG_LO`). Hardened on **Floorplan S2-wide** (`[228.16, 3.78] FS`, `[1262.24, 3.78] FS`, `[1262.24, 514.08] N`) with **`60.85 MHz`** slow (`+0.232 ns` setup, `+0.469 ns` hold), **`97.63 MHz`** typ (`+5.515 ns`), **`147.89 MHz`** fast (`+8.135 ns`, `+0.158 ns` hold), **`0` setup/hold/slew/cap/DRC/LVS/Antenna/Overlap/flow errors**, `2` soft fanout (`<= 15`), `100%` IR-drop (`1.28 mV` VPWR / `0.529 mV` VGND), `35,902` stdcells (`60.03%` total / `50.16%` stdcell util), `2,438,200 µm` routed WL, `precheck` **PASS**, **`45/45` structural `gl_test` PASS** (`0` fail/skip), **`test` PASS**, and **`docs` PASS**.
> - **U-PLSE v3.6 Phase 1 (`T3.6a`/`T3.6b`, `v3.6-min`, Milestone Tag `v3.6-freeze-candidate` / `v3.6-t36b-green`) SIGNED OFF 100% GREEN on branch `s3/uplse-v36` (Silicon Commit `7ce2d3f`, Runs `52513514220` / `52512646167` / `52512646158`, simulated, nominal-RC):** Retains `(* keep *)` Host SPI 2-FF sync isolation, host-aligned universal 1–32b CRC + per-core 3-bit `PLSE_CRC_CTRL[2:0]` RX residue LUT + `crc_xorout_inv` + sticky RX frame-end `crc_mismatch_q` (`SYS_STATUS[15]`) + `BUG-41`, `S2` SRAM parity fail-safe halt + `STATUS_IRQ`, `S3` unified `assert_bus = trace_bus`, and `F4` runtime `WRAP_*` interlock (see [`docs/MILESTONE_V36_GREEN.md`](docs/MILESTONE_V36_GREEN.md) & [`docs/TIMING_CLOSURE.md`](docs/TIMING_CLOSURE.md) §6.21–§6.22). Closed **`65.25 MHz` core r2r Fmax** slow (**`+1.3422 ns`** setup, `+0.5397 ns` hold; TT mux/pad external I/O paths govern reactive pad turnaround, `48`/`49.152 MHz` clock-as-parameter supported), `103.25 MHz` typ r2r, `154.85 MHz` fast r2r (**`+0.2116 ns`** hold), **`Metal3 = 68.57%` (`0/0/0` ovf)**, **`93,578` GPL pins**, `34,569` stdcells, `2,275,981 µm` DRT WL, **`0.508 mV` VPWR / `0.399 mV` VGND IR drop**, **`0` DRC/LVS/slew/cap/antenna/overlap**, `check_gds_signoff.py` **PASS**, `precheck` **PASS**, **`49/49` `gl_test` PASS**, **`test` PASS**, and **`docs` PASS** (`main` stays untouched at `v3.5-t35-green`).
> - **Remaining Roadmap (`T4.1`–`S6` per [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md)):** `sigrok-cli` + OpenOCD CI oracles (`T4.1` next, awaiting go-ahead), unbounded `pe_formal` + negative controls, Yosys LEC, `>= 95%` mutation testing, and blind `drand` post-freeze trial.

---

## 🚀 Key Highlights & Architectural Novelty

### 1. Dual 60 MHz SRAM-Backed Micro-Engines (`pe_core.sv`, `pe_fetch.sv`, ISA v3.1 + `PRNG_LO`)
- **Foundry SRAM Instruction Stores (`512 × 32b` per Core):** Dual `RM_IHPSG13_1P_512x32_c2_bm_bist` macros (`16×` deeper than v2.0 `32×18` DFFs, zero-overhead `.wrap_target`/`.wrap`, single `CMD 10` burst loader) driven by a formally proved **4-state 2-cycle registered-boundary Fetch FSM + 2-word Skid FIFO** sustaining full `60 MIPS` sequential execution and `0` protocol-tick branch bubbles for `DIV_INT >= 3`.
- **24-Bit ISA v3.1 + `[31:24]` Hardware Instrumentation Tags:** 13 opcodes (`JMP` 9b, `WAIT` edge/`EXT_TRIG`/`PAT_MATCH`, `IN`, `OUT`, `PUSH`/`PULL` w/ single-writer `chain_out`, `MOV` w/ `ByteSwap`/`CRC_HI`/`TIMESTAMP` + read-only `PRNG_LO` in v3.5, `SET XBAR_OD_LSB`, `IRQ`, `ALU` 8 ops w/ `SHL1`/`SHR1`/`CMP_EQ`, wrap-safe 16b `TIME`, `CDR_SYNC`, `INJ_CTRL`, `TRACE_TRIG`) plus inline `[31]` odd-parity checking, `[26]` `TRACE_MARK`, `[25]` `FAULT_ARM`, `[24]` hardware `BRKPT` + single-step, `[23:21]` 3-bit Dynamic OE Side-Set, and `[20:16]` 5-bit cycle delay (`0..31`).
- **Dedicated 3-Bit Side-Set with Dynamic Output Enable (OE):** Drives `Pin_A`, `Pin_B`, and dynamic `OE` concurrently with every opcode for single-cycle open-drain/half-duplex turnarounds (I2C, 1-Wire, ARM SWD).

### 2. Universal Physical-Layer Shaper Engine (U-PLSE v3.5 PHY & Tri-Modal Wire Memory Live) & Upcoming Adjudicator Blocks
- **4-State Line Coding, Stuffing/Destuffing, RX CDR & HW CRC-32 (`T3.1`–`T3.4a` Live on `main`):** Programmable 4-state TX (`8×6b`) & RX (`16×5b`) Mealy FSM LUTs (`PLSE_FSM_PORT`) with 4 physical symbols (`0`, `1`, `Hi-Z`, `SE0/0V`) and explicit `C0/C1_PLSE_BIT_CLKS` (`0x3E`/`0x3F`), orthogonal `N=1..7` TX bit-stuffer (`plse_hold`) + RX bit-destuffer (`stuff_err`), signed-trim edge-resync RX CDR (verified across `±3.0%` skew), symmetric TX + RX `CRC-5/8/15/16/32` (`crc_mismatch`), deterministic fault injection (`FAULT_CFG`/`INJ_CTRL`/`@FAULT`), and 2–5 stage consensus deglitch filter.
- **Tri-Modal 2 KB Wire Memory (`T3.4b` Live) & Temporal Adjudicator / PRNG (`T3.4c`–`T3.4d` Live):** Single-owner `u_sram_trace` (`src/pe_trace.sv`) supports `CAPTURE` (60 MHz 16-pin RLE LA + circular pre/post-trigger + 513-cycle `hw_clear_go`), `REPLAY` (zero-bubble `60 MHz` waveform playback + PRNG fuzzing hook), and `STREAM_TX`/`STREAM_RX` (2 KB burst buffer verified on a full 1,526-byte 10BASE-T MTU frame); `pe_assert` adjudicates 2 programmable temporal/`EQUIV` miter rules (× 5 rule types) off strictly registered `ext_bus[15:0]` + error flags; `pe_prng` provides a 32-bit Galois LFSR (`0x3D` `PRNG_SEED` / `MOV PRNG_LO`).
- **Generic Crossbar & Real-Silicon CDC:** `XBAR_OD_MASK[7:0]` open-drain control across `uio[7:0]`, generic `PLSE_PAT_MATCH`, internal loopback (`LOOPBACK_01`/`10`), zero-host `PUSH (chain=1)` bridging, mandatory 2-FF input synchronizers (`ui_in[7:3]`, `uio_in[7:0]`), 2-FF reset-release synchronizer (`rst_sync_n`), and `(* keep *)` 2-FF CDC Host SPI (**`<= 4.0 MHz` recommended / `5.0 MHz` max**, `f_clk/12`) with strict `ena == 0` gating including `.A_MEN(sram_men_q & ena)`.

### 3. Verification, Physical Design Sign-Off & AI Disclosure
- **Cycle-Exact & Clean-Room Differential Co-Simulation:** Tested against both our same-author golden simulator ([`test/sim_golden.py`](test/sim_golden.py)) and an **isolated clean-room reference model** ([`test/clean_golden.py`](test/clean_golden.py) authored strictly from [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) with zero access to `src/`). Across `Verilator` (`--x-initial unique`) and `Cocotb` + real behavioral `3× 512×32` IHP SRAM models (all **simulated**): **`13/13`** golden/assembler (`pasm.py --check-bubbles`), **`4/4`** `test_t22b_fetch_core.py`, **`8/8`** `test_t23_top_v31.py`, **`49/49`** Verilator differential (`T2.x` + `T3.1` + `T3.3` + `T3.4a`–`T3.4d` + `test_v36_silicon_batch` incl. `225,042` random cycles + 1,526 B MTU `STREAM`), **`49/49`** Cocotb RTL & structural GLS (`v3.6-t36b-green` CI `52512646167` / `52513514220`), and **`6/6`** `test_t25_clean_room.py` (**`106,100` active randomized ISA v3.1/v3.5/v3.6 cycles / `1,132,180` total clock edges** + Wire Memory, Assertion, and PRNG diff, `0` mismatches).
- **Formal Verification (`SymbiYosys` / `Bitwuzla` + `Z3`):** Unbounded `k-induction` (`pe_fetch.sby`: `fetch_prove` + 5 `fetch_cover` witnesses) proves exact 2-stage SRAM Skid credit conservation (`skid_occ + sram_ren + sram_rd_s1 <= 2`), PC continuity, and end-to-end symbolic SRAM integrity, alongside `pe_formal.sby` (`bmc` + `cover` across FIFO, PLSE, Core, Trace, Assert, PRNG, and Top) plus `tools/linecode_verify.py --z3` (`test_linecode_verify.py`). Phase 2–4 add full unbounded `k-induction` + ≥8 planted-bug negative controls, Yosys LEC (`formal/verify_lec.py`), `sigrok-cli` + OpenOCD CI oracles, `>= 90–95%` mutation testing, and a blind `drand` post-freeze trial.
- **Physical Design & Silicon Sign-Off (Simulated, Nominal-RC — `v3.6-t36b-green` Run `52513514220`, `T3.5` Run `51819115355`, `T3.4a-GDS` Run `50148582413`, `T2.6` Run `49263969836` Green):**
  - Custom `SramClassic` LibreLane 3.1 flow (`trim_sram_lef.py` + `Project.ExtendPowerStripes` + two-pass staggered `Project.BufferSramBoundary` + post-resizer `OpenROAD.RepairAntennasPostGRT` + `_netgen.json` backslash fix):
    - **`T3.6b` (Tag `v3.6-freeze-candidate` / `v3.6-t36b-green`, silicon `7ce2d3f`, Run `52513514220`):** `U-PLSE v3.6-min` on **Floorplan S2-wide** closed **`65.25 MHz` core r2r Fmax** post-RCX slow (**`+1.3422 ns`** setup, `+0.5397 ns` hold), **`103.25 MHz`** typ r2r (`+6.9099 ns`), **`154.85 MHz`** fast r2r (`+9.2095 ns`, **`+0.2116 ns`** hold), **`Metal3 = 68.57%` (`0/0/0` ovf)**, **`93,578` GPL pins**, across `34,569` stdcells + `3× 512×32` SRAMs (`59.81%` total / `49.89%` stdcell util, `2,275,981 µm` DRT WL), **`0` setup/hold/slew/cap/DRC/LVS/Antenna/Overlap/flow errors**, `2` soft fanout (`<= 15`), `100%` `VPWR`/`VGND` IR-drop (`0.508 mV` / `0.399 mV`), `precheck` **PASS**, and **`49/49` structural `gl_test` PASS**.
    - **`T3.5` (Tag `v3.5-t35-green` → `b025bc6` (silicon/RTL commit `5f22321`), Run `51819115355`):** Feature-complete U-PLSE v3.5 on **Floorplan S2-wide** closed **`60.85 MHz`** post-RCX slow (`+0.232 ns` setup, `+0.469 ns` hold), **`97.63 MHz`** typ (`+5.515 ns`), **`147.89 MHz`** fast (`+8.135 ns`, `+0.158 ns` hold) across `35,902` stdcells + `3× 512×32` SRAMs (`60.03%` total / `50.16%` stdcell util, `2,438,200 µm` routed WL), **`0` setup/hold/slew/cap/DRC/LVS/Antenna/Overlap**, `2` soft fanout (`<= 15`), `100%` `VPWR`/`VGND` IR-drop (`1.28 mV`), `precheck` **PASS**, and **`45/45` structural `gl_test` PASS**.
    - **`T3.4a-GDS` (`930afaf`, Run `50148582413`):** Closed **`64.03 MHz`** slow (`+0.9761 ns`), `+0.1577 ns` fast hold, `34,430` stdcells (`56.24%` total util), `0.604 mV` IR-drop, `36/36` `gl_test`.
    - **`T2.6` (`1192892`, Tag `v3.1-t26-green`, Run `49263969836`):** Closed **`66.40 MHz`** slow (`+1.6060 ns`), `+0.2015 ns` fast hold, `30,659` stdcells (`52.43%` total util), `0.551 mV` IR-drop, `22/22` `gl_test`. See [`docs/TIMING_CLOSURE.md`](docs/TIMING_CLOSURE.md) §6.6–§6.21.
- **AI Usage Disclosure & Empirical Bug Ledger:** AI coding and verification assistants were used for RTL exploration, testbench expansion, LibreLane log forensics, and clean-room cross-agent fuzzing; **real RTL/PD/CI defects (`BUG-01..BUG-54`)** and **31 spec contracts (`SPEC-01..31`)** caught and fixed prior to freeze are transparently cataloged in [`docs/AI_VERIFICATION_LOG.md`](docs/AI_VERIFICATION_LOG.md).

---

## 📊 Protocol Coverage & U-PLSE Configurations

| Protocol | U-PLSE Line Mode | Stuffing ($N$, Polarity) | CRC Engine | Target Timing / Baud @ 60 MHz | Demonstrated / Target Feature |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **UART** | Direct NRZ (LUT) | Disabled ($0$) | None | 9600 to 3.75 Mbaud | Full-duplex, fractional divider, signed-trim RX CDR (`>= ±3.0%` skew) |
| **SPI** | Direct NRZ (LUT) | Disabled ($0$) | None | `15 Mbps` Master / `<= 5.6 MHz` ext Slave | `15 Mbps` Master (1-cycle delayed MISO sample phase), `<= 7.5 Mbps` std half-bit, `~93.3 ns` ext Slave turnaround ceiling |
| **I2C** | Direct NRZ (LUT) | Disabled ($0$) | None | 100k / 400k / 1M | Dynamic OE, clock stretching, deglitch, `XBAR_OD_MASK` |
| **USB 1.5M** | NRZI (LUT) | $N=6$, Ones-only | HW CRC-5 / CRC-16 | 1.5 Mbps (40 clk/bit) | Auto-stuffing, RX destuff (`stuff_err`) + CRC-16, `PLSE_PAT_MATCH` SE0 |
| **10BASE-T** | Manchester IEEE (LUT) | Disabled ($0$) | HW CRC-32 | 10 Mbps (6 clk/bit, exact integer) | Mid-bit transition, differential drive, `STREAM` 2 KB MTU buffer (`T3.4b` live) |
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
│   ├── MILESTONE_V36_GREEN.md       # v3.6-t36b-green milestone release & project state report
│   ├── AI_VERIFICATION_LOG.md       # Clean-room isolation protocol & empirical BUG-01..54 ledger
│   ├── info.md                      # Official Tiny Tapeout chip datasheet
│   └── JOURNAL.md                   # Engineering decision log & CI run ledger
├── src/                             # Synthesizable SystemVerilog / Verilog RTL & LibreLane cfg
│   ├── tt_um_sandeep271958_uplse.v  # Top wrapper (3x 512x32 SRAMs + rst_sync_n + S2 PLSE shim)
│   ├── pe_fetch.sv                  # 4-state 2-cycle registered SRAM fetch + 2-word Skid FIFO
│   ├── pe_core.sv                   # 32-bit ISA v3.1 micro-engine execution core + HW tags
│   ├── pe_shifter.sv / pe_fifo.sv   # 16-bit OSR/ISR shifters & synchronous 4-word FWFT FIFOs
│   ├── pe_plse.sv                   # U-PLSE v3.5 Core PHY (4-state FSMs, CDR, destuffer, CRC-32)
│   ├── pe_trace.sv                  # Tri-Modal 2 KB Wire Memory (CAPTURE + REPLAY + STREAM_TX/RX)
│   ├── pe_assert.sv                 # 2-rule x 5-type temporal assertion & EQUIV miter monitor
│   ├── pe_prng.sv                   # 32-bit Galois LFSR PRNG (0x3D PRNG_SEED / MOV PRNG_LO)
│   ├── pe_crossbar.sv               # 24-pin registered crossbar, 2-FF input sync & XBAR_OD_MASK
│   ├── pe_host_spi.sv               # 2-FF CDC Host SPI slave & unified 0x00..0x3F register file
│   ├── sram_bb.v / pdn_cfg.tcl      # Foundry SRAM blackbox (Yosys formal stub) & PDN hooks
│   └── config.json / constraint*.sdc# SramClassic 60 MHz signoff (16.667 ns) & P&R SDC
├── assembler/                       # Custom microcode toolchain
│   ├── pasm.py                      # Two-pass ISA v3.1 assembler + 2-cycle static bubble analyzer
│   └── programs/                    # 12 protocol microcode programs (.pasm)
├── pico/                            # RP2350 Carrier Bring-Up Kit (v3.1 0x00..0x3F)
│   ├── pico_host.c                  # C SDK Host SPI driver (<= 5.0 MHz, CMD 10 512x32, 0x00..0x3F)
│   ├── pico_harness.py              # MicroPython test & Verilator-verified bring-up harness
│   └── pin_mapping.md               # Tiny Tapeout RP2350 carrier & standalone pin mapping
├── test/                            # Verification suites (Verilator + Cocotb + Behavioral SRAMs)
│   ├── Makefile / requirements.txt  # Icarus/Verilator + IHP behavioral SRAM runner (RTL & GLS)
│   ├── sram_model/                  # RM_IHPSG13_1P_512x32_c2_bm_bist behavioral Verilog models
│   ├── sim_golden.py                # Same-author cycle-accurate v3.1/v3.5 golden reference model
│   ├── clean_golden.py              # Isolated clean-room reference model (spec-only authored)
│   ├── test_t22b_fetch_core.py      # 2-cycle SRAM fetch, Skid FIFO & ISA v3.1 Verilator suite
│   ├── test_t23_top_v31.py          # Full SoC 0x00..0x3F SPI, chain_out & 3x SRAM integration
│   ├── test_t25_clean_room.py       # 106k+ random clean-room diff + X-SRAM power-cycle reload
│   ├── test_linecode_verify.py      # Unit & Z3 consistency tests for 4-state FSM compiler
│   └── test_{golden,core,plse,uart,spi,i2c,usb,protocols,t31_fsm_lut,t33_cdr_destuff_crc32,t34a_generic_faults,t34b_wire_mem,t34c_assert,t34d_prng,v36_silicon_batch}.py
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
- **Latest Milestone Tag:** **`v3.6-t36b-green`** (Dec 29, 2026, `s3/uplse-v36`, silicon `7ce2d3f`, Run `52513514220` — see [`docs/MILESTONE_V36_GREEN.md`](docs/MILESTONE_V36_GREEN.md))
- **Confirmed Canvas Area:** **8×4 tiles** (`1724.16 × 710.64 µm` die, `1.208 mm²` core area; `v3.6-t36b-green` uses **`59.81%` total / `49.89%` stdcell area** across `3× 512×32` SRAMs + `34,569` standard cells closing **`65.25 MHz` core r2r Fmax** slow, simulated, nominal-RC) — *confirmed final by Tiny Tapeout & Jane Street*
- **Official FAQ:** [https://blog.janestreet.com/protocol-emulator-asic-competition/#faq](https://blog.janestreet.com/protocol-emulator-asic-competition/#faq)

---

## 📖 Progress Tracking

All architectural decisions, simulation traces, and physical design metrics are logged in [docs/JOURNAL.md](docs/JOURNAL.md). Detailed execution milestones are defined in [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md).
