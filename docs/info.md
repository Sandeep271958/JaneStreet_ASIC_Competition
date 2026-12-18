<!---
Tiny Tapeout Datasheet & Jane Street ASIC Competition Submission Write-Up
-->

# Dual-Core U-PLSE Protocol Emulator ASIC

- **Top Module:** `tt_um_sandeep271958_uplse`
- **Target Technology:** IHP 130nm CMOS5L (`ihp-sg13cmos5l`), Tiny Tapeout 8×4 Tiles
- **Nominal System Clock:** **60.0 MHz** (`16.667 ns`, matched to RP2350 demo board `120 MHz / 2`)
- **Current Branch Status (`T2.6` Signed Off on `main`; `T3.4a-GDS` Hardened Green & `T3.4b` Local Verified on `s3/uplse-v31`, Dec 18, 2026):** **32-bit ISA v3.1** + `pe_fetch` (`3 × RM_IHPSG13_1P_512x32_c2_bm_bist` foundry SRAM macros) + unified `0x00..0x3F` Host SPI + generic `XBAR_OD_MASK[7:0]` + 2-FF input/reset sync closed **`66.40 MHz`** post-RCX slow corner on `main` (`Run 49263969836`). Branch `s3/uplse-v31` hardened **`T3.1–T3.4a` U-PLSE v3.5 Core PHY** (`64.03 MHz` slow, `+0.9761 ns` setup, `+0.1577 ns` fast hold, `0` slew/cap/DRC/LVS/Antenna/Overlap, `100%` IR-drop `0.604 mV`, `precheck` PASS, **`36/36` structural `gl_test` PASS**, Run `50148582413` + `test` `50148582429`) and now includes **`T3.4b` (`src/pe_trace.sv` Tri-Modal 2 KB Wire Memory)** locally verified across `40/40` Verilator diff + `5/5` clean-room tests; **`T3.4c–T3.4d`** add `pe_assert` and `pe_prng` ahead of `T3.5` GDS hardening.
- **License:** Apache 2.0

---

## How It Works

This ASIC is a runtime-reprogrammable, cycle-deterministic **Dual-Core Protocol Emulator** architected to eliminate the timing jitter, software bit-stuffing stalls, and pin-direction turnaround bottlenecks that limit conventional MCUs and classic programmable I/O blocks on differential, bit-stuffed, and high-rate serial protocols.

Each of the two symmetric cores combines:

1. **SRAM-Backed 32-Bit Micro-Engine Core (`src/pe_fetch.sv`, `src/pe_core.sv`):**
   - **512 × 32-bit foundry SRAM instruction store (`RM_IHPSG13_1P_512x32_c2_bm_bist`) per core:** Replaces flip-flop instruction arrays with a formally proved **4-state, 2-cycle registered-boundary Fetch FSM + 2-word Skid FIFO**, sustaining `60 MIPS` sequential/wrap execution and zero protocol-tick branch bubbles for `DIV_INT >= 3` while keeping `A_DOUT` capacitive loading strictly under the `0.064 pF` IHP limit via `228` locked north-face `sg13cmos5l_buf_4` boundary buffers (`buffer_sram_pins.tcl`).
   - **24-bit ISA v3.1 + `[31:24]` Hardware Instrumentation Tags:** Supports 13 opcodes (`JMP` 9b, `WAIT` edge/`EXT_TRIG`/`PAT_MATCH`, `IN`, `OUT`, `PUSH`/`PULL` with single-writer `chain_out`, `MOV` with `ByteSwap`/`CRC_HI`/`TIMESTAMP`, `SET XBAR_OD_LSB`, `IRQ`, 8-op `ALU`, wrap-safe `TIME`, `CDR_SYNC`, `INJ_CTRL`, `TRACE_TRIG`) with concurrent **3-bit Dynamic OE Side-Set (`[23:21]`)**, **5-bit inline cycle delay (`[20:16]`, `0..31`)**, hardware breakpoint (`[24]`) + single-step, and odd-parity verification (`[31]`).
   - **Single-cycle tristate turnaround (`SS_OE`):** Enables zero-bubble half-duplex protocols such as **I2C** and **ARM SWD**.
   - **16.8 fixed-point fractional clock divider:** Supports exact non-integer baud rates (e.g., 115200 baud @ 60.0 MHz via `DIV_INT=65, DIV_FRAC=27`, ~0.001% error).
   - **Dual 4-word × 16-bit FWFT FIFOs (`src/pe_fifo.sv`)** + bidirectional 16-bit OSR/ISR shifters (`src/pe_shifter.sv`) with configurable autopull/autopush thresholds (`1..16`) and autonomous `PUSH (chain=1)` core-to-core bridging.

