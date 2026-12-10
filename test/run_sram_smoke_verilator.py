#!/usr/bin/env python3
"""Native Verilator functional smoke test for T2.0 (3 x 512x32 IHP SRAM macros)."""

import ctypes
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

TEST_DIR = Path(__file__).resolve().parent
ROOT_DIR = TEST_DIR.parent
BUILD_DIR = TEST_DIR / "sim_build" / "verilator_sram_smoke"

RTL_SOURCES = [
    ROOT_DIR / "test" / "sram_model" / "RM_IHPSG13_1P_512x32_c2_bm_bist.v",
    ROOT_DIR / "test" / "sram_model" / "RM_IHPSG13_1P_core_behavioral_bm_bist.v",
    ROOT_DIR / "src" / "tt_um_sandeep271958_uplse.v",
]

CMD_READ = 0
CMD_ADDR = 1
CMD_WRITE = 2
CMD_SEL = 3


def find_verilator() -> str:
    candidates = [
        os.environ.get("VERILATOR", ""),
        "/Users/mouryasaisandeep/verilator/bin/verilator",
        "verilator",
    ]
    for cand in candidates:
        if cand and (Path(cand).exists() or shutil.which(cand) is not None):
            return cand
    raise FileNotFoundError("verilator executable not found")


def build_sim_lib() -> Path:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    lib_path = BUILD_DIR / "libtt_um_sandeep271958_uplse_sram.so"
    bridge_src = TEST_DIR / "verilator_bridge.cpp"

    for pattern in ("*.o", "*.so", "Vtt_um_sandeep271958_uplse*"):
        for old in BUILD_DIR.glob(pattern):
            old.unlink()

    vbin = find_verilator()
    subprocess.run(
        [
            vbin,
            "--cc",
            "-Wall",
            "-Wno-DECLFILENAME",
            "-Wno-UNUSEDSIGNAL",
            "-Wno-STMTDLY",
            "--no-timing",
            "-DFUNCTIONAL",
            "-DSIM",
            "--x-initial",
            "unique",
            "--x-assign",
            "unique",
            "--top-module",
            "tt_um_sandeep271958_uplse",
            "--Mdir",
            str(BUILD_DIR),
            *[str(p) for p in RTL_SOURCES],
        ],
        check=True,
    )

    vroot = subprocess.check_output([vbin, "--getenv", "VERILATOR_ROOT"], text=True).strip()
    vinc = Path(vroot) / "include"
    model_cpps = sorted(str(p) for p in BUILD_DIR.glob("Vtt_um_sandeep271958_uplse*.cpp"))
    cxx = shutil.which("clang++") or shutil.which("g++") or "c++"
    extra_link = ["-pthread", "-Wl,--no-as-needed", "-latomic"] if sys.platform.startswith("linux") else []
    subprocess.run(
        [
            cxx,
            "-O2",
            "-std=c++17",
            "-shared",
            "-fPIC",
            "-I",
            str(BUILD_DIR),
            "-I",
            str(vinc),
            "-I",
            str(vinc / "vltstd"),
            str(bridge_src),
            *model_cpps,
            str(vinc / "verilated.cpp"),
            str(vinc / "verilated_threads.cpp"),
            *extra_link,
            "-o",
            str(lib_path),
        ],
        check=True,
    )
    return lib_path


