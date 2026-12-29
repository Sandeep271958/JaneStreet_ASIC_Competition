# U-PLSE v3.6 Workspace Rules (`JaneStreet_ASIC_Competition`)

## Branch & Freeze Policy
- **Protected Refs:** NEVER touch `main` or tag `v3.5-t35-green` (`b025bc6`, silicon commit `5f22321`).
- **Single Surgical Batch:** All U-PLSE v3.6 RTL work happens on branch `s3/uplse-v36` in **ONE** surgical batch (at most **one** fix-up GDS run; hard rollback to `v3.5-t35-green` if the Phase 1 GDS exit gate fails after the 2nd attempt).
- **Hard Silicon Freeze:** **Jan 10, 2027 (23:59 AoE)**. After tag `v3.6-silicon-freeze` exists, NEVER edit `src/`, SDC (`src/constraint.sdc`, `src/constraint_pnr.sdc`), or GDS/PDN configs (`src/config.json`, `src/pdn_cfg.tcl`, `buffer_sram_pins.tcl`, `librelane_plugin_sram_pdn.py`, `odb_stripes.py`, `trim_sram_lef.py`) unless explicitly authorized for a catastrophic-bug override.
- **No Unsolicited GDS Triggers:** Do NOT push to trigger `.github/workflows/gds.yaml` until explicitly directed.
- **Freeze Candidate Banked (Dec 30):** `v3.6-freeze-candidate` is tagged on silicon commit `7ce2d3f` (Run `52513514220`). Phase 1C RTL is permanently cut; make ZERO edits to `src/`, SDCs, or GDS/PDN configs unless explicitly authorized for a pre-Jan-7 P0 respin per `docs/AI_VERIFICATION_LOG.md` §1.1.

## Locked Scope Guardrail (Dec 30 → Jan 18)
- **Permanently Cut / Post-Submission (NEVER implement before submission):** Phase 1C RTL, MDIO, PMBus, LIN, MIL-STD-1553, CAN-FD `BRS=1` (keep CAN-FD `BRS=0` only), `mtl2assert.py`, `proto_infer.py`, GDB MITM, Wireshark `extcap`, `wavedrom2pasm.py`, `linecode_verify` v2, browser playground, KiCad Pmod PCB.
- **Strictly Early-Finish Stretch Only:** JTAG / OpenOCD (`remote_bitbang`) — do not pull ahead of Must-Do gates.
- **Locked 8 Must-Do Oracle-Verified Protocols (`T4.4`) + 4 Mandatory Deliverables:**
  - Protocols: UART, SPI (all 4 modes), I2C (`100/400 kHz` Ctrl+Target), CAN 2.0B (+ CAN-FD `BRS=0`), USB-LS (TX/RX), 10BASE-T Ethernet (`1,526 B` MTU + `scapy`/`zlib`), MIPI I3C SDR Controller (`12.0 MHz` PP Write / `6.0–7.5 MHz` asymmetric-`tLOW` Read), 1-Wire.
  - Mandatory additions: (a) concurrent dual-core test (Core 0 & Core 1 running two different protocols simultaneously, decoded by `sigrok-cli`), (b) "Cut in Silicon (`BUG-43`), Recovered in Firmware" GL demo (`STATUS_IRQ` reflex + `1 Mbps` CAN arbitration), (c) `docs/TUTORIAL.md` ("Write a New Protocol in 30 Minutes"), (d) PulseView `.sr` exporter + `make judge` one-command reproducer (`<10 min` Killer Demo 1 GL → `.sr` → `sigrok-cli`).
- **Locked Phase 4 (`T5.2`–`T5.5`):** Two-Hop `eqy` LEC (Hop A post-synth vs post-PnR + Hop B RTL vs post-synth), 1-day SDF GLS box (`grep -c specify` + `-gspecify`), `drand` blind trial (`3–5` draws on frozen GLS), and 1-day `mcy` mutation box (`100–150+` mutants with published survivors).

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
- **MIPI I3C Scope:** Scope MIPI I3C strictly to **Controller mode** (`12.0 MHz` PP Write / `6.0-7.5 MHz` asymmetric-`tLOW` Read).
- **Oracle Decoder Attribution:** Never claim upstream `sigrok-cli` decoded CAN-FD or MIPI I3C (use independent decoders for those; use `sigrok-cli` for CAN 2.0B and supported decoders).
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
