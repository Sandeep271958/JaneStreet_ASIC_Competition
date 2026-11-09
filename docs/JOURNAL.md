# Project Journal & Progress Log

**Project:** Custom Protocol Emulator ASIC (Jane Street ASIC Competition)  
**Target:** IHP 130nm CMOS5L (`sg13g2`) via Tiny Tapeout (8×4 tiles confirmed final)  
**Submission Deadline:** January 18, 2027  
**Target Shuttle:** March 2027 Tiny Tapeout CMOS5L Shuttle  
**Author:** Mourya Sai Sandeep (Silicon Engineer - Physical Design)  

---

## 1. Project Milestones & Status

| Phase | Milestone | Target Date | Status | Notes |
| :--- | :--- | :--- | :--- | :--- |
| **0** | Competition Analysis & Architecture Conception | 2026-10-21 | **Completed** | Evaluated RP2040 trade-offs; conceived inline Line Shaper |
| **1** | Repository Scaffolding & ISA Specification | 2026-10-25 | **In Progress** | Set up private git repo, tracking journal, and 18-bit ISA spec |
| **2** | Python Cycle-Accurate Golden Simulator & Assembler | 2026-11-05 | Pending | `pasm.py` and Python reference simulator |
| **3** | Core Micro-Engine RTL & Basic Cocotb Testbenches | 2026-11-20 | Pending | Shifter datapath, delay counter, FIFOs, UART/SPI |
| **4** | Inline Line Shaper Micro-Accelerator (USB/Manchester) | 2026-12-05 | Pending | NRZI + bit-stuffing, Manchester, I2C deglitch |
| **5** | Formal Verification (SymbiYosys) & SVA | 2026-12-20 | Pending | Safety/liveness proofs on FIFOs and USB encoder |
| **6** | LibreLane / OpenLane 2 Physical Design Flow & Closure | 2027-01-05 | Pending | Synthesis, CTS, multi-corner STA on `sg13g2`, DRC/LVS |
| **7** | Gate-Level Simulation (GLS), Docs & Submission | 2027-01-18 | Pending | Final tapeout readiness check & public release |

---

## 2. Activity & Progress Log

### [2026-10-21] - Project Kickoff & Repository Setup
- **Tasks Completed:**
  - Analyzed Jane Street's official competition problem statement and submission criteria.
  - Concluded architecture requirements: pure software bit-banging on standard microcontrollers fails cycle-determinism at high speed (USB 1.5 Mbps, 10M Ethernet); a dedicated dual micro-engine with inline line-shaping accelerators is required.
  - Initialized local Git repository with verified GitHub author email for profile contribution tracking.
  - Created private GitHub repository `JaneStreet_ASIC_Competition`.
  - Authored initial architecture specification and engineering journal.
- **Key Architectural Decisions:**
  1. *Datapath width:* Selected a 16-bit datapath with 18-bit instruction words to fit within the 24-tile budget (~24k gates) on IHP 130nm standard cells.
  2. *Inline Micro-Accelerator:* Added a dedicated hardware Line Shaper between OSR and I/O pads to offload NRZI + bit-stuffing (USB) and Manchester encoding (10M Ethernet), solving the instruction-budget bottleneck.
- **Next Steps:**
  - Complete the ISA formal definition in `docs/ARCHITECTURE.md`.
  - Implement the two-pass Python assembler (`assembler/pasm.py`).

### [2026-11-09] - Official Conductor Announcement & Repository Alignment
- **Conductor Update Analysis (Email from Ben Devlin & Anish Singhani):**
  1. *Tile Size Confirmation:* 8×4 tiles are now officially confirmed and final for the March 2027 CMOS5L shuttle by Tiny Tapeout (up from the tentative 6×4 baseline).
  2. *Template Main Branch:* The `main` branch of `TinyTapeout/ttihp-verilog-template` now natively targets CMOS5L; the dedicated `cmos5l` branch is retired/deprecated.
  3. *info.yaml Configuration:* Set `tiles: "8x4"` directly in `info.yaml`.
  4. *Official FAQ Released:* Jane Street published a detailed FAQ on `https://blog.janestreet.com/protocol-emulator-asic-competition/#faq` addressing questions about entering, design flexibility, and judging criteria.
- **Physical Design & Microarchitecture Implications:**
  - *Area Budget:* Canvas expands from 24 tiles to 32 tiles (+33.3% area increase), expanding gross silicon area from ~0.72 mm² to ~0.96 mm² (~1718 µm × 710 µm).
  - *Standard Cell Budget:* Gate budget increases from ~24k to ~32k cells (~16k usable cells at safe 50% density).
  - *Routing & Timing Slack:* Substantially decreases routing congestion on Metal2/Metal3 and provides generous whitespace for clock-tree buffer insertion and hold-fixing across `slow_1p20v_125c` and `fast_1p32v_m40c` corners.
  - *Memory Expansion Option:* With the confirmed 32-tile envelope, instruction storage can safely expand to 64 words or provide deeper FIFOs without endangering physical closure.
- **Tasks Completed:**
  - Authored standard `info.yaml` with `tiles: "8x4"`, module `tt_um_top`, and 24-pin harness signal mapping.
  - Updated `tt_um_top.v` header to 8×4 tiles.
  - Updated README.md badges, milestones, and FAQ links.
  - Aligned project documentation and architectural specs to the 8×4 final canvas.
