<!---
Tiny Tapeout Datasheet & Jane Street ASIC Competition Submission Write-Up
-->

# Dual-Core U-PLSE Protocol Emulator ASIC

- **Top Module:** `tt_um_sandeep271958_uplse`
- **Target Technology:** IHP 130nm CMOS5L (`ihp-sg13cmos5l`), Tiny Tapeout 8×4 Tiles
- **Nominal System Clock:** **60.0 MHz** (`16.667 ns`, matched to RP2350 demo board `120 MHz / 2`)
- **Current `main` RTL Baseline:** v2.0 hardened silicon baseline (`c920d92`, `65.12 MHz`, `10/10` precheck, `20/20` GLS); v3.1 `3 × 512×32` SRAM upgrade (`docs/ARCHITECTURE.md`) has completed its `T2.0`/`T2.1` physical chassis (`s2/t20-sram-smoke`, `49022295334`) and is rolling out across Sprints S2–S5
- **License:** Apache 2.0

---

## How It Works

This ASIC is a runtime-reprogrammable, cycle-deterministic **Dual-Core Protocol Emulator** specifically architected to overcome the timing jitter, software bit-stuffing stalls, and pin-direction latency bottlenecks that limit conventional MCUs and classic programmable I/O blocks on differential, bit-stuffed, and high-rate serial protocols.

Each of the two symmetric cores combines:

1. **18-Bit Single-Cycle Micro-Engine Core (`src/pe_core.sv`):**
   - **32 × 18-bit synchronous instruction memory** implemented with a balanced 2-stage read mux (`gen_imem_mux1` -> `comb_imem_mux2`) and zero-overhead hardware `.wrap_target` / `.wrap` loops.
   - **8-opcode ISA v2.0** (`JMP`, `WAIT`, `IN`, `OUT`, `PUSH/PULL`, `MOV`, `SET`, `IRQ`) with concurrent **3-bit Dynamic OE Side-Set (`[17:15]`)** and **4-bit inline cycle delay (`[14:11]`)**.
   - **Single-cycle tristate turnaround (`SS_OE`)** enabling zero-bubble half-duplex protocols such as **I2C** and **ARM SWD**.
   - **16.8 fixed-point fractional clock divider** supporting exact non-integer baud rates (e.g., 115200 baud @ 60.0 MHz via `DIV_INT=65, DIV_FRAC=27`, ~0.0020% error).
   - **Dual 4-word × 16-bit FWFT FIFOs (`src/pe_fifo.sv`)** + bidirectional 16-bit OSR/ISR shifters (`src/pe_shifter.sv`) with configurable autopull/autopush thresholds (`1..16`).

2. **Universal Physical-Layer Shaper Engine — U-PLSE (`src/pe_plse.sv`):**
   - **7 Line Coding Modes + `DIFF_OUT`:** `DIRECT` (`000`), `NRZI` (`001`), `NRZI_INV` (`010`), `MANCHESTER_IEEE` (`011`: IEEE 802.3 `1`=L→H, `0`=H→L), `MANCHESTER_THOMAS` (`100`), `DIFF_MANCHESTER` (`101`), and `RZ` (`110`), plus complementary differential driving (`tx_p`/`tx_n`).
   - **Programmable Bit-Stuffer (`N=1..7`):** Supports ones-only (`USB`/`HDLC`, `stuff_pol=0`) and identical-polarity (`CAN 2.0B`, `stuff_pol=1`) bit stuffing with autonomous `plse_hold` back-pressure that stalls the micro-engine for exactly one physical bit time whenever a stuff bit is injected—removing timing drift without inflating microcode size.
   - **Configurable 16-Bit CRC/LFSR Engine:** Supports CRC-5 (`0x0005`), CRC-8 (`0x0007`), CRC-15 (`0x4599`), and CRC-16 (`0x8005` / `0x1021`), reflected or non-reflected, readable mid-stream via `MOV OSR, ~CRC` / `IN CRC` or Host SPI (`CORE*_CRC_VAL`).
   - **2–5 Stage Consensus Deglitch Filter:** Synchronizes and filters raw pin inputs (`uio[7:0]` and `ui_in[7:3]`) before `WAIT`/`IN`/`MOV`.

