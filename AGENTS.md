# U-PLSE v3.6 Workspace Rules (`JaneStreet_ASIC_Competition`)

## Branch & Freeze Policy
- **Protected Refs:** NEVER touch tag `v3.5-t35-green` (`b025bc6`, silicon commit `5f22321`). Do NOT touch `main` until explicitly authorized during Step 1 promotion (target: **Jan 3, 2027**, after `T4.3` CI + `T5.2` `eqy` LEC + `T5.3` Random-Init 4-State GLS pass).
- **Single Surgical Batch:** All U-PLSE v3.6 RTL work happens on branch `s3/uplse-v36` in **ONE** surgical batch (at most **one** fix-up GDS run; hard rollback to `v3.5-t35-green` if the Phase 1 GDS exit gate fails after the 2nd attempt).
- **Hard Silicon Freeze:** Target early freeze on **Jan 3, 2027** (hard cap **Jan 10, 2027, 23:59 AoE**). After tag `v3.6-silicon-freeze` exists on `main`, NEVER edit `src/`, SDC (`src/constraint.sdc`, `src/constraint_pnr.sdc`), or GDS/PDN configs (`src/config.json`, `src/pdn_cfg.tcl`, `buffer_sram_pins.tcl`, `librelane_plugin_sram_pdn.py`, `odb_stripes.py`, `trim_sram_lef.py`) unless explicitly authorized for a catastrophic-bug override.
- **No Unsolicited GDS Triggers:** Do NOT push to trigger `.github/workflows/gds.yaml` until explicitly directed.
- **Freeze Candidate Banked (Dec 30):** `v3.6-freeze-candidate` is tagged on silicon commit `7ce2d3f` (Run `52513514220`). Phase 1C RTL is permanently cut; make ZERO edits to `src/`, SDCs, or GDS/PDN configs unless Jan 2–3 `eqy` LEC / Random-Init GLS uncovers a pre-Jan-7 P0 respin blocker per `docs/AI_VERIFICATION_LOG.md` §1.1.

