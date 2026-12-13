# Implementation Plan & Live Tracker — U-PLSE v3.1 Protocol Workbench ASIC

**Competition:** Jane Street × Tiny Tapeout Protocol Emulator ASIC Competition  
**Target Silicon:** IHP 130nm CMOS5L (`ihp-sg13cmos5l`), Tiny Tapeout **8×4 Tiles** (`1724.16 × 710.64 µm`, core `1718.40 × 703.08 µm`)  
**Target Clock:** **60.0 MHz** (`16.667 ns`, matched to RP2350 demo board `120 MHz / 2` integer PLL)  
**Top Module:** `tt_um_sandeep271958_uplse` *(migrated from baseline `tt_um_top` in S1)*  
**Target Shuttle:** March 2027 Tiny Tapeout CMOS5L Shuttle (`ttihp27a`)  
**Hard Submission Deadline:** **January 18, 2027, 11:59 pm AoE** *(36 days remaining from Dec 13, 2026)*  
**Author:** Mourya Sai Sandeep (Silicon Engineer — Physical Design)

---

## 1. Strategic Pivot: Baseline v2.0 → Winning v3.1 Architecture

### 1.1 Why v2.0 Was Upgraded (and Hardened by Dec 13 Principal Audit)
Following the December 8, 2026 competitive/physical review and the **December 13, 2026 Principal Judge & Tape-Out Audit**:
- **v2.0 Gaps Identified:** `32×18` DFF instruction arrays capped programs at 32 instructions and caused Metal3 84% congestion / `-5.945 ns` post-RCX setup failures (`48004739093`); hardcoded 7-mode `LINE_MODE`, fixed `OD_I2C`/`OD_CAN` pins, and fixed `uio[2:3]` `se0_detect` hurt post-fab generality; missing RX line-decoder, RX destuffer, RX CRC (`crc_dir=1` unimplemented), and RX CDR caused severe TX/RX asymmetry; `pe_host_spi` lacked 2-FF CDC (fixed in S1); `48 MHz` misaligned with 60 MHz RP2350 (fixed in S1); `tt_um_top` violated Tiny Tapeout naming (fixed in S1); and formal/testbenches had shallow BMC (`top_bmc` depth 5), tautological SVA (`pc_out < 32`), weak USB/UART/SPI assertions, and shared-author golden echo-chamber risk.
- **v3.0 → v3.1 Surgical Refinements (Dec 8) + Dec 13 Course Corrections:**
  1. **Trimmed 16-state FSM (`1,408 FFs`) → Lean 4-state TX/RX Mealy FSM (`256 FFs` total)** composed orthogonally with the hardware Bit-Stuffer/Destuffer (`N=1..7` + `plse_hold`), slashing FF/mux congestion by `82%` with full post-fab line-code generality.
  2. **Standardized All 3 Macros on Identical `RM_IHPSG13_1P_512x32_c2_bm_bist` (`416.64 × 191.34 µm`):** Keeps `512 × 32` IMEM per core plus a `512`-entry (`2 KB`) RLE Logic Analyzer, drops DMA Replay mode, keeps 4-word FIFOs (with `chain_out`), and replaces barrel shifts with `SHL1`/`SHR1` — cutting standard cells to `~11k–15k` and freeing a `511.74 µm` vertical routing zone above all macros.
  3. **Fixed 2-Cycle Registered-Boundary SRAM Fetch + 2-Word Skid FIFO (`FETCH_IDLE/REFILL1/REFILL2/RUN`):** Models exact 2-cycle registered-in + registered-out SRAM latency plus a 2-word skid FIFO (`skid_occ + sram_ren + sram_rd_s1 <= 2`, proved via SVA in S2) sustaining full `60 MIPS` while ensuring zero dropped instructions under stalls.
  4. **Dec 13 Silicon-Hygiene Corrections (`T2.2a`):** Add mandatory **2-FF metastability synchronizers** on external protocol inputs (`ui_in[7:3]`, `uio_in[7:0]`, bypassed only in internal loopback); add a **2-FF reset-release synchronizer (`rst_sync_n`)** so `set_false_path` no longer leaves synchronous reset release skewed across 60 MHz silicon; fix `ena == 0` gating on `host_tx_push`/`host_rx_pop`/`imem_wr_en`/`core*_sw_rst` **and gate every SRAM macro's `.A_MEN(sram_men_q & ena)`** (preventing repeated writes if `ena` drops while `men_q`/`wen_q` freeze); clear the `25` max-slew / `15` max-cap SRAM pin warnings from `T2.0` via near-macro registered `A_DOUT` capture flops; and re-enable/enforce zero `PDN` and `Magic overlap` violations in CI.
  5. **Dec 13 Schedule & Physical-Reality De-Risking:** Eliminated the 26-day physical blind spot by inserting **two mandatory real-RTL + SRAM GDS checkpoints** (`T2.6` on Dec 21 and `T3.5` on Dec 31); pulled **Hard RTL Feature Freeze forward to Jan 3** and **PnR/GLS Freeze to Jan 11**; **cut** low-ROI schedule traps (Pyodide browser playground, Metal4 die art); **gated** heavy 16-tap crossbar TX delay-line shmoo muxes (`150 FFs` + 16:1 pad-boundary muxes) behind a strict Dec 29 timing gate while retaining lightweight deterministic fault triggers (`flip_next_bit`, `skip_stuff`, `corrupt_crc`); moved OpenOCD TCP bridge to post-core stretch; and reserved **5 full days (Jan 13–17)** for real RP2350 demo-board/Pmod docs, public repo + live Tiny Tapeout `viewer`, and a Jane Street-grade write-up.

> [!NOTE]
> **Iterative Roadmap Policy:** The legacy v2.0 "Plan Invariance Rule" is retired. Every remaining sprint is strictly gated by physical closure (GDS/STA/precheck/GLS) and independent verification exits. Cut items stay cut unless all non-negotiable gates clear early with margin.

