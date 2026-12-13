# Implementation Plan & Live Tracker — U-PLSE v3.1 Protocol Workbench ASIC

**Competition:** Jane Street × Tiny Tapeout Protocol Emulator ASIC Competition  
**Target Silicon:** IHP 130nm CMOS5L (`ihp-sg13cmos5l`), Tiny Tapeout **8×4 Tiles** (`1724.16 × 710.64 µm`, core `1718.40 × 703.08 µm`)  
**Target Clock:** **60.0 MHz** (`16.667 ns`, matched to RP2350 demo board `120 MHz / 2` integer PLL)  
**Top Module:** `tt_um_sandeep271958_uplse` *(migrating from baseline `tt_um_top`)*  
**Target Shuttle:** March 2027 Tiny Tapeout CMOS5L Shuttle  
**Hard Submission Deadline:** **January 18, 2027, 11:59 pm AoE**  
**Author:** Mourya Sai Sandeep (Silicon Engineer — Physical Design)

---

## 1. Strategic Pivot: Baseline v2.0 → Winning v3.1 Architecture

### 1.1 Why v2.0 Was Upgraded (and Refined from v3.0 Critique to v3.1)
Following a December 8, 2026 competitive, physical-design, and adversarial review:
- **v2.0 Gaps Identified:** `32×18` DFF instruction arrays capped programs at 32 instructions and caused Metal3 84% congestion / `-5.945 ns` post-RCX setup failures (`48004739093`); hardcoded 7-mode `LINE_MODE` and `OD_I2C`/`OD_CAN`/`SE0` hurt post-fab generality; missing RX CDR risked clock-drift failure; `pe_host_spi` lacked 2-FF CDC; `48 MHz` misaligned with the 60 MHz RP2350 carrier; `tt_um_top` violated Tiny Tapeout naming; and formal/GLS lacked `k-induction`, `sigrok-cli`, mutation testing, and AI disclosure.
- **v3.0 → v3.1 Surgical Refinements (Preventing Routing/Timing & Schedule Slip):**
  1. **Trimmed 16-state FSM (`1,408 FFs`) → Lean 4-state TX/RX Mealy FSM (`256 FFs` total)** composed orthogonally with the existing hardware Bit-Stuffer/Destuffer (`N=1..7` + `plse_hold`), slashing FF/mux congestion by `82%` with zero loss of line-code generality.
  2. **Standardized All 3 Macros on Identical `RM_IHPSG13_1P_512x32_c2_bm_bist` (`416.64 × 191.34 µm`):** Keeps `512 × 32` IMEM per core plus a `512`-entry (`2 KB`) RLE Logic Analyzer, drops DMA Replay mode, keeps 4-word FIFOs (with `chain_out`), and replaces barrel shifts with `SHL1`/`SHR1` — cutting standard cells to `~11k–15k` and freeing a `511.74 µm` vertical routing zone above all macros.
  3. **Fixed 2-Cycle Registered-Boundary SRAM Fetch + 2-Word Skid FIFO (`FETCH_IDLE/REFILL1/REFILL2/RUN`):** Models exact 2-cycle registered-in + registered-out SRAM latency plus a 2-word skid FIFO (`skid_occ + sram_ren + sram_rd_s1 <= 2`) sustaining full `60 MIPS` while ensuring zero dropped instructions under stalls.
  4. **Fixed Real-Silicon Host SPI Timing, Causal TX Delay & Bit-Packing Math:** Routed `HOST_MISO` directly from `pe_host_spi.miso_out_q` and capped Host SPI at `<= 5.0 MHz` (`f_clk/12`, `~30 ns` silicon read margin); replaced non-causal `-7` jitter with causal `0..15` delay on 5 active core outputs; fixed all 5 register/opcode overflows and 3 clean-room specs; and aligned USB FS/15 MHz SPI specs to Tiny Tapeout's `~10 ns` pad+mux round-trip.
  5. **Added Early 3× SRAM Dummy-Logic GDS Smoke Test (`T2.0`), Cross-Agent Clean-Room Isolation (`T2.5`), & Jan 10 Scope Cut-Line Gate.**