## Locked Scope Guardrail (Updated Jan 1 → Jan 18)
- **Permanently Cut / Post-Submission (NEVER implement before submission):** Phase 1C RTL, PMBus, MIL-STD-1553, ISO CAN-FD (`BRS=0` and `BRS=1` — dropped cleanly per `src/pe_plse.sv:785,854` pre-stuffing TX CRC tap audit), `mtl2assert.py` (superseded by `tools/adjudicate.py`), GDB MITM, Wireshark `extcap`, `wavedrom2pasm.py`, `linecode_verify` v2, Pyodide/WASM browser playground, KiCad Pmod PCB.
- **Core Must-Do Scope (Zero Silicon Cost on Frozen `7ce2d3f`):**
  - **Step 1 — Pre-Freeze Proofs & `main` Promotion (`Jan 2–3`):** `T5.2` Two-Hop `eqy` / Yosys `equiv_*` LEC (1-day box), `T5.3` Random-Init / All-0 / All-1 4-State GLS + 4-hr SDF GLS timebox, 20-protocol `docs/BLIND_TRIAL.md` pool, `info.yaml` metadata, `s3/uplse-v36` → `main` merge, and `v3.6-silicon-freeze` tag.
  - **Step 2 — Protocol Breadth & Host Interop (`Jan 4–5`, hard cap `22–25` `.pasm` programs):** Core 8 families (UART, SPI Modes 0–3/QSPI, I2C `100/400 kHz` Ctrl+Target + SMBus PEC, Classical CAN 2.0B `1 Mbps` arb, USB-LS TX/RX, 10BASE-T Ethernet `1,526 B` MTU Verilator+`scapy` / `72 B` 4-state GL, MIPI I3C SDR Controller `12.0 MHz` PP Write / `4.0–5.0 MHz` Read, 1-Wire) + unmodified stock **OpenOCD** (`remote_bitbang` JTAG `IDCODE` + SWD `DPIDR`) + `10–13` `sigrok-cli`/native-CRC protocols (`I2S`, `S/PDIF` @ `49.152 MHz`, `PS/2`, `MIDI`, `DMX512`, `WS2812B`, `NEC IR`, `MDIO`, `LIN`, `DShot600` `CRC-4`, `HDLC` `CRC-16`) + concurrent dual-core heterogeneous test.
  - **Step 3 — Adjudicator Toolchain & 3 Core Flagships (`Jan 6–8`):** `tools/adjudicate.py` (declarative YAML protocol + `pe_assert` compiler), `assembler/pasm.py --verify-timing` (`~93.3 ns` / `~65.3 ns` physics gate), `tools/bench/uplse_sigrok.py` (PulseView `.sr` exporter), `make judge` (`< 5 min`), `docs/PROGRAMMING_GUIDE.md`, `docs/TUTORIAL.md`, and 3 Core Flagships on frozen GL (#1 `EQUIV_MITER` + `33.33 ns` `STATUS_IRQ` reflex, #2 ISO 16845 Classical CAN 2.0B, #3 `10BASE-T` + `PHY_ERR_TRAP` & `MIPI I3C`).
  - **Step 4 — Post-Freeze Blind & Mutation Proofs (`Jan 9–10`):** `5/5` cryptographic `drand` draws on frozen GLS + `sigrok-cli` (`git diff v3.6-silicon-freeze -- src/ == empty`), Fresh-Agent Zero-RTL Usability Trial (`4–5` unseen protocols from `PROGRAMMING_GUIDE.md` only), and **1-day `mcy` box (`100–120` targeted mutants, all survivors published)**.
  - **Step 5 — Hardware Bench (`Jan 11–13`):** 48-hr borrowed FPGA + Pico 2 if accessible; otherwise **Two-Capture Physical RP2350 (Pico 2) Carrier HIL** (`120 MHz` `2.18 ms` `256 KiB` clock/reset + `16 MHz` `16.38 ms` `256 KiB` full `6 KB` SPI burst replayed in Verilator + compact `32–64` word `~9k`-cycle boot replayed on 4-state Icarus GL) + live peripheral HIL + `pico/self_char.py` + `docs/PMOD_HARDWARE.md`.
  - **Step 6–7 — Protected 3-Day Write-Up & Video (`Jan 14–16`) + Release (`Jan 17`):** Ground-up `README.md`, 10-section `docs/WRITEUP.md`, narrated `3.5-min` video (`90 s` executive opener), public Apache-2.0 release + Pages `tt-gds-action/viewer` + 24h-early submission.
- **Explicit Stretch Cut-Lines (NEVER cannibalize Core Must-Do or Jan 14–16 docs/video):** `CUT-1` `tools/proto_infer.py` (Jan 8 only if Step 3 completes by Jan 7 PM); `CUT-2` static HTML showcase `docs/showcase/index.html` (Jan 16 PM only if `README.md`, `WRITEUP.md`, and video are 100% locked); `STRETCH-FPGA` (48-hr borrowed FPGA board).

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
- **Reflex Latency:** Label reflex latency as `"single-cycle internal / ~4-cycle (~70-90 ns) deterministic pad-to-pad"`.
- **MIPI I3C Scope:** Scope MIPI I3C strictly to **Controller mode** (`12.0 MHz` PP Write / `4.0–5.0 MHz` asymmetric-`tLOW` Read respecting `~65.3 ns` `T-bit` turnaround).
- **Oracle Decoder Attribution:** Use unmodified `sigrok-cli` for Classical CAN 2.0B and all supported decoders, `scapy`/`zlib.crc32` for 10BASE-T Ethernet, and independent Python decoders where upstream `sigrok-cli` lacks support (e.g., MIPI I3C, DShot, HDLC). Never claim upstream `sigrok-cli` decoded unsupported protocols.
- **Engineering Tone Rule:** Never use sales or marketing hyperbole (no cost-replacement claims, no ranking/superlative slogans); state dry, falsifiable engineering metrics and explicit physical limits.
- **Pre-Silicon Labeling:** Label all pre-silicon numbers as **simulated**.
- **No Local Paths:** Never write local `file:///Users/...` paths anywhere in the repository.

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
