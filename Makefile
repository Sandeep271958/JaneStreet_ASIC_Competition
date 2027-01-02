# Root Makefile — U-PLSE v3.6 Post-Freeze Verification & Judge Entrypoint
# Zero silicon edits permitted; `check-freeze` enforces 0-line drift vs `v3.6-silicon-freeze`.

SHELL := /usr/bin/env bash

.PHONY: help check-freeze judge test-verilator

FREEZE_TAG := v3.6-silicon-freeze
FROZEN_FILES := \
	src/ \
	src/config.json \
	src/constraint.sdc \
	src/constraint_pnr.sdc \
	src/pdn_cfg.tcl \
	buffer_sram_pins.tcl \
	librelane_plugin_sram_pdn.py \
	odb_stripes.py \
	trim_sram_lef.py \
	info.yaml \
	docs/BLIND_TRIAL.md \
	.github/workflows/gds.yaml

VERILATOR_MODULES := \
	test_core test_plse test_uart test_spi test_i2c test_usb test_protocols \
	test_t31_fsm_lut test_t33_cdr_destuff_crc32 test_t34a_generic_faults \
	test_t34b_wire_mem test_t34c_assert test_t34d_prng test_v36_silicon_batch

help:
	@echo "U-PLSE v3.6 Post-Freeze Targets:"
	@echo "  make check-freeze    Enforce 0-line diff vs $(FREEZE_TAG) on frozen files"
	@echo "  make judge           Full judge verification suite (< 300s wall time)"
	@echo "  make test-verilator  Local bare-Verilator subset (no sigrok/scapy/openocd)"

check-freeze:
	@LINES=$$(git diff $(FREEZE_TAG) -- $(FROZEN_FILES) | wc -l | tr -d ' '); \
	echo "[check-freeze] diff lines vs $(FREEZE_TAG) = $$LINES"; \
	if [ "$$LINES" -ne 0 ]; then \
		echo "[check-freeze] FAIL: frozen files modified!" >&2; \
		git diff --stat $(FREEZE_TAG) -- $(FROZEN_FILES) >&2; \
		exit 1; \
	fi

judge:
	@START=$$(date +%s); \
	set -euo pipefail; \
	$(MAKE) check-freeze; \
	python3 test/test_golden.py; \
	python3 tools/linecode_verify.py --check-all; \
	python3 test/test_linecode_verify.py; \
	python3 assembler/pasm.py --verify-timing --role sync_slave --target-rate-hz 5000000 --div-int 1 assembler/programs/spi_slave.pasm; \
	if python3 assembler/pasm.py --verify-timing --role sync_slave --target-rate-hz 6000000 --div-int 1 assembler/programs/spi_slave.pasm; then echo "FAIL: expected exit 2" >&2; exit 1; else test $$? -eq 2; fi; \
	if python3 assembler/pasm.py --verify-timing --role i3c_read --target-rate-hz 6000000 --div-int 1 assembler/programs/i3c_sdr_ctrl.pasm; then echo "FAIL: expected exit 2" >&2; exit 1; else test $$? -eq 2; fi; \
	python3 test/verilator_harness.py --module $(VERILATOR_MODULES); \
	python3 test/test_protocol_suite_oracles.py; \
	python3 test/test_concurrent_dual_core.py; \
	python3 test/test_openocd_interop.py; \
	python3 test/test_invented_protocols.py --count 220; \
	python3 test/test_dut_checker.py; \
	END=$$(date +%s); \
	ELAPSED=$$((END - START)); \
	echo "[judge] PASS in $${ELAPSED}s (budget < 300s)"; \
	if [ "$$ELAPSED" -ge 300 ]; then \
		echo "[judge] FAIL: elapsed $${ELAPSED}s exceeded 300s budget" >&2; \
		exit 1; \
	fi

test-verilator:
	@set -euo pipefail; \
	$(MAKE) check-freeze; \
	python3 test/test_golden.py; \
	python3 tools/linecode_verify.py --check-all; \
	python3 test/test_linecode_verify.py; \
	python3 assembler/pasm.py --verify-timing --role sync_slave --target-rate-hz 5000000 --div-int 1 assembler/programs/spi_slave.pasm; \
	if python3 assembler/pasm.py --verify-timing --role sync_slave --target-rate-hz 6000000 --div-int 1 assembler/programs/spi_slave.pasm; then echo "FAIL: expected exit 2" >&2; exit 1; else test $$? -eq 2; fi; \
	if python3 assembler/pasm.py --verify-timing --role i3c_read --target-rate-hz 6000000 --div-int 1 assembler/programs/i3c_sdr_ctrl.pasm; then echo "FAIL: expected exit 2" >&2; exit 1; else test $$? -eq 2; fi; \
	python3 test/verilator_harness.py --module $(VERILATOR_MODULES); \
	python3 test/test_protocol_suite_oracles.py --verilator-only; \
	python3 test/test_concurrent_dual_core.py --verilator-only; \
	python3 test/test_openocd_interop.py --self-test; \
	python3 test/test_invented_protocols.py --count 220; \
	python3 test/test_dut_checker.py --no-sigrok; \
	echo "[test-verilator] ALL PASS"