> [!NOTE]
> **Iterative Roadmap Policy:** The legacy v2.0 "Plan Invariance Rule" is retired. While v3.1 locks the baseline tapeout scope below, the plan stays open to verified post-S5 enhancements if all core gates (`T1.1`–`T6.2`) pass ahead of freeze with 100% correctness.

### 1.2 What Makes v3.1 State-of-the-Art (Unclaimed Competition White Space)
U-PLSE v3.1 positions the ASIC as a **60 MHz Dual-Core SRAM Protocol Workbench, Causal Margin/Fault Stress-Tester & On-Chip RLE Logic Analyzer**:
- **3 × Identical `RM_IHPSG13_1P_512x32` Foundry Macros (`6 KB` SRAM):** `512 × 32-bit` IMEM per core (`24-bit` ISA v3.1 + `[31:24]` `BRKPT`/`FAULT_ARM`/`TRACE_MARK`/parity tags) + `512 × 32-bit` 60 MHz RLE Edge-Timestamped Logic Analyzer (`16.67 ns` resolution).
- **Universal Composable Physical Layer:** 4-state loadable TX/RX Mealy FSMs + formal Z3/BFS compiler (`tools/linecode_verify.py`) + orthogonal `N=1..7` Bit-Stuffer/Destuffer (`plse_hold`) + signed-trim Edge-Resync RX CDR + HW `CRC-5/8/15/16/32` + generic `XBAR_OD_MASK[7:0]` & `PLSE_PAT_MATCH`.
- **Causal Margin/Fault Injector + Zero-Host `chain_out` Bridge:** Automated `-8..+7` cycle (`16.67 ns` step) receiver eye/shmoo testing and hostless dual-core protocol translation.
- **Independent Clean-Room & Adversarial Verification:** Cross-agent clean-room golden model (`clean_golden.py`), `sigrok-cli` decoders on GLS waveforms, SymbiYosys `mode prove` (`k-induction`), `>= 95%` RTL mutation kill rate, and a pre-committed blind `drand` post-freeze trial.

---

## 2. Roadmap Overview (6-Week Execution Sprint: Dec 08, 2026 → Jan 18, 2027)

```
[Baseline v2.0: M0–M5 + CI Alignment]  (DONE — Dec 08, 2026)
        │
        ▼
[S1: Baseline GDS Closure, Naming, 2-FF SPI CDC & 60 MHz Alignment]     (Dec 09 – Dec 11)
        │
        ▼
[S2: T2.0 3×SRAM Dummy GDS Smoke Test → 512×32 Integration & ISA v3.1] (Dec 12 – Dec 21)
        │
        ▼
[S3: 4-State U-PLSE FSM, RX CDR, Causal Fault Injector & 2 KB RLE LA]  (Dec 22 – Dec 30)
        │
        ▼
[S4: Clean-Room Golden, sigrok-cli, k-Induction, Mutation & Protocols]  (Dec 31 – Jan 07)
        │
        ▼
[S5: 60 MHz Final GDS/IR-Drop Sign-Off & Blind drand Post-Freeze Trial] (Jan 08 – Jan 13)
        │
        ▼
[S6: Browser Playground, Die Tour, RP2350 Demo & Honest Write-Up]       (Jan 14 – Jan 17)
        │
        ▼
[HARD FREEZE & SUBMISSION: January 18, 2027, 11:59 pm AoE]
```

---

## 3. Master Implementation Tracker

### 3.1 Completed Baseline (v2.0)

| ID | Milestone / Workstream | Deliverables | Status | Evidence / Notes |
| :---: | :--- | :--- | :---: | :--- |
| **M0–M3** | Assembler, Golden Sim & Core/U-PLSE v2.0 RTL | `pasm.py`, `sim_golden.py`, 7 RTL modules, 12 `.pasm` files, 20/20 diff suites | **DONE** | `test` CI (`48098694598`) green; 90.7% line / 93.8% branch Verilator coverage |
| **M4–M5** | Formal SVA, LibreLane CI & Initial Docs | `formal/pe_formal.sby` (`bitwuzla`), `gds.yaml`, `test.yaml`, `docs.yaml` | **DONE** | `test` & `docs` green; initial `gds` run `48004739093` surfaced post-RCX mux setup issue |

