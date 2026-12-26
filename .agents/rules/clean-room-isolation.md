---
trigger: glob
globs: "test/clean_golden.py, test/test_t25_clean_room.py, blind_trial/**"
---

# Clean-Room Isolation Rules

- **STRICT ISOLATION:** When creating or editing `test/clean_golden.py`, `test/test_t25_clean_room.py` clean-room models, or `blind_trial/` firmware, NEVER read, search, grep, or reference any file under `src/` (nor `test/sim_golden.py`).
- **Sole Allowed Sources:** Derive behavior exclusively from `docs/ARCHITECTURE.md` and assembler/toolchain docs (`assembler/pasm.py`, `tools/linecode_verify.py`).
- **Honest Triage:** Log every black-box mismatch triage outcome explicitly as `RTL_BUG_FIXED` vs `SPEC_AMENDED` in `docs/AI_VERIFICATION_LOG.md`.
