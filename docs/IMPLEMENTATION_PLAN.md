# Implementation Plan & Live Tracker — U-PLSE v3.6 ("Closed-Loop Silicon Protocol Adjudicator")

**Competition:** Jane Street × Tiny Tapeout Protocol Emulator ASIC Competition  
**Target Silicon:** IHP 130nm CMOS5L (`ihp-sg13cmos5l`), Tiny Tapeout **8×4 Tiles** (`1724.16 × 710.64 µm`, core `1718.40 × 703.08 µm`)  
**Target Clock:** **60.0 MHz** (`16.667 ns`, matched to RP2350 demo board `120 MHz / 2` integer PLL; also runnable at `48` / `49.152 MHz` as a protocol parameter)  
**Top Module:** `tt_um_sandeep271958_uplse` *(active signed-off baseline on `main`: `v3.5-t35-green`, Commit `5f22321`, Run `51819115355`, `60.85 MHz` slow)*  
**Target Shuttle:** March 2027 Tiny Tapeout CMOS5L Shuttle (`ttihp27a`)  
**Hard Submission Deadline:** **January 18, 2027, 11:59 pm AoE** *(23 days remaining from Dec 26, 2026)*  
**Hard Silicon Freeze (`v3.6-silicon-freeze`):** **January 10, 2027, 23:59 AoE**  
**Author:** Mourya Sai Sandeep (Silicon Engineer — Physical Design)

---

## 1. Strategic Evolution: v2.0 → `v3.1-t26-green` → `v3.5-t35-green` → U-PLSE v3.6

### 1.1 How We Got Here (Dec 8–25 Signed-Off Foundation)
- **v2.0 Gaps Resolved:** `32×18` DFF instruction arrays capped programs at 32 instructions and hit `-5.945 ns` post-RCX setup failures (`48004739093`); S1 (`c920d92`) renamed to `tt_um_sandeep271958_uplse`, migrated to `60.0 MHz`, added 2-FF Host SPI CDC, and closed `65.12 MHz`.
- **v3.1 `T2.0`–`T2.6` Silicon Closure (`v3.1-t26-green`, Run `49263969836`):** Standardized all 3 hard macros on `RM_IHPSG13_1P_512x32_c2_bm_bist`, proved `SramClassic` + `trim_sram_lef.py` + `Project.ExtendPowerStripes` + `Project.BufferSramBoundary`, delivered `pe_fetch.sv` (4-state FSM + 2-word Skid FIFO), 32-bit ISA v3.1, 2-FF external pad/reset syncs (`rst_sync_n`), and closed **`66.40 MHz`** slow (`+1.6060 ns` setup, `+0.2015 ns` fast hold, `30,659` stdcells, `52.43%` total util, `0` DRC/LVS/slew/cap/antenna/overlap, `100%` IR-drop `0.551 mV`, `10/10` precheck, `22/22` GLS).
- **v3.5 `T3.0`–`T3.5` Silicon Closure (`v3.5-t35-green`, Commit `5f22321`, Run `51819115355`, Dec 25, 2026):** Delivered programmable 4-state TX/RX Mealy LUTs (`pe_plse.sv`) + Z3 prover (`tools/linecode_verify.py`), signed-trim RX CDR, HW destuffer, symmetric TX+RX CRC, generic `XBAR_OD_MASK`/`PLSE_PAT_MATCH`, Tri-Modal 2 KB Wire Memory (`pe_trace.sv`), 2-rule × 5-type Temporal Assertion & `EQUIV_MITER` monitor (`pe_assert.sv`), and 32-bit Galois LFSR PRNG (`pe_prng.sv`). Signed off on **Floorplan S2-wide** at **`60.85 MHz`** slow (`+0.232 ns` setup, `+0.469 ns` hold), `97.63 MHz` typ, `147.89 MHz` fast (`+0.158 ns` hold), **`35,902` stdcells (`50.16%` stdcell / `60.03%` total util)**, **`Metal3 = 71.17%` (`0/0/0` GRT overflow)**, `2,438,200 µm` routed WL, `1.28 mV` VPWR / `0.529 mV` VGND IR drop, `0` setup/hold/slew/cap/DRC/LVS/antenna/overlap, `precheck` **PASS**, and **`45/45` structural `gl_test` PASS**.

### 1.2 Run `51819115355` STA Forensics & Why U-PLSE v3.6 Is Net Smaller and Faster
Direct extraction of `60-openroad-stapostpnr/nom_slow_1p08V_125C/max.rpt` from green CI Run `51819115355` proved that `+0.232 ns` is **not** a core, SRAM, or congestion wall:
- **0 SRAM paths (`u_sram_*`)** appear in the Top 2,000 slow setup paths (`pe_fetch` + `BufferSramBoundary` are completely off the critical path).
- **0 `pe_assert`, `pe_trace`, or `pe_prng` startpoints** fall below `+2.0 ns` slack.
- All **80 endpoints below `+2.0 ns`** originate from **only 5 startpoints**:
  1. **Family A — Path #1 (`+0.232 ns`), #2 (`+0.705 ns`), #10 (`+1.125 ns`) (`13` endpoints):** Yosys merged `u_crossbar.ui_in_sync1_q[2]` and `u_host_spi.mosi_sync_q[1]` into one FF (`_48404_`, 61 sinks, 8-stage `buf_1` daisy chain = `3.49 ns`) feeding late `mosi_s` into `read_reg_mux` (`7.86 ns` total buffer delay out of `15.66 ns`).
  2. **Family B — Path #6 (`+0.849 ns`), #7 (`+0.988 ns`) (`45` endpoints total: `34` from `mosi_shift[1]` + `11` from `ena`):** `BUG-15`'s `!sw_rst_eff` gate at the top of `pe_core.comb_execute` routes `ena` and `mosi_shift[1]` through 50 logic levels (`32` buffers) into `uio_out`/`uio_oe`.
  3. **Family C — Paths #3–5, #8–9 (`+0.764..+1.058 ns`) (`22` endpoints):** `u_core0.exec_pending` (`14`) and `u_core1.exec_pending` (`8`) driving `active_instr` → `pe_core` → `pe_plse` → `pe_crossbar`.
- Also note: **all 3 post-route corner SDFs** are already produced by LibreLane inside `runs/wokwi/final/sdf/nom_{slow,typ,fast}_*/`.

### 1.3 Single Surgical U-PLSE v3.6 Silicon Batch (9 Items — Net Cell-Neutral / Negative)
Synthesizing our Run `51819115355` STA forensics with the hostile RTL audit (`F1`–`F11`) yields **one surgical silicon batch** that fixes every real silicon defect, closes every formal/clean-room hole, adds closed-loop hardware reflex actions, and is **net smaller than `v3.5-t35-green`** (`~+230` new logic `− 200..300` CRC savings `− 400+` repair-buffer reduction):

