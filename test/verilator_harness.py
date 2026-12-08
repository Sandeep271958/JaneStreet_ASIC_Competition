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
import subprocess
import sys
from pathlib import Path
from typing import Awaitable, Callable, List


ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "src"
TEST_DIR = ROOT / "test"
BUILD_DIR = TEST_DIR / "sim_build" / "verilator_native"

RTL_SOURCES = [
    SRC_DIR / "pe_fifo.sv",
    SRC_DIR / "pe_shifter.sv",
    SRC_DIR / "pe_core.sv",
    SRC_DIR / "pe_crossbar.sv",
    SRC_DIR / "pe_host_spi.sv",
    SRC_DIR / "tt_um_top.v",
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


def build_verilator_shared_lib(rtl_sources: List[Path] = RTL_SOURCES, force: bool = False) -> Path:
    """Compile RTL + C++ bridge via Verilator into a Python-loadable shared library."""
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    lib_path = BUILD_DIR / "libtt_um_top.so"
    bridge_src = TEST_DIR / "verilator_bridge.cpp"

    latest_src_mtime = max(p.stat().st_mtime for p in [*rtl_sources, bridge_src])
    if lib_path.exists() and not force and lib_path.stat().st_mtime >= latest_src_mtime:
        return lib_path

    verilator_bin = find_verilator()
    # 1. Generate C++ model & Verilator Makefiles
    cmd_verilate = [
        verilator_bin,
        "--cc",
        "-Wall",
        "--x-initial",
        "unique",
        "--x-assign",
        "unique",
        "--top-module",
        "tt_um_top",
        "--Mdir",
        str(BUILD_DIR),
        "-CFLAGS",
        "-fPIC -O2 -std=c++17",
        *[str(p) for p in rtl_sources],
    ]
    subprocess.run(cmd_verilate, check=True)

    # 2. Build Verilator object archive
    subprocess.run(
        ["make", "-j4", "-C", str(BUILD_DIR), "-f", "Vtt_um_top.mk", "Vtt_um_top__ALL.a", "verilated.o", "verilated_threads.o"],
        check=True,
    )

    # 3. Compile bridge + link shared library
    verilator_inc = Path(verilator_bin).resolve().parent.parent / "share" / "verilator" / "include"
    if not verilator_inc.exists():
        # Fallback: query verilator --getenv VERILATOR_ROOT
        vroot = subprocess.check_output([verilator_bin, "--getenv", "VERILATOR_ROOT"], text=True).strip()
        verilator_inc = Path(vroot) / "include"

    objs = [
        str(BUILD_DIR / "Vtt_um_top__ALL.a"),
        str(BUILD_DIR / "verilated.o"),
    ]
    threads_obj = BUILD_DIR / "verilated_threads.o"
    if threads_obj.exists():
        objs.append(str(threads_obj))

    link_cmd = [
        "clang++",
        "-shared",
        "-fPIC",
        "-O2",
        "-std=c++17",
        f"-I{BUILD_DIR}",
        f"-I{verilator_inc}",
        f"-I{verilator_inc / 'vltstd'}",
        str(bridge_src),
        *objs,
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

        self._handle = self._lib.sim_create()
        self.rst_n = 0
        self.ena = 1
        self.ui_in = 0
        self.uio_in = 0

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


def run_suite(tests: List[tuple[str, Callable[[VerilatorDut], Awaitable[None]]]], lib_path: Path) -> int:
    passed = 0
    failed = 0
    for name, fn in tests:
        dut = VerilatorDut(lib_path)
        try:
            run_coroutine_sync(fn(dut))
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

    parser = argparse.ArgumentParser(description="Native Verilator differential co-simulation runner")
    parser.add_argument("--build-only", action="store_true", help="Compile Verilator shared library only")
    parser.add_argument("--no-build", action="store_true", help="Run tests using prebuilt shared library")
    parser.add_argument("--rebuild", action="store_true", help="Force rebuild of Verilator shared library")
    args = parser.parse_args()

    lib_path = BUILD_DIR / "libtt_um_top.so"
    if not args.no_build:
        lib_path = build_verilator_shared_lib(force=args.rebuild)

    if args.build_only:
        print(f"Built Verilator shared library: {lib_path}")
        raise SystemExit(0)

    sys.path.insert(0, str(TEST_DIR))
    sys.path.insert(0, str(ROOT / "assembler"))
    import test_core

    raise SystemExit(run_suite(test_core.NATIVE_VERILATOR_TESTS, lib_path))
