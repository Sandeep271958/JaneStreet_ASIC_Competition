# Pre-Draw Blind-Trial Execution Addendum — U-PLSE v3.6

> **Timing & Integrity Attestation:** This addendum is pre-committed **strictly before** any public `drand` `quicknet` beacon draw. [`docs/BLIND_TRIAL.md`](BLIND_TRIAL.md) remains **byte-identical** to tag `v3.6-silicon-freeze` (`aebe218`), and its §4 execution log remains **`PENDING`**. No protocol indices have been drawn, and zero edits have been made to frozen silicon, SDCs, PDN scripts, `info.yaml`, or `.github/workflows/gds.yaml`.

---

## 1. Frozen Silicon & Pool Anchors

| Anchor | Value |
| :--- | :--- |
| **Hard Silicon Freeze Tag** | `v3.6-silicon-freeze` (`aebe218` on `main`, merge `ca2ad81`, silicon `7ce2d3f`) |
| **`final/gds` SHA-256** | `c120c1d16843d6b0afceabb9eb6cc72a1b50130dc67fe4b5d8bffc2b416ea164` |
| **`final/oas` SHA-256** | `500bd3807294b5a8264c3cc885cccc2503a73eb988b1ceb471e52ee118d1dfba` |
| **`final/nl` SHA-256 (4-State GL Netlist)** | `de4668c89c014d935cd14a8aac63cf6a253d93e595dcf3a69339fd8ffbbf801d` |
| **Unmodified `docs/BLIND_TRIAL.md` SHA-256** | `d5f03860a99fc08ce2cf336faa91314db8fa0e679ef5d91c695f4ce96293ca42` |
| **Mandatory Post-Freeze Diff Gate** | `git diff v3.6-silicon-freeze -- src/ src/config.json src/constraint.sdc src/constraint_pnr.sdc src/pdn_cfg.tcl buffer_sram_pins.tcl librelane_plugin_sram_pdn.py odb_stripes.py trim_sram_lef.py info.yaml docs/BLIND_TRIAL.md .github/workflows/gds.yaml` == **`0` lines** |

All pre-silicon Verilator and frozen 4-state gate-level simulation results are explicitly labeled **simulated**.

---

## 2. Pre-Committed Execution Rules (Binding for All 5 `drand` Draws)

### Rule A — Scaled Bit-Rate Rule for 4-State Gate-Level Simulation (`Icarus Verilog v13.0`)

Slow millisecond-scale protocols in the sealed 20-protocol pool (e.g., `01` DHT22/AM2302, `02` Sony SIRC, `03` Philips RC-5, `04` Morse/CW, `05` Wiegand-26, `07` M-Bus `2,400 bps`, `13` NMRA DCC, `14` DALI `1,200 bps`, `15` SMPTE LTC, `16` TI HDQ) can require tens of millions of `60 MHz` clock edges per single frame, which is intractable inside 4-state gate-level Icarus Verilog (`vvp`) simulation.

To keep every drawn protocol testable on frozen post-PnR 4-state silicon without altering behavior:

1. **Full Nominal Wire Rate on Native Verilator:** Every drawn protocol **must** execute at its **full nominal wire rate** (at `60.0 MHz`, respecting exact integer/fractional timing and physical turnaround limits) in Native Verilator simulation against the unmodified external or clean-room oracle.
2. **Deterministic Integer-Scaled Divider Rate on 4-State Icarus GL:** On the frozen flattened post-PnR netlist (`test/gate_level_netlist.v`, SHA-256 `de4668c8...`), slow protocols may execute with a **deterministic integer-scaled clock divider** (`DIV_INT`, `DIV_FRAC`, and `C*_PLSE_BIT_CLKS` only) while keeping ALL of the following strictly identical to the nominal Verilator run:
   - Exact `.pasm` instruction words (same `512×32` odd-parity IMEM payload)
   - Exact 4-state `PLSE_FSM_PORT` TX/RX Mealy LUTs
   - Exact bit-stuffer, destuffer, CRC polynomial/init/ctrl/residue, `XBAR_OD_MASK`, and `pe_assert` register configurations
   - Exact wire frame payloads, start/stop/parity/checksum framing, and pin routing
3. **Mandatory Disclosure & Zero-X/Z Gate:** Each draw's result table must explicitly log the **nominal rate**, the **GL scale factor** (e.g., `1x` unscaled vs. `100x` divider-scaled), the **GL cycle count**, and **`0` X/Z states** on `uo_out`, `uio_out`, and `uio_oe`. Scaling never excuses a timing or turnaround failure: physical turnaround feasibility (`~93.3 ns` reactive ceiling / `~65.3 ns` I3C `T-bit` budget) is checked against the **unscaled nominal rate**.

### Rule B — Clean-Room Independent Oracle Rule

Any drawn protocol that lacks an upstream `libsigrokdecode` decoder in the CI runner's `sigrok-cli -L` output (or requires protocol-layer framing/checksum verification beyond an upstream physical-layer decoder such as `uart`) **must** be verified as follows:

1. **External-Spec-Only Derivation:** Author a standalone Python reference decoder strictly from the external public protocol specification (IEC/ISO/SAE/ITU/vendor datasheet). Record the exact specification citation and `sigrok-cli -L` check output alongside the test.
2. **Zero Shared Code or Tables:** The reference decoder **must not** share encoding functions, framing helpers, bit-stuffing routines, LUT definitions, or CRC helper code/tables with the `.pasm` generator (`tools/adjudicate.py`, `assembler/programs/blind_*.pasm`, or the test stimulus builder).
3. **Mandatory Non-Tautological Negative Control:** Every independent reference decoder **must** include at least one automated negative control (flipping 1 payload/timing/parity/CRC bit on the captured wire waveform) proving the oracle actively rejects malformed frames rather than trivially passing.
4. **Honest Attribution:** Upstream unmodified `sigrok-cli` may be cited **only** when the decoder name is confirmed present in the runner's `sigrok-cli -L` output (exact version logged). Independent clean-room Python decoders are always labeled as independent Python decoders, never as `sigrok-cli`.