### 1.2 What Makes v3.1 State-of-the-Art (Unclaimed Competition White Space)
U-PLSE v3.1 positions the ASIC as a **60 MHz Dual-Core SRAM Protocol Workbench, Deterministic Fault Stress-Tester & On-Chip RLE Logic Analyzer**:
- **3 × Identical `RM_IHPSG13_1P_512x32` Foundry Macros (`6 KB` SRAM):** `512 × 32-bit` IMEM per core (`24-bit` ISA v3.1 + `[31:24]` `BRKPT`/`FAULT_ARM`/`TRACE_MARK`/parity tags) + `512 × 32-bit` 60 MHz RLE Edge-Timestamped Logic Analyzer (`16.67 ns` resolution).
- **Universal Composable Physical Layer (Symmetric TX + RX):** 4-state loadable TX/RX Mealy FSMs + formal Z3/BFS compiler (`tools/linecode_verify.py`) + orthogonal `N=1..7` Bit-Stuffer & **RX Bit-Destuffer** (`plse_hold`) + signed-trim Edge-Resync RX CDR + **TX & RX** HW `CRC-5/8/15/16/32` + generic `XBAR_OD_MASK[7:0]` & `PLSE_PAT_MATCH`.
- **Zero-Host `chain_out` Bridge & Deterministic Fault Injection:** Hostless dual-core protocol translation/MITM with bit-flip/stuff-skip/CRC-corrupt triggers and live 2 KB RLE trace capture (plus software-timed phase/margin sweeps; 16-tap HW delay pipe gated on Dec 29 slack).
- **Independent Clean-Room & Adversarial Verification:** Cross-agent clean-room golden model (`clean_golden.py`), `sigrok-cli` independent decoders on **post-layout GLS VCDs** across true 60 MHz bit rates, unbounded SymbiYosys `mode prove` (`k-induction`) + 4 planted-bug negative controls, `>= 95%` RTL mutation kill rate, uninitialized-SRAM power-down reload tests, and a pre-committed blind `drand` post-freeze trial.

---

## 2. Roadmap Overview (Corrected 36-Day Execution Sprint: Dec 13, 2026 → Jan 18, 2027)

```
[Baseline v2.0: M0–M5 + CI Alignment]                                       (DONE — Dec 08, 2026)
        │
        ▼
[S1: 65.12 MHz Baseline GDS, Naming, 2-FF SPI CDC & 10/10 Precheck]         (DONE — Dec 10, 2026)
        │
        ▼
[S2: T2.0/T2.1 (DONE) → Merge SRAM + Sync/Reset Fix → ISA v3.1 → GDS CP#1]  (Dec 13 – Dec 21)
        │
        ▼
[S3: 4-State TX/RX FSM, Z3 Compiler, CDR, CRC-32, 2 KB RLE LA → GDS CP#2]   (Dec 22 – Dec 31)
        │
        ▼
[S4: Real-Rate Tests, sigrok-cli, Unbounded Formal+NegCtrl, Mutation, MITM] (Jan 01 – Jan 07)
     ▲── HARD RTL FEATURE FREEZE: Jan 03, 2027 (23:59 AoE) [v3.1-rtl-freeze]
        │
        ▼
[S5: Jan 09 Cut-Line → Final 60 MHz GDS/Precheck/GLS → Blind drand Trial]   (Jan 08 – Jan 12)
     ▲── HARD PnR/GDS/GLS FREEZE: Jan 11, 2027 (23:59 AoE) [v3.1-silicon-freeze]
        │
        ▼
[S6: RP2350 Carrier & Pmod Kit, Public Repo/Viewer & Jane Street Write-Up]  (Jan 13 – Jan 17)
        │
        ▼
[HARD SUBMISSION FREEZE: January 18, 2027, 11:59 pm AoE]
```

---

## 3. Master Implementation Tracker

### 3.1 Completed Baseline (v2.0)

| ID | Milestone / Workstream | Deliverables | Status | Evidence / Notes |
| :---: | :--- | :--- | :---: | :--- |
| **M0–M3** | Assembler, Golden Sim & Core/U-PLSE v2.0 RTL | `pasm.py`, `sim_golden.py`, 7 RTL modules, 12 `.pasm` files, 20/20 diff suites | **DONE** | `test` CI (`48098694598`) green; 90.7% line / 93.8% branch Verilator coverage |
| **M4–M5** | Formal SVA, LibreLane CI & Initial Docs | `formal/pe_formal.sby` (`bitwuzla`), `gds.yaml`, `test.yaml`, `docs.yaml` | **DONE** | `test` & `docs` green; initial `gds` run `48004739093` surfaced post-RCX mux setup issue |

### 3.2 Active Enhancement Tracker (v3.1 Winning Roadmap — Re-Sequenced Dec 13)

