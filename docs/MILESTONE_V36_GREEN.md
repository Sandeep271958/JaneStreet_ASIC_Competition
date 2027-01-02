# Milestone Release Report — `v3.6-t36b-green` (U-PLSE v3.6 Phase 1B Sign-Off)

> [!IMPORTANT]
> **All pre-silicon synthesis, placement, routing, multi-corner STA, IR-drop, DRC/LVS, formal, and simulation numbers in this report are simulated** (Verilator + behavioral IHP `RM_IHPSG13_1P_512x32_c2_bm_bist` models; LibreLane 3.1 / OpenROAD `ihp-sg13cmos5l`). **Nominal-RC only:** OpenRCX generates `nom_slow_1p08V_125C`, `nom_typ_1p20V_25C`, and `nom_fast_1p32V_m40C`; separate `min`/`max` RC corners are not produced by this PDK flow.

---

## 1. Release Metadata

| Field | Value |
| :--- | :--- |
| **Milestone Tag** | **`v3.6-t36b-green`** (annotated milestone tag on `s3/uplse-v36`) |
| **Date** | `2026-12-29` |
| **Branch** | `s3/uplse-v36` |
| **Silicon Commit (`gds` / `test` / `docs`)** | `7ce2d3f` (`7ce2d3f0c13fd12817d7a5764e5e5abceee24b1c`) |
| **Protected `main` Baseline** | `a595388` (tag `v3.5-t35-green` → `b025bc6`, silicon `5f22321` — untouched) |
| **Top Module / Technology / Die** | `tt_um_sandeep271958_uplse` / `ihp-sg13cmos5l` / Tiny Tapeout **8×4 tiles** (`1724.16 × 710.64 µm`) |
| **`gds.yaml` Run (Attempt #17)** | [`52513514220`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/52513514220) — **100% PASS** (`2h58m51s`: `gds`, `check_gds_signoff.py`, `precheck`, `49/49` `gl_test`) |
| **`test.yaml` Run** | [`52512646167`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/52512646167) — **100% PASS** (`golden-and-verilator`, `cocotb-rtl`, `formal-symbiyosys`) |
| **`docs.yaml` Run** | [`52512646158`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/52512646158) — **PASS** |
| **CI Artifacts (`52513514220`)** | `tt_submission` (`18151142003`), `GDS_logs` (`18151486398`), `gds_render` (`18151623183`), `precheck_reports` (`18153506661`), `gatelevel_test_results` (`18154163209`) |
| **Gate Status** | **STOPPED at Gate 2** awaiting external Claude Opus Thinking audit ([`docs/gate_packets/gate_2.md`](gate_packets/gate_2.md)) |
| **Upcoming Hard Silicon Freeze (`v3.6-silicon-freeze`)** | **LOCKED Jan 2, 2027** — promoted to `main` as `aebe218` (merge `ca2ad81`, `gds` [`53181206758`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/53181206758), `test` [`53181206651`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/53181206651), `docs` [`53181206720`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/53181206720); `final/gds` SHA-256 `c120c1d16843d6b0afceabb9eb6cc72a1b50130dc67fe4b5d8bffc2b416ea164`, `final/nl` SHA-256 `de4668c89c014d935cd14a8aac63cf6a253d93e595dcf3a69339fd8ffbbf801d` — bit-identical to Attempt #17 `7ce2d3f`) |
| **Competition Submission Deadline** | **January 18, 2027 (23:59 AoE)** |

---

## 2. Silicon Milestone Evolution (All 5 Green Tapeout Checkpoints, Simulated, Nominal-RC)

| Metric (Simulated) | `S1 v2.0` (`c920d92`, `48544934574`) | `S2 v3.1-t26-green` (`1192892`, `49263969836`) | `S3 T3.4a-GDS` (`930afaf`, `50148582413`) | `S3 v3.5-t35-green` (`5f22321`, `51819115355`) | **`P1 v3.6-t36b-green` (`7ce2d3f`, `52513514220`)** |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Foundry `512×32` SRAM Macros** | `0` (`32×18` DFF) | `3×` (3-bottom FS) | `3×` (3-bottom FS) | `3×` (Floorplan S2-wide) | **`3×` (Floorplan S2-wide)** |
| **`nom_slow` Setup WS (`Fmax`)** | `+1.310 ns` (`65.12 MHz`) | `+1.606 ns` (`66.40 MHz`) | `+0.9761 ns` (`64.03 MHz`) | `+0.232 ns` (`60.85 MHz`) | **`+1.3422 ns` (`65.25 MHz` core r2r)** |
| **`nom_typ` Setup WS (`Fmax`)** | `+5.889 ns` (`103.85 MHz`) | `+6.169 ns` (`95.25 MHz`) | `+5.576 ns` (`101.20 MHz`) | `+5.515 ns` (`97.63 MHz`) | **`+6.9099 ns` (`103.25 MHz` r2r)** |
| **`nom_fast` Setup WS (`Fmax`)** | `+8.470 ns` (`156.88 MHz`) | `+8.650 ns` (`124.73 MHz`) | `+8.230 ns` (`152.47 MHz`) | `+8.135 ns` (`147.89 MHz`) | **`+9.2095 ns` (`154.85 MHz` r2r)** |
| **`nom_fast` Hold WS (`0` viols all)** | `+0.105 ns` | `+0.2015 ns` | `+0.1577 ns` | `+0.158 ns` | **`+0.2116 ns` (`0` viols all 3)** |
| **Yosys Cells / FFs** | — | — | `26,906` / `2,528` | `26,543` / `2,962` | **`25,174` / `2,964`** |
| **GPL Routed Pins (`<= 98k` tgt)** | — | — | `93,669` | `98,672` | **`93,578`** (`-5,094` vs `v3.5`) |
| **GRT `Metal3` % / Overflow** | `57.09%` / `0` | — / `0` | `72.59%` / `0` | `71.17%` post / `0` | **`68.57%` (`0/0/0` ovf in `13 s`)** |
| **Final Stdcells (Total / Stdcell Util)** | `27,513` (`30.98%`) | `30,659` (`52.43%` / `40.69%`) | `34,430` (`56.24%` / `45.44%`) | `35,902` (`60.03%` / `50.16%`) | **`34,569` (`59.81%` / `49.89%`)** |
| **Final DRT Wirelength** | `1,989,476 µm` | `1,895,784 µm` | `2,146,463 µm` | `2,438,200 µm` | **`2,275,981 µm`** (`-162.2k µm`) |
| **PDN (`PSM-0040`) Worst IR Drop** | `0.382 mV` | `0.551 mV` | `0.604 mV` | `1.28 mV` VPWR / `0.529 mV` VGND | **`0.508 mV` VPWR / `0.399 mV` VGND** |
| **DRC / LVS / Ant / Slew / Cap / Overlap** | `0` all | `0` all | `0` all | `0` all (`2` soft fo) | **`0` all (`2` soft fo `<= 15`)** |
| **Precheck / Structural `gl_test`** | `10/10` / `20/20` | `10/10` / `22/22` | PASS / `36/36` | PASS / `45/45` | **PASS (`8m47s`) / `49/49` (`38.71 ms`)** |

---

## 3. Delivered Architecture & Candid `v3.6-min` Scope

- **Dual-Core 60 MHz SRAM-Backed Micro-Engine (`src/pe_fetch.sv`, `src/pe_core.sv`):**
  - Dual `RM_IHPSG13_1P_512x32_c2_bm_bist` instruction stores driven by a formally proved **4-state 2-cycle registered Fetch FSM + 2-word Skid FIFO** (`60 MIPS` sequential/wrap, `0` branch bubbles for `DIV_INT >= 3`), plus lean write-enable `ena`-free `module pe_core_exec` (`SYNTH_KEEP_HIERARCHY_MODULES: ["pe_core_exec"]`).
  - **ISA v3.1 (`[23:0]` + `[31:24]` tags):** 13 opcodes, concurrent 3-bit Dynamic OE Side-Set, 5-bit cycle delay (`0..31`), 16.8 fractional divider, dual 4-word FWFT FIFOs, `PUSH (chain=1)` core-to-core bridging, hardware `@BRKPT` + `dbg_step`, and **`S2` SRAM parity fail-safe** (stalls *before* side-set/opcode execution, suppresses all pin/OE/RF/FIFO writes, un-bypassable by `dbg_step`, asserts `STATUS_IRQ`).
- **U-PLSE v3.6 PHY (`src/pe_plse.sv`, `src/pe_shifter.sv`):**
  - Programmable 4-state TX (`8×6b`) & RX (`16×5b`) Mealy FSM LUTs (`PLSE_FSM_PORT`) + `C0/C1_PLSE_BIT_CLKS` + Z3 formal compiler ([`tools/linecode_verify.py`](../tools/linecode_verify.py)).
  - Signed-trim edge-resync RX CDR (`>= ±3.0%` skew verified), `N=1..7` TX bit-stuffer + HW RX destuffer (`stuff_err`), generic `PLSE_PAT_MATCH`, deterministic fault triggers (`FAULT_CFG`/`INJ_CTRL`/`@FAULT`), and **`S1` + `(c')` host-aligned universal 1–32b CRC** with per-core 3-bit `PLSE_CRC_CTRL[2:0]` RX expected residue LUT (`0x0`, `0x6`, `0xB001`, `0xF0B8`, `0xDEBB20E3`), TX `crc_xorout_inv`, sticky RX frame-end `crc_mismatch_q` on `SYS_STATUS[15]`, and **`BUG-41`** same-cycle reset priority fix.
- **Tri-Modal 2 KB Wire Memory, Assertion Monitor & PRNG (`src/pe_trace.sv`, `src/pe_assert.sv`, `src/pe_prng.sv`):**
  - 3rd `512×32` IHP SRAM driven through FF-registered boundaries (`CAPTURE` 16-pin 60 MHz RLE LA + `hw_clear_go`, `REPLAY` zero-bubble playback + PRNG fuzzing, `STREAM_TX`/`STREAM_RX` 2 KB bursts).
  - 2-rule × 5-type temporal assertion & `EQUIV_MITER` monitor observing **`S3` unified `assert_bus = trace_bus`** (`{uo_out[7:2], ui_in_sync1_q[5:4], uio_in_sync1_q[7:0]}` — exposes `PROTO_IN[1:0]` and removes `HOST_MISO`/`STATUS_IRQ` self-observation).
  - 32-bit Galois LFSR PRNG (`0x3D` `PRNG_SEED`, `MOV PRNG_LO`).
- **Crossbar, CDC & Host SPI (`src/pe_crossbar.sv`, `src/pe_host_spi.sv`):**
  - Generic `XBAR_OD_MASK[7:0]`, `LOOPBACK_01`/`10`, `rst_sync_n`, 2-FF input syncs, strict `ena == 0` isolation incl. `.A_MEN(sram_men_q & ena)`, **`(* keep *)` Host SPI 2-FF CDC syncs** (**`<= 4.0 MHz` recommended / `5.0 MHz` max**, `f_clk / 12`), and **`F4` runtime `WRAP_*` write interlock** while `core*_en == 1`.
- **Honest `v3.6-min` Scope Statement (Per `BUG-43` / Prior Gate 2 Opus Audit):**
  - **Retained:** `(* keep *)` Host SPI sync isolation, `S1`/`(c')` universal host-aligned CRC + 3-bit residue preset LUT + `crc_xorout_inv` + `BUG-41`, `S2` SRAM parity fail-safe + `STATUS_IRQ`, `S3` unified `assert_bus = trace_bus`, `F4` runtime `WRAP_*` interlock, and bit-exact `BUG-44..52` RTL closures.
  - **Explicitly Dropped (`BUG-43`):** `(b)` `ASSERT_CTRL` closed-loop reflex hooks (`halt_cores_on_hit`, `arm_fault_on_hit`, `hiz_on_hit`, `chain_r0_to_r1` — `ASSERT_CTRL` mask remains `16'h3333`; `freeze_la`, `irq_on_hit`, `ext_trig` pulse remain intact) and `(d')` crossbar drive-fight/mask-overlap (`c0/c1_err_byte[7] = 1'b0`).
  - **Protocol Scope Reminders:** MIPI I3C is scoped strictly to **Controller mode** (`12.0 MHz` PP Write / `4.0–5.0 MHz` asymmetric-`tLOW` Read respecting `~65.3 ns` `T-bit` turnaround). Classical CAN 2.0B (`1 Mbps`, `CRC-15`) is hardware-native and decoded via unmodified `sigrok-cli -P can`; ISO CAN-FD is excluded (`src/pe_plse.sv:785,854` taps TX CRC pre-stuffing). Use independent clean-room Python decoders where upstream `sigrok-cli` lacks support (e.g., MIPI I3C, HDLC).

---

## 4. Five Key Physical-Closure Breakthroughs (`BUG-43` .. `BUG-54`)

1. **Star-Wire Removal & Bit-Exact RTL Compaction (`BUG-43`, `BUG-44`):** Dropping 27 cross-module reflex/overlap wires cut `GRT-0116` overflows from `110 → 3`; 6 bit-exact compactions across `pe_fifo`, `pe_core`, `pe_plse`, `pe_trace`, `pe_assert`, and `pe_host_spi` cleared `Metal3` (`70.19%`, `0/0/0` ovf).
2. **Eliminating OpenROAD `rebuffer` Daisy-Chains (`BUG-48`):** Adding `"PL_RESIZER_SETUP_BUFFERING": false` and `"GRT_RESIZER_SETUP_BUFFERING": false` eliminated 325 pathological `BufferMove` buffers (up to 44-deep `buf_1` chains) while keeping `RepairDesign` and in-place sizing active.
3. **Structural `ena`-Free `pe_core_exec` Boundary (`BUG-50`, `BUG-51`):** Extracting a lean write-enable `module pe_core_exec` with `"SYNTH_KEEP_HIERARCHY_MODULES": ["pe_core_exec"]` blocked Yosys/ABC from folding `ena` into `comb_execute`, cutting Yosys to `25,080` cells and GPL pins to `92,909` (`0/0/0` GRT ovf in `12 s`).
4. **Critical-Path Severing (`BUG-52`):** Driving pins/PC from adder-free `fast_pin_data[14:0]`, replacing serial `eff_in_c`/`comp_c` in `pe_core.sv`/`pe_shifter.sv`, Shannon-factoring late `marker_any` in `pe_trace.sv`, and restoring `11.0 ns` in `src/constraint_pnr.sdc` boosted `nom_slow` setup from `-1.3537 ns` to **`+1.3422 ns` (`65.25 MHz`, `0` viols)** with first `ena` path at rank `#294` (`+3.0329 ns`).
5. **Post-Resizer GRT Antenna Layer Jumpers (`BUG-54`):** `.def` forensics proved post-DRT `Metal3`-bridged diodes could not discharge `c1_stalled` / `hold8360/A`'s `125.16 µm` continuous `Metal2` trunk during `Metal2` etching. Adding `"+OpenROAD.ResizerTimingPostGRT": "OpenROAD.RepairAntennasPostGRT"` cleared **`80 → 0`** post-resizer violations (`33` `GRT-0302` jumpers on `30` nets + `65` diodes + `1` final jumper) **before** `DetailedRouting`.

---

## 5. Verification & Quality Posture (`7ce2d3f`, Simulated)

- **Lint & Assembler:** `0` Verilator `-Wall` / `-DFORMAL --assert` warnings (incl. bare `pe_core`); `test_golden.py` **`13/13` OK**; `pasm.py --check-bubbles --div-int 3` **`12/12` `.pasm`** (`0` bubbles); `tools/linecode_verify.py --check-all` **`9/9` binary presets `PROVED`** (+`MLT-3` `TX_ONLY`).
- **Native Verilator + Real Behavioral SRAMs:** `test_t22b_fetch_core.py` **`4/4`**, `test_t23_top_v31.py` **`8/8`**, `verilator_harness.py` **`49/49` PASS** (`225,042` random differential cycles, `0` mismatches).
- **Isolated Clean-Room Reference (`test/clean_golden.py`):** `test_t25_clean_room.py` **`6/6` PASS** (`106,100` active cycles / `1,132,180` total clock edges, `0` mismatches).
- **CI `test.yaml` (`52512646167`) & `docs.yaml` (`52512646158`):** `golden-and-verilator`, `cocotb-rtl` (`make SIM=verilator`, 2-state, `49/49`), `formal-symbiyosys` (`15/15` `pe_formal.sby` + `2/2` `pe_fetch.sby` + `9/9` `z3`), and `docs` **ALL PASS**.
- **CI `gds.yaml` (`52513514220`):** `Build GDS` **PASS**, `tools/check_gds_signoff.py` **PASS**, `precheck` **PASS**, `gl_test` **`49/49` PASS** (`38.71 ms` structural netlist + `3×` behavioral SRAMs).
- **Bug & Spec Tracking + Hygiene:** Full empirical ledger `BUG-01..BUG-54` + `SPEC-01..SPEC-31` in [`docs/AI_VERIFICATION_LOG.md`](AI_VERIFICATION_LOG.md); `F11` local path leaks scrubbed in [`pico/pin_mapping.md`](../pico/pin_mapping.md) (`0` local URI leaks across docs); protected refs `main` (`a595388`) and `v3.5-t35-green` (`9a85fe5`) untouched.

---

## 6. Post-Freeze Status & Active Roadmap

| Phase | Tasks | Status | Core Deliverable |
| :--- | :---: | :---: | :--- |
| **Phase 2** | `T4.1`–`T4.3` | **DONE (Jan 1, 2027)** | `1,020,134`-cycle clean-room overhaul (`0` RTL bugs), `20/20` SymbiYosys formal + `9/9` negative controls + `9/9` Z3, `15/15` unmodified `sigrok-cli` / `sigrok-dumps` / `scapy`+`zlib.crc32` oracles |
| **Freeze** | `T5.2`, `T5.3`, **`v3.6-silicon-freeze`** | **DONE (Jan 2, 2027)** | Two-Hop `eqy` LEC (`55/55` Hop A + `11/11` modules Hop B), `7/7` random-init 4-state GLS (`SDF_BLOCKED_BY_ICARUS_VPI` logged candidly), `main` promotion `ca2ad81` & tag `aebe218` |
| **Tracks 1–5** | Post-Freeze Plan | **ACTIVE (Jan 2–17)** | See [`docs/IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md): bidirectional core TX+RX + stock OpenOCD, spec compiler + `200–500` invented-protocol Z3 proof + `5/5` `drand` blind trial + fresh-agent trial, adjudicator flagships + `make judge`, real hardware proof, and protected 3-day docs/video rewrite |
