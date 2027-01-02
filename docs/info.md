<!---
Tiny Tapeout Datasheet & Jane Street ASIC Competition Submission Write-Up
-->

# Dual-Core U-PLSE Protocol Emulator ASIC

- **Top Module:** `tt_um_sandeep271958_uplse`
- **Target Technology:** IHP 130nm CMOS5L (`ihp-sg13cmos5l`), Tiny Tapeout 8×4 Tiles
- **Nominal System Clock:** **60.0 MHz** (`16.667 ns`, matched to RP2350 demo board `120 MHz / 2`)
- **Frozen Silicon Status (`v3.6-silicon-freeze` — `aebe218` on `main`, merge `ca2ad81`, silicon commit `7ce2d3f`, `gds` Run `53181206758`, `test` Run `53181206651`, `docs` Run `53181206720`, Jan 2, 2027; all pre-silicon metrics simulated, nominal-RC):** **U-PLSE v3.6 (`v3.6-min`)** (`3 × RM_IHPSG13_1P_512x32_c2_bm_bist` in **Floorplan S2-wide**, lean `ena`-free `pe_core_exec`, `(* keep *)` Host SPI 2-FF syncs, host-aligned universal 1–32b CRC + 3-bit residue preset LUT + `BUG-41`, `S2` SRAM parity fail-safe + `STATUS_IRQ`, `S3` unified `assert_bus = trace_bus`, `F4` runtime `WRAP_*` interlock, 4-state TX/RX FSMs, RX CDR, destuffer, `pe_trace` Tri-Modal 2 KB Wire Memory, 2-rule × 5-type `pe_assert`, and 32-bit `pe_prng`) closed **`65.25 MHz` core r2r Fmax** post-RCX slow corner (**`+1.3422 ns`** setup, `+0.5397 ns` hold; TT mux/pad external I/O paths govern reactive pad turnaround, `48`/`49.152 MHz` clock-as-parameter supported), **`103.25 MHz`** typ r2r (`+6.9099 ns`), **`154.85 MHz`** fast r2r (`+9.2095 ns`, **`+0.2116 ns`** hold), **`Metal3 = 68.57%` (`0/0/0` ovf)**, **`93,578` GPL pins**, **`0` setup/hold/slew/cap/DRC/LVS/Antenna/Overlap/flow errors**, `2` soft fanout (`<= 15`), `100%` IR-drop (`0.508 mV` VPWR / `0.399 mV` VGND), `34,569` stdcells (`59.81%` total / `49.89%` stdcell util), `2,275,981 µm` DRT WL, `precheck` **`10/10` PASS**, **`49/49` structural `gl_test` PASS** (`0` fail/skip), `test` **PASS**, and `docs` **PASS**. *(Protected baseline `v3.5-t35-green`, `b025bc6` / silicon `5f22321`, Run `51819115355`, `60.85 MHz`, `45/45` GLS, remains untouched. See [`docs/MILESTONE_V36_GREEN.md`](MILESTONE_V36_GREEN.md).)*
- **License:** Apache 2.0

---

## How It Works

This ASIC is a runtime-reprogrammable, cycle-deterministic **Dual-Core Protocol Emulator** architected to eliminate the timing jitter, software bit-stuffing stalls, and pin-direction turnaround bottlenecks that limit conventional MCUs and classic programmable I/O blocks on differential, bit-stuffed, and high-rate serial protocols.

Each of the two symmetric cores combines:

