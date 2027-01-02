# Microarchitecture & ISA Specification v3.6 (U-PLSE "Closed-Loop Silicon Protocol Adjudicator")

> [!NOTE]
> **Implementation Status (`main` — Tag `v3.6-silicon-freeze` `aebe218`, Merge `ca2ad81`, Silicon Commit `7ce2d3f`, `gds` Run `53181206758`, HARD-FROZEN Jan 2, 2027; protected `v3.5-t35-green` → `b025bc6`, silicon `5f22321` untouched):** All pre-silicon synthesis, placement, routing, STA, IR-drop, DRC/LVS, formal, and simulation numbers are **simulated** (nominal-RC only: `nom_slow_1p08V_125C`, `nom_typ_1p20V_25C`, `nom_fast_1p32V_m40C`). Sections **1–8** hardened on **Floorplan S2-wide** (`3× RM_IHPSG13_1P_512x32`, `pe_fetch.sv` 2-cycle fetch + 2-word Skid FIFO, 32-bit ISA v3.1 + `[31:24]` tags, lean `ena`-free `pe_core_exec` with `SYNTH_KEEP_HIERARCHY_MODULES`, unified `0x00..0x3F` Host SPI CDC `<= 4.0 MHz` recommended / `5.0 MHz` max, `XBAR_OD_MASK[7:0]`, `rst_sync_n`, 2-FF input sync, `Project.ExtendPowerStripes`, `Project.BufferSramBoundary`, post-resizer `OpenROAD.RepairAntennasPostGRT`) closed **`+1.3422 ns` (`65.25 MHz` core r2r Fmax)** slow setup, **`+0.2116 ns`** fast hold, **`Metal3 = 68.57%` (`0/0/0` ovf)**, **`93,578` GPL pins**, **`34,569` stdcells (`49.89%` stdcell / `59.81%` total util)**, **`0` DRC/LVS/slew/cap/antenna/overlap**, `precheck` **`10/10` PASS**, and **`49/49` `gl_test` PASS** (`test` `53181206651`, `docs` `53181206720`). **U-PLSE `v3.6-min` Deltas (§7.5, `BUG-40..BUG-54`):** Retains `(* keep *)` Host SPI 2-FF syncs, host-aligned universal 1–32b CRC + per-core 3-bit `PLSE_CRC_CTRL[2:0]` RX residue preset LUT + `crc_xorout_inv` + frame-end `crc_mismatch_q` (`BUG-38b`/`BUG-41`/`BUG-42`), `S2` SRAM parity fail-safe halt + `STATUS_IRQ`, `S3` unified `assert_bus = trace_bus`, and `F4` runtime `WRAP_*` write interlock. Items `(b)` `ASSERT_CTRL` reflex hooks and `(d')` drive-fight/dual-core mask-overlap are **`[DROPPED BUG-43]`** (`ASSERT_CTRL` mask `16'h3333`, `c0/c1_err_byte[7] = 1'b0`).

## 1. System Overview