2. **Universal Physical-Layer Shaper Engine — U-PLSE (`src/pe_plse.sv`, `T3.1`–`T3.4a` Complete):**
   - **Loadable 4-State TX (`8×6b`) & RX (`16×5b`) Mealy FSM LUTs (`PLSE_FSM_PORT`) + `C0/C1_PLSE_BIT_CLKS` (`0x3E`/`0x3F`):** Runtime-reprogrammable line coder supporting NRZ, NRZI, Inverted NRZI, IEEE & Thomas Manchester, Differential Manchester, BMC, Miller/MFM, RZ, and 3-level `MLT-3` (`DIFF_OUT`) plus `SYM_HIZ` OE modulation and 25%/50%/75% RX sampling (`line_err` detection).
   - **Composable Bit-Stuffer & HW RX Destuffer (`N=1..7`):** Supports ones-only (`USB`/`HDLC`, `stuff_pol=0`) and identical-polarity (`CAN 2.0B`, `stuff_pol=1`) bit stuffing with autonomous `plse_hold` back-pressure plus symmetric RX bit-destuffing (`stuff_err`) and signed-trim edge-resync RX CDR (`>= ±3.0%` verified clock skew).
   - **Symmetric TX + RX Hardware `CRC-5/8/15/16/32` & Fault Triggers:** Programmable polynomials up to CRC-32 (`0x04C11DB7`), reflection/inversion (`rx_crc_inv_q`), readable via `MOV OSR, CRC_LO`/`CRC_HI` or Host SPI (`crc_mismatch` in `C*_DBG_STATUS[15]`), plus deterministic fault injection (`invert_1_bit`, `skip_stuff`, `corrupt_crc`).
   - **2–5 Stage Consensus Deglitch Filter:** Filters physical pad inputs (`uio[7:0]`, `ui_in[7:3]`, or peer TX loopback `rx_pin_sel=13`) before `WAIT`/`IN`/`MOV`.

3. **Registered 24-Pin Crossbar, Trace SRAM & Host SPI CDC (`src/pe_crossbar.sv`, `src/pe_host_spi.sv`):**
   - **Host SPI Mode 0 Slave (`0x00..0x3F`, `<= 5.0 MHz`):** 2-FF CDC synchronizers on `CS_N`/`SCLK`/`MOSI`, direct registered `HOST_MISO` (`uo_out[0]`), unified little-endian CSRs, `CMD 10` 4-byte `512×32` SRAM IMEM burst loader, `CMD 11` FIFO/trace streaming, and strict `ena == 0` gating across all sideband strobes and `.A_MEN(sram_men_q & ena)`.
   - **2-FF External Input & Reset Sync (`rst_sync_n`):** Async-assert / sync-release reset synchronizer plus 2-FF metastability synchronizers on `ui_in[7:3]`/`uio_in[7:0]` (bypassed only on internal `LOOPBACK_01`/`10`).
   - **Generic Open-Drain & Tri-Modal 2 KB Wire Memory (`u_sram_trace`, `src/pe_trace.sv`):** Zero hardcoded protocol pins—generic `XBAR_OD_MASK[7:0]` across `uio[7:0]`, generic `PLSE_PAT_MATCH`, and the 3rd `512×32` IHP SRAM driven through a strictly FF-registered boundary (`CAPTURE` 16-pin 60 MHz RLE LA + 513-cycle `hw_clear_go`, `REPLAY` zero-bubble waveform playback, `STREAM_TX`/`STREAM_RX` 2 KB packet bursts via `0x23` `STREAM_LEN`, `0x0B` `TRACE_DATA` 32b R/W & `CMD 10/11`, returning `0xDEAD_BEEF` while `trace_busy`).

---

## Conceptual Floorplan & Signal Architecture (8×4 Tiles, `T2.6`)

