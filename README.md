# Jane Street Protocol Emulator ASIC Competition

[![Process](https://img.shields.io/badge/Process-IHP%20130nm%20CMOS5L%20(ihp--sg13cmos5l)-blue.svg)](https://github.com/IHP-GmbH/IHP-Open-PDK)
[![Tiny Tapeout](https://img.shields.io/badge/Platform-Tiny%20Tapeout%20(8x4%20Tiles%20Final)-orange.svg)](https://tinytapeout.com)
[![Target Frequency](https://img.shields.io/badge/Target%20Clock-60%20MHz-green.svg)](#)
[![Test & Formal CI](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/workflows/test.yaml/badge.svg)](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/workflows/test.yaml)
[![GDS & GLS CI](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/workflows/gds.yaml/badge.svg)](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/workflows/gds.yaml)
[![Docs CI](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/workflows/docs.yaml/badge.svg)](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/workflows/docs.yaml)
[![License](https://img.shields.io/badge/License-Apache%202.0-lightgrey.svg)](LICENSE)

An open-source, cycle-accurate, general-purpose **Protocol Emulator & Silicon Protocol Adjudicator ASIC** (`tt_um_sandeep271958_uplse`) designed for the [Jane Street ASIC Competition](https://blog.janestreet.com/protocol-emulator-asic-competition/) ([Official FAQ](https://blog.janestreet.com/protocol-emulator-asic-competition/#faq)).

Implemented in **IHP's 130nm CMOS5L (`ihp-sg13cmos5l`)** process on the Tiny Tapeout platform (**8×4 tiles confirmed final** for March 2027, `1724.16 × 710.64 µm` die / `1.208 mm²` core area, targeting **60.0 MHz** matched to the RP2350 carrier `120 MHz / 2`). Built using the official [TinyTapeout/ttihp-verilog-template](https://github.com/TinyTapeout/ttihp-verilog-template) (`main` branch).

> [!IMPORTANT]
> **Silicon Frozen — `v3.6-silicon-freeze` (`aebe218` on `main`, silicon commit `7ce2d3f`, Jan 2, 2027)**
> - **Frozen Hardware:** Dual-core `60.0 MHz` protocol emulator on IHP 130nm CMOS5L (`8×4` tiles, `3 × 512×32` foundry SRAM macros). Zero RTL, SDC, or physical-design edits are permitted after this tag.
> - **Pre-Silicon Sign-Off (Simulated, Nominal-RC):** `65.25 MHz` slow core Fmax (`+1.34 ns` setup, `+0.21 ns` fast hold), `0` DRC/LVS/slew/cap/antenna/overlap violations, Tiny Tapeout precheck PASS, and `49/49` gate-level tests PASS.
> - **Verification Completed on Frozen Netlist (Simulated):** `>1M`-cycle clean-room differential co-simulation (`0` RTL bugs), unbounded SymbiYosys formal proofs + planted-bug negative controls + Z3 line-code proofs, unmodified `sigrok-cli` / real-hardware `sigrok-dumps` / `scapy` external oracles (RTL + frozen 4-state GL), post-PnR formal equivalence (`eqy`), and 7-mode random-init 4-state GLS.
> - **Details & Next Steps:** Full physical-design metrics, CI run IDs, SHA-256 digests, and OpenROAD forensics live in [`docs/MILESTONE_V36_GREEN.md`](docs/MILESTONE_V36_GREEN.md) and [`docs/TIMING_CLOSURE.md`](docs/TIMING_CLOSURE.md). Active post-freeze software and protocol tracks are tracked in [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md).

---

## Key Highlights & Architectural Overview

### 1. Dual 60 MHz SRAM-Backed Micro-Engines (`pe_core.sv`, `pe_fetch.sv`, ISA v3.1 + `PRNG_LO`)
- **Foundry SRAM Instruction Stores (`512 × 32b` per Core):** Dual `RM_IHPSG13_1P_512x32_c2_bm_bist` macros (`16×` deeper than v2.0 `32×18` DFFs, zero-overhead `.wrap_target`/`.wrap`, single `CMD 10` burst loader) driven by a formally proved **4-state 2-cycle registered-boundary Fetch FSM + 2-word Skid FIFO** sustaining full `60 MIPS` sequential execution and `0` protocol-tick branch bubbles for `DIV_INT >= 3`.
- **24-Bit ISA v3.1 + `[31:24]` Hardware Instrumentation Tags:** 13 opcodes (`JMP` 9b, `WAIT` edge/`EXT_TRIG`/`PAT_MATCH`, `IN`, `OUT`, `PUSH`/`PULL` w/ single-writer `chain_out`, `MOV` w/ `ByteSwap`/`CRC_HI`/`TIMESTAMP` + read-only `PRNG_LO`, `SET XBAR_OD_LSB`, `IRQ`, `ALU` 8 ops w/ `SHL1`/`SHR1`/`CMP_EQ`, wrap-safe 16b `TIME`, `CDR_SYNC`, `INJ_CTRL`, `TRACE_TRIG`) plus inline `[31]` odd-parity checking with fail-safe halt, `[26]` `TRACE_MARK`, `[25]` `FAULT_ARM`, `[24]` hardware `BRKPT` + single-step, `[23:21]` 3-bit Dynamic OE Side-Set, and `[20:16]` 5-bit cycle delay (`0..31`).
- **Dedicated 3-Bit Side-Set with Dynamic Output Enable (OE):** Drives `Pin_A`, `Pin_B`, and dynamic `OE` concurrently with every opcode for single-cycle open-drain/half-duplex turnarounds (I2C, 1-Wire, ARM SWD).

### 2. Universal Physical-Layer Shaper Engine (`pe_plse.sv`, `pe_trace.sv`, `pe_assert.sv`, `pe_prng.sv`)
- **4-State Line Coding, Stuffing/Destuffing, RX CDR & Host-Aligned Universal CRC:** Programmable 4-state TX (`8×6b`) & RX (`16×5b`) Mealy FSM LUTs (`PLSE_FSM_PORT`) with 4 physical symbols (`0`, `1`, `Hi-Z`, `SE0/0V`) and explicit `C0/C1_PLSE_BIT_CLKS` (`0x3E`/`0x3F`), orthogonal `N=1..7` TX bit-stuffer (`plse_hold`) + RX bit-destuffer (`stuff_err`), signed-trim edge-resync RX CDR (verified across `±3.0%` skew), symmetric TX + RX host-aligned 1–32b CRC with per-core 3-bit `PLSE_CRC_CTRL[2:0]` RX expected residue LUT (`0x0`, `0x6`, `0xB001`, `0xF0B8`, `0xDEBB20E3`; other non-zero residues checked in firmware), deterministic fault injection (`FAULT_CFG`/`INJ_CTRL`/`@FAULT`), and 2–5 stage consensus deglitch filter.
- **Tri-Modal 2 KB Wire Memory & Temporal Adjudicator / PRNG:** Single-owner `u_sram_trace` (`src/pe_trace.sv`) supports `CAPTURE` (60 MHz 16-pin RLE LA + circular pre/post-trigger + 513-cycle `hw_clear_go`), `REPLAY` (zero-bubble `60 MHz` waveform playback + PRNG fuzzing hook), and `STREAM_TX`/`STREAM_RX` (2 KB burst buffer verified on a full 1,526-byte 10BASE-T MTU frame). `pe_assert` (`ASSERT_CTRL` mask `16'h3333`) adjudicates 2 programmable temporal/`EQUIV` miter rules (× 5 rule types) off unified registered `assert_bus = trace_bus`, providing single-cycle hardware `freeze_la`, `STATUS_IRQ`, and `PROTO_OUT` scope trigger (closed-loop wire response runs via firmware polling internal `STATUS_IRQ`; `33.33 ns` on a dedicated supervisor core at `DIV_INT=1`). `pe_prng` provides a 32-bit Galois LFSR (`0x3D` `PRNG_SEED` / `MOV PRNG_LO`).
- **Generic Crossbar & Real-Silicon CDC:** `XBAR_OD_MASK[7:0]` open-drain control across `uio[7:0]`, generic `PLSE_PAT_MATCH`, internal loopback (`LOOPBACK_01`/`10`), zero-host `PUSH (chain=1)` bridging, mandatory 2-FF input synchronizers (`ui_in[7:3]`, `uio_in[7:0]`), 2-FF reset-release synchronizer (`rst_sync_n`), and `(* keep *)` 2-FF CDC Host SPI (**`<= 4.0 MHz` recommended / `5.0 MHz` max**, `f_clk/12`) with strict `ena == 0` gating including `.A_MEN(sram_men_q & ena)`.

### 3. Verification, Physical Design Sign-Off & AI Disclosure
- **Clean-Room Differential Co-Simulation (Simulated):** Tested against both our same-author golden simulator ([`test/sim_golden.py`](test/sim_golden.py)) and an **isolated clean-room reference model** ([`test/clean_golden.py`](test/clean_golden.py), authored strictly from [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) with zero access to `src/`): **`1,020,134`** active randomized full-PHY cycles (**`5,912,715`** total clock edges, `27/27` coverage bins, **`0` RTL bugs**) + `106,100` ISA cycles (`test/test_t25_clean_room.py` `8/8` suites), alongside `13/13` golden/assembler (`pasm.py --check-bubbles`), `4/4` `test_t22b_fetch_core.py`, `8/8` `test_t23_top_v31.py`, `49/49` Verilator differential, and `49/49` Cocotb RTL & structural GLS tests.
- **Formal Verification, Equivalence & Random-Init GLS (Simulated):** **`20/20`** SymbiYosys proofs & covers (`9/9` unbounded `mode prove` `k-induction`, `2` BMC, `9/9` cover suites) + **`9/9`** automated planted-bug negative controls + **`9/9`** Z3 line-code presets (`tools/linecode_verify.py --check-all --z3`) + **Two-Hop post-PnR formal equivalence** (`55/55` `eqy` Hop A partitions + `11/11` modules Hop B, `0` unproven) + **`7/7` random-init 4-state GLS** (`2,964/2,964` FFs, `0` X/Z; post-route timing closed by 3-corner OpenSTA, noting `SDF_BLOCKED_BY_ICARUS_VPI` in Icarus v13.0).
- **External Third-Party Oracles (Simulated):** **`15/15`** unmodified external oracle checks PASS on frozen silicon `7ce2d3f` — `sigrok-cli` (7 RTL + 2 frozen 4-state GL), real-hardware `sigrok-dumps` RX replays (3/3: Macronix SPI Flash, DS1307 I2C RTC, STM32 UART w/ CDR), and `scapy` + `zlib.crc32` (72 B + 1,526 B full-MTU 10BASE-T Ethernet).
- **Frozen Physical Design Summary (`v3.6-silicon-freeze`, Simulated, Nominal-RC):** Hardened on **Floorplan S2-wide** via custom `SramClassic` LibreLane 3.1 flow (`34,569` stdcells + `3× 512×32` SRAMs, `59.81%` total / `49.89%` stdcell util), closing **`65.25 MHz` core r2r Fmax** slow (`+1.3422 ns` setup, `+0.5397 ns` hold), `103.25 MHz` typ r2r, `154.85 MHz` fast r2r (`+0.2116 ns` hold), `0` DRC/LVS/slew/cap/antenna/overlap, `10/10` Tiny Tapeout precheck PASS, and `49/49` structural `gl_test` PASS. Full milestone progression, PD metrics, CI run IDs, and SHA-256 digests are archived in [`docs/MILESTONE_V36_GREEN.md`](docs/MILESTONE_V36_GREEN.md) and [`docs/TIMING_CLOSURE.md`](docs/TIMING_CLOSURE.md).
- **AI Usage Disclosure & Empirical Bug Ledger:** AI coding and verification assistants were used for RTL exploration, testbench expansion, LibreLane log forensics, and clean-room cross-agent fuzzing; **real RTL/PD/CI defects (`BUG-01..BUG-54`)** and spec amendments caught and fixed prior to freeze are transparently cataloged in [`docs/AI_VERIFICATION_LOG.md`](docs/AI_VERIFICATION_LOG.md).

---

## Protocol Coverage & U-PLSE Configurations

| Protocol | U-PLSE Line Mode | Stuffing ($N$, Polarity) | CRC Engine | Oracle-Verified Today (Simulated) | Architecture-Capable @ 60 MHz |
| :--- | :---: | :---: | :---: | :--- | :--- |
| **UART** | Direct NRZ (LUT) | Disabled ($0$) | None | `115.2 kbaud` TX (`sigrok-cli` RTL), `1.0 Mbps` TX (`sigrok-cli` frozen GL), real-HW `115.2 kbaud` RX (`sigrok-dumps`, `42/42 B` w/ CDR) | Up to `3.75 Mbaud` (fractional divider, `>= ±3.0%` CDR skew) |
| **SPI (Modes 0–3)** | Direct NRZ (LUT) | Disabled ($0$) | None | `5.0 MHz` full-duplex Master Modes 0 & 3 (`sigrok-cli` RTL; Mode 0 frozen GL), real-HW `2.5 MHz` passive dual-core Flash RX (`sigrok-dumps`), internal loopback | `<= 15 Mbps` Master (1-cycle delayed MISO), `<= 7.5 Mbps` std half-bit, `<= 5.6 MHz` ext Slave (`~93.3 ns` turnaround ceiling) |
| **I2C** | Direct NRZ (LUT) | Disabled ($0$) | None | `~400 kHz` open-drain Ctrl (`sigrok-cli` RTL), real-HW `200 kHz` 1:1 DS1307 RTC RX (`sigrok-dumps`, `20/20 B`), internal Ctrl+Target diff | `100k / 400k / 1M` Fast-Mode+ (dynamic OE, clock stretching, `XBAR_OD_MASK`) |
| **Classical CAN 2.0B** | Direct NRZ (LUT) | $N=5$, Identical | HW CRC-15 (`0x4599`) | `1.0 Mbps` Std 11-bit TX (`sigrok-cli -P can` RTL, `N=5` stuff, HW `CRC-15`) | `500k / 1 Mbps` TX+RX arbitration & fault injection *(ISO CAN-FD excluded)* |
| **USB 1.5M Low-Speed** | NRZI (LUT) | $N=6$, Ones-only | HW CRC-5 / CRC-16 | `1.5 Mbps` TX (`sigrok-cli` `usb_signalling`+`usb_packet` RTL, NRZI LUT, `N=6`, HW `CRC-16`, `SE0`) + Verilator loopback diff | `1.5 Mbps` TX+RX (`40 clk/bit`) |
| **10BASE-T Ethernet** | Manchester IEEE (LUT) | Disabled ($0$) | HW CRC-32 | `10.0 Mbps` TX+RX (`72 B` min + `1,526 B` full MTU, `scapy`+`zlib.crc32` RTL, `STREAM_TX/RX`, residue `0xDEBB20E3`) | `10.0 Mbps` TX+RX *(RP2350 `+92 ppm` crystal caveat near `±100 ppm` spec)* |
| **1-Wire** | Direct NRZ (LUT) | Disabled ($0$) | None (HW CRC-8 avail.) | Reset/Presence + Match ROM `0x55` (`sigrok-cli` RTL) | Standard & Overdrive Controller |
| **MIPI I3C SDR (Ctrl)** | Direct NRZ (LUT) | Disabled ($0$) | HW CRC-5 | *Planned (Post-Freeze Track 1, independent Python decoder)* | Controller mode only: `12.0 MHz` PP Write / `4.0–5.0 MHz` asymmetric-`tLOW` Read (`~65.3 ns` `T-bit` budget) |
| **ARM SWD / JTAG** | Direct NRZ (LUT) | Disabled ($0$) | Parity / TAP | SWD host turnaround Verilator diff (`swd_host.pasm`); *stock OpenOCD `remote_bitbang` planned (Post-Freeze Track 1)* | Up to `7.5–15 Mbps` Master (single-cycle OE turnaround) |
| **Custom / Blind** | 4-State TX/RX LUTs | Reconfigurable | Host-aligned 1–32b | `9/9` binary line-code presets Z3-proved (`tools/linecode_verify.py`); *`200–500` invented-protocol Z3 proof & `5/5` `drand` blind trial planned (Track 2)* | Any within bandwidth & turnaround limits |

---

## Repository Structure

```text
.
├── README.md                        # Project overview, frozen status summary & protocol table
├── info.yaml                        # Tiny Tapeout project config (8x4 tiles, frozen metadata)
├── librelane_plugin_sram_pdn.py     # SramClassic flow + ExtendPowerStripes + BufferSramBoundary
├── buffer_sram_pins.tcl             # Post-CTS north/south-face buf_4 SRAM boundary insertion
├── odb_stripes.py                   # Foundry SRAM Metal4 PDN stripe alignment helper
├── trim_sram_lef.py                 # Temporary OpenROAD LEF phantom Metal4 OBS trim helper
├── docs/                            # Authoritative technical documentation
│   ├── ARCHITECTURE.md              # Frozen U-PLSE v3.6 microarchitecture & ISA spec
│   ├── IMPLEMENTATION_PLAN.md       # Post-freeze 5-track execution roadmap & cut list
│   ├── TIMING_CLOSURE.md            # Physical design forensics, constraints & STA signoff log
│   ├── MILESTONE_V36_GREEN.md       # v3.6 signoff metrics, Attempt #17 & freeze record
│   ├── AI_VERIFICATION_LOG.md       # Clean-room isolation protocol & empirical BUG-01..54 ledger
│   ├── BLIND_TRIAL.md               # Pre-committed 20-protocol blind drand pool (frozen)
│   ├── BLIND_TRIAL_ADDENDUM.md      # Pre-draw GL scaling & clean-room oracle rules
│   ├── info.md                      # Official Tiny Tapeout chip datasheet
│   └── JOURNAL.md                   # Engineering decision log & CI run ledger
├── src/                             # Frozen synthesizable SystemVerilog / Verilog RTL & PD cfg
│   ├── tt_um_sandeep271958_uplse.v  # Top wrapper (3x 512x32 SRAMs + rst_sync_n + crossbar)
│   ├── pe_fetch.sv                  # 4-state 2-cycle registered SRAM fetch + 2-word Skid FIFO
│   ├── pe_core.sv                   # 32-bit ISA v3.1 micro-engine execution core + HW tags
│   ├── pe_shifter.sv / pe_fifo.sv   # 16-bit OSR/ISR shifters & synchronous 4-word FWFT FIFOs
│   ├── pe_plse.sv                   # U-PLSE v3.6 Core PHY (4-state FSMs, CDR, destuffer, CRC)
│   ├── pe_trace.sv                  # Tri-Modal 2 KB Wire Memory (CAPTURE + REPLAY + STREAM_TX/RX)
│   ├── pe_assert.sv                 # 2-rule x 5-type temporal assertion & EQUIV miter monitor
│   ├── pe_prng.sv                   # 32-bit Galois LFSR PRNG (0x3D PRNG_SEED / MOV PRNG_LO)
│   ├── pe_crossbar.sv               # 24-pin registered crossbar, 2-FF input sync & XBAR_OD_MASK
│   ├── pe_host_spi.sv               # 2-FF CDC Host SPI slave & unified 0x00..0x3F register file
│   ├── sram_bb.v / pdn_cfg.tcl      # Foundry SRAM blackbox (Yosys formal stub) & PDN hooks
│   └── config.json / constraint*.sdc# SramClassic 60 MHz signoff (16.667 ns) & P&R SDC
├── assembler/                       # Custom microcode toolchain
│   ├── pasm.py                      # Two-pass ISA v3.1 assembler + 2-cycle static bubble analyzer
│   └── programs/                    # 12 protocol microcode programs (.pasm)
├── pico/                            # RP2350 Carrier Bring-Up Kit (v3.6 0x00..0x3F, 64 CSRs)
│   ├── pico_host.c                  # C SDK Host SPI driver (<= 4.0 MHz rec / 5.0 MHz max)
│   ├── pico_harness.py              # MicroPython harness (SPI0 + software bit-banged ttboard hook)
│   └── pin_mapping.md               # Tiny Tapeout RP2350 carrier & standalone pin mapping
├── test/                            # Verification suites (Verilator + Cocotb + Behavioral SRAMs)
│   ├── Makefile / requirements.txt  # Icarus/Verilator + IHP behavioral SRAM runner (RTL & GLS)
│   ├── sram_model/                  # RM_IHPSG13_1P_512x32_c2_bm_bist behavioral Verilog models
│   ├── sim_golden.py                # Same-author cycle-accurate v3.1/v3.6 golden reference model
│   ├── clean_golden.py              # Isolated clean-room reference model (spec-only authored)
│   ├── test_sigrok.py               # Unmodified sigrok-cli VCD oracle (7 RTL + 2 frozen GL)
│   ├── test_sigrok_dumps.py         # Real-hardware sigrok-dumps RX replay (SPI/I2C/UART)
│   ├── test_scapy_eth.py            # Unmodified scapy + zlib.crc32 10BASE-T Ethernet (72 B / 1,526 B)
│   ├── test_random_init_gl.py       # 7-mode all-0 / all-1 / random-init 4-state GLS
│   ├── test_sdf_gls.py              # Post-route SDF timing diagnostic box
│   ├── test_t22b_fetch_core.py      # 2-cycle SRAM fetch, Skid FIFO & ISA v3.1 Verilator suite
│   ├── test_t23_top_v31.py          # Full SoC 0x00..0x3F SPI, chain_out & 3x SRAM integration
│   ├── test_t25_clean_room.py       # 1M+ random full-PHY clean-room diff + X-SRAM reload
│   ├── test_linecode_verify.py      # Unit & Z3 consistency tests for 4-state FSM compiler
│   └── test_{golden,core,plse,uart,spi,i2c,usb,protocols,t31_fsm_lut,t33_cdr_destuff_crc32,t34a_generic_faults,t34b_wire_mem,t34c_assert,t34d_prng,v36_silicon_batch,gate2_gl_audit}.py
├── formal/                          # Formal verification (SymbiYosys + Bitwuzla + eqy)
│   ├── pe_fetch.sby / pe_fetch_tb.sv# Unbounded mode prove (k-induction) + cover of Skid credit
│   ├── pe_formal.sby / assertions.sv# Unbounded safety & cover monitors across core/PHY/top
│   ├── run_neg_controls.py          # 9 automated planted-bug negative controls
│   └── verify_lec.py                # Two-Hop post-PnR eqy / Yosys equivalence harness
└── tools/                           # Sign-off & formal synthesis utilities
    ├── check_gds_signoff.py         # Strict CI signoff metrics gate (0 DRC/LVS/Slew/Cap/PDN)
    └── linecode_verify.py           # Z3/BFS formal 4-state line-code compiler & CDR drift prover
```

---

## Milestones & Deadlines

- **Competition Announcement:** September 10, 2026
- **Frozen Silicon Tag:** **`v3.6-silicon-freeze`** (`aebe218`, Jan 2, 2027, `main`, silicon `7ce2d3f` — see [`docs/MILESTONE_V36_GREEN.md`](docs/MILESTONE_V36_GREEN.md))
- **Submission Deadline:** **January 18, 2027**
- **Fabrication Shuttle:** **March 2027** (IHP CMOS5L shuttle)
- **Confirmed Canvas Area:** **8×4 tiles** (`1724.16 × 710.64 µm` die, `1.208 mm²` core area; `v3.6-silicon-freeze` uses **`59.81%` total / `49.89%` stdcell area** across `3× 512×32` SRAMs + `34,569` standard cells closing **`65.25 MHz` core r2r Fmax** slow, simulated, nominal-RC) — *confirmed final by Tiny Tapeout & Jane Street*
- **Official FAQ:** [https://blog.janestreet.com/protocol-emulator-asic-competition/#faq](https://blog.janestreet.com/protocol-emulator-asic-competition/#faq)

---

## Progress Tracking

All architectural decisions, simulation traces, and physical design metrics are logged in [docs/JOURNAL.md](docs/JOURNAL.md). Active post-freeze execution tracks are defined in [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md).
