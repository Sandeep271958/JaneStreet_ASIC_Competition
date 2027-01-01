# Gate 2 Adversarial-Review Handoff Packet — U-PLSE v3.6 Phase 1B Full Silicon Sign-Off (`GREEN`)

> **Audience:** External Claude Opus Thinking audit (**STOP Gate 2** — full **100% GREEN** Phase 1B sign-off on silicon commit `7ce2d3f` / GDS Attempt #17 Run `52513514220` prior to starting Phase 2 `T4.1`–`T4.3`).
> **Note:** All pre-silicon simulation, synthesis, placement, routing, IR-drop, DRC/LVS, and STA numbers below are **simulated** (Verilator + behavioral IHP `RM_IHPSG13_1P_512x32_c2_bm_bist` models; LibreLane 3.1 / OpenROAD `ihp-sg13cmos5l`). **Nominal-RC only:** OpenRCX generates `nom_slow_1p08V_125C`, `nom_typ_1p20V_25C`, and `nom_fast_1p32V_m40C`; separate `min`/`max` RC corners are not produced by this PDK flow.

## 1. Gate Metadata
| Field | Value |
| :--- | :--- |
| Gate | **Gate 2 — Phase 1B Full Silicon Sign-Off (`GREEN`)** |
| Date | `2026-12-29` |
| Branch | `s3/uplse-v36` (silicon `HEAD = 7ce2d3f`; docs commit adds `[skip ci]`) |
| Silicon Commit (`HEAD` at GDS) | `7ce2d3f` (`7ce2d3f0c13fd12817d7a5764e5e5abceee24b1c`) |
| Protected `main` | `a595388` (`a5953883fd72f19c1d5a95f55b0b56cd49bf1d23`, untouched) |
| Protected Baseline Tag `v3.5-t35-green` | `9a85fe5` -> `b025bc6` (silicon commit `5f22321`, untouched) |
| `gds.yaml` Run (Attempt #17) | [`52513514220`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/52513514220) — **100% PASS** (`gds` + `check_gds_signoff.py` + `precheck` + `49/49` `gl_test`, `2h58m51s`) |
| `test.yaml` Run | [`52512646167`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/52512646167) — **100% PASS** (`golden-and-verilator`, `cocotb-rtl`, `formal-symbiyosys`) |
| `docs.yaml` Run | [`52512646158`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/52512646158) — **PASS** |
| Hard Silicon Freeze (`v3.6-silicon-freeze`) | **Jan 10, 2027 (23:59 AoE)** (NOT tagged yet) |

## 2. Git State & Diff Summary (`main...7ce2d3f`)
- **Zero non-doc edits after silicon commit `7ce2d3f`:** `git diff 7ce2d3f -- src/ formal/ test/ assembler/ tools/ .github/ buffer_sram_pins.tcl librelane_plugin_sram_pdn.py odb_stripes.py trim_sram_lef.py` is **empty**.
- **Branch diff (`main...7ce2d3f`):** `41 files changed, 3266 insertions(+), 1669 deletions(-)`.
- **Silicon / PD / Workflow commits on `s3/uplse-v36` ahead of `main` (`a595388`):**
  - `1ca2c43`..`7a08410` — Phase 1A surgical batch + Gate 1 fixes (`BUG-30..42`)
  - `5ea5b30` — Attempt #5 forensics & Gate 2 diagnostic pause packet
  - `7e93398` — `BUG-43` (`v3.6-min`, Option 2 authorized by Gate 2 Opus audit)
  - `85493fe`, `ece646a` — `BUG-44` bit-exact RTL compaction + Verilator `5.055` decl order
  - `4f9508e` — `BUG-45` bit-exact `nom_slow` setup closure (`pe_trace`/`pe_host_spi`/`pe_core`)
  - `5056e73` — `BUG-46` decouple `ena` from `comb_execute` & `GRT_RESIZER_HOLD_SLACK_MARGIN: 0.22`
  - `a361503` — `BUG-47` recalibrate `constraint_pnr.sdc` `11.0 -> 13.2 ns` (later reverted in `BUG-52`)
  - `f32265f` — `BUG-48` `PL/GRT_RESIZER_SETUP_BUFFERING: false` + `12.5 ns` P&R SDC
  - `a188e77` — `BUG-49` sever `pe_shifter` RX->TX arc, `pe_trace` `add14`, `ena` `stream_*_ack`
  - `fa28c62` — `BUG-50` isolate `ena`-free `pe_core_exec` via `SYNTH_KEEP_HIERARCHY_MODULES`
  - `8c18a1c` — `BUG-51` lean write-enable `pe_core_exec` boundary (`25,080` cells, `92,909` pins)
  - `c1e7746` — `BUG-52` `fast_pin_data` (sever `core_add_sub`), direct `comp_c`, Shannon `marker_any`, restore `11.0 ns` P&R SDC
  - `1e39164` — `BUG-53` `DRT_ANTENNA_REPAIR_MARGIN: 15`, `DRT_ANTENNA_REPAIR_ITERS: 6`
  - `7ce2d3f` — `BUG-54` `"+OpenROAD.ResizerTimingPostGRT": "OpenROAD.RepairAntennasPostGRT"`, restore `DRT_ANTENNA_REPAIR_ITERS: 3`
- **Docs-only Gate 2 commit (`[skip ci]`):** updates `pico/pin_mapping.md` (`F11` path scrub + Host SPI rating), `docs/TIMING_CLOSURE.md`, `docs/AI_VERIFICATION_LOG.md`, `docs/JOURNAL.md`, `docs/IMPLEMENTATION_PLAN.md`, `README.md`, and this file.

## 3. Hard Invariant Checklist
| Invariant | Status | Evidence |
| :--- | :---: | :--- |
| `main` (`a595388`) & `v3.5-t35-green` (`9a85fe5` / `b025bc6` / silicon `5f22321`) untouched | **PASS** | `git rev-parse main` = `a595388...`, `git rev-parse v3.5-t35-green` = `9a85fe5...` |
| `src/pe_fetch.sv` untouched (4-state Skid FIFO preserved) | **PASS** | Empty `git diff main...HEAD -- src/pe_fetch.sv` |
| `src/constraint.sdc` (`16.667 ns`), `src/constraint_pnr.sdc` (`11.0 ns`), `src/pdn_cfg.tcl` untouched vs `main` | **PASS** | Empty `git diff main...HEAD` across all three files |
| `buffer_sram_pins.tcl`, `librelane_plugin_sram_pdn.py`, `odb_stripes.py`, `trim_sram_lef.py` untouched vs `main` | **PASS** | Empty `git diff main...HEAD` across all four scripts |
| Floorplan S2-wide (`[228.16, 3.78] FS`, `[1262.24, 3.78] FS`, `[1262.24, 514.08] N`) & PDN stripes untouched | **PASS** | `src/config.json` `MACROS`, `ROUTING_OBSTRUCTIONS`, `PDN_*` identical to `v3.5-t35-green` |
| Authorized `src/config.json` additions (`BUG-46/48/50/53/54`) | **PASS (authorized)** | `SYNTH_KEEP_HIERARCHY_MODULES: ["pe_core_exec"]`, `PL/GRT_RESIZER_SETUP_BUFFERING: false`, `GRT_RESIZER_HOLD_SLACK_MARGIN: 0.22`, `DRT_ANTENNA_REPAIR_MARGIN: 15`, `DRT_ANTENNA_REPAIR_ITERS: 3`, `"+OpenROAD.ResizerTimingPostGRT": "OpenROAD.RepairAntennasPostGRT"` |
| All 3 `RM_IHPSG13_1P_512x32_c2_bm_bist` ties intact (`A_DLY=1'b1`, `A_BIST_*=0`, `.A_MEN` gated by `ena`) | **PASS** | Verified lines `338–353`, `359–374`, `829–844` of `src/tt_um_sandeep271958_uplse.v` |
| Clean-room isolation (`test/clean_golden.py`, `test/test_t25_clean_room.py`) | **PASS** | Authored strictly by isolated `clean_room_verifier` from `docs/ARCHITECTURE.md` only (`6/6` PASS) |
| Zero local URI path leaks across repo & packet | **PASS** | Pre-existing `F11` leak in `pico/pin_mapping.md:50-51` scrubbed; zero local URI scheme matches in this packet or repo docs |
| No unsolicited `gds.yaml` trigger & `v3.6-silicon-freeze` not tagged | **PASS** | Docs commit uses `[skip ci]`; freeze reserved for Jan 10, 2027 after Phase 3 |

## 4. Candid `v3.6-min` Silicon Scope & Defect Summary (`BUG-30` .. `BUG-54`)
- **Retained v3.6 Silicon Upgrades (in `7ce2d3f`):**
  1. **Host SPI STA Fix #1 (`BUG-30`/`40`):** `(* keep *)` on `pe_host_spi.sv` 2-FF CDC syncs (`cs_n_sync_raw_q`, `sclk_sync_q`, `mosi_sync_q`), eliminating `v3.5`'s Path #1 `word_buf` merge at 0-cell cost. (Host SPI rated **`<= 4.0 MHz` recommended / `5.0 MHz` max**.)
  2. **`S1` + `(c')` Host-Aligned Universal 1–32b CRC (`BUG-32`/`41`/`42`):** Variable width-shifters removed; per-core 3-bit `PLSE_CRC_CTRL[2:0]` RX expected residue LUT (`0x0`, `0x6`, `0xB001`, `0xF0B8`, `0xDEBB20E3`); TX `crc_xorout_inv`; sticky RX frame-end `crc_mismatch_q` exposed on `SYS_STATUS[15]`; `BUG-41` ensures frame-end verdict beats same-cycle CRC reset.
  3. **`S2` SRAM Parity Fail-Safe (`BUG-33`):** `act_parity` stalls *before* side-set and opcode execution, suppresses all pin/OE/RF/FIFO writes, un-bypassable by `dbg_step`, and asserts `STATUS_IRQ`.
  4. **`S3` Unified Observation Bus (`BUG-34`):** `assert_bus = trace_bus = {uo_out[7:2], ui_in_sync1_q[5:4], uio_in_sync1_q[7:0]}` (exposes `PROTO_IN[1:0]`, removes `HOST_MISO`/`STATUS_IRQ` self-observation).
  5. **`F4` Runtime `WRAP_*` Write Interlock (`BUG-35`):** Host SPI ignores writes to `WRAP_TARGET`/`WRAP_END` while `core*_en == 1`.
- **Honestly Dropped in `BUG-43` (`v3.6-min`, Option 2 per prior Gate 2 Opus audit):**
  - `(b)` `ASSERT_CTRL` closed-loop reflex hooks (`halt_cores_on_hit`, `arm_fault_on_hit`, `hiz_on_hit`, `chain_r0_to_r1`) — `ASSERT_CTRL` mask remains `16'h3333` (`freeze_la`, `irq_on_hit`, `ext_trig` pulse remain intact).
  - `(d')` Crossbar external drive-fight & internal dual-core mask-overlap — `c0/c1_err_byte[7] = 1'b0`.
- **Key Physical-Closure Fixes (`BUG-43..BUG-54`):**
  - `BUG-43/44`: Removed 27 cross-module star wires + 6 bit-exact RTL compactions (`pe_fifo`/`pe_core`/`pe_plse`/`pe_trace`/`pe_assert`/`pe_host_spi`).
  - `BUG-45..49`: Fixed `will_consume_stream` false arc, redundant `ena &&` gates, `read_reg_mux` comparators, OpenROAD `BufferMove` 325-buffer `rebuffer` daisy-chains (`PL/GRT_RESIZER_SETUP_BUFFERING: false`), and `pe_shifter` RX->TX arc.
  - `BUG-50/51`: Isolated lean write-enable, `ena`-free `module pe_core_exec` (`SYNTH_KEEP_HIERARCHY_MODULES: ["pe_core_exec"]`) -> `25,080` cells, `92,909` pins, `0/0/0` GRT ovf in `12 s`.
  - `BUG-52`: Severed `core_add_sub` from `comb_pin_apply`/`branch_target`/`plse_set_bypass_val` (`fast_pin_data[14:0]`), replaced serial `eff_in_c`/`comp_c`, Shannon-factored `marker_any` in `pe_trace.sv`, restored `11.0 ns` P&R SDC -> `nom_slow` `+1.3422 ns`.
  - `BUG-53/54`: Added `"+OpenROAD.ResizerTimingPostGRT": "OpenROAD.RepairAntennasPostGRT"` so `47-openroad-repairantennaspostgrt-1` inserts `GRT-0302` layer jumpers (`33` on `30` nets + `65` diodes + `1` final jumper) **after** `ResizerTimingPostGRT`, clearing `80 -> 0` antenna violations before `DetailedRouting`.

## 5. Complete Verification Matrix (`7ce2d3f`, All Pre-Silicon Metrics Simulated)
| Check | Source / Workflow | Result | Status |
| :--- | :--- | :--- | :---: |
| Strict Verilator Lint (`-Wall` / `-DFORMAL --assert`) | Local + CI `test.yaml` | `0` warnings across all RTL/formal targets (incl. bare `pe_core` w/ `pe_core_exec`) | **PASS** |
| Golden + Assembler + Bubble Check | `test_golden.py`, `pasm.py --check-bubbles --div-int 3` | `13/13` OK, `12/12` `.pasm` (`0` bubbles) | **PASS** |
| Line-Code Verifier (`Z3` + BFS) | `tools/linecode_verify.py --check-all`, `test_linecode_verify.py` | `9/9` binary presets `PROVED` (+`MLT-3` `TX_ONLY`), `9/9` `z3` in CI | **PASS** |
| `T2.2b` Fetch + Real SRAM / `T2.3` Top | `test_t22b_fetch_core.py`, `test_t23_top_v31.py` | `4/4` PASS / `8/8` PASS (**simulated**) | **PASS** |
| Native Verilator Differential (14 modules) | `test/verilator_harness.py` | **`49/49` PASS** (`225,042` random cycles, `0` mismatches, **simulated**) | **PASS** |
| Clean-Room Differential (`T2.5` + `T3.4b/c/d`) | `test/test_t25_clean_room.py` | **`6/6` PASS** (`106,100` active cycles / `1,132,180` edges, `0` mismatches) | **PASS** |
| CI `test.yaml` (`52512646167`) | GitHub Actions (`7ce2d3f`) | `golden-and-verilator`, `cocotb-rtl` (`make SIM=verilator` 2-state, `49/49`), `formal-symbiyosys` (`15/15` + `2/2` `pe_fetch` + `9/9` `z3`) **ALL `success`** | **PASS** |
| CI `docs.yaml` (`52512646158`) | GitHub Actions (`7ce2d3f`) | **`success`** | **PASS** |
| CI `gds.yaml` `gds` job (`162464888869`) | Run `52513514220` (`2h38m10s`) | `Build GDS` **PASS** (`flow__errors__count = 0`) + `tools/check_gds_signoff.py` **PASS** | **PASS** |
| CI `gds.yaml` `precheck` (`162556658955`) | Run `52513514220` (`8m47s`, art `18153506661`) | Tiny Tapeout Precheck **PASS** (KLayout `pin_label`/`sg13cmos5l`/`zero_area`, top macro, forbidden layer, `prBoundary`, pin check, Verilog syntax) | **PASS** |
| CI `gds.yaml` `gl_test` (`162556658892`) | Run `52513514220` (`20m27s`, art `18154163209`) | **`TESTS=49 PASS=49 FAIL=0 SKIP=0`** (`38.71 ms` simulated structural netlist + `3x` behavioral SRAMs, incl. all 4 `test_v36_silicon_batch` tests) | **PASS** |
| CI `gds.yaml` `viewer` (`162556662602`) | Run `52513514220` | `skipped` (expected while repo is private until `T6.3`) | **N/A** |

## 6. Head-to-Head Silicon Sign-Off & Phase 1B Exit-Gate Checklist (Simulated, Nominal-RC)
| Metric / Exit Gate | `AGENTS.md` Target | `v3.5-t35-green` (`51819115355`) | **`v3.6-min` Att #17 (`52513514220`, `7ce2d3f`)** | Status |
| :--- | :---: | :---: | :---: | :---: |
| Clock (`constraint.sdc`) | `60.0 MHz` (`16.667 ns`) | `60.0 MHz` | **`60.0 MHz` (`16.667 ns`)** | **PASS** |
| `nom_slow_1p08V_125C` Setup WS (`F_max`) | `>= +0.5 ns` (`+0.8–1.2` tgt) | `+0.232 ns` (`60.85 MHz`) | **`+1.3422 ns` (`65.25 MHz`, `0` viols)** | **PASS** |
| `nom_typ_1p20V_25C` Setup WS (`F_max`) | `>= 0` | `+5.515 ns` (`97.63 MHz`) | **`+6.9099 ns` (`103.25 MHz` r2r, `0` viols)** | **PASS** |
| `nom_fast_1p32V_m40C` Setup WS (`F_max`) | `>= 0` | `+8.135 ns` (`147.89 MHz`) | **`+9.2095 ns` (`154.85 MHz` r2r, `0` viols)** | **PASS** |
| `nom_fast_1p32V_m40C` Hold WS (`0` viols all) | `>= +0.15 ns` | `+0.158 ns` | **`+0.2116 ns` (`0` viols all 3 corners)** | **PASS** |
| `Metal3` GRT Utilization & Overflow | `<= 72%`, `0` ovf | `71.17%` post (`72.39%` init) / `0` | **`68.57%` (`0/0/0` ovf in `13 s`)** | **PASS** |
| GPL Routed Pins | `<= 98,000` | `98,672` | **`93,578`** (`-5,094` vs `v3.5`) | **PASS** |
| Yosys Cells / Final Stdcells / DRT WL | — | `26,543` / `35,902` / `2,438,200 µm` | **`25,174` / `34,569` / `2,275,981 µm`** | **PASS** |
| DRT DRC / KLayout DRC / LVS / Antenna / Overlap | `0` all | `0 / 0 / 0 / 0 / 0` | **`0 / 0 / 0 / 0 / 0`** (`34` jumpers, `238` diodes) | **PASS** |
| Max Slew / Max Cap / Disconn / Flow Err | `0` all | `0 / 0 / 0 / 0` | **`0 / 0 / 0 / 0`** (`2` soft fanout `<= 15`) | **PASS** |
| PDN (`PSM-0040`) `VPWR` / `VGND` IR Drop | `100%` connected | `1.28 mV` / `0.529 mV` | **`0.508 mV` (`0.04%`) / `0.399 mV` (`0.03%`)** | **PASS** |
| `check_gds_signoff.py` + `precheck` + `gl_test` | ALL PASS | PASS / PASS / `45/45` | **PASS / PASS / `49/49` (`38.71 ms`)** | **PASS** |

- **Critical-Path Verification (`nom_slow_1p08V_125C/max.rpt`, Simulated):**
  - Path `#1`: `u_core1.exec_pending -> _42209_` (**`+1.3422 ns` MET**).
  - Path `#2`: `_42180_ -> _41347_` (`+1.6234 ns`); Paths `#3..#10`: `+1.6393..+1.7677 ns`.
  - First `ena` path: Rank **`#294`** (`ena -> _43077_`, `+3.0329 ns`). Zero `word_buf` or `u_sram_*` paths near critical.
  - Worst `nom_fast` hold path: `u_core0.u_fetch.skid0_q[21] -> _43039_` (**`+0.2116 ns` MET**).

## 7. Open Adversarial-Review Questions for Claude Opus Thinking (Before Phase 2)
1. **Sign-Off & Freeze Readiness:** With `7ce2d3f` beating `v3.5-t35-green` on every physical/timing metric (`+1.3422 ns` vs `+0.232 ns` `nom_slow`, `+0.2116 ns` vs `+0.158 ns` `nom_fast` hold, `68.57%` vs `71.17%` `Metal3`, `93,578` vs `98,672` pins, `0.508 mV` vs `1.28 mV` IR drop, `0` DRC/LVS/slew/cap/antenna/overlap, `49/49` `gl_test`), do you approve locking `7ce2d3f` as the frozen silicon candidate heading into Phase 2 (`T4.1`–`T4.3`) with **zero further `src/` edits** unless a Phase 2 bug surfaces?
2. **`SYNTH_KEEP_HIERARCHY_MODULES: ["pe_core_exec"]` & `RepairAntennasPostGRT` Implications:** Are there any subtle concerns for Phase 4 **`eqy` post-PnR LEC (`T5.2`)** (note OpenROAD flattens `pe_core_exec` into `final/nl/*.nl.v`) or for **IHP `sg13cmos5l` `dlygate4sd3_1` antenna/hold behavior** (`BUG-54` `GRT-0302` jumper insertion)?
3. **Phase 2 Priority & Killer Demo Scoping (without dropped `(b)`/`(d')`):** Given `ASSERT_CTRL` mask is `16'h3333` (`freeze_la`, `irq_on_hit`, `ext_trig` pulse intact, no HW `halt_cores`/`arm_fault`/`hiz_on_hit`), should we confirm exact wording for **Killer Demo 1** (CAN 2.0B / CAN-FD conformance using `DEADLINE_REQ_ACK` + `freeze_la` + `irq_on_hit` + `ext_trig` + RP2350/firmware response, never claiming dropped HW reflex bits) and confirm `T4.1` (≥1M-cycle clean-room overhaul) + `T4.2` (unbounded `mode prove` + ≥8 negative controls) + `T4.3` (`sigrok-cli`/OpenOCD/`scapy`) start order?
4. **Honesty Check on Pre-Stripe `Checker.PowerGridViolations: 318`:** `tools/check_gds_signoff.py` reports `318` pre-stripe warnings superseded by post-`ExtendPowerStripes` `OpenROAD.IRDropReport` (`[INFO PSM-0040]` 100% connected, `0.508 mV` VPWR / `0.399 mV` VGND). Should we add any additional verification note during `T5.1`'s `ERROR_ON_PDN_VIOLATIONS: false` audit?