1. **SRAM-Backed 32-Bit Micro-Engine Core (`src/pe_fetch.sv`, `src/pe_core.sv`):**
   - **512 × 32-bit foundry SRAM instruction store (`RM_IHPSG13_1P_512x32_c2_bm_bist`) per core:** Replaces flip-flop instruction arrays with a formally proved **4-state, 2-cycle registered-boundary Fetch FSM + 2-word Skid FIFO**, sustaining `60 MIPS` sequential/wrap execution and zero protocol-tick branch bubbles for `DIV_INT >= 3` while keeping `A_DOUT` capacitive loading strictly under the `0.064 pF` IHP limit via `228` locked north-face `sg13cmos5l_buf_4` boundary buffers (`buffer_sram_pins.tcl`).
   - **24-bit ISA v3.1 + `[31:24]` Hardware Instrumentation Tags:** Supports 13 opcodes (`JMP` 9b, `WAIT` edge/`EXT_TRIG`/`PAT_MATCH`, `IN`, `OUT`, `PUSH`/`PULL` with single-writer `chain_out`, `MOV` with `ByteSwap`/`CRC_HI`/`TIMESTAMP`/`PRNG_LO`, `SET XBAR_OD_LSB`, `IRQ`, 8-op `ALU`, wrap-safe `TIME`, `CDR_SYNC`, `INJ_CTRL`, `TRACE_TRIG`) with concurrent **3-bit Dynamic OE Side-Set (`[23:21]`)**, **5-bit inline cycle delay (`[20:16]`, `0..31`)**, hardware breakpoint (`[24]`) + single-step, and odd-parity verification (`[31]`) with **`S2` fail-safe halt** (stalls before side-set/opcode execution, suppresses pin/OE writes, and asserts `STATUS_IRQ`).
   - **Single-cycle tristate turnaround (`SS_OE`):** Enables zero-bubble half-duplex protocols such as **I2C** and **ARM SWD**.
   - **16.8 fixed-point fractional clock divider:** Supports exact non-integer baud rates (e.g., 115200 baud @ 60.0 MHz via `DIV_INT=65, DIV_FRAC=27`, ~0.001% error).
   - **Dual 4-word × 16-bit FWFT FIFOs (`src/pe_fifo.sv`)** + bidirectional 16-bit OSR/ISR shifters (`src/pe_shifter.sv`) with configurable autopull/autopush thresholds (`1..16`) and autonomous `PUSH (chain=1)` core-to-core bridging.

2. **Universal Physical-Layer Shaper Engine — U-PLSE (`src/pe_plse.sv`, `T3.1`–`T3.4a` Complete):**
   - **Loadable 4-State TX (`8×6b`) & RX (`16×5b`) Mealy FSM LUTs (`PLSE_FSM_PORT`) + `C0/C1_PLSE_BIT_CLKS` (`0x3E`/`0x3F`):** Runtime-reprogrammable line coder supporting NRZ, NRZI, Inverted NRZI, IEEE & Thomas Manchester, Differential Manchester, BMC, Miller/MFM, RZ, and 3-level `MLT-3` (`DIFF_OUT`) plus `SYM_HIZ` OE modulation and 25%/50%/75% RX sampling (`line_err` detection).
   - **Composable Bit-Stuffer & HW RX Destuffer (`N=1..7`):** Supports ones-only (`USB`/`HDLC`, `stuff_pol=0`) and identical-polarity (`CAN 2.0B`, `stuff_pol=1`) bit stuffing with autonomous `plse_hold` back-pressure plus symmetric RX bit-destuffing (`stuff_err`) and signed-trim edge-resync RX CDR (`>= ±3.0%` verified clock skew).
   - **Symmetric TX + RX Host-Aligned Universal `1–32b` Hardware CRC & Fault Triggers:** Host-aligned MSB-normal / LSB-reflected CRC up to 32-bit (`0x04C11DB7`), per-core 3-bit `PLSE_CRC_CTRL[2:0]` RX expected residue LUT (`0x0`, `0x6`, `0xB001`, `0xF0B8`, `0xDEBB20E3`), TX `crc_xorout_inv`, sticky RX frame-end `crc_mismatch_q` (`SYS_STATUS[15]` & `C*_DBG_STATUS[15]`, `BUG-41` reset priority), readable via `MOV OSR, CRC_LO`/`CRC_HI` or Host SPI, plus deterministic fault injection (`invert_1_bit`, `skip_stuff`, `corrupt_crc`).
   - **2–5 Stage Consensus Deglitch Filter:** Filters physical pad inputs (`uio[7:0]`, `ui_in[7:3]`, or peer TX loopback `rx_pin_sel=13`) before `WAIT`/`IN`/`MOV`.

