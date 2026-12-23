#!/usr/bin/env python3
"""
Native Verilator 5.051 Shared-Library Runner for Differential Co-Simulation.

Compiles `src/*` + `test/verilator_bridge.cpp` with Verilator (`-Wall --x-initial unique`)
and executes the async tests defined in `test_core.py` (or any compatible test module)
directly against compiled RTL without requiring Cocotb/Icarus installed locally.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Awaitable, Callable, List


ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "src"
TEST_DIR = ROOT / "test"
BUILD_DIR = TEST_DIR / "sim_build" / "verilator_native"

RTL_SOURCES = [
    TEST_DIR / "sram_model" / "RM_IHPSG13_1P_512x32_c2_bm_bist.v",
    TEST_DIR / "sram_model" / "RM_IHPSG13_1P_core_behavioral_bm_bist.v",
    SRC_DIR / "pe_fifo.sv",
    SRC_DIR / "pe_shifter.sv",
    SRC_DIR / "pe_fetch.sv",
    SRC_DIR / "pe_core.sv",
    SRC_DIR / "pe_plse.sv",
    SRC_DIR / "pe_crossbar.sv",
    SRC_DIR / "pe_host_spi.sv",
    SRC_DIR / "pe_trace.sv",
    SRC_DIR / "pe_assert.sv",
    SRC_DIR / "pe_prng.sv",
    SRC_DIR / "tt_um_sandeep271958_uplse.v",
]


def find_verilator() -> str:
    candidates = [
        os.environ.get("VERILATOR", ""),
        "/Users/mouryasaisandeep/verilator/bin/verilator",
        "verilator",
    ]
    for cand in candidates:
        if cand and (Path(cand).exists() or subprocess.run(["which", cand], capture_output=True).returncode == 0):
            return cand
    raise FileNotFoundError("verilator executable not found")


def build_verilator_shared_lib(
    rtl_sources: List[Path] = RTL_SOURCES, force: bool = False, coverage: bool = False
) -> Path:
    """Compile RTL + C++ bridge via Verilator into a Python-loadable shared library."""
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    lib_path = BUILD_DIR / "libtt_um_sandeep271958_uplse.so"
    bridge_src = TEST_DIR / "verilator_bridge.cpp"

    latest_src_mtime = max(p.stat().st_mtime for p in [*rtl_sources, bridge_src])
    if lib_path.exists() and not force and lib_path.stat().st_mtime >= latest_src_mtime:
        return lib_path

    # Remove stale generated C++ / PCH / object artifacts so --output-split counts stay clean
    for pattern in ("*.gch", "*.o", "*.a", "Vtt_um_sandeep271958_uplse*", "Vtt_um_top*"):
        for old in BUILD_DIR.glob(pattern):
            old.unlink()

    verilator_bin = find_verilator()
    # 1. Generate C++ model directly (single-pass clang++ compile avoids huge .gch PCH files)
    cmd_verilate = [
        verilator_bin,
        "--cc",
        "--no-timing",
        "-DSIM",
        "-DFUNCTIONAL",
        "-Wall",
        "-Wno-DECLFILENAME",
        "-Wno-STMTDLY",
        "-Wno-TIMESCALEMOD",
        "-Wno-UNUSEDSIGNAL",
        "--x-initial",
        "unique",
        "--x-assign",
        "unique",
        "--top-module",
        "tt_um_sandeep271958_uplse",
        "--Mdir",
        str(BUILD_DIR),
    ]
    if coverage:
        cmd_verilate.extend(["--coverage-line", "--coverage-toggle"])
    cmd_verilate.extend(str(p) for p in rtl_sources)
    subprocess.run(cmd_verilate, check=True)

    # 2. Query VERILATOR_ROOT headers
    vroot = subprocess.check_output([verilator_bin, "--getenv", "VERILATOR_ROOT"], text=True).strip()
    verilator_inc = Path(vroot) / "include"

    # 3. Compile directly to shared library with zero intermediate .o/.gch bloat
    model_cpps = sorted(str(p) for p in BUILD_DIR.glob("Vtt_um_sandeep271958_uplse*.cpp"))
    cov_srcs = [str(verilator_inc / "verilated_cov.cpp")] if coverage else []
    cxx = shutil.which("clang++") or shutil.which("g++") or "c++"
    extra_link_flags = ["-pthread", "-Wl,--no-as-needed", "-latomic"] if sys.platform.startswith("linux") else []
    link_cmd = [
        cxx,
        "-shared",
        "-fPIC",
        "-O2",
        "-std=c++17",
        "-DVERILATOR=1",
        f"-DVM_COVERAGE={1 if coverage else 0}",
        "-DVM_SC=0",
        "-DVM_TIMING=0",
        "-DVM_TRACE=0",
        "-DVM_TRACE_FST=0",
        "-DVM_TRACE_VCD=0",
        "-DVM_TRACE_SAIF=0",
        "-DVM_VPI=0",
        f"-I{BUILD_DIR}",
        f"-I{verilator_inc}",
        f"-I{verilator_inc / 'vltstd'}",
        str(bridge_src),
        str(verilator_inc / "verilated.cpp"),
        str(verilator_inc / "verilated_threads.cpp"),
        *cov_srcs,
        *model_cpps,
        *extra_link_flags,
        "-o",
        str(lib_path),
    ]
    subprocess.run(link_cmd, check=True)
    return lib_path


class VerilatorDut:
    """Synchronous/async-compatible DUT adapter backed by compiled Verilator C++."""

    def __init__(self, lib_path: Path):
        self._lib = ctypes.CDLL(str(lib_path))
        self._lib.sim_create.restype = ctypes.c_void_p
        self._lib.sim_destroy.argtypes = [ctypes.c_void_p]
        self._lib.sim_set_inputs.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint8,
            ctypes.c_uint8,
            ctypes.c_uint8,
            ctypes.c_uint8,
        ]
        self._lib.sim_step_clock.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint8,
            ctypes.c_uint8,
            ctypes.c_uint8,
            ctypes.c_uint8,
        ]
        self._lib.sim_get_outputs.argtypes = [ctypes.c_void_p]
        self._lib.sim_get_outputs.restype = ctypes.c_uint32
        self._lib.sim_write_coverage.argtypes = [ctypes.c_void_p, ctypes.c_char_p]

        self._handle = self._lib.sim_create()
        self.rst_n = 0
        self.ena = 1
        self.ui_in = 0
        self.uio_in = 0

    def write_coverage(self, path: Path) -> None:
        if getattr(self, "_handle", None):
            self._lib.sim_write_coverage(self._handle, str(path).encode("utf-8"))

    def close(self) -> None:
        if getattr(self, "_handle", None):
            self._lib.sim_destroy(self._handle)
            self._handle = None

    def __del__(self) -> None:
        self.close()

    async def step(self) -> None:
        self._lib.sim_step_clock(
            self._handle,
            self.rst_n & 1,
            self.ena & 1,
            self.ui_in & 0xFF,
            self.uio_in & 0xFF,
        )

    def read_outputs(self) -> tuple[int, int, int]:
        packed = self._lib.sim_get_outputs(self._handle)
        uo_out = packed & 0xFF
        uio_out = (packed >> 8) & 0xFF
        uio_oe = (packed >> 16) & 0xFF
        return uo_out, uio_out, uio_oe


def run_coroutine_sync(coro: Awaitable[None]) -> None:
    """Drive a zero-sleep coroutine (only awaits completed Verilator steps) synchronously."""
    try:
        while True:
            coro.send(None)  # type: ignore[attr-defined]
    except StopIteration:
        return


def run_suite(
    tests: List[tuple[str, Callable[[VerilatorDut], Awaitable[None]]]],
    lib_path: Path,
    cov_dir: Path | None = None,
) -> int:
    passed = 0
    failed = 0
    if cov_dir is not None:
        cov_dir.mkdir(parents=True, exist_ok=True)
    for name, fn in tests:
        dut = VerilatorDut(lib_path)
        try:
            run_coroutine_sync(fn(dut))
            if cov_dir is not None:
                dut.write_coverage(cov_dir / f"{name}.dat")
            print(f"[PASS] {name}")
            passed += 1
        except Exception as exc:
            print(f"[FAIL] {name}: {exc}")
            failed += 1
        finally:
            dut.close()
    print(f"\nVerilator Differential Summary: TESTS={passed + failed} PASS={passed} FAIL={failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    import argparse
    import importlib

    parser = argparse.ArgumentParser(description="Native Verilator differential co-simulation runner")
    parser.add_argument("--build-only", action="store_true", help="Compile Verilator shared library only")
    parser.add_argument("--no-build", action="store_true", help="Run tests using prebuilt shared library")
    parser.add_argument("--rebuild", action="store_true", help="Force rebuild of Verilator shared library")
    parser.add_argument("--coverage", action="store_true", help="Enable Verilator line+toggle coverage")
    parser.add_argument(
        "--module",
        nargs="+",
        default=["test_core"],
        help="Test module name(s) under test/ (default: test_core)",
    )
    args = parser.parse_args()

    lib_path = BUILD_DIR / "libtt_um_sandeep271958_uplse.so"
    if not args.no_build:
        lib_path = build_verilator_shared_lib(force=args.rebuild, coverage=args.coverage)

    if args.build_only:
        print(f"Built Verilator shared library: {lib_path}")
        raise SystemExit(0)

    sys.path.insert(0, str(TEST_DIR))
    sys.path.insert(0, str(ROOT / "assembler"))
    all_tests = []
    for mod_name in args.module:
        mod = importlib.import_module(mod_name)
        all_tests.extend(mod.NATIVE_VERILATOR_TESTS)

    cov_dir = (BUILD_DIR / "coverage") if args.coverage else None
    raise SystemExit(run_suite(all_tests, lib_path, cov_dir=cov_dir))
