# U-PLSE v3.6 Workspace Rules (`JaneStreet_ASIC_Competition`)

## Branch & Freeze Policy
- **Protected Refs:** NEVER touch tag `v3.5-t35-green` (`b025bc6`, silicon commit `5f22321`), `main` (unless explicitly authorized for promotion), or **`v3.6-silicon-freeze`** (`aebe218`, merge `ca2ad81`, silicon `7ce2d3f`).
- **Single Surgical Batch:** U-PLSE v3.6 RTL was completed on `s3/uplse-v36` and promoted to `main` on **Jan 2, 2027**.
- **Hard Silicon Freeze (LOCKED Jan 2, 2027):** Tag `v3.6-silicon-freeze` (`aebe218`) exists on `main`. NEVER edit `src/`, SDC (`src/constraint.sdc`, `src/constraint_pnr.sdc`), GDS/PDN configs (`src/config.json`, `src/pdn_cfg.tcl`, `buffer_sram_pins.tcl`, `librelane_plugin_sram_pdn.py`, `odb_stripes.py`, `trim_sram_lef.py`), `info.yaml`, `docs/BLIND_TRIAL.md`, or `.github/workflows/gds.yaml` unless explicitly authorized for a catastrophic-bug override.
- **No Unsolicited GDS Triggers:** Do NOT push to `main` or open a PR to trigger `.github/workflows/gds.yaml` until explicitly directed.
- **Freeze Locked:** Zero edits to `src/`, SDCs, GDS/PDN configs, `info.yaml`, `docs/BLIND_TRIAL.md`, or `.github/workflows/gds.yaml` (`docs/AI_VERIFICATION_LOG.md` §1.1).