```text
+-----------------------------------------------------------------------+
|              tt_um_sandeep271958_uplse (ihp-sg13cmos5l, 8x4)        |
|                                                                       |
|  +---------------------------+     +-------------------------------+  |
|  |  pe_host_spi (0x00..0x3F) |<--->| Shared IRQ / Alert / 16b TS   |  |
|  |  2-FF CDC SPI <= 5.0 MHz  |     | uo_out[1] = IRQ|BRKPT|LA_FULL |  |
|  +------+------+------+------+     +---------------+---------------+  |
|         |      |      |                            |                  |
|         v      |      v                            |                  |
|  [u_sram_imem0]| [u_sram_trace]             [u_sram_imem1]            |
|  512x32 SRAM   | 512x32 SRAM (2KB LA)       512x32 SRAM               |
|  [228.16,3.78] | [722.72,3.78]              [1217.28,3.78]            |
|  (228 north-face buf_4 boundary buffers, south_of_pinface = 0)        |
|         |                                          |                  |
|      +--v----------------+                 +-------v-----------+      |
|      | u_core0 + pe_fetch| <---chain_out-->| u_core1 + pe_fetch|      |
|      | 2-cycle+2w Skid   |   (PUSH dir=0)  | 2-cycle+2w Skid   |      |
|      +---------+---------+                 +---------+---------+      |
|                |                                     |                |
|      +---------v---------+                 +---------v---------+      |
|      |  u_plse0 (Shaper) |                 |  u_plse1 (Shaper) |      |
|      +---------+---------+                 +---------+---------+      |
|                \                                     /                |
|                 +-----> [u_crossbar + 2-FF Sync] <--+                 |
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

## Verification Methodology (Formal, Clean-Room Differential, GLS & Silicon Closure)

1. **Formal Verification (`SymbiYosys` / `Yosys` / `Bitwuzla` / `Verilator --assert`):**
   - **Unbounded `k-induction` (`formal/pe_fetch.sby`):** `fetch_prove` proves exact 2-stage SRAM credit conservation (`skid_occ + sram_ren + sram_rd_s1 <= 2` in `FETCH_RUN`), PC chain continuity, end-to-end symbolic `512×32` SRAM integrity, and `ena==0` freeze; `fetch_cover` witnesses 5 distinct pipeline trajectories (`skid_occ == 2`, `.wrap`, branch refill, tags, parity error).
   - **System Bounded Safety & Cover (`formal/pe_formal.sby`) + Z3 Line-Code Prover (`tools/linecode_verify.py`):** Proves FIFO bounds, U-PLSE stuffer/destuffer & `plse_hold`, 9-bit `pc_out < 512`, `XBAR_OD_MASK`/`PLSE_PAT_MATCH`/`BYPASS_PADS`, `rst_sync_n` release, shared `IRQ_FLAGS`, and 9+ binary line-code invertibility / CDR drift bounds.
2. **Clean-Room Cross-Agent & Differential Co-Simulation (`Verilator 5.051` + `Cocotb`):**
   - **Isolated Clean-Room Reference (`test/clean_golden.py`, `T2.5`–`T3.4a`):** Authored strictly from [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) with zero access to `src/`. Matched RTL across **`106,100` active randomized ISA v3.1/v3.5 cycles (`1,132,180` total clocks incl. SPI & random `@FAULT`/`INJ_CTRL`, `0` mismatches)** plus X-poisoned uninitialized SRAM prefetch & tile-deselection reload tests (`test/test_t25_clean_room.py` `4/4 PASS`).
   - **Full Regression Suite (All Passing w/ Behavioral `3× 512×32` SRAMs):** `test_golden.py` (`13/13 OK`), `test_linecode_verify.py` (`4/4 OK` + Z3 in CI), `test_t22b_fetch_core.py` (`4/4 PASS`), `test_t23_top_v31.py` (`8/8 PASS`), `verilator_harness.py` (`36/36 PASS` across base + `T3.1` + `T3.3` + `T3.4a`), and `pico_harness.py` Verilator RTL check (`0xA55A` + UART TX).
3. **Physical Design & Post-Layout Gate-Level Sign-Off (`T2.6` Run `49263969836` on `main`; `T3.4a-GDS` Run `50148582413` on `s3/uplse-v31`):**
   - **`SramClassic` + `ExtendPowerStripes` + `BufferSramBoundary`:**
     - **`T3.4a-GDS` (`930afaf`, Run `50148582413`):** Closed **`64.03 MHz`** slow (`+0.9761 ns` overall / `+1.1287 ns` r2r), **`101.20 MHz`** typ, **`152.47 MHz`** fast (`+0.1577 ns` hold) across `34,430` stdcells + `3×` `512×32` SRAMs (`56.24%` total util, `<= 0.006405 pF` SRAM pins), `0` max-slew / `0` max-cap across all 3 corners, `0` DRT/KLayout DRC, `0` Netgen LVS, `0` Antenna/Overlap, `100%` IR-drop (`0.604 mV`), `precheck` **PASS**, and **`36/36` structural `gl_test` PASS** (`28.36 ms` w/ `-DFUNCTIONAL` IHP cell + SRAM Verilog models).
     - **`T2.6` (`1192892`, Run `49263969836` on `main`):** Closed **`66.40 MHz`** slow (`+1.6060 ns`), `+0.2015 ns` fast hold, `30,659` stdcells (`52.43%` total util), `0.551 mV` IR-drop, and `22/22` `gl_test`.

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

# Run Verilator + behavioral IHP 512x32 SRAM suites (T2.2b, T2.3, T2.5, and 36-test diff harness)
python3 test/test_t22b_fetch_core.py
python3 test/test_t23_top_v31.py
python3 test/verilator_harness.py --module \
  test_core test_plse test_uart test_spi test_i2c test_usb test_protocols \
  test_t31_fsm_lut test_t33_cdr_destuff_crc32 test_t34a_generic_faults test_t34b_wire_mem
python3 test/test_t25_clean_room.py
```

