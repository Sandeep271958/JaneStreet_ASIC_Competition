---
name: gate-handoff
description: "Generates a concise adversarial-review handoff packet for Claude Opus Thinking at Gates 1-6. Do not use during normal coding edits."
---

# Gate Handoff Packet Generator

Use this skill ONLY when stopping at Gate 1–6 for external Claude Opus Thinking adversarial review.

## Steps

1. **Collect Git State & Diff Stats**
   Run from the repository root:
   - `git branch --show-current`
   - `git rev-parse --short HEAD`
   - `git status --short`
   - `git diff --stat`
   - `git diff --stat main...HEAD`
   Confirm `main` and tag `v3.5-t35-green` are untouched.

2. **Verify Hard Invariants**
   Check and record pass/fail for:
   - `src/pe_fetch.sv`, `src/config.json`, `src/constraint.sdc`, `src/constraint_pnr.sdc`, `src/pdn_cfg.tcl`, `buffer_sram_pins.tcl`, and `librelane_plugin_sram_pdn.py` unchanged (unless explicitly authorized for that gate).
   - All 3 `RM_IHPSG13_1P_512x32_c2_bm_bist` ties intact (`A_DLY=1'b1`, `A_BIST_*=0`, `.A_MEN` gated by `ena`).
   - `test/clean_golden.py` untouched when clean-room isolation requires it (e.g., Gate 1).
   - `git diff src/` empty for post-freeze gates (after tag `v3.6-silicon-freeze`).

3. **Run Verification & Leak Checks**
   Gather exact pass/fail metrics from the latest runnable commands executed for this gate:
   - Verilator `-Wall` and `-DFORMAL --assert` lint results
   - Assembler / golden / line-code (`pasm.py`, `test_golden.py`, `linecode_verify.py`) results
   - Native Verilator (`verilator_harness.py`, `test_t22b_fetch_core.py`, `test_t23_top_v31.py`) and Cocotb/GLS results (explicitly marking any CI-only or unrun checks)
   - Formal (`sby` / `eqy` / `mcy` / negative controls) and STA/GDS metrics if applicable (explicitly labeling pre-silicon numbers as **simulated**)
   - Run local-path leak check:
     `grep -rn "file:///" . --exclude-dir=.git --exclude-dir=sim_build --exclude-dir=__pycache__ || true`
     Verify **zero** `file:///` leaks in any created/modified file or in the handoff packet itself (note any pre-existing un-scrubbed `F11` leak such as `pico/pin_mapping.md` until `T5.1`).

4. **Write the Packet**
   Save a concise markdown report to `docs/gate_packets/gate_<N>.md` containing:
   - Gate metadata (gate number, branch, HEAD, baseline tag, date)
   - `git status --short` and `git diff --stat`
   - Invariant checklist (PASS/FAIL)
   - Summary of changes & defect IDs logged (`BUG-30+`)
   - Exact runnable verification matrix (PASS/FAIL/CI-PENDING)
   - Exit-gate pass/fail checklist & open adversarial-review questions
   - Zero `file:///` local paths anywhere in the file

5. **Print Summary & Stop**
   Verify `grep -rn "file:///" docs/gate_packets/gate_<N>.md` returns no matches, print the exact concise copy-paste summary for Claude Opus Thinking in the final response, and **STOP** (do not proceed to the next gate or trigger `gds.yaml`).