| # | Item | Target Module(s) | Audit / STA Ref | Est. Cell Delta | Summary |
| :---: | :--- | :--- | :---: | :---: | :--- |
| **1** | **STA Fix #1:** Isolate SPI 2-FF syncs + Shannon `read_reg_mux` | `src/pe_host_spi.sv` | Family A (`+0.232 ns`) | `~+20` *(−bufs)* | Add `(* keep *)` on `mosi_sync_q`/`sclk_sync_q`/`cs_n_sync_q_raw` (stop merge w/ `pe_crossbar` 61-sink bus) and Shannon-expand `read_reg_mux` around `mosi_s` (single 2:1 mux at `word_buf/D`). |
| **2** | **STA Fix #2:** Tail-gate `sw_rst_eff` | `src/pe_core.sv` | Family B (`45/80` ep) | `~0` *(−bufs)* | Move `!sw_rst_eff` from top of `comb_execute` to the tail (gating sideband strobes and final `next_out_*`/`next_oe_*` muxes right before `pe_plse`/`pe_crossbar`). |
| **3** | **`S1`:** Frame-end RX CRC verdict | `src/pe_plse.sv`, `src/pe_host_spi.sv` | Fixes `F1`, `F2` | `~+25` | Latch sticky `crc_mismatch_q` only on RX frame-end (`crc_en` `1→0`), cleared on CRC reset / `sw_rst` / `!crc_dir`; wire into `SYS_STATUS[15]` and `err_byte[6]`. |
| **4** | **`S2`:** SRAM parity-error fail-safe halt | `src/pe_core.sv` | Fixes `F3` | `~+10` | Treat `act_parity` like `@BRKPT`: stall *before* side-set/opcode execution, suppress all pin/OE writes, latch `sram_parity_err`, and assert `STATUS_IRQ` (safe blank-SRAM power-up). |
| **5** | **`S3`:** Unify `assert_bus = trace_bus` | `src/pe_crossbar.sv` | Fixes `F6` | `0` *(fewer wires)* | Wire `assert_bus = trace_bus = {uo_out[7:2], ui_in_sync1_q[5:4], uio_in_sync1_q[7:0]}`. Exposes `PROTO_IN[1:0]`, eliminates `STATUS_IRQ`/`HOST_MISO` self-observation, and aligns `ASSERT_LOG` 1-to-1 with `pe_trace`. |
| **6** | **`F4`:** Runtime `WRAP_*` write interlock | `src/pe_host_spi.sv` | Fixes `F4` | `~+8` | Ignore Host SPI writes to `WRAP_TARGET`/`WRAP_END` while `core*_en == 1` so `pe_fetch` unbounded `k-induction` proof carries zero unenforceable assumptions. |
| **7** | **`(b)`:** Registered closed-loop reflex hooks | `src/pe_assert.sv`, `src/pe_host_spi.sv`, `src/pe_crossbar.sv` | Fixes `F9` | `~+50–80` | Expand `ASSERT_CTRL` (`0x24`) mask `0x3333 → 0xFFFF` to use the 8 spare bits: `halt_cores_on_hit` (clears `core*_en` via fetch resume path), `arm_fault_on_hit` (OR into `c*_fault_arm`), `hiz_on_hit` (registered `uio_oe=0` force in crossbar), `chain_r0_to_r1` (gate Rule 1 enable with Rule 0 sticky hit). Never feed combinationally into `core_clk_en`. Accurately named **single-cycle internal / ~4-cycle (~70–90 ns) deterministic pad-to-pad reflex**. |
| **8** | **`(d')`:** External drive-fight & mask-overlap guard | `src/pe_crossbar.sv`, `src/tt_um_sandeep271958_uplse.v` | Re-aimed `(d)` | `~+80` | Detect (1) external drive-fight (`uio_oe==1 && uio_in_sync1 != delayed uio_out`) and (2) internal Core 0/1 mask overlap. Wire to unused `c0/c1_err_byte[7]` (`0` new SPI registers); `PHY_ERR_TRAP` → `hiz_on_hit` auto-releases the bus. |
| **9** | **`(c')`:** Host-aligned universal 1–32-bit CRC | `src/pe_plse.sv` | Universal CRC | **`−200 to −300`** | Delete `get_crc_mask`, `get_rpoly`, and `crc_msb` mux. Normal CRCs stay MSB-aligned (feedback bit 31; host loads `poly<<(32-w)`, `init<<(32-w)`); reflected CRCs stay LSB-aligned (feedback bit 0; host pre-reflects). Unlocks **CAN-FD (CRC-17/21), BLE (CRC-24), FlexRay (CRC-11/24), I3C (CRC-5), DShot (CRC-4), BiSS-C (CRC-6), SD (CRC-7)** with *zero* new registers and net cell savings. |

### 1.4 Non-Negotiable `T2.6` / `T3.5` Silicon Invariants (Must Be Preserved in v3.6)
1. **3× Foundry SRAM Chassis & PDN:** `3 × RM_IHPSG13_1P_512x32_c2_bm_bist` in **Floorplan S2-wide** (`[228.16, 3.78] FS`, `[1262.24, 3.78] FS`, `[1262.24, 514.08] N`, `0/104` pin-blocked columns), `SramClassic`, `trim_sram_lef.py`, `Project.ExtendPowerStripes`, `_netgen.json` backslash-escape fix.
2. **SRAM Boundary Buffering:** Two-pass staggered `Project.BufferSramBoundary` (`buffer_sram_pins.tcl`, orientation-aware `N`/`R0` & `FS`/`MX`, `228` fixed `sg13cmos5l_buf_4` buffers + repairable `sram_prebuf`, `RSZ_DONT_TOUCH_RX: "^sram_(in|out)(buf|net)_"`, `set_max_capacitance 0.025` on `A_DOUT*`).
3. **Proven Core Fetch, CDC & Hold Guardrails:** `pe_fetch.sv` (4-state FSM + 2-word Skid FIFO, 60 MIPS, unbounded `fetch_prove` k-induction PASS), ISA v3.1 + `MOV PRNG_LO`, 1-byte Host SPI header (`0x00..0x3F`, **≤ 4.0 MHz recommended / 5.0 MHz max**, 2-FF CDC), 2-FF external pad synchronizers, `rst_sync_n`, `.A_MEN(sram_men_q & ena)` gating, and `PL/GRT_RESIZER_HOLD_SLACK_MARGIN: 0.17` (`0.08 ns` hold uncertainty).
4. **Strict Boundary Registration Rule:** `pe_trace.sv` drives `u_sram_trace` (`A_ADDR`, `A_DIN`, `A_WEN`, `A_REN`, `A_MEN`) strictly from flip-flops; `pe_assert.sv` observes strictly registered `assert_bus[15:0]` (= `trace_bus[15:0]`) and registered error bytes — never combinational `c*_next_*` cones; **do not touch `u_sram_imem0/1` `A_*` port muxing**.

