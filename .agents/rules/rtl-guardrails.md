---
trigger: glob
globs: "src/**/*.sv, src/**/*.v, src/config.json"
---

# RTL & Physical-Config Guardrails (`src/`)

- **Scope Red Lines:** Do NOT add a 3rd/4th execution core, analog/PLL blocks, or modify `src/pe_fetch.sv`'s 4-state Skid FIFO state machine.
- **Registered Boundaries Only:** Keep all new reflex/assertion hooks strictly registered-in and registered-out — zero combinational depth added to critical paths (`pe_core -> pe_plse -> pe_crossbar`), never feed combinationally into `core_clk_en`, and never tap combinational `c*_next_*` into `pe_assert`.
- **Clean Lint & Isolation:** Require Verilator `-Wall` clean compilation with **zero warnings** (including `-DFORMAL --assert` lint passes from `.github/workflows/test.yaml`) and strict `ena == 0` isolation across all flip-flops, combinational side-effect strobes, and SRAM `.A_MEN` ports.
- **Macro & Floorplan Invariants:** Keep all 3 `RM_IHPSG13_1P_512x32_c2_bm_bist` instances (`A_DLY=1'b1`, all `A_BIST_*=0`, `.A_MEN` gated by `ena`), Floorplan S2-wide coordinates, and PDN stripe settings intact.