3. **Registered 24-Pin Crossbar, Trace SRAM & Host SPI CDC (`src/pe_crossbar.sv`, `src/pe_host_spi.sv`):**
   - **Host SPI Mode 0 Slave (`0x00..0x3F`, `<= 4.0 MHz` recommended / `5.0 MHz` max, `f_clk / 12`):** `(* keep *)` 2-FF CDC synchronizers on `CS_N`/`SCLK`/`MOSI`, direct registered `HOST_MISO` (`uo_out[0]`), unified little-endian CSRs, `CMD 10` 4-byte `512×32` SRAM IMEM burst loader, `CMD 11` FIFO/trace streaming, **`F4` runtime `WRAP_*` write interlock** while `core*_en == 1`, and strict `ena == 0` gating across all sideband strobes and `.A_MEN(sram_men_q & ena)`.
   - **2-FF External Input & Reset Sync (`rst_sync_n`):** Async-assert / sync-release reset synchronizer plus 2-FF metastability synchronizers on `ui_in[7:3]`/`uio_in[7:0]` (bypassed only on internal `LOOPBACK_01`/`10`).
   - **Generic Open-Drain & Tri-Modal 2 KB Wire Memory (`u_sram_trace`, `src/pe_trace.sv`):** Zero hardcoded protocol pins—generic `XBAR_OD_MASK[7:0]` across `uio[7:0]`, generic `PLSE_PAT_MATCH`, and the 3rd `512×32` IHP SRAM driven through a strictly FF-registered boundary (`CAPTURE` 16-pin 60 MHz RLE LA + 513-cycle `hw_clear_go`, `REPLAY` zero-bubble waveform playback + PRNG fuzzing, `STREAM_TX`/`STREAM_RX` 2 KB packet bursts via `0x23` `STREAM_LEN`, `0x0B` `TRACE_DATA` 32b R/W & `CMD 10/11`, returning `0xDEAD_BEEF` while `trace_busy`).
4. **Hardware Temporal Adjudicator & PRNG (`src/pe_assert.sv`, `src/pe_prng.sv`):**
   - **2-Rule × 5-Type Temporal Assertion & `EQUIV_MITER` Monitor (`0x24..0x27`, `0x3B..0x3C`):** Strictly observes registered **`S3` unified `assert_bus = trace_bus`** (`{uo_out[7:2], ui_in_sync1_q[5:4], uio_in_sync1_q[7:0]}`) + registered error flags (`FORBID_STATE`, `PULSE_WINDOW`, `DEADLINE_REQ_ACK`, `PHY_ERR_TRAP`, `EQUIV_MITER` w/ `0..3` cycle alignment), driving first-violation `ASSERT_LOG`, LA freeze, `STATUS_IRQ`, and `PROTO_OUT` scope triggers (`ASSERT_CTRL` mask `16'h3333`; `v3.6-min` intentionally omits experimental reflex/drive-fight hooks per `BUG-43`).
   - **32-Bit Galois LFSR PRNG (`0x3D` `PRNG_SEED`, `MOV PRNG_LO`):** Polynomial `x^32+x^22+x^2+x+1` with zero-seed guard (`0 -> 32'hACE1_1337`), powering both software reads (`MOV src = 4'd10`) and autonomous `REPLAY` fuzz jamming.

---

## Conceptual Floorplan & Signal Architecture (8×4 Tiles, Floorplan S2-wide `v3.6-silicon-freeze`)

```text
+-----------------------------------------------------------------------+
|              tt_um_sandeep271958_uplse (ihp-sg13cmos5l, 8x4)        |
|                                                                       |
|  +---------------------------+     +-------------------------------+  |
|  |  pe_host_spi (0x00..0x3F) |<--->| Shared IRQ / Alert / 16b TS   |  |
|  |  SPI <= 4M rec / 5M max   |     | uo_out[1] = IRQ|BRKPT|LA|ASSRT|  |
|  +------+-------------+------+     +---------------+---------------+  |
|         |             |                            |                  |
|         |             |                    [u_sram_trace]             |
|         |             |                    512x32 SRAM (2KB, N)       |
|         |             |                    [1262.24, 514.08]          |
|         v             |                    (south-face buf_4/buf_2)   |
|  [u_sram_imem0]       |                            |                  |
|  512x32 SRAM (FS)     |                    [u_sram_imem1]             |
|  [228.16, 3.78]       |                    512x32 SRAM (FS)           |
|  (north-face buf_4/2) |                    [1262.24, 3.78]            |
|  (228 locked buf_4 + 132 staggered buf_2 boundary buffers total)      |
|         |                                          |                  |
|      +--v----------------+                 +-------v-----------+      |
|      | u_core0 + pe_fetch| <---chain_out-->| u_core1 + pe_fetch|      |
|      | 2-cycle+2w Skid   |   (PUSH dir=0)  | 2-cycle+2w Skid   |      |
|      +---------+---------+                 +---------+---------+      |
|                |                                     |                |
|      +---------v---------+                 +---------v---------+      |
|      |  u_plse0 (Shaper) |                 |  u_plse1 (Shaper) |      |
|      +---------+---------+                 +---------v---------+      |
|                \        +------------------+         /                |
|                 +-----> | pe_assert + prng | <------+                 |
|                         | (reg bus ONLY)   |                          |
|                         +--------+---------+                          |
|                                  v                                    |
|                         [u_crossbar + 2-FF Sync]                      |
|                         XBAR_OD_MASK[7:0], Loopback                   |
|                 ui_in[7:0]     uo_out[7:0]     uio[7:0]               |
+-----------------------------------------------------------------------+
```