### 3.2 Active Enhancement Tracker (v3.1 Winning Roadmap)

| Task ID | Sprint | Workstream & Technical Scope | Key Files / Modules | Target Exit Gate | Status |
| :---: | :---: | :--- | :--- | :--- | :---: |
| **T1.1** | **S1** | Diagnose baseline `gds` CI (`48098694602`): improved `-5.945ns` → `43.61 MHz` slow (`92` setup, `0` hold, `50` slew, `2` cap); cancelled at 2h30m in `Magic.DRC` | `src/config.json`, `docs/TIMING_CLOSURE.md` | Root cause captured (`imem` 32:1 mux + DFF routing limits v2.0 to `43.6 MHz`; proves registered-`ir_q` SRAM need for `60 MHz`) | **DONE** |
| **T1.2** | **S1** | Rename `tt_um_top` → `tt_um_sandeep271958_uplse` & neutralize `info.yaml` pin names | `info.yaml`, `src/tt_um_sandeep271958_uplse.v`, `test/` | `tt_tool.py --check-docs` & precheck Pin/Check pass (`48544934522`, `48544934574`) | **DONE** |
| **T1.3** | **S1** | Add 2-FF CDC synchronizers (`cs_n`, `sclk`, `mosi`) & direct `miso_out_q` (`uo_out[0]`); spec SPI `<= 5.0 MHz` (`f_clk/12`) | `src/pe_host_spi.sv`, `src/pe_crossbar.sv` | Async/jittered SPI CDC (`48544934424`) & 20/20 GLS (`48544934574`) pass | **DONE** |
| **T1.4** | **S1** | Migrate clock `48 MHz` → **`60.0 MHz`** (`16.667 ns`) for RP2350 integer PLL parity | `info.yaml`, `src/config.json`, `src/constraint.sdc` | Closed **`65.12 MHz`** slow corner (`+1.31 ns` setup, `+0.105 ns` hold, `0` DRC/LVS) | **DONE** |
| **T1.5** | **S1** | Scrub all doc contradictions (`0x08`/`0x11`, 115200 div, `1-16` shift, `ihp-sg13cmos5l`, truthful README) & align PDN/CI | `README.md`, `docs/`, `src/config.json`, `test/Makefile`, `.github/workflows/gds.yaml` | Full green CI on `c920d92`: `test` 20/20 + SBY 9/9, `docs`, `gds`, `precheck` 10/10, `gl_test` 20/20 | **DONE** |
| **T2.0** | **S2** | **3× `512×32` SRAM Dummy-Logic GDS Smoke Test:** `43/43` DEF north pins clear of `x=[228.16, 722.72, 1217.28], y=3.78` (`0/104` blocked cols), `SramClassic` (`trim_sram_lef.py`) + `ExtendPowerStripes` + `_netgen.json` escape fix | `librelane_plugin_sram_pdn.py`, `trim_sram_lef.py`, `odb_stripes.py`, `src/pdn_cfg.tcl`, `src/sram_bb.v` (`s2/t20-sram-smoke` `277ea24`) | `gds` (`45m26s`), `IRDropReport` (`0.02%`, `100%` VPWR/VGND), KLayout DRC (`0`), Netgen LVS (`Circuits match uniquely`), `precheck` (`10/10` ✅, `6m1s`), `gl_test` (`3/3`, `34s`) **PASS** (`49022295334`) | **DONE** |
| **T2.1** | **S2** | Wire `test/sram_model/` IHP behavioral SRAM models into Verilator, Cocotb, and `gl_test` (`Makefile`) | `test/sram_model/`, `test/Makefile`, `test/test_sram_smoke.py`, `test/run_sram_smoke_verilator.py` (`s2/t20-sram-smoke` `277ea24`) | Behavioral (`cocotb-rtl` `3/3`, native `95` words, `49022295349`) & post-layout `gl_test` (`3/3`, `49022295334`) **PASS** | **DONE** |
| **T2.2** | **S2** | Upgrade `pe_core.sv` to **ISA v3.1 (`[23:0]` + `[31:24]` tags)** + 2-cycle Fetch FSM + **2-word Skid FIFO** (`64 FFs/core`) + `4×16` FIFOs | `src/pe_core.sv`, `src/pe_fifo.sv`, `src/pe_shifter.sv` | 60 MIPS seq/`.wrap` (`0` bubbles) & `DIV>=3` jumps; `skid_occ+sram_ren+sram_rd_s1<=2` proved | **PENDING** |
| **T2.3** | **S2** | Implement new opcodes (`ALU` w/ `SHL1`/`SHR1`/`CMP_EQ`, wrap-safe `TIME`, `CDR_SYNC`, `INJ_CTRL`, `TRACE_TRIG`) & `PUSH`-only `chain_out` | `src/pe_core.sv`, `src/pe_host_spi.sv` | Unified `0x00..0x3F` reg map & single `CMD 10` IMEM loader pass | **PENDING** |
| **T2.4** | **S2** | Upgrade `assembler/pasm.py` to ISA v3.1 (`512×32` + tags + static bubble analyzer) & update `test/sim_golden.py` | `assembler/pasm.py`, `test/sim_golden.py` | Clean assembly & cycle-accurate golden execution of ISA v3.1 | **PENDING** |
| **T2.5** | **S2** | **Clean-Room Cross-Agent Golden Model & Empirical AI Bug Ledger:** independent agent writes `clean_golden.py` strictly from `ARCHITECTURE.md` | `test/clean_golden.py`, `docs/AI_VERIFICATION_LOG.md` | 100k+ randomized ISA v3.1 cycles diffed vs RTL without reading `src/`; every bug caught logged | **PENDING** |
| **T3.1** | **S3** | Replace 7 fixed line modes in `pe_plse.sv` with **4-state TX & RX Mealy FSM LUTs (`256 FFs` total)** | `src/pe_plse.sv`, `src/pe_host_spi.sv` | Runs NRZ, NRZI, IEEE/Thomas/Diff Manch, BMC, Miller/MFM, RZ, MLT-3 via LUT loads | **PENDING** |
| **T3.2** | **S3** | Build Python Z3/BFS formal line-code compiler & drift-bound prover (`tools/linecode_verify.py`) | `tools/linecode_verify.py` | Proves TX→RX invertibility, derives RX LUT, computes max run $R_{\max}$ & drift bound | **PENDING** |
| **T3.3** | **S3** | Implement **Signed-Trim Edge-Resync RX CDR**, RX bit-destuffer, and hardware `CRC-5/8/15/16/32` | `src/pe_plse.sv`, `src/pe_core.sv` | Survives `>= ±2.5%` clock skew on long UART/USB LS/Manchester frames | **PENDING** |
| **T3.4** | **S3** | Generalize crossbar (`XBAR_OD_MASK[7:0]`, `PLSE_PAT_MATCH`), add **Causal Fault/Delay Injector** (`0..15`) & **2 KB RLE Trace LA** | `src/pe_crossbar.sv`, `src/pe_trace.sv`, `src/pe_plse.sv` | Shmoo `-8..+7` offsets + 512-entry 16-pin RLE trace readout verified | **PENDING** |
| **T4.1** | **S4** | Add independent **`sigrok-cli` VCD oracle** decoding RTL & GLS waveforms in CI | `test/test_sigrok.py`, `.github/workflows/test.yaml` | `sigrok-cli` decodes UART, SPI, I2C, USB, CAN, JTAG, 1-Wire, I2S with 0 errors | **PENDING** |
| **T4.2** | **S4** | Upgrade `formal/pe_formal.sby` to unbounded **k-induction (`mode prove`)** + `cover` + **4 planted-bug negative controls** | `formal/pe_formal.sby`, `formal/assertions.sv` | FIFO, stuffer/hold, 2-word Skid credit invariant, crossbar OD, Trace bounds `PASS`; 4/4 negative controls fail | **PENDING** |
| **T4.3** | **S4** | Build & run **RTL Mutation Testing** harness (`test/mutate.py`, 30+ single-line RTL faults) & update AI Bug Ledger | `test/mutate.py`, `docs/AI_VERIFICATION_LOG.md` | `>= 95%` mutant kill rate; surviving mutants audited & closed | **PENDING** |
| **T4.4** | **S4** | Build **Flagship Demo ("Zero-Host Inline MITM Protocol Fuzzer + Eye Shmoo")** + 12+ protocol suite + stock OpenOCD `remote_bitbang` interop | `assembler/programs/*.pasm`, `test/` | MITM `chain_out` + `-8..+7` jitter + fault + 2 KB LA + OpenOCD TCP-to-Cocotb bridge pass | **PENDING** |
| **T5.1** | **S5** | Harden final **60 MHz GDSII** (`ihp-sg13cmos5l`) across 3× `512×32` SRAM macros | `src/config.json`, `src/constraint.sdc`, `docs/TIMING_CLOSURE.md` | 0 KLayout DRC, 0 Netgen LVS, 0 Antenna, 0 MaxSlew/MaxCap, setup `>=+1.5ns`, hold `>=+0.25ns`, 100% IR-drop | **PENDING** |
| **T5.2** | **S5** | Run full **Post-Layout Gate-Level Simulation (`GATES=yes`)** + `sigrok-cli` on structural netlist | `.github/workflows/gds.yaml`, `test/` | 100% pass on `gl_test` structural netlist (`_udp.v` + SRAM behavioral models) | **PENDING** |
| **T5.3** | **S5** | Execute **Pre-Committed Blind `drand` Post-Freeze Protocol Trial** (zero RTL edits after freeze tag) | `docs/BLIND_TRIAL.md`, `assembler/programs/` | 3+ randomly drawn unseen protocols pass GLS + `sigrok-cli` via firmware/LUT only | **PENDING** |
| **T6.1** | **S6** | Ship **GitHub Pages Interactive Playground** (Pyodide/JS `pasm.py` + `clean_golden.py` + waveforms) & die viewer | `web/`, `.github/workflows/docs.yaml` | One-click browser firmware edit → assemble → live waveform & Trace LA exhibit | **PENDING** |
| **T6.2** | **S6** | Update RP2350 host scripts (`pico/`), annotated KLayout die plot + optional Metal4 art, and final honest write-up | `pico/`, `README.md`, `docs/info.md` | Linked CI run hashes, `"How AI Was Used & Verified"`, `"Known Limitations"` complete | **PENDING** |