## Locked Scope Guardrail (Revised Post-Freeze 5-Track Plan, Jan 2 → Jan 18)
- **Permanently Cut / Killed (NEVER implement before submission):** Phase 1C RTL, PMBus, MIL-STD-1553, ISO CAN-FD (`BRS=0` and `BRS=1` — excluded per `src/pe_plse.sv:785,854` pre-stuffing TX CRC tap audit), `22–25` toy-protocol bloat (`MIDI`, `DMX512`, `NEC IR`, `PS/2`, `LIN`, `S/PDIF`, `DShot600`), `T5.5` Yosys `mcy` mutation box, open-loop "Two-Capture RP2350 HIL", `CUT-1` `tools/proto_infer.py`, `CUT-2` static HTML showcase `docs/showcase/index.html`, further backend signoff/SDF/Hop-B work, `mtl2assert.py` (superseded by `tools/adjudicate.py`), GDB MITM, Wireshark `extcap`, `wavedrom2pasm.py`, `linecode_verify` v2, Pyodide/WASM browser playground, KiCad Pmod PCB.
- **Active High-ROI Post-Freeze Tracks (Zero Silicon Cost on Frozen `7ce2d3f` / `aebe218`):**
  - **Track 0 — Repo Hygiene & Truth Sync (`Jan 2`):** Align `README.md`, `docs/info.md`, `docs/ARCHITECTURE.md`, `docs/MILESTONE_V36_GREEN.md`, `docs/BLIND_TRIAL_ADDENDUM.md`, `pico/`, `AGENTS.md`, and `docs/IMPLEMENTATION_PLAN.md` on `post-freeze/repo-hygiene`.
  - **Track 1 — Core Bidirectional TX+RX + Concurrent Dual-Core + Stock OpenOCD (`Jan 3–5`, capped `~14–16` programs):** Fix `usb_ls_rx.pasm` (real `pe_plse` RX NRZI LUT + destuffer + `CRC-16` + `PAT_MATCH` SE0), add `hdlc_tx_rx.pasm`, deepen UART w/ CDR, SPI Modes 0–3, I2C `100/400 kHz` Ctrl+Target + SMBus PEC, Classical CAN 2.0B `1 Mbps` arb, 10BASE-T Ethernet (`1,526 B` Verilator+`scapy` / `72 B` 4-state GL), MIPI I3C SDR Controller (`12.0 MHz` PP Write / `4.0–5.0 MHz` asymmetric-`tLOW` Read), 1-Wire, concurrent dual-core heterogeneous test, and unmodified stock **OpenOCD** (`remote_bitbang` JTAG `IDCODE` + SWD `DPIDR`).
  - **Track 2 — Spec Compiler + `200–500` Invented-Protocol Z3 Proof + Blind & Fresh-Agent Trials (`Jan 6–9`):** `tools/adjudicate.py`, `assembler/pasm.py --verify-timing` (`~93.3 ns` / `~65.3 ns` physics gate), `docs/PROGRAMMING_GUIDE.md`, `docs/TUTORIAL.md`, `200–500` invented-protocol Z3 compilation & differential sim proof, `5/5` post-freeze `drand` draws (per `docs/BLIND_TRIAL.md` + `docs/BLIND_TRIAL_ADDENDUM.md`), and `4–5` protocol Fresh-Agent Zero-RTL Usability Trial.
  - **Track 3 — "Emulator That Judges the Other End" (`Jan 9–10`):** `EQUIV_MITER` (`16.67 ns` trap + `33.33 ns` dedicated-core `STATUS_IRQ` reflex) + ISO 16845 Classical CAN 2.0B `DEADLINE_REQ_ACK` + `10BASE-T` `PHY_ERR_TRAP` on frozen 4-state GL → PulseView `.sr` (`tools/bench/uplse_sigrok.py`) + `make judge` (`< 5 min`).
  - **Track 4 — Real Hardware Proof (`Jan 11–13`, or `Jan 6–8` if FPGA acquired by `Jan 6`):** If a `>= 20k-LUT` FPGA is acquired by Jan 6, pull FPGA bring-up forward to Jan 6–8 (while the Jan 10 P0 respin valve is open); otherwise run RP2350 Native-PIO Head-to-Head + Time-Dilated Physical Sensor Bridge (Jan 11–13) + `pico/self_char.py` + `docs/PMOD_HARDWARE.md`.
  - **Track 5 — Protected 3-Day Readability Rewrite & Release (`Jan 14–17`, Jan 18 buffer):** Ground-up `README.md`, 10-section `docs/WRITEUP.md`, narrated `3.5-min` video (`90 s` executive opener); verify Apache-2.0 metadata/topics (repo is already public), GitHub Pages `tt-gds-action/viewer`, clean-clone `make judge`, final docs-only `gds.yaml` SHA-256 match, and submit `>= 24 h` early.

## Physical Invariants
- **Floorplan S2-wide (untouched):**
  - `u_sram_imem0`: `[228.16, 3.78]`, orientation `FS`
  - `u_sram_imem1`: `[1262.24, 3.78]`, orientation `FS`
  - `u_sram_trace`: `[1262.24, 514.08]`, orientation `N`
- **PDN Stripe Alignment (untouched):** `PDN_VPITCH=44.96`, `PDN_VWIDTH=2.1`, `PDN_VSPACING=3.52`, `PDN_VOFFSET=6.15`, `PDN_MULTILAYER=false`, `SramClassic`, `Project.ExtendPowerStripes`, `Project.BufferSramBoundary`, `trim_sram_lef.py`, `odb_stripes.py`.
- **3x Foundry SRAM Macro Ties (`RM_IHPSG13_1P_512x32_c2_bm_bist`):** Keep all 3 macro instances and ties intact: `A_DLY=1'b1`, all `A_BIST_*=0`, `.A_MEN` strictly gated by `ena`.
- **Sign-Off Targets (`tools/check_gds_signoff.py`, `precheck`, `gl_test`):**
  - Clock: `60.0 MHz` (`16.667 ns`)
  - `nom_slow_1p08V_125C` setup `>= +0.5 ns` (target `+0.8–1.2 ns`)
  - `nom_fast_1p32V_m40C` hold `>= +0.15 ns`
  - `Metal3` GRT `0` overflow, `<= 72%` utilization
  - Routed pins `<= 98k`
  - `0` DRC / LVS / max-slew / max-cap / antenna / illegal overlap

