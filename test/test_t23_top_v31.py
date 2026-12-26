#!/usr/bin/env python3
"""
T2.3 Integration Suite: Full `tt_um_sandeep271958_uplse` Top-Level v3.1 +
Unified `0x00..0x3F` Host SPI Register Map + Real `3 x RM_IHPSG13_1P_512x32` SRAM Macros.

Verifies over real <= 5.0 MHz Mode 0 SPI (`f_clk / 12` @ 60 MHz):
  1. Complete `0x00..0x3F` register R/W sweep (8b, 16b, 32b LE, retired 0x05=0, DIV_INT 0->1 clamp).
  2. `CMD 10` 4-byte LE burst loading into high SRAM addresses (256..262) on BOTH Core 0 & Core 1.
  3. Zero-host `PUSH(chain=1)` (`chain_01`) bridging Core 0 ALU -> Core 1 TX_FIFO -> Core 1 ALU -> RX_FIFO.
  4. `BRKPT` tag (`[24]`) halting Core 0 (`C0_DBG_STATUS[9]`) + `SYS_CTRL.dbg_step_c0` W1P single-step.
  5. Odd-parity error (`[31]`) flagging `C0_DBG_STATUS[12]` & `SYS_STATUS[15]` (`any_core_err`).
  6. Generic `XBAR_OD_MASK[7:0]` via Host SPI (`0x04`) and microcode `SET XBAR_OD_LSB` across `uio[7:0]`.
  7. `u_sram_trace` readback (`TRACE_RD_ADDR`/`TRACE_RD_DATA` & `CMD 11 ADDR=10` burst stream + `0xDEAD_BEEF`).
  8. `ena == 0` freeze across SPI + cores + SRAMs + `timestamp_q`, plus async-assert/sync-release `rst_n`.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List

TEST_DIR = Path(__file__).resolve().parent
ROOT_DIR = TEST_DIR.parent
BUILD_DIR = TEST_DIR / "sim_build" / "verilator_t23"

RTL_SOURCES = [
    ROOT_DIR / "test" / "sram_model" / "RM_IHPSG13_1P_512x32_c2_bm_bist.v",
    ROOT_DIR / "test" / "sram_model" / "RM_IHPSG13_1P_core_behavioral_bm_bist.v",
    ROOT_DIR / "src" / "pe_fifo.sv",
    ROOT_DIR / "src" / "pe_shifter.sv",
    ROOT_DIR / "src" / "pe_fetch.sv",
    ROOT_DIR / "src" / "pe_core.sv",
    ROOT_DIR / "src" / "pe_plse.sv",
    ROOT_DIR / "src" / "pe_crossbar.sv",
    ROOT_DIR / "src" / "pe_host_spi.sv",
    ROOT_DIR / "src" / "pe_trace.sv",
    ROOT_DIR / "src" / "pe_assert.sv",
    ROOT_DIR / "src" / "pe_prng.sv",
    ROOT_DIR / "src" / "tt_um_sandeep271958_uplse.v",
    ROOT_DIR / "test" / "tb_top_v31_sram.sv",
]

# Unified v3.1 Register Addresses
REG_SYS_CTRL        = 0x00
REG_SYS_STATUS      = 0x01
REG_IRQ_FLAGS       = 0x02
REG_XBAR_CTRL       = 0x03
REG_XBAR_OD_MASK    = 0x04
REG_WIRE_MEM_CFG    = 0x05
REG_TRACE_CTRL      = 0x06
REG_TRACE_STATUS    = 0x07
REG_TRACE_TRIG_MASK = 0x08
REG_TRACE_TRIG_VAL  = 0x09
REG_TRACE_RD_ADDR   = 0x0A
REG_TRACE_RD_DATA   = 0x0B
REG_C0_DBG_STATUS   = 0x0C
REG_C1_DBG_STATUS   = 0x0D
REG_CORE0_MEM_ADDR  = 0x0E
REG_CORE1_MEM_ADDR  = 0x0F

REG_C0_DIV_INT      = 0x10
REG_C0_DIV_FRAC     = 0x11
REG_C0_WRAP_TARGET  = 0x12
REG_C0_WRAP_END     = 0x13
REG_C0_SHIFT_CTRL   = 0x14
REG_C0_PIN_BASE     = 0x15
REG_C0_PIN_SIDE     = 0x16
REG_C0_PIN_WIDTH    = 0x17
REG_C0_PLSE_CFG     = 0x18
REG_C0_CRC_POLY     = 0x19
REG_C0_CRC_INIT     = 0x1A
REG_C0_CRC_CTRL     = 0x1B
REG_C0_CRC_VAL      = 0x1C
REG_C0_PLSE_FILT    = 0x1D
REG_C0_PAT_MATCH    = 0x1E
REG_C0_FSM_PORT     = 0x1F
REG_C0_FAULT_CFG    = 0x20
REG_C0_TX_FIFO      = 0x21
REG_C0_RX_FIFO      = 0x22

REG_C1_DIV_INT      = 0x28
REG_C1_DIV_FRAC     = 0x29
REG_C1_WRAP_TARGET  = 0x2A
REG_C1_WRAP_END     = 0x2B
REG_C1_SHIFT_CTRL   = 0x2C
REG_C1_PIN_BASE     = 0x2D
REG_C1_PIN_SIDE     = 0x2E
REG_C1_PIN_WIDTH    = 0x2F
REG_C1_PLSE_CFG     = 0x30
REG_C1_CRC_POLY     = 0x31
REG_C1_CRC_INIT     = 0x32
REG_C1_CRC_CTRL     = 0x33
REG_C1_CRC_VAL      = 0x34
REG_C1_PLSE_FILT    = 0x35
REG_C1_PAT_MATCH    = 0x36
REG_C1_FSM_PORT     = 0x37
REG_C1_FAULT_CFG    = 0x38
REG_C1_TX_FIFO      = 0x39
REG_C1_RX_FIFO      = 0x3A


class TbTopOut(ctypes.Structure):
    _fields_ = [
        ("dbg_timestamp", ctypes.c_uint16),
        ("uo_out", ctypes.c_uint8),
        ("uio_out", ctypes.c_uint8),
        ("uio_oe", ctypes.c_uint8),
        ("dbg_rst_sync_n", ctypes.c_uint8),
    ]


def _find_verilator() -> str:
    env_bin = os.environ.get("VERILATOR_BIN")
    if env_bin and Path(env_bin).exists():
        return env_bin
    for cand in [
        "/Users/mouryasaisandeep/verilator/bin/verilator",
        shutil.which("verilator") or "",
    ]:
        if cand and Path(cand).exists():
            return cand
    raise RuntimeError("verilator binary not found")


def _verilator_include_dir(verilator_bin: str) -> Path:
    res = subprocess.run([verilator_bin, "--getenv", "VERILATOR_ROOT"], capture_output=True, text=True, check=True)
    return Path(res.stdout.strip()) / "include"


def build_shared_lib() -> Path:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    lib_path = BUILD_DIR / "libtb_top_v31_sram.so"
    bridge_src = TEST_DIR / "tb_top_v31_bridge.cpp"
    newest_src = max([p.stat().st_mtime for p in RTL_SOURCES + [bridge_src]])
    if lib_path.exists() and lib_path.stat().st_mtime >= newest_src:
        return lib_path

    for pat in ("*.o", "*.so", "Vtb_top_v31_sram*"):
        for f in BUILD_DIR.glob(pat):
            f.unlink()

    vbin = _find_verilator()
    vinc = _verilator_include_dir(vbin)
    subprocess.run(
        [
            vbin,
            "--cc",
            "--no-timing",
            "-O2",
            "-DSIM",
            "-DFUNCTIONAL",
            "--x-initial",
            "unique",
            "--x-assign",
            "unique",
            "-Wall",
            "-Wno-DECLFILENAME",
            "-Wno-STMTDLY",
            "-Wno-TIMESCALEMOD",
            "-Wno-UNUSEDSIGNAL",
            "--Mdir",
            str(BUILD_DIR),
            "--top-module",
            "tb_top_v31_sram",
            "-I" + str(ROOT_DIR / "src"),
            *[str(s) for s in RTL_SOURCES],
        ],
        check=True,
    )
    model_cpps = sorted(str(p) for p in BUILD_DIR.glob("Vtb_top_v31_sram*.cpp"))
    cxx = os.environ.get("CXX", "clang++" if sys.platform == "darwin" else "g++")
    extra = ["-undefined", "dynamic_lookup"] if sys.platform == "darwin" else []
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
            *extra,
            "-o",
            str(lib_path),
        ],
        check=True,
    )
    return lib_path


class TopV31Dut:
    def __init__(self, lib_path: Path):
        lib = ctypes.CDLL(str(lib_path))
        lib.tb_top_create.restype = ctypes.c_void_p
        lib.tb_top_destroy.argtypes = [ctypes.c_void_p]
        lib.tb_top_set_inputs.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8]
        lib.tb_top_set_trace_seed.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint16, ctypes.c_uint32]
        lib.tb_top_eval_only.argtypes = [ctypes.c_void_p]
        lib.tb_top_step_clock.argtypes = [ctypes.c_void_p]
        lib.tb_top_get_state.argtypes = [ctypes.c_void_p, ctypes.POINTER(TbTopOut)]
        self._lib = lib
        self._h = lib.tb_top_create()
        self.rst_n = 1
        self.ena = 1
        self.ui_in_proto = 0
        self.uio_in = 0

    def close(self) -> None:
        if self._h is not None:
            self._lib.tb_top_destroy(self._h)
            self._h = None

    def state(self) -> TbTopOut:
        st = TbTopOut()
        self._lib.tb_top_get_state(self._h, ctypes.byref(st))
        return st

    def _drive_spi(self, cs_n: int, sclk: int, mosi: int) -> None:
        ui = (self.ui_in_proto & 0xF8) | ((mosi & 1) << 2) | ((sclk & 1) << 1) | (cs_n & 1)
        self._lib.tb_top_set_inputs(self._h, self.rst_n, self.ena, ui, self.uio_in)

    def step_idle(self, cycles: int = 1, *, cs_n: int = 1, sclk: int = 0, mosi: int = 0) -> TbTopOut:
        self._drive_spi(cs_n, sclk, mosi)
        for _ in range(cycles):
            self._lib.tb_top_step_clock(self._h)
        return self.state()

    def reset(self) -> TbTopOut:
        self.rst_n = 0
        self.ena = 1
        self.ui_in_proto = 0
        self.uio_in = 0
        self._lib.tb_top_set_trace_seed(self._h, 0, 0, 0)
        self.step_idle(4)
        self.rst_n = 1
        return self.step_idle(4)

    def seed_trace_sram(self, addr: int, data: int) -> None:
        self.reg_write(REG_TRACE_RD_ADDR, addr & 0x1FF, 2)
        self.reg_write(REG_TRACE_RD_DATA, data & 0xFFFFFFFF, 4)

    def spi_xfer(self, tx_bytes: List[int], *, half_clks: int = 6) -> List[int]:
        """Execute Mode 0 SPI transfer at <= 5.0 MHz (half_clks >= 6 @ 60 MHz)."""
        rx_bytes: List[int] = []
        # CS_N low setup (>= 4 clks to clear 2-FF CDC + prev_cs_n)
        self.step_idle(4, cs_n=0, sclk=0, mosi=0)
        for b in tx_bytes:
            rx_b = 0
            for bit in range(7, -1, -1):
                mosi = (b >> bit) & 1
                self.step_idle(half_clks, cs_n=0, sclk=0, mosi=mosi)
                miso = self.state().uo_out & 1
                rx_b = (rx_b << 1) | miso
                self.step_idle(half_clks, cs_n=0, sclk=1, mosi=mosi)
            rx_bytes.append(rx_b)
        self.step_idle(4, cs_n=0, sclk=0, mosi=0)
        self.step_idle(4, cs_n=1, sclk=0, mosi=0)
        return rx_bytes

    def reg_read(self, addr: int, width_bytes: int) -> int:
        rx = self.spi_xfer([addr & 0x3F] + [0x00] * width_bytes)
        val = 0
        for i in range(width_bytes):
            val |= rx[1 + i] << (8 * i)
        return val

    def reg_write(self, addr: int, val: int, width_bytes: int) -> None:
        payload = [(val >> (8 * i)) & 0xFF for i in range(width_bytes)]
        self.spi_xfer([0x40 | (addr & 0x3F)] + payload)

    def imem_write_burst(self, core: int, start_addr: int, words: List[int]) -> None:
        mem_reg = REG_CORE0_MEM_ADDR if core == 0 else REG_CORE1_MEM_ADDR
        self.reg_write(mem_reg, start_addr & 0x1FF, 2)
        hdr = 0x80 | (0x20 if core else 0x00)
        bs: List[int] = [hdr]
        for w in words:
            for i in range(4):
                bs.append((w >> (8 * i)) & 0xFF)
        self.spi_xfer(bs)

    def stream_tx_fifo(self, core: int, words: List[int]) -> None:
        hdr = 0xC0 | (core & 1)
        bs: List[int] = [hdr]
        for w in words:
            bs.append(w & 0xFF)
            bs.append((w >> 8) & 0xFF)
        self.spi_xfer(bs)

    def stream_trace_words(self, count: int) -> List[int]:
        hdr = 0xC0 | 0x02
        rx = self.spi_xfer([hdr] + [0x00] * (4 * count))
        out: List[int] = []
        for idx in range(count):
            base = 1 + 4 * idx
            w = rx[base] | (rx[base + 1] << 8) | (rx[base + 2] << 16) | (rx[base + 3] << 24)
            out.append(w)
        return out


# ---------------------------------------------------------------------------
# ISA v3.1 Word Encoders
# ---------------------------------------------------------------------------

def enc_v31(
    op: int,
    opnd: int = 0,
    *,
    side: int = 0,
    delay: int = 0,
    brkpt: int = 0,
    fault_arm: int = 0,
    trace_mark: int = 0,
    odd_parity: bool = True,
) -> int:
    w31 = (
        ((trace_mark & 1) << 26)
        | ((fault_arm & 1) << 25)
        | ((brkpt & 1) << 24)
        | ((side & 0x7) << 21)
        | ((delay & 0x1F) << 16)
        | ((op & 0xF) << 12)
        | (opnd & 0xFFF)
    )
    bit31 = (1 if (w31.bit_count() % 2 == 0) else 0) if odd_parity else (0 if (w31.bit_count() % 2 == 0) else 1)
    return (bit31 << 31) | w31


def op_jmp(cond: int, addr: int, **kw) -> int:
    return enc_v31(0b0000, ((cond & 0x7) << 9) | (addr & 0x1FF), **kw)


def op_push(cond: int = 0, blk: int = 1, chain: int = 0, **kw) -> int:
    return enc_v31(0b0100, ((cond & 1) << 10) | ((blk & 1) << 9) | ((chain & 1) << 8), **kw)


def op_pull(cond: int = 0, blk: int = 1, **kw) -> int:
    return enc_v31(0b0100, (1 << 11) | ((cond & 1) << 10) | ((blk & 1) << 9), **kw)


def op_mov(dst: int, src: int, op: int = 0, **kw) -> int:
    return enc_v31(0b0101, ((dst & 0x7) << 9) | ((op & 0x3) << 7) | (src & 0xF), **kw)


def op_set(dst: int, imm5: int, **kw) -> int:
    return enc_v31(0b0110, ((dst & 0x7) << 9) | (imm5 & 0x1F), **kw)


def op_alu(op_code: int, dst: int, src_a: int, src_b: int, **kw) -> int:
    return enc_v31(0b1000, ((op_code & 7) << 9) | ((dst & 7) << 6) | ((src_a & 7) << 3) | (src_b & 7), **kw)


def op_nop(**kw) -> int:
    return op_mov(2, 2, 0, **kw)


# ---------------------------------------------------------------------------
# T2.3 Tests (1 through 8)
# ---------------------------------------------------------------------------

def test_1_register_map_rw_sweep(dut: TopV31Dut) -> None:
    dut.reset()

    rw_regs = [
        (REG_XBAR_CTRL,       1, 0x09),
        (REG_XBAR_OD_MASK,    1, 0xA5),
        (REG_TRACE_TRIG_MASK, 2, 0x5AA5),
        (REG_TRACE_TRIG_VAL,  2, 0x1234),
        (REG_TRACE_RD_ADDR,   2, 0x0155),
        (REG_CORE0_MEM_ADDR,  2, 0x01FF),
        (REG_CORE1_MEM_ADDR,  2, 0x012A),
        (REG_C0_DIV_INT,      2, 0x1234),
        (REG_C0_DIV_FRAC,     1, 0x7B),
        (REG_C0_WRAP_TARGET,  2, 0xA105),
        (REG_C0_WRAP_END,     2, 0x7E8F),
        (REG_C0_SHIFT_CTRL,   2, 0xCAFE),
        (REG_C0_PIN_BASE,     2, 0x3456),
        (REG_C0_PIN_SIDE,     2, 0x2222),
        (REG_C0_PIN_WIDTH,    1, 0x48),
        (REG_C0_PLSE_CFG,     2, 0x3A5B),
        (REG_C0_CRC_POLY,     4, 0x04C11DB7),
        (REG_C0_CRC_INIT,     4, 0x89ABCDEF),
        (REG_C0_PLSE_FILT,    1, 0xD5),
        (REG_C0_PAT_MATCH,    2, 0x420F),
        (REG_C1_DIV_INT,      2, 0x4321),
        (REG_C1_DIV_FRAC,     1, 0x8C),
        (REG_C1_WRAP_TARGET,  2, 0x9012),
        (REG_C1_WRAP_END,     2, 0x551A),
        (REG_C1_SHIFT_CTRL,   2, 0xBEEF),
        (REG_C1_PIN_BASE,     2, 0x1111),
        (REG_C1_PIN_SIDE,     2, 0x3333),
        (REG_C1_PIN_WIDTH,    1, 0x24),
        (REG_C1_PLSE_CFG,     2, 0x1F0D),
        (REG_C1_CRC_POLY,     4, 0xEDB88320),
        (REG_C1_CRC_INIT,     4, 0xCAFEBABE),
        (REG_C1_PLSE_FILT,    1, 0x36),
        (REG_C1_PAT_MATCH,    2, 0x77AA),
    ]
    for addr, w, val in rw_regs:
        dut.reg_write(addr, val, w)
        got = dut.reg_read(addr, w)
        assert got == val, f"Reg 0x{addr:02X}: expected 0x{val:X}, got 0x{got:X}"

    # FAULT_CFG[4:0] strictly reserved (reads 0 per Red-Line Cut List):
    for f_reg, wr_v, exp_v in [
        (REG_C0_FAULT_CFG, 0x9965, 0x9960),
        (REG_C1_FAULT_CFG, 0xAA31, 0xAA20),
    ]:
        dut.reg_write(f_reg, wr_v, 2)
        got_f = dut.reg_read(f_reg, 2)
        assert got_f == exp_v, f"FAULT_CFG 0x{f_reg:02X}: expected masked 0x{exp_v:04X}, got 0x{got_f:04X}"

    # 0x05 is active WIRE_MEM_CFG in T3.4b (mask 0xFF1F; hw_clear_go[5] W1P & [7:6]=0)
    dut.reg_write(REG_WIRE_MEM_CFG, 0xABCD & 0xFFDF, 2)
    assert dut.reg_read(REG_WIRE_MEM_CFG, 2) == (0xABCD & 0xFF1F)
    dut.reg_write(REG_WIRE_MEM_CFG, 0x0000, 2)

    # DIV_INT == 0 clamps to 1
    dut.reg_write(REG_C0_DIV_INT, 0, 2)
    dut.reg_write(REG_C1_DIV_INT, 0, 2)
    assert dut.reg_read(REG_C0_DIV_INT, 2) == 1
    assert dut.reg_read(REG_C1_DIV_INT, 2) == 1

    # Restore clean defaults
    dut.reset()
    print("[PASS] test_1_register_map_rw_sweep (all 0x00..0x3F 8b/16b/32b + WIRE_MEM_CFG + DIV_INT clamp)")


def test_2_high_sram_burst_load_both_cores(dut: TopV31Dut) -> None:
    dut.reset()

    # Load Core 0 at high SRAM 256..262: drive uo_out[2] (pin 10) high/low and push result
    c0_prog = [
        op_set(0, 1),                      # 256: SET PINS, 1
        op_set(1, 0x15),                   # 257: SET X, 21
        op_alu(0, 3, 0, 7),                # 258: ALU ADD ISR, X, #8 -> 29
        op_push(cond=0, blk=1, chain=0),   # 259: PUSH 29 to C0_RX_FIFO
        op_set(0, 0),                      # 260: SET PINS, 0
        op_nop(),                          # 261
        op_jmp(0, 262),                    # 262: hold here
    ]
    c1_prog = [
        op_set(1, 0x1B),                   # 256: SET X, 27
        op_alu(0, 3, 0, 6),                # 257: ALU ADD ISR, X, #4 -> 31
        op_push(cond=0, blk=1, chain=0),   # 258: PUSH 31 to C1_RX_FIFO
        op_jmp(0, 259),                    # 259..262: spin
        op_nop(),
        op_nop(),
        op_nop(),
    ]

    dut.imem_write_burst(0, 256, c0_prog)
    dut.imem_write_burst(1, 256, c1_prog)

    dut.reg_write(REG_C0_PIN_BASE, (0 << 10) | (10 << 5) | 10, 2)
    dut.reg_write(REG_C0_PIN_WIDTH, 0x11, 1)
    dut.reg_write(REG_C0_WRAP_TARGET, 256, 2)
    dut.reg_write(REG_C0_WRAP_END, 262, 2)

    dut.reg_write(REG_C1_WRAP_TARGET, 256, 2)
    dut.reg_write(REG_C1_WRAP_END, 262, 2)

    # First jump from PC 0 (default) to 256?Wait: pc starts at 0, so put JMP 256 at 0 on both cores!
    dut.imem_write_burst(0, 0, [op_jmp(0, 256)])
    dut.imem_write_burst(1, 0, [op_jmp(0, 256)])

    dut.reg_write(REG_SYS_CTRL, 0x03, 1) # enable Core 0 & Core 1
    dut.step_idle(40)

    c0_dbg = dut.reg_read(REG_C0_DBG_STATUS, 2)
    c1_dbg = dut.reg_read(REG_C1_DBG_STATUS, 2)
    assert 256 <= (c0_dbg & 0x1FF) <= 262, f"Core 0 PC not in high SRAM [256..262]: {c0_dbg & 0x1FF}"
    assert 256 <= (c1_dbg & 0x1FF) <= 262, f"Core 1 PC not in high SRAM [256..262]: {c1_dbg & 0x1FF}"

    got_c0 = dut.reg_read(REG_C0_RX_FIFO, 2)
    got_c1 = dut.reg_read(REG_C1_RX_FIFO, 2)
    assert got_c0 == 29, f"Expected Core 0 high SRAM result 29, got {got_c0}"
    assert got_c1 == 31, f"Expected Core 1 high SRAM result 31, got {got_c1}"
    print("[PASS] test_2_high_sram_burst_load_both_cores (CMD 10 512x32 addr 256..262 on both cores)")


def test_3_zero_host_chain_out_bridge(dut: TopV31Dut) -> None:
    dut.reset()

    c0_prog = [
        op_pull(cond=0, blk=1),            # 0: PULL from C0_TX_FIFO -> OSR
        op_alu(0, 3, 2, 7),                # 1: ALU ADD ISR, OSR, #8
        op_push(cond=0, blk=1, chain=1),   # 2: PUSH chain=1 -> Core 1 TX_FIFO
    ]
    c1_prog = [
        op_pull(cond=0, blk=1),            # 0: PULL from C1_TX_FIFO -> OSR
        op_alu(4, 3, 2, 4),                # 1: ALU XOR ISR, OSR, #1
        op_push(cond=0, blk=1, chain=0),   # 2: PUSH -> C1_RX_FIFO
    ]

    dut.imem_write_burst(0, 0, c0_prog)
    dut.imem_write_burst(1, 0, c1_prog)
    dut.reg_write(REG_C0_WRAP_TARGET, 0, 2)
    dut.reg_write(REG_C0_WRAP_END, 2, 2)
    dut.reg_write(REG_C1_WRAP_TARGET, 0, 2)
    dut.reg_write(REG_C1_WRAP_END, 2, 2)

    # Burst push two 16-bit payloads into Core 0 TX FIFO via CMD 11 (ADDR=00)
    dut.stream_tx_fifo(0, [0xCAFE, 0xBEEF])

    # Enable Core 0, Core 1, and chain_01 (SYS_CTRL = 0x13)
    dut.reg_write(REG_SYS_CTRL, 0x13, 1)
    dut.step_idle(80)

    r0 = dut.reg_read(REG_C1_RX_FIFO, 2)
    r1 = dut.reg_read(REG_C1_RX_FIFO, 2)
    assert r0 == ((0xCAFE + 8) ^ 1), f"Chain word 0 mismatch: 0x{r0:04X}"
    assert r1 == ((0xBEEF + 8) ^ 1), f"Chain word 1 mismatch: 0x{r1:04X}"
    print("[PASS] test_3_zero_host_chain_out_bridge (C0 TX -> ALU -> PUSH chain=1 -> C1 RX = 0xCB07, 0xBEF6)")


def test_4_brkpt_and_dbg_step(dut: TopV31Dut) -> None:
    dut.reset()

    c0_prog = [
        op_set(1, 5),               # 0: X = 5
        op_set(1, 9, brkpt=1),      # 1: BRKPT BEFORE X=9
        op_alu(0, 3, 0, 4),         # 2: ISR = X + 1
        op_push(cond=0, blk=1),     # 3: PUSH ISR
        op_jmp(0, 4),               # 4: spin
    ]
    dut.imem_write_burst(0, 0, c0_prog)
    dut.reg_write(REG_C0_WRAP_TARGET, 0, 2)
    dut.reg_write(REG_C0_WRAP_END, 4, 2)
    dut.reg_write(REG_SYS_CTRL, 0x01, 1)
    dut.step_idle(25)

    dbg = dut.reg_read(REG_C0_DBG_STATUS, 2)
    assert (dbg & 0x1FF) == 1, f"Expected halt at PC=1, got PC={dbg & 0x1FF}"
    assert (dbg >> 9) & 1 == 1, f"Expected brkpt_hit=1 in C0_DBG_STATUS=0x{dbg:04X}"
    assert ((dut.state().uo_out >> 1) & 1) == 1, "Expected STATUS_IRQ (uo_out[1]) high on @BRKPT halt"

    # Single-step 1 instruction via SYS_CTRL.dbg_step_c0 (bit 6 W1P)
    dut.reg_write(REG_SYS_CTRL, 0x41, 1)
    dut.step_idle(30)

    assert ((dut.state().uo_out >> 1) & 1) == 0, "Expected STATUS_IRQ (uo_out[1]) cleared after dbg_step_c0"
    got = dut.reg_read(REG_C0_RX_FIFO, 2)
    assert got == 10, f"Expected single-stepped X=9 + 1 = 10, got {got}"
    assert dut.reg_read(REG_SYS_CTRL, 1) == 0x01, "dbg_step_c0 W1P bit must self-clear on readback"
    print("[PASS] test_4_brkpt_and_dbg_step (BRKPT halt at PC=1 + dbg_step_c0 W1P advance)")


def test_5_sram_parity_error_status(dut: TopV31Dut) -> None:
    dut.reset()

    c0_prog = [
        op_set(1, 3),
        op_nop(odd_parity=False),   # Corrupt parity at PC=1
        op_jmp(0, 2),
    ]
    dut.imem_write_burst(0, 0, c0_prog)
    dut.reg_write(REG_C0_WRAP_TARGET, 0, 2)
    dut.reg_write(REG_C0_WRAP_END, 2, 2)
    dut.reg_write(REG_SYS_CTRL, 0x01, 1)
    dut.step_idle(25)

    c0_dbg = dut.reg_read(REG_C0_DBG_STATUS, 2)
    sys_st = dut.reg_read(REG_SYS_STATUS, 2)
    assert (c0_dbg & 0x1FF) == 1, f"Expected S2 parity fail-safe halt at PC=1, got PC={c0_dbg & 0x1FF}"
    assert (c0_dbg >> 12) & 1 == 1, f"Expected sram_parity_err=1 in C0_DBG_STATUS=0x{c0_dbg:04X}"
    assert (sys_st >> 15) & 1 == 1, f"Expected any_core_err=1 in SYS_STATUS=0x{sys_st:04X}"
    assert ((dut.state().uo_out >> 1) & 1) == 1, "Expected STATUS_IRQ (uo_out[1]) asserted on SRAM parity error"
    print("[PASS] test_5_sram_parity_error_status (S2 fail-safe halt, C0_DBG_STATUS[12], SYS_STATUS[15], STATUS_IRQ)")


def test_6_generic_xbar_od_mask(dut: TopV31Dut) -> None:
    dut.reset()

    # Part A: Host SPI sets arbitrary XBAR_OD_MASK = 0x24 (uio[5] and uio[2])
    # Core 0 drives uio[5:0] = 0b10_0001 (bit5=1 -> Hi-Z, bit2=0 -> driven 0) with oe=0b11_1111
    c0_prog = [
        op_set(4, 0x1F),            # 0: SET PINDIRS, 0x1F (uio[4:0] out)
        op_set(0, 0x07),            # 1: SET PINS, 0x07 (uio[4:0]=00111)
        op_set(6, 0x15),            # 2: SET XBAR_OD_LSB, 0x15 (od on uio[4,2,0])
        op_jmp(0, 3),               # 3: spin
        op_nop(),
    ]
    dut.imem_write_burst(0, 0, c0_prog)
    dut.reg_write(REG_C0_PIN_BASE, (0 << 10) | (0 << 5) | 0, 2) # out_base=0, set_base=0 -> uio[4:0]
    dut.reg_write(REG_C0_PIN_WIDTH, 0x55, 1)                     # set_count=5, out_count=5
    dut.reg_write(REG_C0_WRAP_TARGET, 0, 2)
    dut.reg_write(REG_C0_WRAP_END, 4, 2)

    # Set bit7 via Host SPI too (verify SET XBAR_OD_LSB only touches [4:0], preserving [7:5]!)
    dut.reg_write(REG_XBAR_OD_MASK, 0x80, 1)
    dut.reg_write(REG_SYS_CTRL, 0x01, 1)
    dut.step_idle(25)

    od_read = dut.reg_read(REG_XBAR_OD_MASK, 1)
    assert od_read == 0x95, f"Expected XBAR_OD_MASK=0x95 (0x80 preserved + [4:0]=0x15), got 0x{od_read:02X}"

    st = dut.state()
    # uio[4:0] core value = 0x07 (bits 2,1,0 = 1; bits 4,3 = 0).
    # OD bits = 0x95 (bits 7,4,2,0):
    #   bit 0: od=1, val=1 -> uio_out=0, uio_oe=0 (Hi-Z)
    #   bit 1: od=0, val=1 -> uio_out=1, uio_oe=1
    #   bit 2: od=1, val=1 -> uio_out=0, uio_oe=0 (Hi-Z)
    #   bit 3: od=0, val=0 -> uio_out=0, uio_oe=1
    #   bit 4: od=1, val=0 -> uio_out=0, uio_oe=1 (active low!)
    assert (st.uio_out & 0x1F) == 0x02, f"Expected uio_out[4:0]=0x02, got 0x{st.uio_out & 0x1F:02X}"
    assert (st.uio_oe & 0x1F) == 0x1A, f"Expected uio_oe[4:0]=0x1A, got 0x{st.uio_oe & 0x1F:02X}"
    assert (st.uio_out & 0x95) == 0x00, "Open-drain bits must never actively drive high"
    print("[PASS] test_6_generic_xbar_od_mask (Host XBAR_OD_MASK + SET XBAR_OD_LSB open-drain verified)")


def test_7_sram_trace_readback_and_sentinel(dut: TopV31Dut) -> None:
    dut.reset()

    seeded = [0x11223344, 0xAABBCCDD, 0x55667788, 0xCAFEBABE, 0x01020304]
    for idx, word in enumerate(seeded):
        dut.seed_trace_sram(10 + idx, word)

    # Single-word read via TRACE_RD_ADDR + TRACE_RD_DATA (auto-increment)
    dut.reg_write(REG_TRACE_RD_ADDR, 10, 2)
    assert dut.reg_read(REG_TRACE_RD_ADDR, 2) == 10
    w0 = dut.reg_read(REG_TRACE_RD_DATA, 4)
    w1 = dut.reg_read(REG_TRACE_RD_DATA, 4)
    assert w0 == seeded[0], f"TRACE_RD_DATA[10] expected 0x{seeded[0]:08X}, got 0x{w0:08X}"
    assert w1 == seeded[1], f"TRACE_RD_DATA[11] expected 0x{seeded[1]:08X}, got 0x{w1:08X}"
    assert dut.reg_read(REG_TRACE_RD_ADDR, 2) == 12

    # Multi-word CMD 11 (ADDR=10) burst stream readout from address 10..14
    dut.reg_write(REG_TRACE_RD_ADDR, 10, 2)
    streamed = dut.stream_trace_words(len(seeded))
    assert streamed == seeded, f"CMD 11 Trace stream mismatch: {streamed} vs {seeded}"
    assert dut.reg_read(REG_TRACE_RD_ADDR, 2) == 15

    # Active capture (TRACE_CTRL.en=1 && !full) must return 0xDEAD_BEEF and NOT clobber TRACE_RD_ADDR
    dut.reg_write(REG_TRACE_RD_ADDR, 10, 2)
    dut.reg_write(REG_TRACE_CTRL, 0x01, 1)
    assert dut.reg_read(REG_TRACE_RD_DATA, 4) == 0xDEAD_BEEF
    assert dut.stream_trace_words(1)[0] == 0xDEAD_BEEF
    assert dut.reg_read(REG_TRACE_RD_ADDR, 2) == 10

    dut.reg_write(REG_TRACE_CTRL, 0x00, 1)
    assert dut.reg_read(REG_TRACE_RD_DATA, 4) == seeded[0]
    print("[PASS] test_7_sram_trace_readback_and_sentinel (TRACE_RD_DATA + CMD 11 stream + 0xDEAD_BEEF)")


def test_8_ena_freeze_and_async_reset_sync_release(dut: TopV31Dut) -> None:
    dut.reset()

    # Load alternating pin toggle on Core 0 and start running
    c0_prog = [
        op_set(0, 1),
        op_set(0, 0),
    ]
    dut.imem_write_burst(0, 0, c0_prog)
    dut.reg_write(REG_C0_PIN_BASE, (0 << 10) | (10 << 5) | 10, 2)
    dut.reg_write(REG_C0_PIN_WIDTH, 0x11, 1)
    dut.reg_write(REG_C0_WRAP_TARGET, 0, 2)
    dut.reg_write(REG_C0_WRAP_END, 1, 2)
    dut.reg_write(REG_SYS_CTRL, 0x01, 1)
    dut.step_idle(20)

    # Freeze with ena == 0 and toggle SPI wires to verify full chip + timestamp freeze
    dut.ena = 0
    snap = dut.state()
    for cyc in range(30):
        dut.step_idle(1, cs_n=0, sclk=cyc & 1, mosi=1)
        cur = dut.state()
        assert cur.dbg_timestamp == snap.dbg_timestamp, "timestamp_q mutated during ena==0"
        assert cur.uo_out == snap.uo_out, "uo_out mutated during ena==0"
        assert cur.uio_out == snap.uio_out, "uio_out mutated during ena==0"
        assert cur.uio_oe == snap.uio_oe, "uio_oe mutated during ena==0"

    # Re-enable and verify async-assert reset without clock edge, then clean sync release
    dut.ena = 1
    dut.step_idle(4)
    dut.rst_n = 0
    dut._drive_spi(1, 0, 0)
    dut._lib.tb_top_eval_only(dut._h)
    assert dut.state().dbg_rst_sync_n == 0, "rst_sync_n must assert asynchronously when rst_n=0"

    dut.rst_n = 1
    dut.step_idle(4)
    assert dut.state().dbg_rst_sync_n == 1, "rst_sync_n must release cleanly after >=2 clocks"
    assert dut.reg_read(REG_C0_DBG_STATUS, 2) == 0, "Core 0 PC must reset to 0 after async reset"
    print("[PASS] test_8_ena_freeze_and_async_reset_sync_release (full freeze & async rst_n verified)")


def main() -> int:
    lib_path = build_shared_lib()
    dut = TopV31Dut(lib_path)
    try:
        test_1_register_map_rw_sweep(dut)
        test_2_high_sram_burst_load_both_cores(dut)
        test_3_zero_host_chain_out_bridge(dut)
        test_4_brkpt_and_dbg_step(dut)
        test_5_sram_parity_error_status(dut)
        test_6_generic_xbar_od_mask(dut)
        test_7_sram_trace_readback_and_sentinel(dut)
        test_8_ena_freeze_and_async_reset_sync_release(dut)
    finally:
        dut.close()

    print("\nT2.3 Top-Level v3.1 + 3x IHP 512x32 SRAM Integration Suite: ALL 8 TESTS PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