---

## 4. Detailed Sprint Specifications & Exit Gates

### Sprint S1: Silicon Hygiene, Naming, 2-FF CDC & 60 MHz Clock Baseline (Dec 09 – Dec 11, 2026)
- **Deliverables:**
  1. Rename `tt_um_top` → `tt_um_sandeep271958_uplse` across `info.yaml`, RTL, `src/config.json`, `formal/`, and `test/`; neutralize protocol-biased pin labels in `info.yaml` (`PROTO_OUT[*]`, `PROTO_IO[*]`, `PROTO_IN[*]`).
  2. Refactor `src/pe_host_spi.sv` to pass `spi_cs_n`, `spi_sclk`, and `spi_mosi` through **2-FF metastability synchronizers** in the `clk` domain and drive `uo_out[0]` (`HOST_MISO`) directly from `miso_out_q` (bypassing crossbar re-registration), capping documented Host SPI speed at `<= f_clk / 12` (`5.0 MHz`) for `~30 ns` real-silicon read margin.
  3. Update `CLOCK_PERIOD` to `16.667 ns` (`60.0 MHz`, RP2350 parity).
  4. Resolve all documentation contradictions and replace premature STA claims in `README.md` with accurate current CI links.
- **Exit Gate:** All baseline workflows (`test`, `docs`, `gds` + `precheck` + `gl_test`) green.