3. **Registered 24-Pin Crossbar & Host SPI Slave (`src/pe_crossbar.sv`, `src/pe_host_spi.sv`):**
   - Memory-mapped **Host SPI Mode 0 slave** (`0x00..0x22`) supports register R/W, burst 18-bit imem programming (`CMD=10`), and FIFO word streaming (`CMD=11`).
   - Glitch-free edge-registered pad outputs (`uo_out`, `uio_out`, `uio_oe`) with hardware **open-drain modulation** (`OD_I2C` on `uio[1:0]`, `OD_CAN` on `uio[4]`), **pad bypass (`BYPASS_PADS`)**, and zero-cable **internal loopback (`LOOPBACK_01`, `LOOPBACK_10`)**.

---

## Conceptual Floorplan & Signal Architecture (8×4 Tiles)

```text
+-----------------------------------------------------------------------+
|              tt_um_sandeep271958_uplse (ihp-sg13cmos5l, 8x4)        |
|                                                                       |
|  +---------------------------+     +-------------------------------+  |
|  |  pe_host_spi (0x00..0x22) |<--->| Shared Inter-Core IRQ Flags   |  |
|  |  SPI Mode 0 Slave + Cfg   |     | (W1C Host + WAIT/SET/CLR IRQ) |  |
|  +-------------+-------------+     +---------------+---------------+  |
|                |                                   |                  |
|      +---------v---------+               +---------v---------+        |
|      |   u_core0 (PIO)   |               |   u_core1 (PIO)   |        |
|      | 32x18 imem + 16.8 |               | 32x18 imem + 16.8 |        |
|      | 4x16 TX/RX FIFOs  |               | 4x16 TX/RX FIFOs  |        |
|      +---------+---------+               +---------+---------+        |
|                |                                   |                  |
|      +---------v---------+               +---------v---------+        |
|      |  u_plse0 (Shaper) |               |  u_plse1 (Shaper) |        |
|      | Line/Stuff/CRC/Fl |               | Line/Stuff/CRC/Fl |        |
|      +---------+---------+               +---------+---------+        |
|                |                                   |                  |
|      +---------v-----------------------------------v---------+        |
|      |        u_crossbar (Registered 24-Pin Boundary)        |        |
|      |  OD_I2C / OD_CAN / LOOPBACK_01 / LOOPBACK_10 / MISO   |        |
|      +-------------------------------------------------------+        |
|      ui_in[7:0]            uo_out[7:0]           uio[7:0]             |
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

### UART 8N1 TX (115200 baud @ 60 MHz `DIV=65 + 27/256`; Expect Waveform at `DIV_INT=1`, `'JS'`)
```text
UART_TX   ~\_/\/\_/\/\/~\_/\/\/
Notes:    ISJ=0x4A  PSS=0x53  P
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

| Protocol | Program File(s) | Key Hardware Features Used |
| :--- | :--- | :--- |
| **UART TX / RX** | `uart_tx.pasm`, `uart_rx.pasm` | 16.8 fractional baud divider, mid-bit sampling, framing-error check |
| **SPI Modes 0–3** | `spi_master.pasm`, `spi_slave.pasm` | Concurrent Side-Set `SCLK`, full-duplex OSR/ISR autopull/autopush |
| **I2C Controller & Target** | `i2c_ctrl.pasm`, `i2c_target.pasm` | `OD_I2C` hardware open-drain, `SS_OE` ACK turnaround, `WAIT` clock stretch |
| **ARM SWD Host** | `swd_host.pasm` | Single-cycle Dynamic OE turnaround (`PIN 6` bidirectional `SWD_DIO`) |
| **USB 1.5 Mbps Low-Speed** | `usb_ls_tx.pasm`, `usb_ls_rx.pasm` | `NRZI`, `N=6` ones-stuffer + `plse_hold`, reflected `CRC-16`, `SET PLSE` `SE0` |
| **CAN 2.0B Controller** | `can_tx.pasm` | `N=5` identical-polarity stuffer (`stuff_pol=1`), `CRC-15` (`0x4599`), `OD_CAN` |
| **10BASE-T Ethernet** | `eth_tx.pasm` | `MANCHESTER_IEEE` mid-bit transitions + complementary `DIFF_OUT` |
| **Dual-Core BIST Loopback** | `loopback_dual.pasm` | Internal `LOOPBACK_01` crossbar route + IRQ synchronization |

---

## Verification Methodology (Formal, Constrained Random & AI-Assisted Co-Verification)

