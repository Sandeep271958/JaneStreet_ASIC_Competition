# Physical Design & Multi-Corner Timing Closure Guide

**Target Technology:** IHP 130nm CMOS5L (`ihp-sg13cmos5l`)  
**Top Module:** `tt_um_sandeep271958_uplse`  
**Die Allocation:** Tiny Tapeout 8×4 Tiles (`1724.16 × 710.64 µm` die, `1208172.67 µm²` core area)  
**Target Clock Frequency:** **60.0 MHz** (`CLOCK_PERIOD = 16.667 ns`, matched to RP2350 demo board `120 MHz / 2` integer PLL)

---

## 1. Architectural Choices for Physical Implementation

1. **Balanced Instruction RAM Muxing (`src/pe_core.sv`, Sprint S1 Baseline -> Sprint S2 SRAM):**
   - In the Sprint S1 baseline, each 32 × 18-bit micro-engine instruction array is structured as a synchronous DFF register file feeding an explicit 2-stage balanced read tree (`gen_imem_mux1` 4:1 -> `comb_imem_mux2` 8:1). Post-RCX diagnostics below confirm that single-cycle fetch-to-execute through this 32×18 DFF array bounds slow-corner frequency (`43.61 MHz` in run `48098694602`), motivating the Sprint S2 migration to pipelined `3 × RM_IHPSG13_1P_512x32_c2_bm_bist` foundry SRAM macros with a 2-word prefetch skid FIFO.
2. **Host SPI 2-FF CDC & Direct MISO Flop (`src/pe_host_spi.sv`, `src/pe_crossbar.sv`):**
   - External asynchronous `HOST_CS_N`, `HOST_SCLK`, and `HOST_MOSI` inputs pass through dedicated 2-FF synchronizers (`cs_n_sync_q`, `sclk_sync_q`, `mosi_sync_q`) clocked at `60.0 MHz`, bounding reliable Host SPI operation to **`<= 5.0 MHz` (`f_clk / 12`)**.
   - `uo_out[0]` (`HOST_MISO`) is driven directly from `pe_host_spi.miso_bit_reg` (`spi_miso_out`), bypassing the secondary crossbar register stage in `pe_crossbar` to shave one clock period off MISO turnaround while keeping `uo_out[7:1]`, `uio_out[7:0]`, and `uio_oe[7:0]` cleanly FF-registered.
3. **Explicit Timing Constraints (`src/constraint.sdc`):**
   - Wired via `PNR_SDC_FILE` and `SIGNOFF_SDC_FILE` in `src/config.json`: `create_clock -name clk -period 16.667`, `set_clock_uncertainty 0.25`, `set_clock_transition 0.15`, `set_false_path -from [get_ports rst_n]`, `input_delay / output_delay = 3.333 ns` (20% of period), and `set_load 0.01 pF` (10 fF).
4. **Isolated U-PLSE Combinational Hold & Loopback Paths (`src/pe_plse.sv`):**
   - `comb_plse_hold` depends strictly on registered counter state (`active_out_rem`, `hold_rem_ticks`, `stuffed_pending`), eliminating combinational timing loops across `pe_core` <-> `pe_plse`.
   - `irq_host_clr_mask` clears `irq_flags` at `posedge clk` without bypassing into combinational `pe_crossbar.irq_flags`, removing a pad-to-pad feedthrough path between Host SPI inputs (`ui_in[2:0]`) and `STATUS_IRQ` (`uo_out[1]`).

---

## 2. Tiny Tapeout LibreLane 3.1 Configuration (`src/config.json`)

| Parameter | Configured Value | Purpose |
| :--- | :--- | :--- |
| `CLOCK_PERIOD` | `16.667` | **60.0 MHz** RP2350-aligned system clock constraint |
| `PNR_SDC_FILE` / `SIGNOFF_SDC_FILE` | `"dir::constraint.sdc"` | Loads explicit constraints (eliminates `base.sdc` fallback warnings) |
| `SYNTH_STRATEGY` | `"AREA 0"` | Balanced area/speed ABC synthesis avoiding both `DELAY 4`'s 9,393-buffer explosion (`48004739093`) and `AREA 2`'s long cones (`48098694602`) |
| `MAX_FANOUT_CONSTRAINT` | `16` | Eliminates the `3,026` unnecessary `buf_1` trees triggered by `MAX_FANOUT_CONSTRAINT: 8` while preserving transition limits |
| `PL_TARGET_DENSITY_PCT` | `52` | Clusters communicating logic moderately inside the `8×4` core (`1.208 mm²`) to shorten wirelength |
| `GRT_ADJUSTMENT` | `0.25` | Follows OpenROAD `[GRT-0704]` guidance, relieving routing congestion and preserving clock NDR |
| `PL/GRT_RESIZER_HOLD_SLACK_MARGIN` | `0.05` / `0.05` | Avoids the `5,905`-cell `sg13cmos5l_dlygate4sd3_1` hold-buffer bloat triggered by `0.20/0.30` margins (on top of `0.25 ns` uncertainty) |
| `PL/GRT_RESIZER_SETUP_SLACK_MARGIN` | `0.25` / `0.25` | Targets true critical setup paths without over-sizing 400+ false endpoints |
| `DESIGN_REPAIR_MAX_SLEW/CAP_PCT` | `20` / `20` | Placement slew/cap repair margin (`GRT`: `25` / `25`) to prevent post-RCX slew/cap violations |
| `DESIGN_REPAIR_BUFFER_OUTPUT_PORTS` | `true` | Buffers heavy output pad nets to eliminate post-RCX max-cap / max-slew violations |
| `RUN_ANTENNA_REPAIR` / `GRT,DRT_ANTENNA_REPAIR_MARGIN` | `true` / `20` | Automatic antenna repair with 20% safety margin before/during DRT |
| `RUN_MAGIC_DRC` / `RUN_KLAYOUT_DRC` | `false` / `true` | Disables Magic's `>42 min` full-chip DRC hang while enforcing fast native Foundry KLayout DRC in both LibreLane and `precheck` |

*(Watchdog protection: `.github/workflows/gds.yaml` enforces `timeout-minutes: 180` on `gds` and `30` on `precheck`/`gl_test`/`viewer`; `.github/workflows/test.yaml` enforces `timeout-minutes: 20` on all jobs.)*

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

### Target Signoff Gates (Tracked in CI)
- **Sprint S1 Gate (`.github/workflows/gds.yaml` + `precheck` + `gl_test`):** Complete `gds` without timeout, `0` KLayout DRC errors, `0` Netgen LVS mismatches, `0` antenna violations, `0` hold violations, passing `precheck` & `gl_test`, and improved post-RCX slow-corner Fmax (full **60.0 MHz** slow-corner closure targets Sprint S2 pipelined SRAM fetch if single-cycle 32×18 DFF muxing remains below 60 MHz in `nom_slow_1p08V_125C`).
- **Sprint S2–S5 Final Tapeout Gate:** `>= 60.0 MHz` (`16.667 ns`) closed cleanly across `nom_slow_1p08V_125C` / `nom_typ_1p20V_25C` / `nom_fast_1p32V_m40C` (`>= +0.25 ns` hold margin, `0` slew/cap/DRC/LVS/antenna violations, `100%` SRAM PDN stripe IR-drop connectivity).

> **Local Status Note:** LibreLane / OpenROAD / Magic / KLayout / SymbiYosys PDK tools are not installed in the local macOS development environment; all synthesis, P&R, multi-corner STA, formal proofs (`sby`), and SDF/functional GLS targets run in CI (`gds.yaml` and `test.yaml`).