class SramSmokeDut:
    def __init__(self, lib_path: Path):
        lib = ctypes.CDLL(str(lib_path))
        lib.sim_create.restype = ctypes.c_void_p
        lib.sim_destroy.argtypes = [ctypes.c_void_p]
        lib.sim_step_clock.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint8,
            ctypes.c_uint8,
            ctypes.c_uint8,
            ctypes.c_uint8,
        ]
        lib.sim_get_outputs.argtypes = [ctypes.c_void_p]
        lib.sim_get_outputs.restype = ctypes.c_uint32
        self._lib = lib
        self._h = lib.sim_create()

    def close(self):
        if self._h:
            self._lib.sim_destroy(self._h)
            self._h = None

    def step(self, rst_n: int, ena: int, ui_in: int, uio_in: int) -> tuple[int, int, int]:
        self._lib.sim_step_clock(self._h, rst_n & 1, ena & 1, ui_in & 0xFF, uio_in & 0xFF)
        raw = self._lib.sim_get_outputs(self._h)
        return raw & 0xFF, (raw >> 8) & 0xFF, (raw >> 16) & 0xFF

    def reset(self):
        for _ in range(5):
            uo, uio_out, uio_oe = self.step(0, 1, CMD_SEL, 0)
        assert uo == 0 and uio_out == 0 and uio_oe == 0
        self.step(1, 1, CMD_SEL, 0)

    def set_addr(self, bank: int, addr: int):
        ui_in = (((addr >> 8) & 1) << 6) | ((bank & 3) << 2) | CMD_ADDR
        self.step(1, 1, ui_in, addr & 0xFF)

    def write_byte(self, bank: int, addr: int, lane: int, data: int):
        self.set_addr(bank, addr)
        self.step(1, 1, ((lane & 3) << 4) | CMD_WRITE, data & 0xFF)
        self.step(1, 1, CMD_SEL, 0)

    def write_word(self, bank: int, addr: int, word: int):
        self.set_addr(bank, addr)
        for lane in range(4):
            self.step(1, 1, (lane << 4) | CMD_WRITE, (word >> (8 * lane)) & 0xFF)
        self.step(1, 1, CMD_SEL, 0)

    def read_word(self, bank: int, addr: int) -> int:
        self.set_addr(bank, addr)
        self.step(1, 1, ((bank & 3) << 2) | CMD_READ, 0)
        self.step(1, 1, ((bank & 3) << 2) | CMD_SEL, 0)
        self.step(1, 1, ((bank & 3) << 2) | CMD_SEL, 0)
        word = 0
        for lane in range(4):
            uo, _, _ = self.step(1, 1, (lane << 4) | ((bank & 3) << 2) | CMD_SEL, 0)
            word |= uo << (8 * lane)
        return word


def run_tests() -> int:
    lib_path = build_sim_lib()
    dut = SramSmokeDut(lib_path)
    try:
        dut.reset()

        key_addrs = [0, 1, 2, 4, 8, 16, 32, 64, 128, 256, 511]
        expected = {}
        for bank in range(3):
            for addr in key_addrs:
                val = (((0xA0 + bank * 0x17) << 24) | ((addr ^ 0x155) << 12) | ((bank + 1) * 0x137 + addr)) & 0xFFFFFFFF
                expected[(bank, addr)] = val
                dut.write_word(bank, addr, val)

        for bank in range(3):
            addr = key_addrs[bank + 1]
            patch = 0x5A ^ (bank * 0x11)
            lane = bank % 4
            dut.write_byte(bank, addr, lane, patch)
            mask = 0xFF << (8 * lane)
            expected[(bank, addr)] = (expected[(bank, addr)] & ~mask) | (patch << (8 * lane))

        for bank in range(3):
            for addr in key_addrs:
                got = dut.read_word(bank, addr)
                exp = expected[(bank, addr)]
                assert got == exp, f"Bank {bank} addr {addr}: exp 0x{exp:08X}, got 0x{got:08X}"

        rng = random.Random(20261210)
        for _ in range(64):
            bank = rng.randint(0, 2)
            addr = rng.randint(0, 511)
            if (bank, addr) not in expected:
                seed = rng.randint(0, 0xFFFFFFFF)
                expected[(bank, addr)] = seed
                dut.write_word(bank, addr, seed)
            else:
                lane = rng.randint(0, 3)
                val = rng.randint(0, 255)
                dut.write_byte(bank, addr, lane, val)
                mask = 0xFF << (8 * lane)
                expected[(bank, addr)] = (expected[(bank, addr)] & ~mask) | (val << (8 * lane))
            got = dut.read_word(bank, addr)
            assert got == expected[(bank, addr)]

        # Check ena=0 protects stored words
        dut.set_addr(0, 0)
        dut.step(1, 0, CMD_WRITE, 0xFF)
        dut.step(1, 0, CMD_SEL, 0)
        assert dut.read_word(0, 0) == expected[(0, 0)]

        print(f"T2.0 Verilator 3x512x32 SRAM Smoke PASS: {len(expected)} unique words verified across 3 banks.")
        return 0
    finally:
        dut.close()


if __name__ == "__main__":
    raise SystemExit(run_tests())