Verification is architected as a **three-layer closed-loop stack** comparing RTL (`src/`), Formal SVA monitors (`formal/`), Gate-Level Netlists (`gl_test`), and our cycle-accurate Golden Reference ISA/U-PLSE simulator (`test/sim_golden.py`):

1. **Formal Verification (`SymbiYosys` / `Yosys` / `Bitwuzla` / `Verilator --assert`):**
   - Five SystemVerilog Assertion (`ifdef FORMAL`) monitors (`pe_fifo_formal`, `pe_plse_formal`, `pe_core_formal`, `pe_crossbar_formal`, `pe_top_formal`) are instantiated directly across `src/pe_fifo.sv`, `src/pe_plse.sv`, `src/pe_core.sv`, `src/pe_crossbar.sv`, and `src/tt_um_sandeep271958_uplse.v` (compatible with both Verilator `-DFORMAL --assert` and open-source Yosys `read -formal`).
   - Nine SymbiYosys tasks in `formal/pe_formal.sby` prove bounded safety invariants (`bmc`) and reachability witnesses (`cover`) using `smtbmc bitwuzla`:
     - **FIFO Safety:** Non-overflow on full writes, non-underflow on empty reads, `0 <= count <= 4`, and synchronous `rst_n`/`sw_rst` pointer zeroing.
     - **U-PLSE Bit-Stuffing & Zero-Drop Hold:** Proven invariant that `stuff_cnt <= stuff_n` (`< stuff_n` for `N > 1` or `stuff_pol=0`) and `plse_hold` deterministically stalls `pe_core` whenever a stuffed/hold bit is in flight.
     - **Micro-Engine Safety & Deadlock Freedom:** Bounded `pc < 32`, synchronous reset of `pc`/`delay_cnt`/`exec_pending`/`stalled_out`, and guaranteed 1-cycle stall release on non-blocking instructions.
     - **Crossbar Pad Safety & Interrupt Integrity:** Formal proof that open-drain `OD_I2C`/`OD_CAN` never actively drive logic `1` onto shared buses, `BYPASS_PADS` tri-states all external `uio_oe`/`uo_out[7:2]`, and shared `IRQ_FLAGS` reset/W1C clears cleanly.

2. **Constrained-Random & Differential Co-Simulation (`Verilator 5.051` + `Cocotb` + `sim_golden.py`):**
   - Every testbench drives identical pin stimuli (`rst_n`, `ena`, `ui_in[7:0]`, `uio_in[7:0]`) into both the compiled RTL DUT (`Verilator` native C++ / `Cocotb`) and `ProtocolEmulatorGolden`, verifying **bit-exact, cycle-exact output equality** on `uo_out[7:0]`, `uio_out[7:0]`, and `uio_oe[7:0]` at **every single clock cycle**.
   - Across **20 differential & protocol suites**, the suite executes **40,350+ constrained-random & multi-protocol cycles** (including randomized Host SPI transactions, randomized fractional baud rates, exhaustive 256-byte USB/CAN stuffing tests, 1,000-payload CRC sweeps, runtime firmware reprogramming, framing-error & ACK-stretch fault injection, and `--x-initial unique` state fuzzing) with **0 mismatches** — achieving **90.7% line coverage (`342/377`)** and **93.8% branch coverage (`364/388`)**.
   - Post-layout **functional Gate-Level Simulation** (`GATES=yes SIM=icarus`, `-DFUNCTIONAL` IHP standard-cell Verilog models; multi-corner static timing is closed separately via post-RCX OpenROAD STA) replays the 20-test Cocotb suite directly against the synthesized/routed IHP CMOS5L netlist (`gl_test`: `20/20` PASS on `c920d92`, with `test_randomized_10k_cycles` capped at `300` cycles in `GATES=yes` vs. `11,000` cycles in RTL to fit CI walltime).

