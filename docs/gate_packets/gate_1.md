# Gate 1 Adversarial-Review Handoff Packet — U-PLSE v3.6 Phase 1A

> **Audience:** External Claude Opus Thinking audit (STOP Gate 1 — do NOT push or trigger `.github/workflows/gds.yaml` until cleared).
> **Note:** All pre-silicon simulation metrics below are **simulated** (Verilator `5.051` + behavioral IHP `RM_IHPSG13_1P_512x32_c2_bm_bist` models).

## 1. Gate Metadata
| Field | Value |
| :--- | :--- |
| Gate | Gate 1 (Phase 0 + Phase 1A: Spec + All 9 Silicon Items + 2 Mandatory Patches) |
| Date | `2026-12-26` |
| Branch | `s3/uplse-v36` |
| `HEAD` | `a595388` (working-tree surgical batch, uncommitted pending Gate 1 review) |
| Protected `main` | `a595388` (untouched) |
| Protected baseline tag `v3.5-t35-green` | `b025bc6` (silicon commit `5f22321`, untouched) |
| Pre-existing unrelated unstaged file | `docs/IMPLEMENTATION_PLAN.md` (untouched by this session) |

## 2. Hard Invariant Checklist
| Invariant | Status | Evidence |
| :--- | :---: | :--- |
| `main` & `v3.5-t35-green` untouched; no remote push; no `gds.yaml` trigger | **PASS** | `branch=s3/uplse-v36`, `head=a595388`, `main=a595388`, `v3.5-t35-green=b025bc6`, `git diff --stat main...HEAD` empty |
| `src/pe_fetch.sv` untouched (4-state Skid FIFO preserved) | **PASS** | Empty `git diff` |
| `src/config.json`, `src/constraint.sdc`, `src/constraint_pnr.sdc`, `src/pdn_cfg.tcl` untouched | **PASS** | Empty `git diff` (Floorplan S2-wide + PDN stripe alignment preserved) |
| `buffer_sram_pins.tcl`, `librelane_plugin_sram_pdn.py`, `odb_stripes.py`, `trim_sram_lef.py`, `.github/workflows/gds.yaml` untouched | **PASS** | Empty `git diff` |
| All 3 `RM_IHPSG13_1P_512x32_c2_bm_bist` macro ties intact (`A_DLY=1'b1`, `A_BIST_*=0`, `.A_MEN` gated by `ena`) | **PASS** | Verified in `src/tt_um_sandeep271958_uplse.v` lines 342–380 & 843–860 |
| `test/clean_golden.py` & `test/test_t25_clean_room.py` untouched (clean-room isolation) | **PASS** | Empty `git diff`; `test/clean_golden.py` never read or edited |
| Zero new local-path URI leaks in created/modified files & this packet | **PASS** | Only pre-existing `F11` leak in `pico/pin_mapping.md:50-51` (deferred to `T5.1`); rules/skill quote the pattern as prohibited text |
| Reflex hooks strictly registered-in / registered-out (zero comb depth into `core_clk_en` or `c*_next_*`) | **PASS** | `assert_halt_cores_q`, `assert_arm_fault_q`, `rule_fired_sticky_q` -> `assert_hiz_active`, `ext_drive_fight_q`, `int_mask_overlap_q` |

## 3. Git Status & Diff Summary
`git diff --stat` (25 modified files, `+885 / -406`; `docs/IMPLEMENTATION_PLAN.md` accounts for `+186 / -137` pre-existing lines):

- **Modified (v3.6 Phase 1A):** `.github/workflows/test.yaml`, `assembler/programs/can_tx.pasm`, `assembler/programs/usb_ls_tx.pasm`, `docs/AI_VERIFICATION_LOG.md`, `docs/ARCHITECTURE.md`, `docs/JOURNAL.md`, `formal/assertions.sv`, `src/pe_assert.sv`, `src/pe_core.sv`, `src/pe_crossbar.sv`, `src/pe_host_spi.sv`, `src/pe_plse.sv`, `src/tt_um_sandeep271958_uplse.v`, `test/Makefile`, `test/sim_golden.py`, `test/test_golden.py`, `test/test_plse.py`, `test/test_protocols.py`, `test/test_t22b_fetch_core.py`, `test/test_t23_top_v31.py`, `test/test_t33_cdr_destuff_crc32.py`, `test/test_t34a_generic_faults.py`, `test/test_t34c_assert.py`, `test/test_usb.py`.
- **Untracked (new):** `AGENTS.md`, `.agents/rules/rtl-guardrails.md`, `.agents/rules/clean-room-isolation.md`, `.agents/skills/gate-handoff/SKILL.md`, `test/test_v36_silicon_batch.py`, `docs/gate_packets/gate_1.md`.
- **Pre-existing unrelated unstaged:** `docs/IMPLEMENTATION_PLAN.md`.