The **U-PLSE v3.6 "Closed-Loop Silicon Protocol Adjudicator" ASIC** (`tt_um_sandeep271958_uplse`) is a **60 MHz, SRAM-backed, dual-core programmable protocol emulator, Tri-Modal 2 KB wire-memory capture/replay/stream engine, on-chip 2-rule hardware temporal assertion & `EQUIV` miter adjudicator, and autonomous PRNG protocol fuzzer** targeting the [Jane Street × Tiny Tapeout Protocol Emulator ASIC Competition](https://blog.janestreet.com/protocol-emulator-asic-competition/).

- **Process PDK:** IHP 130nm CMOS5L (`ihp-sg13cmos5l`)
- **Die Canvas:** Tiny Tapeout **8×4 Tiles** (`1724.16 × 710.64 µm` die, `1718.40 × 703.08 µm` core area = `1.208 mm²`)
- **System Clock:** **60.0 MHz** (`CLOCK_PERIOD = 16.667 ns`, matched to the Tiny Tapeout **RP2350** demo board `120 MHz / 2` integer PLL output; also runnable at **`48 MHz`** / **`49.152 MHz`** as a protocol clock-as-parameter hedge)
- **On-Chip Foundry SRAM:** **6 KB (49,152 bits)** across **3 identical** IHP hard macros (`3 × RM_IHPSG13_1P_512x32_c2_bm_bist`)
- **Silicon Scale (Simulated, Nominal-RC):** `v3.6-freeze-candidate` / `v3.6-t36b-green` (`7ce2d3f`, Run `52513514220`) **`34,569` stdcells** (`49.89%` stdcell / `59.81%` total util, **`65.25 MHz` core r2r Fmax** slow; TT mux/pad external I/O paths govern reactive pad turnaround, see §1.2); prior milestones: `v3.5-t35-green` `35,902` stdcells (`60.85 MHz` slow), `T2.6` `30,659` stdcells (`66.40 MHz` slow)
- **Target Shuttle:** March 2027 Tiny Tapeout CMOS5L

### 1.1 Architectural Thesis: Why U-PLSE v3.6 Wins

The official competition FAQ states:
> *"Flexibility is the main thing: can the chip be reprogrammed to support protocols it wasn't designed for?"*
And the competition announcement notes:
> *"Something like that is a useful tool for hardware debugging and reverse engineering, which is a good part of what we do."*

U-PLSE v3.6 fuses five compact, orthogonal hardware layers inside the 8×4 die on top of our hardened `T2.6` / `v3.5-t35-green` silicon foundation:

1. **512×32 SRAM-Backed Micro-Engines (24-Bit ISA v3.1 + `[31:24]` Tags + `MOV PRNG_LO`):**
   - Retains our single-cycle **3-bit Dynamic OE Side-Set** (zero-bubble open-drain & bidirectional turnaround) while providing `512 × 32b` instruction depth per core, 5-bit inline delays (`0–31`), a compact 16-bit `ALU` (with 1-bit shifts `SHL1`/`SHR1` to avoid barrel-shifter timing bloat), **absolute cycle-deadline scheduling (`TIME`)**, hardware breakpoints (`[24]`), **`S2` SRAM parity fail-safe halt**, zero-host **`chain_out` core-to-core FIFO bridging**, and read-only `MOV src = 4'd10` (`PRNG_LO`, the sole ISA decode extension over hardened v3.1).
2. **Composable Physical-Layer Shaper Engine (U-PLSE v3.6):**
   - Replaces legacy S2 shims (`map_v31_to_v20_line_ctrl`, 7-mode mux, `measured_bt`, `16×5` multiplier — recovering `~1,400` cells / `~220` FFs) with **4-state TX (`8×6b`) & RX (`16×5b`) Mealy FSM LUTs** (`PLSE_FSM_PORT`, matched to `tools/linecode_verify.py` Z3 proofs) plus explicit bit-period registers **`C0/C1_PLSE_BIT_CLKS` (`0x3E`/`0x3F`)**, composed orthogonally with our hardware **Bit-Stuffer/Destuffer (`N = 1..7`, `plse_hold`)**.
   - Integrates **signed 7-bit trim Edge-Resync RX CDR** (`>= ±2.5%` clock skew tolerance; `>= ±3.0%` verified simulated), **host-aligned universal 1–32b TX + RX hardware CRC** (with per-core 3-bit `PLSE_CRC_CTRL[2:0]` RX residue LUT, `crc_xorout_inv`, and sticky frame-end `crc_mismatch_q`), generic `XBAR_OD_MASK[7:0]` & `PLSE_PAT_MATCH`, and lightweight deterministic fault triggers (`invert_1_bit`, `skip_stuff`, `corrupt_crc`).
3. **Upgrade #1 — Tri-Modal 2 KB Wire Memory (`pe_trace.sv` on `u_sram_trace`, `~+950` cells over base LA):**
   - Repurposes the 3rd `512×32` SRAM into a single-owner wire memory (`WIRE_MEM_CFG.mode[1:0]`): **`CAPTURE`** (60 MHz 16-pin RLE Logic Analyzer with circular pre/post-trigger capture + 513-cycle `hw_clear_go`), **`REPLAY`** (60 MHz 2-word prefetch RLE waveform playback onto `uio[7:0]` with `replay_loop` & `replay_fuzz_en` inline jamming), and **`STREAM_TX` / `STREAM_RX`** (2 KB high-speed burst buffer feeding `TX_FIFO` / draining `RX_FIFO` at 60 MHz — buffering **1 full 1,526-byte MTU 10BASE-T Ethernet frame with 522 B spare, 28 minimum Ethernet frames, or 32× 64 B USB FS packets**).
4. **Upgrade #2 — 2-Rule × 5-Type On-Chip Hardware Temporal Assertion & `EQUIV` Miter Monitor (`pe_assert.sv`, `~+700` cells):**
   - Observes strictly the unified registered **`assert_bus = trace_bus`** (`{uo_out[7:2], ui_in_sync1[5:4], uio_in_sync1[7:0]}`) and registered U-PLSE error flags at `60.0 MHz` across 2 programmable rule slots (`FORBID_STATE`, `PULSE_WINDOW`, `DEADLINE_REQ_ACK`, `PHY_ERR_TRAP`, and live silicon golden-vs-DUT `EQUIV_MITER` with `0..3` cycle alignment — scaled from `4 -> 2` slots per the `T3.5` congestion fallback while retaining all 5 rule types). Provides **single-cycle hardware** `freeze_la` (Cycle `T`), registered `STATUS_IRQ` (`uo_out[1]`, Cycle `T+1`), and registered `PROTO_OUT` scope trigger pulse (`ASSERT_CTRL` mask `16'h3333`). Closed-loop wire response runs via firmware polling internal registered `STATUS_IRQ` (`ext_bus[9]`: `33.33 ns` / `2` cycles on a dedicated supervisor core at `DIV_INT=1`; higher when time-shared; dedicated HW reflex wires were cut in `BUG-43` for routing closure).
5. **Upgrade #3 — 32-Bit Galois LFSR PRNG (`pe_prng.sv`, `~+140` cells):**
   - Maximal-length polynomial `x^32 + x^22 + x^2 + x + 1` with hardware non-zero lockup guard (`0 -> 32'hACE1_1337`), accessible via `0x3D` `PRNG_SEED`, `MOV PRNG_LO`, and `REPLAY` `replay_fuzz_en` for autonomous zero-host wire-rate fuzzing.

### 1.2 60 MHz RP2350 Clock Alignment & Candid External Turnaround Budget

The official competition FAQ confirms that the Tiny Tapeout demo board uses an **RP2350** running at `120 MHz` with an integer `/2` PWM clock (`60.0 MHz`, 50% duty cycle, unmeasurably low jitter, `~+92 ppm` crystal). Aligning the chip clock to **`60.0 MHz`** yields exact integer timing while respecting Tiny Tapeout's **`~10–20 ns` raw pad+mux electrical round-trip** (`~5–10 ns` each way) and **`~93.3 ns` full synchronous reactive turnaround** (`48 MHz` = exact `4` cycles/bit USB FS and `49.152 MHz` = zero-jitter S/PDIF/I2S are also supported via RP2350 clock-as-parameter with zero silicon change):

| Protocol | Wire Rate | Cycles / Bit @ 60 MHz | Divider (`DIV_INT + FRAC/256`) | Error & Physical I/O Note |
| :--- | :---: | :---: | :---: | :--- |
| **10BASE-T Ethernet** | 10 Mbps | **6 cycles/bit** (3 / half-bit) | `DIV_INT=3, DIV_FRAC=0` | `0.000%` div error; 2 KB `STREAM` buffers full 1,526 B MTU frame (note RP2350 `+92 ppm` crystal is close to Ethernet `±100 ppm` spec) |
| **USB Full-Speed** | 12 Mbps | **5 cycles/bit** | `DIV_INT=5, DIV_FRAC=0` | `0.000%`; uses full-bit sample (`half_bit_en=0`) + edge CDR for TX/capture (`~10–20 ns` raw pad+mux RT and `~93.3 ns` sync reactive turnaround limit closed-loop RX; `48 MHz` clock-as-parameter gives exact `4` clk/bit) |
| **USB Low-Speed** | 1.5 Mbps | **40 cycles/bit** | `DIV_INT=5, DIV_FRAC=0` (8×) | `0.000%`; generous `40`-clock bit window supports full RX/TX + destuff + CRC-16 + enumeration |
| **SPI Master (Fast)** | 15 Mbps | **4 cycles/bit** (2 H, 2 L) | `DIV_INT=2, DIV_FRAC=0` | `0.000%`; external MISO at 15 MHz uses programmable 1-cycle delayed sample phase to absorb `~10–20 ns` raw pad+mux RT (`<= 7.5 Mbps` standard half-bit) |
| **SPI Slave (External)** | `<= 5.6 MHz` | `>= 11 cycles/bit` | `—` | Candid external reactive turnaround **`~93.3 ns`** (5.6 cycles @ 60 MHz) sets `~5.6 MHz` external SPI slave ceiling |
| **MIPI I3C SDR (Controller)** | `12.0 MHz` PP Wr / `4.0–5.0 MHz` Rd | `5` clk/bit (Wr) / `12–15` (Rd) | `—` | Controller mode only; PP Write meets `tHIGH = 33.33 ns < 50 ns`; asymmetric-`tLOW` SDR Read respects `~65.3 ns` `T-bit` turnaround |
| **CAN 2.0B** | 1 Mbps | **60 cycles/bit** | `DIV_INT=6, DIV_FRAC=0` (10×) | `0.000%`; open-drain via `XBAR_OD_MASK` + external CAN transceiver Pmod |
| **I2C Fast-Mode+** | 1 MHz | **60 cycles/bit** | `DIV_INT=15, DIV_FRAC=0` (4×) | `0.000%`; zero-bubble turnaround via `SS_OE` + `XBAR_OD_MASK` |
| **UART 115200 (8×)** | 921.6 kHz tick | `65.104` cycles/tick | `DIV_INT=65, DIV_FRAC=27` | `0.001%` |
| **UART 115200 (1×)** | 115.2 kBaud | `520.833` cycles/bit | `DIV_INT=520, DIV_FRAC=213` | `0.00025%`; signed 7-bit CDR trim centers RX around `DIV_INT >> 1 = 260` |

- **Candid External Reactive Turnaround Budget (`~93.3 ns` at 60.0 MHz):**
  - External input pad + TT mux delay (`~5–10 ns`) + **2-FF external pad synchronizer** (`2` cycles = `33.33 ns`) + core edge/opcode reaction (`1–2` cycles = `16.67–33.33 ns`) + **registered crossbar output FF** (`1` cycle = `16.67 ns`) + TT output mux/pad delay (`~5–10 ns`) ≈ **`~93.3 ns` (~5.6 `sys_clk` cycles)**.
  - Consequently, external reactive **SPI Slave** links cap at **`~5.6 MHz`** (`T_half >= 93.3 ns`, whereas the dedicated Host SPI interface bypasses the secondary crossbar FF via direct `miso_bit_reg` to clear **`<= 4.0 MHz` recommended / `5.0 MHz` max** with `~30 ns` margin at `5.0 MHz`), while an external **SPI Master** driving `SCLK` runs up to **`15 Mbps`** (`DIV_INT=2`) by using a 1-cycle delayed MISO sample phase (or `<= 7.5 Mbps` with standard mid-bit sampling).
  - **MIPI I3C SDR Controller Turnaround Budget (`~65.3 ns` `T-bit`):** `~10 ns` pad out + `<= 12 ns` target `tSCO` + `~10 ns` pad in + `33.33 ns` 2-FF sync ≈ **`~65.3 ns`**. This scopes I3C strictly to **Controller mode**: `12.0 MHz` PP Write (`tHIGH = 33.33 ns < 50 ns`) and **`4.0–5.0 MHz` asymmetric-`tLOW` Read** (`> 100 ns` `T-bit` margin).

### 1.3 Non-Negotiable `T2.6` / `T3.5` Silicon Invariants (Preserved in `v3.6-freeze-candidate`)

All U-PLSE v3.6 upgrades strictly preserve these four proven physical and architectural invariants (`v3.1-t26-green` `49263969836`, `v3.5-t35-green` `51819115355`, `v3.6-freeze-candidate` / `v3.6-t36b-green` `7ce2d3f` Run `52513514220`):

1. **3× Foundry SRAM Chassis & PDN:** `3 × RM_IHPSG13_1P_512x32_c2_bm_bist` stacked cleanly in **Floorplan S2-wide** (`u_sram_imem0` at `[228.16, 3.78] FS`, `u_sram_imem1` at `[1262.24, 3.78] FS`, and `u_sram_trace` vertically stacked at `[1262.24, 514.08] N` sharing the exact `11+11` `Metal4` power columns — `0/104` pin-blocked columns and `+44.96 µm` wider full-height center `Metal3` routing corridor vs S2; **verified GREEN on `v3.6-t36b-green`**, silicon `7ce2d3f`, Run `52513514220`, simulated, nominal-RC: **`65.25 MHz` core r2r Fmax** / `+1.3422 ns` slow setup, `103.25 MHz` typ r2r, `154.85 MHz` fast r2r, `+0.2116 ns` fast hold, **`0` Setup/Hold/Slew/Cap/DRC/LVS/Antenna/Overlap**, `2` soft fanout, `0.508 mV` VPWR / `0.399 mV` VGND IR drop, `34,569` stdcells, `Metal3 = 68.57%`, `93,578` pins, `precheck` **PASS**, **`49/49` `gl_test` PASS**), `SramClassic`, `trim_sram_lef.py`, `Project.ExtendPowerStripes`, and the `_netgen.json` backslash-escape fix.
2. **SRAM Boundary Buffering:** `Project.BufferSramBoundary` (`buffer_sram_pins.tcl`, `228` fixed `sg13cmos5l_buf_4` buffers + repairable `sram_prebuf`, `RSZ_DONT_TOUCH_RX: "^sram_(in|out)(buf|net)_"`, `set_max_capacitance 0.025` on `A_DOUT*`), achieving `0` max-slew and `0` max-cap across all standard cells and all SRAM pins.
3. **Proven Core Fetch, CDC & Hold Guardrails:** `pe_fetch.sv` (4-state FSM + 2-word Skid FIFO, 60 MIPS, unbounded `fetch_prove` k-induction PASS), ISA v3.1 decode (adding **ONLY** read-only `MOV src = 4'd10` for `PRNG_LO`), 1-byte Host SPI header (`0x00..0x3F`, **`<= 4.0 MHz` recommended / `5.0 MHz` max**, 2-FF CDC), 2-FF external pad synchronizers, `rst_sync_n`, `.A_MEN(men_q & ena)` gating, and `PL/GRT_RESIZER_HOLD_SLACK_MARGIN: 0.17`.
4. **Strict Boundary Registration Rule for v3.6 Blocks:**
   - `pe_trace.sv` **MUST** drive `u_sram_trace` (`A_ADDR`, `A_DIN`, `A_WEN`, `A_REN`, `A_MEN`) strictly from flip-flops.
   - `pe_assert.sv` **MUST** observe **ONLY** the unified already-registered crossbar internal bus (`assert_bus = trace_bus`) and registered U-PLSE status/error flags — never combinational `c*_next_*` cones — so zero logic depth is added to `pe_core -> pe_plse -> pe_crossbar`.

---

## 2. System Block Diagram & 8×4 Floorplan

```text
+----------------------------------------------------------------------------------------------------------+
|                tt_um_sandeep271958_uplse  (U-PLSE v3.6, ihp-sg13cmos5l, 8x4 Tiles, 60.0 MHz)            |
+----------------------------------------------------------------------------------------------------------+
|                                                                                                          |
|  +----------------------------------------------------------------------------------------------------+  |
|  | HOST SPI SLAVE (2-FF CDC Sync on CS_N/SCLK/MOSI, <= 4.0 MHz rec / 5.0 MHz max) & REGFILE 0x00..3F  |  |
|  | ui_in[0]=CS_N, ui_in[1]=SCLK, ui_in[2]=MOSI, uo_out[0]=MISO (Direct FF) | Burst Access               |  |
|  +----------------------------------------------------------------------------------------------------+  |
|               |                                     |                                   |                |
|               v                                     v (FF-Registered Boundary)          v                |
|  +-------------------------+          +---------------------------+          +------------------------+  |
|  | IMEM SRAM 0             |          | TRI-MODAL WIRE SRAM       |          | IMEM SRAM 1            |  |
|  | RM_IHPSG13_1P_512x32    |          | RM_IHPSG13_1P_512x32      |          | RM_IHPSG13_1P_512x32   |  |
|  | 512 x 32b (416.6x191.3) |          | 512 x 32b (2 KB RLE/Pkt)  |          | 512 x 32b (416.6x191.3)|  |
|  +------------+------------+          +-------------+-------------+          +------------+-----------+  |
|               | (2-Cycle Reg-In / Reg-Out)          ^ (Single-Port Mutex)                 |              |
|               v                                     v                                     v              |
|  +-------------------------+          +-------------+-------------+          +------------------------+  |
|  | CORE 0 (ISA v3.1+PRNG)  |          | pe_trace (Tri-Modal 2 KB) |          | CORE 1 (ISA v3.1+PRNG) |  |
|  | - 24b ISA + 8b Tags     |<--chain->| - CAPTURE (60M RLE+Clr)   |<--chain->| - 24b ISA + 8b Tags    |  |
|  | - Fetch/Skid 4-st FSM   |   FIFO   | - REPLAY (+PRNG fuzz)     |   FIFO   | - Fetch/Skid 4-st FSM  |  |
|  | - X/Y/ISR/OSR (16b)     |  bridge  | - STREAM_TX / STREAM_RX   |  bridge  | - X/Y/ISR/OSR (16b)    |  |
|  | - 16.8 Div + ALU + TS   |          +-------------+-------------+          | - 16.8 Div + ALU + TS  |  |
|  | - 4x16 TX/RX FIFOs      |                        ^                        | - 4x16 TX/RX FIFOs     |  |
|  +------------+------------+          +-------------+-------------+          +------------+-----------+  |
|               |                       | pe_prng (32b Galois LFSR) |                       |              |
|               |                       | - 0x3D Seed / MOV PRNG_LO |                       |              |
|               v                       +---------------------------+                       v              |
|  +-------------------------+          +---------------------------+          +------------------------+  |
|  | U-PLSE 0 (v3.6)         |          | pe_assert (2-Rule x 5-Typ)|          | U-PLSE 1 (v3.6)        |  |
|  | - 4-state TX/RX FSM     |          | - assert_bus=trace_bus  |          | - 4-state TX/RX FSM    |  |
|  | - C0_PLSE_BIT_CLKS      |          | - FORBID / PULSE / DEADLN |          | - C1_PLSE_BIT_CLKS     |  |
|  | - Edge-Resync RX CDR    |          | - PHY_ERR / EQUIV_MITER   |          | - Edge-Resync RX CDR   |  |
|  | - Bit-Stuff/Destuff     |          | - LA Freeze / IRQ / Scope |          | - Bit-Stuff/Destuff    |  |
|  | - Univ. 1-32b CRC+LUT   |          +-------------^-------------+          | - Univ. 1-32b CRC+LUT  |  |
|  | - Fault Triggers (3b)   |                        | (Registered Bus Only)  | - Fault Triggers (3b)  |  |
|  +------------+------------+                        |                        +------------+-----------+  |
|               \                                     |                                     /              |
|                +----------------------------> +-----+---------------------+ <------------+               |
|                                               | REGISTERED 24-PIN CROSSBAR|                              |
|                                               | XBAR_OD_MASK[7:0], Loopbk |                              |
|                                               +---------------------------+                              |
|                                               ui_in[7:0] | uo_out[7:0] | uio[7:0]                        |
+----------------------------------------------------------------------------------------------------------+
```

### 2.1 Pinout Allocation (`info.yaml` — Protocol-Neutral)

| Pin Group | Crossbar Bit | Signal Name | Direction | Function |
| :--- | :---: | :--- | :---: | :--- |
| `ui_in[0]` | `16` | `HOST_CS_N` | Input | Host SPI active-low chip select (2-FF CDC synced) |
| `ui_in[1]` | `17` | `HOST_SCLK` | Input | Host SPI clock ($\le 4.0\text{ MHz}$ rec / $5.0\text{ MHz}$ max, 2-FF CDC synced) |
| `ui_in[2]` | `18` | `HOST_MOSI` | Input | Host SPI data in (2-FF CDC synced) |
| `ui_in[3]` | `19` | `EXT_TRIG_IN` | Input | General external trigger / protocol input |
| `ui_in[7:4]` | `23:20` | `PROTO_IN[3:0]` | Input | General-purpose dedicated inputs (`ui_in[5:4]` also tapped by `pe_trace`) |
| `uo_out[0]` | `8` | `HOST_MISO` | Output | Host SPI data out |
| `uo_out[1]` | `9` | `STATUS_IRQ` | Output | Active-high IRQ / Breakpoint / Trace-Full / Assertion-Hit alert |
| `uo_out[7:2]` | `15:10` | `PROTO_OUT[5:0]` | Output | General-purpose dedicated outputs (tapped by `pe_trace`; optional `pe_assert` scope trigger via `ASSERT_IDX[5:2]`) |
| `uio[7:0]` | `7:0` | `PROTO_IO[7:0]` | Bidir | General-purpose bidirectional I/O (per-pin OE, `XBAR_OD_MASK[7:0]`, `REPLAY` target, tapped by `pe_trace`) |

*(External pull-up resistors, USB/CAN/RS-485 transceivers, and 10BASE-T magnetics/resistors reside on external Pmod hardware per Tiny Tapeout guidelines.)*

---

## 3. Foundry SRAM Integration & 2-Cycle Prefetch-Skid Fetch Architecture

### 3.1 Physical Placement & PDN Alignment (`ihp-sg13cmos5l`)

All three memory blocks use **one identical verified macro footprint**: `RM_IHPSG13_1P_512x32_c2_bm_bist` (`416.64 × 191.34 µm`, verified from `IHP-Open-PDK` LEF with `4.26 µm` left-array `VDD!` offset and `11.24 µm` column pitch), arranged across the `1718.40 × 703.08 µm` core area in **Floorplan S2-wide** (`BUG-26`: east column shifted `+1` `PDN_VPITCH` = `+44.96 µm` to `x = 1262.24`, with `SYNTH_STRATEGY: "AREA 2"`, `PL_TARGET_DENSITY_PCT: 43`, `PL_TIMING_DRIVEN: false`, `GRT_ADJUSTMENT: 0.16`, `CTS_APPLY_NDR: "none"`, and zero clock gating):

| Instance | Macro Type | Dimensions (µm) | Area (mm²) | Target Placement (`x, y`, Orient) | Role |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `u_sram_imem0` | `RM_IHPSG13_1P_512x32_c2_bm_bist` | `416.64 × 191.34` | `0.0797` (6.6%) | `[228.16, 3.78]`, `FS` | Core 0 `512 × 32` IMEM (north pin face) |
| `u_sram_trace` | `RM_IHPSG13_1P_512x32_c2_bm_bist` | `416.64 × 191.34` | `0.0797` (6.6%) | `[1262.24, 514.08]`, `N` | Tri-Modal 2 KB Wire Memory (`CAPTURE`/`REPLAY`/`STREAM`, `512 × 32`, south pin face) |
| `u_sram_imem1` | `RM_IHPSG13_1P_512x32_c2_bm_bist` | `416.64 × 191.34` | `0.0797` (6.6%) | `[1262.24, 3.78]`, `FS` | Core 1 `512 × 32` IMEM (north pin face) |

- **I/O Pin Clearance Verification (`tt_block_8x4_pgvdd.def`):** Audited all `43/43` signal pins (`clk`, `ena`, `rst_n`, `ui_in[7:0]`, `uio_in[7:0]`, `uio_out[7:0]`, `uio_oe[7:0]`, `uo_out[7:0]`): all reside along the **north edge (`y = 710.14 µm`)** within **`x = 29.61..191.19 µm`**. Placing `u_sram_imem0` at `x = 228.16 µm` yields **`36.97 µm` clear of every I/O pin (`0/104` blocked SRAM columns)**. Stacking `u_sram_trace` (`[1262.24, 514.08]`, `N`, `yMax = 705.42 <= 706.86 µm`, `136 × 3.78 µm` row-aligned) directly above `u_sram_imem1` (`[1262.24, 3.78]`, `FS`) reuses the exact same `11` VPWR + `11` VGND `Metal4` PDN columns via `odb_stripes.py` (supporting both `R0`/`N` and `MX`/`FS`), leaves a `318.96 µm` vertical pin-facing routing channel between `u_sram_imem1` and `u_sram_trace`, halves the east-edge trap pocket (`90.24 -> 45.28 µm`), and opens the entire **`617.44 × 703.08 µm` center (`x = 644.80..1262.24 µm`)** to full height (`+44.96 µm` wider vs S2).
- **44.96 µm Grid Phase & 11.24 µm Column Alignment:** `228.16 = 3.36 + 5×44.96` and `1262.24 = 3.36 + 28×44.96` (`44.96 = 4 × 11.24 µm`), aligning every macro `VDD!`/`VDDARRAY!`/`VSS!` column within `0.005 µm` of the tile `PDN_VPITCH = 44.96`, `PDN_VWIDTH = 2.1`, `PDN_VSPACING = 3.52`, `PDN_VOFFSET = 6.15`, `PDN_MULTILAYER = false` grid via `Project.ExtendPowerStripes`.
- **Open Routing & Standard-Cell Budget:** Total macro area = `0.2392 mm²` (`19.8%` of core), leaving **`0.969 mm²` (`80.2%`)** completely open—including a **full `703.08 µm`-tall central corridor** (`x = 644.80..1262.24 µm`), a **`511.74 µm`-tall** region above `u_sram_imem0`, and a **`318.96 µm`-tall** pin-facing channel between `u_sram_imem1` and `u_sram_trace`. `Project.BufferSramBoundary` handles both north-face (`FS`/`MX`) and south-face (`N`/`R0`) pin buffering.
- **Mandatory Tie-Offs & `ena` Safety:** `A_DLY = 1'b1`, all `A_BIST_*` ports tied to `1'b0` / `'0`, and every macro's memory-enable is gated by chip enable (`.A_MEN(sram_men_q & ena)`) so dropping `ena` while control flops freeze cannot repeat a stale write pulse.

### 3.2 Registered SRAM Boundary & 2-Cycle Fetch + 2-Word Skid FIFO

Verified slow-corner (`1.08V, 125°C`) `.lib` characteristics for `RM_IHPSG13_1P_512x32_c2_bm_bist`:
- **Access time (`A_CLK → A_DOUT`):** `6.38 – 6.69 ns` (leaving `~9.98 ns` budget at `60 MHz / 16.667 ns`)
- **Output max capacitance:** `0.064 pF` (strict) | **Input max transition:** `0.595 ns`
- **Fast-corner (`1.32V, -55°C`) `hold_rising`:** `0.03 – 0.64 ns`

Because **2 sequential instructions can be in flight simultaneously** (`A_DOUT` delivering `PC+1` while `sram_addr_q` already holds `PC+2`), a 1-word skid register would drop `PC+2` on a stall. Each core therefore uses a **2-word prefetch skid FIFO** (`2 × 32b = 64 FFs/core`) with strict registered SRAM isolation:

1. **Registered Inputs & `ena` Gating:** `sram_addr_q[8:0]`, `sram_ren_q`, `sram_wen_q`, `sram_men_q`, and `sram_wdata_q[31:0]` drive SRAM pins directly from flip-flops (with `.A_MEN(sram_men_q & ena)` preventing unintended accesses when deselected).
2. **Dedicated Near-Macro `A_DOUT` Capture + 2-Word Skid FIFO (`skid_fifo[0:1]`, `skid_occ[1:0]`):** `A_DOUT[31:0]` drives dedicated near-macro registered capture flops (fanout `1` at the SRAM pin face so output load stays `< 0.015 pF << 0.064 pF`, eliminating the `25` max-slew / `15` max-cap warnings observed on the unbuffered `T2.0` wrapper) feeding `ir_q[31:0]` (on active retire/refill) or `skid_fifo[0:1]` (when `ir_q` stalls due to `div_cnt > 0`, `delay_cnt > 0`, `WAIT`, `TIME`, `PUSH`/`PULL`, `plse_hold`, or `BRKPT`).
3. **2-Stage In-Flight Credit Invariant (True 60 MIPS, Zero Dropped Words):**
   There are strictly **2** in-flight SRAM read stages between issue and capture:
   - `sram_ren_q`: `sram_addr_q` sits at SRAM `A_ADDR` during the current cycle; SRAM samples it on the upcoming `posedge`.
   - `sram_rd_s1_q`: SRAM sampled `A_ADDR` on the previous `posedge`; `A_DOUT` becomes valid `+6.7 ns` later and captures into `ir_q` or `skid_fifo` on the upcoming `posedge`.

   New sequential prefetch reads (`sram_ren_next = 1`) launch whenever:
   $$\text{skid\_occ\_q} + \text{sram\_ren\_q} + \text{sram\_rd\_s1\_q} - \text{will\_consume\_from\_stream} < 2$$
   where `will_consume_from_stream = 1` whenever `ir_q` retires sequentially on this `posedge` (popping `skid_fifo` if `skid_occ_q > 0`, or capturing `A_DOUT` directly if `skid_occ_q == 0`). This sustains steady-state **60 MIPS (`0` bubbles)** when `skid_occ_q=0, sram_ren_q=1, sram_rd_s1_q=1, will_consume=1` (`1 < 2`) while mathematically guaranteeing `skid_occ_q + sram_ren_q + sram_rd_s1_q <= 2` (`skid_occ_q <= 2`) under any arbitrary stall sequence.
4. **4-State Fetch FSM (`FETCH_IDLE`, `FETCH_REFILL1`, `FETCH_REFILL2`, `FETCH_RUN`) — Taken Branch Timeline:**

| Cycle | `ir_q` | `ir_pc_q` (`C*_DBG_STATUS[8:0]`) | `sram_addr_q` (Input to SRAM) | SRAM Internal / `A_DOUT` | `fetch_state_q` | Action at Next `posedge` |
| :---: | :--- | :---: | :--- | :--- | :--- | :--- |
| **$T$** | `JMP target` | `branch_pc` | `seq_next(PC+1)` | `A_DOUT` ignored (flushed) | `FETCH_RUN` | Branch retires; `sram_addr_q <= target`, `resume_pc_q <= target`, `sram_ren_q <= 1`, `skid_occ <= 0`, `ir_valid_q <= 0` |
| **$T+1$** | *(stalled)* | `branch_pc` | `target` | Idle / flushed | `FETCH_REFILL1` | SRAM latches `A_ADDR = target`; `sram_addr_q <= seq_next(target)` (`ir_pc_q` held) |
| **$T+2$** | *(stalled)* | `branch_pc` | `seq_next(target)` | `A_DOUT <= IMEM[target]` (`+6.7 ns`) | `FETCH_REFILL2` | SRAM latches `seq_next(target)`; `ir_q <= A_DOUT`, `ir_pc_q <= target`, `ir_valid_q <= 1` |
| **$T+3$** | `IMEM[target]` | `target` | `seq_next(seq_next(target))` | `A_DOUT <= IMEM[seq_next(target)]` | `FETCH_RUN` | Execute `IMEM[target]` cleanly! |

- **`C*_DBG_STATUS[8:0]` (`ir_pc_q`) Refill Timing:** `ir_pc_q` always tracks the instruction held in `ir_q`. Across taken branches (and `FETCH_IDLE` start/resume), `resume_pc_q` latches `target` immediately at `posedge T`, while `ir_pc_q` holds `branch_pc` (or its prior value) through `FETCH_REFILL1` (`T+1`) and `FETCH_REFILL2` (`T+2`) and updates to `target` simultaneously with `ir_q <= A_DOUT` and `ir_valid_q <= 1` on the `FETCH_REFILL2 -> FETCH_RUN` edge (`T+3`).

- **Protocol-Tick Bubble Rules (100% Deterministic):**
  - **Sequential & `.wrap` loops:** **`0` bubbles** at all `DIV_INT >= 1` (`60 MIPS`), including stall-resume via `skid_fifo`.
  - **Taken branch (`JMP taken`, `OUT PC`, `MOV PC`):** **`0` protocol-tick bubbles** whenever `DIV_INT >= 3` (**10BASE-T `DIV=3`, USB FS `DIV=5`, USB LS `DIV=5/40`, CAN `DIV=6`, I2C `DIV=15+`, UART `DIV=32+`**), `DIV_INT == 2 && inst_delay >= 1`, or `DIV_INT == 1 && inst_delay >= 2`. Only `DIV_INT == 2` (`delay=0`, `1`-`sys_clk` `fetch_stall`) and `DIV_INT == 1` (`delay=0/1`, `2`/`1`-`sys_clk` `fetch_stall`) pause for SRAM refill.
  - **Inline `EXEC` (`OUT EXEC`, `MOV EXEC`):** Executes the synthetic 16-bit instruction directly via `exec_pending` without modifying `exec_pc_q` or flushing the fetch pipeline.

---

## 4. The 24-Bit ISA v3.1 & Hardware Tag Word (`32 Bits`)

### 4.1 32-Bit SRAM Word Layout

```text
Bit:  31..27 |  26  |  25  |  24  | 23 22 21 | 20 19 18 17 16 | 15 14 13 12 | 11..0
      ─────── ────── ────── ────── ────────── ──────────────── ───────────── ───────
      PAR/RSV|T_MARK|F_ARM |BRKPT | SIDE-SET |     DELAY      |   OPCODE    | OPND
      [31:27]| [26] | [25] | [24] | [23:21]  |    [20:16]     |   [15:12]   | [11:0]
      5 bits | 1 bit| 1 bit| 1 bit|  3 bits  |     5 bits     |   4 bits    | 12 bits
```

#### Hardware Instrumentation Tags `[31:24]`
| Bits | Field | Function |
| :---: | :--- | :--- |
| `[24]` | `BRKPT` | Hardware breakpoint: stalls core before retirement, asserts `STATUS_IRQ`, exposes `C*_DBG_STATUS` |
| `[25]` | `FAULT_ARM` | Arms U-PLSE fault/jitter injection specifically for bits emitted by this instruction |
| `[26]` | `TRACE_MARK` | Emits an immediate trigger marker (`trig_src = 01/10`) into `u_sram_trace` on retirement |
| `[31:27]` | `PARITY_RSV` | `[31]` = odd parity over `[30:0]` (`S2` fail-safe halt before side-set/opcode execution, sets `sram_parity_err` & `STATUS_IRQ`; detects any odd number of bit errors per word — random power-up contents pass with `p = 0.5/word`; host MUST load IMEM before asserting `c*_en`); `[30:27]` reserved `0` |

#### Execution Modifiers `[23:16]`
- **Side-Set `[23:21]` (3 bits):** `[23]=SS_PIN_A`, `[22]=SS_PIN_B`, `[21]=SS_OE` (Dynamic Output Enable). Drives pins and tristate OE simultaneously with instruction execution whenever an instruction enters its execute phase (`exec_apply_ss = 1`). When `SHIFT_CTRL[14]` (`ss_en = 1`), `SS_PIN_A` (`[23]`) and `SS_PIN_B` (`[22]`) update `pin_out_mask/val` on `PIN_SIDE.ss_pin_a` / `ss_pin_b` (when `< 24`) **and implicitly assert `pin_oe_mask = 1, pin_oe_val = 1`** on `uio[7:0]` whenever `ss_pin_a < 8` / `ss_pin_b < 8` (no prior `SET/OUT PINDIRS` or `SS_OE` required; `ss_pin_b` follows `ss_pin_a`). When `WRAP_TARGET[14]` (`ss_oe_en = 1`), `SS_OE` (`[21]`) drives `pin_oe_mask = 1, pin_oe_val = inst_side[0]` on `PIN_SIDE.ss_oe_pin` (when `< 8`), evaluated **after** `ss_en` (so `SS_OE` overrides the implicit `oe = 1` on an aliased pin). See §7.4.3 for the full within-cycle pin/OE resolution order.
- **Delay `[20:16]` (5 bits):** `0..31` additional `core_clk_en` cycles of post-instruction delay (`1 + DELAY` ticks).

### 4.2 ISA v3.1 Opcode Table (`[15:12]`) — Zero Bit-Packing Overflows

| Opcode | Mnemonic | Exact `[11:0]` Operand Encoding | Semantics |
| :---: | :--- | :--- | :--- |
| `0000` | **JMP** | `[11:9]=cond(3b), [8:0]=addr(9b)` | Conditional branch across all 512 words (`0..511`): `always`, `!X`, `X--`, `!Y`, `Y--`, `X!=Y`, `PIN`, `!OSRE` |
| `0001` | **WAIT** | `[11]=pol, [10:8]=src(3b), [7]=edge, [6:5]=rsv, [4:0]=idx` | Stall until level or edge (`edge=1`: rising if `pol=1`, falling if `pol=0`) on `000=GPIO, 001=IN_PIN, 010=IRQ, 011=EXT_TRIG` *(unfiltered `ui_in_sync1[3]`, see §5.4)*, `100=PAT_MATCH` |
| `0010` | **IN** | `[11:9]=src(3b), [8:5]=rsv, [4:0]=count` | Shift `count` bits (`1..16`; `0` encodes `16`; `>16` clamps to `16`) into ISR from `PINS, X, Y, NULL, ISR, OSR, STATUS, CRC_LO` |
| `0011` | **OUT** | `[11:9]=dst(3b), [8:5]=rsv, [4:0]=count` | Shift `count` bits (`1..16`; `0` encodes `16`; `>16` clamps to `16`) from OSR to `PINS, X, Y, NULL, PINDIRS, PC, ISR, EXEC` |
| `0100` | **PUSH/PULL** | `[11]=dir, [10]=cond, [9]=blk (1=block, 0=noblock), [8]=chain, [7:0]=rsv` | `dir=0`: `ISR→RX_FIFO` (`chain=1` writes directly to peer core `TX_FIFO` when `SYS_CTRL.chain_*=1`); `dir=1`: `TX_FIFO→OSR` (always pops own `TX_FIFO`; `[8]` reserved `0` on `PULL` so every FIFO stays single-reader) |
| `0101` | **MOV** | `[11:9]=dst(3b), [8:7]=op(2b), [6:4]=rsv, [3:0]=src(4b)` | `op`: `00=None, 01=~, 10=BitRev16, 11=ByteSwap`. `dst`: `PINS, X, Y, EXEC, PC, ISR, OSR`. `src`: `0..6=PINS..OSR, 7=CRC_LO, 8=CRC_HI, 9=TIMESTAMP, 10=PRNG_LO` *(read-only PRNG addition: advances 32-bit Galois LFSR 1 step per read; `11..15=0`)* |
| `0110` | **SET** | `[11:9]=dst(3b), [8:5]=rsv, [4:0]=imm5` | Load `0..31` to `000=PINS, 001=X, 010=Y, 100=PINDIRS, 110=XBAR_OD_LSB, 111=PLSE_INLINE` |
| `0111` | **IRQ** | `[11]=wait, [10]=clr, [9:3]=rsv, [2:0]=idx(3b)` | Set/clear/wait inter-core IRQ flag `[0..7]` |
| `1000` | **ALU** | `[11:9]=op(3b), [8:6]=dst(3b), [5:3]=srcA(3b), [2:0]=srcB(3b)` | **Exact 8 ops:** `000=ADD, 001=SUB, 010=AND, 011=OR, 100=XOR, 101=SHL1, 110=SHR1, 111=CMP_EQ` (`16'h0001` if equal, `16'h0000` else). `dst`: `X,Y,OSR,ISR,NONE`; `srcA`: `X,Y,OSR,ISR,NULL,CRC_LO,STATUS,TIMESTAMP`; `srcB`: `X,Y,OSR,ISR,IMM(1),IMM(2),IMM(4),IMM(8)` |
| `1001` | **TIME** | `[11:10]=mode(2b), [9:0]=imm10` | **Absolute Deadline Timing (unsigned 16-bit wrap-safe):** `00=cap_ts`, `01=wait 16'(ts-anchor)>=X`, `10=wait 16'(ts-anchor)>=imm10`, `11=anchor+=imm10` (valid up to `32,767` clocks / `546.1 µs` per step at 60 MHz) |
| `1010` | **CDR_SYNC** | `[11]=pol, [10]=any_edge, [9:5]=rsv, [4:0]=pin_idx` | Re-anchor fractional divider (`div_cnt <= (DIV_INT>>1)+trim`) immediately on qualified edge on `pin_idx` |
| `1011` | **INJ_CTRL** | `[11:9]=cmd(3b), [8:0]=arg9` | `000=disarm, 001=arm_1shot, 010=rsv (no-op; 16-tap TX delay cut per Red-Line Cut List), 011=flip_next_bit` |
| `1100` | **TRACE_TRIG** | `[11:10]=cmd(2b), [9:0]=rsv` | `00=emit_marker, 01=arm_la, 10=trigger_now, 11=stop_la` |
| `1101..1111` | **NOP / RSV** | — | Treated as `NOP` (still executes Side-Set & Delay) |

*(Every 5-bit `IN`/`OUT` count strictly spans `1..16` bits (`0` encodes `16`), matching the 16-bit `OSR`/`ISR` datapath. `assembler/pasm.py` supports inline `@BRKPT`, `@FAULT`, and `@TRACE` modifier tags plus `--check-bubbles --div-int N` static 2-cycle branch bubble analysis.)*

#### `SET PLSE, imm5` (`op = 0110, dst = 111`, `PLSE_INLINE`) Bitfield Table

Executed by `pe_plse` when `core_en && core_clk_en && !plse_hold` (evaluated **before** any same-cycle RX CRC step). Bits `[4]` and `[1]` are direct level loads on every `SET PLSE`; bits `[3]`, `[2]`, and `[0]` are one-shot pulses active only when set to `1`:

| Bit | Name | Mode | Semantics (`imm5[4:0]`) |
| :---: | :--- | :---: | :--- |
| `[0]` | `crc_rst` | Pulse (`1`) | Reloads `crc_reg_q <= PLSE_CRC_INIT` and clears `rx_crc_inv_q <= 0`. Clears sticky `crc_mismatch_q <= 0` **unless** this same `SET PLSE` transitions `crc_en` `1 -> 0` (`crc_en_reg == 1 && imm5[1] == 0`) while `crc_dir == 1`, where the RX frame-end verdict on pre-reset `crc_reg_q` takes priority (`BUG-41`). When `0`, `crc_reg_q` is preserved. |
| `[1]` | `crc_en` | Level load | Unconditionally loads internal `crc_en_reg <= imm5[1]` (`1` = enable CRC stepping; `0` = disable CRC stepping, triggering RX frame-end `crc_mismatch_q` evaluation if `crc_dir == 1 && crc_en_reg == 1`). Does **not** alter Host SPI `PLSE_CRC_CTRL[4]` readback (a subsequent Host SPI write to `PLSE_CRC_CTRL` re-syncs `crc_en_reg`). Hardware `!rst_n` and `sw_rst` clear internal `crc_en_reg <= 0` even when Host CSR `PLSE_CRC_CTRL[4] == 1`. |
| `[2]` | `tx_rst` | Pulse (`1`) | Resets `tx_fsm_state <= PLSE_CFG.init_state[9:8]`, clears TX bit-stuffer and raw-invert state (`stuff_cnt = 0`, `stuffed_pending = 0`, `stuff_hold_active = 0`, `active_tx = 0`, `raw_invert_q = 0`), and sets `force_raw <= 1` with `{tx_p = 0, tx_n = 0, tx_oe = 1}` (driving `0` with `oe = 1` on `ovr_mask` when `shaping_active == 1`). Preserved when `0`. |
| `[3]` | `rx_rst` | Pulse (`1`) | Resets `rx_fsm_state <= PLSE_CFG.rx_init_st[13:12]`, zeroes `rx_phase_cnt <= 0` (overriding any same-cycle CDR/phase update) and sub-bit latches (`rx_h1_q = rx_mid_q = rx_h2_q = 0`), resets RX bit-destuffer state (`rx_stuff_cnt = 0`, `rx_last_bit = 0`, `rx_expect_stuff = 0`, `rx_expect_val = 0`), and clears sticky `line_err` (`C*_DBG_STATUS[11]`) and `stuff_err` (`C*_DBG_STATUS[10]`). Preserved when `0`. |
| `[4]` | `rx_crc_inv` | Level load | Unconditionally loads `rx_crc_inv_q <= imm5[4]` (`1` = XOR-invert incoming `rx_pre_bit` before the RX CRC tap when `crc_dir == 1`; `0` = non-inverted). Takes effect before any same-cycle RX CRC step; also cleared to `0` on `PLSE_CRC_CTRL` write, `PLSE_CRC_INIT` write, `PLSE_CRC_CTRL[6] = 1`, `sw_rst`, or `!rst_n`. |

---

## 5. Universal Physical-Layer Shaper Engine (U-PLSE v3.6)

### 5.1 Explicit TX & RX Pipeline Ordering Contract

To ensure bit-exact parity across RTL (`src/`) and clean-room reference models (`test/clean_golden.py`):

```text
TX: Core OSR ──► TX CRC Tap (payload when CRC_EN=1) ──► TX Bit-Stuffer (+plse_hold) ──► TX 4-State FSM ──► Fault Trigger ──► Crossbar
RX: Crossbar ──► 2..5-Stage Deglitch ──► Signed-Trim Edge CDR ──► RX 4-State FSM ──► RX Bit-Destuffer ──► RX CRC Tap ──► Core ISR
```

*(Critical contract: TX CRC computes over unstuffed payload bits; when microcode subsequently shifts out the accumulated CRC via `MOV OSR, ~CRC` with `CRC_EN = 0`, those CRC bits still flow through the TX Bit-Stuffer and TX 4-State FSM—matching USB, CAN, and HDLC wire semantics.)*

### 5.2 Lean 4-State TX/RX Mealy FSM Tables & Explicit `BIT_CLKS` (`T3.1`)

In Sprint S3 (`T3.1`), `src/pe_plse.sv` and `src/tt_um_sandeep271958_uplse.v` **remove** the legacy S2 compatibility shim (`map_v31_to_v20_line_ctrl`), hardcoded 7-mode mux, `measured_bt` heuristic, and `16×5` divider multiplier (recovering `~1,400` cells / `~220` FFs). In their place, U-PLSE v3.5 deploys **4-state TX and RX Mealy FSM tables (`48 + 80 = 128 FFs/core`, `256 FFs` total)** controlled by explicit bit-period registers **`C0_PLSE_BIT_CLKS` (`0x3E`)** and **`C1_PLSE_BIT_CLKS` (`0x3F`)** (`0` defaults to `1`; first half-bit threshold `H1 = BIT_CLKS >> 1`), composed orthogonally with the hardware Bit-Stuffer/Destuffer (`N = 1..7`) — achieving up to `4 × 8 = 32+` composite states without a 1,408-FF routing bomb:

1. **TX Mealy FSM (`4 states × 2 inputs = 8 entries × 6 bits = 48 bits/core`):**
   Defining `eff_bit_clks = max(1, BIT_CLKS)` and `H1 = BIT_CLKS >> 1`, the TX FSM is indexed by `{tx_fsm_state[1:0], fsm_tx_bit}` (when `tx_fsm_en == 0`, `sym_h1 = sym_h2 = fsm_tx_bit ? SYM_1 : SYM_0`):
   - `[1:0]` `next_state[1:0]` (`0..3`)
   - `[3:2]` `sym_h1[1:0]` (first half-bit symbol emitted immediately at bit launch, `phase = 0 .. H1-1`)
   - `[5:4]` `sym_h2[1:0]` (second half-bit symbol for `H1 .. eff_bit_clks-1`, emitted **only** when `PLSE_CFG[7]` `half_bit_en == 1 && BIT_CLKS >= 2`)

   **TX Symbol Encoding (`sym_h1` / `sym_h2`):** `00 = SYM_0` (`tx_p=0, tx_n=diff_out, tx_oe=1`), `01 = SYM_1` (`tx_p=1, tx_n=0, tx_oe=1`), `10 = SYM_HIZ` (`tx_p=0, tx_n=0, tx_oe=0`), `11 = SYM_SE0` (`tx_p=0, tx_n=0, tx_oe=1`).

   **Shared `half_bit_en` (`PLSE_CFG[7]`) Contract on TX:** At TX bit launch (`OUT PINS` when `shaping_active = tx_fsm_en || (stuff_n != 0) || diff_out` is `1`, or autonomous `stuff_launch`), `bit_phase_cnt` resets to `0`, `sym_h1` is decoded immediately, and `cur_sym_h2_q` latches `sym_h2`. On subsequent `core_en == 1` clocks while `active_tx == 1`, `bit_phase_cnt` increments saturating at `eff_bit_clks - 1`, and TX switches to `cur_sym_h2_q` on the clock where `bit_phase_cnt + 1 == H1` **if and only if `half_bit_en == 1 && BIT_CLKS >= 2`** (unless a new bit launch or bypass overrides on that cycle). **When `half_bit_en == 0` (or `BIT_CLKS <= 1`), `sym_h2` is not emitted and `sym_h1` is held for the entire bit period.** (See §7.4.3 for autonomous `tx_oe` override when `shaping_active == 1`.)

   Every standard and stretch line code fits cleanly within 1–4 states:
   | Line Code | States Used | Automaton Behavior |
   | :--- | :---: | :--- |
   | **Direct NRZ** (UART/SPI/I2C/CAN) | 1 | `0→{00,00,S0}`, `1→{01,01,S0}` |
   | **NRZI** (USB LS/FS) | 2 | `0` toggles `S0↔S1`; `1` holds state |
   | **IEEE / Thomas Manchester** | 1 | `0/1` map to `{01,00}` vs `{00,01}` |
   | **Diff Manchester / BMC** (Token Ring / USB-PD / S/PDIF) | 2 | Bit-start always flips; mid-bit flips on `0` (Diff Manch) or `1` (BMC) |
   | **Miller / MFM** (NFC / Storage) | 4 | Tracks `(prev_level, prev_was_zero)` |
   | **Return-to-Zero (RZ)** / **MLT-3** | 1 / 4 | 1-state pulse RZ; 4-state `MLT-3` (`+1/0/-1`) requires `DIFF_OUT=1` across `tx_p`/`tx_n` into external resistor/transformer |

2. **RX Mealy FSM (`4 states × 4 symbol pairs = 16 entries × 5 bits = 80 bits/core`):**
   Samples filtered RX input at 25% (`rx_h1`) and 75% (`rx_h2`) of `BIT_CLKS` when `half_bit_en = 1` (or mid-bit single sample `{rx_mid, rx_mid}` when `half_bit_en = 0`), indexed by `{rx_fsm_state[1:0], rx_h2, rx_h1}`:
   - `[1:0]` `next_rx_state[1:0]`
   - `[2]` `decoded_bit`
   - `[3]` `bit_valid` (`1` = forward bit to destuffer/CRC/ISR)
   - `[4]` `line_err` (`1` = illegal transition, latched into `C*_DBG_STATUS[11]`)

3. **Formal Line-Code Compiler (`tools/linecode_verify.py` — `T3.2` Complete):**
   Uses Z3 / product-automaton search to formally prove lossless TX→RX invertibility across 9 binary presets (`+MLT-3` TX), auto-generate the 16-entry RX FSM table (`PLSE_FSM_PORT` addr `8..23`) from the 8-entry TX FSM table (`0..7`), and compute exact max run-length $R_{\max}$ and analytical CDR clock-drift bound $\pm\Delta f$.

### 5.3 Hardware Edge-Resync RX CDR & Input Pin Selection

- **RX Input Mux (`PLSE_FILT.rx_pin_sel[7:4]`):** Explicit 4-bit mapping across the 24-pin harness + loopback: `0..7` = `uio[7:0]`, `8..12` = `ui_in[3..7]` (`EXT_TRIG_IN`, `PROTO_IN[3:0]`), `13` = `peer_core_tx` (internal loopback), `14..15` = `1'b0` (reserved).
- **Signed-Trim Edge CDR (`>= ±2.5%` Skew Tolerance):** Defining sub-bit landmarks from `eff_bit_clks = max(1, BIT_CLKS)`: `Q1 = eff_bit_clks >> 2`, `MID = eff_bit_clks >> 1`, `Q3 = MID + Q1`, `IDLE_TH = min(65535, eff_bit_clks + Q1)`, `in_mid_win = (rx_phase_cnt > Q1) && (rx_phase_cnt <= Q3)`, and `rx_is_idle = (rx_phase_cnt >= IDLE_TH)`. Edge detector arming flop `rx_cdr_armed_q` resets to `0` on `!rst_n` or `sw_rst`; while `ena == 1`, it updates `prev_rx_wire_q <= rx_wire_filt` and `rx_cdr_armed_q <= !plse_cfg_wr_pulse` when `core_en == 1` (and clears `rx_cdr_armed_q <= 0` when `!core_en`). Raw edge signals are `rx_rise = rx_cdr_armed_q && !prev_rx_wire_q && rx_wire_filt`, `rx_fall = rx_cdr_armed_q && prev_rx_wire_q && !rx_wire_filt`, and `rx_any = rx_cdr_armed_q && (prev_rx_wire_q != rx_wire_filt)`.

  **`PLSE_CFG[11:10]` (`cdr_edge_mode[1:0]`) Exact 2-Bit Encoding:**

  | `cdr_edge_mode[11:10]` | Raw Edge | Qualification & `rx_phase_cnt` Reload (`half_bit_en = 0`) | Qualification & `rx_phase_cnt` Reload (`half_bit_en = 1`) | Intended Line Code |
  | :---: | :---: | :--- | :--- | :--- |
  | `2'b00` | `rx_any` | Unblanked `rx_any`; `rx_phase_cnt <= 1` | **Mid-bit lock (boundary-blanked):** `rx_any && (in_mid_win \|\| rx_is_idle)`; `rx_phase_cnt <= MID + 1` | IEEE / Thomas Manchester (e.g., 10BASE-T), NRZ/NRZI |
  | `2'b01` | `rx_rise` | Unblanked `rx_rise`; `rx_phase_cnt <= 1` | **Mid-bit lock (boundary-blanked):** `rx_rise && (in_mid_win \|\| rx_is_idle)`; `rx_phase_cnt <= MID + 1` | Rising-edge sync |
  | `2'b10` | `rx_fall` | Unblanked `rx_fall`; `rx_phase_cnt <= 1` | **Mid-bit lock (boundary-blanked):** `rx_fall && (in_mid_win \|\| rx_is_idle)`; `rx_phase_cnt <= MID + 1` | Falling-edge sync (e.g., UART start) |
  | `2'b11` | `rx_any` | Unblanked `rx_any`; `rx_phase_cnt <= 1` | **Optional mid-bit blanking (boundary lock):** `rx_any && (!in_mid_win \|\| rx_is_idle)`; `rx_phase_cnt <= 1` | Diff Manchester / BMC (always transitions at bit boundary) |

  When `core_en && (rx_fsm_en || cdr_en)`, `rx_phase_cnt` updates each cycle in priority order: `SET PLSE[3] = 1` resets `0`; else `cdr_resync_pulse = core_en && cdr_en && cdr_edge_qual` reloads `(half_bit_en && cdr_edge_mode != 2'b11) ? (MID + 1) : 1`; else `rx_sample_en_eff` resets `0`; else if `!rx_is_idle` increments `+1` (saturating at `IDLE_TH`). When `WRAP_TARGET[15]` (`cdr_en = 1`) and `cdr_resync_pulse` fires, `pe_core` reloads `div_cnt` using:
  $$\text{cdr\_reload} = \text{clamp}\Big(\lfloor \text{DIV\_INT} / 2 \rfloor + \text{sign\_ext}_7(\text{cdr\_phase\_offs}),\; 1,\; \text{DIV\_INT}\Big)$$
  (`div_cnt <= cdr_reload - 1`, updating `last_eff_div` without stepping `frac_accum` and without suppressing a same-cycle `raw_core_clk_en` when `div_cnt == 0`), where `cdr_phase_offs = WRAP_END[15:9]` is a **signed 7-bit trim (`-64..+63`)** around the hardware-computed midpoint. This works uniformly from `DIV_INT = 2` up to `DIV_INT = 65535` (including UART 115200 1× at `DIV_INT = 520` → `260 + trim`). For **60 MHz 10BASE-T Manchester RX** (`DIV_INT = 6`, `BIT_CLKS = 6`), using `cdr_edge_mode = 2'b00`, `half_bit_en = 1`, and `cdr_phase_offs = -1` reloads `div_cnt <= 1` on each mid-bit edge so `IN PINS, 1` samples immediately after `Q3 = 4`, sustaining `>= ±3.0%` clock skew across full `1,526`-byte MTU frames.

### 5.4 Bit-Stuffer/Destuffer, Host-Aligned Universal 1–32b TX + RX CRC & Generic Pattern Match (`T3.3`–`T3.6a`)

- **TX Bit-Stuffer + `plse_hold` (TX-Only):** Configurable `stuff_n ∈ [0..7]` and `stuff_pol` (`0` = ones-only, `1` = identical-polarity); inserts stuff bit autonomously while stalling `pe_core` for 1 bit-time. `plse_hold = core_en && (stuff_launch || (stuff_hold_active && !stuff_done))` (where `bit_at_end = active_tx && (bit_phase_cnt + 1 >= eff_bit_clks)`) is **strictly TX-only** (RX `bit_valid == 0` and RX destuffing never assert `plse_hold`, never stall non-`IN PINS, 1` instructions, and never suppress Side-Set) and is evaluated **strictly first** on `raw_core_clk_en` (ahead of `delay_cnt`, `exec_pending`, `act_parity`, and `act_brkpt`; see §7.4.3).
  - **TX Run-Length Rules (`accept_en && !accept_is_stuffed && stuff_n != 0`):**
    - `stuff_pol = 0` (ones-only; e.g., USB `stuff_n = 6`, HDLC `stuff_n = 5`): on `accept_bit == 1`, tests `(stuff_cnt + 1) >= stuff_n` (so `stuff_n = 1, stuff_pol = 0` stuffs `0` after every `1`); on `accept_bit == 0`, resets `stuff_cnt <= 0`.
    - `stuff_pol = 1` (identical-polarity; e.g., CAN `stuff_n = 5`): `stuff_cnt == 0 || accept_bit != last_bit` unconditionally loads `stuff_cnt <= 1, last_bit <= accept_bit` **without** testing `>= stuff_n`, and only `stuff_cnt != 0 && accept_bit == last_bit` tests `(stuff_cnt + 1) >= stuff_n` (so `stuff_n = 1, stuff_pol = 1` acts as effective run-length `2` symmetrically on both TX and RX; standard protocols CAN `stuff_n = 5, stuff_pol = 1` and USB `stuff_n = 6, stuff_pol = 0` are unaffected).
  - **Arming-Time State Commit (`DIV_INT < BIT_CLKS` Overlap):** At the arming `OUT PINS` cycle (`(stuff_cnt + 1) >= stuff_n` and `!skip_stuff_eff`), `pe_plse` immediately latches `stuffed_bit_val <= (stuff_pol ? ~accept_bit : 0)`, sets `stuffed_pending <= 1`, and commits the post-stuff state (`stuff_cnt <= (stuff_pol ? 1 : 0)`, and `last_bit <= ~accept_bit` when `stuff_pol == 1`). When `stuff_launch` later fires at `bit_at_end`, it clears `stuffed_pending <= 0`, sets `stuff_hold_active <= 1`, and emits the latched `stuffed_bit_val` without overwriting `stuff_cnt` or `last_bit`. Under valid protocol timing (`DIV_INT >= BIT_CLKS`), arming-time and launch-time commits are identical; if `DIV_INT < BIT_CLKS` allows an overlapping `OUT PINS` while `stuffed_pending == 1`, that `OUT PINS` resets `bit_phase_cnt <= 0` and advances `stuff_cnt`/`last_bit` relative to the already-committed post-stuff state (keeping `stuffed_pending == 1` unless cleared by `skip_stuff_eff` or TX reset/bypass) until `bit_at_end` launches the latched `stuffed_bit_val`.
- **RX Bit-Destuffer & `IN PINS, 1` / `bit_valid` Handshake:**
  - **Interception Scope:** U-PLSE RX (`plse_rx_en = rx_fsm_en || rx_destuff_en`) intercepts **only `IN PINS, 1`** (`op = 0010, src = 000, eff_in_c = 1`, asserting `rx_sample_en = 1`). Multi-bit `IN PINS, 2..16` and non-`PINS` `IN` ops bypass U-PLSE RX completely.
  - **Sub-Bit Sampling & Validity:** When `rx_fsm_en == 1`, `rx_h1_q`, `rx_mid_q`, and `rx_h2_q` capture `rx_wire_filt` (from `rx_pin_sel`) at `rx_phase_cnt == Q1`, `MID`, and `Q3` with same-cycle feedthrough (`eff_rx_h1/h2`; `eff_rx_mid = (cdr_en && !half_bit_en) ? rx_wire_filt : ((rx_phase_cnt == MID) ? rx_wire_filt : rx_mid_q)`). `rx_pre_bit = rx_fsm_en ? rx_lut_entry[2] : ((in_base < 24) ? pin_in_filt[in_base] : 0)` (note `rx_pin_sel` is used when `rx_fsm_en == 1` vs `PIN_BASE.in_base` when `rx_fsm_en == 0`), `rx_pre_valid = rx_fsm_en ? rx_lut_entry[3] : 1`, `destuff_active = rx_destuff_en && (stuff_n != 0)`, and `rx_valid_out = (destuff_active && rx_expect_stuff) ? 0 : rx_pre_valid`.
  - **Cycle-Level `IN PINS, 1` Handshake (`rx_push_blk = autopush && isr_full_thresh && rx_fifo_full`):**
    - When `plse_rx_en == 1 && rx_valid_out == 0`: `pe_core` skips `ISR` shift and `autopush` **without stalling** (`next_stalled = 0`, `c*_stall = 0`, Side-Set/delay/PC advance proceed normally even when `rx_push_blk == 1`). `pe_plse` executes `rx_sample_en_eff = rx_sample_en && (!rx_push_blk || !rx_valid_out) = 1` (advancing `rx_fsm_state`, latching `line_err`, and stepping the destuffer when `destuff_active && rx_pre_valid`) while skipping RX CRC (`rx_crc_sample_en = rx_sample_en && !rx_push_blk && rx_valid_out = 0`).
    - When `plse_rx_en == 0 || rx_valid_out == 1`: if `rx_push_blk == 1`, `pe_core` stalls (`next_stalled = 1`) and `pe_plse` suppresses both `rx_sample_en_eff` and `rx_crc_sample_en`; otherwise `rx_bit_out` shifts/autopushes into `ISR`/`RX_FIFO` and steps RX CRC when `crc_dir == 1 && next_crc_en == 1`.
  - **Destuffer Run-Length Tracking & 1-Cycle Registered Error Latency:** On `rx_sample_en_eff && destuff_active && rx_pre_valid`: if `rx_expect_stuff == 1`, checks `rx_pre_bit != rx_expect_val` (latching `rx_stuff_err_q <= 1`), clears `rx_expect_stuff <= 0`, and sets `rx_stuff_cnt = 0` (`stuff_pol = 0`) or `rx_stuff_cnt = 1, rx_last_bit = rx_pre_bit` (`stuff_pol = 1`, where the stuff bit starts the next run). If `rx_expect_stuff == 0`, counts consecutive `1`s (`stuff_pol = 0`, arming `rx_expect_stuff = 1, rx_expect_val = 0, rx_stuff_cnt = 0` at `(rx_stuff_cnt + 1) >= stuff_n`) or identical polarity (`stuff_pol = 1`, symmetric with TX: `rx_stuff_cnt == 0 || rx_pre_bit != rx_last_bit` unconditionally loads `rx_stuff_cnt <= 1, rx_last_bit <= rx_pre_bit` without testing `>= stuff_n`, making `stuff_n = 1, stuff_pol = 1` effective run-length `2`; only `rx_stuff_cnt != 0 && rx_pre_bit == rx_last_bit` tests `(rx_stuff_cnt + 1) >= stuff_n` to arm `rx_expect_stuff = 1, rx_expect_val = rx_pre_bit ^ 1, rx_stuff_cnt = 0`). Both sticky `rx_stuff_err_q` (`C*_DBG_STATUS[10]`) and `rx_line_err_q` (`C*_DBG_STATUS[11]`) are **registered flip-flops** updated at `posedge T` of the `IN PINS, 1` cycle `T` and visible starting **`Cycle T+1`** (cleared on `!rst_n`, `sw_rst`, `PLSE_CFG` write, or `SET PLSE[3] = 1`).
- **2..5-Stage Digital Deglitch Filter (`PLSE_FILT[2:0]`) & `WAIT EXT_TRIG` Bypass:**
  - **Filtered Pin Subset & State:** `pe_plse` filters strictly the **13 protocol input pins** `pin_in_raw[7:0]` (`uio[7:0]`) and `pin_in_raw[23:19]` (`ui_in[7:3]`); bits `[18:8]` (`uo_out[7:0]` and `ui_in[2:0]`) always pass through unfiltered (`pin_in_filt[18:8] = pin_in_raw[18:8]`). For each filtered pin `p`, `pe_plse` stores a 4-bit shift history `hist[3:0]` (`h0 = hist[0]` at `T-1`, ..., `h3 = hist[3]` at `T-4`) and a 1-bit previous output `prev_filt_q`, all reset to `0` on `!rst_n` or `sw_rst` and updated on every active `ena && core_en` clock (`hist <= {hist[2:0], raw}`, `prev_filt_q <= next_filt`, even when `deglitch_en == 0`; frozen when `core_en == 0`).
  - **Combinational Depth Equations (`0` extra registered cycles; `pin_in_filt[p] = deglitch_en ? next_filt[p] : raw`):**
    - `depth = 2'b00` (`2` stages): 2-tap unanimous hysteresis — `(raw & h0) | ((raw | h0) & prev_filt_q)` (holds `prev_filt_q` when `raw != h0`).
    - `depth = 2'b01` (`3` stages): 3-tap majority — `popcount(raw, h0, h1) >= 2`.
    - `depth = 2'b10` (`4` stages): 4-tap `>= 3` threshold — `popcount(raw, h0, h1, h2) >= 3` (`2/4` tie outputs `0`, no hysteresis).
    - `depth = 2'b11` (`5` stages): 5-tap majority — `popcount(raw, h0, h1, h2, h3) >= 3`.
  - **`WAIT EXT_TRIG` Bypass:** `WAIT` with `src = 3'b011` (`EXT_TRIG`) reads 2-FF synchronized, **unfiltered** `ui_in_sync1[3]` directly from `pe_crossbar` (bypassing `PLSE_FILT` deglitch and `LOOPBACK_01/10`), whereas `WAIT GPIO 19`, `WAIT IN_PIN`, `MOV/IN PINS`, `JMP PIN`, `CDR_SYNC`, `PLSE_PAT_MATCH`, and `rx_pin_sel` observe `pin_in_filt`.
- **Symmetric TX + RX Hardware 1–32-Bit Host-Aligned CRC (`v3.6-min`, see §7.5):** Width-agnostic host-aligned 32-bit CRC engine with programmable 32-bit poly/seed, reflection, TX optional `crc_xorout_inv`, and per-core 3-bit `PLSE_CRC_CTRL[2:0]` RX expected residue preset LUT (`000=0x0000_0000`, `001=0x0000_0006`, `010=0x0000_B001`, `011=0x0000_F0B8`, `100=0xDEBB_20E3`; plus `SET PLSE[4]` `rx_crc_inv` for zero-residue verification of arbitrary custom inverted-FCS CRCs). **Subtlety — unseen non-zero residues:** protocols requiring any other non-zero RX check residue (not reducible to `0x0` via `rx_crc_inv`) compare `CRC_LO`/`CRC_HI` (`MOV dst, CRC_LO`/`CRC_HI` or Host SPI `PLSE_CRC_VAL`) in `.pasm` firmware rather than relying on the hardware `crc_mismatch_q` flag (`C*_DBG_STATUS[15]` / `SYS_STATUS[15]` / `c*_err_byte[6]`).
- **Generic Crossbar & Pattern Match (`T3.4a`):** Purges any remaining hardcoded `OD_I2C`/`OD_CAN` or fixed `uio[2:3]` `SE0_DETECT` shortcuts in favor of `XBAR_OD_MASK[7:0]` and `PLSE_PAT_MATCH` (`PLSE_FILT.pat_en && (mask != 8'h00) && ((pin_in_filt[7:0] & mask) == (val & mask))`).

### 5.5 Deterministic Fault & Margin-Stress Injector (`FAULT_CFG` & `INJ_CTRL`)

To keep 60 MHz pad-boundary timing clean without hurting normal protocol latency:
- **Core Deterministic Fault Triggers (`FAULT_CFG[6:5]` `fault_mode`):** `00=none, 01=invert_1_bit, 10=skip_1_stuff_bit, 11=corrupt_crc`, armed by one-shot `FAULT_CFG[7]` (`arm` matching saturating 8-bit `tx_bit_idx_q == bit_idx`, reset to `0` on `FAULT_CFG` write, `sw_rst`, or `INJ_CTRL cmd=000/001`), inline per-instruction `FAULT_ARM` tag (`[25]` applied directly to that `OUT PINS` instruction), or `INJ_CTRL`:
  - `000=disarm` (clears arm, `tx_bit_idx`, and pending flip/skip triggers),
  - `001=arm_1shot` (re-arms `FAULT_CFG` and resets `tx_bit_idx` without SPI rewrite),
  - `010=rsv` (no-op; 16-tap TX delay cut),
  - `011=flip_next_bit` (one-shot bit inversion on the next `OUT PINS` TX bit, working across both 4-state TX FSM and raw PIO paths).
- **Exact Trigger & Pipeline Contract:** `tx_bit_idx_q` increments saturating (`max 255`) once per non-stalled `OUT PINS` emission (`tx_bit_valid`, unaffected by autonomous stuffed bits). `corrupt_crc` flips `next_crc_val[0]` (`^ 32'd1`) when `!crc_dir`; `invert_1_bit` / `flip_next_bit` flips the outgoing TX bit cleanly after CRC and bit-stuffing run-length counting; `skip_1_stuff_bit` suppresses the next/current hardware bit-stuff insertion and resets `stuff_cnt = 0` so peer RX flags `stuff_err`.
- **Software-Timed Edge/Margin Sweeps & Inline `REPLAY` Jamming:** `TIME` absolute deadlines, `DIV_INT` / `DIV_FRAC` / `C*_PLSE_BIT_CLKS` stepping, and `pe_trace` `REPLAY` mode with `WIRE_MEM_CFG.replay_fuzz_en` provide deterministic sub-bit phase stress and inline jamming without crossbar delay-line muxes.
- **Permanent Red-Line Cut (16-Tap Crossbar Delay Pipe Removed):** Heavy 16-tap crossbar TX delay-line muxes (`+150` FFs / `+1,150` cells pad-boundary timing hazard) are **permanently cut** per the v3.5 Red-Line Cut List; `FAULT_CFG[4:0]` reads back `0` and `INJ_CTRL` `cmd=010` is a reserved no-op.

---

## 6. U-PLSE v3.6 "Closed-Loop Silicon Protocol Adjudicator" Subsystems

### 6.1 Upgrade #1 — Tri-Modal 2 KB Wire Memory (`src/pe_trace.sv` on `u_sram_trace`, `~+950` cells over base LA)

Backed by the already-placed 3rd `RM_IHPSG13_1P_512x32_c2_bm_bist` macro (`u_sram_trace`, `512 × 32b = 2,048 bytes`), `pe_trace.sv` **MUST** drive all SRAM ports (`A_ADDR`, `A_DIN`, `A_WEN`, `A_REN`, `A_MEN`) strictly from flip-flops (`T2.6` Invariant #4), capture `A_DOUT` strictly into near-macro flip-flops (`trace_rd_buf_q` or 2-word `skid_buf_q[0:1]`), and operate as a single-owner **Tri-Modal Wire Memory** selected by `WIRE_MEM_CFG.mode[1:0]` (`0x05`, stored/read masked with `16'hFF1F`; `[5]=hw_clear_go` W1P):

1. **`2'b00` `CAPTURE` (16-Pin 60 MHz RLE Logic Analyzer):**
   - **Strict 16-Pin Harness Tap (`trace_bus[15:0]`):** `{uo_out[7:2], ui_in_sync1[5:4], uio_in_sync1[7:0]}` — matches `TRACE_TRIG_MASK[15:0]` and `TRACE_TRIG_VAL[15:0]` 1-to-1.
   - **32-Bit RLE Trace Record:** `{trig_src[1:0], delta_cycles[13:0], trace_bus[15:0]}` (`16.67 ns` resolution, `273.05 µs` max single run = `16,383` clocks, **`139.80 ms`** max total capture window = `512 × 273.05 µs`). `trig_src[1:0]` (priority `01 > 10 > 00 > 11`): `01=Core0_TRACE_MARK`, `10=Core1_TRACE_MARK`, `00=pin_change_or_trig` (includes `trig_fires`), `11=delta_overflow`.
   - **Active Gate & Trigger Modes (`cap_active = TRACE_CTRL[0] && (WIRE_MEM_CFG[1:0] == 2'b00) && !la_full && !hw_clear_busy && (mode == prev_mode_q)`):** `TRACE_TRIG` (`4'b1100`: `00=emit_marker, 01=arm_la, 10=trigger_now, 11=stop_la`) and `@TRACE` (`[26]`) act **only when `cap_active == 1`** (`Core 0` priority on simultaneous control commands; `01`/`10` markers OR'd with `Core 0` priority). `stop_la` immediately sets `la_full <= 1, la_armed <= 0`; `arm_la` (or writing `TRACE_CTRL` with `TRACE_CTRL[1]==1` and `!TRACE_CTRL[2]`) updates `la_armed <= 1` at `posedge T` (visible `T+1`) if `!la_triggered && !la_full`, and `trig_fires` clears `la_armed <= 0`. Evaluating `pat_match = (TRACE_TRIG_MASK != 16'd0) && ((trace_bus & TRACE_TRIG_MASK) == (TRACE_TRIG_VAL & TRACE_TRIG_MASK))`: `trig_mode == 2'b00` triggers immediately when `!wrap_en` or on `pat_match`/`marker`/`trigger_now`/`ext_freeze_la` when `wrap_en == 1`; `2'b01` triggers on `(la_armed && pat_match) || trigger_now || ext_freeze_la`; `2'b10` on `marker || trigger_now || ext_freeze_la`; `2'b11` on either.
   - **Linear / Circular Capture & `hw_clear_go`:** While `(wrap_en || la_triggered || trig_fires)`, `pe_trace` logs an RLE entry whenever `(!seen_baseline) || trig_fires || marker || (trace_bus != prev_bus_q) || (delta_cnt_q == 14'h3FFF)`, resetting `delta_cnt_q <= 0` and incrementing `wr_ptr <= wr_ptr + 9'd1` (setting `la_wrapped <= 1` on `511 -> 0`). With `wrap_en == 0`, writing `wr_ptr == 511` freezes (`la_full <= 1`). With `wrap_en == 1`, `trig_fires` latches `la_triggered <= 1` and records `WIRE_MEM_CFG.post_trig_cnt[15:8]` (`0..255`) additional entries before asserting `la_full <= 1` (`0` freezes on the trigger entry itself). Disabling `TRACE_CTRL[0]` resets `seen_baseline`/`delta_cnt_q` while preserving `wr_ptr/full/wrapped/armed/triggered`; `TRACE_CTRL[2]` (`clr` W1P) clears them all. Writing `WIRE_MEM_CFG[5] = 1` (`hw_clear_go`, W1P, accepted when `!((TRACE_CTRL[0] && !la_full) || hw_clear_busy)`) runs a **513-cycle wipe** (`0..511` SRAM writes + 1 commit cycle, `TRACE_STATUS[13] = hw_clear_busy = 1`) zeroing `u_sram_trace[0..511]` and `trace_rd_buf_q` and clearing capture status flags.
2. **`2'b01` `REPLAY` (Autonomous 60 MHz Arbitrary Waveform / Jamming Engine):**
   - Uses a **2-word FF-buffered prefetch skid FIFO + active word register** (`skid_occ_q + rd_dst_skid_q + rd_dst_skid_s1_q <= 2`, shared with `STREAM_TX`): `Cycle C0` (`en=1` seen) launches `SRAM[0]`; `Cycle C1` launches `SRAM[1]`; `posedge C2` latches `SRAM[0]` into `replay_oe_q`/`replay_val_q`/`rpl_hold_cnt_q` (`replay_drv_en_q=1`), driving `pe_crossbar` from `Cycle C3` for `delta_cycles + 1` external `uio` clocks per record (sustained **`60 MHz` `0`-bubble** back-to-back switching across records, even at `delta=0`) across `eff_len` words (`512` if `STREAM_LEN[9:0] == 0 || STREAM_LEN[9:0] >= 512`, else `STREAM_LEN[9:0]` `1..511`) formatted `{tag[1:0], delta_cycles[13:0], replay_oe[7:0], replay_val[7:0]}`. (`pe_crossbar` muxes `replay_uio_oe`/`replay_uio_out` onto `uio[7:0]` whenever `replay_drv_en_q && TRACE_CTRL[0] && mode==2'b01 && !la_full && !hw_clear_busy`, prior to `XBAR_OD_MASK` and `BYPASS_PADS`.)
   - Supports continuous `WIRE_MEM_CFG.replay_loop` (`[3]`, setting `la_wrapped <= 1` on wrapping past record `eff_len - 1`) and `WIRE_MEM_CFG.replay_fuzz_en` (`[4]`, perturbing `val ^= (8'h01 << prng[2:0])` when `prng[7:4] == 4'hF` and adjusting `delta` by `-1/+1` when `prng[11:9] == 3'b100 / 3'b101`, `prng` supplied by `pe_prng` in `T3.4d` or `32'd0` before `T3.4d`). When `!replay_loop`, completing the final record sets `la_full <= 1` and releases `replay_drv_en_q <= 0`. `wr_ptr` increments each time a record loads into `replay_*_q` (`wrapped=1` on `511 -> 0` or `replay_loop` wrap).
3. **`2'b10` `STREAM_TX` / `2'b11` `STREAM_RX` (2 KB High-Speed 60 MHz Packet Buffer):**
   - In `STREAM_TX` (`2'b10`), unpacks `eff_len` (`512` if `STREAM_LEN[9:0]==0 || >=512`, else `1..511`) 32-bit SRAM words (`{halfword_hi[15:0], halfword_lo[15:0]}` little-endian, `STREAM_LEN[10]=odd_halfword_last` dropping the last word's upper halfword) from the active word register (`posedge C2` captures `SRAM[0]` -> pushes start on `Cycle C3`) directly into Core `WIRE_MEM_CFG[2]`'s `TX_FIFO` whenever `!tx_fifo_full && !host_tx_push && !chain_rx_push` (`chain_rx > host_tx > stream_tx`, 1 halfword/clk when room permits), incrementing `wr_ptr` per completed 32-bit word (`wrapped=1` on `511 -> 0`) and asserting `la_full <= 1` when the final halfword commits.
   - In `STREAM_RX` (`2'b11`), pops 16-bit words starting immediately (`Cycle C0`+) from Core `WIRE_MEM_CFG[2]`'s `RX_FIFO` whenever `!rx_fifo_empty && !host_rx_pop` (`host_rx_pop > stream_rx_pop`), packing low/high pairs (`{16'd0, lo}` if `odd_halfword_last` on final word) into `u_sram_trace[0..eff_len-1]`, incrementing `wr_ptr` per issued 32-bit SRAM write (`wrapped=1` on `511 -> 0`), and asserting `la_full <= 1` upon issuing the last write. Both modes reset internal word/skid counters cleanly whenever `!TRACE_CTRL[0] || la_full || hw_clear_busy`.
4. **Backward-Compatible Host SRAM Access & Strict Single-Port Mutex:**
   - Register `0x0B` (`TRACE_DATA`, formerly `TRACE_RD_DATA`) is **32-bit `R/W`**, reading/writing `u_sram_trace[TRACE_RD_ADDR[8:0]]` and auto-incrementing `TRACE_RD_ADDR`.
   - `CMD 10` burst SRAM write uses `ADDR[5:4]`: `2'b00` (`0x00`) = Core 0 IMEM, `2'b10` (`0x20`) = Core 1 IMEM, `2'b01` (`0x10`) = `u_sram_trace` starting at `TRACE_RD_ADDR[8:0]`.
   - **Single-Port Mutex:** `pe_trace` owns `u_sram_trace` exclusively whenever `trace_busy = (TRACE_CTRL.en && !la_full) || hw_clear_busy`. Any Host read (`0x0B` or `CMD 11 ADDR[1:0]=10`) while `trace_busy` returns deterministic sentinel **`32'hDEAD_BEEF`** without modifying `u_sram_trace` or `TRACE_RD_ADDR`, and any Host write (`0x0B` or `CMD 10 0x10`) is dropped without incrementing `TRACE_RD_ADDR`. When `!trace_busy`, any `TRACE_RD_ADDR` write, `0x0B` R/W, `CMD 10 0x10` write, or `CMD 11(10)` pop leaves `trace_rd_buf_q` pre-synced with `u_sram_trace[TRACE_RD_ADDR]`.

### 6.2 Upgrade #2 — 2-Rule × 5-Type On-Chip Hardware Temporal Assertion & `EQUIV` Miter Monitor (`src/pe_assert.sv`, `~+700` cells)

`pe_assert.sv` adjudicates live protocol correctness on-chip at **`60.0 MHz`**, observing **strictly** the unified already-registered crossbar internal bus `assert_bus[15:0] = trace_bus[15:0]` (`{uo_out[7:2], ui_in_sync1[5:4], uio_in_sync1[7:0]}`, see §7.5), registered peer-core outputs (`c0_eff_reg_val[15:0]`, `c1_eff_reg_val[15:0]`), and registered status/error bytes (`c*_err_byte = {1'b0, c*_crc_mismatch, c*_fetch_stall, c*_rx_ovf, c*_sram_parity_err, c*_line_err, c*_stuff_err, c*_brkpt_hit}`, where bit `[7]` is `1'b0` in `v3.6-min` and bits `[6:0]` match `C*_DBG_STATUS[15:9]`) — zero combinational taps into `c*_next_*`. Freezes completely when `ena == 0`. Two independently programmable rule slots (`ASSERT_IDX[0] = 0..1`, `ASSERT_IDX[1]` reserved `0`, enabled via `ASSERT_CTRL[1:0]`; scaled from `4 -> 2` slots per the pre-approved `T3.5` congestion fallback while retaining all 5 rule types) each store `sel_cfg_q[i]` (write/read mask `32'hFFFF_FFF7`, reserved `[3]` reads `0`, reset `0`), `thresh_q[i]` (`32'd0` reset), and runtime state (`armed_q[i]`, `cnt_q[i][15:0]`, `prev_valid_q[i]`, `prev_a_q[i]`, `prev_b_q[i]`, `miter_pipe_q[i][2:0]`). Whenever `ena && !rule_en[i]`, rule `i` cannot fire and clears its runtime state on active cycles.

Each rule selects one of **5 hardware rule types** (`ASSERT_SEL_CFG[2:0]`, with `3'b101..3'b111` reserved/never firing/`active_armed=0`):

1. **`3'b000` `FORBID_STATE`:** `slice = opt[3] ? assert_bus[15:8] : assert_bus[7:0]`; `match = (mask != 8'h00) && ((slice & mask) == (val & mask))`; `eff_t = (thresh_lo == 16'd0) ? 16'd1 : thresh_lo`. When `match`: `next_cnt = sat_inc16(cnt_q)` (`cnt_q == 16'hFFFF ? 16'hFFFF : cnt_q + 16'd1`); fires **once** per episode on threshold crossing `(cnt_q < eff_t) && (next_cnt == eff_t)` with `delta = min(eff_t, 14'h3FFF)`; updates `cnt_q <= next_cnt; armed_q <= 1`. When `!match`: clears `cnt_q <= 0; armed_q <= 0`. `active_armed = armed_q`.
2. **`3'b001` `PULSE_WINDOW`:** `act = opt[0] ? assert_bus[pin_a] : ~assert_bus[pin_a]`. If `!armed_q`: on rising active edge `prev_valid_q && act && !prev_a_q`, starts pulse (`armed_q <= 1, cnt_q <= 16'd1, prev_b_q <= 0`). If `armed_q` and `act`: `next_cnt = sat_inc16(cnt_q)`; if `(thresh_hi != 16'd0) && !prev_b_q && (next_cnt > thresh_hi)`, fires max-width violation (`delta = min(next_cnt, 14'h3FFF)`, `prev_b_q <= 1`); updates `cnt_q <= next_cnt`. If `armed_q` and `!act` (pulse ended): if `!prev_b_q && (cnt_q < thresh_lo)`, fires min-width violation (`delta = min(cnt_q, 14'h3FFF)`); clears `armed_q <= 0; cnt_q <= 0; prev_b_q <= 0`. Always updates `prev_a_q <= act; prev_valid_q <= 1`. `active_armed = armed_q`.
3. **`3'b010` `DEADLINE_REQ_ACK`:** `sig_a = assert_bus[pin_a]`, `sig_b = assert_bus[pin_b]`. Event decoder (`opt[1:0]` for A, `opt[3:2]` for B): `00`=falling (`prev_valid_q && prev && !sig`), `01`=rising (`prev_valid_q && !prev && sig`), `10`=low (`!sig`), `11`=high (`sig`). `eff_dl = (thresh_lo == 16'd0) ? 16'd1 : thresh_lo`. If `!armed_q`: if `evt_a && !evt_b`, arms (`armed_q <= 1, cnt_q <= 0`). If `armed_q`: if `evt_b`, disarms cleanly (`armed_q <= 0, cnt_q <= 0`); else `next_cnt = cnt_q + 16'd1`, firing timeout if `next_cnt >= eff_dl` (`delta = min(next_cnt, 14'h3FFF)`, `armed_q <= 0, cnt_q <= 0`), else `cnt_q <= next_cnt`. Always updates `prev_a_q <= sig_a; prev_b_q <= sig_b; prev_valid_q <= 1`. `active_armed = armed_q`.
4. **`3'b011` `PHY_ERR_TRAP`:** `err_byte = (opt[1:0] == 2'b00) ? c0_err_byte : (opt[1:0] == 2'b01) ? c1_err_byte : (opt[1:0] == 2'b10) ? (c0_err_byte | c1_err_byte) : 8'h00`. `err_match = opt[2] ? ((mask != 8'h00) && ((err_byte & mask) == (val & mask))) : ((err_byte & mask) != 8'h00)`. Fires on rising edge `err_match && !prev_a_q` (`delta = 14'd0`); updates `prev_a_q <= err_match`. `active_armed = rule_en[i]`.
5. **`3'b100` `EQUIV_MITER`:** `dut_bit = assert_bus[pin_a]`; `ref_bit = opt[2] ? c1_eff_reg_val[pin_b] : c0_eff_reg_val[pin_b]`; `align = opt[1:0]` (`0..3`); `aligned_ref = (align == 0) ? ref_bit : miter_pipe_q[align - 1]`; `primed = (cnt_q >= {14'd0, align})`. Qualification: `qual_lvl = (mask == 8'h00) ? 1'b1 : ((assert_bus[7:0] & mask) == (val & mask))`; `qual = opt[3] ? (prev_valid_q && qual_lvl && !prev_b_q) : qual_lvl`. `miter_hit = primed && qual && (dut_bit != aligned_ref)`; fires on rising edge `miter_hit && !prev_a_q` (`delta = min(cnt_q, 14'h3FFF)`). Updates `miter_pipe_q <= {miter_pipe_q[1:0], ref_bit}; prev_a_q <= miter_hit; prev_b_q <= qual_lvl; prev_valid_q <= 1; cnt_q <= sat_inc16(cnt_q)`. `active_armed = rule_en[i] && primed`.

- **Hit Actions, Sticky/Count Clear & Exact Crossbar/Trace Timing:**
  - `ASSERT_STATUS[1:0]` (`rule_fired_sticky`, W1C; `[3:2]` reserved `0`): simultaneous new `rule_fire[i]` wins over W1C on bit `i`.
  - `ASSERT_STATUS[5:4]` (`active_armed`, RO; `[7:6]` reserved `0`).
  - `ASSERT_STATUS[15:8]` (`total_violation_count`, saturating `0..255`): increments by popcount of `rule_fire[1:0]`; cleared to `0` on `!rst_n`, `(core0_sw_rst && core1_sw_rst)`, or Host SPI write to `ASSERT_STATUS` with `wdata[15:8] == 8'hFF` (clear takes priority over same-cycle new fire).
  - `ASSERT_LOG` (`0x3B`, RO, reset `32'd0`): latches `{assert_bus[15:0], delta_cycles[13:0], 1'b0, rule_id[0]}` (`[0]=rule_id` `0..1`, `[1]=rsv(0)`, priority `Rule 0 > Rule 1`) and sets `log_locked_q <= 1` on the first active cycle with `rule_fire != 2'b0`. Unlocks (`log_locked_q <= 0`, preserving `assert_log_q` until next violation) when a Host SPI write to `ASSERT_STATUS` has `wdata[1:0] != 2'b0`, clears all currently latched sticky bits (`(rule_fired_sticky_q & ~wdata[1:0]) == 2'b0`), and `rule_fire == 2'b0`.
  - `assert_freeze_la = |(rule_fire[1:0] & ASSERT_CTRL[5:4])` drives `u_pe_trace.ext_freeze_la` combinationally on Cycle `T` (so `pe_trace` triggers on the violating Cycle `T`).
  - `assert_irq_out = |(rule_fired_sticky_q[1:0] & ASSERT_CTRL[9:8])` (pre-edge sticky level) is OR'd into `u_crossbar.alert_irq` alongside `c0_brkpt_hit | c1_brkpt_hit | trace_full` -> registered `STATUS_IRQ` (`uo_out[1]`).
  - `assert_ext_trig_mask[5:0] = (|(rule_fire[1:0] & ASSERT_CTRL[13:12]) && (ASSERT_IDX[5:2] <= 4'd5)) ? (6'd1 << ASSERT_IDX[5:2]) : 6'd0` is OR'd onto `next_uo_out_hi[7:2]` in `pe_crossbar.sv` **before** `BYPASS_PADS` (`xbar_ctrl[3]`), yielding a registered 1-cycle active-high pulse on `uo_out[2 + ASSERT_IDX[5:2]]` starting at `Cycle T+1` (suppressed to `0` when `BYPASS_PADS == 1`).
  - **Adjudication Reflex Model (Hardware vs. Firmware):** In frozen `v3.6-min` (`ASSERT_CTRL` mask `16'h3333`), `pe_assert` provides **single-cycle hardware** `freeze_la` (Cycle `T`), registered `STATUS_IRQ` (`uo_out[1]`, Cycle `T+1`), and registered `PROTO_OUT` scope trigger pulse (Cycle `T+1`). Closed-loop wire response runs via firmware polling internal registered `STATUS_IRQ` (`ext_bus[9]`) with zero pad round-trip (`33.33 ns` / `2` cycles when a dedicated supervisor core polls at `DIV_INT=1`, `WAIT 1 GPIO 9`, `deglitch_en=0`; higher when time-shared with protocol loops or `DIV_INT > 1`). Dedicated hardware reflex wires were cut in `BUG-43` for routing closure.

### 6.3 Upgrade #3 — 32-Bit Galois LFSR PRNG (`src/pe_prng.sv`, `~+140` cells)

- **Polynomial, Exact Step & Non-Zero Guard:** 32-bit maximal-length right-shift Galois LFSR implementing primitive `x^32 + x^22 + x^2 + x + 1` (period `2^32 - 1`): `lfsr_next = {1'b0, lfsr_q[31:1]} ^ (lfsr_q[0] ? 32'hE000_0200 : 32'd0)`. Resets on hardware `!rst_n` to **`32'hACE1_1337`** (NOT reset by `core*_sw_rst`; freezes on `ena == 0`). Writing `PRNG_SEED` (`0x3D`, 32b LE, combinational strobe on commit Cycle `T`, visible `T+1` per `SPEC-17`) loads `(wdata == 32'd0) ? 32'hACE1_1337 : wdata` and takes priority over `step_en` on the same cycle (proved never-zero by unbounded k-induction).
- **Consumers & Advance Rule:** Host SPI readback of `0x3D` (`PRNG_SEED`) returns pre-edge `lfsr_q[31:0]` **non-destructively** (never advances `lfsr_q`). `step_en = c0_prng_step | c1_prng_step | trace_replay_fuzz_step` advances `lfsr_q <= lfsr_next` by **1 step** at `posedge clk` even if multiple consumers trigger simultaneously (both cores executing `MOV dst, PRNG_LO` on the same cycle observe the same pre-edge `lfsr_q[15:0]`). `pe_trace` asserts `trace_replay_fuzz_step` whenever a record is consumed in `REPLAY` mode with `WIRE_MEM_CFG.replay_fuzz_en == 1` (`rpl_active && replay_fuzz_en && will_consume_stream`); `rpl_fuzz_val` and `rpl_fuzz_delta` sample pre-edge `lfsr_q`.

---

## 7. Crossbar, Zero-Host Bridge, Host SPI CDC & Unified Register Map

### 7.1 Generic Crossbar & External Input CDC (`pe_crossbar.sv`)
- **Mandatory 2-FF External Input Synchronizers:** All asynchronous external protocol inputs (`ui_in[7:3]` and `uio_in[7:0]`) pass through dedicated 2-FF metastability synchronizers (`*_sync[1:0]`) in the `60 MHz` `clk` domain before entering `pe_plse`, `pe_core`, or `pe_trace` (bypassed only when internal `LOOPBACK_01`/`LOOPBACK_10` routes synchronous core outputs internally).
- Glitch-free FF-registered `uo_out[7:2]`, `uio_out[7:0]`, `uio_oe[7:0]` (with `uo_out[0]` `HOST_MISO` driven directly by `pe_host_spi.miso_out_q` without a second register stage, saving `16.67 ns` on reads).
- **`XBAR_OD_MASK[7:0]`:** Per-pin open-drain control across `uio[7:0]` (replaces hardcoded `OD_I2C`/`OD_CAN`).
- **`LOOPBACK_01`, `LOOPBACK_10`, `IRQ_LP`, `BYPASS_PADS`:** Zero-cable internal self-test routing.
- **Zero-Host `chain_out` Bridge (`SYS_CTRL[5:4]`):** Core `PUSH (dir=0, chain=1)` writes directly to the peer core's `TX_FIFO` (whose write port muxes between Host SPI and peer `PUSH`), while `PULL` always pops the core's own `TX_FIFO`—keeping every FIFO strictly single-writer/single-reader.

### 7.2 Host SPI Slave, 2-FF CDC & `ena` Gating (`pe_host_spi.sv`)
- **2-FF Synchronizers & Single-Register MISO:** `ui_in[0]` (`CS_N`), `ui_in[1]` (`SCLK`), and `ui_in[2]` (`MOSI`) pass through dedicated 2-FF synchronizers (`*_sync[1:0]`) before rising/falling `SCLK` edge detection in the `60 MHz` `clk` domain. `HOST_MISO` (`uo_out[0]`) outputs straight from `miso_out_q` (no secondary crossbar flop). All combinational side-effect strobes (`host_tx_push`, `host_rx_pop`, `imem_wr_en`, `core*_sw_rst`) are strictly gated by `ena` so deselection freezes state cleanly.
- **Real-Silicon Max Host SPI Clock ($\le 4.0\text{ MHz}$ recommended / $5.0\text{ MHz}$ max $= f_{\text{clk}} / 12$):** At `5.0 MHz` (`100 ns` half-period), worst-case Mode 0 `SCLK↓ → MISO_valid` (`~5–10 ns` TT input pad+mux + `33.3–50.0 ns` 2-FF sync/detect/latch + `~5–10 ns` TT output pad+mux ≈ `~70 ns`) clears the `SCLK↑` capture edge with `~30 ns` margin (full `512×32` IMEM load = `3.28 ms` @ 5 MHz; `4.10 ms` @ 4 MHz recommended).
- **Single Unified SPI Packet Format (`CMD[7:6] | ADDR[5:0]`):**
  - `CMD 00`: Read Register (1, 2, or 4 bytes little-endian)
  - `CMD 01`: Write Register
  - `CMD 10`: Burst Write `512×32` SRAM (4 bytes/word LE using `ADDR[5:4]`: `2'b00` (`0x00`) = Core 0 IMEM from `CORE0_MEM_ADDR`, `2'b10` (`0x20`) = Core 1 IMEM from `CORE1_MEM_ADDR` — preserving existing `ADDR[5]` encoding — and `2'b01` (`0x10`) = `u_sram_trace` starting at `TRACE_RD_ADDR[8:0]`; `2'b11` reserved)
  - `CMD 11`: Burst Streaming (`ADDR[1:0]=00` Core 0 FIFO, `01` Core 1 FIFO, `10` `u_sram_trace` 32-bit RLE readout)

### 7.3 Unified Collision-Free Register Map (`0x00..0x3F` — All 64 Slots Allocated)

#### Global, Crossbar, Wire Memory, Trace & Debug Registers (`0x00..0x0F`)
| Addr | Name | Width | Access | Exact Bitfields |
| :---: | :--- | :---: | :---: | :--- |
| `0x00` | `SYS_CTRL` | 8b | R/W | `[0]=c0_en, [1]=c1_en, [2]=c0_sw_rst, [3]=c1_sw_rst, [4]=chain_01, [5]=chain_10, [6]=dbg_step_c0, [7]=dbg_step_c1` |
| `0x01` | `SYS_STATUS` | 16b | RO | `[0]=c0_run, [1]=c1_run, [2]=c0_stall, [3]=c1_stall, [5:4]=c0_tx(full,empty), [7:6]=c0_rx(full,empty), [9:8]=c1_tx(full,empty), [11:10]=c1_rx(full,empty), [12]=la_armed, [13]=la_full, [14]=la_wrapped, [15]=any_core_err` *(v3.6: includes `c0/c1_crc_mismatch`)* |
| `0x02` | `IRQ_FLAGS` | 8b | R/W1C | `[7:0]` inter-core / breakpoint IRQ flags (write 1 to clear) |
| `0x03` | `XBAR_CTRL` | 8b | R/W | `[0]=LP01, [1]=LP10, [2]=IRQ_LP, [3]=BYPASS_PADS, [4]=CHAIN_CLR` |
| `0x04` | `XBAR_OD_MASK` | 8b | R/W | `[7:0]` generic open-drain mask across `uio[7:0]` |
| `0x05` | `WIRE_MEM_CFG` | 16b | R/W | *(Replaces retired `XBAR_PIN_MAP`; write/read mask `16'hFF1F`)* `[1:0]=mode` (`00=CAPTURE, 01=REPLAY, 10=STREAM_TX, 11=STREAM_RX`), `[2]=stream_core_sel`, `[3]=replay_loop`, `[4]=replay_fuzz_en`, `[5]=hw_clear_go` (W1P, reads `0`), `[7:6]=rsv(0)`, `[15:8]=post_trig_cnt` |
| `0x06` | `TRACE_CTRL` | 8b | R/W | `[0]=en, [1]=arm, [2]=clr, [3]=wrap_en, [5:4]=trig_mode` |
| `0x07` | `TRACE_STATUS` | 16b | RO | `[8:0]=wr_ptr, [9]=full, [10]=wrapped, [11]=armed, [12]=triggered, [13]=hw_clear_busy, [15:14]=rsv` |
| `0x08` | `TRACE_TRIG_MASK` | 16b | R/W | Pin-change mask across `trace_bus[15:0]` |
| `0x09` | `TRACE_TRIG_VAL` | 16b | R/W | Start-trigger pattern across `trace_bus[15:0]` |
| `0x0A` | `TRACE_RD_ADDR` | 16b | R/W | `[8:0]` Host R/W pointer into `u_sram_trace` (auto-increments on `0x0B` R/W, `CMD 10 0x10`, `CMD 11(10)`) |
| `0x0B` | `TRACE_DATA` | 32b | R/W | *(Upgraded from `TRACE_RD_DATA`)* 32-bit R/W port to `u_sram_trace` (`0xDEAD_BEEF` on read if active) |
| `0x0C` | `C0_DBG_STATUS` | 16b | RO | `[8:0]=c0_pc, [9]=brkpt_hit, [10]=stuff_err, [11]=line_err, [12]=sram_parity_err, [13]=rx_ovf, [14]=fetch_stall, [15]=crc_mismatch` |
| `0x0D` | `C1_DBG_STATUS` | 16b | RO | `[8:0]=c1_pc, [9]=brkpt_hit, [10]=stuff_err, [11]=line_err, [12]=sram_parity_err, [13]=rx_ovf, [14]=fetch_stall, [15]=crc_mismatch` |
| `0x0E` | `CORE0_MEM_ADDR` | 16b | R/W | Core 0 `[8:0]` IMEM / `[4:0]` FSM LUT auto-increment address pointer |
| `0x0F` | `CORE1_MEM_ADDR` | 16b | R/W | Core 1 `[8:0]` IMEM / `[4:0]` FSM LUT auto-increment address pointer |

#### Per-Core Register Banks (`Core 0: 0x10..0x22`, `Core 1: 0x28..0x3A`)
| Offset | C0 / C1 Addr | Name | Width | Access | Description |
| :---: | :---: | :--- | :---: | :---: | :--- |
| `+0x00` | `0x10` / `0x28` | `DIV_INT` | 16b | R/W | Integer clock divider (`>= 1`) |
| `+0x01` | `0x11` / `0x29` | `DIV_FRAC` | 8b | R/W | Fractional delta-sigma increment (`/256`) |
| `+0x02` | `0x12` / `0x2A` | `WRAP_TARGET` | 16b | R/W | `[8:0]=wrap_target, [13:9]=jmp_pin, [14]=ss_oe_en, [15]=cdr_en` |
| `+0x03` | `0x13` / `0x2B` | `WRAP_END` | 16b | R/W | `[8:0]=wrap_end, [15:9]=cdr_phase_offs` (signed 7-bit trim `[-64..+63]`) |
| `+0x04` | `0x14` / `0x2C` | `SHIFT_CTRL` | 16b | R/W | `pull_th[4:0], push_th[9:5], autopull, autopush, out_dir, in_dir, ss_en, rx_destuff_en` |
| `+0x05` | `0x15` / `0x2D` | `PIN_BASE` | 16b | R/W | `out_base[4:0], set_base[9:5], in_base[14:10]` |
| `+0x06` | `0x16` / `0x2E` | `PIN_SIDE` | 16b | R/W | `ss_pin_a[4:0], ss_pin_b[9:5], ss_oe_pin[14:10]` |
| `+0x07` | `0x17` / `0x2F` | `PIN_WIDTH` | 8b | R/W | `out_count[3:0], set_count[7:4]` |
| `+0x08` | `0x18` / `0x30` | `PLSE_CFG` | 16b | R/W | `tx_fsm_en[0], stuff_n[3:1], stuff_pol[4], diff_out[5], rx_fsm_en[6], half_bit_en[7]` *(shared TX `sym_h2` & RX 25%/75% enable)*, `init_state[9:8], cdr_edge_mode[11:10]` *(`00=any/mid-lock, 01=rise/mid-lock, 10=fall/mid-lock, 11=any/mid-blank` when `half_bit_en=1`; unblanked when `0`, see §5.3)*, `rx_init_st[13:12]` |
| `+0x09` | `0x19` / `0x31` | `PLSE_CRC_POLY` | 32b | R/W | Host-aligned 1–32b CRC generator polynomial (default `0x8005_0000`; normal: `poly<<(32-w)`, reflected: `bitrev(poly,w)`) |
| `+0x0A` | `0x1A` / `0x32` | `PLSE_CRC_INIT` | 32b | R/W | Host-aligned CRC initial seed (default `0xFFFF_0000`; write pulses CRC reset & clears `crc_mismatch_q`) |
| `+0x0B` | `0x1B` / `0x33` | `PLSE_CRC_CTRL` | 8b | R/W | *(v3.6-min mask `8'hBF`, default `8'h00`)* `[2:0]=residue_sel` (`000=0x0, 001=0x6, 010=0xB001, 011=0xF0B8, 100=0xDEBB20E3, 101..111=0x0`), `[3]=crc_xorout_inv`, `[4]=en`, `[5]=reflect`, `[6]=reset` (W1P, reads `0`), `[7]=dir` (`0=TX, 1=RX`) |
| `+0x0C` | `0x1C` / `0x34` | `PLSE_CRC_VAL` | 32b | RO | Read (4B LE): returns `(!dir && xorout_inv) ? ~crc_reg_q : crc_reg_q` (writes ignored; SPI write width remains 4 bytes per `reg_max_byte_idx`) |
| `+0x0D` | `0x1D` / `0x35` | `PLSE_FILT` | 8b | R/W | `deglitch_en[0]`, `depth[2:1]` (`2..5`-stage combinational hysteresis/majority on `uio[7:0]` & `ui_in[7:3]`, see §5.4), `pat_en[3]`, `rx_pin_sel[7:4]` (`0..7=uio, 8..12=ui_in[3..7], 13=peer_tx, 14..15=0`) |
| `+0x0E` | `0x1E` / `0x36` | `PLSE_PAT_MATCH` | 16b | R/W | `[7:0]=mask`, `[15:8]=match_val` over `uio[7:0]` |
| `+0x0F` | `0x1F` / `0x37` | `PLSE_FSM_PORT` | 16b | R/W | Writes `data[5:0]` for TX entries (`CORE*_MEM_ADDR ∈ 0..7`) & `data[4:0]` for RX (`8..23`); upper bits ignored (`0` on readback); auto-inc `CORE*_MEM_ADDR` |
| `+0x10` | `0x20` / `0x38` | `FAULT_CFG` | 16b | R/W | `[4:0]=rsv` (reads `0`; 16-tap delay cut), `[6:5]=fault_mode` (`00=none, 01=invert_1_bit, 10=skip_stuff, 11=corrupt_crc`), `[7]=arm`, `[15:8]=bit_idx` |
| `+0x11` | `0x21` / `0x39` | `TX_FIFO` | 16b | WO | Push 16-bit word to 4-word TX FIFO |
| `+0x12` | `0x22` / `0x3A` | `RX_FIFO` | 16b | RO | Pop 16-bit word from 4-word RX FIFO |

#### v3.5/v3.6 Wire Memory Burst, Temporal Assertion, PRNG & Bit-Period Registers (`0x23..0x27`, `0x3B..0x3F`)
| Addr | Name | Width | Access | Exact Bitfields |
| :---: | :--- | :---: | :---: | :--- |
| `0x23` | `STREAM_LEN` | 16b | R/W | *(Write/read mask `16'h07FF`)* `[9:0]=word_count` (`eff_len = 512` if `[9:0]==0` or `[9:0]>=512`, else `1..511` 32-bit words) for `STREAM_TX`/`STREAM_RX`/`REPLAY` bursts, `[10]=odd_halfword_last`, `[15:11]=rsv(0)` |
| `0x24` | `ASSERT_CTRL` | 16b | R/W | *(v3.6-min mask `16'h3333`, reset `16'h0000`)* `[1:0]=rule_en`, `[3:2]=rsv(0)`, `[5:4]=freeze_la_on_hit`, `[7:6]=rsv(0)`, `[9:8]=irq_on_hit`, `[11:10]=rsv(0)`, `[13:12]=ext_trig_on_hit`, `[15:14]=rsv(0)` |
| `0x25` | `ASSERT_STATUS` | 16b | R/W1C | `[1:0]=rule_fired_sticky` (W1C, new fire wins on same bit), `[3:2]=rsv(0)`, `[5:4]=active_armed` (RO), `[7:6]=rsv(0)`, `[15:8]=total_violation_count` (saturating, cleared on write `0xFF` to `[15:8]` or `core0_sw_rst && core1_sw_rst`) |
| `0x26` | `ASSERT_SEL_CFG` | 32b | R/W | *(Indexed by `ASSERT_IDX[0]`, mask `32'hFFFF_FFF7`)* `[2:0]=rule_type, [3]=rsv(0), [7:4]=pin_a/src, [11:8]=pin_b/ref, [15:12]=opt` (edge/pol/align), `[31:16]=mask_val` (`[23:16]=mask, [31:24]=val`) |
| `0x27` | `ASSERT_THRESH` | 32b | R/W | *(Indexed by `ASSERT_IDX[0]`)* `[15:0]=min_or_deadline, [31:16]=max_or_watchdog` (60 MHz cycles) |
| `0x3B` | `ASSERT_LOG` | 32b | RO | `[0]=rule_id` (`0..1`, priority `Rule 0 > Rule 1`), `[1]=rsv(0)`, `[15:2]=delta_cycles, [31:16]=bus_sample[15:0]` (first-violation snapshot, unlocked on W1C clear of `ASSERT_STATUS[1:0]`) |
| `0x3C` | `ASSERT_IDX` | 8b | R/W | *(Mask `8'h3D`, reset `8'h3C`)* `[0]=active_rule_select` (`0..1`), `[1]=rsv(0)`, `[5:2]=ext_trig_pin_sel` (`0..5` -> `uo_out[2..7]`, `6..15`=disabled), `[7:6]=rsv(0)` |
| `0x3D` | `PRNG_SEED` | 32b | R/W | 32-bit Galois LFSR seed/readback (write `0` -> `32'hACE1_1337`) |
| `0x3E` | `C0_PLSE_BIT_CLKS` | 16b | R/W | Core 0 explicit U-PLSE bit period in `sys_clk` cycles (`0` defaults to `1`; `H1 = BIT_CLKS >> 1`) |
| `0x3F` | `C1_PLSE_BIT_CLKS` | 16b | R/W | Core 1 explicit U-PLSE bit period in `sys_clk` cycles (`0` defaults to `1`; `H1 = BIT_CLKS >> 1`) |

*(All 64 slots `0x00..0x3F` are cleanly allocated with zero address collisions.)*

### 7.4 Reset Defaults, SPI Framing Timing, Shift/Status Conventions & Arbitration Contract

To ensure clean-room reference equivalence without consulting RTL:

1. **Exact Register & Synchronizer Reset Defaults (After `rst_n == 0`):**
   - **SRAM Macros (`imem[0]`, `imem[1]`, `u_sram_trace`):** Foundry macros do NOT clear on `rst_n == 0` (contents are retained across reset and indeterminate on initial silicon power-up until written).
   - **Synchronizers & Reset Chain:** `rst_sync_pipe` shifts `{rst_sync_pipe[0], 1'b1}` on every `posedge clk` (independent of `ena`) after async `negedge rst_n` clears it to `2'b00`. Under `ena == 0`, all functional flops and SRAM `.A_MEN` freeze. Host SPI `cs_n_sync_q` and `prev_cs_n` reset to `1`; `sclk_sync_q`, `mosi_sync_q`, `prev_sclk`, and `ext_sync_q` reset to `0`.
   - **Non-Zero Global Defaults:** `TRACE_TRIG_MASK = 0xFFFF`, `ASSERT_IDX = 0x3C` (`active_rule_select=0`, `ext_trig_pin_sel=4'hF` disabled), `PRNG_SEED = 32'hACE1_1337`, `C0_PLSE_BIT_CLKS = 0x0001`, `C1_PLSE_BIT_CLKS = 0x0001` (all other globals reset to `0`).
   - **Non-Zero Per-Core Defaults:**
     | Register | Core 0 Default | Core 1 Default | Decoded Meaning |
     | :--- | :---: | :---: | :--- |
     | `DIV_INT` | `0x0001` | `0x0001` | Integer divider `1` (writes of `0` clamp to `1`) |
     | `WRAP_END` | `0x001F` | `0x001F` | Wrap end PC `31` (`WRAP_TARGET = 0x0000`) |
     | `SHIFT_CTRL` | `0x1210` | `0x1210` | `out_shiftdir=1` (LSB-first), `pull_thresh=16`, `push_thresh=0` (`16`) |
     | `PIN_BASE` | `0x014A` | `0x1D8C` | C0: `out=10,set=10,in=0`; C1: `out=12,set=12,in=7` |
     | `PIN_SIDE` | `0x03FF` | `0x03FF` | `ss_pin_a=31`, `ss_pin_b=31` (unmapped), `ss_oe_pin=0` |
     | `PIN_WIDTH` | `0x11` | `0x11` | `set_count=1`, `out_count=1` (`0` encodes `1`) |
     | `PLSE_CRC_POLY` | `0x8005_0000` | `0x8005_0000` | Host-aligned (MSB-normal) USB CRC-16 polynomial |
     | `PLSE_CRC_INIT` | `0xFFFF_0000` | `0xFFFF_0000` | Host-aligned CRC-16 initial seed (`crc_reg_q` resets to `PLSE_CRC_INIT` on reset/`sw_rst`) |
   - **Shifter Initial State:** `osr = 0x0000`, `osr_count = eff_pull_thresh` (starts empty so autopull refilling sees `osr_empty_thresh == 1`), `isr = 0x0000`, `isr_count = 0`.
2. **Host SPI Sync, Framing, Strobes & Trace Arbitration Timing:**
   - **CDC Latency:** External `CS_N`/`SCLK`/`MOSI` pass through a 2-FF synchronizer (`*_sync[1:0]`), then edge detection compares `sync[1]` against a registered `prev_*` FF (`3` total cycles from pad transition to registered SPI action; MISO is read out directly from registered `miso_bit_reg`).
   - **Header Byte MISO:** On `cs_n_s` falling edge (`prev_cs_n && !cs_n_s`), `miso_shift` loads `SYS_STATUS[7:0]` and `miso_bit_reg` outputs bit `[7]` immediately; bits `[6:0]` shift out MSB-first on each `falling_sclk` during header byte `0`. For `CMD 00` reads or `CMD 11 ADDR[1:0]=10` reads, `word_buf` captures `read_reg_mux` (without popping `RX_FIFO`) on header bit `7` (`rising_sclk`) and outputs bytes little-endian (`byte_idx = 0..3`), MSB-first per byte.
   - **Bit/Byte Ordering & Commit (`T` vs `T+1` Register Visibility):** SPI bytes shift **MSB-first**; multi-byte registers transfer **little-endian** (byte `0` LSB first). On the rising `sclk_s` edge of bit `7` of the final register byte (`Cycle T`), combinational strobes (`imem_wr`, `tx_push`, `rx_pop` on `CMD 00` header bit `7`, `c*_sw_rst`, `dbg_step_c*`, `irq_host_clr`, `plse_fsm_wr`, `trace_rd_pop`, `trace_wr_en`) fire **on `Cycle T`**, whereas **registered CSR flops** (`SYS_CTRL[0,1,4,5]` enable/chain bits, `XBAR_CTRL`, `XBAR_OD_MASK`, `WIRE_MEM_CFG`, `TRACE_*`, `STREAM_LEN`, `CORE*_MEM_ADDR`, and all per-core config registers `DIV_*`, `WRAP_*`, `SHIFT_CTRL`, `PIN_*`, `PLSE_*`, `FAULT_CFG`) update **at `posedge T`** and therefore take effect for cores/crossbar starting on **`Cycle T+1`** (along with 1-cycle registered pulses latched at `posedge T` for `PLSE_CFG`, `PLSE_CRC_INIT`, `PLSE_CRC_CTRL`, `FAULT_CFG`, `TRACE_RD_ADDR`, `WIRE_MEM_CFG[5] hw_clear_go_pulse`, `TRACE_CTRL` `trace_ctrl_wr_pulse`, and `TRACE_CTRL[2] trace_clr_pulse`, which downstream `pe_plse`/`pe_trace` sample at `posedge T+1` so status/output updates become visible at `T+2`). Likewise, `dbg_step_c*` W1P clears `brkpt_hit` and latches `brkpt_step_armed_q <= 1` at `posedge T` (independent of `div_cnt`), so the halted `@BRKPT` instruction retires starting on the next `core_clk_en` cycle $\ge T+1$ (not on Cycle `T` itself).
   - **Self-Clearing Strobes & Pause State:** `SYS_CTRL[3:2]` (`c*_sw_rst`) and `SYS_CTRL[7:6]` (`dbg_step_c*`) are write-1-pulse (`W1P`) strobes reading back `0`. `XBAR_CTRL[7:0]` is full 8-bit R/W (bit `[4]` `CHAIN_CLR` is reserved unimplemented in S2); `TRACE_CTRL` masks writes with `0x3B` so `bit[2]=clr` is W1P and reads `0`. Setting `c*_en = 0` pauses core state (`PC` preserved in `resume_pc_q`, FIFOs/registers retained) and returns `pe_fetch` to `FETCH_IDLE` (permitting `CMD 10` IMEM writes), resuming cleanly from `resume_pc_q` on re-enable.
   - **`TRACE_DATA` (`0x0B`) & `CMD 10` (`0x10`) Access Pipe:** Writing `TRACE_RD_ADDR` or decoding a `TRACE_DATA` read/`CMD 11(10)` pop pulses a 1-cycle fetch (`sram_ren_q -> sram_rd_s1_q -> trace_rd_buf_q`) when `!trace_busy` (`trace_busy = (TRACE_CTRL[0] && !la_full) || hw_clear_busy`); writing `TRACE_DATA` (`0x0B`) or `CMD 10 (ADDR[5:4]=2'b01)` when `!trace_busy` writes `u_sram_trace[TRACE_RD_ADDR]`, increments `TRACE_RD_ADDR`, and follows with a 1-cycle read so `trace_rd_buf_q` tracks `u_sram_trace[TRACE_RD_ADDR]`. Any read while `trace_busy` returns `0xDEAD_BEEF`, and `0x0B` / `CMD 10 (2'b01)` writes while `trace_busy` drop silently without changing `TRACE_RD_ADDR`.
3. **ISA v3.1 Exact Bitfields, Status & Core Semantics:**
   - **`MOV src[3:0]` Encoding:** `0=PINS, 1=X, 2=Y, 3=NULL, 4=STATUS, 5=ISR, 6=OSR, 7=CRC_LO, 8=CRC_HI, 9=TIMESTAMP, 10=PRNG_LO` (`11..15=0`). Reading `PRNG_LO` advances the 32-bit Galois LFSR 1 step on instruction retirement.
   - **Internal `STATUS` Word (`IN STATUS` / `MOV dst, STATUS` / `ALU`):** `16'h0000 | {rx_ovf[7], sram_parity_err[6], brkpt_hit[5], plse_pat_status[4], rx_full[3], rx_empty[2], tx_full[1], tx_empty[0]}`.
   - **Shifts & Thresholds:** `out_shiftdir=1` shifts right (`LSB-first`), `0` shifts left (`MSB-first`); `in_shiftdir=1` shifts right (new bits at MSB `15..16-C`), `0` shifts left (new bits at LSB `C-1..0`). Threshold/count `0` or `>16` encodes `16`. Each `OUT` instruction pops at most **one** word from `TX_FIFO` (`did_pre_pull`): if pre-refill popped (`osr_count >= eff_pull_thresh` before shifting), post-shift auto-refill does **not** pop a second word on that cycle even when `C >= eff_pull_thresh`. `EXEC` takes `val[15:0]` as `[15:0]` with `[31:16]=0`. `PUSH (chain=1, blk=0)` when `peer_tx_fifo_full == 1` drops the word, clears `ISR`, and sets `rx_ovf` (`C*_DBG_STATUS[13]` / `SYS_STATUS[15]`) identically to local `RX_FIFO` overflow.
   - **Instruction Blocking, Execute-Gate Priority & Delay:** On every `!sw_rst && raw_core_clk_en` cycle (`core_en && div_cnt == 0 && (!need_ir_now || ir_valid)`), `pe_core` evaluates execution gates in **strict priority order**: **(1) `plse_hold`** (`next_stalled = 1`; holds `delay_cnt`, `exec_pending`, `ir_word`, and PC untouched, deferring `act_parity` and `act_brkpt` until `plse_hold` clears while `div_cnt`/`frac_accum` still reload), **(2) `delay_cnt != 0`** (`delay_cnt <= delay_cnt - 1`, `next_stalled = 0`), **(3) `act_parity`** (`!exec_pending && ir_parity_err`: `sram_parity_err <= 1`, `next_stalled = 1`, suppresses side-set and opcode execution), **(4) `act_brkpt && !brkpt_step_armed_q`** (`!exec_pending && ir_brkpt`: `brkpt_hit <= 1`, `next_stalled = 1`), and **(5) execute phase** (`exec_apply_ss = 1`, retiring `exec_instr` if `exec_pending` else `ir_word`). `CDR_SYNC` is **blocking** (arms `wait_edge_armed_q` on first tick like `WAIT edge`, stalling until qualified edge on `pin_idx`, then reloads `div_cnt <= clamp((DIV_INT >> 1) + sign_ext_7(cdr_phase_offs), 1, DIV_INT) - 1` without advancing `frac_accum` and clears `wait_edge_armed_q`). Global `timestamp_q` resets to `0` on `!rst_sync_n` and increments by `+1` (`mod 2^16`) at each active (`ena == 1`) `posedge clk`, so instructions retiring on Cycle `T` (`TIME`, `MOV TIMESTAMP`, `ALU srcA=7`) observe pre-edge `timestamp_q`. `TIME WAIT` tests unsigned 16-bit `((timestamp_q - ts_anchor) & 0xFFFF) < target`. `fetch_stall = core_en && (div_cnt==0) && (delay_cnt==0) && !exec_pending && !ir_valid`. Whenever `core_en && div_cnt == 0 && !fetch_stall` (including cycles where `ir_valid == 1` stalls on `WAIT`, `PUSH`/`PULL`, `TIME WAIT`, `CDR_SYNC`, `@BRKPT`, or `plse_hold`, unless overridden by `CDR_SYNC` reload), the fractional divider updates `frac_accum` and reloads `div_cnt <= eff_div - 1`; only `fetch_stall` holds `div_cnt` at `0`. `stalled_out` updates on `core_clk_en` (cleared on `sw_rst` or when unblocked) and feeds `SYS_STATUS[3:2]` (`c*_stall`) and `SYS_STATUS[1:0] = core*_en && !c*_stall`.
   - **OE vs Out & `IN` Pins (Exact Within-Cycle Priority):**
     1. *Core raw stage (`pe_core.comb_pin_apply`):* When `SHIFT_CTRL[14]` (`ss_en = 1`), `SS_PIN_A` (`inst_side[2]`) and `SS_PIN_B` (`inst_side[1]`) update `out_mask/val` on `ss_pin_a` / `ss_pin_b` (`< 24`) **and implicitly assert `oe_mask = 1, oe_val = 1`** on `uio[7:0]` whenever `ss_pin_a < 8` / `ss_pin_b < 8` (`ss_pin_b` follows `ss_pin_a`). Next, when `WRAP_TARGET[14]` (`ss_oe_en = 1`), `SS_OE` (`inst_side[0]`) writes `oe_mask = 1, oe_val = inst_side[0]` on `ss_oe_pin` (`< 8`, overriding implicit OE if aliased). Finally, opcode `SET/OUT/MOV PINS` updates `out_mask/val` only (keeping `uio` Hi-Z if neither `PINDIRS` nor `ss_en` drove OE), and `SET/OUT PINDIRS` updates `oe_mask/val` on `uio[7:0]`.
     2. *U-PLSE TX shaper override (`pe_plse`, `ovr_mask = (1 << out_base) | (diff_out ? (1 << (out_base + 1)) : 0)`):* When `shaping_active = tx_fsm_en || (stuff_n != 0) || diff_out` is `1` and `(next_active_tx || next_force_raw)` is `1` (`(active_tx || force_raw)` for registered loopback / `peer_core_tx`), `pe_plse` autonomously overrides `out_mask/val` and `oe_mask/val` on `ovr_mask` **without requiring `PINDIRS`**: `SYM_0` (`00`), `SYM_1` (`01`), `SYM_SE0` (`11`), and `SET PLSE[2] = 1` drive `oe = 1`; `SYM_HIZ` (`10`) drives `oe = 0` (`out = 0`); `SET/MOV PINS` sets `force_raw = 1`, resets TX FSM/stuffer, drives `oe = 1`, and outputs `{tx_p=0, tx_n=0}` when `diff_out && set_count > 1 && val == 2'b00` else `tx_p = val[0], tx_n = (set_count > 1) ? val[1] : (diff_out ? ~val[0] : 0)`. Before the first TX/bypass op after `!rst_n` or `sw_rst` (`active_tx == 0 && force_raw == 0`), `core_next_*` passes through untouched.
     3. *Crossbar final stage (`pe_crossbar`):* Applies `Core 1 > Core 0` priority, `REPLAY` override, `XBAR_OD_MASK[7:0]`, and `BYPASS_PADS` (`XBAR_CTRL[3]`).
   - **`PLSE_PAT_MATCH` & `PLSE_FILT.pat_en` Behavior (`T3.4a`):** `plse_pat_status = PLSE_FILT[3] && (PLSE_PAT_MATCH[7:0] != 8'h00) && ((pin_in_filt[7:0] & PLSE_PAT_MATCH[7:0]) == (PLSE_PAT_MATCH[15:8] & PLSE_PAT_MATCH[7:0]))`. When `PLSE_FILT[3]` (`pat_en`) is `0` or `PLSE_PAT_MATCH[7:0]` (`mask`) is `8'h00`, `plse_pat_status` evaluates strictly to `0` (legacy hardcoded `uio[2:3]` SE0 shortcut purged in `T3.4a`).
4. **Crossbar, Priority & `sw_rst` Timing Contracts:**
   - **Core Priority & Registered Next-State Crossbar Equations:** `c*_next_*` are the **combinational next-state outputs** computed by the instruction retiring on this posedge (except when `core*_sw_rst` fires, where `pe_crossbar` latches the pre-reset pin state while `pe_core` clears its flops for the next cycle), while `xbar_ctrl` and `xbar_od_mask` use their **pre-edge registered** values. Whenever `c1_next_out_mask[i] == 1`, **Core 1 overrides Core 0** per pin:
     - `comb_val = (c0_next_out_val & c0_next_out_mask & ~c1_next_out_mask) | (c1_next_out_val & c1_next_out_mask)`
     - `comb_oe = (c0_next_oe_val & (c0_next_oe_mask | c0_next_out_mask) & ~c1_next_out_mask) | (c1_next_oe_val & (c1_next_oe_mask | c1_next_out_mask))`
     - `pe_crossbar` registers `uo_out[7:1]`, `uio_out[7:0]`, and `uio_oe[7:0]` directly from `comb_val`/`comb_oe` (modulated by `xbar_od_mask`, `xbar_ctrl[3] BYPASS_PADS`, `pe_trace` `REPLAY` outputs when `WIRE_MEM_CFG.mode == 2'b01`, and optional `pe_assert` `ext_trig` pulse); `STATUS_IRQ` (`uo_out[1]`) registers `(next_core_irq_flags != 0) | pre_c0_brkpt_hit | pre_c1_brkpt_hit | pre_c0_sram_parity_err | pre_c1_sram_parity_err | pre_trace_full | pre_assert_irq`, where `next_core_irq_flags = (irq_flags | c0_irq_set | c1_irq_set) & ~(c0_irq_clr | c1_irq_clr)` (sampled before `irq_host_clr_mask`).
   - **`LOOPBACK_01/10`, `BYPASS_PADS`, `IRQ_LP` (`SPEC-24`):** `ext_bus[23:0]` is formed cleanly from `{ui_in_sync1[7:0], uo_out[7:0], uio_in_sync1[7:0]}` (including all 8 `uo_out[7:0]` bits `MISO`/`STATUS_IRQ`/`PROTO_OUT` and all 8 2-FF synced `ui_in[7:0]` bits). `pe_assert.sv` observes strictly the unified registered 16-bit bus `assert_bus = trace_bus = {uo_out[7:2], ui_in_sync1[5:4], uio_in_sync1[7:0]}` (exposing `PROTO_IN[1:0]` on bits `[9:8]` and removing `STATUS_IRQ`/`HOST_MISO` self-observation; see §7.5) and registered U-PLSE status/error flags. `XBAR_CTRL[0]` (`LOOPBACK_01`) muxes Core 0's **registered** `eff_reg_val` onto Core 1's `pin_in_raw` wherever `eff_reg_mask == 1` (bypassing external 2-FF pad syncs for masked pins; unmasked pins still see `ext_bus`); `XBAR_CTRL[1]` (`LOOPBACK_10`) is symmetric. `XBAR_CTRL[3]` (`BYPASS_PADS`) forces external `uio_oe = 0` and `uo_out[7:2] = 0` (`XBAR_CTRL[2]` `IRQ_LP` is unused by external crossbar in S2).
   - **Write Priorities:** `XBAR_OD_MASK[4:0]` resolution is `Host SPI > Core 1 SET XBAR_OD_LSB > Core 0 SET XBAR_OD_LSB`. On `TX_FIFO` write collision, priority is `chain_rx_push > host_tx_push > stream_tx_push` (while `pe_trace` only consumes its halfword when `stream_tx` wins). On `RX_FIFO` pop collision, priority is `host_rx_pop > stream_rx_pop`.
   - **Synchronous Pre-Edge FIFO Flags & `RX_FIFO` Pop Timing (`SPEC-22`):** All 4-word FIFOs (`TX_FIFO`/`RX_FIFO`) derive `full` (`count == 4`), `empty` (`count == 0`), and `peer_tx_fifo_full` strictly from **pre-edge `count`** with no combinational bypass: a simultaneous `host_rx_pop` (on `CMD 00` header bit `7`) captures the pre-edge head word for SPI readback and decrements `RX_FIFO` at `posedge T` **after** cores evaluate `rx_fifo_full` / `STATUS` on Cycle `T` (so a full `RX_FIFO` still stalls core pushes on Cycle `T` and unblocks starting on `Cycle T+1`), and `PUSH chain=1` checks pre-edge `peer_tx_fifo_full` symmetrically for both cores. Reading `C*_RX_FIFO` via Host SPI while `rx_empty == 1` returns deterministic `16'h0000` (never stale ring-buffer data).
   - **CRC Engine (`PLSE_CRC_*`, v3.6-min Host-Aligned 1–32b; see §7.5):** Shifts MSB-first when `reflect=0` (polynomial/init left-aligned to bit `[31]`) and LSB-first when `reflect=1` (bit-reversed polynomial/init right-aligned to bit `[0]`). `PLSE_CRC_CTRL` resets to `0x00` and masks writes/reads with **`0xBF`** (`[7]=dir, [6]=reset W1P, [5]=reflect, [4]=en, [3]=crc_xorout_inv, [2:0]=residue_sel`: `000=0x0, 001=0x6, 010=0xB001, 011=0xF0B8, 100=0xDEBB20E3, 101..111=0x0`). `crc_reg_q` resets to `PLSE_CRC_INIT` on hardware reset, `sw_rst`, or any CRC reset (`PLSE_CRC_INIT` write, `PLSE_CRC_CTRL[6]=1`, or `SET PLSE[0]=1`); hardware `!rst_n` and `sw_rst` also clear internal `crc_en_reg <= 0` (even if Host CSR `PLSE_CRC_CTRL[4]` remains `1`), preventing a spurious RX frame-end `crc_mismatch_q` on a subsequent `PLSE_CRC_CTRL` write with `[4]=0` after `sw_rst`. `PLSE_CRC_VAL` (`0x1C`/`0x34`, 4B LE) is **read-only** (writes ignored; SPI write width remains 4 bytes per `reg_max_byte_idx`) and returns `(!dir && crc_xorout_inv) ? ~crc_reg_q : crc_reg_q`. Core `MOV OSR, CRC_LO`/`CRC_HI` reads live `crc_val_out`. Sticky `crc_mismatch_q` (`C*_DBG_STATUS[15]` / `SYS_STATUS[15]`) latches solely on RX frame-end (`crc_en 1->0` while `dir=1`) when `crc_reg_q != crc_exp_residue_w` (pure-FF vs constant-LUT compare, bit-exact with `next_crc_val != crc_exp_residue_w`); a same-cycle CRC reset (`SET PLSE[0]`, `PLSE_CRC_CTRL[6]`, `PLSE_CRC_INIT` write) does not suppress the verdict: the frame-end compare of the pre-reset `crc_reg_q` takes priority, and the clear applies only on cycles that are not a frame end (`BUG-41`).

### 7.5 U-PLSE v3.6 Register, Timing & Closed-Loop Reflex Deltas (Branch `s3/uplse-v36`)

This section is the normative contract for **U-PLSE v3.6** (`s3/uplse-v36`). Where a v3.6 rule updates earlier v3.1/v3.5 text in §§5–7.4, §7.5 governs:

1. **STA Fix #1 (Bit-Exact Timing Optimization; Shannon Mux & STA Fix #2 Removed per `BUG-38a`/`BUG-40`):**
   - `pe_host_spi`: `(* keep *)` on `cs_n_sync_raw_q`, `sclk_sync_q`, `mosi_sync_q` prevents Yosys from merging SPI synchronizers onto `pe_crossbar`'s 61-sink `ui_in_sync1_q` bus (eliminating the 8-buffer cross-chip daisy chain at 0-cell cost). Shannon `read_reg_evn`/`read_reg_odd` duplication was removed in `v3.6-lean` (`BUG-40`) to reclaim `~250` combinational cells / `~750` pins on Metal3.
   - `pe_core`: STA Fix #2 (moving `!sw_rst_eff` to the tail of `comb_execute`) created 4 high-fanout nets (`111–137` sinks) and doubled Post-CTS setup TNS in Run `51994007885`; it was reverted to head-gated `if (!sw_rst_eff && raw_core_clk_en)` (bit-exact behavior, per `BUG-38a`).
2. **S1 + `(c')` Universal 1–32-Bit Host-Aligned CRC, Per-Core 3-Bit Residue Preset LUT & `crc_xorout_inv` (`BUG-42`):**
   - Hardware variable-width masking (`get_crc_mask`, `get_rpoly`, `crc_msb_w`) is removed (`~200–300` cells saved).
   - **Alignment Contract:** When `reflect == 0` (normal), feedback taps bit `[31]` and the register shifts left (`{crc[30:0], 1'b0}`); host loads `poly << (32 - w)` and `init << (32 - w)` (result in `[31 : 32-w]`). When `reflect == 1` (reflected), feedback taps bit `[0]` and the register shifts right (`{1'b0, crc[31:1]}`); host loads `bitrev(poly, w)` and `bitrev(init, w)` in `[w-1 : 0]` (result in `[w-1 : 0]`). `corrupt_crc` XORs `crc_reflect ? 32'h0000_0001 : 32'h8000_0000`.
   - **Defaults:** `PLSE_CRC_POLY = 32'h8005_0000`, `PLSE_CRC_INIT = 32'hFFFF_0000`, `PLSE_CRC_CTRL = 8'h00` (mask **`8'hBF`**).
   - **Per-Core 3-Bit Residue Preset LUT (`PLSE_CRC_CTRL[2:0]`, `BUG-42`):** Replaces the Attempt #4 cross-die 32-bit `plse_crc_residue` star bus (`157` cross-die sinks that caused `GRT-0116` in Run `52057083432`) with a purely local constant LUT inside each `pe_plse` (`0` FFs, `0` cross-die wires, enables concurrent dual-core RX with distinct residues, closing `P1-3`):
     - `3'b000` (`0`): `32'h0000_0000` — Classical CAN 2.0B (`CRC-15`), MIPI I3C (`CRC-5`), BLE/FlexRay (`CRC-24`), or any custom inverted-FCS CRC using `SET PLSE[4]` (`rx_crc_inv`). *(ISO 11898-1:2015 CAN-FD post-stuffing CRC-17/21 is excluded because `src/pe_plse.sv:785,854` taps TX CRC strictly pre-stuffing.)*
     - `3'b001` (`1`): `32'h0000_0006` — USB-LS Token (CRC-5)
     - `3'b010` (`2`): `32'h0000_B001` — USB-LS Data (CRC-16)
     - `3'b011` (`3`): `32'h0000_F0B8` — HDLC / X.25 / PPP / CCITT (CRC-16)
     - `3'b100` (`4`): `32'hDEBB_20E3` — 10BASE-T Ethernet / IEEE 802.3 (CRC-32)
     - `3'b101..3'b111` (`5..7`): `32'h0000_0000`
     **Hardware Residue LUT Scope Note:** Only those 5 RX check residues (`0x0`, `0x6`, `0xB001`, `0xF0B8`, `0xDEBB20E3`) are evaluated by the hardware `crc_mismatch_q` flag. Unseen protocols with any other non-zero RX check residue (and not reduced to `0x0` via `SET PLSE[4]` `rx_crc_inv`) compare `CRC_LO`/`CRC_HI` (`MOV dst, CRC_LO`/`CRC_HI` or Host SPI `PLSE_CRC_VAL`) directly in `.pasm` firmware.
     Host SPI register `PLSE_CRC_VAL` (`0x1C`/`0x34`, 4B LE) is **read-only** (writes ignored; SPI write width remains 4 bytes per `reg_max_byte_idx`).
   - **TX Output Inversion (`PLSE_CRC_CTRL[3]` `crc_xorout_inv`):** When `dir == 0 && crc_xorout_inv == 1`, `crc_val_out` exposes `~crc_reg_q` automatically (enabling zero-extra-opcode all-ones XOR-out); ignored when `dir == 1`. On sub-32-bit CRCs of width `w`, Host SPI readback of `PLSE_CRC_VAL` returns bitwise `~crc_reg_q` (unused bits read `1`; host software masks to width `w`), whereas `MOV OSR, CRC_LO`/`CRC_HI` shifts the active `w` bits cleanly.
   - **Sticky Frame-End `crc_mismatch_q` (`C*_DBG_STATUS[15]`, `c*_err_byte[6]`, OR'd into `SYS_STATUS[15]`):** Latches `1` **only** on RX frame-end (`crc_en_reg == 1 && next_crc_en == 0`) while `crc_dir == 1`; a same-cycle CRC reset (`SET PLSE[0]`, `PLSE_CRC_CTRL[6]`, `PLSE_CRC_INIT` write) does not suppress the verdict: the frame-end compare of the pre-reset `crc_reg_q` takes priority, and the clear applies only on cycles that are not a frame end (`BUG-41`), iff `crc_reg_q != crc_exp_residue_w` (identically equal to `next_crc_val != crc_exp_residue_w` because `!next_crc_en` guarantees no CRC step on that cycle; pure-FF vs constant-LUT compare keeps the comparator off the `core -> plse` critical path per `BUG-38b`). Cleared to `0` on `!rst_n`, `sw_rst` (which also clears internal `crc_en_reg <= 0` even if `PLSE_CRC_CTRL[4] == 1`), `!crc_dir`, or any non-frame-end CRC reset (`PLSE_CRC_INIT` write, `PLSE_CRC_CTRL[6]=1`, or `SET PLSE` bit `[0]=1`).
3. **S2 SRAM Parity-Error Fail-Safe (`pe_core.sv` + `tt_um_sandeep271958_uplse.v`):**
   - `act_parity` is evaluated **after `plse_hold` and `delay_cnt != 0`** and **before `act_brkpt`, side-set, and opcode execution** (see §7.4.3 priority order): it stalls the core (`next_stalled = 1`, PC frozen on the corrupt word), suppresses ALL pin/OE/FIFO/RF/sideband writes, latches `sram_parity_err_out <= 1`, cannot be bypassed by `dbg_step`, and asserts `STATUS_IRQ` (`uo_out[1]`) via `alert_irq`. Cleared by `sw_rst` or `rst_n`. **Parity caveat (`F-03`):** odd parity detects any odd number of bit errors per word (random power-up SRAM contents pass with `p = 0.5/word`; host **MUST** load IMEM before asserting `c*_en`).
4. **S3 Unified Observation Bus (`pe_crossbar.sv`):**
   - `assert_bus = trace_bus = {uo_out[7:2], ui_in_sync1_q[5:4], uio_in_sync1_q[7:0]}`. Bits `[9:8]` expose `PROTO_IN[1:0]` (`ui_in[5:4]`) and eliminate `STATUS_IRQ`/`HOST_MISO` self-observation; `ASSERT_LOG[31:16]` aligns 1-to-1 with `pe_trace`.
5. **F4 Runtime `WRAP_*` Write Interlock (`pe_host_spi.sv`):**
   - Host SPI writes to `REG_C0_WRAP_TARGET`/`REG_C0_WRAP_END` are ignored while `core0_en == 1`; writes to `REG_C1_WRAP_TARGET`/`REG_C1_WRAP_END` are ignored while `core1_en == 1`.
6. **`[DROPPED BUG-43]` — `(b)` `ASSERT_CTRL` Reflex Hooks & `(d')` Dual-Core Mask-Overlap (Firmware Reflex Path):**
   - To eliminate 27 cross-module star wires (`16× c0/c1_eff_reg_oe[7:0]` + `assert_halt_cores` + `assert_arm_fault` + `assert_hiz_active` + `xbar_drive_fight`) and drop pins and routing density strictly below `v3.5-t35-green`, `v3.6-min` removes items `(b)` (`halt_cores_on_hit`, `arm_fault_on_hit`, `hiz_on_hit`, `chain_r0_to_r1`) and `(d')` (drive-fight/mask-overlap on `c0/c1_err_byte[7]`).
   - `ASSERT_CTRL` (`0x24`) uses mask **`16'h3333`** (reset `16'h0000`), retaining `rule_en` (`[1:0]`), `freeze_la_on_hit` (`[5:4]`), `irq_on_hit` (`[9:8]`), and `ext_trig_on_hit` (`[13:12]`); all other bits (`[15:14]`, `[11:10]`, `[7:6]`, `[3:2]`) are reserved and read `0`. `pe_plse` has no `ext_fault_arm` or `eff_reg_oe_val` ports, and `c0_err_byte[7]` / `c1_err_byte[7]` are hardwired to **`1'b0`** (`pe_crossbar` has no `assert_hiz_active` or `drive_fight_err`).
   - **Zero-Pad-Round-Trip Firmware Reflex (Supported in `7ce2d3f`):** Cores observe internal registered `STATUS_IRQ` (`ext_bus[9]` == `uo_out[1]`) directly without any external pad round-trip using `WAIT 1 GPIO 9` (`2` cycles / **`33.33 ns`** when a dedicated supervisor core polls at `DIV_INT=1` with `PLSE_FILT.deglitch_en == 0`; verified on frozen 4-state GL in `test_firmware_reflex_gl`) or `JMP PIN` (`WRAP_TARGET[13:9] = 9`; higher latency when time-shared with protocol loops or `DIV_INT > 1`), triggering deterministic firmware abort (`SET PINDIRS, 0` and/or `INJ_CTRL 011` `flip_next_bit`). Dedicated hardware reflex wires were cut in `BUG-43` for routing closure.

---

## 8. Physical Implementation & Sign-Off Strategy (`ihp-sg13cmos5l`)

1. **Measured Silicon Progression (`T2.6` → `v3.5-t35-green` → `v3.6-freeze-candidate`, Simulated, Nominal-RC):**
   - Moving IMEM into `2 × 512×32` SRAM eliminated `1,152` DFFs and `32:1` mux trees from v2.0, while adding 32-bit ISA v3.1, 2-word Skid FIFOs, 2-FF external pad/reset syncs, and the third `512×32` trace macro.
   - Using `SYNTH_STRATEGY: "AREA 2"`, `SYNTH_KEEP_HIERARCHY_MODULES: ["pe_core_exec"]` (`BUG-50/51`), `PL_TIMING_DRIVEN: false`, `PL/GRT_RESIZER_SETUP_BUFFERING: false` (`BUG-48`), and post-resizer `OpenROAD.RepairAntennasPostGRT` (`BUG-54`), **`v3.6-freeze-candidate` (`7ce2d3f`, Run `52513514220`)** closed **`34,569` standard cells (`49.89%` stdcell / `59.81%` total util)** across `3× RM_IHPSG13_1P_512x32` with **`93,578` GPL pins**, **`Metal3 = 68.57%` (`0/0/0` GRT ovf in `13 s`)**, `2,275,981 µm` DRT wirelength, **`238` `antennanp` diodes (`86 + 65 + 86 + 1`)**, and **`0` DRC/LVS/slew/cap/antenna/overlap**.

   | Hardened Milestone (Simulated, Nominal-RC) | Stdcells | Stdcell / Total Util | GPL Pins | `Metal3` % | `nom_slow` Setup (`core r2r Fmax`) | `nom_fast` Hold |
   | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
   | **`T2.6` (`v3.1-t26-green`, Run `49263969836`)** | `30,659` | `40.69%` / `52.43%` | — | — | `+1.6060 ns` (`66.40 MHz`) | `+0.2015 ns` |
   | **`T3.4a-GDS` (`930afaf`, Run `50148582413`)** | `34,430` | `45.44%` / `56.24%` | `93,669` | `72.59%` | `+0.9761 ns` (`64.03 MHz`) | `+0.1577 ns` |
   | **`T3.5` (`v3.5-t35-green`, Run `51819115355`)** | `35,902` | `50.16%` / `60.03%` | `98,672` | `71.17%` | `+0.232 ns` (`60.85 MHz`) | `+0.158 ns` |
   | **`T3.6b` (`v3.6-freeze-candidate`, `7ce2d3f`, Run `52513514220`)** | **`34,569`** | **`49.89%` / `59.81%`** | **`93,578`** | **`68.57%`** | **`+1.3422 ns` (`65.25 MHz`)** | **`+0.2116 ns`** |

   - *(Completed `T3.5` `4 -> 2` rule scaling active in `pe_assert.sv`, keeping `STREAM`, `CAPTURE`, `REPLAY`, `PRNG`, and `EQUIV_MITER` intact.)*
2. **Macro Boundary Conditioning (`Project.BufferSramBoundary`, `buffer_sram_pins.tcl`):**
   - OpenROAD `ResizerTimingPostCTS` inserts un-upsizable `sg13cmos5l_dlygate4sd3_1` (`_1` only) hold buffers onto shared `A_DIN`/`A_REN` nets, and DPL can legalize `A_DOUT` capture buffers south of `u_sram_imem0`'s north pin face into the west stdcell pocket (`y = 83..125 µm` vs `195.12 µm`).
   - Post-CTS custom step `Project.BufferSramBoundary` inserts dedicated fanout-1 **`sg13cmos5l_buf_4`** buffers on every actively driven SRAM input (`132` buffers) and `A_DOUT[*]` output (`96` buffers) at `my1 + 12.0 µm`, legalizes via `detailed_placement -max_displacement {50 18}` (`south_of_pinface = 0`, `max_pin_dist = 31.36 µm`), locks them (`LOCKED` / `+ FIXED`), and shields them with `RSZ_DONT_TOUCH_RX: "^sram_(in|out)(buf|net)_"` plus `set_max_capacitance 0.025` on `A_DOUT*` (`constraint_pnr.sdc`), achieving **`0` max-slew and `0` max-cap violations** across all 3 corners (`T2.6`).
3. **PDN & DRC Flow (`SramClassic` + `trim_sram_lef.py`):**
   - Uses custom flow `SramClassic` (`librelane_plugin_sram_pdn.py`, `odb_stripes.py`, `trim_sram_lef.py`, `src/pdn_cfg.tcl`) with `Project.ExtendPowerStripes`, explicit `Metal2`/`Metal3`/`Metal4` `ROUTING_OBSTRUCTIONS` over all 3 macros, and `_netgen.json` backslash-escape normalization (`\VDD!`, `\VSS!`, `\VDDARRAY!`).
   - `trim_sram_lef.py` trims **only** the phantom `Metal4 OBS` band (`y = 39.085..45.205 µm`) across the `VDD!`/`VDDARRAY!` gap in OpenROAD's temporary LEF view so OpenROAD `26Q4` `IRDropReport` does not misclassify full-height `Metal4` stripes as shorts—leaving all LEF `PIN` sections and the foundry SRAM GDS completely untouched (verified in `T2.0` `49022295334` and `T2.6` `49263969836`: `0.551 mV` worst `VPWR` IR drop, `100%` `[INFO PSM-0040]`, `0` KLayout DRC, Netgen LVS match, `10/10` precheck).
   - Sets `RUN_MAGIC_DRC: false` due to known Magic false positives inside the foundry `RM_IHPSG13_1P_512x32_c2_bm_bist` hard SRAM macros; **KLayout IHP DRC (`0` errors) and Tiny Tapeout `precheck` (`PASS`) are the authoritative DRC sign-off gates**, while `ERROR_ON_ILLEGAL_OVERLAPS: true` remains fatal (`0` overlaps). Because LibreLane's built-in `Checker.PowerGridViolations` executes prior to `Project.ExtendPowerStripes` (all `318/318` pre-stripe entries lie strictly inside the 3 SRAM macros; see `docs/TIMING_CLOSURE.md` §6.22), `src/config.json` sets `ERROR_ON_PDN_VIOLATIONS: false` while `tools/check_gds_signoff.py` strictly enforces post-stripe `[INFO PSM-0040]` `100%` `VPWR`/`VGND` connectivity, `0` `PSM-*` errors in `OpenROAD.IRDropReport`, and read-only final-ODB `check_power_grid -net VPWR` / `-net VGND`.
4. **Verified `v3.6-freeze-candidate` Timing vs. Sign-Off Targets at 60.0 MHz (`16.667 ns`, Simulated, Nominal-RC):**
   - Slow corner (`nom_slow_1p08V_125C`): `v3.6-t36b-green` (`7ce2d3f`, Run `52513514220`) achieved **`+1.3422 ns` (`65.25 MHz` core r2r Fmax)** setup / `+0.5397 ns` hold (`+0.6268 ns` r2r; TT mux/pad external I/O paths govern reactive pad turnaround, see §1.2).
   - Typ corner (`nom_typ_1p20V_25C`): **`+6.9099 ns` (`103.25 MHz` core r2r Fmax)** setup / `+0.3620 ns` hold.
   - Fast corner (`nom_fast_1p32V_m40C`): **`+0.2116 ns`** hold / `+9.2095 ns` (`154.85 MHz` core r2r Fmax) setup (`PL/GRT_RESIZER_HOLD_SLACK_MARGIN: 0.17`).
   - Slew / Cap: **`0` `MaxSlewViolations`, `0` `MaxCapViolations`** across all 3 corners and SRAM pins (`2` soft fanout `<= 15` from `sg13cmos5l_antennanp` Liberty load).
5. **Reset & Power-Down Hygiene (`rst_sync_n`):**
   - ASIC flip-flops do not initialize to `0` on power-on; `rst_n` passes through a dedicated **2-FF async-assert / sync-release reset synchronizer (`rst_sync_n`)** so `set_false_path` is scoped strictly to the synchronizer input while synchronous reset deassertion is fully timed across the 60 MHz clock tree (eliminating reset-release skew across cores and SRAM control logic). Deselecting the tile slot powers off the chip; RP2350 reloads IMEM/LUTs on select, and `hw_clear_go` clears `u_sram_trace` in 512 cycles.

### 8.1 Numerical Parameter Justification & Efficiency Trade-Off Matrix

| Parameter | Chosen Value | Engineering Justification & Efficiency Trade-Off |
| :--- | :---: | :--- |
| **System Clock** | **60.0 MHz** (`16.667 ns`) | Exact RP2350 demo board PLL (`120 MHz / 2`), 50% duty cycle, integer bit ratios for 10BASE-T (`6`), USB FS (`5`), USB LS (`40`), CAN (`60`), and I2C (`60`) while clearing `512×32` SRAM access (`6.69 ns`) with `~10 ns` margin. |
| **Host SPI Max Clock** | **$\le 4.0\text{ MHz}$ rec / $5.0\text{ MHz}$ max** | `f_clk / 12`; covers `~10–20 ns` TT raw pad+mux round-trip + `33–50 ns` 2-FF CDC sync/latch within `100 ns` half-period (`~30 ns` margin at `5.0 MHz`), loading `512×32` IMEM in `4.10 ms` @ `4 MHz` (`3.28 ms` @ `5 MHz`). |
| **SRAM Configuration** | **`3 × 512×32`** (`6 KB`) | Shares one verified `416.64 × 191.34 µm` macro (`19.8%` die area, `6.69 ns` access) instead of taller `1024×32` (`336.46 µm`, `7.55 ns`); **Floorplan S2-wide** (`u_sram_imem0` `[228.16, 3.78] FS`, `u_sram_imem1` `[1262.24, 3.78] FS`, `u_sram_trace` `[1262.24, 514.08] N`, `SYNTH_STRATEGY: "AREA 2"`, `SYNTH_KEEP_HIERARCHY_MODULES: ["pe_core_exec"]`, zero clock gating) opens a full `617.44 × 703.08 µm` center corridor. |
| **Prefetch Skid Depth** | **2 words** (`64 FFs/core`) | Matches exact 2-stage SRAM pipeline (`sram_ren_q` + `sram_rd_s1_q`), guaranteeing zero dropped words during stalls and steady `60 MIPS` sequential/wrap throughput. |
| **TX/RX Mealy FSMs** | **4 states** (`256 FFs` total) | Orthogonal composition with HW `N=1..7` bit-stuffer + `C0/C1_PLSE_BIT_CLKS` covers NRZ, NRZI, Manchester, Diff-Manch, BMC, Miller, RZ, and MLT-3 while saving `82%` FFs/mux area vs 16-state (`1,408 FFs`). |
| **Core TX/RX FIFOs** | **4 words × 16b** (`256 FFs`) | Sufficient buffering when paired with autonomous `chain_out` bridging and `pe_trace` `STREAM` (`2 KB` SRAM burst), avoiding `512`-FF bloat. |
| **Tri-Modal Wire Mem** | **512 × 32b** (`~+1,700` cells) | Multiplexes 16-pin RLE `CAPTURE` (+513-cycle `hw_clear_go`), 60 MHz `REPLAY` (+PRNG fuzz), and `STREAM_TX/RX` (full 1,526 B 10BASE-T MTU) onto the existing 3rd SRAM. |
| **Temporal Assert & `EQUIV`** | **2 Rules × 5 Types** (`~+700` cells) | Observes strictly unified registered `assert_bus = trace_bus` + error flags (`ASSERT_CTRL` mask `16'h3333`) with zero combinational core/crossbar impact; scaled `4 -> 2` rules in `BUG-20` keeping all 5 rule types. |
| **32-Bit Galois PRNG** | **1 LFSR** (`~+140` cells) | Maximal-length `x^32+x^22+x^2+x+1` with non-zero lockup guard (`32'hACE1_1337`), powering zero-host `MOV PRNG_LO` and `REPLAY` fuzzing. |
| **STA Sign-Off Margins** | Setup `+1.3422 ns`, Hold `+0.2116 ns` | Verified `v3.6-freeze-candidate` (`7ce2d3f`, Run `52513514220`, simulated, nominal-RC): **`65.25 MHz` core r2r Fmax** (`nom_slow`), `+0.2116 ns` (`nom_fast` hold), `PL/GRT_RESIZER_HOLD_SLACK_MARGIN: 0.17`. |

---

## 9. Multi-Layer Clean-Room Verification, Zero-Cell Force Multipliers & RP2350 Bring-Up

1. **Clean-Room Cross-Agent Golden Model (`test/clean_golden.py` — `T2.5` & `T4.1` DONE):** Authored independently from `docs/ARCHITECTURE.md` without inspecting `src/` RTL, then co-simulated against frozen `7ce2d3f` across **`1,020,134` active randomized full-PHY cycles (`5,912,715` total clock edges)**, `27/27` coverage bins, uninitialized `X` SRAM, and deselection power-down reload scenarios (`0` RTL mismatches).
2. **Zero-Cell Software & Verification Force Multipliers:**
   - **Declarative Adjudicator Compiler (`tools/adjudicate.py`, Planned Track 2):** Compiles YAML/JSON protocol + compliance specs into Z3-proved `PLSE_FSM_PORT` LUTs, `pe_assert` (`16'h3333`) registers, and self-contained bundles executable on Verilator, frozen GL, or RP2350 carrier.
   - **Static Timing & Physics Gate (`assembler/pasm.py --verify-timing`, Planned Track 2):** Computes exact `.wrap` cycle budgets, fractional divider error, 2-cycle branch refill safety at `DIV_INT >= 3`, `TIME` deadline wrap-safety, and explicit turnaround feasibility (`~93.3 ns` reactive ceiling / `~65.3 ns` I3C `T-bit` budget).
   - **Two-Hop Netlist Equivalence Proofs (`formal/verify_lec.py` — `T5.2` DONE, Run `53162479764`):** Hop A (post-synth vs. frozen `final/nl` `de4668c8...`) proved `2,964/2,964` FF bijection, `3,124/3,124` Yosys pure-combinational POs, and `55/55` `eqy` partitions PASS (`0` fail/`0` unknown). Hop B (RTL vs. post-synth) Stage B1 full-chip timed out (`3/1,788`); Stage B2 proved `11/11` modules PASS (`3,281/3,281` `$equiv`, `0` unproven).
   - **External Oracles & Host Interop (`sigrok-cli`/`scapy` `T4.3` DONE; Stock OpenOCD Planned Track 1):** Automated CI decoding of RTL and post-layout **functional Gate-Level Netlist (`GATES=yes -DFUNCTIONAL`, with static timing closed separately via multi-corner post-RCX OpenROAD STA)** VCDs via unmodified `sigrok-cli` across supported decoders (including Classical CAN 2.0B — `src/pe_plse.sv:785,854` taps TX CRC pre-stuffing so Classical CAN 2.0B `CRC-15` is hardware-native, while ISO 11898-1:2015 CAN-FD post-stuffing framing is excluded; independent clean-room Python decoders are attributed for unsupported protocols such as MIPI I3C and HDLC), `scapy` + `zlib.crc32` for 10BASE-T Ethernet, and unmodified stock **OpenOCD** (`adapter driver remote_bitbang`) over TCP for JTAG/SWD interop.
3. **Unbounded Formal Assertions (`SymbiYosys` `mode prove` + `cover` + Negative Controls — `T4.2` DONE):** `20/20` formal proofs and cover witnesses (`9/9` unbounded `k-induction` proofs incl. zero-assumption `pe_fetch` + `pe_host_spi`, `2` BMC, `9/9` cover suites with `40/40` witnesses) plus **`9/9` automated planted-bug negative controls** caught in CI.
4. **Formal Line-Code Verification (`tools/linecode_verify.py` — `T3.2` DONE):** Proves TX→RX invertibility (`9/9` binary presets `PROVED` + `MLT-3` `TX_ONLY`), synthesizes RX FSM tables, and bounds CDR clock-drift tolerance via Z3. Planned Track 2 extends this to a **`200–500` invented-protocol Z3 flexibility proof**.
5. **Pre-Freeze Random-Init 4-State GLS & Empirical AI Bug Ledger (`T5.3` DONE; `docs/AI_VERIFICATION_LOG.md`):** **`7/7` random-init 4-state GLS** (`all0`, `all1`, `seed1..5`, `2,964/2,964` FFs, `0` X/Z; SDF hit `SDF_BLOCKED_BY_ICARUS_VPI` in Icarus v13.0, with timing covered by 3-corner OpenSTA). All RTL/PD/CI defects (`BUG-01..BUG-54`) and spec amendments (`D1..D12`) are logged transparently. *(Yosys `mcy` mutation box `T5.5` is cut per `docs/IMPLEMENTATION_PLAN.md`.)*
6. **Pre-Committed Blind `drand` & Fresh-Agent Usability Trials (`docs/BLIND_TRIAL.md` + `docs/BLIND_TRIAL_ADDENDUM.md`, Pool Frozen; Draws Planned Track 2):** Commits a sealed **20-protocol pool** prior to **`v3.6-silicon-freeze`** (`aebe218` on `main`, Jan 2, 2027), plus pre-draw GL scaling and clean-room oracle rules in `docs/BLIND_TRIAL_ADDENDUM.md`. Post-freeze execution pulls a fresh public `drand` round for **5 unseen draws** on frozen GLS + `sigrok-cli` / independent oracle (`git diff v3.6-silicon-freeze -- src/ == empty`), and runs a **4–5 protocol Fresh-Agent zero-RTL usability trial** strictly from `docs/PROGRAMMING_GUIDE.md`.
7. **RP2350 Bring-Up Kit (`pico/`), Real Hardware Proof & Live GDS Viewer (Planned Tracks 4–5):** C SDK (`pico/pico_host.c`) + MicroPython (`pico/pico_harness.py`) host tooling with full 64-CSR map (`0x00..0x3F`), `<= 4.0 MHz` recommended / `5.0 MHz` max SPI0 default, and a software bit-banged `ttboard` compatibility hook (`60 MHz` `clock_project_PWM` + `tt.ui_in`/`tt.uo_out`/`tt.uio`). Real hardware proof runs either a `>= 20k-LUT` FPGA + Pico 2 (pulled forward to Jan 6–8 if acquired by Jan 6) or RP2350 Native-PIO Head-to-Head + Time-Dilated Physical Sensor Bridge (Jan 11–13), paired with `pico/self_char.py`, `docs/PMOD_HARDWARE.md`, and live GitHub Pages **`tt-gds-action/viewer`**. *(Open-loop "Two-Capture RP2350 HIL", `tools/proto_infer.py`, static HTML showcase, `mcy`, toy-protocol bloat, Pyodide/WASM playground, KiCad Pmod PCB, GDB MITM, Wireshark `extcap`, ISO CAN-FD, 16-tap crossbar delay muxes, and 512-bin HW histograms are excluded per the locked cut list in `docs/IMPLEMENTATION_PLAN.md`.)*