---

## Verified Expect Waveforms (Verilator RTL & Cycle-Accurate Golden Model)

All waveforms below were captured verbatim during bit-exact Verilator differential co-simulation and golden regression runs:

### USB 1.5 Mbps Low-Speed Packet (`NRZI` + `N=6` Bit-Stuffing + `CRC-16` + `SE0` EOP)
```text
Cycle:    0       8       16      24      32      40
CLK:      _.-._.-._.-._.-._.-._.-._.-._.-._.-._.-._.
USB_DP    ~\/\/\/~~~\/\/~~~~~~\______/~~~~~~\______/
USB_DM    _/\/\/\___/\/\______/~~~~~~\______/~~~~~~\
```

### CAN 2.0B (`N=5` Identical-Polarity Stuffing + `CRC-15`) & 10BASE-T Ethernet (`IEEE 802.3` Manchester)
```text
CAN_TX    _____/\__/\/\_/\/~~~~\/~~~\____/\__/~\_/~~\/\_/~\_/~~~~~~~~~

ETH_TXP   __/~~~\___/~~~\___/~~~\___/~~~\___/~~~\___/~~~\___/~~~\___/~\_/~
ETH_TXN   ~~\___/~~~\___/~~~\___/~~~\___/~~~\___/~~~\___/~~~\___/~~~\_/~\_
```

### UART 8N1 TX (115200 baud @ 60 MHz `DIV=65 + 27/256`; Expect Waveform at `DIV_INT=1`, `'J'` `0x4A` -> `'S'` `0x53` LSB-first)
```text
Bit:      IDLE  S   D0  D1  D2  D3  D4  D5  D6  D7  P    S   D0  D1  D2  D3  D4  D5  D6  D7  P
UART_TX:  ~~~~\_______/~~~\___/~~~\_______/~~~\___/~~~~\___/~~~~~~~\_______/~~~\___/~~~\___/~~~~
Frame:          |----------- 'J' (0x4A, LSB 01010010) --|  |----------- 'S' (0x53, LSB 11001010) --|
```

### I2C Open-Drain Controller (`0xA6`, Clock Stretching + ACK Turnaround)
```text
SCL       ~~~\___/~~\__/~\__/~~\____/~\__/~\__/~~\__/~\__/~~\__/~\__/~~~~~~~~~~~
SDA       ~\___/~~~~~\____/~~~~~\___________/~~~~~~~~~~\______________/~~~~~~~~~
SDA_OE    _/~~~\_____/~~~~\_____/~~~~~~~~~~~\__________/~~~~~\____/~~~\_________
```

### SPI Mode 0 Master (`MOSI=0xA5`, `MISO=0x5A`)
```text
CS_N      ~\________________________________/~~~~~~~~~
SCLK      ____/~\_/~\_/~\_/~\_/~\_/~\_/~\_/~\_________
MOSI      __/~~~\___/~~~\_______/~~~\___/~~~~~~~~~~~~~
MISO      _______/~~~\___/~~~~~~~\___/~~~\____________
```

---

## Supported Protocol Firmware Suite (`assembler/programs/`)

All 12 `.pasm` programs below assemble cleanly for **ISA v3.1 (`512×32`)** with odd parity `[31]` and pass `pasm.py --check-bubbles --div-int 3` static 2-cycle SRAM bubble checks:

| Protocol | Program File(s) | Key Hardware Features Used |
| :--- | :--- | :--- |
| **UART TX / RX** | `uart_tx.pasm`, `uart_rx.pasm` | 16.8 fractional baud divider, mid-bit sampling, framing-error check |
| **SPI Modes 0–3** | `spi_master.pasm`, `spi_slave.pasm` | Concurrent Side-Set `SCLK`, full-duplex OSR/ISR autopull/autopush |
| **I2C Controller & Target** | `i2c_ctrl.pasm`, `i2c_target.pasm` | `XBAR_OD_MASK` open-drain, `SS_OE` ACK turnaround, `WAIT` clock stretch |
| **ARM SWD Host** | `swd_host.pasm` | Single-cycle Dynamic OE turnaround (`PIN 6` bidirectional `PROTO_IO[6]`) |
| **USB 1.5 Mbps Low-Speed** | `usb_ls_tx.pasm`, `usb_ls_rx.pasm` | 4-state `NRZI` LUT, `N=6` stuff/destuff, reflected `CRC-16`, `PLSE_PAT_MATCH` SE0 |
| **CAN 2.0B Controller** | `can_tx.pasm` | `N=5` identical-polarity stuffer (`stuff_pol=1`), `CRC-15` (`0x4599`), `XBAR_OD_MASK` |
| **10BASE-T Ethernet** | `eth_tx.pasm` | 4-state `MANCHESTER_IEEE` LUT + complementary `DIFF_OUT`, HW `CRC-32` |
| **Dual-Core BIST Loopback** | `loopback_dual.pasm` | Internal `LOOPBACK_01` crossbar route + IRQ synchronization |

---

## Verification Methodology (Formal, Clean-Room Differential, External Oracles, LEC, GLS & Silicon Closure)

1. **Formal Verification & Post-PnR Equivalence (`SymbiYosys` / `Yosys` / `eqy` / `Bitwuzla` / `Z3`):**
   - **Unbounded `k-induction` (`formal/pe_fetch.sby`, `formal/pe_formal.sby` — `T4.2` DONE):** **`20/20`** formal proofs and cover witnesses PASS (`9/9` unbounded `mode prove` incl. `pe_fetch` Skid credit & `F4` zero-assumption proofs, `2` BMC, `9/9` cover suites with `40/40` witnesses) plus **`9/9` automated planted-bug negative controls** caught in CI and **`9/9` Z3 binary line-code presets `PROVED`** (`tools/linecode_verify.py --check-all --z3`).
   - **Two-Hop Post-PnR Formal Equivalence (`formal/verify_lec.py` — `T5.2` DONE, Run `53162479764`):** Hop A (post-synth vs. frozen `final/nl` `de4668c8...`) proved `2,964/2,964` FF bijection, `3,124/3,124` Yosys pure-combinational POs, and **`55/55` `eqy` partitions PASS** (`0` fail/`0` unknown). Hop B (RTL vs. post-synth) Stage B1 full-chip timed out (`3/1,788`); Stage B2 proved **`11/11` modules PASS (`3,281/3,281` `$equiv`, `0` unproven)**.
2. **Clean-Room Cross-Agent & Differential Co-Simulation (`Verilator` + `Cocotb`):**
   - **Isolated Clean-Room Reference (`test/clean_golden.py`, `T2.5` & `T4.1` DONE):** Authored strictly from [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) with zero access to `src/`. Matched frozen `7ce2d3f` across **`1,020,134` active randomized full-PHY cycles (`5,912,715` total clock edges, `27/27` coverage bins, `0` RTL bugs)** plus `106,100` ISA cycles (`test/test_t25_clean_room.py` `8/8` suites).
   - **Full Regression Suite (All Passing w/ Behavioral `3× 512×32` SRAMs, simulated):** `test_golden.py` (`13/13 OK`), `test_linecode_verify.py` (`4/4 OK` + `9/9` Z3 in CI), `test_t22b_fetch_core.py` (`4/4 PASS`), `test_t23_top_v31.py` (`8/8 PASS`), `verilator_harness.py` (`49/49 PASS` across base + `T3.1` + `T3.3` + `T3.4a`–`T3.4d` + `test_v36_silicon_batch`), and `pico_harness.py` Verilator RTL check (`0xA55A` + UART TX).