### Sprint S2: 3× SRAM Floorplan Smoke Test (`T2.0`), 512×32 Integration & ISA v3.1 (Dec 12 – Dec 21, 2026)
- **Deliverables:**
  1. **T2.0 Physical De-Risking Gate (Dec 12–13):** Audited all 43 signal pins (`clk`, `ena`, `rst_n`, `ui_in[0:7]`, `uio_in[0:7]`, `uio_out[0:7]`, `uio_oe[0:7]`, `uo_out[0:7]`) in `tt_block_8x4_pgvdd.def` — all reside on the north edge (`x = 29.76..191.04 µm`, `y = 710.14 µm`). Placing Macro 0 at `x=14.60 µm` would sit beneath the north `Metal4` pins and block `44/104` SRAM power columns in `odb_stripes.py` (`clear()`), so all three `RM_IHPSG13_1P_512x32_c2_bm_bist` macros place cleanly right of the pin band at **`[228.16, 3.78]`**, **`[722.72, 3.78]`**, and **`[1217.28, 3.78]` (`FS`, `0/104` blocked columns, `0.005 µm` stripe error)** retaining LibreLane's `10 µm` macro halos (`PDN_VPITCH=44.96`, `PDN_VWIDTH=2.1`, `PDN_VSPACING=3.52`, `PDN_VOFFSET=6.15`, `PDN_MULTILAYER=false`); run `tt-gds-action` + `precheck` to prove `ExtendPowerStripes`, `100%` `irdrop.rpt`, `0` KLayout DRC, and `0` Netgen LVS *before* full RTL integration.
  2. Port IHP behavioral SRAM simulation models (`test/sram_model/`).
  3. Implement `pe_core.sv` **ISA v3.1 (`[23:0]` + `[31:24]` tags)**, 4-state Fetch FSM + **2-word Skid FIFO** (`64 FFs/core`), `ALU` (with `SHL1`/`SHR1`/`CMP_EQ`), wrap-safe `TIME`, `CDR_SYNC`, `INJ_CTRL`, `TRACE_TRIG`, `4×16` FIFOs, and `chain_out` bridge.
  4. Implement unified `0x00..0x3F` register map in `pe_host_spi.sv` (single `CMD 10` IMEM burst write path), upgrade `pasm.py`, and have an **isolated clean-room agent** write `test/clean_golden.py` strictly from `docs/ARCHITECTURE.md` (`T2.5`) while logging bugs in `docs/AI_VERIFICATION_LOG.md`.
