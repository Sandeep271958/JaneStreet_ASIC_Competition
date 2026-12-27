# Gate 2 Adversarial-Review Handoff Packet — U-PLSE v3.6 Phase 1B Diagnostic Pause

> **Audience:** External Claude Opus Thinking audit (**STOP Gate 2** — pause after GDS Attempt #5 `GRT-0116` failure before deciding hard rollback to `v3.5-t35-green` vs Attempt #6).
> **Note:** All pre-silicon simulation, synthesis, placement, routing, and STA numbers below are **simulated** (Verilator `5.051` + behavioral IHP `RM_IHPSG13_1P_512x32_c2_bm_bist` models; LibreLane / OpenROAD `ihp-sg13cmos5l`). No 6th GDS run has been triggered.

## 1. Gate Metadata
| Field | Value |
| :--- | :--- |
| Gate | Gate 2 (Phase 1B Diagnostic Pause — Post-Attempt #5 `GRT-0116` Audit) |
| Date | `2026-12-27` |
| Branch | `s3/uplse-v36` (pushed to `origin` at `7a08410`; Gate 2 docs commit local only, unpushed) |
| RTL `HEAD` | `7a08410` (`v3.6-ultra-lean`, `BUG-42`) |
| Protected `main` | `a595388` (untouched) |
| Protected baseline tag `v3.5-t35-green` | `b025bc6` (tag object `9a85fe5`, silicon commit `5f22321`, untouched) |
| Latest `gds.yaml` run | Attempt #5 [`52060911303`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/52060911303) (`GRT-0116`, `19m`) |
| Hard Silicon Freeze | **Jan 10, 2027 (23:59 AoE)** |

## 2. Hard Invariant Checklist
| Invariant | Status | Evidence |
| :--- | :---: | :--- |
| `main` (`a595388`) & `v3.5-t35-green` (`b025bc6` / silicon `5f22321`) untouched | **PASS** | `git rev-parse --short main` = `a595388`, `v3.5-t35-green^{commit}` = `b025bc6` |
| `src/pe_fetch.sv` untouched (4-state Skid FIFO preserved) | **PASS** | Empty `git diff --stat main...HEAD` |
| `src/config.json`, `src/constraint.sdc`, `src/constraint_pnr.sdc`, `src/pdn_cfg.tcl` untouched vs `main` | **PASS** | Empty `git diff --stat main...HEAD` (Floorplan S2-wide, `GRT_ADJUSTMENT: 0.16`, PDN alignment preserved) |
| `buffer_sram_pins.tcl`, `librelane_plugin_sram_pdn.py`, `odb_stripes.py`, `trim_sram_lef.py` untouched | **PASS** | Empty `git diff --stat main...HEAD` |
| All 3 `RM_IHPSG13_1P_512x32_c2_bm_bist` macro ties intact (`A_DLY=1'b1`, `A_BIST_*=0`, `.A_MEN` gated by `ena`) | **PASS** | Unchanged in `src/tt_um_sandeep271958_uplse.v` |
| `test/clean_golden.py` & `test/test_t25_clean_room.py` clean-room isolation | **PASS** | Updated strictly by isolated `clean_room_verifier` from `docs/ARCHITECTURE.md` only (`6/6` PASS, `0` `src/` reads) |
| Zero local-path URI leaks in created/modified files & this packet | **PASS** | Only pre-existing `F11` leak remains in `pico/pin_mapping.md:50-51` (deferred to `T5.1`) |
| No 6th GDS run triggered; Gate 2 docs commit local only (no unsolicited push) | **PASS** | Stopped immediately after Attempt #5 (`52060911303`) forensics |

## 3. Git History & Diff Summary (`main...7a08410`)
- **7 commits on `s3/uplse-v36` ahead of `main` (`a595388`):**
  1. `1ca2c43` — `feat(v3.6): Phase 1A surgical silicon batch + Gate 1 fixes (BUG-30..BUG-37)`
  2. `bb97684` — `fix(v3.6-test): raise crossbar_cover depth to 12 and isolate Core 1 IMEM/wrap in v3.6 tests`
  3. `7fc4ea3` — `fix(v3.6): sync clean-room tests and fix GRT-0116/STA bottlenecks (BUG-38)`
  4. `d7af508` — `fix(v3.6): compact crossbar drive-fight debounce and restore GRT_ADJUSTMENT=0.16 (BUG-39)`
  5. `be27795` — `v3.6-lean (BUG-40): trim host_spi Shannon mux, share 32b CRC_RESIDUE, internal-only overlap`
  6. `4204921` — `fix(v3.6): BUG-41 RX frame-end CRC verdict wins over same-cycle CRC reset; Gate 1 Opus audit docs + SHA consistency`
  7. `7a08410` — `v3.6-ultra-lean (BUG-42): per-core 3b PLSE_CRC_CTRL residue LUT + close Gate 1 P1-3/P1-4/P2-1/P2-2`
- **Overall diff (`main...7a08410`):** `36 files changed, 1862 insertions(+), 490 deletions(-)`.
- **Silicon `src/` diff (`5f22321..7a08410`, 6 files, `+198 / -117`):**
  - `src/pe_assert.sv` (`+34 / -8`: registered `assert_halt_cores_q`, `assert_arm_fault_q`, `assert_hiz_active`, `chain_r0_to_r1`)
  - `src/pe_core.sv` (`+5 / -4`: S2 `act_parity` fail-safe hoisted ahead of side-set/`act_brkpt`; `BUG-31` tail-gating reverted in `BUG-38a`)
  - `src/pe_crossbar.sv` (`+39 / -17`: `assert_bus = trace_bus`, `hiz_on_hit`, internal-only `int_mask_overlap_q`)
  - `src/pe_host_spi.sv` (`+31 / -27`: `(* keep *)` on 2-FF syncs, F4 `WRAP_*` write interlock while running, `assert_halt_cores`, `PLSE_CRC_CTRL` `8'hBF` mask, RO `PLSE_CRC_VAL`)
  - `src/pe_plse.sv` (`+70 / -57`: host-aligned CRC + local 3-bit residue preset LUT, `BUG-41` frame-end priority, `ext_fault_arm`)
  - `src/tt_um_sandeep271958_uplse.v` (`+19 / -4`: `c0/c1_eff_reg_oe[7:0]`, `assert_halt_cores`, `assert_arm_fault`, `assert_hiz_active`, `xbar_drive_fight`, `c0/c1_sram_parity_err` into `alert_irq`)

## 4. Verified Pre-GDS Functional / Formal / Clean-Room Matrix (`7a08410`, **Simulated**)
| Check | Source / Command | Result | Status |
| :--- | :--- | :--- | :---: |
| Strict Verilator Lint (`-Wall` + `-DFORMAL --assert`) | Local Verilator `5.051` (13 targets) | `13 / 13 OK`, `0` warnings | **PASS** |
| Golden + Assembler + Bubble Checks | `test/test_golden.py`, `pasm.py --check-bubbles --div-int 3` | `13 / 13 OK`, `12 / 12` `.pasm` (`0` bubbles) | **PASS** |
| Line-Code Verifier | `tools/linecode_verify.py --check-all` | 9 binary presets `PROVED` (+`mlt3` `TX_ONLY`) | **PASS** |
| `T2.2b` Fetch + Real SRAM | `test/test_t22b_fetch_core.py` | `4 / 4 PASS` (**simulated**) | **PASS** |
| `T2.3` Top-Level Integration | `test/test_t23_top_v31.py` | `8 / 8 PASS` (**simulated**) | **PASS** |
| Native Verilator Differential (14 modules) | `test/verilator_harness.py` | **`50 / 50 PASS`** (`0` mismatches, **simulated**) | **PASS** |
| Clean-Room Differential (`T2.5` + `T3.4b/c/d`) | `test/test_t25_clean_room.py` | **`6 / 6 PASS`** (`106,100` active cycles / `1,132,180` edges, `0` mismatches) | **PASS** |
| Remote CI `test.yaml` (`7a08410`) | Run [`52060247575`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/52060247575) | `golden-and-verilator`, `cocotb-rtl` (`make SIM=verilator` 2-state), `formal-symbiyosys` (+ `z3`) **ALL `success`** | **PASS** |
| Remote CI `docs.yaml` (`7a08410`) | Run [`52060247546`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/52060247546) | `success` (`gds.yaml` did **not** auto-trigger) | **PASS** |
| Gate 1 Opus Audit Closure | `docs/gate_packets/gate_1.md` §8 | `P0` (`BUG-41`), `P1-1..4`, `P2-1..3` **ALL CLOSED** | **PASS** |

*Note:* CI `cocotb-rtl` executes `make SIM=verilator` (2-state, `--x-initial unique --x-assign unique`), **not** 4-state Icarus Verilog.

## 5. Complete 6-Run Simulated Physical Forensics (`v3.5-t35-green` vs v3.6 Attempts `#1–#5`)
*(All pre-silicon metrics below are **simulated**; runs `#1–#5` used Floorplan S2-wide, `11.0 ns` PnR clock, `16.667 ns` sign-off SDC.)*

| Metric (Simulated) | `v3.5-t35-green` (`51819115355`) | Att #1 (`51994007885`, `bb97684`) | Att #2 (`51998730422`, `7fc4ea3`) | Att #3 (`52005465272`, `d7af508`) | Att #4 (`52057083432`, `be27795`) | **Att #5 (`52060911303`, `7a08410`)** |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`GRT_ADJUSTMENT`** | `0.16` | `0.16` | `0.15` | `0.16` | `0.16` | `0.16` |
| **Yosys Cells / FFs / Area** | `26,543` / `2,962` / `372.8k µm²` | `27,324` / `3,076` / `383.1k µm²` | `27,114` / — / — | `27,287` / `3,054` / `382.1k µm²` | `26,847` / `3,003` / `375.6k µm²` | **`26,582` / `2,975` / `373.4k µm²`** |
| **GPL Pins / `InitPlace` HPWL** | `98,672` / `752.1k µm` | `101,156` / `750.3k µm` | `100,675` / — | `101,202` / — | `99,521` / `775.5k µm` | **`98,779` / `745.3k µm`** |
| **High-Fanout Pins (`fo>=15` / `>=50` nets)** | `17,407` / `49` | `17,683` / `52` | — | — | — | **`17,287` / `43`** |
| **GPL `Iter-1` Ovf / Iters / Infl** | `64.82` / `10` / `+8.81%` | **`46.12`** / `11` / `+8.08%` | — / `25` / — | `72.11` / `13` / `+13.07%` | `92.97` / `16` / `+20.96%` | **`83.63` / `13` / `+14.65%`** |
| **GPL Final HPWL (`µm`)** | `1,517k` | `1,511k` | — | `1,575k` | `1,613k` | **`1,565k`** |
| **`RepairDesignPostGPL` Bufs / Leg. HPWL** | `5,241` / `1,992k` | `5,256` / `1,988k` | — | — | — | **`5,309` / `2,067k`** |
| **Post-CTS Resizer `WNS0 -> WNSf` (`ns`)** | `-5.275 -> -0.747` | `-6.309 -> -1.011` | `-5.867 -> ?` | `-5.101 -> ?` | `-7.184 -> ?` | **`-6.521 -> -1.856`** |
| **Post-CTS Resizer `TNS0 -> TNSf` (`ns`)** | `-1,902.7 -> -28.6` | `-3,957.0 -> -102.5` | `-3,219.7 -> ?` | `-2,175 -> ?` | — | **`-3,740.6 -> -245.2`** |
| **Post-CTS Viol (`0 -> f`) / `sbuf` / `rsz` / `hold`** | `1,262 -> 333` / `201` / `626` / `2,372` | `1,687 -> 393` / `373` / `877` / `2,578` | `1,494 -> ?` / `309` / `764` / `2,542` | — / `345` / `784` / — | — / `485` / `1,177` / — | **`1,536 -> 531` / `299` / `822` / `2,459`** |
| **Resizer Setup Runtime (`s`)** | `252.9s` | `239.0s` | — | — | — | **`451.9s`** |
| **Pre-GRT `dpl_WL` / Insts** | `2,095k` / `35,215` | `2,101k` / `36,402` | — / `35,905` | `~2,175k` / `36,070` | `2,222k` / `35,972` | **`2,175k` / `35,510`** |
| **`STAMidPNR-2` `nom_typ` `WS` / `r2r WS` (`ns`)** | `+2.720` / `+3.867` | `+2.701` / `+3.475` | — | — | `+2.74` / — | **`+2.636` / `+2.742`** |
| **GRT `M2` / `M3` / `M4` %** | `58.34` / **`72.39`** (`71.17` post) / `13.36` | `62.09` / `73.31` / `15.17` | — / `77.68` / — | — / `76.38` / — | `69.56` / `77.56` / `25.58` | **`64.49` / `75.67` / `18.93`** |
| **GRT Total Overflows / WL (`µm`)** | **`0`** / `3,131k` | `26` (`M2:1, M3:25, H=1`) / `3,290k` | `1,419` / — | `708` (`H=2`) / — | `254` (`M2:10, M3:235, M4:9, H=2`) / `3,731k` | **`110` (`M2:10, M3:100, H=2`) / `3,445k`** |

## 6. Deep Root-Cause Analysis & Phase 1B Exit-Gate Checklist

### Phase 1B Exit-Gate Checklist
| Exit Gate | Target | Att #5 (`7a08410`) Result | Status |
| :--- | :--- | :--- | :---: |
| Functional / Formal / Clean-Room (`test.yaml`) | 100% PASS | `50/50` Verilator, `6/6` clean-room, `formal-symbiyosys` + `z3` PASS (`52060247575`) | **PASS** |
| GRT `Metal3` utilization & overflow | `<= 72%`, `0` ovf | `75.67%`, `110` ovf (`M2:10, M3:100, H=2`), `GRT-0116` | **FAIL** |
| Routed pins entering GPL | `<= 98k` | `98,779` (`+107` vs `v3.5` `98,672`) | **FAIL (marginal)** |
| Post-RCX `60 MHz` (`nom_slow >= +0.5 ns`, `nom_fast hold >= +0.15 ns`) | PASS | Blocked by `GRT-0116` (step never reached) | **BLOCKED** |
| `0` DRC / LVS / slew / cap / antenna / overlap, `check_gds_signoff.py`, `precheck`, `gl_test` | PASS | Skipped (`gds` failed at step 41) | **BLOCKED** |

### Why Attempt #5 Still Failed Despite Footprint Parity
1. **Razor-thin `Metal3` cliff in `v3.5`:** `v3.5-t35-green` already sits at **`72.39%` `Metal3`** inside `41-openroad-globalrouting` (**`86.2%` of raw tracks** after `GRT_ADJUSTMENT: 0.16`) on IHP `sg13cmos5l`'s 4-metal stack (`Metal1` = 0 GRT capacity; `Metal4` heavily blocked by SRAMs + 81 vertical PDN stripes).
2. **The Att #1 vs Att #5 inversion:** Attempt #1 had **`+2,484` more GPL pins** (`101,156` vs `98,779`) and `+742` more cells, yet achieved **`ovf1 = 46.12`** (`+8.08%` infl, `26` GRT ovf, `r2r +3.475 ns`). Attempt #5 had only **`+107` pins** vs `v3.5`, **`-120` fewer high-fanout pins (`fo>=15`)**, and **`-6.8k µm` shorter `InitialPlace` HPWL** (`745.3k` vs `752.1k µm`), yet Nesterov global placement hit `ovf1 = 83.63` (`+14.65%` infl, `+48k µm` GPL HPWL -> `+75k µm` `RepairDesignPostGPL` HPWL -> `+314k µm` GRT WL -> `110` ovf) and `ResizerTimingPostCTS` spent **`451.9s`** (hitting iter 2000 stuck at `WNS = -1.856 ns`, `531` violating endpoints).
3. **Remaining `v3.6` cross-module star wiring vs `v3.5` (`5f22321..7a08410`):**
   - `c0_eff_reg_oe[7:0]` + `c1_eff_reg_oe[7:0]` (**16 cross-module wires** -> `u_crossbar` for internal `int_mask_overlap_q`).
   - `assert_halt_cores` (`u_pe_assert -> u_host_spi`), `assert_arm_fault` (`u_pe_assert -> u_plse0/1`), `assert_hiz_active` & `xbar_drive_fight` (`u_pe_assert <-> u_crossbar`) (**4 cross-module reflex hooks**).
   - Notable fanout growth vs `v3.5`: `\c0_plse_ctrl[5]` (`27 -> 68`, `+41`), `\u_core0.exec_pending` (`26 -> 54`, `+28`), `\u_core1.exec_pending` (`28 -> 48`, `+20`), `core1_en` (`39 -> 54`, `+15`), `\c1_plse_ctrl[5]` (`34 -> 48`, `+14`).
4. **Attempt #5 `STAMidPNR-2` (`nom_typ`) critical-path check:**
   - `(* keep *)`-only STA Fix #1 **worked**: `word_buf` is completely gone from the Top-15 paths.
   - Worst path: `ena -> u_host_spi.cs_n_sync_raw_q[1] -> sw_rst (_05430_, 110 pins) -> u_core -> uio_out[7]` (`+2.636 ns` MET in `nom_typ`).
   - Worst reg-to-reg path: `c0_plse_bit_clks[3] -> u_core0.prefetch_pc_unused[6]` (`+2.742 ns`, **`-1.124 ns`** vs `v3.5`'s `+3.867 ns`).

## 7. Decision Options & Open Adversarial-Review Questions for Claude Opus Thinking

### Options
- **Option 1 — Hard Rollback to `v3.5-t35-green` (`b025bc6` / silicon `5f22321`):** Zero tapeout risk; `v3.5` is already **100% sign-off green** (`60.85 MHz` slow `+0.232 ns`, `97.63 MHz` typ, `147.89 MHz` fast, `+0.158 ns` fast hold, `0` DRC/LVS/slew/cap/hold/antenna/overlap, `1.28 mV` IR drop, `precheck` PASS, `45/45` `gl_test` PASS). Archive `v3.6` RTL on `s3/uplse-v36`, pivot immediately to Phase 2+ (firmware, decoders, clean-room, bench, docs) on frozen `v3.5` silicon.
- **Option 2 — Ultra-Stripped `v3.6-min` Attempt #6:** Drop **only** the 20 new cross-module star wires (`(b)` reflex hooks + `(d')` internal mask-overlap), keeping `(* keep *)` Host SPI STA Fix #1, host-aligned 3-bit-LUT CRC (`-186` comb cells), S2 parity fail-safe, S3 `assert_bus`, and F4 `WRAP_*` interlock — making the chip **strictly smaller and less wired than `v3.5-t35-green`** — for **one** final GDS attempt.
- **Option 3 — PnR-Only Config Sweep on `7a08410` (or investigating `Att #1` low `ovf1`):** Keep `7a08410` RTL intact and tune OpenROAD GPL/GRT knobs in `src/config.json` (e.g., `PL_TARGET_DENSITY_PCT`, `PL_WIRE_LENGTH_COEF`, `DESIGN_REPAIR_MAX_WIRE_LENGTH`, or per-layer `GRT_ADJUSTMENT` with Floorplan S2-wide & PDN untouched), or investigate why `Att #1` (which included `pe_core` STA Fix #2) had `ovf1 = 46.12`.

### Open Questions for Claude Opus Thinking
1. **Rollback vs one final Attempt #6 (`Jan 10, 2027` Hard Freeze):** Given 5 consecutive `GRT-0116` failures against a razor-thin `72.39%` `Metal3` (`86.2%` raw track) ceiling and a proven 100%-green `v3.5-t35-green` baseline, is the value of `v3.6` deltas worth another GDS cycle, or should we lock `v3.5` now and maximize Phase 2–5 quality?
2. **Diagnosing the `Att #1` (`46.12` ovf1, `26` GRT ovf) vs `Att #5` (`83.63` ovf1, `110` GRT ovf) inversion:** Why did `Att #5` (smaller, fewer pins, fewer `fo>=15` nets, shorter `InitialPlace`) suffer `1.8×` worse GPL `Iter-1` overflow and `-1.124 ns` worse `r2r` slack than `v3.5` and `Att #1`? Is this pure Nesterov placement-basin noise around the `72%` cliff, or a structural fanout issue (`\c0_plse_ctrl[5]` `27 -> 68`, `\u_core0.exec_pending` `26 -> 54`, `ena -> sw_rst` chain)?
3. **If Attempt #6 is authorized, Option 2 vs Option 3:** Which single shot has the highest probability of passing `0` GRT overflow **and** closing `60 MHz` (`>= +0.5 ns` slow setup, `+0.15 ns` fast hold) **and** `0` DRC/LVS/slew/cap/antenna/overlap in one pass? Specifically, in Option 2, would removing the 16 `eff_reg_oe` wires + 4 reflex hooks reliably pull `Metal3` below `72%`, or is `Option 3` (`GRT`/GPL knob tuning) risky for post-RCX `DRT` shorts?
4. **If rolling back to `v3.5-t35-green` (`Option 1`), what are the exact acceptance caveats?** Quantify the real-world impact of staying on `v3.5`: `+0.232 ns` `nom_slow` setup margin on Host SPI Path #1 (Host SPI rated `<= 4.0 MHz` rec / `5.0 MHz` max), firmware-side RX CRC expected-residue comparison (`0x6`, `0xB001`, `0xF0B8`, `0xDEBB20E3`), software-polled `sram_parity_err` / `WRAP_*` discipline, and lack of autonomous HW reflex hooks (`halt_cores`/`arm_fault`/`hiz_on_hit`/`chain_r0_to_r1`).