3. **External Oracles & Pre-Freeze 4-State GLS (`T4.3` & `T5.3` DONE):**
   - **External Oracles (`test.yaml`, Run `53181206651`, `15/15 PASS`, simulated):** Unmodified `sigrok-cli` (`7/7` RTL incl. Classical CAN 2.0B + `2/2` frozen 4-state GL), real-hardware `sigrok-dumps` RX replays (`3/3`: Macronix SPI Flash, DS1307 I2C RTC `20/20 B`, STM32 UART `42/42 B` w/ CDR), and unmodified `scapy` + `zlib.crc32` (`3/3`: `72 B` min + `1,526 B` full-MTU 10BASE-T Ethernet).
   - **Random-Init 4-State GLS (`test/test_random_init_gl.py`, Run `53162479764`, simulated):** **`7/7 PASS`** (`all0`, `all1`, `seed1..5`), `2,964/2,964` post-release FF readback match, `0` X/Z on pads, `0` golden mismatches. Post-route timing is verified via 3-corner OpenSTA (`+1.3422 ns` slow / `+0.2116 ns` fast + OCV); Icarus `-gspecify -ginterconnect` SDF simulation hit `SDF_BLOCKED_BY_ICARUS_VPI` (`vvp` abort `rc=-6` at `vpi_iter.cc:71`).
