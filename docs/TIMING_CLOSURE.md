# Physical Design & Multi-Corner Timing Closure Guide

**Target Technology:** IHP 130nm CMOS5L (`ihp-sg13cmos5l`)  
**Top Module:** `tt_um_sandeep271958_uplse`  
**Die Allocation:** Tiny Tapeout 8×4 Tiles (`1724.16 × 710.64 µm` die, `1208172.67 µm²` core area)  
**Target Clock Frequency:** **60.0 MHz** (`CLOCK_PERIOD = 16.667 ns`, matched to RP2350 demo board `120 MHz / 2` integer PLL)

> [!NOTE]
> **Active Sign-Off & `v3.6` Green Sign-Off (Dec 29, 2026 — See §§6.6–6.21):** Sections 1–6.4 record Sprint S1 (`v2.0`) timing-closure history; **Section 6.6** records the Sprint S2 (`v3.1-t26-green`) **`66.40 MHz`** `3× 512×32` SRAM sign-off (`Run 49263969836`); **Section 6.7** records `T3.4a-GDS` (`Run 50148582413`, `64.03 MHz`); **Section 6.19** records the protected `main` baseline **U-PLSE v3.5 (`v3.5-t35-green`, Commit `5f22321`, Run `51819115355`, `60.85 MHz`)**; and **Section 6.21** records the **100% GREEN U-PLSE v3.6 milestone (`v3.6-t36b-green`, branch `s3/uplse-v36`, Silicon Commit `7ce2d3f`, Attempt #17 Run `52513514220`, `65.25 MHz` `nom_slow` / `+1.3422 ns` setup, `+0.2116 ns` `nom_fast` hold, `68.57%` `Metal3` `0/0/0` ovf, `93,578` GPL pins, `0` DRC/LVS/slew/cap/antenna/overlap, `0.508 mV` IR drop, `precheck` PASS, `49/49` `gl_test` PASS — all pre-silicon metrics simulated, nominal-RC; see [`docs/MILESTONE_V36_GREEN.md`](MILESTONE_V36_GREEN.md))**.

---

## 1. Architectural Choices for Physical Implementation

1. **Balanced Instruction RAM Muxing & Combinational Depth Optimization (`src/pe_core.sv`, `src/pe_plse.sv`, `src/pe_shifter.sv`):**
   - In the Sprint S1 baseline, each 32 × 18-bit micro-engine instruction array is structured as a synchronous DFF register file feeding an explicit 2-stage balanced read tree (`gen_imem_mux1` 4:1 -> `comb_imem_mux2` 8:1).
   - Post-RCX diagnostics from run `48245018585` identified 38–42 logic-level cones through the single-cycle `pe_core` -> `pe_plse` -> `pe_crossbar` combinational loop, a `16×5` combinational divider multiplier (`eff_div_nz * bt`), 5 duplicated per-opcode dynamic pin-write loop decoders, duplicated `read_pin_range` barrel shifters, and deep combinational `ena` gating.
   - Applied cycle-exact RTL timing optimizations (verified bit-for-bit across all differential tests):
     - **Deferred `16×5` Sub-Bit Multiplier (`pe_plse.sv`):** Registered operand capture (`mul_pending_q`, `mul_div_q`, `mul_bt_q`) moves `mul_div_q * mul_bt_q` cleanly onto the Cycle `T+1` FF-to-FF path (since `half_pt >= 1` is only evaluated starting at `bit_phase_cnt == 1`), eliminating the deepest 41–42 level `pc -> bit_total_clks` cone.
     - **`ena` Flip-Flop Isolation (`pe_core.sv`, `pe_plse.sv`):** Separated `raw_core_clk_en = core_en && (div_cnt == 16'd0)` from `ena` inside combinational execution/shaping/hold trees and pushed `ena` directly to the flip-flop / FIFO / shifter enables, cutting the 38-level `ena` cone (`54` violations) to shallow FF-enable logic.
     - **Unified Shared Pin Shifters & LUT Masks (`pe_core.sv`, `pe_shifter.sv`):** Replaced duplicated `read_pin_range` calls with one pre-shifted `pins_in_shifted_24` (parallel to `imem` read), collapsed 5 per-opcode dynamic pin-write loops (`OUT`/`MOV`/`SET` `PINS`/`PINDIRS`) into a single shared 24-bit shifter with statically precomputed `out_pin_mask_24`/`set_pin_mask_24`, and replaced runtime `(1 << c) - 1` subtractors with constant mask LUTs without redundant masking.
     - **Shannon-Expanded CRC & Precomputed Deglitch Choices (`pe_plse.sv`):** Precomputed `crc_step_0_w`/`crc_step_1_w` and per-pin filter outcomes `(val_if0, val_if1)` purely from FF state so incoming data selects via a single mux stage.
2. **Host SPI 2-FF CDC & Direct MISO Flop (`src/pe_host_spi.sv`, `src/pe_crossbar.sv`):**
   - External asynchronous `HOST_CS_N`, `HOST_SCLK`, and `HOST_MOSI` inputs pass through dedicated 2-FF synchronizers (`cs_n_sync_q`, `sclk_sync_q`, `mosi_sync_q`) clocked at `60.0 MHz`, bounding reliable Host SPI operation to **`<= 5.0 MHz` (`f_clk / 12`)**.
   - `uo_out[0]` (`HOST_MISO`) is driven directly from `pe_host_spi.miso_bit_reg` (`spi_miso_out`), bypassing the secondary crossbar register stage in `pe_crossbar` to shave one clock period off MISO turnaround while keeping `uo_out[7:1]`, `uio_out[7:0]`, and `uio_oe[7:0]` cleanly FF-registered.
3. **Split Setup/Hold Uncertainty & Explicit SDC (`src/constraint.sdc`):**
   - Wired via `PNR_SDC_FILE` and `SIGNOFF_SDC_FILE` in `src/config.json`: `create_clock -name clk -period 16.667`, `set_clock_uncertainty -setup 0.25`, `set_clock_uncertainty -hold 0.08`, `set_clock_transition 0.15`, `set_false_path -from [get_ports rst_n]`, `input_delay / output_delay = 3.333 ns` (20% of period), and `set_load 0.01 pF` (10 fF). Splitting hold uncertainty from blanket `0.25 ns` -> `0.08 ns` eliminates over-constrained `sg13cmos5l_dlygate4sd3_1` hold-buffer bloat (`2,355` cells in run `48245018585`).
4. **Isolated U-PLSE Combinational Hold & Loopback Paths (`src/pe_plse.sv`):**
   - `comb_plse_hold` depends strictly on registered counter state (`active_out_rem`, `hold_rem_ticks`, `stuffed_pending`), eliminating combinational timing loops across `pe_core` <-> `pe_plse`.
   - `irq_host_clr_mask` clears `irq_flags` at `posedge clk` without bypassing into combinational `pe_crossbar.irq_flags`, removing a pad-to-pad feedthrough path between Host SPI inputs (`ui_in[2:0]`) and `STATUS_IRQ` (`uo_out[1]`).

---

## 2. Tiny Tapeout LibreLane 3.1 Configuration (`src/config.json`)

| Parameter | Configured Value | Purpose |
| :--- | :--- | :--- |
| `CLOCK_PERIOD` | `16.667` | **60.0 MHz** RP2350-aligned system clock constraint |
| `PNR_SDC_FILE` / `SIGNOFF_SDC_FILE` | `"dir::constraint_pnr.sdc"` / `"dir::constraint.sdc"` | Split over-constrained P&R (`11.5 ns`, `-hold 0.12`) from `60.0 MHz` signoff (`16.667 ns`, `-hold 0.08`) |
| `SYNTH_STRATEGY` / `SYNTH_ABC_BUFFERING` / `SYNTH_SIZING` | `"DELAY 1"` / `false` / `false` | Fast ABC mapping without long `buf_1` daisy chains (`MAX_FANOUT_CONSTRAINT: 16`); OpenROAD Resizer handles critical upsizing |
| `MAX_FANOUT_CONSTRAINT` | `16` | Prevents 9–10 stage `buf_1` chains on high-fanout `imem` mux selectors |
| `PL_TARGET_DENSITY_PCT` | `40` | Matches `~32%` core utilization to prevent placement clustering and `Metal3` routing congestion |
| `GRT_ADJUSTMENT` | `0.25` | Follows OpenROAD `[GRT-0704]` guidance, relieving routing congestion and preserving clock NDR |
| `PL/GRT_RESIZER_HOLD_SLACK_MARGIN` | `0.04` / `0.04` | Avoids `sg13cmos5l_dlygate4sd3_1` hold-buffer bloat (`0` hold buffers in `48521488653`) while preserving `>= +0.10 ns` fast-corner hold margin |
| `PL/GRT_RESIZER_SETUP_SLACK_MARGIN` | `0.25` / `0.25` | Harmonized with `11.5 ns` `constraint_pnr.sdc` so `ResizerTimingPostGRT` upsizes/swaps weak `_1` gates before RCX |
| `DESIGN_REPAIR_MAX_SLEW/CAP_PCT` | `60` / `60` (`GRT`: `65` / `65`) | Cleanly clears post-RCX MaxSlew/MaxCap (`0` violations) without over-buffering |
| `DESIGN_REPAIR_BUFFER_OUTPUT_PORTS` | `true` | Buffers heavy output pad nets to eliminate post-RCX max-cap / max-slew violations |
| `TOP/BOTTOM_MARGIN_MULT` & `LEFT/RIGHT_MARGIN_MULT` | `1` / `1` & `6` / `6` | Matches `ttihp-verilog-template` (`3.78 µm` top/bottom margin so `Metal4` PDN stripes stay `<= 10 µm` from die edges per `precheck` `pin_check`) |
| `PDN_MULTILAYER` / `PDN_VWIDTH` / `PDN_VPITCH` | `false` / `2.1` / `50.0` | Omits shuttle-forbidden `TopMetal1` stripes and meets `>= 2.1 µm` `Metal4` power-stripe width for `precheck` |
| `RUN_ANTENNA_REPAIR` / `GRT,DRT_ANTENNA_REPAIR_MARGIN` | `true` / `20` | Automatic antenna repair with 20% safety margin before/during DRT |
| `RUN_MAGIC_DRC` / `RUN_KLAYOUT_DRC` | `false` / `true` | Disables Magic's `>42 min` full-chip DRC hang while enforcing native Foundry KLayout DRC in both LibreLane and `precheck` |

*(Watchdog protection: `.github/workflows/gds.yaml` sets `timeout-minutes: 180` on `gds`, `120` on `precheck`, `90` on `gl_test`, and `30` on `viewer` gated by `github.event.repository.has_pages`; `.github/workflows/test.yaml` sets `timeout-minutes: 20` on all jobs.)*

---

## 3. Observed Baseline Measurements & Target Signoff Gates

### Historical Baseline CI Measurements (v2.0 DFF-IMEM, Prior to Sprint S1/S2)
- **Run `48004739093` (`DELAY 4`, 48 MHz):** `36,698` post-synth cells (`9,393` ABC buffers), `Metal3` `84%` congestion (`1,041` GRT overflow), `STAPostPNR` slow corner `-5.945 ns` setup WNS (`37.3 MHz`), `61–65` `MaxCap`, `181` `MaxSlew`.
- **Run `48098694602` (`AREA 2`, `MAX_FANOUT=8`, `HOLD=0.20/0.30`, `Magic.DRC` enabled):**
  - Synthesis: `25,655` cells (`337,915.67 µm²`, `2,582` FFs); `STAPrePNR` slow corner `71.81 MHz`.
  - Buffer bloat: `RepairDesignPostGPL` inserted `3,026` `buf_1` fanout buffers; `ResizerTimingPostCTS` + `PostGRT` inserted `5,905` `sg13cmos5l_dlygate4sd3_1` hold buffers (`9,024` timing repair buffers total -> `35,229` routed cells, `470,043.91 µm²`, `38.9%` util).
  - Global Routing: `Metal2 42.76%`, `Metal3 47.00%`, `Metal4 4.38%` (`0` GRT overflow).
  - Detailed Routing: `24,210` initial iter-0 violations, completed in **`86m 51s`** with **`0` DRT violations** and **`0` antenna violations**.
  - **`STAPostPNR` (Post-RCX Extracted):** `nom_slow_1p08V_125C` = **`43.6127 MHz`** (`92` setup viols, `50` max slew, `2` max cap, `0` hold); `nom_typ_1p20V_25C` = **`69.4503 MHz`**; `nom_fast_1p32V_m40C` = **`105.9708 MHz`** (`0` hold viols).
  - **`IRDropReport` (`nom_typ_1p20V_25C`):** `VPWR` worst drop `0.02%` (`1.93e-04 V`), `VGND` worst drop `0.01%` (`1.66e-04 V`), `100%` grid connectivity (`[INFO PSM-0040]`).
  - **Timeout Cause:** `Magic.DRC` started at `17:39:27Z` on `112,914` total instances (including decaps/fills) with `RLIMIT_NOFILE=65536` (`Tcl_Version<9` slow warning) and hit the `150m` workflow watchdog at `18:21:44Z`.
  - **North-Edge Pin Verification (`tt_block_8x4_pgvdd.def`):** Confirmed all 43 block I/O pins sit on the north edge (`y = 709.64..710.64 µm`, `x = 29.61..191.19 µm`), leaving the south edge (`y = 3.78 µm`) clear for Sprint S2 SRAM placement.

- **Run `48245018585` (`DELAY 1`, 60 MHz, `tt_um_sandeep271958_uplse`, Dec 9–10):**
  - Physical checks **100% clean**: `TrDRC: 0`, `KLayoutDRC: 0`, `Magic illegal overlaps: 0`, `Netgen LVS: 0` (`Circuits match uniquely`), `Antenna: 0` (`146` diodes), `Disconnected pins: 0`, `IRDropReport: 0 violations` (`VPWR` worst `0.000528 V`, `VGND` worst `0.000543 V`, `34,193` routed cells / `38.50%` utilization across `1,165,280 µm²` core).
  - **`STAPostPNR` (Post-RCX Extracted):** `nom_fast_1p32V_m40C` = **`102.86 MHz`** (`+5.6127 ns` setup WS, `+0.0548 ns` hold WS, `0` setup/hold viols); `nom_typ_1p20V_25C` = **`68.44 MHz`** (`+1.5440 ns` setup WS, `27` MaxSlew, `1` MaxCap); `nom_slow_1p08V_125C` = **`43.01 MHz`** (`-6.5830 ns` WNS, `-1200.42 ns` TNS, `417` setup viols: `363` reg-to-reg from `c1_pc`, `c1_pin_base[2]`, `c0_pc` + `54` `ena`, `470` MaxSlew worst `4.2605 ns`, `8` MaxFanout, `1` MaxCap `0.3027 pF`).
  - **Root Causes Proven From Extracted OpenROAD/Yosys Logs:**
    1. `06-yosys-synthesis` (`DELAY 1` `&nf` w/o sizing/buffering) emitted 100% `_1` drive cells (`0` `_2`/`_4` comb cells), and `OpenROAD.ResizerTimingPostGRT` stopped after only `11` upsizes at `+0.257 ns` GRT margin under pre-RCX wire cap (`0.0969 fF/µm`) — then `OpenROAD.RCX` coupling extraction (`396,498` coupling caps) exposed overloaded `_1` nets (`_41056_/Y` `0.284 pF` -> `4.23 ns` slew / `3.03 ns` gate delay, `_41045_/Y` `0.303 pF` -> `3.88 ns` slew / `2.75 ns` delay).
    2. Pre-PNR Yosys logic depth reached **42 levels** (`c0/c1_pc -> imem -> execute -> 16×5 mul -> pe_plse -> bit_total_clks`) and **38 levels** from `ena`.
    3. Blanket `0.25 ns` hold uncertainty (`constraint.sdc`) + `0.05` hold margin inserted **`2,355 sg13cmos5l_dlygate4sd3_1`** hold buffers (`6,409` timing buffers total), contributing to `Metal3 63.92%` GRT demand and `87m 43s` DRT runtime.

### Target Signoff Gates (Tracked in CI)
- **Sprint S1 Gate (`.github/workflows/gds.yaml` + `precheck` + `gl_test`):** Complete `gds` without timeout, `0` KLayout DRC errors, `0` Netgen LVS mismatches, `0` antenna violations, `0` hold violations, passing `precheck` & `gl_test`, and improved post-RCX slow-corner Fmax (full **60.0 MHz** slow-corner closure targets Sprint S2 pipelined SRAM fetch if single-cycle 32×18 DFF muxing remains below 60 MHz in `nom_slow_1p08V_125C`).
- **Sprint S2–S5 Final Tapeout Gate:** `>= 60.0 MHz` (`16.667 ns`) closed cleanly across `nom_slow_1p08V_125C` / `nom_typ_1p20V_25C` / `nom_fast_1p32V_m40C` (`>= +0.25 ns` hold margin, `0` slew/cap/DRC/LVS/antenna violations, `100%` SRAM PDN stripe IR-drop connectivity).

### 6.2 Run `48503654670` Forensics & Constraint-Split Closure (`nom_slow_1p08V_125C` `49.69 MHz` -> `60+ MHz`)

- **Observed Baseline Progress (`gds` Run `48503654670`, commit `04420f2`):**
  - **Pre-PNR (`12-openroad-staprepnr`):** `0` setup violations across all corners (`+6.588 ns` `ena`, `+8.254 ns` `c0_pc`, `+8.487 ns` `c1_pc`), confirming the RTL optimizations eliminated the previous combinational bottlenecks (`ena` post-PNR in-to-reg violations dropped `54 -> 0` with `+2.880 ns` slack).
  - **Physical & Electrical Progress:** `0` Hold violations (`+0.0035 ns` fast / `+0.0993 ns` slow / `+0.1375 ns` typ, `0` hold buffers), `0` MaxCap violations (`2 -> 0`), `0` KLayout DRC, `0` Netgen LVS, `0` Antenna, `26,854` stdcells (`31.29%` util), `nom_fast` `120.14 MHz`, `nom_typ` `78.85 MHz`.
  - **Remaining Blocker (`57-openroad-stapostpnr` `nom_slow_1p08V_125C`):** `Fmax = 49.69 MHz` (`WNS = -3.4574 ns`, `TNS = -229.40 ns`, `140` setup violators across only 5 startpoints: `u_core1.pc[1:0]`, `u_core0.pc[2:1]`, and `u_plse0` `c0_plse_line[7]`), plus `63` MaxSlew warnings (worst `3.256 ns` vs `2.5074 ns`).
- **Two OpenROAD Flow Root Causes Identified:**
  1. **`buf_1` Daisy Chains & `MAX_FANOUT_CONSTRAINT: 8`:** ABC (`buffer -N 8; dnsize -D 16667.0`) plus `GlobalPlacement`/`RepairDesignPostGPL` buffered the 144-load `u_core*.pc[1:0]` `imem` mux trees into 9–10 series `sg13cmos5l_buf_1` stages (`place5040..place5015` = `3.02 ns` on `c1_pc_unused[1]`; `place4775..place4759` = `3.70 ns` on `c1_pc_unused[0]`).
  2. **`4.96 ns` GRT-to-RCX Optimism Gap:** Because `PNR_SDC_FILE` used the `16.667 ns` signoff SDC, `ResizerTimingPostCTS` performed `0` upsizes and `ResizerTimingPostGRT` saw GRT `WNS = +1.227 ns`, resized only `2` instances (`+1.499 ns`), and left critical `_1` gates (`nor4_1` `1.49 ns`, `o21ai_1` `1.56 ns`, `nand4_1` `2.44 ns` / `3.25 ns` slew) un-upsized prior to `OpenROAD.RCX`.
- **Fixes Applied:**
  - Split `src/constraint_pnr.sdc` (`PNR_SDC_FILE`: `11.5 ns` period, `2.3 ns` max I/O delay, `-setup 0.25`, `-hold 0.12`) from `src/constraint.sdc` (`SIGNOFF_SDC_FILE`: `16.667 ns`, `-hold 0.08`), forcing OpenROAD `GlobalPlacement`, `ResizerTimingPostCTS`, and `ResizerTimingPostGRT` to aggressively upsize/unbuffer/clone critical cones before RCX while preserving healthy fast-corner hold margins (`PL/GRT_RESIZER_HOLD_SLACK_MARGIN: 0.04`).
  - Disabled `SYNTH_ABC_BUFFERING` / `SYNTH_SIZING`, raised `MAX_FANOUT_CONSTRAINT: 16`, lowered setup margins to `0.25 ns` (harmonious with `repair_timing -hold` against `11.5 ns` P&R), and tightened pre-RCX slew/cap margins (`60%` GPL / `65%` GRT).
  - Simplified `comb_eff_reg_pins` / `comb_eff_next_pins` in `src/pe_plse.sv` via shared `plse_mask_24` / `plse_mask_p1_24` one-hot masks, removing redundant 5-bit adders and variable pin decoders on the `c0_plse_line[7]` loopback path.

### 6.3 Run `48521488653` (`19a3ee3`) 60 MHz Timing Closure & Precheck / `gl_test` / `viewer` Diagnostics

- **Observed Post-RCX STA & Physical Signoff (`57-openroad-stapostpnr` / `final/metrics.json` in `48521488653`):**
  - **`nom_slow_1p08V_125C`:** **`Fmax = 64.87 MHz`** (`Setup WS = +1.2513 ns`, `Hold WS = +0.2118 ns`, `0` setup/hold/slew/cap viols).
  - **`nom_typ_1p20V_25C`:** **`Fmax = 103.41 MHz`** (`Setup WS = +5.8219 ns`, `Hold WS = +0.2001 ns`, `0` viols).
  - **`nom_fast_1p32V_m40C`:** **`Fmax = 157.79 MHz`** (`Setup WS = +8.3764 ns`, `Hold WS = +0.1050 ns`, `0` viols).
  - **Area & Physical Signoff:** `27,492` standard cells (`32.08%` util), `0` hold buffers, `79` setup buffers (`44-openroad-resizertimingpostgrt`), `0` KLayout DRC, `0` Netgen LVS, `0` Antenna (`76` diodes), `0` IR-drop violations, `0` Magic illegal overlaps.
- **Root Causes Identified in Downstream CI Jobs (`48521488653`) & Fixes Applied:**
  1. **`precheck` (cancelled at `30m` + LEF/PDN template mismatch):**
     - `klayout_ihp_pin_label` passed in `11s`, then `klayout_sg13cmos5l` (`ihp-sg13cmos5l.drc` full tiled flat + connectivity deck across `3,653,608` polygons) exceeded the custom `timeout-minutes: 30` watchdog at `26m04s` (`timeout-minutes` raised to `120`, aligning with upstream un-capped workflow defaults).
     - Inspecting extracted `tt_submission/tt_um_sandeep271958_uplse.lef` against `tt-support-tools/precheck/pin_check.py` and `tech_data.py` revealed three latent `ihp-sg13cmos5l` PDN mismatches vs. `TinyTapeout/ttihp-verilog-template`: (a) default `PDN_MULTILAYER: true` generated shuttle-forbidden `TopMetal1` stripes; (b) default `PDN_VWIDTH: 1` emitted `1.0 µm` Metal4 stripes below `power_pins_min_width = 2.1 µm`; and (c) default `TOP/BOTTOM_MARGIN_MULT: 4` placed Metal4 stripes at `y = 14.90..695.74 µm` (`14.9 µm > 10.0 µm` edge limit). Added `"PDN_MULTILAYER": false`, `"PDN_VWIDTH": 2.1`, `"PDN_VPITCH": 50.0`, `"TOP/BOTTOM_MARGIN_MULT": 1`, `"LEFT/RIGHT_MARGIN_MULT": 6`, and `"IO_PIN_H/V_LENGTH": 2` to `src/config.json`. (All `43` DEF signal pins passed `pin_check` geometry with `0` mismatches.)
  2. **`gl_test` (failed in `28s`):** `TinyTapeout/tt-gds-action/gl_test@ttihp27a` runs `make clean` (without `GATES=yes`) in an environment installing only `iverilog` (not `verilator`), whereas `test/Makefile` defaulted `SIM ?= verilator` when `GATES` was unset (`Makefile.verilator:21: *** Unable to locate command 'verilator'`). Changed `test/Makefile` default to `SIM ?= icarus` unconditionally (matching `ttihp-verilog-template`; `test.yaml` passes `SIM=verilator`), raised `gl_test` `timeout-minutes` to `90`, and verified all `2,630` synthesized `sg13cmos5l_dfrbpq_*` flip-flops clear `X` within `2` synchronous `!rst_n` cycles.
  3. **`viewer` (failed in `13s`):** `actions/deploy-pages@v5` returned HTTP `404` because the repository is currently private (`has_pages: false`). Gated `viewer` in `.github/workflows/gds.yaml` with `if: ${{ github.event.repository.has_pages }}` so CI stays green while private and auto-deploys once Pages is enabled.

### 6.4 Run `48544934574` (`c920d92`, Dec 10) Full Green CI Signoff (GDS + Precheck + GLS + RTL + Docs)

- **All Active CI Workflows Passed Cleanly on `c920d92`:**
  - **`test` (`48544934424`):** `formal-symbiyosys` (**9/9** `PASS`, `bitwuzla`), `golden-and-verilator` (**20/20** `PASS`), `cocotb-rtl` (**20/20** `PASS`, `0` skips).
  - **`docs` (`48544934522`):** **PASS**.
  - **`gds` (`48544934574`):** `gds` (`95m 40s`), `precheck` (`71m 22s`), and `gl_test` (`3m 50s`) all **PASS** (`viewer` cleanly `skipped` while private).
- **Observed Post-RCX Multi-Corner Signoff Metrics (`tt_submission/stats/metrics.csv`):**
  - **`nom_slow_1p08V_125C`:** **`Fmax = 65.12 MHz`** (`Setup WS = +1.3103 ns`, `Hold WS = +0.2162 ns`, `0` setup/hold/slew/cap viols).
  - **`nom_typ_1p20V_25C`:** **`Fmax = 103.85 MHz`** (`Setup WS = +5.8885 ns`, `Hold WS = +0.1948 ns`, `0` viols).
  - **`nom_fast_1p32V_m40C`:** **`Fmax = 156.88 MHz`** (`Setup WS = +8.4700 ns`, `Hold WS = +0.1047 ns`, `0` viols).
  - **Area, Routing & Power:** `27,513` stdcells (`30.98%` utilization across `1718.40 × 703.08 µm` core), `0` hold buffers, `65` setup buffers (`44-openroad-resizertimingpostgrt`), `total wirelength = 1,989,476 µm` (`Metal2 45.08%`, `Metal3 57.09%`, `Metal4 0.98%`, `0` GRT/DRT overflow), `total power = 13.27 mW`, `0` KLayout DRC, `0` Netgen LVS (`Circuits match uniquely`), `0` Antenna (`78` cells / `65` diodes), `0` Magic illegal overlaps, `100%` PG connectivity (`VPWR`/`VGND`: `35` `Metal4` stripes each, `2.1 µm` wide, `y = 3.56..707.08 µm`, `0` `TopMetal1`, `0.03%` / `0.382 mV` worst IR drop; note `13` cells exceed the library `8`-fanout soft guideline due to `MAX_FANOUT_CONSTRAINT: 16` with `0` slew/cap/timing impact).
- **Downstream Validation Results:**
  - **`precheck` (`10/10` ✅):** `KLayout pin label`, `KLayout SG13CMOS5L DRC` (`68m 29s`, `0` violations in `drc_sg13cmos5l.xml`), `zero_area`, `Checks` (zero `TopMetal1`), `Pin check` (`43` IO + `Metal4` PG), `Boundary`, `Layer`, `Cell name`, `Analog pin`, `Verilog syntax`.
  - **`gl_test` (`TESTS=20 PASS=20 FAIL=0 SKIP=0`):** Executed `4.53 ms` (`~272k` cycles) across the structural post-layout netlist in `166.77s` with Icarus Verilog 13.0.

### 6.5 Run `49022295334` (`s2/t20-sram-smoke` `277ea24`, Dec 13) — 3× `512×32` Foundry SRAM Chassis Signoff (`T2.0` / `T2.1`)

- **Physical De-Risking Verdict:** **100% PASS** across all 3 `RM_IHPSG13_1P_512x32_c2_bm_bist` macros (`x = [228.16, 722.72, 1217.28], y = 3.78, FS`) on the `8×4` `ihp-sg13cmos5l` die:
  - **`gds` (`45m 26s`, `150960919798`):** **`SramClassic`** (`trim_sram_lef.py` stripping the phantom `Metal4 OBS` band across `VDD!`/`VDDARRAY!` column gaps `y = 39.085..45.205 µm`) + `Project.ExtendPowerStripes` + `_netgen.json` backslash-escape fix (`\VDD!`, `\VSS!`, `\VDDARRAY!`).
    - **`OpenROAD.IRDropReport`:** `[INFO PSM-0040] All shapes on net VPWR / VGND are connected`, worst IR drop **`0.02%`** (`2.17e-04 V` `VPWR`, `2.16e-04 V` `VGND`).
    - **`KLayout.DRC`:** **`0` violations** (~7 min runtime on native `ihp-sg13cmos5l` runset).
    - **`Netgen.LVS`:** **`Circuits match uniquely.`** (`0` LVS errors).
    - **Routing / Overlaps / Antenna / Power:** `0` DRT DRC errors, `0` Magic illegal overlaps, `0` antenna violations (`25` diodes), `0` critical disconnected pins, `0` max-fanout violations, `1.31 mW` total power.
    - **Post-RCX STA:** `nom_slow_1p08V_125C` setup WS **`+8.8389 ns`** (`0` setup viols), `nom_fast_1p32V_m40C` hold WS **`+0.2307 ns`** (`0` hold viols). *(Non-blocking note for `T2.2`: `25` max-slew and `15` max-cap warnings remain on the dummy wrapper's shared `A_BM`/unbuffered `A_DOUT` nets; `T2.2` will isolate per-macro `A_DOUT` capture flops adjacent to each SRAM pin face to bring both to `0`.)*
  - **`precheck` (`6m 1s`, `150960888823`):** **10/10 ✅** (`0` `<item>` entries in `drc_sg13cmos5l.xml`; `0` `TopMetal1` shapes; `45` LEF pins; `VPWR` `66` / `VGND` `65` `Metal4` stripes `min_w = 2.1 µm`, `y = 3.56..707.08 µm`).
  - **`gl_test` (`34s`, `150960888572`):** **`TESTS=3 PASS=3 FAIL=0 SKIP=0`** (`test_reset_and_io_hygiene`, `test_three_banks_byte_mask_and_address_bits`, `test_random_sram_stress_and_ena_gate`) on the post-layout structural gate netlist with IHP behavioral SRAM Verilog models.
  - **`test` (`49022295349`) & `docs` (`49022295323`):** **PASS** (`formal-symbiyosys` 8/8, `cocotb-rtl` 3/3, `golden-and-verilator` 13/13 + `95`-word 3-bank Verilator smoke).

### 6.6 Run `49263969836` (`s2/v31-sram-core` `1192892`, Dec 14) — Sprint S2 `T2.6` Physical Reality Checkpoint #1 Sign-Off

- **Diagnostic Progression (Attempts #2 → #6 across Real ISA v3.1 + 3× `512×32` SRAM RTL):**
  | Metric | Attempt #2 (`32158ce`) | Attempt #3 (`c7d6c43`) | Attempt #4 (`92f2518`, `49242683643`) | **Attempt #6 (`1192892`, `49263969836`)** |
  | :--- | :---: | :---: | :---: | :---: |
  | **`nom_slow` Setup WS (`Fmax`)** | `-1.359 ns` (`55.48 MHz`) | `-0.778 ns` (`57.32 MHz`) | `+2.0772 ns` (`68.54 MHz`) | **`+1.6060 ns` (`66.40 MHz`, `0` viols)** |
  | **`nom_fast` Hold WS** | `+0.1508 ns` | `+0.2018 ns` | `+0.2006 ns` | **`+0.2015 ns` (`0` viols)** |
  | **Max-Slew / Max-Cap Viols** | `7` / `1` | `23` / `9` | `18` / `6` *(SRAM pins only; `0` stdcell)* | **`0` / `0` across ALL corners & pins** |
  | **Stdcell Count / Util / Total Util** | `29,782` / `39.3%` / `51.3%` | `33,631` / `43.8%` / `55.0%` | `30,413` / `40.3%` / `52.1%` | **`30,659` / `40.69%` / `52.43%`** |
  | **KLayout DRC / LVS / Ant / Overlap** | `—` | `—` | `0 / 0 / 0 / 0` | **`0 / 0 / 0 / 0` + `10/10` Precheck** |

- **Root Causes & Surgical Closure Fixes (`4b46668` → `92f2518` → `1192892`):**
  1. **Combinational Depth & Area/Routing Relief (`4b46668`):** Narrowed `exec_instr` decode (`32b -> 16b`), precomputed one-hot 24-bit side-set masks, decoupled `osr_pre_refill_en`/`isr_in_data` from core stall cones, and switched `src/config.json` to `SYNTH_STRATEGY: "AREA 2"`, `PL_TIMING_DRIVEN: true`, `MAX_WIRE_LENGTH: 450`, and tighter slew/cap margins (`40/45` GPL, `50/55` GRT). Attempt #4 closed `68.54 MHz` with `0` stdcell violations across all 30,413 cells.
  2. **Deterministic North-Face SRAM Boundary Buffering (`Project.BufferSramBoundary`, `buffer_sram_pins.tcl`, `1192892`):** Eliminated the remaining 18 SRAM input slew violations (`sg13cmos5l_dlygate4sd3_1` hold buffers sharing `A_DIN`/`A_REN` with internal gates and `_1`-only `and2_1` on `A_MEN`) and 6 `u_sram_imem0/A_DOUT` max-cap violations (buffers legalized south of the north pin face in the west stdcell pocket) by inserting **`228` `sg13cmos5l_buf_4` boundary buffers** (`132` input + `96` output) post-CTS at `my1 + 12.0 µm`, legalizing via `detailed_placement -max_displacement {50 18}` (`south_of_pinface=0`, `max_pin_dist=31.36 µm`), locking them (`+ FIXED`), and shielding them from post-GRT resizer unbuffering via `RSZ_DONT_TOUCH_RX: "^sram_(in|out)(buf|net)_"` plus `set_max_capacitance 0.025` on `A_DOUT*`.
- **Verified Post-RCX STA & Physical Sign-Off (`49263969836` / `tt_um_sandeep271958_uplse`):**
  - **`nom_slow_1p08V_125C`:** Setup WS = **`+1.6060 ns`** (**`Fmax = 66.40 MHz`**), Hold WS = **`+0.2714 ns`**, `0` setup/hold/slew/cap violations.
  - **`nom_typ_1p20V_25C`:** Setup WS = **`+6.1688 ns`** (**`Fmax = 95.25 MHz`**), Hold WS = **`+0.2282 ns`**, `0` violations.
  - **`nom_fast_1p32V_m40C`:** Setup WS = **`+8.6500 ns`** (**`Fmax = 124.73 MHz`**), Hold WS = **`+0.2015 ns`**, `0` violations.
  - **Area, Routing & Sign-Off:** `30,659` stdcells + `3× RM_IHPSG13_1P_512x32_c2_bm_bist` (`40.69%` stdcell / `52.43%` total util), `2,055` `dlygate4sd3_1`, `1,895,784 µm` wirelength (`Metal2: 654,125 µm`, `Metal3: 1,132,462 µm`, `Metal4: 109,196 µm`, `TopMetal1: 0 µm`, `211,391` vias), `0` DRT DRC, `0` KLayout DRC (`6,661,079` polygons), `0` Netgen LVS (`Circuits match uniquely.`), `0` Antenna (`93` `antennanp`), `0` Magic overlaps, `1` soft antenna-diode fanout marker (`<= 15`), `IRDropReport`: `[INFO PSM-0040]` 100% `VPWR`/`VGND` connected (`ir__drop__worst = 0.551 mV`, `ir__voltage__worst = 1.2 V`, `VGND` worst `0.930 mV`, avg `5.63e-5 V` / `5.77e-5 V`).
  - **Downstream CI Verification (`49263969836`, `49263969875`, `49263969846`):** `tools/check_gds_signoff.py` **PASS**, `precheck` **10/10 PASS** (`8m 19s`), `gl_test` **`TESTS=22 PASS=22 FAIL=0 SKIP=0`** (`6.17 ms` structural GLS w/ behavioral SRAMs, `5m 49s`), `test` (`formal-symbiyosys`, `golden-and-verilator`, `cocotb-rtl`) **PASS**, `docs` **PASS**.

### 6.7 `T3.4a` Pre-Adjudicator Physical Forensics & Congestion/Antenna Tuning (`s3/uplse-v31`)

Before starting `T3.4b–T3.4d` (`pe_trace`, `pe_assert`, `pe_prng`), we ran `gds.yaml` physical reality checks on the `T3.4a` Core PHY (4-state TX/RX FSMs, signed-trim RX CDR, HW destuffer, TX+RX `CRC-32`, generic `PLSE_PAT_MATCH`, and fault triggers):

1. **Run `50011477566` (`37845ae`, Initial `T3.4a`):**
   - Synthesized `28,775` standard cells (`~19%` larger `pe_plse` comb logic than `T2.6`); hit `Metal3 80.39%` congestion (`2,860` GRT overflows) and `[RSZ-3006]` during `RepairDesignPostGRT` when upstream resizers tried to buffer SRAM input nets around locked north-face `sram_inbuf` cells.
2. **Commit `2ce3f69` & Run `50024803809` (`Cancelled at 180m` in DRT Pass 4):**
   - **What Worked (`pe_plse` Refactor + Repairable `sram_prebuf`):** Refactoring `pe_plse` trimmed synthesis down to **`26,906` cells** (`352,185 µm²`, `2,528` FFs), eliminated `[RSZ-3006]` completely (`RepairDesignPostGRT` passed), cut PostCTS setup repair to `108` buffers / `127` upsizes, cut `Metal3` GRT overflow **`2,860 -> 2` (`72.76%`)**, and ended `ResizerTimingPostGRT` with **`+0.161 ns` setup / `+0.170 ns` hold** vs. `12.8 ns` PnR clock.
   - **Four Root Causes of the `180m` Timeout Proven in Logs (`115,756` lines):**
     1. **`MAX_FANOUT_CONSTRAINT: 7` GPL Buffer Explosion:** OpenROAD's `GlobalPlacement` `repair_design` flagged **`1,254` fanout violations** (mostly 8-bit registers/bytes/SRAM lanes) against limit `7` and inserted **`4,541` buffers** (`+3,276` gcells net, inflating placement congestion `+22.35%` to `0.5819`). Meanwhile, IHP `sg13cmos5l` Liberty defines `max_fanout = 8` and `tools/check_gds_signoff.py` already accommodates `<= 15` benign post-DRT antenna-diode soft fanout counts under strict `max_slew = 0` & `max_cap = 0`.
     2. **`PL_TARGET_DENSITY_PCT: 48` + Single-Row `sram_prebuf` Wall:** Bumping target density `45 -> 48` and co-locating all `132` `sram_prebuf` at `my1 + 16.0 µm` only `6 µm` above `228` `sram_inbuf`/`outbuf` at `my1 + 10.0 µm` created a `360`-buffer north-face congestion wall and `30,856` iter-0 DRT shorts (`101m` Pass 1).
     3. **`HOLD_SLACK_MARGIN: 0.20` Hold-Buffer Over-Insertion:** PostCTS cleared `1,976/1,977` hold endpoints to `-0.023 ns` (raw `+0.177 ns` + `0.08 ns` uncertainty) with just `222` buffers, then inserted **`1,910` extra hold buffers (`2,132` total, `55.4%` util)** chasing `0.17 -> 0.20 ns`.
     4. **Post-`DiodeInsertion` `ResizerTimingPostGRT` Antenna Cascade (`+33m`):** `OpenROAD.RepairAntennas` cleared antennas to `0`, after which `OpenROAD.ResizerTimingPostGRT` inserted `78` setup + `18` hold buffers (`MAX_WIRE_LENGTH: 650`), leaving **`79` post-DRT net antenna violations** that triggered 3 additional DRT passes (`90 -> 7 -> 1` diodes) until hitting `180m`.
3. **Initial Congestion/Antenna Fix & Run `50061022827` (`419e196`):**
   - Applied `MAX_FANOUT_CONSTRAINT: 8` (`constraint_pnr.sdc` `set_max_fanout 8`), `PL_TARGET_DENSITY_PCT: 43`, `GRT_ADJUSTMENT: 0.22`, `HOLD_SLACK_MARGIN: 0.16`, `SETUP_SLACK_MARGIN: 0.15`, `MAX_WIRE_LENGTH: 480`, `GRT/DRT_ANTENNA_MARGIN: 30/15`, and two-pass staggered `Project.BufferSramBoundary` (Pass 1 locking `228` `sram_inbuf`/`outbuf` at `my1 + 8 µm`, `south_of_pinface=0, max_pin_dist=28.59 µm`; Pass 2 fanning `132` repairable `sram_prebuf` across `my1 + 24/32/40 µm`).
   - **Result (`50061022827`):** `Build GDS` finished completely in **`120m`** (`60m` under timeout; `0` GRT overflow: `Metal2 54.97%`, `Metal3 73.01%`, `Metal4 6.98%`; `33,477` stdcells, `44.38%` stdcell / `55.39%` total util, `2,098,676 µm` WL), closing **`0` setup viols (`63.02 MHz` / `+0.1435 ns` overall, `+1.1892 ns` r2r)**, **`0` hold viols (`+0.1090 ns` fast)**, **`0` max-cap**, **`0` KLayout DRC / DRT DRC / LVS / Antenna / Magic overlap**, `<= 0.0067 pF` across all `sram_innet`/`sram_outnet` pins, and **`100%` IR-drop (`0.572 mV`)**.
   - **Remaining Failure Caught by Strict Signoff (`BUG-13`):** Only **`design__max_slew_violation__count = 5`** in **`nom_slow_1p08V_125C`** (`0` in `typ` and `fast`). Extracting `/tt_um_sandeep271958_uplse.nom.spef` proved all SRAM signal pins were tiny (`<= 0.0067 pF`), while loose `MAX_TRANSITION_CONSTRAINT: 1.5` (`set_max_transition 1.5` + `GRT_DESIGN_REPAIR_MAX_SLEW_PCT: 50` = `0.75 ns` `typ` ceiling) + `12.8 ns` / `0.15` setup margin left heavy cross-die `_1`-driven nets (`c0_fault_cfg[9]` `0.2346 pF`, `c1_crc_val[6]` `0.2152 pF`, `c0_fault_cfg[14]` `0.1713 pF`, `place7102`/`place7078` `0.169/0.166 pF`) un-upsized in `typ` before crossing slow-corner Liberty `max_transition`.
4. **Closure Tightening & `50108564604` Verification (`BUG-13` Resolved -> `BUG-14` CI Timeout):**
   - Tightening `MAX_TRANSITION_CONSTRAINT: 1.0` (`constraint_pnr.sdc` `set_max_transition 1.0`), `DESIGN/GRT_DESIGN_REPAIR_MAX_SLEW/CAP_PCT: 45/40` & `45/45`, `MAX_WIRE_LENGTH: 420`, `constraint_pnr.sdc` `period 12.2` + `SETUP_SLACK_MARGIN: 0.22`, `HOLD_SLACK_MARGIN: 0.18`, and `GRT/DRT_ANTENNA_MARGIN: 35/10` in run `50108564604` (`981e81d`) **closed every LibreLane sign-off gate with `0` violations**: `design__max_slew_violation__count = 0` (all 3 corners), `design__max_cap_violation__count = 0`, `timing__setup_vio__count = 0` (`nom_slow` `Fmax = 65.0918 MHz`, `+2.0315 ns` r2r, `+0.1282 ns` worst overall on `ena`), `timing__hold_vio__count = 0` (`nom_fast` `+0.1879 ns`), `route__drc_errors = 0`, `antenna__violating__nets = 0`, `klayout__drc_error__count = 0`, `design__lvs_error__count = 0`, `magic__illegal_overlap__count = 0`, `OpenROAD.IRDropReport` `100%` `VPWR`/`VGND` connected (`0.488 mV` worst drop), `34,550` stdcells (`45.75%` stdcell / `56.49%` total util), and `2,159,266 µm` wirelength.
   - However, `50108564604` hit the `180m` `.github/workflows/gds.yaml` watchdog (`BUG-14`): LibreLane + KLayout DRC + Netgen LVS completed at `152m` (`111m47s` in `DetailedRouting` due to `+1,073` repair/hold buffers plus runner CPU variance), after which `tt_tool.py --create-png` exceeded `rsvg-convert`'s `500000` referenced-element cap (`19:37:00Z`) and was still running single-threaded `cairosvg` fallback when killed at `20:02:44Z` (`180m`) before `check_gds_signoff.py`, `precheck`, and `gl_test` ran.
   - **Fix Applied:** Raised `.github/workflows/gds.yaml` `gds` `timeout-minutes` `180 -> 240` (retaining stock `TinyTapeout/tt-gds-action@ttihp27a`) and trimmed excess buffer bloat (`HOLD_SLACK_MARGIN: 0.18 -> 0.17`, `MAX_WIRE_LENGTH: 420 -> 450`, `DESIGN_REPAIR_MAX_SLEW/CAP_PCT: 45/40 -> 50/45`, `GRT_DESIGN_REPAIR_MAX_SLEW/CAP_PCT: 45/45 -> 50/50`) while keeping `MAX_TRANSITION_CONSTRAINT: 1.0`, `constraint_pnr.sdc` `12.2 ns` / `set_max_transition 1.0`, `SETUP_SLACK_MARGIN: 0.22`, and `GRT/DRT_ANTENNA_MARGIN: 35/10`.
5. **Verified Full Green `T3.4a-GDS` Sign-Off (`930afaf` — Runs `50148582413` / `50148582429` / `50148582402`):**
   - **CI Workflow Completions:** `gds` (`50148582413`, `183m12s` incl. `21m17s` `cairosvg` fallback `22,723,781 B` preview PNG), `precheck` (`11m40s` PASS — KLayout `pin_label`/`sg13cmos5l`/`zero_area`, top macro name, `TopMetal1` forbidden layers, `prBoundary`, pin check, Yosys Verilog syntax), `gl_test` (`19m22s`, `GATES=yes` structural netlist + `3×` IHP SRAMs: **`TESTS=36 PASS=36 FAIL=0 SKIP=0`**), `test` (`50148582429`: `T2.2b` `4/4`, `T2.3` `8/8`, `cocotb-rtl` **`36/36`**, `golden` `13/13`, `verilator` **`36/36`** incl. `225,042` diff cycles, `T2.5` clean-room `4/4` `106,100` active cycles, `sby` **`11/11` PASS** incl. `fetch_prove` k-induction, `linecode_verify.py --z3` `9/9` binary PROVED + `5/5` unittest OK), and `docs` (`50148582402` `44s` PASS). *(Note: `viewer` skipped only because GitHub Pages is off on the private repo until `T6.3`.)*
   - **Multi-Corner Post-RCX STA (`OpenROAD.STAPostPNR`):**
     - **`nom_slow_1p08V_125C`:** **`Fmax = 64.0295 MHz`**, Setup WS = **`+0.9761 ns`** overall / **`+1.1287 ns`** r2r, Hold WS = **`+0.1581 ns`** overall / **`+0.5361 ns`** r2r, `0` setup/hold/slew/cap violations.
     - **`nom_typ_1p20V_25C`:** **`Fmax = 101.2012 MHz`**, Setup WS = **`+5.5761 ns`** overall / **`+6.9704 ns`** r2r, Hold WS = **`+0.1673 ns`** overall / **`+0.3069 ns`** r2r, `0` setup/hold/slew/cap violations.
     - **`nom_fast_1p32V_m40C`:** **`Fmax = 152.4652 MHz`**, Setup WS = **`+8.2299 ns`** overall / **`+15.3698 ns`** r2r, Hold WS = **`+0.1577 ns`** overall / **`+0.1577 ns`** r2r, `0` setup/hold/slew/cap violations.
   - **Area, Routing, SPEF & PDN (`tools/check_gds_signoff.py` PASS):** `34,430` stdcells + `3×` `RM_IHPSG13_1P_512x32_c2_bm_bist` (`45.44%` stdcell / `56.24%` total util), `22` hold buffers, `121` antenna diodes, `0` GRT overflow (`Metal2 55.84%`, `Metal3 72.59%`, `Metal4 7.29%`), `2,146,463 µm` DRT WL (`Metal2: 684,162 µm`, `Metal3: 1,269,504 µm`, `Metal4: 192,796 µm`, `247,024` vias), `sram_innet` (`132` nets) max **`0.005504 pF`** and `sram_outnet` (`96` nets) max **`0.006405 pF`** (`10×` under `0.064 pF` IHP `A_DOUT` limit), `0` DRT/KLayout DRC, `0` Netgen LVS (`Circuits match uniquely.`), `0` Antenna, `0` Magic overlap, `2` soft `antennanp` fanouts (`<= 15`), and `OpenROAD.IRDropReport` **`[INFO PSM-0040]` 100% `VPWR`/`VGND` connected** (`ir__drop__worst = 0.604 mV`, `VGND` worst `0.469 mV`).

### 6.8 `T3.4b` GDS Timeout Forensics & `BUG-18` Area/PnR Closure for `T3.5` (`f0bdb00` → Feature-Complete v3.5)

- **CI Result on `T3.4b` (`f0bdb00`):** `test` ([`50226479102`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/50226479102): `golden-and-verilator`, `formal-symbiyosys` incl. `trace_bmc`/`trace_cover`, `cocotb-rtl` `40/40`) and `docs` ([`50226479096`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/50226479096)) **PASSED**; `gds` ([`50226479177`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/50226479177)) was **cancelled at `4h0m16s`** inside `OpenROAD.DetailedRouting` Iter 5 (`63,956 -> 34,666 -> 29,867 -> 6,951 -> 3,589` viols remaining; `precheck` & `gl_test` skipped).
- **Exact Forensics (`50226479177` vs. Green `T3.4a-GDS` `50148582413`):**
  | Stage | `T3.4a-GDS` (`50148582413`) | `T3.4b` (`50226479177`) | Delta / Cause |
  | :--- | :---: | :---: | :--- |
  | **Yosys Post-Synth** | `26,906` (`2,528` FFs, `352,185 µm²`) | **`29,508` (`2,849` FFs, `389,064 µm²`)** | `+2,602` cells (`+321` FFs) unshared `pe_trace` regs |
  | **GPL + PostGPL Repair** | `31,161` (`52.0%` util, `1,774k` HPWL) | **`34,139` (`55.3%` util, `1,940k` HPWL)** | `+1,636` PostGPL bufs (`1,099` slew, `627` long wire) |
  | **CTS** | `31,579` (`52.9%` util) | **`34,623` (`56.4%` util)** | `+446` clk bufs |
  | **ResizerTimingPostCTS** | `+96` setup, **`+1,784` hold bufs** | **`+151` setup, `+2,085` hold bufs** | `HOLD_SLACK_MARGIN: 0.17` on top of `0.08` uncert (`+5.0%` area!) |
  | **GlobalRouting (GRT)** | `Metal3 73.76%`, **`0` ovf**, `2,818k` WL | **`Metal3 82.13%`, `5,838` ovf**, `3,934k` WL | Crossed `~59%` util congestion cliff |
  | **PostGRT Repair + Timing** | `+410` design, `+61` setup, `+22` hold (`34,355`, `0` ovf) | **`+1,322` design, `+191` setup, `+106` hold (`38,885`, `61.0%` util, `4,767` ovf)** | Detour cascade saturated `Metal2/3/4` |
- **Three Root-Cause Fixes Applied Ahead of Feature-Complete `T3.5` GDS (`BUG-18`):**
  1. **Mutually-Exclusive `src/pe_trace.sv` Register Compaction (`-77` FFs + shared adders/comparators):** Merged `clear_cnt_q`/`rpl_idx_q`/`stx_word_idx_q`/`srx_word_idx_q` -> `eng_idx_q[9:0]`, `delta_cnt_q`/`rpl_hold_cnt_q` -> `cnt14_q[13:0]`, `prev_bus_q`/`srx_lo_q`/`{replay_oe_q,replay_val_q}` -> `aux16_q[15:0]`, and `stx_hi_half_q`/`srx_hi_half_q` -> `half_sel_q` (keeping `trace_rd_buf_q` separate).
  2. **Multi-Corner Hold & Setup Margin Calibration ([`src/config.json`](../src/config.json), [`src/constraint_pnr.sdc`](../src/constraint_pnr.sdc)):** All 4 OpenROAD resizers run full 3-corner (`nom_fast`/`nom_slow`/`nom_typ`). Lowered `PL/GRT_RESIZER_HOLD_SLACK_MARGIN` `0.17 -> 0.09` (retaining `set_clock_uncertainty -hold 0.08` -> `>= +0.16–0.17 ns` raw fast margin while shedding `~1,200–1,600` redundant `dlygate4sd3_1` buffers), relaxed `constraint_pnr.sdc` `12.2 -> 13.5 ns` (`74.1 MHz` slow target, `+3.17 ns` over-constraint vs `16.667 ns`, `input/output delay 2.70`), and set `PL/GRT_RESIZER_SETUP_SLACK_MARGIN: 0.15`.
  3. **Multi-Corner Design-Repair Calibration ([`src/config.json`](../src/config.json)):** Kept `MAX_TRANSITION_CONSTRAINT: 1.0`, `MAX_FANOUT_CONSTRAINT: 8`, and `A_DOUT` `set_max_capacitance 0.025` intact while adjusting `DESIGN/GRT_DESIGN_REPAIR_MAX_SLEW_PCT` `50 -> 25/30` (`~0.70–0.75 ns` slow ceiling), `MAX_CAP_PCT` `45/50 -> 30/30`, and `MAX_WIRE_LENGTH` `450 -> 550`. *(Bundled with `T3.4c` `pe_assert.sv` and `T3.4d` `pe_prng.sv` into the single `T3.5` checkpoint; `4 -> 2` rule fallback remains ready if slow setup `< +1.0 ns`.)*

### 6.9 `T3.5` GDS Timeout Forensics & `BUG-19` Native `RESET_B` / Comb-Sharing Fix (`ed9cee9` → `T3.5` Retry)

- **CI Result on `ed9cee9`:** `test` (`51367304736`: `golden-and-verilator`, `formal-symbiyosys` `16/16` + `z3` `9/9`, `cocotb-rtl` `45/45`) and `docs` (`51367304784`) **PASSED**; `gds` (`51367305736`, job `158702755797`) was **cancelled at `4h0m16s`** inside `OpenROAD.DetailedRouting` Iter 4 (`137,526 -> 88,172 -> 77,430 -> 45,769` DRT viols; `precheck`/`gl_test`/`viewer` skipped).
- **Exact Forensics (`51367305736` vs. Green `T3.4a-GDS` `50148582413`):**
  | Stage | `T3.4a-GDS` (`50148582413`) | `T3.5` Attempt #1 (`51367305736`) | Root Cause / Delta |
  | :--- | :---: | :---: | :--- |
  | **Yosys Post-Synth** | `26,906` (`2,528` FFs, `352,185 µm²`) | **`34,342` (`3,215` FFs, `448,577 µm²`, `120,057` pins)** | `+7,436` cells (`3,313` `tiehi`, sync-reset gates, unshared comb) |
  | **GPL Density / HPWL** | `43%` -> `52.0%` (`1,774k µm`) | **`[GPL-0302]` clamp `0.43 -> 0.56 -> 0.7459` (`2,181k µm`)** | `+71,007 µm²` pin-density inflation (`+29.94%` routability inflate) |
  | **ResizerTimingPostCTS** | `+96` setup, `+1,784` hold bufs | **`+32` setup, `+225` hold bufs** | `BUG-18` `HOLD_SLACK_MARGIN: 0.09` worked (`-1,559` vs `T3.4a`!) |
  | **BufferSramBoundary / GRT** | `0` ovf (`Metal3 73.76%`, `2,818k µm`) | **`39,973` cells, `Metal3 93.50%` (`21,429` Metal3 / `23,684` ovf, `4,772k µm`)** | Sole horizontal layer `Metal3` saturated |
  | **PostGRT Repair + Timing** | `+410` design, `+61` setup, `+22` hold | **`+1,346` design, `+193` setup, `+17` hold (`41,592` cells, `21,830` ovf)** | Detour cascade drove DRT Iter 0 to `137,526` viols |
- **Zero-Feature-Cut Fixes Applied (`BUG-19`, Keeping All 4 `pe_assert` Rules Intact):**
  1. **Native IHP Async-Assert / Sync-Release `RESET_B` (`$_DFF_PN0_`):** `sg13cmos5l_dfrbpq_1` is the sole DFF in `sg13cmos5l` (`$_DFF_PN1_` is unmapped). Converting `>97%` of FFs across `tt_um_sandeep271958_uplse.v` and all 10 submodules from sync reset to `always_ff @(posedge clk or negedge rst_n)` (driven by glitch-free 2-FF `rst_sync_n`, using raw zero-reset XOR default for constant non-zero resets and keeping only `86` dynamic-reset FFs in `pe_shifter`/`pe_plse` synchronous) eliminates `~3,100+` `tiehi` cells and `~2,989` D-input reset muxes (`~48,000 µm²`).
  2. **Bit-Exact Combinational Sharing (`pe_assert.sv`, `pe_core.sv`, `pe_trace.sv`):** Unified `3 -> 1` `16:1` `r_pin_b` muxes, `3 -> 1` 8-bit masked comparators, `6 -> 1` 16-bit `<` comparator + 2-bit `em_primed`, and `3 -> 1` 14-bit saturation clamps per rule in `pe_assert.sv`; unified `ADD`/`SUB` and `TIME` subtract/compare in `pe_core.sv`; unified `cnt14 ± 1` and `rpl_raw_delta ± 1` in `pe_trace.sv`.
  3. **GPL Density & Formal `async2sync` Sync:** Gently bumped `PL_TARGET_DENSITY_PCT` `43 -> 45` (keeping `HOLD_SLACK_MARGIN: 0.09`, `SETUP_SLACK_MARGIN: 0.15`, `MAX_FANOUT: 8`, `MAX_TRANSITION: 1.0`, `constraint_pnr.sdc` `13.5 ns`) and added `async2sync` + `!rst_n` guards across all formal tasks (`pe_formal.sby`, `pe_fetch.sby`, `assertions.sv`, `pe_fetch_tb.sv`, `pe_prng.sv`, `pe_assert.sv`).

### 6.10 `T3.5` Attempt #2 Forensics (`51423084448`) & `BUG-20` Area Compaction + `4 -> 2` Rule Fallback (`8366178` → `T3.5` Attempt #3)

- **CI Result on `8366178` (`BUG-19`):** `docs` ([`51423084497`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51423084497), `38s`) and `test` ([`51423084453`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51423084453): `golden-and-verilator`, `formal-symbiyosys` **`17/17` SBY + `9/9` Z3 + `5/5` tests**, `cocotb-rtl` **`45/45`**) **PASSED**. `gds` ([`51423084448`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51423084448)) was **cancelled at `4h0m16s`** inside `OpenROAD.DetailedRouting` Iter 4 (`131,097 -> 39,813` viols @ Iter 3; `precheck`/`gl_test`/`viewer` skipped).
- **Exact Congestion Cliff (`50148582413` Green vs. Failed `T3.4b`/`T3.5` Runs):**
  | Metric | **Green `T3.4a-GDS` (`50148582413`)** | Failed `T3.4b` (`50226479177`) | Failed `T3.5` #1 (`51367305736`) | Failed `T3.5` #2 (`51423084448`) |
  | :--- | :---: | :---: | :---: | :---: |
  | **Yosys Cells / FFs / `tiehi`** | `26,906` / `2,528` / `2,626` | `29,508` / `2,849` / `~2,849` | `34,342` / `3,215` / `3,313` | **`30,538` / `3,197` / `184`** |
  | **Yosys Movable Area** | **`352,259 µm²`** | `389,064 µm²` | `448,665 µm²` | **`418,018 µm²`** (`+65.8k` vs green) |
  | **PostCTS Hold Buffers** | `+1,784` (`+30.5k µm²`) | `+2,085` | `+225` | **`+250` (`+5.0k µm²`)** |
  | **Pre-GRT Movable Area** | **`431,922 µm²`** | `~465k µm²` | `~505k µm²` | **`479,047 µm²`** (`+47.1k` vs green) |
  | **GRT `Metal3` % / Overflows** | **`72.59%` / `0` ovf** | `82.13%` / `5,838` ovf | `93.50%` / `21,429` ovf | **`91.21%` / `16,800` (`18,360` tot)** |
  | **GRT WL / DRT Iter 0** | `2,819k µm` / `28,612` (`->0`) | `3,934k µm` / `63,956` | `4,772k µm` / `137,526` | `4,529k µm` / `131,097` |
- **Empirical Target & `BUG-20` Fixes Applied (`418k -> ~356k–363k µm²` Yosys / Pre-GRT `< 431.9k µm²`):**
  1. **Pre-Approved `pe_assert` `4 -> 2` Rule Fallback (`src/pe_assert.sv`, `src/pe_host_spi.sv`, `docs/ARCHITECTURE.md`):** Scaled rule slots `4 -> 2` (`ASSERT_CTRL` mask `16'h3333`, `ASSERT_IDX` mask `8'h3D`, `ASSERT_STATUS` `[1:0]`/`[5:4]`, `ASSERT_LOG` `[0]`/`[1]=0`, `Rule 0 > Rule 1`) while retaining **all 5 rule types**, `ASSERT_LOG`, LA freeze, `STATUS_IRQ`, `PROTO_OUT` scope trigger, and `total_violation_count`. Updated isolated `test/clean_golden.py` solely from `docs/ARCHITECTURE.md`.
  2. **Bit-Exact Zero-Feature-Loss Datapath Sharing:**
     - `src/pe_shifter.sv`: Unified `12 -> 4` 16-bit barrel shifters via pure-wire `bitrev16` around 2 shared right shifters + shared `mask_lut` (`0` `UNOPTFLAT` warnings).
     - `src/pe_core.sv`: Unified `8 -> 2` 24:1 `pin_in_filt` muxes (`JMP`/`WAIT`/`CDR_SYNC`), `4 -> 2` 24-bit mask shifters, narrowed `oe` shifter & storage to physical 8 bits (`uio_oe[7:0]`), unified `6 -> 2` 11:1 × 16-bit RF source muxes (`MOV`/`IN`/`ALU srcA`), and shared `JMP`/`TIME (+imm10)`/`ALU (ADD/SUB)` 16-bit add/sub.
     - `src/pe_trace.sv`: Eliminated `stx_word_q` + `stx_valid_q` (`-33` FFs), serving `STREAM_TX` directly from FF-buffered `skid_buf_q[0]` with identical `Cycle C3` latency and `0`-bubble back-to-back streaming.
     - `src/pe_plse.sv` & `src/pe_host_spi.sv`: Pruned 6 redundant 16-bit CDR/phase comparators in `pe_plse.sv` and factored shared 9-bit pointer incrementers + non-zero 16-bit clamp in `pe_host_spi.sv`.
  3. **PnR Density:** Returned `PL_TARGET_DENSITY_PCT` `45 -> 43` in `src/config.json` (retaining `SYNTH_STRATEGY: "AREA 2"`, `MAX_FANOUT: 8`, `MAX_TRANSITION: 1.0`, `HOLD_SLACK_MARGIN: 0.09`, `SETUP_SLACK_MARGIN: 0.15`, `GRT_ADJUSTMENT: 0.22`, `constraint_pnr.sdc` `13.5 ns`).

### 6.11 `T3.5` Attempt #3 Forensics (`51510108723`) & `BUG-21` Floorplan S2 + PnR + RTL Compaction (`8163b08` → `T3.5` Attempt #4)

- **CI Result on `8163b08` (`BUG-20`):** `docs` ([`51510108903`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51510108903), `3m42s`) and `test` ([`51510108750`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51510108750): `golden-and-verilator`, `formal-symbiyosys` **`17/17` SBY + `9/9` Z3**, `cocotb-rtl` **`45/45`**) **PASSED**. `gds` ([`51510108723`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51510108723)) was **cancelled at `4h0m16s`** inside `OpenROAD.DetailedRouting` Iter 3 (`119,187 -> 78,692 -> 65,948 -> cancel@Iter3`; `precheck`/`gl_test`/`viewer` skipped).
- **Real Multi-Pin Cell & Routing Comparison (`50148582413` Green vs. `51510108723` Failed):**
  | Metric | **Green `T3.4a-GDS` (`50148582413`)** | Failed `BUG-20` (`51510108723`) | Delta / Exact Cause |
  | :--- | :---: | :---: | :--- |
  | **Yosys Total / Tie Cells** | `26,906` / `2,893` (`tiehi`/`tielo`) | `28,381` / `418` (`tiehi`/`tielo`) | Tie reduction masked real logic delta |
  | **Real Multi-Pin Cells (`tot - ties`)** | **`24,013`** (`2,528` FF + `21,485` comb) | **`27,960`** (`2,980` FF + `24,980` comb) | **`+3,947` real cells (`+16.4%`)** |
  | **Real Cell Area (`tot - ties`)** | **`331,170 µm²`** | **`381,763 µm²`** | **`+50,593 µm²` (`+15.3%`)** |
  | **Routed Pins Entering GPL** | **`93,669`** | **`105,005`** | **`+11,336` routed pins (`+12.1%`)** |
  | **GPL Repair / HPWL / Infl.** | `3,291` bufs / `1,722k µm` / `4.19%` | `4,205` bufs / **`2,123k µm`** / **`16.62%`** | Hit `29.99%` inflation cap |
  | **GRT `Metal3` % / Overflows** | **`73.76%` / `0` ovf** (`2,819k µm`) | **`89.27%` / `16,465` ovf** (`4,336k µm`) | Sole horizontal layer saturated |
  | **PostGRT Repair / Setup** | `+410` design / `+61` setup | `989` long-wire (`550 µm`) / **`438` setup (`+74` bufs, `126` upsize)** | `[RSZ-0065]` bloat + `13.5 ns` over-constraint |
- **Three-Prong Remediation Applied (`BUG-21`, Pending `T3.5` GDS CI Verification):**
  1. **Floorplan S2 (`src/config.json`, `buffer_sram_pins.tcl`):** Moved `u_sram_trace` from `[722.72, 3.78] FS` to **`[1217.28, 514.08] N`** stacked vertically above `u_sram_imem1` (`FS`), keeping `u_sram_imem0` at `[228.16, 3.78] FS`. Reuses the exact `11` VPWR + `11` VGND `Metal4` PDN columns via `odb_stripes.py`, frees a **`572.5 × 703.1 µm` full-height center (`+37.4%` horizontal `Metal3` tracks)**, updates `ROUTING_OBSTRUCTIONS` (`1217.28 516.80 1633.92 705.42` leaving `2.72 µm` south pin-face clearance), and makes `BufferSramBoundary` orientation-aware for both `N`/`R0` south-face and `FS`/`MX` north-face macros.
  2. **PnR Calibration (`src/config.json`, `src/constraint_pnr.sdc`):** `GRT_ADJUSTMENT: 0.22 -> 0.15` (recovering `~22k` `Metal3` tracks from artificial derating), `DESIGN/GRT_DESIGN_REPAIR_MAX_WIRE_LENGTH: 550 -> 1500` (stopping `[RSZ-0065]` buffer bloat), and `constraint_pnr.sdc` `13.5 -> 14.8 ns` (`67.6 MHz`, `max I/O delay 2.96`, still `~+1.87 ns` over `60.0 MHz` sign-off). Sign-off `src/constraint.sdc` remains strictly `16.667 ns` (`60.0 MHz`), `MAX_FANOUT_CONSTRAINT: 8`, `MAX_TRANSITION_CONSTRAINT: 1.0`, `HOLD_SLACK_MARGIN: 0.09`, and `A_DOUT` `set_max_capacitance 0.025`.
  3. **Bit-Exact Zero-Feature-Loss RTL Sharing:** `src/pe_host_spi.sv` (unified `5×32b`/`3×16b` host write buses -> 1 shared `host_wr_data`; split banked 16b `read_reg_mux` + 11-entry `read_hi16`), `src/pe_fetch.sv` (dropped `refill_target_q` `-18` FFs, gated `sram_wdata_q`, unified `5 -> 1` `seq_next_pc`), `src/pe_plse.sv` (unified `2 -> 1` 32b CRC step unit, dropped `tx_half_m1` subtractor), and `src/pe_core.sv` (dropped `cur_eff_div - 1` subtractor, unified `width_to_mask16`, shared `core_add_sub` for `CMP_EQ`).

### 6.12 `T3.5` Attempt #4 Forensics (`51555613181`) & `BUG-22` Floorplan S3 + GPL Padding + CTS/GRT Tuning (`fcff733` → `T3.5` Attempt #5)

- **CI Result on `fcff733` (`BUG-21`):** `docs` ([`51555613200`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51555613200), `51s`) and `test` ([`51555613251`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51555613251), `4m`) **PASSED**. `gds` ([`51555613181`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51555613181)) was **cancelled at `240m`** inside `OpenROAD.DetailedRouting` Iter 40 (no artifacts uploaded).
- **Exact Timeout Mechanism (NOT an RTL Cell-Count Problem):**
  | Metric | **Green `T3.4a-GDS` (`50148582413`)** | Failed `BUG-21` (`51555613181`) | Observation |
  | :--- | :---: | :---: | :--- |
  | **Yosys Cells / FFs / Area** | `26,906` / `2,528` / `352k µm²` | `26,949` / `2,962` / `370k µm²` | Nearly identical post-synth footprint |
  | **Cells / Movable Area @ DRT** | `34,355` / `679,034 µm²` | **`32,117` / `663,769 µm²`** | **`-2,238` fewer cells, `-15,265 µm²`** |
  | **Final `GRT` `Metal3` Overflows** | **`0`** | **`2,489`** | Sole horizontal layer still saturated |
  | **`DRT` `Metal4` WL** | `192,783 µm` | **`420,256 µm` (`2.18×`)** | Wrong-way horizontal spillover |
  | **`DRT` Iter 39 Shorts** | `0` (converged) | `M2=40`, **`M3=1`**, **`M4=2,125`** | Stuck hitting `81` vertical `Metal4` PDN stripes |
  By DRT Iter 22–39, `Metal3` converged to `0–1` short and `Metal2` to `19–40` shorts, while `Metal4` stalled permanently at `2,125–2,413` shorts (`2,192` total viols @ Iter 39) colliding with the 81 full-height vertical `2.1 µm` `VPWR`/`VGND` PDN stripes.
- **Four-Part PnR Remediation Applied (`BUG-22`, Pure `src/config.json` — Zero RTL/SDC Edits):**
  1. **Floorplan S3 (Staggered Triangle):** Moved `u_sram_trace` from `[1217.28, 514.08] N` to **`[722.72, 514.08] N`** (`722.72 = 3.36 + 16×44.96`, `ROUTING_OBSTRUCTIONS` `722.72 516.80 1139.36 705.42` preserving the `2.72 µm` south escape band). Disjoint X footprints eliminate the facing `u_sram_trace`/`u_sram_imem1` pin-wall pocket and double-replaced `odb_stripes.py` columns, move `u_sram_trace` `494.56 µm` closer to top-left I/O pins, and provide `>510 µm` clear vertical space in front of all 3 macros.
  2. **GPL Cell Padding & Density Headroom:** Set `GPL_CELL_PADDING: 2`, `DPL_CELL_PADDING: 0`, and raised `PL_TARGET_DENSITY_PCT: 43 -> 58` (previously `-density 0.43 -pad_left 0 -pad_right 0` left only `2.24%` gap above post-RSZ `40.76%` density, capping inflation at `6.53%`, weighted congestion `1.4291` vs green `1.2593`).
  3. **Disable Clock NDR:** Set `CTS_APPLY_NDR: "none"` (default `"half"` double-spaced half of the 457-buffer clock tree on `Metal3` and triggered `30` `[GRT-0273]`/`[GRT-0296]` Disabled NDR restarts across 5 GRT passes).
  4. **GRT Recovery & Bounded DRT:** Set `GRT_ADJUSTMENT: 0.15 -> 0.10` (recovering `Metal3` tracks from `17.81%` derating), `GRT_OVERFLOW_ITERS: 100` (from default `50`), and `DRT_OPT_ITERS: 64 -> 25` so any future unroutable run exits cleanly with `GDS_logs`/`.drc` artifacts instead of hitting the 240m watchdog.

### 6.13 `T3.5` Attempt #5 Forensics (`51627123900`) & `BUG-23` IHP `sg13cmos5l_lgcp_1` Clock Gating + Floorplan S2 + Fail-Fast GRT (`2e22ccb` → `T3.5` Attempt #6)

- **CI Result on `2e22ccb` (`BUG-22`):** `docs` ([`51627123756`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51627123756), `32s`) and `test` ([`51627124039`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51627124039), `3m40s`) **PASSED**. `gds` ([`51627123900`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51627123900)) was **cancelled at `240m`** inside `OpenROAD.DetailedRouting` Iter 7 (`25,414` viols remaining; `~25–35 min/iter`).
- **Head-to-Head Regression Analysis (`BUG-22` S3 vs. `BUG-21` S2 vs. Green `T3.4a-GDS`):**
  | Metric | **Green `T3.4a-GDS` (`50148582413`)** | `BUG-21` S2 (`51555613181`) | `BUG-22` S3 (`51627123900`) |
  | :--- | :---: | :---: | :---: |
  | **GPL Final HPWL** | `1,722,199 µm` | `1,930,452 µm` | **`2,082,768 µm` (`+152k`)** |
  | **GRT Total WL / `Metal3` ovf** | `2,740,377 µm` / **`0`** | `3,466,180 µm` / `2,489` | **`3,836,952 µm` (`+371k`)** / `1,618` |
  | **GRT `Metal4` demand / `DRT` M4 WL** | `12,869` / `192,796 µm` | `31,562` / `420,256 µm` | **`44,134` / `554,157 µm`** |
  | **`DRT` Iter 0 / Iter 4 viols** | `28,612` / `2` (`->0` @ Iter 15) | `61,391` / `4,382` | **`89,056` / `28,813`** |
  | **`GRT-0273/0296` NDR warnings** | `5` | `32` | **`0`** (`CTS_APPLY_NDR: "none"` worked) |
  Floorplan S3 placed `u_sram_trace` in the top-center bisecting the upper half of the die, `PL_TARGET_DENSITY_PCT: 58` + `GPL_CELL_PADDING: 2` left `0.000 µm²` filler area (driving target density to `78.7%` and causing `40,042` `Metal2` pin-access shorts after DPL removed padding), and `GRT_ADJUSTMENT: 0.10` over-promised routing capacity to GRT (vs `0.22` in green `50148582413`).
- **Why Removing the Timeout Bound Alone Will Not Fix It:** GitHub-hosted `ubuntu-26.04` runners enforce a hard 360-minute cap, and any run with `> 0` `GRT` `Metal3` overflows spills horizontal wires onto `Metal4`'s 81 vertical PDN stripes and plateaus in DRT (whereas green `50148582413` achieved strictly `0/0/0` GRT overflows across all 5 passes and closed in `183m`).
- **Remediation Applied (`BUG-23`, Zero RTL/SDC Edits):**
  1. **Enable Yosys Clock Gating (`src/config.json`):** Added `"SYNTH_CLOCKGATE_POSEDGE_ICG": "sg13cmos5l_lgcp_1/GATE/CLK/GCLK"` and `"SYNTH_CLOCKGATE_MIN_WIDTH": 8` using IHP's verified latch-based posedge ICG (`27.2 µm²`, `max_capacitance: 0.3 pF`) to replace per-bit 2:1 hold muxes, feedback nets, and enable fanout-8 buffer trees on `>= 8`-bit enabled register banks.
  2. **Restore Floorplan S2 & Density `43`:** Moved `u_sram_trace` back to `[1217.28, 514.08] N` (`ROUTING_OBSTRUCTIONS` `1217.28 516.80 1633.92 705.42`), removed `GPL_CELL_PADDING` / `DPL_CELL_PADDING`, restored `PL_TARGET_DENSITY_PCT: 43`, and retained `CTS_APPLY_NDR: "none"`.
  3. **Calibrated GRT + Fail-Fast + Timeout Cushion:** Raised `GRT_ADJUSTMENT: 0.10 -> 0.20`, kept `GRT_OVERFLOW_ITERS: 100`, set `GRT_ALLOW_CONGESTION: false` (so congested GRT fails fast in ~8–10m instead of burning 4–5h), raised `DRT_OPT_ITERS: 25 -> 32`, and bumped `timeout-minutes: 240 -> 300` in `.github/workflows/gds.yaml`.

### 6.14 `T3.5` Attempt #6 Forensics (`51673311720`) & `BUG-24` Proven `3× Bottom FS` Floorplan + `SYNTH_CLOCKGATE_MIN_WIDTH: 24` (`7148403` → `T3.5` Attempt #7)

- **CI Result on `7148403` (`BUG-23`):** `docs` ([`51673311790`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51673311790), `1m12s`) and `test` ([`51673311743`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51673311743), `3m42s`) **PASSED**. `gds` ([`51673311720`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51673311720)) **failed fast in `11m22s`** via `GRT-0116` (`GRT_ALLOW_CONGESTION: false`) with full logs instead of burning 4 hours.
- **Key Proof — Clock Gating Worked & Shrank the Design Smaller Than Green `T3.4a-GDS`:**
  | Metric | **Green `T3.4a-GDS` (`50148582413`)** | `BUG-21` S2 (`51555613181`) | `BUG-23` S2+CG (`51673311720`) |
  | :--- | :---: | :---: | :---: |
  | **Floorplan** | `3× bottom FS` | S2 (`trace` @ `[1217.28, 514.08] N`) | S2 (`trace` @ `[1217.28, 514.08] N`) |
  | **Yosys Cells / Area** | `26,906` / `352,259 µm²` | `26,949` / `370,165 µm²` | **`23,313` / `339,669 µm²`** |
  | **Routed Pins Entering GPL** | `93,669` | `99,675` | **`86,332` (`-7,337` vs green)** |
  | **ICGs / Clock Nets / Clock Bufs** | `0` / `410` / `412` | `0` / `466` / `477` | **`112` / `960` / `860` (`33.2k µm²`)** |
  | **GPL Iter 1 Overflow / Final HPWL** | `242.1` / `1,722,199 µm` | `282.1` / `1,930,452 µm` | `433.0` / `1,865,630 µm` |
  | **Initial `GRT` `Metal3` ovf (`Max H`)** | **`0` (`0`)** | `2,633` (`5`) | `3,292` (`10`), `3,513,340 µm` WL |
- **Two Exact Root Causes Exposed:**
  1. **Floorplan S2 Pinch:** At `x = 1217..1634`, `u_sram_trace` (`N`) and `u_sram_imem1` (`FS`) block `382 µm` vertically plus two facing `40 µm` `BufferSramBoundary` walls, squeezing `Core 1`, `pe_trace`, and both SRAMs through a `239 µm`-tall horizontal bottleneck (`Max H = 10`) while putting `u_sram_trace` ~`1,250 µm` from `pe_host_spi`/`pe_crossbar`/I/O pins. The proven **`3× bottom FS`** floorplan (the only layout ever to pass GDS on `T2.0`, `T2.6`, and `50148582413`) leaves an unbroken `1,718.40 × 511.74 µm` upper `Metal3` highway and had never been tested since compacting below `93,669` pins.
  2. **`SYNTH_CLOCKGATE_MIN_WIDTH: 8` Over-Fragmented CTS:** `112` `sg13cmos5l_lgcp_1` ICGs gated `2,551 / 2,962` FFs (`86.1%`), forcing OpenROAD CTS to build `114` separate H-trees (`960` clock nets, `860` clock buffers) and exposing `112` un-ignored `GCLK` nets in GPL.
- **Targeted Two-Line Fix (`BUG-24`, Zero RTL/SDC/Workflow Edits):**
  1. **Restore `3× bottom FS`:** `u_sram_trace` at `[722.72, 3.78] FS` with `ROUTING_OBSTRUCTIONS` `722.72 3.78 1139.36 192.5` (exact match to green `930afaf`).
  2. **Tune Clock-Gate Granularity:** Raised `SYNTH_CLOCKGATE_MIN_WIDTH: 8 -> 24`, keeping only the **`30` largest ICGs (`24..271` bits, gating `1,407` FFs)** — eliminating `82` small H-trees (~`310` clock buffers & ~`350` clock nets) while keeping `~92,300` pins (below green `93,669`) and `~353k µm²` (matching green `352k µm²`).

### 6.15 `T3.5` Attempt #7 Forensics (`51725994961`) & `BUG-25` Clock-Gate Removal + `AREA 3` + Routability-First GPL on S2 + `host_wr_data` Split (`255ef04` → `T3.5` Attempt #8)

- **CI Result on `255ef04` (`BUG-24`):** `docs` (`39s`) and `test` (`3m10s`) **PASSED**. `gds` ([`51725994961`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51725994961)) **failed fast in `10m29s`** via `GRT-0116` (`5,622` `Metal3` overflows, `Max H = 7`, `3,683,642 µm` WL) and uploaded full `GDS_logs` (`79.8 MB`) including the placement `.def` and Yosys netlist JSON.
- **Complete 6-Run Comparison & `.def`/Yosys X-Ray:**
  | Run | Pins | GPL Bufs | Iter1 Ovf | Fin Cong | Fin HPWL | Clk Nets | `M3` Ovf | `GRT` WL |
  | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
  | `50148582413` (**GREEN**, `rc1`, `3xFS`) | `93,669` | `3,291` | `242.1` | `1.2593` | `1.722M` | `410` | **`0`** | `2.819M` |
  | `51510108723` (`BUG-20`, `3.1`, `3xFS`) | `105,005` | `4,205` | `736.8` | `1.5521` | `2.123M` | `468` | `16,465` | `4.336M` |
  | **`51555613181` (`BUG-21`, `3.1`, S2)** | `99,675` | `4,014` | **`282.1`** | **`1.4291`** | `1.930M` | `466` | **`2,633`** | `3.527M` |
  | `51673311720` (`BUG-23`, S2+CG8) | `86,332` | `3,282` | `433.0` | `1.4634` | `1.866M` | `960` | `3,292` | `3.513M` |
  | `51725994961` (`BUG-24`, `3xFS`+CG24) | `92,835` | `3,710` | `435.6` | `1.5125` | `1.864M` | `640` | `5,622` | `3.684M` |
  1. **Clock Gating Hurt OpenROAD Routability:** Even with `MIN_WIDTH: 24` (`30` ICGs), GPL Iter 1 overflow jumped `+54%` (`282.1 -> 435.6`) and clock nets jumped `466 -> 640` (`960` at `MIN_WIDTH: 8`) because GPL does not ignore `GCLK` nets (24–271 sinks) and CTS builds `32–114` separate H-trees.
  2. **Floorplan S2 Beats `3× bottom FS` by ~`2×` on `T3.5`:** `51555613181` (S2, no CG) achieved `2,633` `Metal3` overflows (`Max H = 5`) vs `5,622` (`3xFS`+CG24) and `16,465` (`3xFS`).
  3. **`.def` X-Ray #1 Horizontal Wire Hog (`52,792 µm` DX, `157` nets, `maxDX = 1,334 µm`):** `pe_host_spi.sv` muxed all 8/16/32b host SPI writes through one 4:1 `byte_idx` combinational bus (`host_wr_data` / `assert_cfg_wdata`) fanning out across the entire chip.
- **Four-Part Fix (`BUG-25`, Pending `T3.5` CI Verification):**
  1. **Split `host_wr_data` (`src/pe_host_spi.sv`):** Replaced the 4:1 `case (byte_idx)` comb mux with direct fixed slices (`wr_data_8 = mosi_next_byte`, `wr_data_16 = {mosi_next_byte, word_buf[7:0]}`, `wr_data_32 = {mosi_next_byte, word_buf[23:0]}`), bit-exact with zero functional change.
  2. **Remove Clock Gating & Restore Floorplan S2 (`src/config.json`):** Removed `SYNTH_CLOCKGATE_*`; restored `u_sram_trace` at `[1217.28, 514.08] N` (`ROUTING_OBSTRUCTIONS` `1217.28 516.80 1633.92 705.42`).
  3. **ORFS Area Synthesis (`SYNTH_STRATEGY: "AREA 3"`):** Replaces `AREA 2`'s delay-driven `&nf` tail with `strash; dch; map -B 0.9; topo; stime -c; buffer -c -N 8; upsize -c; dnsize -c`.
  4. **Routability-First GPL + Clean GRT:** Set `PL_TIMING_DRIVEN: false` (`STAMidPNR-2` already had `+5.31 ns` setup slack in `nom_typ` at `14.8 ns`), `PL_TARGET_DENSITY_PCT: 40`, `PL_ROUTABILITY_OVERFLOW_THRESHOLD: 0.35`, `PL_WIRE_LENGTH_COEF: 0.125`, kept `CTS_APPLY_NDR: "none"` + `GRT_OVERFLOW_ITERS: 100` + `GRT_ALLOW_CONGESTION: false`, and set `GRT_ADJUSTMENT: 0.18`.

### 6.16 `T3.5` Attempt #8 Forensics (`51733467320`) & `BUG-26` Revert `AREA 3` → `AREA 2` + Floorplan S2-Wide (`3401678` → `T3.5` Attempt #9)

- **CI Result on `3401678` (`BUG-25`):** `docs` (`51733467507`, `44s`) and `test` (`51733467315`, `3m53s`) **PASSED**. `gds` ([`51733467320`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51733467320)) **failed in `3m35s`** inside `OpenROAD.GlobalPlacement` with `[GRT-0010] Instance _46086_ is not placed`.
- **Root Cause (`SYNTH_STRATEGY: "AREA 3"` IO-Pad Bug on `ihp-sg13cmos5l`):** `"AREA 3"` invokes ABC `buffer`/`upsize` without excluding IO pad macros, inserting **9,378 extra buffers** (`+108.5k µm²`, `478,684 µm²` movable area, inflating pins `99,675 -> 130,725`) and **2 `sg13cmos5l_IOPadOut16mA` IO pad cells** (`_46086_`) that have no valid core placement site. The rest of the `BUG-25` stack (split `host_wr_data` mux, zero clock gating, `PL_TIMING_DRIVEN: false`, `CTS_APPLY_NDR: "none"`, `GRT_OVERFLOW_ITERS: 100`) never reached routability placement or GRT.
- **Fix Applied (`BUG-26`, Pending `T3.5` CI Verification):**
  1. **Revert `"SYNTH_STRATEGY": "AREA 3" -> "AREA 2"`** (keeping `SYNTH_CLOCKGATE_*` removed and split `host_wr_data` in `src/pe_host_spi.sv`).
  2. **Floorplan S2-Wide (`src/config.json`):** Shift east SRAM column `+1` `PDN_VPITCH` (`+44.96 µm`): `u_sram_imem1` `[1262.24, 3.78] FS` and `u_sram_trace` `[1262.24, 514.08] N` (`ROUTING_OBSTRUCTIONS` updated to `1262.24..1678.88`). Preserves exact `(x - 6.15) % 44.96 = 42.1700` PDN stripe phase and widens the central corridor `+44.96 µm` (`572.48 -> 617.44 µm`) while halving the right-edge trap pocket (`90.24 -> 45.28 µm`).
  3. **Clean Routability-First PnR:** `PL_TARGET_DENSITY_PCT: 43`, `PL_TIMING_DRIVEN: false`, `PL_ROUTABILITY_DRIVEN: true`, `PL_WIRE_LENGTH_COEF: 0.25` (removed custom `PL_ROUTABILITY_OVERFLOW_THRESHOLD`), `CTS_APPLY_NDR: "none"`, `GRT_ADJUSTMENT: 0.16`, `GRT_OVERFLOW_ITERS: 100`, `GRT_ALLOW_CONGESTION: false`, `DRT_OPT_ITERS: 32`.

### 6.17 `T3.5` Attempt #9 Breakthrough (`51735370830`, `0` Ovf / `0` DRC) & `BUG-27` Post-RCX Timing/Cap Guardbands (`119d0e2` → `T3.5` Attempt #10)

- **CI Result on `119d0e2` (`BUG-26`):** `docs` (`51735370925`, `38s`) and `test` (`51735370800`, `5m16s`) **PASSED**. `gds` ([`51735370830`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51735370830)) cleared **every physical & routing gate** in **`1h22m`** total wall time before failing strictly on post-RCX `OpenROAD.STAPostPNR` checkers:
  - **GPL:** `Iter1Ovf = 64.8` (`4.35×` lower than `BUG-21`'s `282.1`, `3.7×` lower than green `50148582413`'s `242.1`), `FinCong = 1.1862` (better than green `1.2593`), `98,672` pins, `372,761 µm²` movable area.
  - **GRT:** **`0 / 0 / 0` overflows across all 5 passes** (`Metal2 57.03%`, `Metal3 70.50%`, `Metal4 11.19%`, Total `48.81%`, `2,993,688 µm` WL).
  - **DRT & Physical Sign-Off:** **`0` DRT DRC** (`65m`), **`0` KLayout DRC**, **`0` Netgen LVS**, **`0` Illegal Overlap**, **`0` Antenna** (`310` diodes), **`0` Max Slew**, **`100%` PDN connected (`0.953 mV` VPWR / `0.357 mV` VGND IR drop)**, **`32,301` stdcells** (`2,129` fewer than green `50148582413`'s `34,430`).
- **Remaining Post-RCX STA Failures Only:**
  1. `Setup` violation in `nom_slow_1p08V_125C` (`ResizerTimingPostGRT` left `WNS = +0.133 ns` at `14.8 ns`, only `+1.87 ns` PnR-to-signoff guardband, plus unbuffered `600–1499 µm` wires).
  2. `Hold` violations in `nom_slow_1p08V_125C` & `nom_typ_1p20V_25C` (`nom_fast` = 0; `0.09` margin left `WNS = +0.105 ns` pre-RCX).
  3. `Max Cap` violations in `nom_fast`, `nom_slow`, `nom_typ` (`MAX_WIRE_LENGTH: 1500` + `MAX_CAP_PCT: 30` under RCX + 310 diodes).
- **Fix Applied (`BUG-27`, Preserving ALL `BUG-26` Routability Wins):**
  1. **`src/constraint_pnr.sdc`:** `14.8 -> 13.0 ns` (`+3.667 ns` PnR-to-signoff setup guardband; `max I/O delay 2.96 -> 2.60`). Signoff `src/constraint.sdc` (`16.667 ns` / `60.0 MHz`) untouched.
  2. **`src/config.json`:** `HOLD_SLACK_MARGIN: 0.09 -> 0.17`, `SETUP_SLACK_MARGIN: 0.15 -> 0.22`, `DESIGN/GRT_DESIGN_REPAIR_MAX_WIRE_LENGTH: 1500 -> 600`, `DESIGN_REPAIR_MAX_SLEW_PCT: 25 -> 40`, `DESIGN_REPAIR_MAX_CAP_PCT: 30 -> 45`, `GRT_DESIGN_REPAIR_MAX_SLEW_PCT: 30 -> 45`, `GRT_DESIGN_REPAIR_MAX_CAP_PCT: 30 -> 50`.

### 6.18 `T3.5` Attempt #10 (`51748242958`, `0` Hold/Slew/Cap/DRC/LVS) & `BUG-28` `11.0 ns` PnR Clock (`85c166e` → `T3.5` Attempt #11)

- **CI Result on `85c166e` (`BUG-27`):** `docs` (`51748243042`, `51s`) and `test` (`51748243186`, `3m53s`) **PASSED**. `gds` ([`51748242958`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51748242958), `1h51m`) **passed every single check except `nom_slow_1p08V_125C` setup (`-1.16 ns` WNS)**:
  - **GRT:** **`0 / 0 / 0` overflows** (`Metal2 58.24%`, `Metal3 71.11%`, `Metal4 11.82%`, `3,057,336 µm` WL)
  - **Physical Sign-Off:** **`0` DRT DRC**, **`0` KLayout DRC**, **`0` Netgen LVS**, **`0` Illegal Overlap**, **`0` Antenna** (`94` post-DRT diodes), **`100%` PDN connected (`1.06 mV` VPWR / `0.413 mV` VGND IR drop)**
  - **Electrical / Hold:** **`0` Hold**, **`0` Max Slew**, **`0` Max Cap** across ALL 3 corners
  - **`STAPostPNR` Possible Clock Frequencies:** `nom_fast = 136.03 MHz` (up from `120.07`), `nom_typ = 89.30 MHz` (`11.20 ns`, up from `78.64`), **`nom_slow = 56.10 MHz` (`17.83 ns`, up `+7.10 MHz` / `-2.58 ns` from `49.00 MHz` in `BUG-26`)**.
- **Root Cause & Fix (`BUG-28`, `src/constraint_pnr.sdc` ONLY):** `ResizerTimingPostGRT` closed `13.0 ns` effortlessly (`WNS = +0.222 ns`, `0` viols, only `80` buffers / `128` upsizes, `+0.2%` area) and stopped early, leaving insufficient PnR-to-RCX guardband. Tightening `src/constraint_pnr.sdc` `14.8 -> 13.0 ns` yielded `-2.58 ns` in RCX `nom_slow` (`1.43×` gain) at only `+0.61%` `Metal3` cost. Tightening **`13.0 -> 11.0 ns`** (`max I/O delay 2.60 -> 2.20`, `+5.667 ns` guardband; `src/config.json` & signoff `src/constraint.sdc` `16.667 ns` untouched) projects `nom_slow` past **`60.0 MHz` (`~15.0–15.6 ns` / `64+ MHz`)** while preserving `0` overflow/DRC/LVS/hold/slew/cap.

### 6.19 `T3.5` Attempt #11 (`51764708620`, `Build GDS` PASS @ `61.83 MHz`!) & `BUG-29` **100% GREEN `T3.5` Sign-Off** (`5f22321`, Tag `v3.5-t35-green`, Run `51819115355`)

- **CI Result on `fece11c` (`BUG-28`):** `docs` (`51764708626`, `1m07s`) and `test` (`51764708776`, `4m04s`) **PASSED**. `Build GDS` in `gds` ([`51764708620`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/51764708620), `2h51m`) **PASSED (`flow__errors__count: 0`, `61.83 MHz`)**, leaving only `design__max_slew_violation__count = 2` in `nom_slow_1p08V_125C`.
- **Fix Applied (`BUG-29`, 2 lines in `src/config.json` ONLY):** `DESIGN_REPAIR_MAX_SLEW_PCT: 40 -> 50` and `GRT_DESIGN_REPAIR_MAX_SLEW_PCT: 45 -> 55`. `src/constraint_pnr.sdc` (`11.0 ns`), `src/constraint.sdc` (`16.667 ns`), and `tools/check_gds_signoff.py` remained untouched.
- **Verified GREEN `T3.5` Sign-Off (`5f22321`, Tag `v3.5-t35-green`, Dec 25, 2026):**
  | Metric / Gate | Result (`51819115355` / `51819115444` / `51819115408`) |
  | :--- | :--- |
  | **`docs` / `test` Workflows** | **PASS** (`45s`) / **PASS** (`3m15s`) |
  | **`gds` → Build GDS (`ihp-sg13cmos5l`)** | **PASS** (`3h02m`, `flow__errors__count = 0`) |
  | **`gds` → `tools/check_gds_signoff.py`** | **PASS** (`0` setup/hold/slew/cap/DRC/LVS/antenna/overlap) |
  | **`gds` → Tiny Tapeout `precheck`** | **PASS** (`9m03s`, artifact ID `17870202892`) |
  | **`gds` → Gate-Level Sim (`gl_test`)** | **PASS** (`25m33s`, **`TESTS=45 PASS=45 FAIL=0 SKIP=0`**) |
  | **`nom_slow_1p08V_125C` (`F_max` / Setup / Hold)** | **`60.85 MHz`** / **`+0.232 ns`** / **`+0.469 ns`** |
  | **`nom_typ_1p20V_25C` (`F_max` / Setup / Hold)** | **`97.63 MHz`** / **`+5.515 ns`** / **`+0.302 ns`** |
  | **`nom_fast_1p32V_m40C` (`F_max` / Setup / Hold)** | **`147.89 MHz`** / **`+8.135 ns`** / **`+0.158 ns`** |
  | **Max Slew / Max Cap / Soft Fanout** | **`0` / `0` / `2`** (`<= 15`, `antennanp` diodes) |
  | **DRT DRC / KLayout DRC / LVS / Antenna / Overlap** | **`0` / `0` / `0` / `0` / `0`** |
  | **PDN / Worst-Case IR Drop (`PSM-0040`)** | **ALL connected** / **`1.28 mV`** (`VPWR`), **`0.529 mV`** (`VGND`) |
  | **GRT Congestion / Final Routed Wirelength** | **`0/0/0` ovf** (`M2 58.47%`, `M3 71.17%`, `M4 11.91%`, `3,067,783 µm` GRT) / **`2,438,200 µm`** final |
  | **Stdcells / Utilization** | **`35,902`** stdcells (`60.03%` total / `50.16%` stdcell util) |

### 6.20 Phase 1B v3.6 GDS Attempts #1–#5 Forensics (`s3/uplse-v36`, `GRT-0116` Cliff — Gate 2 Pause)

All pre-silicon metrics below are **simulated** (LibreLane / OpenROAD `ihp-sg13cmos5l`, Floorplan S2-wide, `11.0 ns` PnR clock, `16.667 ns` / `60.0 MHz` sign-off SDC). All 5 Phase 1B `gds.yaml` attempts fast-failed at `41-openroad-globalrouting` (`GRT-0116`):

| Metric (Simulated) | `v3.5-t35-green` (`51819115355`, `5f22321`) | Att #1 (`51994007885`, `bb97684`) | Att #2 (`51998730422`, `7fc4ea3`) | Att #3 (`52005465272`, `d7af508`) | Att #4 (`52057083432`, `be27795`) | **Att #5 (`52060911303`, `7a08410`)** |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`GRT_ADJUSTMENT`** | `0.16` | `0.16` | `0.15` | `0.16` | `0.16` | `0.16` |
| **Yosys Cells / FFs / Area** | `26,543` / `2,962` / `372.8k µm²` | `27,324` / `3,076` / `383.1k µm²` | `27,114` / — / — | `27,287` / `3,054` / `382.1k µm²` | `26,847` / `3,003` / `375.6k µm²` | **`26,582` / `2,975` / `373.4k µm²`** |
| **GPL Pins / `InitPlace` HPWL** | `98,672` / `752.1k µm` | `101,156` / `750.3k µm` | `100,675` / — | `101,202` / — | `99,521` / `775.5k µm` | **`98,779` / `745.3k µm`** |
| **GPL `Iter-1` Ovf / Iters / Infl / HPWL** | `64.82` / `10` / `+8.81%` / `1,517k` | `46.12` / `11` / `+8.08%` / `1,511k` | — / `25` / — / — | `72.11` / `13` / `+13.07%` / `1,575k` | `92.97` / `16` / `+20.96%` / `1,613k` | **`83.63` / `13` / `+14.65%` / `1,565k`** |
| **Post-CTS Resizer `WNS0 -> WNSf` / `sbuf` / `rsz`** | `-5.275 -> -0.747` / `201` / `626` | `-6.309 -> -1.011` / `373` / `877` | `-5.867 -> ?` / `309` / `764` | `-5.101 -> ?` / `345` / `784` | `-7.184 -> ?` / `485` / `1,177` | **`-6.521 -> -1.856` / `299` / `822`** |
| **Pre-GRT `dpl_WL` / `STAMidPNR-2` `WS` (`r2r`)** | `2,095k` / `+2.720` (`+3.867`) | `2,101k` / `+2.701` (`+3.475`) | — | `~2,175k` / — | `2,222k` / `+2.74` (—) | **`2,175k` / `+2.636` (`+2.742`)** |
| **GRT `Metal3` % / Total Ovf / WL** | **`72.39%` (`71.17%` post) / `0` / `3,131k`** | `73.31%` / `26` (`H=1`) / `3,290k` | `77.68%` / `1,419` / — | `76.38%` / `708` (`H=2`) / — | `77.56%` / `254` (`H=2`) / `3,731k` | **`75.67%` / `110` (`M2:10, M3:100, H=2`) / `3,445k`** |

- **Key Diagnostic Finding:** `7a08410` (`BUG-42` `v3.6-ultra-lean`) matched `v3.5`'s exact footprint (`+39` cells, `+107` pins, `-120` high-fanout pins `fo>=15`, `-6.8k µm` shorter `InitialPlace`). Thus the bottleneck is **not** raw cell count, but the **`72.39%` `Metal3` (`86.2%` raw track) cliff** under `GRT_ADJUSTMENT: 0.16` combined with Nesterov global-placement inflation sensitivity and the remaining `v3.6` cross-module star wiring (`c0/c1_eff_reg_oe[7:0]` 16 wires + 4 `pe_assert` reflex hooks).
- **Attempt #5 `STAMidPNR-2` (`nom_typ`) Worst Paths:** `(* keep *)`-only STA Fix #1 kept `word_buf` out of the Top-15; worst path was `ena -> u_host_spi.cs_n_sync_raw_q[1] -> sw_rst (_05430_, 110 pins) -> u_core -> uio_out[7]` (`+2.636 ns` MET), and worst reg-to-reg path was `c0_plse_bit_clks[3] -> u_core0.prefetch_pc_unused[6]` (`+2.742 ns`, `-1.124 ns` vs `v3.5`'s `+3.867 ns`).
- **Status (Superseded by §6.21):** After pausing at Gate 2, Claude Opus Thinking authorized **Option 2 (`v3.6-min`, `BUG-43`)**. See **§6.21** for Attempts `#6–#17` and the **100% GREEN U-PLSE v3.6 Sign-Off** (`7ce2d3f`, Run `52513514220`, [`docs/gate_packets/gate_2.md`](gate_packets/gate_2.md)).

### 6.21 Phase 1B `v3.6-min` GDS Closure (Attempts `#6–#17`, `BUG-43..BUG-54`) & **100% GREEN Sign-Off** (`7ce2d3f`, Run `52513514220`)

All pre-silicon synthesis, placement, routing, STA, IR-drop, DRC/LVS, and simulation numbers below are **simulated** (LibreLane 3.1 / OpenROAD `ihp-sg13cmos5l`, Floorplan S2-wide, `11.0 ns` P&R clock, `16.667 ns` / `60.0 MHz` sign-off SDC). **RC Corner Note:** LibreLane 3.1 `ihp-sg13cmos5l` OpenRCX sign-off produces **nominal-RC** corners only (`nom_slow_1p08V_125C`, `nom_typ_1p20V_25C`, `nom_fast_1p32V_m40C`); separate `min`/`max` RC corners are not produced by this PDK flow.

**Closure Progression Summary (`BUG-43..BUG-54`):**
1. **`BUG-43` (`7e93398`, Att #6 `52118616214`) & `BUG-44` (`ece646a`, Att #7 `52139453358`):** Stripped 27 cross-module reflex/overlap star wires (`v3.6-min`) dropping strictly below `v3.5` (`110 -> 3` GRT ovf), then applied 6 bit-exact RTL compactions (`pe_fifo`, `pe_core`, `pe_plse`, `pe_trace`, `pe_assert`, `pe_host_spi`), cracking `Metal3` (`70.19%`, `0/0/0` GRT ovf, `0` DRC/LVS/Antenna/Overlap/Hold/Slew/Cap).
2. **`BUG-45..BUG-49` (Att `#8–#12`):** Eliminated `will_consume_stream` false timing arc (`pe_trace`), redundant `ena &&` gates (`pe_host_spi`, `pe_core`), `read_reg_mux` comparators (`pe_host_spi`), and OpenROAD `BufferMove`'s 325 pathological `rebuffer` daisy-chains via **`"PL_RESIZER_SETUP_BUFFERING": false`** & **`"GRT_RESIZER_SETUP_BUFFERING": false`** in `src/config.json`, plus split `pe_shifter` RX→TX arc (`osr_comp_shr` / `isr_comp_shl`).
3. **`BUG-50` (`fa28c62`, Att #13) & `BUG-51` (`8c18a1c`, Att #14 `52397272370`):** Extracted lean write-enable, `ena`-free `module pe_core_exec` (`"SYNTH_KEEP_HIERARCHY_MODULES": ["pe_core_exec"]`) preventing Yosys/ABC `AREA 2` from folding `ena` into `comb_execute` while shrinking synthesis to `25,080` cells / `92,909` pins (`0/0/0` GRT ovf in `12 s`, `Metal3 = 69.10%`, `0` DRC/LVS/Hold/`ena` viols).
4. **`BUG-52` (`c1e7746`, Att #15 `52420905516`):** Severed `core_add_sub` from `comb_pin_apply`/`branch_target`/`plse_set_bypass_val` (`fast_pin_data[14:0]`), replaced serial `eff_in_c`/`comp_c` in `pe_core.sv` & `pe_shifter.sv`, Shannon-factored late `marker_any` out of `pe_trace.sv`, and restored `11.0 ns` in `src/constraint_pnr.sdc` — jumping `nom_slow` setup to `+1.2837 ns` (`65.00 MHz`, `0` viols) and leaving only `1` post-DRT antenna net (`c1_stalled` / `hold8360/A`, `Metal2 = 231.74 > 200.00`).
5. **`BUG-53` (`1e39164`, Att #16 `52479186374`) → `BUG-54` (`7ce2d3f`, Att #17 `52513514220`):** `.def` forensics proved post-DRT `Metal3`-bridged diodes (`Via2 -> Metal3 -> Via2`) could not discharge `hold8360/A`'s `125.16 µm` continuous `Metal2` trunk during `Metal2` etching. Adding **`"+OpenROAD.ResizerTimingPostGRT": "OpenROAD.RepairAntennasPostGRT"`** (and restoring `DRT_ANTENNA_REPAIR_ITERS: 3`, `DRT_ANTENNA_REPAIR_MARGIN: 15`) ran `47-openroad-repairantennaspostgrt-1` **after** `ResizerTimingPostGRT`, clearing `80 -> 0` antenna violations (`33` `GRT-0302` jumpers on `30` nets + `65` diodes + `1` final jumper) **before** `DetailedRouting`.

**Verified Head-to-Head Sign-Off Table (`v3.5-t35-green` vs. `v3.6-min` Attempt #17, Simulated):**

| Metric / Sign-Off Gate | `AGENTS.md` Target | `v3.5-t35-green` (`51819115355`, `5f22321`) | **v3.6-min Att #17 (`52513514220`, `7ce2d3f`)** | Delta vs. `v3.5` |
| :--- | :---: | :---: | :---: | :---: |
| **`docs.yaml` / `test.yaml` Workflows** | PASS | PASS (`51819115408` / `51819115444`) | **PASS (`52512646158` / `52512646167`)** | Clean |
| **`gds.yaml` → `Build GDS` + `check_gds_signoff.py`** | PASS (`0` errors) | PASS (`3h02m`) | **PASS (`2h38m10s`, `flow__errors__count = 0`)** | `-24m` |
| **`gds.yaml` → Tiny Tapeout `precheck`** | PASS | PASS (`9m03s`) | **PASS (`8m47s`, artifact `18153506661`)** | `-16s` |
| **`gds.yaml` → Gate-Level Sim (`gl_test`)** | 100% PASS | `45/45` PASS (`25m33s`) | **`49/49` PASS (`20m27s`, `38.71 ms`, art `18154163209`)** | `+4` v3.6 tests |
| **`nom_slow_1p08V_125C` Setup WS (`F_max`)** | `>= +0.5 ns` (`+0.8–1.2` tgt) | `+0.232 ns` (`60.85 MHz`) | **`+1.3422 ns` (`65.25 MHz` core r2r Fmax, `0` viols)** | **`+1.110 ns` (`+4.40 MHz`)** |
| **`nom_slow_1p08V_125C` Hold WS** | `>= 0` (`0` viols) | `+0.469 ns` | **`+0.5397 ns` (`+0.6268 ns` r2r, `0` viols)** | `+0.071 ns` |
| **`nom_typ_1p20V_25C` Setup WS (`F_max`)** | `>= 0` | `+5.515 ns` (`97.63 MHz`) | **`+6.9099 ns` (`103.25 MHz` r2r, `0` viols)** | **`+1.395 ns`** |
| **`nom_typ_1p20V_25C` Hold WS** | `>= 0` | `+0.302 ns` | **`+0.3620 ns` (`0` viols)** | `+0.060 ns` |
| **`nom_fast_1p32V_m40C` Setup WS (`F_max`)** | `>= 0` | `+8.135 ns` (`147.89 MHz`) | **`+9.2095 ns` (`154.85 MHz` r2r, `0` viols)** | **`+1.075 ns`** |
| **`nom_fast_1p32V_m40C` Hold WS** | `>= +0.15 ns` | `+0.158 ns` | **`+0.2116 ns` (`0` viols)** | **`+0.054 ns`** |
| **Yosys Cells / FFs / Area** | — | `26,543` / `2,962` / `372.8k µm²` | **`25,174` / `2,964` / `363,588 µm²`** | **`-1,369` cells (`-9.2k µm²`)** |
| **GPL Pins / Final HPWL** | `<= 98,000` pins | `98,672` / `1,517k µm` | **`93,578` / `1,394,005 µm`** | **`-5,094` pins (`-123k µm`)** |
| **GRT `Metal3` % / Overflow** | `<= 72%`, `0` ovf | `71.17%` post (`72.39%` init) / `0` | **`68.57%` (`0/0/0` ovf in `13 s`)** | **`-2.60%` (`-3.82%` init)** |
| **GRT `Metal2` / `Metal4` / Total %** | — | `58.47%` / `11.91%` / `49.73%` | **`55.05%` / `10.16%` / `47.13%`** | Cleaner on all layers |
| **Final Stdcells / Util (Total / Stdcell)** | — | `35,902` (`60.03%` / `50.16%`) | **`34,569` (`59.81%` / `49.89%`)** | **`-1,333` stdcells** |
| **Final DRT Wirelength / Vias** | — | `2,438,200 µm` / — | **`2,275,981 µm` / `273,389` vias** | **`-162,219 µm`** |
| **Antenna Diodes / `GRT-0302` Jumpers** | `0` viols | `0` viols | **`238` `antennanp` / `59` jumpers (`0` viols)** | Clean |
| **DRT DRC / KLayout DRC / LVS / Ant / Overlap** | `0` all | `0 / 0 / 0 / 0 / 0` | **`0 / 0 / 0 / 0 / 0`** | Clean |
| **Max Slew / Max Cap / Disconn / Flow Err** | `0` all | `0 / 0 / 0 / 0` | **`0 / 0 / 0 / 0`** | Clean |
| **Soft Fanout (`antennanp` Liberty load)** | `<= 15` | `2` | **`2` (`<= 15`)** | Unchanged |
| **PDN (`PSM-0040`) `VPWR` / `VGND` IR Drop** | `100%` connected | `1.28 mV` / `0.529 mV` | **`0.508 mV` (`0.04%`) / `0.399 mV` (`0.03%`)** | **`-60%` VPWR drop** |

- **Top `nom_slow` Setup Paths (`61-openroad-stapostpnr/nom_slow_1p08V_125C/max.rpt`, Simulated):**
  - Path `#1`: `u_core1.exec_pending -> _42209_` (**`+1.3422 ns` MET**, `16.1187 ns` arrival vs `17.4610 ns` required).
  - Path `#2`: `_42180_ -> _41347_` (`+1.6234 ns`); Paths `#3..#10`: `+1.6393..+1.7677 ns`.
  - First `ena` path: Rank **`#294`** (`ena -> _43077_`, **`+3.0329 ns` MET**). Zero Host SPI `word_buf` or `u_sram_*` paths near critical.
  - Worst `nom_fast` hold path: `u_core0.u_fetch.skid0_q[21] -> _43039_` (**`+0.2116 ns` MET**).
- **Status:** Tagged **`v3.6-freeze-candidate`** (silicon `7ce2d3f`) & **`v3.6-t36b-green`** ([`docs/MILESTONE_V36_GREEN.md`](MILESTONE_V36_GREEN.md)); Gate 2 audit packet archived at [`docs/gate_packets/gate_2.md`](gate_packets/gate_2.md). `main` (`a595388`) and `v3.5-t35-green` (`9a85fe5` / `b025bc6`) remain untouched; `v3.6-silicon-freeze` will not be tagged until Jan 10, 2027 after Phase 3.
- **Per-Step Antenna Diode & Jumper Reconciliation (`F-08`, Attempt #17 `52513514220`):**
  | Flow Step | Margin | Pre-Repair Viols | `GRT-0302` Jumpers | `sg13cmos5l_antennanp` Diodes | Post-Repair Viols |
  | :--- | :---: | :---: | :---: | :---: | :---: |
  | `45-openroad-repairantennaspostgrt` | `-ratio_margin 35` | `97` | `25` (`24` nets) | **`86`** | `0` |
  | `47-openroad-repairantennaspostgrt-1` (`BUG-54`, post-`ResizerTimingPostGRT`) | `-ratio_margin 35` | `80` | `33` (`30` nets) + `1` final = `34` | **`65`** | `0` |
  | `50-openroad-repairantennaspostdrt` (Iter 0) | `-ratio_margin 15` | `83` | `0` | **`86`** | `1` (`0` DRT DRC) |
  | `50-openroad-repairantennaspostdrt` (Iter 1) | `-ratio_margin 15` | `1` | `0` | **`1`** | `0` (`0` DRT DRC) |
  | `50-openroad-repairantennaspostdrt` (Iter 2) | `-ratio_margin 15` | `0` | `0` | **`0`** | `0` |
  | **Exact Total (`design__instance__count__class:antenna_cell`)** | — | — | **`59` jumpers** | **`86 + 65 + 86 + 1 = 238` diodes** | **`0` final viols** |
- **Authoritative DRC Gate Rationale (`F-09`, `RUN_MAGIC_DRC: false`):** `src/config.json` sets `RUN_MAGIC_DRC: false` solely because Magic emits known false positives inside the foundry `RM_IHPSG13_1P_512x32_c2_bm_bist` hard SRAM macros. **KLayout IHP DRC (`0` errors) and Tiny Tapeout `precheck` (`PASS`) are the authoritative DRC sign-off gates**, while `ERROR_ON_ILLEGAL_OVERLAPS: true` remains fatal (`magic__illegal_overlap__count = 0`).
- **Clock & External I/O Note (`F-06`):** `65.25 MHz` (`+1.3422 ns` `nom_slow` setup) is **core r2r Fmax** (post-RCX nominal-RC). External reactive turnaround is governed by Tiny Tapeout mux/pad delay + 2-FF sync + registered crossbar (`~93.3 ns`, `~5.6` cycles @ `60 MHz`); the RP2350 carrier can also clock the die at `48 MHz` (USB FS `4` clk/bit) or `49.152 MHz` (`S/PDIF`/`I2S`) with zero silicon change.

### 6.22 Gate 2 Read-Only PD Sign-Off Proof (Attempt #17 Final ODB/SPEF, `52513514220`)

1. **Complete 318 Pre-Stripe `Checker.PowerGridViolations` Categorization (`21-openroad-generatepdn/{VPWR,VGND}-grid-errors.rpt`):**
   LibreLane's built-in `Checker.PowerGridViolations` executes **before** `22-project-extendpowerstripes`. Categorizing every single entry confirms **`318 / 318` (`100.0%`) fall strictly inside the 3 `RM_IHPSG13_1P_512x32_c2_bm_bist` macro footprints** and **`0 / 318` (`0.0%`) lie in standard-cell core logic**:

   | Net | Macro / Region | Macro Footprint `(x0..x1, y0..y1) µm` | Violation Type | Layer | Count | Reported Span `(x0..x1, y0..y1) µm` | Covered by `ExtendPowerStripes` |
   | :--- | :--- | :---: | :--- | :---: | :---: | :---: | :---: |
   | `VPWR` | `u_sram_imem0` | `(228.16..644.80, 3.78..195.12)` | `Unconnected shape` | `Metal4` | `68` | `(232.42..640.54, 3.78..195.12)` | Yes (`11` stripes) |
   | `VPWR` | `u_sram_imem0` | `(228.16..644.80, 3.78..195.12)` | `Unconnected instance` | `-` | `1` | `(228.16..644.80, 3.78..195.12)` | Yes (`11` stripes) |
   | `VPWR` | `u_sram_imem1` | `(1262.24..1678.88, 3.78..195.12)` | `Unconnected shape` | `Metal4` | `68` | `(1266.50..1674.62, 3.78..195.12)` | Yes (`11` stripes) |
   | `VPWR` | `u_sram_imem1` | `(1262.24..1678.88, 3.78..195.12)` | `Unconnected instance` | `-` | `1` | `(1262.24..1678.88, 3.78..195.12)` | Yes (`11` stripes) |
   | `VPWR` | `u_sram_trace` | `(1262.24..1678.88, 514.08..705.42)` | `Unconnected shape` | `Metal4` | `68` | `(1266.50..1674.62, 514.08..705.42)` | Yes (`11` stripes) |
   | `VPWR` | `u_sram_trace` | `(1262.24..1678.88, 514.08..705.42)` | `Unconnected instance` | `-` | `1` | `(1262.24..1678.88, 514.08..705.42)` | Yes (`11` stripes) |
   | `VGND` | `u_sram_imem0` | `(228.16..644.80, 3.78..195.12)` | `Unconnected shape` | `Metal4` | `36` | `(238.04..634.92, 3.78..195.12)` | Yes (`11` stripes) |
   | `VGND` | `u_sram_imem0` | `(228.16..644.80, 3.78..195.12)` | `Unconnected instance` | `-` | `1` | `(228.16..644.80, 3.78..195.12)` | Yes (`11` stripes) |
   | `VGND` | `u_sram_imem1` | `(1262.24..1678.88, 3.78..195.12)` | `Unconnected shape` | `Metal4` | `36` | `(1272.12..1669.00, 3.78..195.12)` | Yes (`11` stripes) |
   | `VGND` | `u_sram_imem1` | `(1262.24..1678.88, 3.78..195.12)` | `Unconnected instance` | `-` | `1` | `(1262.24..1678.88, 3.78..195.12)` | Yes (`11` stripes) |
   | `VGND` | `u_sram_trace` | `(1262.24..1678.88, 514.08..705.42)` | `Unconnected shape` | `Metal4` | `36` | `(1272.12..1669.00, 514.08..705.42)` | Yes (`11` stripes) |
   | `VGND` | `u_sram_trace` | `(1262.24..1678.88, 514.08..705.42)` | `Unconnected instance` | `-` | `1` | `(1262.24..1678.88, 514.08..705.42)` | Yes (`11` stripes) |
   | **Both** | **Non-SRAM stdcell core** | All other core coordinates | — | — | **`0`** | — | N/A (`0.0%`) |
   | **Total** | — | — | **`207` `VPWR` + `111` `VGND`** | — | **`318`** | **100.0% inside 3 SRAM macros** | **All 33+33 columns replaced** |

   - Step `22-project-extendpowerstripes` places `11` `VPWR` + `11` `VGND` full-height `Metal4` stripes across each SRAM footprint (`41` `VPWR` + `41` `VGND` final full-height stripes; `1` partial-height `VGND` stripe at `x=1704.96 µm` extended full-height with `+38` rail via stacks).

2. **Vectorless IR-Drop Assumptions (`62-openroad-irdropreport` & `61-openroad-stapostpnr/*/power.rpt`):**
   - `62-openroad-irdropreport` evaluated **`nom_typ_1p20V_25C`** (`1.20 V` `VPWR`, `0.00 V` `VGND`) against **`src/constraint_pnr.sdc` (`11.0 ns` = `90.9 MHz`, 1.51× conservative vs `60.0 MHz`)** using OpenSTA **default vectorless switching activity** (no VCD/SAIF): total power **`33.0 mW`** (`3.30e-02 W`) → `VPWR` worst drop **`0.508 mV` (`0.04%`, avg `0.108 mV`)**, `VGND` worst drop **`0.399 mV` (`0.03%`, avg `0.106 mV`)**.
   - At sign-off **`60.0 MHz`** (`src/constraint.sdc`, `61-openroad-stapostpnr/*/power.rpt`), vectorless total power is: `nom_typ` = **`21.83 mW`** (`15.02 mW` internal `68.8%` / `6.77 mW` switching `31.0%` / `0.033 mW` leakage `0.1%`), `nom_slow` = **`17.37 mW`**, `nom_fast` = **`27.23 mW`**.

3. **Final-ODB Post-Stripe `check_power_grid` Verification (`tools/check_gds_signoff.py --require-odb-pg`, CI `52599717582`, Job `162762153807`):**
   - Executed read-only in `ghcr.io/librelane/librelane:3.1.0` directly on Attempt #17's final post-stripe database (`runs/wokwi/final/odb/tt_um_sandeep271958_uplse.odb`):
     - `[INFO PSM-0040] All shapes on net VPWR are connected.`
     - `[INFO PSM-0040] All shapes on net VGND are connected.`
     - **`0` unconnected shapes, `0` `PSM-*` errors (`SIGNOFF GATE PASSED`)** — independently confirming the post-stripe `OpenROAD.IRDropReport` result.

4. **Read-Only OpenSTA 3.1.0 Timing Derate Sensitivity (`tools/sta_derate_audit.py`, CI `52599717582`, Job `162762153807`, `src/constraint.sdc` `16.667 ns` / `60.0 MHz`, Attempt #17 Post-RCX SPEF/Netlist, Simulated, Nominal-RC):**
   - Executed read-only on `runs/wokwi/final/nl/tt_um_sandeep271958_uplse.nl.v` + `runs/wokwi/final/spef/nom/tt_um_sandeep271958_uplse.nom.spef` using exact Attempt #17 PDK Liberty corners (`e73adb4045731ddec21634146d536380057f6a26`):

   | Corner | Early / Late Derate | Full Setup WNS (`Fmax`) | Setup TNS | Full Hold WNS | Hold TNS |
   | :--- | :---: | :---: | :---: | :---: | :---: |
   | `nom_slow_1p08V_125C` | `1.00/1.00` | **`+1.3422 ns`** (`65.25 MHz`) | `+0.0000 ns` | **`+0.5397 ns`** | `+0.0000 ns` |
   | `nom_slow_1p08V_125C` | `0.95/1.05` | **`+0.5080 ns`** (`61.89 MHz`) | `+0.0000 ns` | **`+0.4034 ns`** | `+0.0000 ns` |
   | `nom_slow_1p08V_125C` | `0.90/1.10` | **`-0.3261 ns`** (`58.85 MHz`) | `-0.3517 ns` | **`+0.2657 ns`** | `+0.0000 ns` |
   | `nom_typ_1p20V_25C` | `1.00/1.00` | **`+6.9099 ns`** (`102.49 MHz`) | `+0.0000 ns` | **`+0.3620 ns`** | `+0.0000 ns` |
   | `nom_typ_1p20V_25C` | `0.95/1.05` | **`+6.4519 ns`** (`97.89 MHz`) | `+0.0000 ns` | **`+0.2812 ns`** | `+0.0000 ns` |
   | `nom_typ_1p20V_25C` | `0.90/1.10` | **`+5.9224 ns`** (`93.07 MHz`) | `+0.0000 ns` | **`+0.1693 ns`** | `+0.0000 ns` |
   | `nom_fast_1p32V_m40C` | `1.00/1.00` | **`+9.2095 ns`** (`134.09 MHz`) | `+0.0000 ns` | **`+0.2116 ns`** | `+0.0000 ns` |
   | `nom_fast_1p32V_m40C` | `0.95/1.05` | **`+8.9492 ns`** (`129.57 MHz`) | `+0.0000 ns` | **`+0.1559 ns`** | `+0.0000 ns` |
   | `nom_fast_1p32V_m40C` | `0.90/1.10` | **`+8.6888 ns`** (`125.34 MHz`) | `+0.0000 ns` | **`+0.0931 ns`** | `+0.0000 ns` |

   - **Baseline Cross-Check:** `1.00/1.00` matches official `STAPostPNR` (`60-summary.rpt`) with **`delta = +0.0000 ns`** on both `nom_slow` setup (`+1.3422 ns`, worst path is core r2r `_42704_ -> _42209_`) and `nom_fast` hold (`+0.2116 ns`). *(Note: `sta_derate_audit.py`'s secondary `report_checks -from [all_registers]` regex column is omitted above; `Full Setup WNS` / `Full Hold WNS` from `report_worst_slack` are authoritative.)*
   - **OCV Assessment:** Under **±5% OCV (`0.95/1.05`)**, all 3 nominal-RC corners remain strictly positive (`+0.5080 ns` worst setup, `+0.1559 ns` worst hold, `0.0000 ns` TNS). Under aggressive **±10% OCV (`0.90/1.10`)**, hold remains positive everywhere (`+0.0931 ns` `nom_fast`) while `nom_slow` setup reaches `58.85 MHz` (`-0.3261 ns` WNS, `-0.3517 ns` TNS; easily absorbed by `48`/`49.152 MHz` clock-as-parameter if needed).

### 6.23 Step 1 — `T5.3` Random-Init 4-State GLS & Post-Route SDF Timing Box (`test.yaml` Run `53162479764`, Job `164625995945`)

Executed on frozen Attempt #17 flattened post-PnR netlist `de4668c89c014d935cd14a8aac63cf6a253d93e595dcf3a69339fd8ffbbf801d` (`7ce2d3f`, artifact `t53-gl-randinit-sdf-report` ID `18410908304`) under Tiny Tapeout Icarus Verilog v13.0 (**simulated**, 4-state, exact Attempt #17 PDK `e73adb4045731ddec21634146d536380057f6a26`):

1. **Random-Init / All-0 / All-1 4-State Sweep (`test/test_random_init_gl.py`, `7 / 7 PASS`):**
   - All `2,964` sequential instances (`2,938 × sg13cmos5l_dfrbpq_1` + `26 × sg13cmos5l_dfrbpq_2`) force-initialized, released, and verified via `.Q` readback (`2,964/2,964` match across `all0`, `all1`, `seed1..5`, ones counts `0`, `2964`, `1470`, `1485`, `1507`, `1468`, `1463`) before `rst_n = 0`.
   - Over `20,822` active cycles (`xscrub` + `hw_clear_go` + `UART` `1 Mbps` + `SPI Mode 0` + `firmware_reflex_gl`): **`0` pad X/Z**, **`0` `xscrub` `uio_oe!=0`**, **`0` golden mismatches**, **`2/3` reflex cycles** across all 7 modes (`17.39–17.85s` each).

2. **Post-Route SDF Preflight & `-gspecify -ginterconnect` Run (`test/test_sdf_gls.py`, `SDF_BLOCKED_BY_ICARUS_VPI`):**
   - `sg13cmos5l_stdcell.v`: `grep -c specify == 84`, `ifndef FUNCTIONAL == 0`, `$setuphold == 55`, `delayed_port_refs == 254`; `dlygate4sd3_1`, `dfrbpq_1`, and `buf_4` all have `specify` blocks.
   - `nom_slow_1p08V_125C` SDF: `77,690` `INTERCONNECT`, `117,080` `IOPATH`, `44,338` `COND`, `6,370` `neg_setuphold` lines; **`50 / 50`** unique SDF `(IOPATH ...)` `CELLTYPE`s (including `RM_IHPSG13_1P_512x32_c2_bm_bist`) verified with `specify=True`.
   - Under `iverilog -gspecify -ginterconnect` (unmodified SRAM compiled without `-DFUNCTIONAL`), `0` SDF errors and `0` annotation warnings were emitted, then `vvp` aborted (`rc=-6`, `15.98s`) with `ERROR: NULL handle passed to vpi_scan. vvp: vpi_iter.cc:71: __vpiHandle* vpi_scan(vpiHandle): Assertion '0' failed.`
   - **Coverage Boundary:** Tiny Tapeout Icarus Verilog v13.0 does not evaluate `$setuphold`/`$recrem`/`$width` timing checks (delayed signals behave as copies). Post-route stdcell + interconnect + SRAM timing closure rests on **OpenSTA 3.1.0** (`+1.3422 ns` `nom_slow` setup / `+0.2116 ns` `nom_fast` hold + ±5%/±10% OCV derates in §6.22), while `T5.2` LEC (`55/55` `eqy` + `3,124/3,124` Yosys comb + `11/11` Hop B modules) proves post-PnR logical equivalence and `T5.3` Random-Init confirms 4-state reset recovery.

3. **Official `main` Promotion & `v3.6-silicon-freeze` Archive (`ca2ad81`, `gds.yaml` Run `53181206758`, Simulated, Nominal-RC):**
   - `gds` (`164685126199`): `+1.3422 ns` (`1.3422188185250488 ns`) `nom_slow` setup, `+0.2116 ns` (`0.2116294421828584 ns`) `nom_fast` hold, `34,569` stdcells (`59.81%` total / `49.89%` stdcell util), `2,275,981 µm` WL, `0.508 mV` worst IR drop, `0` DRC / LVS / slew / cap / antenna / illegal overlap; `precheck` (`164732678435`) `10/10` PASS; `gl_test` (`164732678519`) `49/49` PASS.
   - `tt_um_sandeep271958_uplse.gds` (`final/gds`) SHA-256: `c120c1d16843d6b0afceabb9eb6cc72a1b50130dc67fe4b5d8bffc2b416ea164` (`tt_submission` artifact `18423921034`).
   - `tt_um_sandeep271958_uplse.oas` SHA-256: `500bd3807294b5a8264c3cc885cccc2503a73eb988b1ceb471e52ee118d1dfba`.
   - `tt_um_sandeep271958_uplse.v` (`final/nl`) SHA-256: `de4668c89c014d935cd14a8aac63cf6a253d93e595dcf3a69339fd8ffbbf801d` (byte-identical to Attempt #17 `7ce2d3f`).

> **Local Status Note:** LibreLane / OpenROAD / Magic / KLayout / SymbiYosys PDK tools are not installed in the local macOS development environment; all synthesis, P&R, multi-corner STA, formal proofs (`sby`), and SDF/functional GLS targets run in CI (`gds.yaml` and `test.yaml`).
