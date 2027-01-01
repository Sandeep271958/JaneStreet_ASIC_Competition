# Gate 3 Adversarial-Review Handoff Packet — U-PLSE v3.6 Phase 2 Complete & Pre-Freeze Bug Cutoff Check

> **Audience:** External Claude Opus Thinking audit (**STOP Gate 3** — Phase 2 `T4.1` + `T4.2` + `T4.3` **100% GREEN** against frozen silicon candidate `7ce2d3f`, prior to entering Step 1 pre-freeze proofs `T5.2` `eqy` LEC & `T5.3` Random-Init/SDF GLS and merging `s3/uplse-v36` -> `main` for `v3.6-silicon-freeze`).
> **Note:** All pre-silicon simulation, formal, clean-room, and external-oracle results below are **simulated** (Verilator, SymbiYosys `smtbmc bitwuzla`, Z3, and 4-state Icarus Verilog v13.0 on frozen `7ce2d3f` `.nl.v` + behavioral `RM_IHPSG13_1P_512x32_c2_bm_bist` SRAM models). Upstream `sigrok-cli` is used strictly for supported decoders (never claimed for CAN-FD or MIPI I3C).

## 1. Gate Metadata
| Field | Value |
| :--- | :--- |
| Gate | **Gate 3 — Phase 2 Complete & Pre-Freeze Bug Cutoff Check** |
| Date | `2027-01-01` |
| Branch | `s3/uplse-v36` |
| Verification Commit (`HEAD` tested by CI) | `e9c78c1` (`e9c78c15497ca6f3382a51b28db6b8a7849fb63`; Gate 3 docs commit adds `[skip ci]`) |
| Frozen Silicon Candidate Tag | `v3.6-freeze-candidate` -> `7ce2d3f` (Attempt #17 `gds.yaml` Run `52513514220`) |
| Protected `main` | `a595388` (untouched) |
| Protected Baseline Tag `v3.5-t35-green` | `b025bc6` (silicon commit `5f22321`, untouched) |
| `test.yaml` Run (`e9c78c1`) | `53107705063` — **100% `success`** (`golden-and-verilator`, `formal-symbiyosys`, `cocotb-rtl`, `external-oracles`; `gate2-*-audit` skipped) |
| `docs.yaml` Run (`e9c78c1`) | `53107705095` — **`success`** (`39s`) |
| `gds.yaml` Status | **Untriggered** (latest run remains `52513514220`, `success`) |
| Target Early Silicon Freeze (`v3.6-silicon-freeze`) | **Jan 3, 2027** on `main` (hard cap **Jan 10, 2027, 23:59 AoE**; NOT tagged yet) |

## 2. Git State & Diff Summary
- **Diff stats:**
  - `git diff --stat main...e9c78c1`: `62 files changed, 11522 insertions(+), 2026 deletions(-)`
  - `git diff --stat 7ce2d3f...e9c78c1`: `35 files changed, 8516 insertions(+), 617 deletions(-)` (**`0` lines changed in `src/` or PD/SDC/GDS configs**)
- **Phase 2 verification commits on `s3/uplse-v36` ahead of `7ce2d3f`:**
  - `51228c0` / `90ff2de` — `T4.2` unbounded `mode prove` formal upgrade (`20/20`) + `9/9` planted-bug negative controls (`test` Run `52722726550`)
  - `2bfea41`, `eec52c0`, `c780072`, `be037c4` — `T4.1` full-PHY isolated clean-room overhaul (`1,020,134` active randomized `test_8` cycles, `27/27` bins, `0` mismatches, `12` `SPEC_AMENDED`, `test` Run `53095941906`)
  - `ba37689`, `521893d`, `78e84f8`, `e9c78c1` — `T4.3` unmodified third-party CI oracles (`sigrok-cli 0.7.2`, real-HW `sigrok-dumps`, `scapy 2.8.0` + `zlib.crc32`, frozen `7ce2d3f` 4-state GL `sigrok-cli`, `test` Run `53107705063`)
- **Pre-existing local working-tree modifications preserved outside this Gate 3 commit:** `AGENTS.md`, `docs/ARCHITECTURE.md` (§9 non-normative roadmap sync, SHA-256 `d69c461e...`; §§1–8 normative spec unchanged vs. `b4da8ab4...`), and `docs/JOURNAL.md`.
- **Gate 3 `[skip ci]` commit files:** `docs/AI_VERIFICATION_LOG.md`, `docs/IMPLEMENTATION_PLAN.md`, and `docs/gate_packets/gate_3.md`.

## 3. Hard Invariant Checklist
| Invariant | Status | Evidence |
| :--- | :---: | :--- |
| `src/`, `src/config.json`, `src/constraint.sdc`, `src/constraint_pnr.sdc`, `src/pdn_cfg.tcl`, `buffer_sram_pins.tcl`, `librelane_plugin_sram_pdn.py`, `odb_stripes.py`, `trim_sram_lef.py` unchanged vs. `7ce2d3f` | **PASS** | `git diff 7ce2d3f -- <paths> \| wc -l` == **`0`** |
| All 3 `RM_IHPSG13_1P_512x32_c2_bm_bist` macro ties intact (`A_DLY=1'b1`, `A_BIST_*=0`, `.A_MEN` gated by `ena`) | **PASS** | Unchanged vs. `7ce2d3f` (zero `src/` diff) |
| Protected refs `main` (`a595388`) & `v3.5-t35-green` (`b025bc6`) untouched | **PASS** | `git rev-parse --short` verified |
| `gds.yaml` not triggered | **PASS** | Latest run remains `52513514220` (`success`) |
| Frozen Attempt #17 flattened GL netlist SHA-256 verified in CI | **PASS** | `test/gate_level_netlist.v: OK` (`de4668c89c014d935cd14a8aac63cf6a253d93e595dcf3a69339fd8ffbbf801d`) |
| `test/clean_golden.py` clean-room isolation preserved | **PASS** | Authored strictly from `docs/ARCHITECTURE.md` (zero reads of `src/` or `sim_golden.py`) |
| Zero local home-directory or local URI scheme path leaks across repo & packet | **PASS** | Automated repo-wide leak check returned `0` matches |

## 4. Complete Phase 2 Verification Matrix (`e9c78c1` Against Frozen `7ce2d3f`, All Simulated)
| Workstream / Job | Evidence / CI ID | Key Result | Status |
| :--- | :--- | :--- | :---: |
| **`T4.1` Full-PHY Clean-Room (`F2`)** | `c780072` / `be037c4` (`test` Run `53095941906`, `docs` `53095941929`) | **`1,020,134`** active randomized `test_8` cycles (`5,912,715` total edges, `+106,100` in `test_3`), `19/19` directed subtests (`7A..7S`), **`27/27`** coverage bins, **`0` mismatches**, **`0` RTL bugs**, `12` `SPEC_AMENDED` (`D1..D12`); default CI `111,310` active cycles in `72.37s` | **PASS** |
| **`T4.2` Unbounded Formal + Negative Controls (`F5`)** | `51228c0` / `90ff2de` (`test` Run `52722726550`, re-verified in `53107705063`) | **`20/20`** formal proofs & cover suites (`9/9` unbounded `mode prove` `k-induction` + `2` bounded BMC + `9/9` cover suites `40/40` witnesses), **`9/9`** planted-bug negative controls caught (`12.50s`), **`9/9`** `z3` line-code presets `PROVED` (+`MLT-3` `TX_ONLY`) | **PASS** |
| **`T4.3` `sigrok-cli 0.7.2` VCD Oracle (RTL)** | `test/test_sigrok.py` (CI `53107705063`, Job `164454471142`) | **`7/7 PASS`** (`UART` `115,200`, `SPI M0/M3`, `I2C ~400 kHz`, Classical `CAN 2.0B 1 Mbps` `CRC15=0x4416` `0` warnings, `USB-LS 1.5 Mbps` `CRC16=0xFFAF` `stuff_bits=4` `EOP`, `1-Wire` `Match ROM 0x55` `0` warnings) | **PASS** |
| **`T4.3` `sigrok-cli 0.7.2` VCD Oracle (Frozen GL)** | `GATES=yes SIM=icarus MODULE=test_sigrok` (Job `164454471142`) | **`2/2 PASS`** (`0` X/Z, `.nl.v` SHA-256 `de4668c8...` OK): `UART_GL_7ce2d3f` (`1 Mbps`, `['4A', '53']`, `157.3 us` sim), `SPI_M0_GL_7ce2d3f` (`MOSI=['A5', '3C'], MISO=['5A', 'C3']`, `184.9 us` sim) | **PASS** |
| **`T4.3` Real-HW `sigrok-dumps` RX Replay** | `test/test_sigrok_dumps.py` (Job `164454471142`, upstream `0ad13477...`) | **`3/3 PASS`** via physical RX pins (`2-FF` sync + `PLSE_FILT=0x01` + UART CDR): Macronix MX25L1605D SPI Flash (`2.5 MHz` dual-core), DS1307 I2C RTC (`1:1 200 kHz`, `20/20 B` W+Sr+R incl. NACK), STM32-H103 UART (`1:1 1 MHz`, `42/42 B`) | **PASS** |
| **`T4.3` `scapy 2.8.0` + `zlib.crc32` 10BASE-T Ethernet** | `test/test_scapy_eth.py` (Job `164454471142`, post-SFD CRC-32 gating) | **`3/3 PASS`**: `72 B` min (`FCS=0x8CBE90BF`, RX residue `0xDEBB20E3`), **`1,526 B` full MTU** (`382` SRAM words, `odd_halfword_last=1`, `FCS=0x7D469221`, RX residue `0xDEBB20E3`), 1-bit corrupt negctrl (`residue=0x51E30FF0`, `crc_mismatch=1`, `SYS_STATUS[15]=1`) | **PASS** |
| **Unified `test.yaml` Run `53107705063` (`e9c78c1`)** | GitHub Actions (`s3/uplse-v36`) | `golden-and-verilator` (`3m35s`), `formal-symbiyosys` (`10m14s`), `cocotb-rtl` (`5m4s`), `external-oracles` (`1m58s`) — **4/4 active jobs `success`** | **PASS** |
| **Unified `docs.yaml` Run `53107705095` (`e9c78c1`)** | GitHub Actions (`s3/uplse-v36`) | **`success`** (`39s`) | **PASS** |

*Note on `T4.3` testbench-only fixes (`ba37689` -> `521893d` -> `78e84f8` -> `e9c78c1`):* `libsigrokdecode 0.5.3` CAN option names (`can_rx`, `nominal_bitrate`), split `usb_signalling` vs `usb_packet` assertions, DS1307 `trigger2=0` mid-frame slice boundaries (`20/20 B` across 2 complete W+Sr+R txns), `test_scapy_eth.py` initial `PULL BLOCK` + post-beacon `EXT_TRIG` alignment, and Cocotb 2.x even `16666 ps` GL clock period. Zero RTL edits required.

## 5. Pre-Freeze Bug Cutoff Assessment
- **Phase 2 RTL Defects Logged (`T4.1` + `T4.2` + `T4.3`):** **`0` P0 / `0` P1 / `0` P2** (`git diff 7ce2d3f -- src/` == `0` lines).
- **Specification Clarifications (`T4.1`):** `12` `SPEC_AMENDED` (`D1..D12`), all reflecting intentional RTL behavior (documented in `docs/ARCHITECTURE.md` normative SHA-256 `b4da8ab4...`; §9 roadmap sync `d69c461e...`).
- **Cumulative Clean-Room Ledger (`T2.5` + `T3.4b` + `T4.1`):** `2` `RTL_BUG_FIXED` (`BUG-07`, `BUG-08` from `T2.5`, both fixed prior to `v3.5`/`v3.6`) / `43` `SPEC_AMENDED` (`SPEC-01..SPEC-43`).
- **Recommendation:** **GO** to Step 1 Pre-Freeze Proofs (`T5.2` Two-Hop `eqy` LEC + `T5.3` Random-Init / All-0 / All-1 4-State GLS + 4-hr SDF timebox) -> `docs/BLIND_TRIAL.md` 20-protocol pool & `info.yaml` -> `s3/uplse-v36` -> `main` merge -> `v3.6-silicon-freeze` tag (target **Jan 3, 2027**, keeping `v3.5-t35-green` untouched).

## 6. Open Adversarial-Review Questions for Claude Opus Thinking
1. **Phase 2 Bug Cutoff Approval:** Across `1.02M+` active clean-room cycles (`27/27` bins), `20/20` unbounded/bounded formal proofs + `9/9` negative controls, and `15/15` unmodified external oracle checks (incl. 3 real-hardware `.sr` captures and frozen `7ce2d3f` 4-state GL), zero RTL bugs emerged. Do you spot any remaining blind spot in `T4.1`–`T4.3` before we close the Phase 2 bug cutoff?
2. **`T5.2` Two-Hop `eqy` Post-PnR LEC Strategy:** Because OpenROAD flattens `pe_core_exec` into `final/nl/tt_um_sandeep271958_uplse.nl.v` (`BUG-50/51`), should Hop A (post-synth -> `final/nl`) and Hop B (gold `src/*` -> post-synth) blackbox the 3 `RM_IHPSG13_1P_512x32` SRAMs and partition by register/module name, with Yosys `equiv_induct` fallback if any partition hits timeout?
3. **`T5.3` Random-Init 4-State GLS & 4-hr SDF Box:** Given `F-03` (host must load IMEM before asserting `c*_en`), which minimal active sequence should run under all-`0`, all-`1`, and 5 random flop-init seeds (e.g., reset -> `test_xscrub_gl` -> load & run UART/SPI + `test_firmware_reflex_gl`)? And do you agree with strictly capping `nom_slow` SDF GLS at 4 hours if IHP `sg13cmos5l_stdcell.v` lacks full `specify` timing blocks?
4. **Pre-Freeze `main` Promotion Readiness:** After `T5.2` + `T5.3` pass (target Jan 2–3), do you approve locking the 20-protocol `docs/BLIND_TRIAL.md` pool, updating `info.yaml`, merging `s3/uplse-v36` -> `main`, and tagging `v3.6-silicon-freeze` on `main` (while leaving `v3.5-t35-green` untouched and keeping Step 2 `22–25` protocols + OpenOCD strictly post-freeze)?