4. **Physical Design & Post-Layout Gate-Level Sign-Off (Simulated, Nominal-RC — `v3.6-silicon-freeze` `main` Run `53181206758`; Attempt #17 `52513514220`; `T3.5` `51819115355`; `T3.4a-GDS` `50148582413`; `T2.6` `49263969836`):**
   - **`SramClassic` + `ExtendPowerStripes` + `BufferSramBoundary` + Post-Resizer `RepairAntennasPostGRT`:**
     - **`v3.6-silicon-freeze` (`aebe218` on `main`, silicon `7ce2d3f`, Run `53181206758`, Jan 2, 2027):** `U-PLSE v3.6-min` on **Floorplan S2-wide** closed **`65.25 MHz` core r2r Fmax** slow (**`+1.3422 ns`** setup, `+0.5397 ns` hold), **`103.25 MHz`** typ r2r (`+6.9099 ns`), **`154.85 MHz`** fast r2r (`+9.2095 ns`, **`+0.2116 ns`** hold), **`Metal3 = 68.57%` (`0/0/0` ovf)**, **`93,578` GPL pins**, `34,569` stdcells + `3× 512×32` SRAMs (`59.81%` total / `49.89%` stdcell util, `2,275,981 µm` DRT WL), **`0` setup/hold/slew/cap/DRC/LVS/Antenna/Overlap/flow errors**, `2` soft fanout (`<= 15`), `100%` IR-drop (`0.508 mV` VPWR / `0.399 mV` VGND), `precheck` **`10/10` PASS**, and **`49/49` structural `gl_test` PASS**.
     - **`T3.5` (`5f22321`, Tag `v3.5-t35-green`, Run `51819115355`, protected baseline):** Feature-complete U-PLSE v3.5 on **Floorplan S2-wide** closed **`60.85 MHz`** slow (`+0.232 ns` setup, `+0.469 ns` hold), **`97.63 MHz`** typ (`+5.515 ns`), **`147.89 MHz`** fast (`+8.135 ns`, `+0.158 ns` hold) across `35,902` stdcells + `3× 512×32` SRAMs (`60.03%` total / `50.16%` stdcell util, `2,438,200 µm` routed WL), **`0` setup/hold/slew/cap/DRC/LVS/Antenna/Overlap**, `2` soft fanout (`<= 15`), `100%` IR-drop (`1.28 mV` VPWR / `0.529 mV` VGND), `precheck` **PASS**, and **`45/45` structural `gl_test` PASS**.
     - **`T3.4a-GDS` (`930afaf`, Run `50148582413`):** Closed **`64.03 MHz`** slow (`+0.9761 ns`), `+0.1577 ns` fast hold, `34,430` stdcells (`56.24%` total util), `0.604 mV` IR-drop, `precheck` **PASS**, and `36/36` `gl_test` **PASS**.
     - **`T2.6` (`1192892`, Tag `v3.1-t26-green`, Run `49263969836`):** Closed **`66.40 MHz`** slow (`+1.6060 ns`), `+0.2015 ns` fast hold, `30,659` stdcells (`52.43%` total util), `0.551 mV` IR-drop, and `22/22` `gl_test`.

---

## How to Test

### 1. Local Simulation & Differential Verification
```bash
# Assemble any .pasm program to 32-bit ISA v3.1 words + check 2-cycle SRAM branch bubbles
python3 assembler/pasm.py assembler/programs/uart_tx.pasm --disasm --check-bubbles --div-int 3

# Run standalone Golden Reference, Assembler & Z3 Line-Code Compiler tests
python3 test/test_golden.py
python3 tools/linecode_verify.py --check-all
python3 test/test_linecode_verify.py

# Run Verilator + behavioral IHP 512x32 SRAM suites (T2.2b, T2.3, T2.5, and 49-test diff harness)
python3 test/test_t22b_fetch_core.py
python3 test/test_t23_top_v31.py
python3 test/verilator_harness.py --module \
  test_core test_plse test_uart test_spi test_i2c test_usb test_protocols \
  test_t31_fsm_lut test_t33_cdr_destuff_crc32 test_t34a_generic_faults test_t34b_wire_mem \
  test_t34c_assert test_t34d_prng test_v36_silicon_batch
python3 test/test_t25_clean_room.py
```

### 2. CI / Full PDK Verification Flows (GitHub Actions `.github/workflows/`)
- **SymbiYosys Formal Proofs:** `sby -f formal/pe_formal.sby` and `sby -f formal/pe_fetch.sby`
- **Cocotb RTL Simulation (`test/Makefile`):** `make -C test SIM=verilator`
- **LibreLane `ihp-sg13cmos5l` GDS & Sign-Off Gate:** Hardens `tt_um_sandeep271958_uplse` via `TinyTapeout/tt-gds-action@ttihp27a` (`pdk: ihp-sg13cmos5l`, `SramClassic`, `ExtendPowerStripes`, `BufferSramBoundary`) + `python3 tools/check_gds_signoff.py runs/wokwi/final/metrics.json`
- **Gate-Level Simulation (`test/Makefile`):** `make -C test GATES=yes SIM=icarus`

---

## External Hardware & Pinout

The ASIC connects directly to a Tiny Tapeout carrier / **Raspberry Pi Pico 2 (RP2350)** at **`60.0 MHz`** (`120 MHz / 2`, Host SPI **2-FF CDC synchronized**, **`<= 4.0 MHz` recommended / `5.0 MHz` max, `f_clk / 12`**) using `pico/` ([`pico/pico_host.c`](../pico/pico_host.c), [`pico/pico_harness.py`](../pico/pico_harness.py), [`pico/pin_mapping.md`](../pico/pin_mapping.md)). Protocol pins use a protocol-neutral assignment:

- **Dedicated Inputs (`ui_in[7:0]`):** `[0]=HOST_CS_N`, `[1]=HOST_SCLK`, `[2]=HOST_MOSI`, `[3]=EXT_TRIG_IN`, `[7:4]=PROTO_IN[3:0]`
- **Dedicated Outputs (`uo_out[7:0]`):** `[0]=HOST_MISO`, `[1]=STATUS_IRQ`, `[7:2]=PROTO_OUT[5:0]`
- **Bidirectional (`uio[7:0]`):** `[7:0]=PROTO_IO[7:0]`

> **Verification Summary (Honest Executed Scope — Simulated, Nominal-RC):** **`v3.6-silicon-freeze` (`aebe218` on `main`, silicon `7ce2d3f`, Jan 2, 2027)** is **100% GREEN and hard-frozen** across `gds` (**`53181206758`**: `65.25 MHz` core r2r Fmax slow `+1.3422 ns`, `+0.2116 ns` fast hold, `Metal3 = 68.57%` `0/0/0` ovf, `93,578` pins, `0` setup/hold/slew/cap/DRC/LVS/Antenna/Overlap, `0.508 mV` VPWR IR-drop, `34,569` stdcells, `precheck` **`10/10` PASS**, **`49/49` `gl_test` PASS**), `test` (**`53181206651`**: `4/4` jobs incl. `15/15` external oracles), `docs` (**`53181206720`**), and pre-freeze `T5.2` LEC / `T5.3` Random-Init 4-state GLS (**`53162479764`**). Protected baseline **`v3.5-t35-green`** (`b025bc6` / silicon `5f22321`, `51819115355`, `60.85 MHz`, `45/45` GLS) remains untouched. See [`docs/MILESTONE_V36_GREEN.md`](MILESTONE_V36_GREEN.md), [`docs/TIMING_CLOSURE.md`](TIMING_CLOSURE.md) §6.6–§6.22, and [`docs/AI_VERIFICATION_LOG.md`](AI_VERIFICATION_LOG.md) (`BUG-01..BUG-54`).