3. **AI-Assisted Verification & Root-Cause Closure:**
   - **Differential Divergence Triage:** Automated trace minimization isolated subtle cycle-boundary corner cases between Python golden semantics and Verilog evaluation — notably resolving shared `IRQ_FLAGS` Host W1C vs. dual-core `IRQ SET` priority in `tt_um_sandeep271958_uplse.v` and eliminating a Yosys dynamic loop-index latch inference (`comb_execute.k`) in `pe_core.sv`.
   - **Formal & Toolchain Synthesis Closure:** Converted SV2012 `bind ... (.*)` blocks into Yosys-native `` `ifdef FORMAL `` instances and refactored monolithic `depth 40` Z3 queries into compositional `bitwuzla` unit + SoC proofs so SymbiYosys completes in CI without solver timeout.
   - **Physical STA Feedback Loop:** Analyzed Post-CTS/Post-GRT OpenROAD logs to resolve early hold-buffer over-insertion and mux congestion, closing the `c920d92` v2.0 baseline at **`65.12 MHz`** slow corner (`+1.3103 ns` setup, `+0.1047 ns` fast hold, `27,513` stdcells, `30.98%` util, `0.03%` worst IR drop, `0` KLayout DRC/LVS/Antenna/MaxSlew/MaxCap, `10/10` precheck) and proving the `T2.0`/`T2.1` `3 × 512×32` SRAM chassis (`49022295334`: `0.02%` IR drop, `0` KLayout DRC, Netgen LVS match, `10/10` precheck, `3/3` GLS).

---

## How to Test

### 1. Local Simulation & Differential Verification (Already Verified Locally)
```bash
# Assemble any .pasm program to 18-bit machine words
python3 assembler/pasm.py assembler/programs/uart_tx.pasm --disasm

# Run standalone Golden Reference + Assembler tests (13/13 OK)
python3 test/test_golden.py

# Build and run Verilator 5.051 differential RTL vs. Golden tests (20/20 PASS)
python3 test/verilator_harness.py --module \
  test_core test_plse test_uart test_spi test_i2c test_usb test_protocols

# Optional: measure merged RTL line + branch coverage locally
python3 test/verilator_harness.py --rebuild --coverage --module \
  test_core test_plse test_uart test_spi test_i2c test_usb test_protocols
```

### 2. CI / Full PDK Verification Flows (Configured for GitHub Actions)
- **SymbiYosys Formal Proofs (`formal/pe_formal.sby`):** `sby -f formal/pe_formal.sby`
- **Cocotb RTL Simulation (`test/Makefile`):** `make -C test SIM=verilator`
- **LibreLane `ihp-sg13cmos5l` GDS & Multi-Corner STA (`.github/workflows/gds.yaml`):** Hardens `tt_um_sandeep271958_uplse` across `8×4` tiles via `TinyTapeout/tt-gds-action@ttihp27a` (`pdk: ihp-sg13cmos5l`) with `src/config.json` and `src/constraint.sdc`.
- **Gate-Level Simulation (`test/Makefile`):** `make -C test GATES=yes SIM=icarus` (automatically picks up `test/gate_level_netlist.v` in CI `gl_test` or local `runs/wokwi/final/nl/tt_um_sandeep271958_uplse.nl.v`).

---

## External Hardware & Pinout

The ASIC connects directly to a Tiny Tapeout carrier / **Raspberry Pi Pico 2 (RP2350)** at **`60.0 MHz`** (`120 MHz / 2`, Host SPI **2-FF CDC synchronized** up to **`5.0 MHz` (`f_clk / 12`)**) using `pico/` (`pico/pico_host.c`, `pico/pico_harness.py`, `pico/pin_mapping.md`). Protocol pins use a protocol-neutral assignment:

- **Dedicated Inputs (`ui_in[7:0]`):** `[0]=HOST_CS_N`, `[1]=HOST_SCLK`, `[2]=HOST_MOSI`, `[3]=EXT_TRIG_IN`, `[7:4]=PROTO_IN[3:0]`
- **Dedicated Outputs (`uo_out[7:0]`):** `[0]=HOST_MISO`, `[1]=STATUS_IRQ`, `[7:2]=PROTO_OUT[5:0]`
- **Bidirectional (`uio[7:0]`):** `[7:0]=PROTO_IO[7:0]`

> **Verification Summary (Honest Executed Scope):** Local regression runs **13/13** golden unit tests, **20/20** Verilator cycle-exact differential co-simulation tests (plus asymmetric jittered SPI CDC verification, **0** mismatches), and strict Verilator `-Wall` & `-DFORMAL --assert` lint (**0** warnings). SymbiYosys bounded proofs (`sby`), Cocotb (`make -C test SIM=verilator`), Docs check (`tt_tool.py --check-docs`), LibreLane (`ihp-sg13cmos5l` GDS/KLayout-DRC/LVS/STA), and post-layout GLS (`GATES=yes`) execute in GitHub Actions (`.github/workflows/`); see [docs/TIMING_CLOSURE.md](TIMING_CLOSURE.md) for observed baseline metrics and Sprint S1/S2 STA closure status.
