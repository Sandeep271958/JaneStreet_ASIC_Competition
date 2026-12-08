# Physical Design & Multi-Corner Timing Closure Guide

**Target Technology:** IHP 130nm CMOS5L (`ihp-sg13cmos5l` / `sg13g2` compatible)  
**Top Module:** `tt_um_top`  
**Die Allocation:** Tiny Tapeout 8×4 Tiles (`info.yaml`)  
**Target Clock Frequency:** 48.0 MHz (`CLOCK_PERIOD = 20.833 ns`)  

---

## 1. Architectural Choices for Physical Implementation

1. **Balanced Instruction RAM Muxing (`src/pe_core.sv`):**
   - Each 32 × 18-bit micro-engine instruction array is structured as a synchronous DFF register file feeding an explicit 2-stage balanced read tree (`gen_imem_mux1` 4:1 stage-1 muxes -> `comb_imem_mux2` 8:1 stage-2 mux), keeping single-cycle fetch-to-execute combinational depth comfortably below the 20.833 ns budget at worst-case PVT.
2. **Registered Glitch-Free Crossbar Pad Boundary (`src/pe_crossbar.sv`):**
   - `uo_out[7:0]`, `uio_out[7:0]`, and `uio_oe[7:0]` are driven directly from edge-triggered registers inside `u_crossbar`, guaranteeing zero glitch propagation to off-chip pads while preventing external load capacitance from chaining backward into core micro-engine paths (`base.sdc` `input_delay` / `output_delay = 4.1666 ns`, `clock_uncertainty = 0.25 ns`).
3. **Isolated U-PLSE Combinational Hold & Loopback Paths (`src/pe_plse.sv`):**
   - `comb_plse_hold` depends strictly on registered counter state (`active_out_rem`, `hold_rem_ticks`, `stuffed_pending`), eliminating combinational timing loops across `pe_core` <-> `pe_plse`.
   - `irq_host_clr_mask` clears `irq_flags` at `posedge clk` without bypassing into combinational `pe_crossbar.irq_flags`, removing a pad-to-pad feedthrough path between Host SPI inputs (`ui_in[2:0]`) and `STATUS_IRQ` (`uo_out[1]`).

---

## 2. Tiny Tapeout LibreLane Configuration (`src/config.json`)

| Parameter | Configured Value | Purpose |
| :--- | :--- | :--- |
| `FP_SIZING` | `absolute` | Uses exact `8×4` Tiny Tapeout `DIE_AREA` and `FP_DEF_TEMPLATE` pin geometry injected via `tt_tool.py --create-user-config` |
| `SYNTH_STRATEGY` | `AREA 2` | Replaces default `DELAY 4` (which emitted 9,393 ABC buffers / 36,698 cells despite >8 ns Pre-PNR slack), shrinking netlist area and cutting `DetailedRouting` / `Magic.DRC` runtime |
| `MAX_FANOUT_CONSTRAINT` | `8` | Matches `sg13cmos5l_stdcell` fanout limit `8` so `Resizer` eliminates residual post-CTS fanout violations |
| `PL_TARGET_DENSITY_PCT` | `45` | Spreads standard cells evenly across the `8×4` die to prevent Metal2/Metal3 routing congestion and clock NDR drops |
| `GRT_ADJUSTMENT` | `0.25` | Follows OpenROAD `[GRT-0704]` guidance (`0.30 -> 0.25`), relieving Metal3 overflow and keeping clock NDR intact |
| `PL_RESIZER_HOLD_SLACK_MARGIN` | `0.20` (ns) | Closes internal mux hold loops post-CTS while avoiding the 5,122 hold-buffer overshoot observed at `0.25` |
| `GRT_RESIZER_HOLD_SLACK_MARGIN` | `0.30` (ns) | Tops up worst clock-skew paths post-GRT so fast-corner (`nom_fast_1p32V_m40C`) clears `>= +0.25 ns` after RCX |
| `PL/GRT_RESIZER_SETUP_SLACK_MARGIN` | `3.5` (ns) | Forces OpenROAD gate sizing (`SizeUpMove`, `CloneMove`, `BufferMove`) across `nom_slow_1p08V_125C` before RCX so post-route setup clears `>= +1.50 ns` |
| `DESIGN_REPAIR_MAX_SLEW/CAP_PCT` | `25` (%) | LibreLane `3.1.0.dev8` placement repair slew/cap margin (replaces deprecated `PL_RESIZER_MAX_*_MARGIN`) |
| `GRT_DESIGN_REPAIR_MAX_SLEW/CAP_PCT` | `30` (%) | Post-GRT slew/cap repair margin (replaces ignored `GRT_RESIZER_MAX_*_MARGIN`), keeping high-coupling nets strictly below `0.300 pF` max-cap before RCX |
| `RUN_ANTENNA_REPAIR` / `GRT,DRT_ANTENNA_REPAIR_MARGIN` | `true` / `20` | Enables automatic antenna repair with 20% safety margin before/during DRT to prevent multi-pass `DetailedRouting` loops |
| `RUN_POST_GRT_RESIZER_TIMING` | `true` | Post-route setup/hold fixing using PDK-native `ihp-sg13cmos5l` delay/buffer cells |

*(Watchdog protection: `.github/workflows/gds.yaml` enforces `timeout-minutes: 150` on `gds` and `30` on `precheck`/`gl_test`/`viewer`; `.github/workflows/test.yaml` enforces `timeout-minutes: 20` on all jobs.)*

---

## 3. Signoff Closure Criteria & CI Verification Status

The `.github/workflows/gds.yaml` workflow runs `TinyTapeout/tt-gds-action@ttihp27a` (`pdk: ihp-sg13cmos5l`) with `precheck`, `gl_test`, and `viewer`, checking the following project gates before tapeout submission:

- **Physical Verification:** 0 DRC / precheck errors, 0 LVS mismatches (Netgen), 0 unresolved antenna violations.
- **Setup Margin (`slow` corner):** Worst Negative Slack (WNS) >= `+1.50 ns` at 48 MHz (`20.833 ns`).
- **Hold Margin (`fast` corner):** Worst Hold Slack >= `+0.25 ns` across internal shift/FIFO paths and registered IO boundaries.

> **Local Status Note:** LibreLane / OpenROAD / Magic / KLayout / SymbiYosys PDK tools are not installed in the local macOS development environment; all synthesis, P&R, multi-corner STA, formal BMC (`sby`), and SDF GLS targets run in CI (`gds.yaml` and `test.yaml`).
