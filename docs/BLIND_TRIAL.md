# Pre-Committed Blind `drand` Protocol Trial Pool — U-PLSE v3.6

> **Purpose:** This document commits a sealed **20-protocol wire-level candidate pool** **prior** to tagging **`v3.6-silicon-freeze`** on `main` (target Jan 3, 2027), ensuring zero cherry-picking and zero post-freeze RTL modification. None of the 20 entries below overlap with the Step 2 base PHY library (UART, SPI, I2C/SMBus, Classical CAN 2.0B, USB-LS, 10BASE-T Ethernet, MIPI I3C SDR Controller, 1-Wire, JTAG/SWD, I2S, S/PDIF, PS/2, MIDI, DMX512, WS2812B, NEC IR, MDIO, LIN, DShot600, HDLC).
>
> **All pre-silicon simulations and frozen gate-level runs are explicitly labeled simulated.**

---

## 1. Frozen Silicon Anchor & Integrity Rules

- **Frozen Silicon Candidate:** Tag `v3.6-freeze-candidate` -> commit `7ce2d3f` (`gds.yaml` Attempt #17, Run `52513514220`).
- **Frozen Flattened GL Netlist SHA-256:** `de4668c89c014d935cd14a8aac63cf6a253d93e595dcf3a69339fd8ffbbf801d`.
- **Mandatory Post-Freeze Diff Gate:** Every blind-draw implementation must be firmware/config-only (`.pasm`, 4-state `PLSE_FSM_PORT` LUTs, `pe_assert` registers, host driver):
  ```bash
  git diff v3.6-silicon-freeze -- src/ src/config.json src/constraint.sdc src/constraint_pnr.sdc src/pdn_cfg.tcl buffer_sram_pins.tcl librelane_plugin_sram_pdn.py odb_stripes.py trim_sram_lef.py
  # MUST return 0 lines
  ```
- **Oracle Attribution Rule:** Upstream unmodified `sigrok-cli` decoders may be cited **only** when confirmed present in the runner's `sigrok-cli -L` output (exact version logged alongside results). Protocols without upstream `libsigrokdecode` support must be checked by an explicit, standalone Python reference decoder and attributed as such.

---

## 2. Hardened 20-Protocol Wire-Level Candidate Pool (`00`..`19`)

| ID | Protocol | Wire / Physical Layer & Line Code | Framing / Checksum or CRC | Nominal Rate & `7ce2d3f` Feasibility | Oracle Attribution Plan |
| :---: | :--- | :--- | :--- | :--- | :--- |
| `00` | **SHT1x** | Sensirion 2-wire synchronous serial (non-I2C transmission start, open-drain DATA) | 8-bit cmd + 16-bit data + CRC-8 (`0x31`) | `100 kHz`–`1 MHz` Controller (feasible @ `60 MHz`) | Independent Python oracle (confirm `sigrok-cli -L` at execution) |
| `01` | **DHT22 / AM2302** | Single-wire open-drain pulse-width modulation (`26–28 µs` vs. `70 µs` HIGH) | `40`-bit payload + 8-bit additive checksum | `~20 kbps` (feasible @ `60 MHz`) | `sigrok-cli` `am230x` (verify via `-L`) + Python checksum |
| `02` | **Sony SIRC** | Single-wire pulse-width IR modulation (`2.4 ms` header, `1.2 ms` / `0.6 ms` marks) | `12`/`15`/`20`-bit command + address | `~1–2 kbps` baseband (feasible @ `60 MHz`) | `sigrok-cli` `ir_sirc` (verify via `-L`) or independent Python |
| `03` | **Philips RC-5** | Single-wire Manchester bi-phase IR (`889 µs` half-bit) | `14`-bit frame (2 start, 1 toggle, 5 addr, 6 cmd) | `562 bps` baseband (feasible @ `60 MHz`) | `sigrok-cli` `ir_rc5` (verify via `-L`) or independent Python |
| `04` | **Morse / CW** | Single-wire timing-coded on-off keying (dot = `1T`, dash = `3T`) | ITU timing (`1T`/`3T`/`7T` gaps) | Parameterizable `T` (e.g., `100 µs` sim scale) | `sigrok-cli` `morse` (verify via `-L`) or independent Python |
| `05` | **Wiegand-26** | Dual-line active-low `D0`/`D1` pulse framing (`50 µs` pulse, `2 ms` spacing) | `26`-bit (even head parity + 24b data + odd tail parity) | `~500 bps`–`20 kbps` scaled (feasible @ `60 MHz`) | `sigrok-cli` `wiegand` (verify via `-L`) or independent Python |
| `06` | **EM4100 RFID Manchester** | Single-wire Manchester baseband (`64` RF cycles/bit scaled) | `9`-bit `1` header + `10` rows (4b + even parity) + 4 col parity + stop `0` | Scaled baseband (e.g., `125 kbps` sim, feasible) | `sigrok-cli` `em4100` (verify via `-L`) or independent Python |
| `07` | **M-Bus (EN 13757-2)** | Asynchronous serial `8E1` framing (short/long frames) | Start `0x10`/`0x68`, L-field, additive CS, stop `0x16` | `2,400` / `9,600` bps (feasible @ `60 MHz`) | `sigrok-cli` `uart` (`8E1`) + Python M-Bus frame parser |
| `08` | **SSI Rotary Encoder** | Differential/2-wire synchronous serial (`CLK` + `DATA`, monoflop timeout) | Gray or binary `12–24`-bit position word | `500 kHz`–`2 MHz` Controller (feasible @ `60 MHz`) | `sigrok-cli` `ssi32` (verify via `-L`) or independent Python |
| `09` | **BiSS-C** | Unidirectional-clock / bidirectional-data continuous mode (`MA` + `SLO`) | Start + CDS + position + err/warn + HW CRC-6 (`0x43`) | `1–4 MHz` Controller (feasible @ `60 MHz`) | Independent Python oracle (not upstream `sigrok-cli`) |
| `10` | **STM8 SWIM** | Single-wire open-drain duty-cycle bit coding (`16 µs` entry sequence) | Command + parity + ACK/NACK (`8`/`16` cycles/bit) | `125–500 kbps` Host/Controller (feasible @ `60 MHz`) | `sigrok-cli` `swim` (verify via `-L`) or independent Python |
| `11` | **Microchip UNI/O** | Single-wire Manchester (`0x55` standby/header + `MAK`/`NoMAK` + `SAK`) | Start header `0x55` + addr + cmd/data + byte acks | `10–100 kHz` Controller (feasible @ `60 MHz`) | Independent Python oracle (verify `-L` at execution) |
| `12` | **SAE J2716 SENT** | Single-wire falling-edge nibble pulse encoding (`56`-tick sync, `12..27`-tick nibbles) | Status + 6 data nibbles + HW CRC-4 (`0x1D`) | `3 µs`/tick (`~10–30 kbps`, feasible @ `60 MHz`) | Independent Python oracle (verify `-L` at execution) |
| `13` | **NMRA Manchester DCC** | Single-wire bi-phase pulse width (`58 µs` half-bit `1`, `100 µs` half-bit `0`) | Preamble (`>= 10` `1`s) + addr/data bytes + XOR checksum | `~5–8.6 kbps` (feasible @ `60 MHz`) | Independent Python oracle (verify `-L` at execution) |
| `14` | **DALI (IEC 62386)** | `1,200 bps` Manchester (`416.7 µs` half-bit), forward/backward frame + stop | `1` start + `16`-bit forward / `8`-bit backward + 2 stop idle | `1,200 bps` (feasible @ `60 MHz` or scaled sim) | Independent Python oracle (verify `-L` at execution) |
| `15` | **SMPTE LTC** | Biphase Mark Code (BMC, 4-state LUT preset `bmc`) | `80`-bit timecode frame + `16`-bit sync word `0x3FFD` | `1.92–2.4 kbps` (feasible @ `60 MHz` or scaled sim) | Independent Python oracle (not upstream `sigrok-cli`) |
| `16` | **TI HDQ** | Single-wire open-drain PWM (`>= 190 µs` break, `160–250 µs` bit period) | `7`-bit addr + `R/W` + `8`-bit data | `~5 kbps` (feasible @ `60 MHz` or scaled sim) | Independent Python oracle (verify `-L` at execution) |
| `17` | **SAE J1850 VPW** | Single-wire Variable Pulse Width (`200 µs` SOF, `64/128 µs` symbols) | SOF + header/data + CRC-8 (`0x1D`) + EOD/EOF | `10.4 kbps` (feasible @ `60 MHz`) | Independent Python oracle (verify `-L` at execution) |
| `18` | **PSI5** | Single-wire Manchester sensor frame (`125` / `189 kbps`) | `2` start bits + `10–28`-bit payload + parity or CRC-3 | `125` / `189 kbps` (feasible @ `60 MHz`) | Independent Python oracle (not upstream `sigrok-cli`) |
| `19` | **Nintendo Joybus** | Single-wire open-drain `250 kbps` PWM (`3 µs/1 µs` = `0`, `1 µs/3 µs` = `1`) | Byte commands/data + `1`-bit stop (`1 µs/2 µs` or `2 µs/2 µs`) | `250 kbps` (feasible @ `60 MHz`, `240` clk/bit) | Independent Python oracle (verify `-L` at execution) |

---

## 3. Cryptographic `drand` 5-Draw Selection Protocol (Execute ONLY After `v3.6-silicon-freeze`)

1. **Public Randomness Beacon:** League of Entropy **`drand` `quicknet`**
   - Chain hash: `52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971`
   - Endpoint: `https://api.drand.sh/52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971/public/latest`
   - **Temporal Ordering Gate:** The captured `drand` round's Unix timestamp (`genesis + (round - 1) * 3`) **must** be strictly **greater than** the `v3.6-silicon-freeze` tag commit timestamp on `main`.
2. **Deterministic 5-Unique-Index Draw Algorithm:**
   ```python
   import hashlib

   def draw_five(randomness_hex: str, n_pool: int = 20, k: int = 5) -> list[int]:
       pool = list(range(n_pool))
       chosen = []
       counter = 0
       while len(chosen) < k:
           digest = hashlib.sha256(f"{randomness_hex}:{counter}".encode()).digest()
           idx = int.from_bytes(digest[:8], "big") % len(pool)
           chosen.append(pool.pop(idx))
           counter += 1
       return chosen
   ```
3. **Verification Requirement per Drawn Protocol:**
   - Implement firmware/LUT/assert config only (`assembler/programs/blind_<id>_<name>.pasm`, `test/test_blind_trial.py`).
   - Pass **both** Native Verilator AND **frozen post-PnR 4-state Icarus GL** (`test/gate_level_netlist.v`, SHA-256 `de4668c8...`) with `0` X/Z on all pads.
   - Verify decoded wire output via unmodified `sigrok-cli` (only if confirmed in `sigrok-cli -L`) or an explicit independent Python oracle matching the protocol specification.
   - If a drawn protocol hits a physical limit (e.g., turnaround exceeding `~93.3 ns`), document it candidly — never swap the draw silently.

---

## 4. Post-Freeze Execution Log

> **Status: `PENDING — DO NOT POPULATE BEFORE TAG v3.6-silicon-freeze` ON `main`.**

| Field | Value |
| :--- | :--- |
| `v3.6-silicon-freeze` Tag Commit & Timestamp | `PENDING` |
| `drand` `quicknet` Round & Timestamp | `PENDING` |
| `drand` Randomness Hex (`64` chars) | `PENDING` |
| Drawn Indices (`5/20`) | `PENDING` |
| `git diff v3.6-silicon-freeze -- src/` | `PENDING` |
| Frozen GL Netlist SHA-256 Check | `PENDING` |
| Verdict (`5/5` Target) | `PENDING` |