### 2. CI / Full PDK Verification Flows (GitHub Actions `.github/workflows/`)
- **SymbiYosys Formal Proofs:** `sby -f formal/pe_formal.sby` and `sby -f formal/pe_fetch.sby`
- **Cocotb RTL Simulation (`test/Makefile`):** `make -C test SIM=verilator`
- **LibreLane `ihp-sg13cmos5l` GDS & Sign-Off Gate:** Hardens `tt_um_sandeep271958_uplse` via `TinyTapeout/tt-gds-action@ttihp27a` (`pdk: ihp-sg13cmos5l`, `SramClassic`, `ExtendPowerStripes`, `BufferSramBoundary`) + `python3 tools/check_gds_signoff.py runs/wokwi/final/metrics.json`
- **Gate-Level Simulation (`test/Makefile`):** `make -C test GATES=yes SIM=icarus`

---

## External Hardware & Pinout

The ASIC connects directly to a Tiny Tapeout carrier / **Raspberry Pi Pico 2 (RP2350)** at **`60.0 MHz`** (`120 MHz / 2`, Host SPI **2-FF CDC synchronized** up to **`5.0 MHz` (`f_clk / 12`)**) using `pico/` ([`pico/pico_host.c`](../pico/pico_host.c), [`pico/pico_harness.py`](../pico/pico_harness.py), [`pico/pin_mapping.md`](../pico/pin_mapping.md)). Protocol pins use a protocol-neutral assignment:

- **Dedicated Inputs (`ui_in[7:0]`):** `[0]=HOST_CS_N`, `[1]=HOST_SCLK`, `[2]=HOST_MOSI`, `[3]=EXT_TRIG_IN`, `[7:4]=PROTO_IN[3:0]`
- **Dedicated Outputs (`uo_out[7:0]`):** `[0]=HOST_MISO`, `[1]=STATUS_IRQ`, `[7:2]=PROTO_OUT[5:0]`
- **Bidirectional (`uio[7:0]`):** `[7:0]=PROTO_IO[7:0]`

> **Verification Summary (Honest Executed Scope):** Local Verilator regressions (`13/13` golden, `4/4` `T2.2b`, `8/8` `T2.3`, `40/40` differential harness incl. `T3.4b` 1,526 B MTU `STREAM`/RLE/REPLAY, `5/5` clean-room `106.1k` cycles + `T3.4b` Wire Memory) and strict `-Wall` & `-DFORMAL --assert` lint (`0` warnings) all pass locally on `s3/uplse-v31` (`T3.4b`). `T2.6` (`1192892` on `main`) and `T3.4a-GDS` (`930afaf` on `s3/uplse-v31`, Run `50148582413` `64.03 MHz` / `precheck` PASS / `36/36` `gl_test`) are CI-signed off; `T3.4b` CI (`test`/`docs`) runs upon push, with `T3.5` GDS hardening scheduled after `T3.4c`–`T3.4d`. See [`docs/TIMING_CLOSURE.md`](TIMING_CLOSURE.md) §6.6–§6.7 and [`docs/AI_VERIFICATION_LOG.md`](AI_VERIFICATION_LOG.md) for exact metrics and caught bugs.