| Task ID | Sprint | Dates | Workstream & Technical Scope | Key Files / Modules | Definition of Done / Exit Gate | Status |
| :---: | :---: | :---: | :--- | :--- | :--- | :---: |
| **T1.1** | **S1** | Dec 09 | Diagnose baseline `gds` CI (`48098694602`): improved `-5.945ns` → `43.61 MHz` slow (`92` setup, `0` hold, `50` slew, `2` cap); cancelled at 2h30m in `Magic.DRC` | `src/config.json`, `docs/TIMING_CLOSURE.md` | Root cause captured (`imem` 32:1 mux + DFF routing limits v2.0 to `43.6 MHz`; proves registered-`ir_q` SRAM need for `60 MHz`) | **DONE** |
| **T1.2** | **S1** | Dec 09 | Rename `tt_um_top` → `tt_um_sandeep271958_uplse` & neutralize `info.yaml` pin names | `info.yaml`, `src/tt_um_sandeep271958_uplse.v`, `test/` | `tt_tool.py --check-docs` & precheck Pin/Check pass (`48544934522`, `48544934574`) | **DONE** |
| **T1.3** | **S1** | Dec 09 | Add 2-FF CDC synchronizers (`cs_n`, `sclk`, `mosi`) & direct `miso_out_q` (`uo_out[0]`); spec SPI `<= 5.0 MHz` (`f_clk/12`) | `src/pe_host_spi.sv`, `src/pe_crossbar.sv` | Async/jittered SPI CDC (`48544934424`) & 20/20 GLS (`48544934574`) pass | **DONE** |
| **T1.4** | **S1** | Dec 10 | Migrate clock `48 MHz` → **`60.0 MHz`** (`16.667 ns`) for RP2350 integer PLL parity | `info.yaml`, `src/config.json`, `src/constraint.sdc` | Closed **`65.12 MHz`** slow corner (`+1.31 ns` setup, `+0.105 ns` hold, `0` DRC/LVS) | **DONE** |
| **T1.5** | **S1** | Dec 10 | Scrub all doc contradictions (`0x08`/`0x11`, 115200 div, `1-16` shift, `ihp-sg13cmos5l`, truthful README) & align PDN/CI | `README.md`, `docs/`, `src/config.json`, `test/Makefile`, `.github/workflows/gds.yaml` | Full green CI on `c920d92`: `test` 20/20 + SBY 9/9, `docs`, `gds`, `precheck` 10/10, `gl_test` 20/20 | **DONE** |
| **T2.0** | **S2** | Dec 12–13 | **3× `512×32` SRAM Dummy-Logic GDS Smoke Test:** `43/43` DEF north pins clear of `x=[228.16, 722.72, 1217.28], y=3.78` (`0/104` blocked cols), `SramClassic` (`trim_sram_lef.py`) + `ExtendPowerStripes` + `_netgen.json` escape fix | `librelane_plugin_sram_pdn.py`, `trim_sram_lef.py`, `odb_stripes.py`, `src/pdn_cfg.tcl`, `src/sram_bb.v` (`s2/t20-sram-smoke` `277ea24`) | `gds` (`45m26s`), `IRDropReport` (`0.02%`, `100%` VPWR/VGND), KLayout DRC (`0`), Netgen LVS (`Circuits match uniquely`), `precheck` (`10/10` ✅, `6m1s`), `gl_test` (`3/3`, `34s`) **PASS** (`49022295334`) | **DONE** |
| **T2.1** | **S2** | Dec 12–13 | Wire `test/sram_model/` IHP behavioral SRAM models into Verilator, Cocotb, and `gl_test` (`Makefile`) | `test/sram_model/`, `test/Makefile`, `test/test_sram_smoke.py`, `test/run_sram_smoke_verilator.py` (`s2/t20-sram-smoke` `277ea24`) | Behavioral (`cocotb-rtl` `3/3`, native `95` words, `49022295349`) & post-layout `gl_test` (`3/3`, `34s`, `49022295334`) **PASS** | **DONE** |
| **T2.2a** | **S2** | Dec 13–14 | **Merge SRAM Chassis + Real-Silicon Hygiene Fixes:** merge `s2/t20-sram-smoke` PDN/SRAM tooling into `main`; add **2-FF input synchronizers** on external `ui_in[7:3]`/`uio_in[7:0]` (bypassed on loopback); add **2-FF reset-release synchronizer (`rst_sync_n`)** and scope `set_false_path` strictly to sync input; fix `ena==0` gating on `host_tx_push`/`host_rx_pop`/`imem_wr_en`/`core*_sw_rst` **and gate SRAM `.A_MEN(sram_men_q & ena)`**; fix `test_sram_smoke.py` clock to `16.666 ns` (60 MHz); add strict CI signoff metrics check (re-enable/enforce `0` PDN violations, `0` Magic overlaps, `0` max-slew/max-cap) | `librelane_plugin_sram_pdn.py`, `odb_stripes.py`, `trim_sram_lef.py`, `src/pdn_cfg.tcl`, `src/sram_bb.v`, `src/tt_um_sandeep271958_uplse.v`, `src/pe_host_spi.sv`, `src/pe_core.sv`, `src/constraint.sdc`, `src/config.json`, `tools/check_gds_signoff.py` | Verilator `-Wall` clean; `ena==0` freeze stress test & async reset-deassert test pass (`21/21` Verilator diff); `sram_model/` compiles on `main` | **DONE** |
| **T2.2b** | **S2** | Dec 13–17 | Implement `pe_fetch.sv` (4-state 2-cycle SRAM fetch + **2-word Skid FIFO**) & `pe_core_v31.sv` (**ISA v3.1 `[23:0]` + `[31:24]` tags** + all 13 opcodes) + **unbounded SBY `mode prove`** of Skid credit law (`skid_occ + sram_ren + sram_rd_s1 == 2`) (`s2/v31-sram-core`) | `src/pe_fetch.sv`, `src/pe_core_v31.sv`, `formal/pe_fetch_tb.sv`, `formal/pe_fetch.sby`, `test/test_t22b_fetch_core.py` | 60 MIPS `.wrap` (`0` bubbles), 10-case bubble matrix, 11.5k random stalls/EXECs w/ real IHP `512×32` SRAM (`4/4`) PASS; SBY `fetch_prove` (`mode prove` k-induction) & `fetch_cover` PASS (`test` CI `49114394755`) | **DONE** |
| **T2.3** | **S2** | Dec 17–18 | Implement ISA v3.1 opcodes (`ALU` w/ `SHL1`/`SHR1`/`CMP_EQ`, wrap-safe `TIME`, `CDR_SYNC`, lightweight `FAULT_CTRL` [`flip_next_bit`/`skip_stuff`/`corrupt_crc`], `TRACE_TRIG`), `PUSH`-only `chain_out` bridge, and unified `0x00..0x3F` register map in `pe_host_spi.sv` (retire dead `xbar_pin_map`/`IRQ_LP` or wire cleanly; single `CMD 10` 4-byte IMEM loader; `CMD 11` streaming) | `src/pe_core.sv`, `src/pe_host_spi.sv`, `src/pe_crossbar.sv`, `src/tt_um_sandeep271958_uplse.v`, `test/test_t23_top_v31.py` | Complete `0x00..0x3F` R/W sweep, `CMD 10` 512×32 burst SRAM load (Core0+Core1), `PUSH(chain=1)` zero-host bridge, `BRKPT`+`dbg_step`, parity error, generic `XBAR_OD_MASK`, `u_sram_trace` read/`CMD 11` stream/`0xDEAD_BEEF`, & `ena==0`/async `rst_n` (`8/8`) PASS | **DONE** |
| **T2.4** | **S2** | Dec 18–19 | Upgrade `assembler/pasm.py` to ISA v3.1 (`512×32` + tags + static bubble/timing analyzer), update `test/sim_golden.py`, and port baseline `.pasm` programs | `assembler/pasm.py`, `assembler/programs/*.pasm`, `test/sim_golden.py`, `test/test_golden.py` | Clean assembly, bubble warnings, & bit-exact golden execution of ISA v3.1; `test_golden.py` 100% green | **PENDING** |
| **T2.5** | **S2** | Dec 19–20 | **Clean-Room Cross-Agent Golden Model & Empirical AI Bug Ledger:** isolated agent writes `test/clean_golden.py` strictly from `docs/ARCHITECTURE.md` (no reading `src/`); add **uninitialized SRAM (`X`) + deselection reload** test | `test/clean_golden.py`, `docs/AI_VERIFICATION_LOG.md`, `test/test_core.py` | 100k+ randomized ISA v3.1 cycles diffed RTL vs `clean_golden.py` with 0 mismatches; SRAM X-init & reload pass; every caught bug logged | **PENDING** |
| **T2.6** | **S2** | Dec 20–21 | **Physical Reality Checkpoint #1 (Real ISA v3.1 Core + 3× SRAM GDS/STA/Precheck):** harden full S2 RTL (`2× IMEM SRAM` active + `u_sram_trace` wired/stubbed) via `gds.yaml` | `src/config.json`, `src/constraint.sdc`, `src/constraint_pnr.sdc`, `docs/TIMING_CLOSURE.md` | **Hard Gate:** `>= 60.0 MHz` slow setup (`>= +0.5 ns`), fast hold `>= +0.15 ns`, **`0` SRAM max-slew / `0` max-cap**, `0` KLayout DRC, `0` Netgen LVS, `100%` IR-drop, `10/10` `precheck`, `gl_test` PASS | **PENDING** |
| **T3.1** | **S3** | Dec 22–24 | Replace 7 fixed line modes in `pe_plse.sv` with **4-state TX & RX Mealy FSM LUTs (`256 FFs` total)** (`PLSE_FSM_PORT`) composed orthogonally with `N=1..7` stuffer/destuffer | `src/pe_plse.sv`, `src/pe_host_spi.sv` | Runs NRZ, NRZI, IEEE/Thomas/Diff Manch, BMC, Miller/MFM, RZ, MLT-3 (TX **and** RX decode) strictly via LUT loads | **PENDING** |
| **T3.2** | **S3** | Dec 24–25 | Build Python Z3/BFS formal line-code compiler & drift-bound prover (`tools/linecode_verify.py`) | `tools/linecode_verify.py`, `test/test_linecode_verify.py` | Proves TX→RX invertibility, auto-synthesizes 16-entry RX LUT from 8-entry TX LUT, outputs $R_{\max}$ & analytical CDR drift bound | **PENDING** |
| **T3.3** | **S3** | Dec 25–27 | Implement **Signed-Trim Edge-Resync RX CDR**, **RX Bit-Destuffer**, and **TX + RX hardware `CRC-5/8/15/16/32`** (fixing v2.0's missing RX CRC path) | `src/pe_plse.sv`, `src/pe_core.sv`, `test/test_plse.py` | Survives `>= ±2.5%` clock skew on long UART, USB LS (real RX NRZI+destuff+CRC-16!), and Manchester frames; RX CRC verified across all 5 widths | **PENDING** |
| **T3.4** | **S3** | Dec 27–29 | Generalize crossbar (`XBAR_OD_MASK[7:0]` replacing `OD_I2C`/`OD_CAN`, `PLSE_PAT_MATCH` replacing fixed `uio[2:3]` `se0_detect`), build **2 KB RLE Trace LA (`pe_trace.sv`)** on `u_sram_trace` w/ single-port arbitration, and wire lightweight deterministic Fault Triggers (`invert_1_bit`/`skip_stuff`/`corrupt_crc`). *(16-tap HW delay pipe gated on Dec 29 slack)* | `src/pe_crossbar.sv`, `src/pe_trace.sv`, `src/pe_plse.sv` | Zero hardcoded protocol pins remain; 512-event 16-pin RLE trace exports valid `.vcd`; deterministic fault triggers verified; `clean_golden.py` synced | **PENDING** |
| **T3.5** | **S3** | Dec 30–31 | **Physical Reality Checkpoint #2 (Feature-Complete v3.1 3× SRAM GDS/STA/Precheck/GLS):** harden full v3.1 RTL before verification sprint | `src/config.json`, `src/constraint*.sdc`, `docs/TIMING_CLOSURE.md` | **Hard Gate:** `>= 60.0 MHz` slow corner (`>= +1.0 ns` setup, `>= +0.20 ns` hold), `0` max-slew/max-cap/DRC/LVS/Antenna/IR-drop, `10/10` `precheck`, `gl_test` PASS | **PENDING** |
| **T4.1** | **S4** | Jan 01–02 | **Real 60 MHz Protocol Regressions + Independent `sigrok-cli` VCD Oracle:** upgrade weak assertions (`test_core.py`, `test_usb.py`, `test_plse.py`), run true 60 MHz dividers (`115200` UART, `1.5 Mbps` USB LS full RX+TX decode, `10 Mbps` 10BASE-T, `1 Mbps` CAN w/ wire CRC-15), add `±2.5%` CDR skew & power-down reload tests, and decode RTL & GLS VCDs via `sigrok-cli` in CI | `test/test_sigrok.py`, `test/test_*.py`, `.github/workflows/test.yaml` | `sigrok-cli` decodes UART, SPI, I2C, USB LS, CAN, JTAG, 1-Wire, I2S with 0 errors; zero weak/vacuous assertions remain | **PENDING** |
| **T4.2** | **S4** | Jan 02–03 | **Real Unbounded Formal Verification (`k-induction`) + 4 Planted-Bug Negative Controls:** remove tautological SVA (`pc_out < 32`, stall echo, `cover(irq==0)`); prove unbounded `mode prove` invariants (FIFO data/bounds, Skid credit, PLSE wire run-length + hold, Shifter counts, SPI 2-FF CDC + `ena` safety, `XBAR_OD_MASK`, `pe_trace` SRAM mutex); run 4 negative controls in CI | `formal/pe_formal.sby`, `formal/assertions.sv`, `formal/run_neg_controls.py`, `.github/workflows/test.yaml` | All `mode prove` & meaningful `cover` (`skid==2`, `la_full`, `BRKPT`, `irq!=0`) `PASS`; **4/4** planted-bug negative controls fail as expected | **PENDING** |
| **FREEZE-1** | **S4** | **Jan 03** | **🔒 HARD RTL FEATURE FREEZE (`v3.1-rtl-freeze`) & Pre-Commit Blind Protocol Pool:** commit candidate unseen protocol pool (`docs/BLIND_TRIAL.md`) before freeze; zero new RTL features after Jan 3 | `docs/BLIND_TRIAL.md`, git tag `v3.1-rtl-freeze` | Tag pushed; candidate unseen protocol list hashed/committed on `main` | **PENDING** |
| **T4.3** | **S4** | Jan 04–05 | Build & run **RTL Mutation Testing** (`test/mutate.py`, 30+ single-line RTL faults across all 7 modules) & update Empirical AI Bug Ledger | `test/mutate.py`, `docs/AI_VERIFICATION_LOG.md` | **`>= 95%`** mutant kill rate; every surviving mutant audited, justified, or closed with a targeted test/SVA | **PENDING** |
| **T4.4** | **S4** | Jan 05–07 | Build **Flagship Demo ("Zero-Host Inline MITM Protocol Translator + Fault Injector + 2 KB RLE Trace LA")** + complete **12-protocol suite** (UART, SPI M/S, I2C Ctrl/Targ, USB LS TX/RX, 10BASE-T TX/RX, CAN 2.0B TX/RX, SWD, JTAG, 1-Wire, I2S, PS/2, Miller/BMC). *(OpenOCD TCP bridge: stretch ONLY if ahead on Jan 6)* | `assembler/programs/*.pasm`, `test/test_flagship_mitm.py`, `test/` | MITM `chain_out` + deterministic fault + 2 KB LA `.vcd` export decoded by `sigrok-cli` + all 12 protocols green in CI | **PENDING** |
| **T5.1** | **S5** | Jan 08–10 | **Jan 09 Scope Cut-Line + Final 60.0 MHz GDSII Sign-Off** (`ihp-sg13cmos5l`) across `3× 512×32` SRAM with zero suppressed DRC/PDN/overlap flags | `src/config.json`, `src/constraint*.sdc`, `docs/TIMING_CLOSURE.md` | `0` KLayout DRC, `0` Netgen LVS, `0` Antenna, `0` Magic overlaps, `0` MaxSlew/MaxCap, slow setup `>= +1.50 ns`, fast hold `>= +0.25 ns`, `100%` IR-drop, `10/10` `precheck` | **PENDING** |
| **T5.2** | **S5** | Jan 10–11 | **Final Post-Layout Gate-Level Simulation (`GATES=yes SIM=icarus`) + `sigrok-cli` on Frozen Structural Netlist** (incl. SRAM X-init reload & honest cycle-budget disclosure) | `.github/workflows/gds.yaml`, `test/Makefile`, `test/` | 100% pass on `gl_test` (`_udp.v` + IHP SRAM models) + `sigrok-cli` decodes GLS VCDs cleanly | **PENDING** |
| **FREEZE-2** | **S5** | **Jan 11** | **🔒 HARD PnR / GDS / GLS FREEZE (`v3.1-silicon-freeze`):** zero RTL, SDC, PDN, or GDS edits after this tag | git tag `v3.1-silicon-freeze` | Green CI run IDs locked for `gds`, `precheck`, `gl_test`, `test`, `docs` | **PENDING** |
| **T5.3** | **S5** | Jan 11–12 | **Execute Pre-Committed Blind `drand` Post-Freeze Protocol Trial:** draw 3 unseen protocols from public `drand` round after `v3.1-silicon-freeze`; implement via `.pasm` + 4-state FSM LUTs ONLY (zero RTL edits) | `docs/BLIND_TRIAL.md`, `assembler/programs/blind_*.pasm`, `test/test_blind_trial.py` | 3/3 randomly drawn unseen protocols pass **frozen post-layout GLS + `sigrok-cli`** with verifiable `drand` randomness beacon proof | **PENDING** |
| **T6.1** | **S6** | Jan 13–14 | **Real RP2350 Tiny Tapeout Demo Board Bring-Up Kit & Pmod Hardware Docs:** fix TT carrier vs. standalone Pico pin mapping, add `CS_N` 2-FF CDC setup guard delay (`pico_host.c`/`.py`), document power-down/deselection reload flow, add Trace LA `.vcd` exporter + concrete Pmod schematics/BOM (I2C pull-ups, USB LS `D-` 1.5 kΩ, CAN/10BASE-T Pmods) | `pico/pico_host.c`, `pico/pico_harness.py`, `pico/pin_mapping.md`, `docs/PMOD_HARDWARE.md` | Accurate onboard TT RP2350 & external Pico wiring, reload sequence verified in sim, Pmod BOM/electrical limits complete | **PENDING** |
| **T6.2** | **S6** | Jan 14–16 | **Jane Street-Grade Technical Write-Up & Full Workspace Consistency Scrub:** annotated KLayout die plot + architecture trade-offs + unplanned-protocol (`drand`) exhibit + verification deep-dive (clean-room, `sigrok-cli`, `k-induction`+neg controls, `>=95%` mutation) + honest `"How AI Was Used & Verified"` + `"Known Limitations"`; align `README.md`, `docs/info.md`, `docs/ARCHITECTURE.md`, `info.yaml` (`discord`), and `Artifacts/` | `README.md`, `docs/info.md`, `docs/ARCHITECTURE.md`, `docs/AI_VERIFICATION_LOG.md`, `info.yaml` | Zero doc-vs-RTL contradictions; every metric backed by live CI run link; `tt_tool.py --check-docs` PASS | **PENDING** |
| **T6.3** | **S6** | Jan 16–17 | **Public Repository Release, Live Tiny Tapeout `viewer` Pages Check & Final Submission Verification:** flip repo to public (Apache 2.0), enable GitHub Pages so `tt-gds-action/viewer` deploys interactive GDS viewer, run final clean CI + fresh-clone reproducibility test, submit via official portal | `.github/workflows/gds.yaml`, GitHub repo settings | Public repo live; `test`, `docs`, `gds`, `precheck`, `gl_test`, and `viewer` 100% green; submission confirmed before Jan 18 freeze | **PENDING** |

---

## 4. Detailed Sprint Specifications & Exit Gates

### Sprint S1: Silicon Hygiene, Naming, 2-FF CDC & 60 MHz Clock Baseline (Dec 09 – Dec 11, 2026 — DONE)
- **Deliverables:**
  1. Rename `tt_um_top` → `tt_um_sandeep271958_uplse` across `info.yaml`, RTL, `src/config.json`, `formal/`, and `test/`; neutralize protocol-biased pin labels in `info.yaml` (`PROTO_OUT[*]`, `PROTO_IO[*]`, `PROTO_IN[*]`).
  2. Refactor `src/pe_host_spi.sv` to pass `spi_cs_n`, `spi_sclk`, and `spi_mosi` through **2-FF metastability synchronizers** in the `clk` domain and drive `uo_out[0]` (`HOST_MISO`) directly from `miso_out_q` (bypassing crossbar re-registration), capping documented Host SPI speed at `<= f_clk / 12` (`5.0 MHz`) for `~30 ns` real-silicon read margin.
  3. Update `CLOCK_PERIOD` to `16.667 ns` (`60.0 MHz`, RP2350 parity).
  4. Resolve all documentation contradictions and replace premature STA claims in `README.md` with accurate current CI links.
- **Exit Gate (PASSED on `c920d92`):** All baseline workflows (`test`, `docs`, `gds` `65.12 MHz` + `precheck` `10/10` + `gl_test` `20/20`) green.

### Sprint S2: 3× SRAM Chassis Merge, Silicon Hygiene, ISA v3.1 & GDS Checkpoint #1 (Dec 12 – Dec 21, 2026)
- **Deliverables:**
  1. **T2.0 & T2.1 Physical De-Risking Gates (DONE Dec 13, Run `49022295334`):** Proved all three `RM_IHPSG13_1P_512x32_c2_bm_bist` macros at `[228.16, 3.78]`, `[722.72, 3.78]`, `[1217.28, 3.78]` (`FS`, `0/104` pin-blocked cols) with `SramClassic` + `ExtendPowerStripes` + `_netgen.json` fix pass `gds` (`45m26s`), `IRDropReport` (`0.02%`, `100%` VPWR/VGND), `0` KLayout DRC, Netgen LVS, `10/10` `precheck`, and `gl_test`.
  2. **T2.2a Immediate Course-Correction (Dec 13–14):** Merge `s2/t20-sram-smoke` PDN/SRAM infrastructure onto `main`; add **2-FF metastability synchronizers** on external `ui_in[7:3]`/`uio_in[7:0]` (loopback-bypassable) and a **2-FF reset-release synchronizer (`rst_sync_n`)** replacing blanket `set_false_path -from [get_ports rst_n]`; gate `host_tx_push`/`host_rx_pop`/`imem_wr_en`/`core*_sw_rst` and every SRAM macro's `.A_MEN(sram_men_q & ena)` cleanly on `ena`; align `test_sram_smoke.py` to `60 MHz`; enforce zero PDN/overlap/slew/cap warnings in CI.
  3. **T2.2b–T2.4 ISA v3.1 + SRAM Fetch Core & Toolchain (Dec 14–19):** Implement `pe_core.sv` **ISA v3.1 (`[23:0]` + `[31:24]` tags)**, 4-state 2-cycle Fetch FSM + **2-word Skid FIFO** (`64 FFs/core`), near-macro registered `A_DOUT` capture flops (clearing the `T2.0` `25` slew / `15` cap warnings), `ALU` (`SHL1`/`SHR1`/`CMP_EQ`), wrap-safe `TIME`, `CDR_SYNC`, lightweight `FAULT_CTRL`, `TRACE_TRIG`, `4×16` FIFOs, `PUSH`-only `chain_out`, unified `0x00..0x3F` register map (retiring dead `xbar_pin_map`), upgraded `pasm.py` (with static bubble analyzer), and **immediate SVA `mode prove` of the Skid credit invariant (`skid_occ + sram_ren + sram_rd_s1 <= 2`)**.
  4. **T2.5 Clean-Room Isolation (Dec 19–20):** Isolated clean-room agent writes `test/clean_golden.py` strictly from `docs/ARCHITECTURE.md` without reading `src/`, diffed across 100k+ randomized ISA v3.1 cycles + SRAM uninitialized (`X`) & power-down reload tests, logging every caught bug in `docs/AI_VERIFICATION_LOG.md`.
  5. **T2.6 Physical Reality Checkpoint #1 (Dec 20–21):** Run full CI `gds` + `precheck` + `gl_test` on the real ISA v3.1 core + `3× 512×32` SRAM before starting Sprint S3.
- **Exit Gate:** `T2.6` GDS closes `>= 60.0 MHz` slow corner with **`0` SRAM max-slew / `0` max-cap**, `0` DRC/LVS, `100%` IR-drop, `10/10` `precheck`, and `gl_test` PASS; 100k+ random ISA v3.1 cycles match `clean_golden.py` 100%; Skid credit SVA `mode prove` PASS.

### Sprint S3: 4-State U-PLSE v3.1, Symmetric RX CDR/Destuffer/CRC-32, 2 KB RLE LA & GDS Checkpoint #2 (Dec 22 – Dec 31, 2026)
- **Deliverables:**
  1. **T3.1–T3.2 Composable Line Coding:** Refactor `pe_plse.sv` with **4-state TX/RX Mealy FSMs (`256 FFs` total)** (`PLSE_FSM_PORT`) and build `tools/linecode_verify.py` (Z3/BFS TX→RX invertibility proofs, auto-synthesized RX LUTs, $R_{\max}$, analytical CDR drift bounds).
  2. **T3.3 Symmetric RX Engine & CRC-32:** Implement signed-trim Edge-Resync RX CDR, **RX Bit-Destuffer**, and hardware **`CRC-5/8/15/16/32` on BOTH TX and RX paths** (fixing v2.0's unimplemented `crc_dir=1` RX path).
  3. **T3.4 Generic Crossbar, 2 KB RLE LA & Lightweight Fault Triggers:** Replace hardcoded `OD_I2C`/`OD_CAN` with `XBAR_OD_MASK[7:0]` and hardcoded `uio[2:3]` `se0_detect` with generic `PLSE_PAT_MATCH`; build `pe_trace.sv` (16-pin `trace_bus[15:0]` RLE LA on `u_sram_trace` with strict single-port arbitration); wire lightweight deterministic fault triggers (`invert_1_bit`, `skip_stuff`, `corrupt_crc`). *Dec 29 Gate:* Only add 16-tap HW TX delay-line shmoo pipe if full S3 closes `>= +2.0 ns` slow setup slack cleanly; otherwise use software-timed `TIME`/`DIV_INT` edge sweeps.
  4. **T3.5 Physical Reality Checkpoint #2 (Dec 30–31):** Harden feature-complete v3.1 (`3× SRAM` live + full U-PLSE + Trace LA) through CI `gds` + `precheck` + `gl_test`.
- **Exit Gate:** Composable TX/RX FSM + CDR + RX destuffer + RX CRC-32 clears `>= ±2.5%` clock skew; zero hardcoded protocol pins; 512-event RLE trace reconstructs clean `.vcd`; `T3.5` GDS/STA/precheck/GLS green at `>= 60.0 MHz`.

### Sprint S4: Independent Oracles, Unbounded Formal + Negative Controls, Mutation & Flagship Demo (Jan 01 – Jan 07, 2027)
- **Deliverables:**
  1. **T4.1 Real-Rate Regressions & `sigrok-cli` Oracle (Jan 01–02):** Upgrade all tests to true 60 MHz protocol dividers, harden weak assertions (`test_core.py`, `test_usb.py`, `test_plse.py`), verify real USB LS RX decode+destuff+CRC-16, and integrate `sigrok-cli` VCD decoding across 8+ protocols in CI (`test_sigrok.py`).
  2. **T4.2 Unbounded Formal (`k-induction`) + 4 Negative Controls (Jan 02–03):** Purge tautological/shallow SVA (`pc_out < 32`, stall echo, `top_bmc` depth 5), prove unbounded `mode prove` invariants across FIFO, Skid credit, PLSE wire run-length/hold, Shifter, SPI CDC/`ena`, Crossbar OD, and `pe_trace` SRAM mutex + meaningful `cover` witnesses + **4 automated planted-bug negative controls** in CI.
  3. **🔒 HARD RTL FEATURE FREEZE (Jan 03, 23:59 AoE — `v3.1-rtl-freeze`):** Pre-commit unseen blind-trial protocol candidate pool (`docs/BLIND_TRIAL.md`) and lock RTL feature set.
  4. **T4.3–T4.4 Mutation Testing & Flagship Demo (Jan 04–07):** Execute `test/mutate.py` (`>= 95%` kill rate across 30+ faults, logged in `docs/AI_VERIFICATION_LOG.md`), ship **Flagship Zero-Host MITM Protocol Translator + Fault Injector + 2 KB RLE LA Demo** and full 12-protocol suite. *(OpenOCD `remote_bitbang` TCP bridge: stretch ONLY if all T4.1–T4.4 gates pass by Jan 6.)*
- **Exit Gate:** `test` CI, `sigrok-cli`, unbounded `k-induction` + 4/4 negative controls, `>= 95%` mutation kill rate, and flagship MITM demo green on `v3.1-rtl-freeze`.

### Sprint S5: Jan 09 Scope Cut-Line, Final 60 MHz Silicon Sign-Off, GLS & Blind `drand` Trial (Jan 08 – Jan 12, 2027)
- **Mandatory Jan 09 Scope Cut-Line Gate:**
  - **Non-Negotiable Core (Never Cut):** `3× 512×32` SRAM @ `60 MHz` (`0` KLayout DRC/LVS/Antenna/Magic-overlaps/MaxSlew/MaxCap, setup `>= +1.50 ns`, hold `>= +0.25 ns`, `100%` IR-drop, `10/10` precheck), 2-FF input + reset synchronizers, ISA v3.1, 4-state TX/RX FSM + `linecode_verify.py`, RX CDR + RX Destuffer + TX/RX CRC-32, generic `XBAR_OD_MASK`/`PLSE_PAT_MATCH`, 2 KB RLE Trace LA, lightweight fault triggers, `clean_golden.py`, `sigrok-cli` on GLS, unbounded `k-induction` + 4 negative controls, `>= 95%` mutation kill rate, flagship MITM demo, `drand` blind post-freeze trial, accurate RP2350 + Pmod docs, honest write-up + AI Bug Ledger.
  - **Permanently Cut / Deferred:** Custom Pyodide browser playground (`web/`), Metal4 die art, heavy 16-tap crossbar TX delay-line shmoo muxes (unless already timing-closed in S3), OpenOCD TCP bridge, protocols beyond core 12.
- **Deliverables:** Final 60.0 MHz GDS sign-off (`T5.1`), full `GATES=yes` GLS + `sigrok-cli` on frozen structural netlist (`T5.2`), **🔒 HARD PnR/GDS/GLS FREEZE (`v3.1-silicon-freeze`, Jan 11)**, and 3-protocol public `drand` firmware-only blind trial (`T5.3`, `docs/BLIND_TRIAL.md`).
- **Exit Gate:** `gds`, `precheck` (`10/10`), `gl_test` + `sigrok-cli`, and 3/3 blind post-freeze protocols pass on frozen `v3.1-silicon-freeze` netlist.

### Sprint S6: RP2350 Carrier & Pmod Bring-Up Kit, Public Repo/Viewer & Jane Street-Grade Write-Up (Jan 13 – Jan 17, 2027)
- **Deliverables:**
  1. **T6.1 Real Hardware Bring-Up Kit (`pico/`, `docs/PMOD_HARDWARE.md`):** Separate onboard Tiny Tapeout Demo Board RP2350 pinout (PIO/bit-banged SPI over `ui_in`/`uo_out`) from standalone external Pico header wiring; add `CS_N` CDC setup guard delay; document automatic power-down/deselection reload sequence; add Trace LA `.vcd` exporter and concrete Pmod electrical BOM/schematics (I2C pull-ups, USB LS `D-` 1.5 kΩ, CAN/10BASE-T transceivers, 3.3V digital I/O limits).
  2. **T6.2 Jane Street-Grade Technical Write-Up Blueprint (`README.md`, `docs/info.md`, `docs/ARCHITECTURE.md`, `docs/AI_VERIFICATION_LOG.md`, `docs/BLIND_TRIAL.md`):**
     - *Section 1 — Thesis & Annotated Die Architecture:* 1-page block diagram + annotated KLayout GDS render (3× `512×32` SRAM macros, 511 µm routing band, core/PLSE/Trace regions).
     - *Section 2 — Proof of Post-Silicon Generality:* 4-state TX/RX FSM LUT + Z3 `linecode_verify.py` + `drand` blind post-freeze trial transcript + `sigrok-cli` GLS screenshots/logs.
     - *Section 3 — Architectural & Silicon Trade-Offs:* Why 3× `512×32` vs DFF/1024×8, 2-cycle fetch + 2-word skid math, 60 MHz RP2350 + 10 ns pad RT budget, `ExtendPowerStripes` + `SramClassic` PDN rationale, 2-FF input/reset sync.
     - *Section 4 — Adversarial Verification Stack:* Clean-room `clean_golden.py`, `sigrok-cli` GLS oracle, unbounded `k-induction` + 4 negative controls, `>= 95%` mutation kill table, Verilator line/branch coverage, ASCII expect-waveforms.
     - *Section 5 — Transparent AI Disclosure & Empirical Bug Ledger:* Exact human vs. AI responsibilities and real bugs caught/fixed across RTL, formal, and STA.
     - *Section 6 — Known Limitations & Silicon Bring-Up:* Functional vs. SDF GLS distinction, RP2350 +92 ppm crystal vs. 10BASE-T ±100 ppm, ~10 ns pad RT caps, Pmod requirements, deselection power-down reload.
     - Scrub ALL contradictions across `README.md`, `docs/`, `info.yaml` (fill `discord`), and `Artifacts/`.
  3. **T6.3 Public Release & Live Verification (Jan 16–17):** Make repository public (Apache 2.0), enable GitHub Pages and verify `tt-gds-action/viewer` deploys interactive die viewer cleanly, confirm 100% green CI (`test`, `docs`, `gds`, `precheck`, `gl_test`, `viewer`), verify clean-clone local test reproducibility, and submit via competition portal.
- **Hard Freeze:** **January 18, 2027, 11:59 pm AoE** — zero commits after freeze; submission receipt archived.

---

## 5. Risk Management Matrix (v3.1 — Updated Dec 13)

| Risk Event | Severity | Mitigation Strategy |
| :--- | :---: | :--- |
| **SRAM pin max-slew (`0.595 ns`) / max-cap (`0.064 pF`) & hold (`0.64 ns`) under full RTL** | **Critical** | Caught `25` slew / `15` cap warnings in `T2.0`; isolate per-macro `A_DOUT` capture FFs adjacent to SRAM pin face (`T2.2b`), enforce `0` slew/cap/PDN/overlap CI gate (`T2.2a`), and validate early at **GDS Checkpoint #1 (Dec 21)** and **Checkpoint #2 (Dec 31)** instead of waiting until Jan 08. |
| **Async input metastability or `rst_n` release skew on real 60 MHz silicon** | **High** | Add 2-FF synchronizers on `ui_in[7:3]`/`uio_in[7:0]` (loopback-bypassable) and a 2-FF reset-release synchronizer (`rst_sync_n`) in `T2.2a`, removing blanket `set_false_path -from [get_ports rst_n]`. |
| **Schedule slip / scope collapse across 36 remaining days** | **High** | Permanently cut low-ROI traps (Pyodide web playground, Metal4 die art), gate heavy 16-tap crossbar delay pipe on Dec 29 slack, pull **RTL Feature Freeze to Jan 03** and **PnR Freeze to Jan 11**, and protect 5 days for RP2350/Pmod kit + write-up. |
| **CI PnR turnaround (`90–170 min`/run) bottlenecking late timing closure** | **Medium** | Early checkpoints (`T2.6`, `T3.5`) front-load timing closure; `RUN_MAGIC_DRC: false` keeps `gds` under ~60–95 min (well under GH Actions' 6h limit); retain local Docker LibreLane + `ttihp27a` custom-GDS path as contingency if GH queue stalls. |
| **Formal `k-induction` timeout on `512×32` SRAM or weak/tautological SVA** | **Medium** | Abstract `RM_IHPSG13_1P_512x32` under `` `ifdef FORMAL `` with symbolic port/memory invariants, prove Skid credit invariant early in `T2.2b`, purge tautologies (`pc_out < 32`), and enforce **4 planted-bug negative controls** in CI (`T4.2`). |
| **AI echo-chamber bugs across RTL & golden model** | **High** | Hard clean-room isolation (`T2.5`): `clean_golden.py` authored strictly from `docs/ARCHITECTURE.md` without reading `src/`, backed by `sigrok-cli` independent GLS decoders (`T4.1`) and `>= 95%` RTL mutation testing (`T4.3`). |
| **Private repo hiding `viewer` / submission breakage** | **Medium** | Flip repo public and verify live `tt-gds-action/viewer` Pages deployment + clean-clone reproducibility on Jan 16–17 (`T6.3`), leaving 24–48h buffer before the Jan 18 AoE hard deadline. |