### 1.5 Explicit Red-Line "Do Not Add" Cut List (Locked Permanently)
1. **NO 3rd/4th execution core** (pushes utilization past `Metal3` routing cliff).
2. **NO new global Host SPI extended register bank** (`BUG-25` proved `pe_host_spi` is the #1 horizontal wire hog; all 64 slots `0x00..0x3F` stay locked).
3. **NO hardware March-C SRAM BIST mux on `u_sram_imem0/1`** (violates Invariant #3 `pe_fetch` isolation; RP2350 Host SPI + `hw_clear_go` test all 6 KB in ~10 ms).
4. **NO 16-tap crossbar TX delay-line muxes** or **512-bin hardware histogram RMW pipeline**.
5. **NO SWD live GDB MITM proxy** (`~93 ns` pad round-trip breaks SWD turnaround — I2C/UART-only MITM lives in `OPT-5` post-freeze backlog).
6. **NO S/PDIF claimed at 60 MHz** (~0.2 UI jitter; move to `49.152 MHz` clock-as-parameter) and **NO MIPI I3C target/same-bit response claims** (Controller mode only per `~93 ns` pad round-trip).
7. **NO pre-freeze browser playground or KiCad PCB routing detours** (strictly relegated to `OPT-9`/`OPT-10` after `v3.6-silicon-freeze` and all Must-Do proofs pass).
8. **NO on-chip analog PLL or hardwired protocol peripherals.**

### 1.6 Four Signature Winning Differentiators (U-PLSE v3.6)
1. **Killer Demo 1 — Closed-Loop CAN 2.0B / CAN-FD Error-Handling Conformance in One Chip:** Core 0 transmits frames → planned `skip_stuff` fault at bit `k` → hardware `DEADLINE_REQ_ACK` verifies ISO 11898-1 Active Error Flag window cycle-exact → LA pre/post trace freezes → registered reflex halts cores → exports directly to PulseView `.sr` + unmodified `sigrok-cli`. (No sub-$5k bench tool closes this active error-handling loop on one chip.)
2. **Killer Demo 2 — Firmware-Defined MIPI I3C Basic/SDR Controller (`4.0 MHz` OD / `12.0 MHz` PP):** Exact `5` clocks/bit @ 60 MHz (`33.33 ns` `tHIGH` under legacy I2C 50 ns spike filters), single-cycle OD→PP switching via `SS_OE` + `SET XBAR_OD_LSB`, private R/W + ENTDAA + `pe_assert` `tHIGH`/`tCAS` monitoring. *(Strictly Controller mode; physical pad rise-time caveat stated candidly.)*
3. **Killer Demo 3 — On-Silicon Pad Round-Trip Self-Characterization + Clock-as-Protocol-Parameter:** Core toggles a `uio` pin and `pe_trace` timestamps its return across an RP2350 clock sweep so every chip measures its own exact ns pad round-trip and auto-derives responder limits; lowering RP2350 clock (`48 MHz` USB FS = exact 4 clk/bit; `49.152 MHz` zero-jitter S/PDIF/I2S) solves audio/FS jitter with zero silicon change.
4. **Killer Demo 4 — Machine-Checked Spec-to-Silicon Refinement Chain (DAC/TVLSI Contribution):** `protocol.yaml` → `tools/linecode_verify.py` (Z3 formal invertibility + CDR drift proof) → `assembler/pasm.py --verify-timing` (static CFG bit-timing proof) → `tools/mtl2assert.py` (2-rule MTL compiler with an explicit, formally documented rejection boundary).

---

## 2. Roadmap Overview (23-Day Unified v3.6 Execution: Dec 26, 2026 → Jan 18, 2027)

```text
[Baseline v2.0 + S1 (65.12 MHz) + S2 T2.0–T2.6 (66.40 MHz) + S3 T3.0–T3.5]   (DONE — Dec 25, 2026)
     ▲── LOCKED SAFETY TAG: v3.5-t35-green (main @ 5f22321, 60.85 MHz, 0 viols, 45/45 GLS)
        │
        ▼
[Phase 1: Single Surgical v3.6 Silicon Batch + GDS #1 (max 1 fix-up)]        (Dec 26 – Dec 30)
     │   (STA #1/#2 + S1/S2/S3 + F4 + Reflex + Drive-Fight + Host-Aligned CRC)
     │   (Hard Rollback -> v3.5-t35-green if exit gate fails after 2nd attempt)
        ▼
[Phase 2: Full-PHY Clean-Room (≥1M cyc), Unbounded mode prove & Oracles]      (Dec 31 – Jan 05)
     │   (F2 fix, ≥8 Neg Controls, sigrok-cli, sigrok-dumps, OpenOCD, scapy)
        ▼
[Phase 3: 12–14 Protocols, 4 Killer Demos, Spec-to-Silicon, .sr, F11]        (Jan 06 – Jan 10)
     ▲── HARD SILICON FREEZE: Jan 10, 2027 (23:59 AoE) [v3.6-silicon-freeze]
        │   (Zero RTL/SDC/GDS edits allowed after this tag!)
        ▼
[Phase 4: eqy Post-PnR LEC, 1d SDF Timebox, mcy ≥90–95%, drand Blind Trial]  (Jan 11 – Jan 15)
     │   (Optional Backlog OPT-1..OPT-10 activated ONLY if Phase 4 finishes early)
        ▼
[Phase 5: RP2350 Kit, WRITEUP.md, 90s Video, Public Release & Submission]    (Jan 16 – Jan 18)
        │
        ▼
[HARD SUBMISSION DEADLINE: January 18, 2027, 11:59 pm AoE]
```

---

## 3. Master Implementation Tracker

### 3.1 Completed Baseline (v2.0)

| ID | Milestone / Workstream | Deliverables | Status | Evidence / Notes |
| :---: | :--- | :--- | :---: | :--- |
| **M0–M3** | Assembler, Golden Sim & Core/U-PLSE v2.0 RTL | `pasm.py`, `sim_golden.py`, 7 RTL modules, 12 `.pasm` files, 20/20 diff suites | **DONE** | `test` CI (`48098694598`) green; 90.7% line / 93.8% branch Verilator coverage |
| **M4–M5** | Formal Properties, LibreLane CI & Initial Docs | `formal/pe_formal.sby` (`bitwuzla`), `gds.yaml`, `test.yaml`, `docs.yaml` | **DONE** | `test` & `docs` green; initial `gds` run `48004739093` surfaced post-RCX mux setup issue |

### 3.2 Completed S1–S3 History (`v3.1-t26-green` & `v3.5-t35-green`) & Active v3.6 Roadmap

| Task ID | Phase | Dates | Workstream & Technical Scope | Key Files / Modules | Definition of Done / Exit Gate | Status |
| :---: | :---: | :---: | :--- | :--- | :--- | :---: |
| **T1.1** | **S1** | Dec 09 | Diagnose baseline `gds` CI (`48098694602`): improved `-5.945ns` → `43.61 MHz` slow (`92` setup, `0` hold, `50` slew, `2` cap); cancelled at 2h30m in `Magic.DRC` | `src/config.json`, `docs/TIMING_CLOSURE.md` | Root cause captured (`imem` 32:1 mux + DFF routing limits v2.0 to `43.6 MHz`; proves registered-`ir_q` SRAM need for `60 MHz`) | **DONE** |
| **T1.2** | **S1** | Dec 09 | Rename `tt_um_top` → `tt_um_sandeep271958_uplse` & neutralize `info.yaml` pin names | `info.yaml`, `src/tt_um_sandeep271958_uplse.v`, `test/` | `tt_tool.py --check-docs` & precheck Pin/Check pass (`48544934522`, `48544934574`) | **DONE** |
| **T1.3** | **S1** | Dec 09 | Add 2-FF CDC synchronizers (`cs_n`, `sclk`, `mosi`) & direct `miso_out_q` (`uo_out[0]`); spec SPI `<= 5.0 MHz` (`f_clk/12`) | `src/pe_host_spi.sv`, `src/pe_crossbar.sv` | Async/jittered SPI CDC (`48544934424`) & 20/20 GLS (`48544934574`) pass | **DONE** |
| **T1.4** | **S1** | Dec 10 | Migrate clock `48 MHz` → **`60.0 MHz`** (`16.667 ns`) for RP2350 integer PLL parity | `info.yaml`, `src/config.json`, `src/constraint.sdc` | Closed **`65.12 MHz`** slow corner (`+1.31 ns` setup, `+0.105 ns` hold, `0` DRC/LVS) | **DONE** |
| **T1.5** | **S1** | Dec 10 | Scrub all doc contradictions (`0x08`/`0x11`, 115200 div, `1-16` shift, `ihp-sg13cmos5l`, truthful README) & align PDN/CI | `README.md`, `docs/`, `src/config.json`, `test/Makefile`, `.github/workflows/gds.yaml` | Full green CI on `c920d92`: `test` 20/20 + SBY 9/9, `docs`, `gds`, `precheck` 10/10, `gl_test` 20/20 | **DONE** |
| **T2.0** | **S2** | Dec 12–13 | **3× `512×32` SRAM Dummy-Logic GDS Smoke Test:** `43/43` DEF north pins clear of `x=[228.16, 722.72, 1217.28], y=3.78` (`0/104` blocked cols), `SramClassic` (`trim_sram_lef.py`) + `ExtendPowerStripes` + `_netgen.json` escape fix | `librelane_plugin_sram_pdn.py`, `trim_sram_lef.py`, `odb_stripes.py`, `src/pdn_cfg.tcl`, `src/sram_bb.v` (`s2/t20-sram-smoke` `277ea24`) | `gds` (`45m26s`), `IRDropReport` (`0.02%`, `100%` VPWR/VGND), KLayout DRC (`0`), Netgen LVS (`Circuits match uniquely`), `precheck` (`10/10` ✅, `6m1s`), `gl_test` (`3/3`, `34s`) **PASS** (`49022295334`) | **DONE** |
| **T2.1** | **S2** | Dec 12–13 | Wire `test/sram_model/` IHP behavioral SRAM models into Verilator, Cocotb, and `gl_test` (`Makefile`) | `test/sram_model/`, `test/Makefile`, `test/test_sram_smoke.py`, `test/run_sram_smoke_verilator.py` (`s2/t20-sram-smoke` `277ea24`) | Behavioral (`cocotb-rtl` `3/3`, native `95` words, `49022295349`) & post-layout `gl_test` (`3/3`, `34s`, `49022295334`) **PASS** | **DONE** |
| **T2.2a** | **S2** | Dec 13–14 | **Merge SRAM Chassis + Real-Silicon Hygiene Fixes:** merge `s2/t20-sram-smoke` PDN/SRAM tooling into `main`; add 2-FF input synchronizers on external `ui_in[7:3]`/`uio_in[7:0]`; add 2-FF `rst_sync_n`; gate `ena==0` & `.A_MEN(sram_men_q & ena)`; add `tools/check_gds_signoff.py` | `librelane_plugin_sram_pdn.py`, `odb_stripes.py`, `trim_sram_lef.py`, `src/pdn_cfg.tcl`, `src/sram_bb.v`, `src/tt_um_sandeep271958_uplse.v`, `src/pe_host_spi.sv`, `src/pe_core.sv`, `src/constraint.sdc`, `src/config.json`, `tools/check_gds_signoff.py` | Verilator `-Wall` clean; `ena==0` freeze stress test & async reset-deassert test pass (`21/21` Verilator diff); `sram_model/` compiles on `main` | **DONE** |
| **T2.2b** | **S2** | Dec 13–17 | Implement `pe_fetch.sv` (4-state 2-cycle SRAM fetch + **2-word Skid FIFO**) & `pe_core_v31.sv` (ISA v3.1 `[23:0]` + `[31:24]` tags) + unbounded SBY `mode prove` of Skid credit law | `src/pe_fetch.sv`, `src/pe_core_v31.sv`, `formal/pe_fetch_tb.sv`, `formal/pe_fetch.sby`, `test/test_t22b_fetch_core.py` | 60 MIPS `.wrap` (`0` bubbles), 10-case bubble matrix, 11.5k random stalls/EXECs w/ real IHP `512×32` SRAM (`4/4`) PASS; SBY `fetch_prove` & `fetch_cover` PASS (`test` CI `49114394755`) | **DONE** |
| **T2.3** | **S2** | Dec 17–18 | Implement ISA v3.1 opcodes (`ALU`, `TIME`, `CDR_SYNC`, `FAULT_CTRL`, `TRACE_TRIG`), `PUSH`-only `chain_out`, & unified `0x00..0x3F` register map in `pe_host_spi.sv` | `src/pe_core.sv`, `src/pe_host_spi.sv`, `src/pe_crossbar.sv`, `src/tt_um_sandeep271958_uplse.v`, `test/test_t23_top_v31.py` | Complete `0x00..0x3F` R/W sweep, `CMD 10` burst SRAM load, `chain_out`, `BRKPT`+`dbg_step`, parity err, `XBAR_OD_MASK`, `u_sram_trace`, `ena==0`/async `rst_n` (`8/8`) PASS | **DONE** |
| **T2.4** | **S2** | Dec 18–19 | Upgrade `assembler/pasm.py` to ISA v3.1 (`512×32` + tags + static bubble analyzer), update `test/sim_golden.py`, `formal/pe_formal.sby`, & port legacy tests | `assembler/pasm.py`, `test/sim_golden.py`, `formal/`, `src/sram_bb.v`, `test/test_*.py` | `test_golden.py` (`13/13`), `verilator_harness.py` (`21/21`, `225k+` cycles), `pe_formal.sby` (`9/9`), `cocotb-rtl` (`21/21`) ALL PASS (`423983b`, `test` `49119414525`, `docs` `49119414597`) | **DONE** |
| **T2.5** | **S2** | Dec 19–20 | **Clean-Room Cross-Agent Golden Model & Empirical AI Bug Ledger:** isolated agent writes `test/clean_golden.py` from `docs/ARCHITECTURE.md`; uninitialized SRAM (`X`) + reload test | `test/clean_golden.py`, `docs/AI_VERIFICATION_LOG.md`, `test/test_core.py`, `test/test_t25_clean_room.py` | 106,100 active randomized ISA v3.1 cycles (`1,132,180` clocks) diffed w/ `0` mismatches; caught `BUG-07`/`BUG-08` + `SPEC-01..24` (`49140508137`, `d098010`) | **DONE** |
| **T2.6** | **S2** | Dec 20–21 | **Physical Reality Checkpoint #1 (Real ISA v3.1 Core + 3× SRAM GDS/STA/Precheck):** harden full S2 RTL via `gds.yaml` | `src/config.json`, `src/constraint*.sdc`, `buffer_sram_pins.tcl`, `librelane_plugin_sram_pdn.py`, `docs/TIMING_CLOSURE.md` | **66.40 MHz** (`+1.606 ns`) slow setup, `+0.2015 ns` fast hold, `0` slew/cap/DRC/LVS/antenna/overlap, `100%` IR-drop (`0.551 mV`), `10/10` `precheck`, `22/22` `gl_test` PASS (`1192892`, Run `49263969836`) | **DONE** |
| **T3.0** | **S3** | Dec 14 | **Lock `v3.1-t26-green` Safety Net & Upgrade Specs to U-PLSE v3.5** | `README.md`, `docs/ARCHITECTURE.md`, `docs/IMPLEMENTATION_PLAN.md`, `docs/JOURNAL.md`, git tag `v3.1-t26-green` | Tag pushed to `origin`; 64/64 register slots collision-free | **DONE** |
| **T3.1** | **S3** | Dec 14–16 | **Clean-Slate 4-State U-PLSE & `BIT_CLKS`:** remove v2.0 shim/`measured_bt`/`16×5` mul; wire 4-state TX (`8×6b`) & RX (`16×5b`) Mealy FSM LUTs + `C0/C1_PLSE_BIT_CLKS` | `src/pe_plse.sv`, `src/pe_core.sv`, `src/pe_host_spi.sv`, `src/tt_um_sandeep271958_uplse.v`, `test/test_t31_fsm_lut.py` | **27/27** Verilator diff (`9/9` binary line codes TX→RX, `MLT-3`, `SYM_HIZ`, `line_err`, FSM×Stuffer) + `T2.5` clean-room `4/4` PASS | **DONE** |
| **T3.2** | **S3** | Dec 14 | Build Python Z3/BFS formal line-code compiler & drift-bound prover (`tools/linecode_verify.py`) | `tools/linecode_verify.py`, `test/test_linecode_verify.py`, `.github/workflows/test.yaml` | Proves TX→RX invertibility across 9 binary presets (`+MLT-3` TX), auto-synthesizes RX LUTs, computes $R_{\max}$ & CDR drift bounds, runs SMT-LIB2 `z3` in CI | **DONE** |
| **T3.3** | **S3** | Dec 16–17 | Implement **Signed-Trim Edge-Resync RX CDR**, **RX Bit-Destuffer (`stuff_err`)**, and **Symmetric TX + RX HW CRC** | `src/pe_plse.sv`, `src/pe_core.sv`, `src/pe_host_spi.sv`, `src/tt_um_sandeep271958_uplse.v`, `test/test_t33_cdr_destuff_crc32.py` | `±3.0%` skew on UART/USB-LS/Manchester, CAN `N=5` `stuff_err`, TX/RX CRC `{5,8,15,16,32}` **32/32** Verilator diff PASS | **DONE** |
| **T3.4a** | **S3** | Dec 17 | Purge hardcoded `OD_I2C`/`OD_CAN`/`SE0_DETECT` shortcuts; add generic `XBAR_OD_MASK[7:0]` + `PLSE_PAT_MATCH` & deterministic fault triggers | `src/pe_crossbar.sv`, `src/pe_plse.sv`, `src/pe_host_spi.sv`, `src/tt_um_sandeep271958_uplse.v`, `assembler/pasm.py`, `test/sim_golden.py`, `test/clean_golden.py`, `test/test_t34a_generic_faults.py` | `36/36` Verilator diff + `4/4` clean-room PASS | **DONE** |
| **T3.4a-GDS** | **S3** | Dec 17–18 | **Pre-Adjudicator Physical Reality Check & PnR Optimization (`T3.1–T3.4a`)** | `src/config.json`, `src/constraint_pnr.sdc`, `buffer_sram_pins.tcl`, `.github/workflows/gds.yaml`, `pico/` | **`930afaf` (Runs `50148582413`/`50148582429`/`50148582402`):** **`64.03 MHz`** slow (`+0.9761 ns`), `+0.1577 ns` fast hold, `0` viols, `34,430` stdcells (`56.24%` util), `precheck` PASS, `36/36` `gl_test` PASS | **DONE** |
| **T3.4b** | **S3** | Dec 18–23 | **Tri-Modal 2 KB Wire Memory (`pe_trace.sv` on `u_sram_trace`):** `CAPTURE`, `REPLAY`, `STREAM_TX`/`STREAM_RX`, `hw_clear_go`, `0xDEAD_BEEF` mutex + `BUG-18` reg compaction | `src/pe_trace.sv`, `src/pe_host_spi.sv`, `src/pe_core.sv`, `src/pe_crossbar.sv`, `src/tt_um_sandeep271958_uplse.v`, `test/test_t34b_wire_mem.py` | `test` (`50226479102`) & `docs` (`50226479096`) PASS (`40/40` Cocotb + Verilator, `11/11` SBY, `5/5` clean-room) | **DONE** |
| **T3.4c** | **S3** | Dec 23–24 | **2-Rule × 5-Type Temporal Assertion & `EQUIV` Miter Monitor (`pe_assert.sv`)** *(scaled `4 → 2` slots in `BUG-20`)* | `src/pe_assert.sv`, `src/pe_host_spi.sv`, `src/pe_crossbar.sv`, `src/tt_um_sandeep271958_uplse.v`, `test/test_t34c_assert.py` | `45/45` Verilator diff + `6/6` clean-room + `assert_bmc`/`assert_cover` PASS in `T3.5` CI | **DONE** |
| **T3.4d** | **S3** | Dec 23 | **32-Bit Galois LFSR PRNG (`pe_prng.sv`) & `MOV PRNG_LO`** | `src/pe_prng.sv`, `src/pe_core.sv`, `assembler/pasm.py`, `test/test_t34d_prng.py` | `2/2` PRNG diff + `6/6` clean-room + `prng_prove`/`prng_cover` PASS in `T3.5` CI | **DONE** |
| **T3.5** | **S3** | Dec 23–25 | **Physical Reality Checkpoint #2 (Feature-Complete v3.5, `3× 512×32` SRAM Live):** Floorplan S2-wide + `BUG-18..29` closure | `src/pe_host_spi.sv`, `src/config.json`, `src/constraint_pnr.sdc`, `buffer_sram_pins.tcl`, `docs/TIMING_CLOSURE.md` | **`5f22321` (`v3.5-t35-green`, Runs `51819115355`/`51819115444`/`51819115408`):** **`60.85 MHz`** slow (`+0.232 ns`), `97.63 MHz` typ, `147.89 MHz` fast (`+0.158 ns` hold), `0` viols, `1.28 mV` IR drop, `35,902` stdcells (`60.03%` total util), `Metal3 = 71.17%`, `precheck` PASS, **`45/45` `gl_test` PASS** | **DONE** |
| **T3.6a** | **P1** | Dec 26–28 | **Single Surgical v3.6 Silicon Batch (9 Items — Branch `s3/uplse-v36`):** STA Fix #1 (`(* keep *)` SPI syncs + Shannon `read_reg_mux`), STA Fix #2 (tail-gate `sw_rst_eff`), `S1` frame-end RX `crc_mismatch_q` + `SYS_STATUS[15]`, `S2` parity fail-safe halt, `S3` `assert_bus = trace_bus`, `F4` `WRAP_*` write interlock, `(b)` registered reflex (`ASSERT_CTRL` `0x3333→0xFFFF`), `(d')` external drive-fight & overlap on `err_byte[7]`, `(c')` host-aligned universal 1–32b CRC (`−200..300` cells); update `ARCHITECTURE.md`, `pasm.py`, `sim_golden.py`, and unit tests | `src/pe_host_spi.sv`, `src/pe_core.sv`, `src/pe_plse.sv`, `src/pe_assert.sv`, `src/pe_crossbar.sv`, `src/tt_um_sandeep271958_uplse.v`, `docs/ARCHITECTURE.md`, `assembler/pasm.py`, `test/sim_golden.py`, `test/test_*.py` | 0 Verilator `-Wall`/`-DFORMAL --assert` warnings; all unit/diff/Cocotb tests green (incl. new tests for `S1`, `S2`, `S3`, `F4`, reflex hooks, drive-fight, and host-aligned CRC-17/21/24) | **PENDING** |
| **T3.6b** | **P1** | Dec 29–30 | **v3.6 GDS Attempt #1 (Max 1 Fix-Up Run Allowed):** harden `s3/uplse-v36` via `gds.yaml`, inspect Top-20 STA paths & `Metal3`/pin counts, verify `precheck` + `gl_test` | `src/config.json`, `src/constraint*.sdc`, `docs/TIMING_CLOSURE.md` | `check_gds_signoff.py` PASS, `precheck` PASS, `gl_test` 100% PASS; `nom_slow` setup **`≥ +0.5 ns` (target `+0.8–1.2 ns`)**, `fast` hold `≥ +0.15 ns`, `Metal3` GRT `0` ovf `≤ 72%`, pins `≤ 98k`. **Rollback to `v3.5-t35-green` if failed after 2nd attempt.** | **PENDING** |
| **T4.1** | **P2** | Dec 31–Jan 02 | **Full-PHY Isolated Clean-Room Overhaul (`F2` Fix):** isolated clean-room subagent updates `test/clean_golden.py` (full PHY/CRC/LUT/CDR/assert/reflex/parity/drive-fight/`SYS_STATUS[15]`); extend `test_t25_clean_room.py` to **≥ 1,000,000 random cycles** with random PHY/CRC/LUT/assert configs, periodic SPI internal-state readbacks, & coverage bins; publish honest **RTL-fix vs. spec-amendment ledger** | `test/clean_golden.py`, `test/test_t25_clean_room.py`, `docs/AI_VERIFICATION_LOG.md` | `0` mismatches across `≥ 1M` random cycles covering every PHY/CRC/LUT/assert/reflex bin; honest triage table published | **PENDING** |
| **T4.2** | **P2** | Jan 02–03 | **Unbounded Formal `mode prove` (`F5` Fix) + ≥ 8 Planted-Bug Negative Controls:** upgrade `pe_fifo`, `pe_crossbar` (incl. drive-fight/Hi-Z), `pe_plse` (stuffer/hold/CRC verdict), `pe_trace` (SRAM mutex), `pe_assert` (reflex/chain), `pe_prng` (+ `pe_fetch` w/ `F4` zero-assumption proof) to unbounded `mode prove` (`k-induction`); purge tautological assertions; add **≥ 8 automated planted-bug negative controls** in CI | `formal/pe_formal.sby`, `formal/pe_fetch_tb.sv`, `formal/assertions.sv`, `formal/run_neg_controls.py`, `.github/workflows/test.yaml` | 100% `mode prove` & meaningful `cover` witnesses PASS; **8/8** planted-bug negative controls **FAIL** as expected in CI | **PENDING** |
| **T4.3** | **P2** | Jan 04–05 | **Unmodified Third-Party CI Oracles:** wire `sigrok-cli` VCD oracle (RTL & GLS), real hardware captures from `sigrok-dumps` replayed into RX, stock **OpenOCD** (`remote_bitbang` adapter mode — JTAG/SWD), and **`scapy` + `zlib.crc32`** (full 1,526 B 10BASE-T Ethernet MTU frames) into `test.yaml` | `test/test_sigrok.py`, `test/test_openocd_bridge.py`, `test/test_scapy_eth.py`, `.github/workflows/test.yaml` | All external unmodified software oracles green in CI with zero self-graded shortcuts | **PENDING** |
| **T4.4** | **P3** | Jan 06–08 | **12–14 Oracle-Verified Protocols & 4 Killer Demos:** UART, SPI (M/S), I2C (C/T), USB-LS (TX/RX), 10BASE-T (1,526 B MTU + `scapy`), **CAN 2.0B + CAN-FD (CRC-17/21) Closed-Loop Error-Handling Conformance (Killer Demo #1)**, **MIPI I3C Basic/SDR Controller 4 MHz OD / 12 MHz PP (Killer Demo #2)**, JTAG/SWD (OpenOCD adapter), 1-Wire, LIN 2.1, MIL-STD-1553B (`30 clk/half-bit`), plus **Clock-as-Parameter** (`48` / `49.152 MHz` zero-jitter USB FS / S/PDIF / I2S) & **On-Silicon Self-Characterization** routine (Killer Demo #3) | `assembler/programs/*.pasm`, `test/test_killer_can_conformance.py`, `test/test_i3c_sdr.py`, `pico/self_char.py` | 12–14 protocols verified against unmodified counterparty or passive oracles (explicit transceiver/pad-RT caveats documented) | **PENDING** |
| **T5.1** | **P3** | Jan 08–09 | **Spec-to-Silicon Chain, PulseView `.sr` Exporter & `F11` Hygiene Scrub:** ship `assembler/pasm.py --verify-timing`, `tools/mtl2assert.py` (with explicit 2-rule rejection boundary), `tools/proto_infer.py`, **`tools/bench/uplse_sigrok.py`** (PulseView `.sr` export); scrub `pico/pin_mapping.md` local `file://` leaks (`F11`), fill `info.yaml` `discord`, audit `ERROR_ON_PDN_VIOLATIONS: false` | `assembler/pasm.py`, `tools/mtl2assert.py`, `tools/proto_infer.py`, `tools/bench/uplse_sigrok.py`, `pico/pin_mapping.md`, `info.yaml`, `docs/TIMING_CLOSURE.md` | Spec-to-Silicon YAML→Z3→CFG→MTL chain passes end-to-end; PulseView `.sr` round-trips into `sigrok-cli`; zero local path leaks | **PENDING** |
| **FREEZE** | **P3** | **Jan 10** | **🔒 HARD SILICON FREEZE (`v3.6-silicon-freeze`):** final reproducible CI GDS + `precheck` + `gl_test`, archive GDS SHA-256 + pre-committed unseen blind-trial protocol pool (`docs/BLIND_TRIAL.md`) before 23:59 AoE | `docs/BLIND_TRIAL.md`, git tag `v3.6-silicon-freeze` | Tag pushed; GDS SHA-256 & candidate pool locked. **Zero RTL/SDC/GDS edits after Jan 10 23:59 AoE.** | **PENDING** |
| **T5.2** | **P4** | Jan 11–12 | **Full-Chip Post-PnR Formal LEC (`eqy`):** compare gold pre-synth RTL (`src/*`, 3 SRAMs blackboxed) against frozen post-PnR netlist (`runs/wokwi/final/nl/*.nl.v` + IHP stdcell models, SRAMs blackboxed); 2-day timebox (fallback: synth-to-post-PnR `equiv_*`) | `formal/verify_lec.py`, `formal/uplse.eqy` | Every partition **PASS, `0` UNKNOWN** | **PENDING** |
| **T5.3** | **P4** | Jan 12 | **1-Day Post-Route SDF GLS Timebox:** annotate LibreLane's `runs/wokwi/final/sdf/nom_slow_1p08V_125C/*.sdf` on 2–3 core sequences (reset/SPI CDC, closed-loop CAN/reflex, SRAM fetch); if IHP `sg13cmos5l_stdcell.v` lacks `specify` blocks, document honestly alongside 3-corner OpenSTA + `eqy` LEC + `gl_test` | `test/test_sdf_gls.py`, `docs/TIMING_CLOSURE.md` | Pass zero-glitch slow-corner SDF GLS **or** candidly document PDK `specify` limitation within 1-day box | **PENDING** |
| **T5.4** | **P4** | Jan 13–14 | **Yosys `mcy` Mutation Testing:** `≥ 300` mutants across `pe_plse`, `pe_assert`, `pe_crossbar` with SAT-proven equivalent mutant filtering; **publish every surviving mutant** | `formal/mcy/`, `docs/AI_VERIFICATION_LOG.md` | **`≥ 90–95%`** non-equivalent kill rate + transparent survivor table published | **PENDING** |
| **T5.5** | **P4** | Jan 14–15 | **Cryptographic Post-Freeze `drand` Blind Trial (Killer Demo #2b):** pull named public `drand` round *after* `v3.6-silicon-freeze`, draw 3 unseen protocols from pool, implement firmware-only (zero RTL diff), verify on frozen post-PnR GLS + `sigrok-cli`, log wall-clock times & unchanged GDS SHA-256 | `docs/BLIND_TRIAL.md`, `assembler/programs/blind_*.pasm`, `test/test_blind_trial.py` | **3/3** blind draws pass frozen GLS + independent oracle with `git diff src/ == empty` | **PENDING** |
| **T6.1** | **P5** | Jan 16 | **Turnkey RP2350 Bring-Up Kit & Pmod Docs:** ship `pico/config.ini` (`120/60 MHz`), deselection reload script (~10 ms total for 6 KB @ 4 MHz Host SPI), pad round-trip self-characterization harness, & `docs/PMOD_HARDWARE.md` (electrical limits, pull-ups, transceivers, BOM) | `pico/config.ini`, `pico/reload.py`, `pico/self_char.py`, `docs/PMOD_HARDWARE.md` | Validated against Verilator; clear wiring split between TT Demo Board RP2350 & standalone Pico | **IN PROGRESS (`pico/` v3.1 done)** |
| **T6.2** | **P5** | Jan 16–17 | **Judge-Optimized `docs/WRITEUP.md`, `README.md` Scrub & 90-Second 5-Act Video:** remove run-ID walls from `README.md` (move to `docs/TIMING_CLOSURE.md`), label every simulated vs. silicon claim honestly, highlight `F1`–`F3` independent catches + triage table, record tight 90s video | `docs/WRITEUP.md`, `README.md`, `docs/info.md`, `docs/TIMING_CLOSURE.md` | Zero doc-vs-RTL contradictions; `tt_tool.py --check-docs` PASS; 90s video recorded & linked | **PENDING** |
| **T6.3** | **P5** | Jan 17–18 | **Public Release, Live `viewer` Check & Final Submission Audit:** flip repo public (Apache-2.0), enable GitHub Pages (`tt-gds-action/viewer`), verify fresh-clone reproduction & 100% green CI, submit ≥ 12h before **Jan 18, 2027, 11:59 pm AoE** | `.github/workflows/gds.yaml`, GitHub settings | Live public repo + green CI + live interactive die viewer + submission receipt archived | **PENDING** |

---

## 4. Phase Specifications & Historical Sprint Summary

### Completed History: Sprints S1–S3 (`v2.0` → `v3.1-t26-green` → `v3.5-t35-green`, Dec 09–25, 2026 — DONE)
- **S1 (`c920d92`):** Renamed to `tt_um_sandeep271958_uplse`, added 2-FF Host SPI CDC, migrated to `60.0 MHz` (`65.12 MHz` closed, `10/10` precheck, `20/20` GLS).
- **S2 (`v3.1-t26-green`, Run `49263969836`):** Hardened `3× RM_IHPSG13_1P_512x32_c2_bm_bist` via `SramClassic` + `trim_sram_lef.py` + `Project.ExtendPowerStripes` + `Project.BufferSramBoundary`, `pe_fetch.sv` + 2-word Skid FIFO, 32-bit ISA v3.1, `rst_sync_n`, 2-FF external pad syncs, and clean-room `clean_golden.py` (`66.40 MHz`, `30,659` stdcells, `0` viols, `10/10` precheck, `22/22` GLS).
- **S3 (`v3.5-t35-green`, Commit `5f22321`, Run `51819115355`):** Built 4-state TX/RX Mealy LUTs (`pe_plse.sv`) + Z3 prover (`linecode_verify.py`), signed-trim RX CDR, HW destuffer, TX+RX CRC, generic `XBAR_OD_MASK`/`PLSE_PAT_MATCH`, Tri-Modal 2 KB Wire Memory (`pe_trace.sv`), 2-rule × 5-type Temporal Assertion & `EQUIV_MITER` monitor (`pe_assert.sv`), and 32-bit Galois LFSR PRNG (`pe_prng.sv`); closed **`60.85 MHz`** slow (`+0.232 ns`), `97.63 MHz` typ, `147.89 MHz` fast (`+0.158 ns` hold), `35,902` stdcells (`60.03%` total util), `Metal3 = 71.17%`, `1.28 mV` IR drop, `0` viols, `precheck` PASS, **`45/45` `gl_test` PASS**.

### Active Execution: Phases 1–5 (U-PLSE v3.6, Dec 26, 2026 – Jan 18, 2027)

- **Phase 1 — Single Surgical `v3.6` Silicon Batch (Dec 26 – Dec 30, 5 days):**
  - Implement all **9 items** in §1.3 inside one clean branch (`s3/uplse-v36`), keeping `v3.5-t35-green` untouched on `main`.
  - Run `gds.yaml` once (at most one fix-up run allowed).
  - **Exit Gate:** `check_gds_signoff.py` PASS, `precheck` PASS, `gl_test` 100% PASS, `nom_slow` setup `≥ +0.5 ns` (target `+0.8–1.2 ns`), `fast` hold `≥ +0.15 ns`, `Metal3` GRT `0` overflow `≤ 72%`, routed pins `≤ 98k`. Report max/min RC corners if produced; otherwise state plainly that sign-off is nominal-RC only. **Hard rollback to `v3.5-t35-green` if failed after the second attempt.**

- **Phase 2 — Clean-Room Overhaul, Unbounded Formal & External Oracles (Dec 31 – Jan 05, 6 days):**
  - Close `F2` with isolated clean-room subagent modeling the full PHY/CRC/LUT/CDR/assert/reflex/parity/drive-fight/`SYS_STATUS[15]` stack across **`≥ 1,000,000` random cycles** with periodic SPI internal-state readbacks and coverage bins. Publish the exact count of triage mismatches that **fixed RTL vs. amended the spec**.
  - Close `F5` by moving `pe_fifo`, `pe_crossbar`, `pe_plse`, `pe_trace`, `pe_assert`, `pe_prng` (plus `pe_fetch` with `F4` interlock) to unbounded `mode prove` (`k-induction`) with **≥ 8 automated CI planted-bug negative controls that MUST FAIL**.
  - Wire unmodified `sigrok-cli`, `sigrok-dumps` real hardware captures, OpenOCD (`remote_bitbang` adapter mode), and `scapy` + `zlib.crc32` (1,526 B Ethernet MTU) into CI.

- **Phase 3 — Protocols, 4 Killer Demos, Spec-to-Silicon & Hard Silicon Freeze (Jan 06 – Jan 10, 5 days):**
  - Deliver 12–14 deeply oracle-verified protocols including Killer Demos 1–3 (§1.6), the Spec-to-Silicon refinement chain (`linecode_verify.py` → `pasm.py --verify-timing` → `mtl2assert.py` w/ explicit 2-rule rejection boundary), `proto_infer.py`, and PulseView `.sr` export (`tools/bench/uplse_sigrok.py`).
  - Complete `F11` cleanup (`pico/pin_mapping.md` local links, `info.yaml` `discord`, `ERROR_ON_PDN_VIOLATIONS` audit).
  - **🔒 Tag `v3.6-silicon-freeze` (Jan 10, 23:59 AoE):** lock GDS SHA-256 and pre-committed blind-trial pool (`docs/BLIND_TRIAL.md`). Zero RTL/SDC/GDS edits permitted afterward.

- **Phase 4 — Post-Freeze Formal LEC, SDF Timebox, Mutation & `drand` Trial (Jan 11 – Jan 15, 5 days):**
  - Run full-chip `eqy` LEC (pre-synth RTL vs. frozen post-PnR netlist, 3 SRAMs blackboxed; 100% PASS / 0 UNKNOWN; 2-day timebox w/ synth-to-post-PnR `equiv_*` fallback).
  - Run 1-day SDF GLS timebox on `runs/wokwi/final/sdf/nom_slow_1p08V_125C/*.sdf` (or candidly report IHP stdcell `specify` limitations).
  - Run Yosys `mcy` mutation testing (`≥ 300` mutants across `pe_plse`, `pe_assert`, `pe_crossbar`, SAT equivalent removal, target `≥ 90–95%`, **all survivors published**).
  - Execute cryptographic post-freeze `drand` blind trial (3 draws, firmware-only, `sigrok-cli` on frozen GLS, wall-clock times, `git diff src/ == empty`).

- **Phase 5 — Hardware Kit, Judge-Optimized Write-Up, 90s Video & Submission (Jan 16 – Jan 18, 3 days):**
  - Finalize `pico/` RP2350 kit (`config.ini`, reload, self-characterization, `docs/PMOD_HARDWARE.md`).
  - Publish `docs/WRITEUP.md`, scrub `README.md` (run-ID walls moved to `docs/TIMING_CLOSURE.md`), record **90-second 5-act video**:
    1. `(0–15 s)` One-sentence thesis + closed-loop CAN error-handling conformance demo running.
    2. `(15–35 s)` `drand` blind trial round → working protocol with frozen GDS SHA-256 on screen.
    3. `(35–55 s)` Proof stack: `eqy` LEC PASS, `mode prove` + failing negative controls, published `mcy` survivors.
    4. `(55–75 s)` Honest limits: `~93 ns` pad round-trip, impossible responder roles, on-silicon self-characterization.
    5. `(75–90 s)` Bug ledger reframed: `F1`–`F3`-class RTL bugs caught by independent verification + RTL-fix vs. spec-amendment count.
  - Flip repo public (Apache-2.0), enable Pages (`tt-gds-action/viewer`), verify fresh-clone CI, submit ≥ 12h prior to **Jan 18, 2027, 11:59 pm AoE**.

---

## 5. Risk Management Matrix (U-PLSE v3.6 — Updated Dec 26)

| Risk Event | Severity | Mitigation Strategy |
| :--- | :---: | :--- |
| **`v3.6` single silicon batch regresses `Metal3` (`> 72%` / `GRT-0116`) or slow slack (`< +0.232 ns`)** | **Critical** | Host-aligned CRC `(c')` saves `−200..300` cells and STA Fixes #1/#2 eliminate `400+` repair buffers, targeting *lower* cell count than `v3.5-t35-green`. Enforce **max 1 fix-up GDS run** and **hard rollback to `v3.5-t35-green`** if exit gate fails by Dec 30. |
| **Host-aligned universal 1–32b CRC `(c')` ripples across existing `.pasm`/tests** | **Medium** | Scope audit shows only ~4 test files (`sim_golden.py`, `test_t23_top_v31.py`, `test_t25_clean_room.py`, `test_t33_cdr_destuff_crc32.py`) and 3 `.pasm` files touch `PLSE_CRC_*`. Batch updates cleanly during `T3.6a`; rollback solely `(c')` only if regressions threaten Jan 2 cutoff. |
| **Full-chip `eqy` post-PnR LEC hits partition timeout / `UNKNOWN`** | **Medium** | Blackbox all 3 `RM_IHPSG13_1P_512x32` macros; partition by module (`pe_fifo`, `pe_shifter`, `pe_fetch`, `pe_plse`, `pe_crossbar`, `pe_trace`, `pe_assert`, `pe_prng`). Hard 2-day timebox with fallback to synth-netlist-to-post-PnR `equiv_*`. |
| **IHP `sg13cmos5l_stdcell.v` lacks full `specify` timing blocks for SDF GLS** | **Medium** | Timebox SDF GLS strictly to **1 day** (`T5.3`) using LibreLane's already-generated `nom_slow` SDF. If PDK models ignore back-annotation, document honestly alongside 3-corner OpenSTA + `eqy` LEC + structural `gl_test`. |
| **Clean-room model converges onto RTL via spec amendments (`F2`)** | **High** | Maintain strict subagent firewall (zero reads of `src/`/`sim_golden.py`). Log every triage mismatch in `docs/AI_VERIFICATION_LOG.md` with explicit **`RTL_BUG_FIXED` vs. `SPEC_AMENDED`** classification and publish counts openly in `docs/WRITEUP.md`. |
| **Post-freeze drift or schedule squeeze across remaining 23 days** | **High** | All Must-Do items complete before Jan 10 / Jan 16; `OPT-1`..`OPT-10` (§6) stay strictly locked behind early-finish gating. Protect Jan 16–18 purely for `pico/`, `WRITEUP.md`, 90s video, and public CI check. |
| **LibreLane pre-stripe `Checker.PowerGridViolations` vs. `ERROR_ON_PDN_VIOLATIONS: false`** | **Low** | `tools/check_gds_signoff.py` already enforces post-stripe `[INFO PSM-0040]` 100% `VPWR`/`VGND` connectivity and `0` `PSM-*` errors in `OpenROAD.IRDropReport`; explicitly audit and document in `docs/TIMING_CLOSURE.md` during `T5.1`. |

---

## 6. Tiered Optional / Early-Finish Acceleration Backlog (`OPT-1` .. `OPT-10`)

> [!IMPORTANT]
> **Strict Activation & Freeze-Safety Rule:** Optional items may **ONLY** be pulled when **every Must-Do exit gate in the active phase is 100% green ahead of schedule**. **ALL post-Jan-10 optional items (`OPT-1` .. `OPT-10`) are strictly zero-silicon-cost** — zero RTL, SDC, PDN, or GDS edits are permitted after `v3.6-silicon-freeze`.

- **Single Pre-Freeze Optional Polish (`OPT-S0`, Phase 1 Only):** Optional `exec_pending` register cloning or registering `assert_freeze_la → pe_trace` (`~2` cells, saves 1 logic level on Family C / cross-module trigger) — execute **ONLY** if GDS Attempt #1 already clears `≥ +0.8 ns` & `Metal3 < 70%` and a second GDS run is already scheduled for another reason.

### Tier A — Verification, Protocol Breadth & Live Hardware Multipliers
| ID | Optional Enhancement | Prerequisite / Cost | What It Closes / Competitive Edge |
| :---: | :--- | :--- | :--- |
| **`OPT-1`** | **Full 3-Corner Post-Route SDF GLS** (`nom_slow`, `nom_typ`, `nom_fast` across 5 silicon sequences: X-scrub/reset, 4 MHz Host SPI CDC burst, `hw_clear_go`, CAN/I3C/10BASE-T/USB-LS, and closed-loop reflex) | `T5.3` confirms IHP `sg13cmos5l_stdcell.v` `specify` / `$sdf_annotate` support; 0 cells | Closes **Omnibus**'s 3-corner SDF GLS benchmark |
| **`OPT-2`** | **Expand Oracle-Verified Protocol Library: 12–14 → 25+ Protocols** (SMBus PEC, MDIO Clause 22/45, PS/2, BiSS-C CRC-6, SSI, SD/MMC SPI CRC-7, SAE J2716 SENT, ARINC 429, FlexRay CRC-11/24, BLE 1M CRC-24, DMX512, MIDI, WS2812B, NEC IR, DHT22, DShot CRC-4, S/PDIF BMC & I2S @ `49.152 MHz`) — *strictly every added protocol must pass an independent oracle* | `T4.4` 100% green ahead of schedule; 0 cells | Closes **Splice** / **Omnibus** breadth while keeping zero unverified toys |
| **`OPT-3`** | **Scale Post-Freeze `drand` Blind Trial: 3 → 6–10 Unseen Protocols** on frozen post-PnR netlist + `sigrok-cli` | `T5.5` 3/3 PASS ahead of schedule; 0 cells | Beats **Splice**'s blind trial with cryptographic `drand` verifiability |
| **`OPT-4`** | **Live FPGA Hardware Bench Run** (if an iCE40 / ECP5 / Tang Nano / Artix-7 / Zynq board is on hand: map 3× `512×32` SRAM wrappers to BRAM, connect real SPI flash / I2C sensor / CAN transceiver, record scope/LA captures & live pad self-characterization) | Available FPGA hardware + 1 spare day; 0 ASIC cells | Closes **MarcosAsh**'s live ECP5 bench proof advantage |
| **`OPT-5`** | **I2C / UART-Scoped Live Inline GDB MITM Proxy** (`tools/bench/gdb_mitm_server.py`, verified headless via `gdb --batch` using `watch` / `set var` / `continue` over I2C SCL stretch & UART inter-byte pause — *explicitly excludes SWD due to `~93 ns` pad turnaround*) | `T4.4` + `T5.5` green; 0 cells | Reclaims **Chameleon**'s signature interactive wire-debugger demo cleanly |

### Tier B — Industrial Bench & Compiler Ecosystem
| ID | Optional Enhancement | Prerequisite / Cost | What It Closes / Competitive Edge |
| :---: | :--- | :--- | :--- |
| **`OPT-6`** | **Wireshark Live Capture `extcap` Plugin** (`tools/bench/uplse_extcap.py`) streaming captured 10BASE-T Ethernet, USB-LS, CAN, I2C, and I3C frames from `pe_trace`/`STREAM_RX` as live PCAPNG packets | `T5.1` `.sr` exporter done; 0 cells | Turns U-PLSE into a drop-in industrial bench instrument |
| **`OPT-7`** | **WaveDrom-to-PASM Compiler** (`tools/wavedrom2pasm.py`) converting WaveDrom JSON datasheet timing diagrams directly into `.pasm` code or `REPLAY` RLE wire-memory vectors | `T5.1` `pasm.py --verify-timing` done; 0 cells | Matches **Sangam**'s datasheet-to-waveform authoring UX |
| **`OPT-8`** | **`tools/linecode_verify.py` v2** adding compositional FSM synthesis (`compose(stuffer, coder)`), subset-construction RX generation from TX specs, Karp mean-cycle rate proof, and empirical vs. analytical CDR drift validation curves | `T5.1` done; 0 cells | Matches **Linecraft**'s formal line-coding rigor & enriches TVLSI/DAC paper |

### Tier C — Judge Experience & Open-Hardware Polish (Strictly Post-Freeze)
| ID | Optional Enhancement | Prerequisite / Cost | What It Closes / Competitive Edge |
| :---: | :--- | :--- | :--- |
| **`OPT-9`** | **GitHub Pages Interactive Browser Playground** (`docs/playground/`, Pyodide/WASM running `pasm.py --verify-timing`, `sim_golden.py`, `linecode_verify.py`, and `mtl2assert.py` with inline waveform viewer + direct link to `tt-gds-action/viewer`) | All Phase 4 proofs green; 0 cells | Closes **Omnibus** / **Chameleon** zero-install judge UX |
| **`OPT-10`** | **KiCad "U-PLSE Universal PHY Pmod"** (`hardware/pmods/`, CERN-OHL-P-2.0) — schematic + BOM first (switchable I2C/I3C pull-ups + fast level translator, 3.3V CAN transceiver, 10BASE-T coupler, USB-LS 1.5 kΩ D- pull-up + 27 Ω termination, SMA scope trigger tap); PCB routing only if ≥ 6h spare | `T6.1` `docs/PMOD_HARDWARE.md` done; 0 cells | Turnkey open-hardware companion ready for March 2027 shuttle silicon |
