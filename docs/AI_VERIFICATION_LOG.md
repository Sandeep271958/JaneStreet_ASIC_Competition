# Empirical AI Verification & Clean-Room Bug Ledger

> **Competition Alignment:** Following Jane Street's Hardware competition emphasis on independent verification of AI-accelerated silicon and Tiny Tapeout's reset/power-down guidance, this ledger records the clean-room isolation protocol, every specification gap surfaced by clean-room re-implementation, and every real hardware/physical bug caught by independent verification across Sprints S1–S2.

---

## 1. Clean-Room Cross-Agent Isolation Protocol (`T2.5`)

Comparing a golden reference model written by the **same agent in the same context window** as the RTL runs the risk of *shared blind spots* ("echo-chamber" differential testing): if an engineer or model misreads a requirement in both `src/` and `sim_golden.py`, self-consistency tests pass `100%` while real silicon breaks.

To eliminate shared blind spots during **Milestone `T2.5`**:

1. **Strict Agent & Workspace Isolation:** An independent subagent (`clean_room_verifier`, conversation ID `5b3035bd-c66f-4bc3-a816-828372f066b6`) was tasked with implementing a fresh cycle-accurate reference model ([`test/clean_golden.py`](../test/clean_golden.py)) strictly from [`docs/ARCHITECTURE.md`](ARCHITECTURE.md).
2. **Information Firewall Enforced:**
   - **Allowed Reads:** [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) and its own [`test/clean_golden.py`](../test/clean_golden.py).
   - **Prohibited Reads:** `src/`, [`test/sim_golden.py`](../test/sim_golden.py), `assembler/`, `formal/`, [`docs/JOURNAL.md`](JOURNAL.md), and [`docs/IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md).
3. **Only Two Channels Crossed the Barrier During Triage:**
   - **Black-box mismatch vectors** from `VerilatorDut` vs `CleanEmulatorModel` (`cycle`, `ui_in`, `uio_in`, `rst_n`, `ena`, and pin outputs `uo_out`, `uio_out`, `uio_oe`), and
   - **Explicit spec clarifications** committed into [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) §7.3–§7.4 whenever clean-room authoring or randomized differential fuzzing uncovered an underspecified hardware contract.

---

## 2. Empirical RTL & Physical Bug Ledger (`BUG-01` .. `BUG-08`)

Every entry below is an observed defect caught by automated verification or physical sign-off tools prior to tapeout—especially **independent** gates (`BUG-07` and `BUG-08` were missed by same-author golden testing and caught directly by clean-room `T2.5`).

| ID | Phase / Task | Module / Script | Symptom & Root Cause | Gate That Caught It | Fix & Evidence |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`BUG-01`** | **S1 (`T1.2`)** | `src/pe_host_spi.sv`, `docs/ARCHITECTURE.md` | External SPI sampled `CS_N`/`SCLK`/`MOSI` with 1-FF edge detection and claimed `24 MHz` (`f_clk/2`) turnaround. Async pads risked metastability and Mode-0 MISO reads could not close `50 ns` at `10 MHz` through a secondary crossbar flop. | Judge PD/CDC audit + Mode-0 turnaround budget analysis | Added dedicated 2-FF CDC synchronizers (`*_sync_q`), routed `HOST_MISO` (`uo_out[0]`) directly from registered `miso_bit_reg` (bypassing secondary crossbar FF), and specified `<= 5.0 MHz` (`f_clk/12`). |
| **`BUG-02`** | **S2 (`T2.0`)** | `scripts/trim_sram_lef.py`, `odb_stripes.py`, `librelane_plugin_sram_pdn.py` | OpenROAD `26Q4` `IRDropReport` classified full-height `Metal4` power stripes across the macro's phantom `Metal4 OBS` band (`y = 39.085..45.205 um`) as shorts; Netgen LVS lacked `RM_IHPSG13` `\VDD!`/`\VSS!`/`\VDDARRAY!` backslash escapes; edge macro columns overlapped bottom harness pins. | LibreLane `IRDropReport` + Netgen LVS + TT pin clearance check (`T2.0`) | Trimmed only OpenROAD's temporary LEF view of that phantom `Metal4 OBS` band, normalized Netgen backslash power nets, placed all `3x 512x32` macros at `x = [228.16, 722.72, 1217.28]` (`0/104` blocked pin columns). Verified `0.02%` IR drop, `0` KLayout DRC, Netgen LVS match (Run `49022295334`). |
| **`BUG-03`** | **S2 (`T2.2a`)** | `src/pe_core.sv`, `src/pe_host_spi.sv`, `src/tt_um_sandeep271958_uplse.v` | External protocol pads lacked 2-FF CDC (`ui_in[7:3]`, `uio_in`), async `rst_n` lacked synchronous release (`rst_sync_n`), and Host SPI sideband strobes + SRAM `.A_MEN` lacked `ena` gating during tile deselection. | S2 reset/freeze audit & Verilator `T2.2a` tests | Added `rst_sync_pipe`, 2-FF pad synchronizers in `pe_crossbar.sv`, `ena` gating on Host SPI strobes, and `.A_MEN(sram_men_q & ena)` across all `3` SRAM macros. |
| **`BUG-04`** | **S2 (`T2.2b`)** | `formal/pe_fetch_tb.sv` | SymbiYosys unbounded `mode prove` caught `PROCASSINIT` errors and over-constrained `wrap` assumptions under symbolic SRAM data initialization. | `formal-symbiyosys` CI (`sby` `mode prove`) | Removed `PROCASSINIT` pragma and relaxed formal wrap/cover assumptions so unbounded k-induction passes cleanly (CI Run `49114394755`). |
| **`BUG-05`** | **S2 (`T2.4`)** | `src/tt_um_sandeep271958_uplse.v:491-492` | `map_v31_to_v20_line_ctrl` S2 compatibility bridge mapped `c*_plse_cfg[9:7]` with reversed bit order instead of `{c*_plse_cfg[7], c*_plse_cfg[9:8]}`, misrouting `half_bit_en` and `init_state[1:0]` for NRZI/Manchester/RZ modes while single-register R/W tests in `T2.3` stayed green. | Native Verilator `test_all_line_modes_differential` & `test_can_and_eth_tx_differential` | Corrected slice packing to `{c*_plse_cfg[7], c*_plse_cfg[9:8]}` in commit `2a66613` (`22/22` Verilator differential tests pass). |
| **`BUG-06`** | **S2 (`T2.4`)** | `src/sram_bb.v` | Unconditional `(* blackbox *)` on `RM_IHPSG13_1P_512x32_c2_bm_bist` caused SymbiYosys `top_bmc` prep failure (`rc = 16`). | `formal-symbiyosys` CI Run `491190...` | Guarded with `` `ifndef FORMAL `` and added a Yosys `` (* anyseq *) `` formal whitebox stub in commit `423983b` (CI Run `49119414525` `PASS`). |
| **`BUG-07`** | **S2 (`T2.5`)** | `src/pe_crossbar.sv`, `src/tt_um_sandeep271958_uplse.v`, `test/sim_golden.py`, `test/test_t23_top_v31.py` | **Clean-Room Catch:** `STATUS_IRQ` (`uo_out[1]`) only checked `(irq_flags != 8'd0)` and omitted `c0_brkpt_hit \| c1_brkpt_hit \| trace_full`, contradicting the documented alert spec (`docs/ARCHITECTURE.md` §2.1 & §3.2). Same-author `test/sim_golden.py` mirrored the same omission and `test/test_t23_top_v31.py` never checked `uo_out[1]` on `@BRKPT`. | **Clean-room [`test/clean_golden.py`](../test/clean_golden.py)** during `test_2_clean_room_isa_v31_directed` | Added `alert_irq` input (`c0_brkpt_hit \| c1_brkpt_hit \| TRACE_STUB_FULL`) to `pe_crossbar.sv` & `tt_um_sandeep271958_uplse.v`, updated `sim_golden.py`, and added explicit `STATUS_IRQ` (`uo_out[1]`) assert/clear check in `test_t23_top_v31.py`. |
| **`BUG-08`** | **S2 (`T2.5`)** | `src/pe_host_spi.sv:364,383` | **Clean-Room Randomized Catch (Cycle `1,028,247`, `Round 21`):** `pe_fifo.sv` exposes combinational fallthrough `assign rd_data = mem[rd_ptr];`, and `pe_host_spi.sv` returned raw `c*_rx_fifo_rdata` without masking on `c*_rx_empty`. Host SPI reads of an empty `C*_RX_FIFO` leaked stale previously-popped ring-buffer words instead of `16'h0000` (expected by both `sim_golden.py` and `clean_golden.py`). Directed tests never popped an empty FIFO over a dirty slot. | **Clean-room [`test/test_t25_clean_room.py`](../test/test_t25_clean_room.py)** (`test_3` at Cycle `1,028,247`) | Gated `REG_C0_RX_FIFO` and `REG_C1_RX_FIFO` readback muxes with `c*_rx_empty ? 16'd0 : c*_rx_fifo_rdata` in `src/pe_host_spi.sv` and locked behavior in [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) §7.4.4. |

---

## 3. Specification Underspecification Ledger (`SPEC-01` .. `SPEC-24`)

Authoring `test/clean_golden.py` solely from [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) and diffing `1,132,180+` clock edges against Verilator exposed **24 subtle architectural/timing contracts** that were previously implicit in RTL. Locking all 24 into [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) §7.3–§7.4 ensures any future clean-room model or third-party SDK can reproduce bit-exact chip behavior without reading RTL.

| ID | Phase | Contract Surface | Underspecified Behavior Closed in `docs/ARCHITECTURE.md` |
| :--- | :--- | :--- | :--- |
| **`SPEC-01`..`SPEC-13`** | `T2.5` authoring | §7.3 & §7.4.1–§7.4.4 | Reset defaults (`DIV_INT=1`, `WRAP_END=0x1F`, `SHIFT_CTRL=0x1210`, `PIN_BASE`, `PIN_SIDE=0x03FF`, `PIN_WIDTH=0x11`, `TRACE_TRIG_MASK=0xFFFF`, `PLSE_CRC_*`), `rst_sync_pipe` shifting on `ena==0`, SPI header MISO = `SYS_STATUS[7:0]`, `PLSE_CRC_CTRL` `0xBF` read mask & `PLSE_CRC_INIT` reset pulse, `MOV src 4..9`, internal `STATUS` 8-bit map, blocking `CDR_SYNC`, unsigned 16-bit `TIME WAIT`, `Core 1 > Core 0` pin override, `Host > C1 > C0` `XBAR_OD_MASK`, `sw_rst` pre-edge crossbar sample. |
| **`SPEC-14`** | `T2.5` Cycle `23333` | §7.4.4 Crossbar & `STATUS_IRQ` | `pe_crossbar` latches `comb_val`/`comb_oe` from **combinational next-state core outputs (`c*_next_*`)** (falling back to pre-reset state on `sw_rst`) while using pre-edge `xbar_ctrl`/`xbar_od_mask` and `next_core_irq_flags \| pre_brkpt \| pre_trace_full` for `STATUS_IRQ`. |
| **`SPEC-15`** | `T2.5` triage | §7.4.3 `PLSE_PAT_MATCH` | Zero mask `PLSE_PAT_MATCH[7:0] == 8'h00` evaluates `plse_pat_status = 0` (unless `PLSE_FILT[3]` legacy SE0 mode is `1`). |
| **`SPEC-16`** | `T2.5` triage | §7.4.1 & §7.4.4 CRC Reset | `PLSE_CRC_VAL` initializes to `0x0000_FFFF` (`PLSE_CRC_INIT & crc_mask`) on reset and reloads current `PLSE_CRC_INIT & crc_mask` on `sw_rst`. |
| **`SPEC-17`** | `T2.5` Cycle `23296` | §7.4.2 SPI `T` vs `T+1` | On SPI commit edge `T`, combinational strobes (`imem_wr`, `tx_push`, `rx_pop`, `sw_rst`, `dbg_step`, `irq_host_clr`, `plse_fsm_wr`, `trace_rd_pop`) fire on `Cycle T`, whereas registered CSR flops (`SYS_CTRL[0,1,4,5]`, `DIV_*`, `WRAP_*`, `PIN_*`, `XBAR_*`, etc.) become visible on `Cycle T+1`. |
| **`SPEC-18`** | `T2.5` Cycle `23848` | §7.4.2 `@BRKPT` + `dbg_step` | `dbg_step_c*` W1P clears `brkpt_hit` and latches `brkpt_step_armed_q <= 1` at `posedge T` (independent of `div_cnt`), advancing the halted `@BRKPT` instruction starting on the next `core_clk_en` cycle $\ge T+1$. |
| **`SPEC-19`** | `T2.5` Cycle `24372` | §7.4.3 Global `timestamp_q` | `timestamp_q` increments `+1` (`mod 2^16`) at `posedge T` after active execution, so `TIME`, `MOV TIMESTAMP`, and `ALU srcA=7` observe pre-edge `timestamp_q`. |
| **`SPEC-20`** | `T2.5` Cycle `36811` | §7.4.3 Divider & `CDR_SYNC` | `core_en && div_cnt == 0 && !fetch_stall` reloads `div_cnt <= eff_div - 1` and updates `frac_accum` even during stalled instruction cycles (`WAIT`/`BLOCK`/`BRKPT`); `CDR_SYNC` reloads `clamp((DIV_INT >> 1) + trim, 1, DIV_INT) - 1` without advancing `frac_accum`. |
| **`SPEC-21`** | `T2.5` Cycle `80199` | §7.4.3 `OUT` Single-Pop Rule | `did_pre_pull` limits active `OUT` instructions with `autopull` to at most one `TX_FIFO` pop per cycle even when `cnt >= eff_pull_thresh`. |
| **`SPEC-22`** | `T2.5` Cycle `220364` | §7.4.4 Sync Pre-Edge FIFOs | `TX_FIFO`/`RX_FIFO` evaluate `full`/`empty`/`peer_tx_fifo_full` strictly from pre-edge `count`; simultaneous `host_rx_pop` captures pre-edge head and pops at `posedge T` after cores run; empty `C*_RX_FIFO` reads return `16'h0000`. |
| **`SPEC-23`** | `T2.5` Cycle `319938` | §7.4.3 Chain Overflow Flag | `PUSH (chain=1, blk=0)` into a full peer `TX_FIFO` drops the word, clears `ISR`, and sets `rx_ovf` identically to local `RX_FIFO` overflow. |
| **`SPEC-24`** | `T2.5` Cycle `1071438` | §7.4.4 Full 24b `ext_bus` | Crossbar input `ext_bus[23:0]` exposes all bits `{ui_in_sync1[7:0], uo_out[7:0], uio_in_sync1[7:0]}` (including `uo_out[1:0]` `MISO`/`STATUS_IRQ` and 2-FF synced `ui_in[2:0]`). |

---

## 4. Verified Test & Execution Summary (`T2.5` Final RTL State)

All suites below were executed locally after the final RTL edit (`BUG-07` + `BUG-08` fixes) using Verilator `5.051` (`--x-initial unique --x-assign unique`) with real behavioral IHP `RM_IHPSG13_1P_512x32_c2_bm_bist` SRAM models (`-DFUNCTIONAL`):

| Suite | Command | Verified Result | Notes |
| :--- | :--- | :--- | :--- |
| **Python Golden + Assembler** | `python3 test/test_golden.py` | **13 / 13 OK** | Covers all ISA v3.1 opcodes, assembler `.wrap` + bubble checks, protocol golden models. |
| **`T2.2b` Fetch + Real SRAM** | `python3 test/test_t22b_fetch_core.py` | **4 / 4 PASS** | 0-bubble `60 MIPS` streaming, 10/10 branch-bubble matrix, 11,500 random stall/`ena=0`/`EXEC` cycles, ISA v3.1 + tags. |
| **`T2.3` Top-Level Integration** | `python3 test/test_t23_top_v31.py` | **8 / 8 PASS** | Register map `0x00..0x3F`, high-SRAM `CMD 10` burst, zero-host `chain_out`, `@BRKPT` + `STATUS_IRQ` + `dbg_step`, parity err, `XBAR_OD_MASK`, `0xDEAD_BEEF` Trace stub, `ena=0` & async `rst_n`. |
| **Native Verilator Differential** | `python3 test/verilator_harness.py --module test_core test_plse test_uart test_spi test_i2c test_usb test_protocols` | **22 / 22 PASS** | Includes `225,042` randomized differential cycles (`0` mismatches) + `test_sram_x_init_and_deselection_reload`. |
| **`T2.5` Clean-Room Suite** | `python3 test/test_t25_clean_room.py` | **4 / 4 PASS** | `test_1` SPI/high-SRAM + `test_2` directed ISA v3.1 + `test_3` **`106,100` active randomized cycles (`1,132,180` total clock edges incl. SPI, `0` mismatches)** vs isolated [`test/clean_golden.py`](../test/clean_golden.py) + `test_4` uninit `X`-poisoned SRAM speculative-prefetch test (`DIV_INT=1,2,3`) & deselection + fresh-instance power-cycle reload. |
| **Remote CI (`s2/v31-sram-core`)** | GitHub Actions `test` & `docs` | **PASS (`d098010`)** | `test` Run [`49140508137`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/49140508137) (`formal-symbiyosys` 34s, `golden-and-verilator` 1m14s incl. `test_t25_clean_room.py`, `cocotb-rtl` 1m47s); `docs` Run [`49140508201`](https://github.com/Sandeep271958/JaneStreet_ASIC_Competition/actions/runs/49140508201) (33s). |