- **Exit Gate:** `T2.0` GDS/IR-drop/DRC/LVS clean; 100k+ random ISA v3.1 cycles pass 100% differential check between RTL and `clean_golden.py`.

### Sprint S3: 4-State U-PLSE v3.1, Signed-Trim CDR, Causal Fault Injector & 2 KB RLE LA (Dec 22 – Dec 30, 2026)
- **Deliverables:**
  1. Refactor `pe_plse.sv` with **4-state TX/RX Mealy FSMs (`256 FFs` total)**, explicit TX/RX pipeline order (`CRC → Stuffer → FSM → Delay/Fault` & `Deglitch → CDR → FSM → Destuffer → CRC`), signed 7-bit trim RX CDR, **`CRC-5/8/15/16/32`** (`width_sel` enum), generic `PLSE_PAT_MATCH`, and **causal `0..15` TX delay-line Fault/Margin Injector** (`75 FFs/core` over active outputs only).
  2. Refactor `pe_crossbar.sv` (`XBAR_OD_MASK[7:0]`) and build `pe_trace.sv` (16-pin `trace_bus[15:0]` RLE LA backed by 3rd `512×32` SRAM with strict single-port arbitration).
  3. Build `tools/linecode_verify.py` (Z3/BFS TX→RX invertibility proofs, RX FSM auto-synthesis, max run-length $R_{\max}$, analytical CDR drift bounds).
- **Exit Gate:** Composable FSM + CDR + destuffer clears `>= ±2.5%` clock skew; causal `-8..+7` shmoo steps verified; 512-event RLE trace reconstructs cleanly.

### Sprint S4: Independent Oracles, Flagship MITM Demo, Formal Negative Controls & Mutation (Dec 31, 2026 – Jan 07, 2027)
- **Deliverables:** `sigrok-cli` decoders on RTL & GLS VCDs (`test_sigrok.py`), SymbiYosys `mode prove` k-induction + `cover` + **4 planted-bug negative controls**, RTL mutation testing (`test/mutate.py`, `>= 95%` kill rate across 30+ faults), **Flagship Zero-Host MITM Protocol Fuzzer + Eye Shmoo demo**, and unmodified stock **OpenOCD** (`adapter driver remote_bitbang` over a lightweight Python TCP-to-Cocotb SPI bridge) + USB LS enumeration interop.
- **Exit Gate:** Full `test` CI, formal + negative controls, flagship MITM demo, and mutation suite green.

