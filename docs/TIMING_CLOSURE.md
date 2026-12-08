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
   - `uo_out[7:0]`, `uio_out[7:0]`, and `uio_oe[7:0]` are driven directly from edge-triggered registers inside `u_crossbar`, guaranteeing zero glitch propagation to off-chip pads while preventing external load capacitance from chaining backward into core micro-engine paths (`set_output_delay -max 4.0`, `set_load 0.05` in `src/constraint.sdc`).
3. **Isolated U-PLSE Combinational Hold & Loopback Paths (`src/pe_plse.sv`):**
   - `comb_plse_hold` depends strictly on registered counter state (`active_out_rem`, `hold_rem_ticks`, `stuffed_pending`), eliminating combinational timing loops across `pe_core` <-> `pe_plse`.
   - `irq_host_clr_mask` clears `irq_flags` at `posedge clk` without bypassing into combinational `pe_crossbar.irq_flags`, removing a pad-to-pad feedthrough path between Host SPI inputs (`ui_in[2:0]`) and `STATUS_IRQ` (`uo_out[1]`).

---

## 2. Tiny Tapeout LibreLane Configuration (`src/config.json`)

| Parameter | Configured Value | Purpose |
| :--- | :--- | :--- |
| `FP_SIZING` | `absolute` | Uses exact `8×4` Tiny Tapeout `DIE_AREA` and `FP_DEF_TEMPLATE` pin geometry injected via `tt_tool.py --create-user-config` |
| `PL_TARGET_DENSITY_PCT` | `55` | Prevents local congestion around dual 32×18 imem DFF arrays and 24-pin crossbar muxes |
| `CTS_TARGET_SKEW` | `200` (ps) | Tight skew budget across Dual-Core clock boundaries and registered `u_crossbar` pads |
| `PL/GRT_RESIZER_HOLD_SLACK_MARGIN` | `0.25` (ns) | Enforces >= +0.25 ns hold margin across short shift/FIFO register chains (`pe_shifter`, `pe_host_spi`) |
| `GRT_REPAIR_ANTENNAS` | `true` | Automatic diode insertion during global/detailed routing |
| `RUN_POST_GRT_RESIZER_TIMING` | `true` | Post-route setup/hold fixing using PDK-native `ihp-sg13cmos5l` delay/buffer cells |

---

## 3. Signoff Closure Criteria & CI Verification Status

The `.github/workflows/gds.yaml` workflow runs `TinyTapeout/tt-gds-action@ttihp27a` (`pdk: ihp-sg13cmos5l`) with `precheck`, `gl_test`, and `viewer`, checking the following project gates before tapeout submission:

- **Physical Verification:** 0 DRC / precheck errors, 0 LVS mismatches (Netgen), 0 unresolved antenna violations.
- **Setup Margin (`slow` corner):** Worst Negative Slack (WNS) >= `+1.50 ns` at 48 MHz (`20.833 ns`).
- **Hold Margin (`fast` corner):** Worst Hold Slack >= `+0.25 ns` across internal shift/FIFO paths and registered IO boundaries.

> **Local Status Note:** LibreLane / OpenROAD / Magic / KLayout / SymbiYosys PDK tools are not installed in the local macOS development environment; all synthesis, P&R, multi-corner STA, formal BMC (`sby`), and SDF GLS targets run in CI (`gds.yaml` and `test.yaml`).