## Honesty & Documentation Rules
- **Host SPI Rating:** Rate Host SPI `<= 4.0 MHz` recommended (`5.0 MHz` max).
- **Adjudication & Turnaround Latency:** Label `pe_assert` (`16'h3333`) hardware actions (`freeze_la`, `STATUS_IRQ`, `PROTO_OUT` trigger) as **single-cycle internal (`16.67 ns`)**, dedicated-core `STATUS_IRQ` firmware reflex (`DIV_INT=1`, `WAIT 1 GPIO 9`, `deglitch_en=0`) as **`33.33 ns`** (`2` cycles; higher when time-shared; HW reflex wires cut in `BUG-43`), and external synchronous pad-to-pad reactive turnaround as **`~93.3 ns` (`~5.6` cycles @ `60 MHz`)** (caps external SPI slave `<= 5.6 MHz`; MIPI I3C SDR Read `~65.3 ns` `T-bit` budget caps Read at `4.0–5.0 MHz`).
- **MIPI I3C Scope:** Scope MIPI I3C strictly to **Controller mode** (`12.0 MHz` PP Write / `4.0–5.0 MHz` asymmetric-`tLOW` Read respecting `~65.3 ns` `T-bit` turnaround).
- **Oracle Decoder Attribution:** Use unmodified `sigrok-cli` for Classical CAN 2.0B and all supported decoders, `scapy`/`zlib.crc32` for 10BASE-T Ethernet, and independent Python decoders where upstream `sigrok-cli` lacks support (e.g., MIPI I3C, DShot, HDLC). Never claim upstream `sigrok-cli` decoded unsupported protocols.
- **Engineering Tone Rule:** Never use sales or marketing hyperbole (no cost-replacement claims, no ranking/superlative slogans); state dry, falsifiable engineering metrics and explicit physical limits.
- **Pre-Silicon Labeling:** Label all pre-silicon numbers as **simulated**.
- **No Local Paths:** Never write local workstation home paths or file-scheme URIs anywhere in the repository.

## Defect Logging & Stop Gates
- Log every RTL/PD/verification defect caught (starting with `BUG-30+`) in `docs/AI_VERIFICATION_LOG.md` and `docs/JOURNAL.md`.
- Always end work with runnable test results and **STOP** at each Gate so an external Claude Opus Thinking audit can run.

## Build & Test Command Cheatsheet
- Golden + assembler + line-code Z3/BFS:
  `python3 test/test_golden.py && python3 tools/linecode_verify.py --check-all && python3 test/test_linecode_verify.py`
- Strict Verilator lint (`-Wall` + `-DFORMAL --assert`): see `.github/workflows/test.yaml` (`golden-and-verilator` job).
- SRAM + top integration (Verilator):
  `python3 test/test_t22b_fetch_core.py && python3 test/test_t23_top_v31.py`
- Native Verilator differential suite:
  `python3 test/verilator_harness.py --module test_core test_plse test_uart test_spi test_i2c test_usb test_protocols test_t31_fsm_lut test_t33_cdr_destuff_crc32 test_t34a_generic_faults test_t34b_wire_mem test_t34c_assert test_t34d_prng test_v36_silicon_batch`
- Clean-room differential suite (Phase 2 `T4.1`+, isolated):
  `python3 test/test_t25_clean_room.py`
- Cocotb RTL / GLS (`test/Makefile`): `cd test && make clean && make SIM=verilator` (or `GATES=yes`).
- GDS sign-off gate: `python3 tools/check_gds_signoff.py runs/wokwi/final/metrics.json`.