### Sprint S5: 60 MHz Final GDS Sign-Off, Jan 10 Scope Gate & Blind `drand` Trial (Jan 08 – Jan 13, 2027)
- **Mandatory Jan 10 Scope Cut-Line Gate:**
  - **Non-Negotiable Core (Never Cut):** `3× 512×32` SRAM at `60 MHz` (`0` KLayout DRC/LVS/Antenna/MaxSlew/MaxCap, `100%` IR-drop), ISA v3.1, 4-state FSM + `linecode_verify.py`, CDR, Bit-Stuffer/Destuffer, CRC-32, Causal Fault Injector, 2 KB RLE LA, `clean_golden.py`, `sigrok-cli` on GLS, `k-induction` + negative controls, `>= 95%` mutation testing, flagship MITM demo, `drand` blind trial, honest docs + AI Bug Ledger.
  - **Cut Immediately on Jan 10 if Behind:** Metal4 die art, extra protocols `#13–#16` beyond the core 12, and non-essential web playground cosmetics.
- **Deliverables:** Final 60 MHz GDS (`0` KLayout DRC, `0` Netgen LVS, `0` Antenna, `0` MaxSlew/MaxCap, setup `>= +1.50 ns`, hold `>= +0.25 ns`, 100% IR-drop), full `GATES=yes` GLS + `sigrok-cli`, and pre-committed 12-protocol freeze + 3-protocol public `drand` firmware-only GLS validation (`docs/BLIND_TRIAL.md`).
- **Exit Gate:** `gds`, `precheck`, `gl_test`, and 3/3 blind post-freeze protocols pass on frozen RTL netlist.

### Sprint S6: Web Playground, RP2350 Host Suite & Final Submission (Jan 14 – Jan 17, 2027)
- **Deliverables:** GitHub Pages interactive playground (`web/`), annotated KLayout die render + optional Metal4 art, 60 MHz RP2350 C/MicroPython scripts (`pico/`, `<= 5.0 MHz` SPI) with Trace LA `.vcd` export and shmoo plotting, and truthful `README.md` / `docs/info.md` with `"How AI Was Used & Verified"` and `"Known Limitations"`.
- **Hard Freeze:** **January 18, 2027, 11:59 pm AoE** — zero commits after freeze; portal submission verified.

---

## 5. Risk Management Matrix (v3.1)

| Risk Event | Severity | Mitigation Strategy |
| :--- | :---: | :--- |
| **3× SRAM PDN / IR-drop / KLayout DRC surprises** | High | Execute **`T2.0` Dummy-Logic GDS Smoke Test** on Dec 12–13 before writing ISA v3.1 RTL, validating `ExtendPowerStripes`, `100%` `irdrop.rpt`, and KLayout DRC early. |
| **60 MHz routing congestion or hold violations on SRAM pins** | High | Keep standard cells lean (`~11k–15k` via 4-state FSM `256 FFs`, `4×16` FIFOs, `SHL1`/`SHR1`), register all SRAM inputs/outputs (`<= 0.02 pF << 0.064 pF` max load), and enforce `0.20/0.30 ns` hold margins for `0.34–0.64 ns` SRAM fast-corner hold. |
| **CI timeout > 150 min** | Medium | Using SRAM macros cuts standard cells by >2× and `RUN_MAGIC_DRC: 0` (per Tiny Tapeout CMOS5L SRAM flow) removes the 1h 12m Magic DRC bottleneck. |
| **Formal `k-induction` timeout on 512×32 SRAM** | Medium | Abstract `RM_IHPSG13_1P_512x32` under `` `ifdef FORMAL `` with symbolic memory/port invariants while keeping bit-exact IHP Verilog behavioral models in simulation & GLS. |
| **AI echo-chamber bugs across RTL & golden model** | High | Hard clean-room isolation (`T2.5`): `clean_golden.py` authored strictly from `ARCHITECTURE.md` without reading `src/`, backed by `sigrok-cli` independent decoders and `>= 95%` mutation testing. |