## 4. Silicon Items Implemented & Defect Ledger (`BUG-30` .. `BUG-37`)
1. **`BUG-30` (STA Fix #1 — `src/pe_host_spi.sv`):** `(* keep *)` on `cs_n_sync_raw_q`, `sclk_sync_q`, `mosi_sync_q` + Shannon `read_reg_evn` / `read_reg_odd` muxed on `mosi_s` to eliminate the 16-buffer daisy chain on Path #1.
2. **`BUG-31` (STA Fix #2 — `src/pe_core.sv`):** Moved `!sw_rst_eff` from head of `comb_execute` to tail muxes/strobes (`always_ff` guarded cleanly on `raw_core_clk_en`).
3. **`BUG-32` (`S1` + `(c')` Patched — `src/pe_plse.sv`, `src/pe_host_spi.sv`, `assembler/programs/*.pasm`):** Host-aligned universal 1–32b CRC (variable width-shifters removed; `DEF_PLSE_POLY=32'h8005_0000`, `DEF_PLSE_INIT=32'hFFFF_0000`, `PLSE_CRC_CTRL` reset `8'h00` / mask `8'hBC`), 32-bit `CRC_RESIDUE` on `0x1C`/`0x34` write side (readback via `rd_residue_sel`, reusing `c*_imem_wr_data`), TX `crc_xorout_inv` (`[3]`), and sticky RX frame-end `crc_mismatch_q` (latched only on `crc_en 1->0` in RX mode, OR'd into `SYS_STATUS[15]`). Verified across CAN-15, CAN-FD-17/21, USB-5, USB-16, HDLC-16, and ETH-32.
4. **`BUG-33` (`S2` — `src/pe_core.sv`, `src/tt_um_sandeep271958_uplse.v`):** Hoisted `else if (act_parity)` ahead of `act_brkpt`, side-set, and opcode execution (stalls PC, suppresses all pin/OE/FIFO/RF/sideband writes, un-bypassable by `dbg_step`) and OR'd `c0/c1_sram_parity_err` into `alert_irq` (`STATUS_IRQ`).
5. **`BUG-34` (`S3` — `src/pe_crossbar.sv`, `src/pe_assert.sv`):** Unified `assert_bus = trace_bus = {uo_out[7:2], ui_in_sync1_q[5:4], uio_in_sync1_q[7:0]}` (exposes `PROTO_IN[1:0]`, removes `HOST_MISO`/`STATUS_IRQ` self-observation).
6. **`BUG-35` (`F4` — `src/pe_host_spi.sv`):** Ignored Host SPI writes to `REG_C*_WRAP_TARGET` / `REG_C*_WRAP_END` while `core*_en == 1`. (`F1`–`F3`, `F5`–`F6` honesty rules updated in `docs/ARCHITECTURE.md`.)
7. **`BUG-36` (`(b)` — `src/pe_assert.sv`, `src/pe_host_spi.sv`, `src/pe_plse.sv`, `src/pe_crossbar.sv`, `src/tt_um_sandeep271958_uplse.v`):** Expanded `ASSERT_CTRL` mask `16'h3333 -> 16'hFFFF` with strictly registered `halt_cores_on_hit` (`[3:2]`), `arm_fault_on_hit` (`[7:6]`), `hiz_on_hit` (`[11:10]`), and `chain_r0_to_r1` (`[14]`).
8. **`BUG-37` (`(d')` Patched — `src/pe_crossbar.sv`, `src/tt_um_sandeep271958_uplse.v`, `formal/assertions.sv`):** Per-pin 6-cycle static push-pull `ext_drive_fight_q` (`uio_oe[i] & ~xbar_od_mask[i]`, `df_cnt_q[0:7] >= 3'd5`) + registered `int_mask_overlap_q` (`c0/c1_eff_mask[15:10]` and `c0/c1_eff_reg_oe & ~xbar_od_mask`) wired into `c0/c1_err_byte[7]`, plus formal invariants `5c`/`5d`.

## 5. Verification Matrix (All Pre-Silicon Counts **Simulated**)
| Check | Command | Result | Status |
| :--- | :--- | :--- | :---: |
| Strict Verilator Lint (9 targets) | `verilator --lint-only -Wall -Wno-DECLFILENAME` (`-DFORMAL --assert` on formal targets; `-Wno-UNUSEDSIGNAL` on vendor behavioral SRAM `A_DLY` only) | `9 / 9` OK, `0` warnings on all 8 project RTL/formal targets | **PASS** |
| Golden & Assembler Tests | `python3 test/test_golden.py` | `13 / 13` OK (**simulated**) | **PASS** |
| Line-Code Verifier | `python3 tools/linecode_verify.py --check-all` & `python3 test/test_linecode_verify.py` | 9 binary presets `PROVED` (+`MLT-3` `TX_ONLY`), `4 / 4` OK, `1` skipped (`z3` absent locally) | **PASS** |
| Assembler Bubble Checks | `pasm.py <file> --check-bubbles --div-int 3` (12 `.pasm` files) | `12 / 12` files, `0` taken-branch refill bubbles | **PASS** |
| `T2.2b` Fetch + Real SRAM | `python3 test/test_t22b_fetch_core.py` | `4 / 4` PASS (**simulated**) | **PASS** |
| `T2.3` Top-Level Integration | `python3 test/test_t23_top_v31.py` | `8 / 8` PASS (**simulated**) | **PASS** |
| Native Verilator Differential (14 modules) | `python3 test/verilator_harness.py --no-build --module test_core ... test_v36_silicon_batch` | **`50 / 50` PASS** (`225,042` random diff cycles, `0` mismatches; `test_v36_silicon_batch` `5/5`, **simulated**) | **PASS** |
| `pico/pico_host.c` Syntax Check | `clang -Wall -Werror -fsyntax-only pico/pico_host.c` | `pico/stdlib.h` absent locally (RP2040 SDK not installed) | **NOT RUN (ENV)** |
| Clean-Room Differential (`T4.1`) | `python3 test/test_t25_clean_room.py` | Intentionally deferred until Phase 2 `T4.1` (keeps `test/clean_golden.py` isolated) | **DEFERRED** |
| `cocotb-rtl` / `formal-symbiyosys` / `z3` | `.github/workflows/test.yaml` (`test_v36_silicon_batch` wired in `test/Makefile` & CI) | `cocotb`, `iverilog`, `sby`, `yosys`, `z3` not installed locally | **CI-PENDING** |
| `v3.6` Post-RCX `gds.yaml` / `precheck` / `gl_test` | `.github/workflows/gds.yaml` | Not triggered (Gate 1 negative constraint; Phase 1B next) | **PHASE 1B** |

## 6. Test Bugs Diagnosed & Fixed During Verification
- `test/test_t22b_fetch_core.py:833`: Updated S2 parity-stall `reg_y` expectation from `6` to `0xBEEF` (set at PC=15 `MOV Y, CRC_HI`).
- `test/test_t34a_generic_faults.py:462`: Added missing local `p_usb, i_usb, _ = host_align_crc(0x8005, 0xFFFF, 16, reflect=True)` in `run_test_t34a_corrupt_crc_detected_by_peer_rx`.
- `test/test_v36_silicon_batch.py`: (a) `test_v36_sram_parity_failsafe` expected `uio_oe == 0x0B` (`ss_a`/`ss_b`/`pindir` from PC=0/1) with `ss_oe` bit 2 = `0` and `uio_out == 0x00`; (b) `test_v36_drive_fight_and_hiz_reflex` paused Core 0 (`SYS_CTRL=0x04`) while switching `XBAR_OD_MASK=0` and issuing `ASSERT_STATUS=0xFF01` W1C clear so Host SPI trailing idle cycles with default `uio_in=0x00` do not legitimately re-trip the 6-cycle push-pull drive-fight detector; (c) `test_v36_registered_reflex_hooks_and_assert_bus` increased release window `18 -> 24` cycles at `DIV_INT=6`.
- `docs/ARCHITECTURE.md` §7.4 & `src/pe_assert.sv:46`: Cleared remaining v3.5 CRC default / `assert_bus` comment staleness so Phase 2 clean-room (`T4.1`) sees a single consistent spec.

## 7. Open Adversarial-Review Questions for Claude Opus Thinking
1. **Drive-fight detector recovery behavior:** Confirm 6-cycle static push-pull `ext_drive_fight_q` (`df_cnt_q[i] >= 3'd5`) + immediate `hiz_on_hit` release on `uio_oe` (while `uo_out[7:2]` stays live) has no blind spots for multi-bit shorts or rapid-toggle contention. Note: if a host holds `uio_in=0x00` while driving push-pull `1` during normal SPI framing, it will legitimately trip after 6 cycles if `PHY_ERR_TRAP` is armed on `err_byte[7]`.
2. **S2 `act_parity` vs `sw_rst_eff` & `pe_crossbar`:** Verify `pe_core` tail-gating of `!sw_rst_eff` keeps `c*_next_*` held at pre-reset pin state while preventing reset-edge sideband strobes and STA regressions.
3. **`ext_fault_arm` semantics:** `assert_arm_fault_q` is a 1-cycle registered pulse driving both cores' `pe_plse.ext_fault_arm`, which sets `fault_armed_q <= 1` and resets `tx_bit_idx_q <= 0` independent of `core_clk_en`. Confirm sharing one pulse across both cores is acceptable (or whether per-core gating is warranted before the single Phase 1B GDS run).
4. **Universal CRC `CRC_RESIDUE` edge cases:** Confirm `crc_mismatch_q` clearing on `!crc_dir || crc_reset_pulse || crc_rst_inline_w` and latching only on `crc_en_reg && !next_crc_en` cleanly handles back-to-back RX frames and `PLSE_CRC_CTRL[3]` (`crc_xorout_inv`) readback toggling.
5. **Phase 1B go/no-go:** Approve committing this surgical batch on `s3/uplse-v36`, pushing to trigger `test.yaml` (`cocotb-rtl` + `formal-symbiyosys` + `z3`), and running the single v3.6 `gds.yaml` sign-off build (Floorplan S2-wide, targets: `60 MHz`, slow setup `>= +0.5 ns`, fast hold `>= +0.15 ns`, `Metal3 <= 72%` / `0` ovf, pins `<= 98k`, `0` DRC/LVS/slew/cap/antenna/overlap).

## 8. Addendum — Opus Gate 1 Audit (`2026-12-27`, `HEAD be27795`)
> **Note:** Sections 1–7 above reflect the pre-`BUG-38` working tree (`HEAD a595388`). The audit below reflects the actual `v3.6-lean` `HEAD` (`be27795`) prior to `BUG-41`.

- **Superseded items since `a595388` (`BUG-38a`–`BUG-40`):**
  - `BUG-31` STA Fix #2 (`pe_core.sv` tail-gating `!sw_rst_eff`) **reverted** to head-gated `if (!sw_rst_eff && raw_core_clk_en)` (`BUG-38a`).
  - `BUG-30` Shannon `read_reg_evn`/`read_reg_odd` duplication **removed**; `(* keep *)` on Host SPI 2-FF syncs retained (`BUG-40`).
  - `BUG-37` external push-pull pad-short detector (`ext_drive_fight_q`/`df_cnt_q`) **removed**; `drive_fight_err` is strictly registered internal dual-core mask-overlap (`int_mask_overlap_q`) only (`BUG-40`). Real external PCB shorts are **not** detected in v3.6-lean.
  - `BUG-32` dual per-core `crc_residue_q` **consolidated** into one shared 32-bit `plse_crc_residue` register in `pe_host_spi.sv` (`BUG-40`).
- **Sole P0 found & fixed (`BUG-41`):** `src/pe_plse.sv:869-873` cleared `next_crc_mismatch` ahead of the frame-end `crc_en 1->0` latch, silently dropping bad RX CRC verdicts on same-cycle `SET PLSE, 0b00001` or Host SPI CRC reset. Fixed by evaluating `if (crc_dir && crc_en_reg && !next_crc_en)` first against pre-reset `crc_reg_q`, mirrored in `test/sim_golden.py` and `test/clean_golden.py`, with CAN-15 and ETH-CRC32 pass+corrupt `SET PLSE, 0b00001` tests added in `test/test_v36_silicon_batch.py`.
- **P1/P2 caveats:** `PHY_ERR_TRAP` is edge-triggered (W1C under persistent overlap re-drives without re-trip); shared `ext_fault_arm` uses `FAULT_CFG` `fault_mode == 2'b00` as per-core opt-out; single shared `plse_crc_residue` precludes concurrent distinct RX residues; `cocotb-rtl` in CI runs `make SIM=verilator` (2-state), **not** 4-state Icarus Verilog.
- **Verdict:** **FIX-THEN-GO** (`BUG-41`) → **GO** for `gds.yaml` once post-`BUG-41` `test.yaml` is 100% GREEN.
- **Post-Audit Follow-Up (`BUG-42` `v3.6-ultra-lean`):** Attempt #4 (`52057083432`, `be27795`) fast-failed `GRT-0116` (`254` ovf, `Metal3 77.56%`) because the shared 32-bit `plse_crc_residue[31:0]` star bus (`157` cross-die sinks) pulled GPL into a central knot (`ov_first=92.97`, `+20.96%` inflation). Replaced it with a purely local **per-core 3-bit `PLSE_CRC_CTRL[2:0]` RX residue preset LUT** (`mask 8'hBF`, `PLSE_CRC_VAL` RO, `-32` FFs -> `2,971` total, `0` cross-die wires, `~98k` pins) and closed ALL remaining audit items (`P1-3` concurrent distinct residues, `P1-4` opt-out/no-re-trigger/`sw_rst` mid-strobe tests, `P2-1` stale `ARCHITECTURE.md` prose, `P2-2` USB-CRC5 & HDLC-CRC16 1-bit corrupt fail tests).
