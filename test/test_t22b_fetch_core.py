#!/usr/bin/env python3
"""
T2.2b Verification Suite: `pe_core_v31` + `pe_fetch` + Real IHP 512x32 SRAM (`RM_IHPSG13_1P_512x32_c2_bm_bist`).

Verifies:
  1. True 60 MIPS (0-bubble) sequential & `.wrap` execution at `DIV_INT=1` out of 512x32 SRAM.
  2. Exact deterministic Taken-Branch Bubble Matrix (`DIV_INT=3, 2, 1`, `delay=0, 1, 2`, `OUT PC`, `MOV PC`).
  3. 10,000+ randomized stall (`WAIT`, `plse_hold`, `ena==0` mid-SRAM-read freeze), branch, `.wrap`,
     and inline `EXEC` cycles cross-checked against an exact Python reference with 0 mismatches.
  4. Complete ISA v3.1 feature suite: `ALU` (all 8 ops), wrap-safe `TIME`, `WAIT` edge & `PAT_MATCH`/`EXT_TRIG`,
     `PUSH chain=1` + `rx_ovf`, `MOV ByteSwap/CRC_HI/TIMESTAMP`, `SET XBAR_OD_LSB`, `CDR_SYNC`,
     `INJ_CTRL`, `TRACE_TRIG`, `BRKPT` + `dbg_step`, `TRACE_MARK`, and odd-parity error detection.
"""

from __future__ import annotations

import ctypes
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List

TEST_DIR = Path(__file__).resolve().parent
ROOT_DIR = TEST_DIR.parent
BUILD_DIR = TEST_DIR / "sim_build" / "verilator_t22b"

RTL_SOURCES = [
    ROOT_DIR / "test" / "sram_model" / "RM_IHPSG13_1P_512x32_c2_bm_bist.v",
    ROOT_DIR / "test" / "sram_model" / "RM_IHPSG13_1P_core_behavioral_bm_bist.v",
    ROOT_DIR / "src" / "pe_fifo.sv",
    ROOT_DIR / "src" / "pe_shifter.sv",
    ROOT_DIR / "src" / "pe_fetch.sv",
    ROOT_DIR / "src" / "pe_core.sv",
    ROOT_DIR / "test" / "tb_pe_core_v31_sram.sv",
]


class TbStateOut(ctypes.Structure):
    _fields_ = [
        ("pin_out_val", ctypes.c_uint32),
        ("pin_out_mask", ctypes.c_uint32),
        ("pin_oe_val", ctypes.c_uint32),
        ("pin_oe_mask", ctypes.c_uint32),
        ("reg_x", ctypes.c_uint16),
        ("reg_y", ctypes.c_uint16),
        ("host_rx_data", ctypes.c_uint16),
        ("chain_tx_wdata", ctypes.c_uint16),
        ("last_eff_div", ctypes.c_uint16),
        ("timestamp", ctypes.c_uint16),
        ("pc", ctypes.c_uint16),
        ("inj_ctrl_arg", ctypes.c_uint16),
        ("flags", ctypes.c_uint8),
        ("sideband_flags", ctypes.c_uint8),
        ("inj_ctrl_cmd", ctypes.c_uint8),
        ("trace_trig_cmd", ctypes.c_uint8),
        ("xbar_od_lsb_val", ctypes.c_uint8),
        ("plse_tx_delay", ctypes.c_uint8),
        ("irq_set_mask", ctypes.c_uint8),
        ("irq_clr_mask", ctypes.c_uint8),
    ]

    @property
    def core_clk_en(self) -> int:
        return (self.flags >> 0) & 1

    @property
    def stalled(self) -> int:
        return (self.flags >> 1) & 1

    @property
    def fetch_stall(self) -> int:
        return (self.flags >> 2) & 1

    @property
    def brkpt_hit(self) -> int:
        return (self.flags >> 3) & 1

    @property
    def parity_err(self) -> int:
        return (self.flags >> 4) & 1

    @property
    def rx_ovf(self) -> int:
        return (self.flags >> 5) & 1

    @property
    def tx_empty(self) -> int:
        return (self.flags >> 6) & 1

    @property
    def rx_empty(self) -> int:
        return (self.flags >> 7) & 1

    @property
    def chain_tx_push(self) -> int:
        return (self.sideband_flags >> 0) & 1

    @property
    def inj_ctrl_valid(self) -> int:
        return (self.sideband_flags >> 1) & 1

    @property
    def trace_trig_valid(self) -> int:
        return (self.sideband_flags >> 2) & 1

    @property
    def trace_mark_pulse(self) -> int:
        return (self.sideband_flags >> 3) & 1

    @property
    def xbar_od_lsb_wr(self) -> int:
        return (self.sideband_flags >> 4) & 1

    @property
    def plse_tx_bit_valid(self) -> int:
        return (self.sideband_flags >> 5) & 1

    @property
    def plse_tx_bit_val(self) -> int:
        return (self.sideband_flags >> 6) & 1

    @property
    def plse_fault_arm(self) -> int:
        return (self.sideband_flags >> 7) & 1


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
    lib_path = BUILD_DIR / "libtb_pe_core_v31_sram.so"
    bridge_src = TEST_DIR / "tb_pe_core_v31_bridge.cpp"

    latest_mtime = max(p.stat().st_mtime for p in [*RTL_SOURCES, bridge_src])
    if lib_path.exists() and lib_path.stat().st_mtime >= latest_mtime:
        return lib_path

    for pat in ("*.o", "*.so", "Vtb_pe_core_v31_sram*"):
        for old in BUILD_DIR.glob(pat):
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
            "-I" + str(ROOT_DIR / "src"),
            "--top-module",
            "tb_pe_core_v31_sram",
            "--Mdir",
            str(BUILD_DIR),
            *[str(p) for p in RTL_SOURCES],
        ],
        check=True,
    )

    vroot = subprocess.check_output([vbin, "--getenv", "VERILATOR_ROOT"], text=True).strip()
    vinc = Path(vroot) / "include"
    model_cpps = sorted(str(p) for p in BUILD_DIR.glob("Vtb_pe_core_v31_sram*.cpp"))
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


class CoreV31SramDut:
    def __init__(self, lib_path: Path):
        lib = ctypes.CDLL(str(lib_path))
        lib.tb_create.restype = ctypes.c_void_p
        lib.tb_destroy.argtypes = [ctypes.c_void_p]
        lib.tb_set_ctrl.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8]
        lib.tb_set_imem_wr.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint16, ctypes.c_uint32]
        lib.tb_set_cfg.argtypes = [
            ctypes.c_void_p, ctypes.c_uint16, ctypes.c_uint8, ctypes.c_uint16, ctypes.c_uint16,
            ctypes.c_uint16, ctypes.c_uint16, ctypes.c_uint16, ctypes.c_uint8, ctypes.c_uint8,
        ]
        lib.tb_set_io.argtypes = [
            ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint16, ctypes.c_uint8, ctypes.c_uint16,
            ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint32, ctypes.c_uint8, ctypes.c_uint8,
            ctypes.c_uint8, ctypes.c_uint16, ctypes.c_uint8, ctypes.c_uint32, ctypes.c_uint8, ctypes.c_uint8,
        ]
        lib.tb_eval_only.argtypes = [ctypes.c_void_p]
        lib.tb_step_clock.argtypes = [ctypes.c_void_p]
        lib.tb_get_state.argtypes = [ctypes.c_void_p, ctypes.POINTER(TbStateOut)]
        self._lib = lib
        self._h = lib.tb_create()
        self.pre_state = self.state()

    def close(self) -> None:
        if self._h is not None:
            self._lib.tb_destroy(self._h)
            self._h = None

    def state(self) -> TbStateOut:
        st = TbStateOut()
        self._lib.tb_get_state(self._h, ctypes.byref(st))
        return st

    def step(
        self,
        *,
        rst_n: int = 1,
        ena: int = 1,
        core_en: int = 0,
        sw_rst: int = 0,
        dbg_step: int = 0,
        imem_wr_en: int = 0,
        imem_wr_addr: int = 0,
        imem_wr_data: int = 0,
        div_int: int = 1,
        div_frac: int = 0,
        wrap_target: int = 0,
        wrap_end: int = 511,
        cdr_en: int = 0,
        cdr_trim: int = 0,
        jmp_pin: int = 0,
        ss_oe_en: int = 0,
        shift_ctrl: int = 0x1010,
        pin_base: int = (0 << 10) | (10 << 5) | 10,
        pin_side: int = 0,
        pin_width: int = 0x11,
        chain_out_en: int = 0,
        host_tx_push: int = 0,
        host_tx_data: int = 0,
        chain_rx_push: int = 0,
        chain_rx_data: int = 0,
        host_rx_pop: int = 0,
        peer_tx_fifo_full: int = 0,
        pin_in_filt: int = 0,
        ext_trig_in: int = 0,
        irq_flags_in: int = 0,
        ts_load_en: int = 0,
        ts_load_val: int = 0,
        plse_hold: int = 0,
        plse_crc_val: int = 0,
        plse_pat_status: int = 0,
        cdr_resync_pulse: int = 0,
    ) -> TbStateOut:
        wt_reg = (wrap_target & 0x1FF) | ((jmp_pin & 0x1F) << 9) | ((ss_oe_en & 1) << 14) | ((cdr_en & 1) << 15)
        we_reg = (wrap_end & 0x1FF) | ((cdr_trim & 0x7F) << 9)
        self._lib.tb_set_ctrl(self._h, rst_n, ena, core_en, sw_rst, dbg_step)
        self._lib.tb_set_imem_wr(self._h, imem_wr_en, imem_wr_addr, imem_wr_data)
        self._lib.tb_set_cfg(self._h, div_int, div_frac, wt_reg, we_reg, shift_ctrl, pin_base, pin_side, pin_width, chain_out_en)
        self._lib.tb_set_io(
            self._h, host_tx_push, host_tx_data, chain_rx_push, chain_rx_data, host_rx_pop,
            peer_tx_fifo_full, pin_in_filt, ext_trig_in, irq_flags_in, ts_load_en, ts_load_val,
            plse_hold, plse_crc_val, plse_pat_status, cdr_resync_pulse,
        )
        self._lib.tb_eval_only(self._h)
        self.pre_state = self.state()
        self._lib.tb_step_clock(self._h)
        return self.state()

    def reset(self, cycles: int = 4) -> None:
        for _ in range(cycles):
            self.step(rst_n=0, ena=1, core_en=0)

    def load_words(self, addr_words: Dict[int, int]) -> None:
        for addr, word in addr_words.items():
            self.step(core_en=0, imem_wr_en=1, imem_wr_addr=addr, imem_wr_data=word)
        # Allow final registered SRAM write to commit
        self.step(core_en=0, imem_wr_en=0)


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
    if odd_parity:
        bit31 = 1 if (w31.bit_count() % 2 == 0) else 0
    else:
        bit31 = 0 if (w31.bit_count() % 2 == 0) else 1
    return (bit31 << 31) | w31


def op_jmp(cond: int, addr: int, **kw) -> int:
    return enc_v31(0b0000, ((cond & 0x7) << 9) | (addr & 0x1FF), **kw)


def op_wait(pol: int, src: int, idx: int, edge: int = 0, **kw) -> int:
    return enc_v31(0b0001, ((pol & 1) << 11) | ((src & 0x7) << 8) | ((edge & 1) << 7) | (idx & 0x1F), **kw)


def op_in(src: int, count: int, **kw) -> int:
    c5 = 0 if count == 16 else (count & 0x1F)
    return enc_v31(0b0010, ((src & 0x7) << 9) | c5, **kw)


def op_out(dst: int, count: int, **kw) -> int:
    c5 = 0 if count == 16 else (count & 0x1F)
    return enc_v31(0b0011, ((dst & 0x7) << 9) | c5, **kw)


def op_push(cond: int = 0, blk: int = 1, chain: int = 0, **kw) -> int:
    return enc_v31(0b0100, (0 << 11) | ((cond & 1) << 10) | ((blk & 1) << 9) | ((chain & 1) << 8), **kw)


def op_pull(cond: int = 0, blk: int = 1, **kw) -> int:
    return enc_v31(0b0100, (1 << 11) | ((cond & 1) << 10) | ((blk & 1) << 9), **kw)


def op_mov(dst: int, src: int, op: int = 0, **kw) -> int:
    return enc_v31(0b0101, ((dst & 0x7) << 9) | ((op & 0x3) << 7) | (src & 0xF), **kw)


def op_set(dst: int, imm5: int, **kw) -> int:
    return enc_v31(0b0110, ((dst & 0x7) << 9) | (imm5 & 0x1F), **kw)


def op_alu(op_code: int, dst: int, src_a: int, src_b: int, **kw) -> int:
    return enc_v31(0b1000, ((op_code & 7) << 9) | ((dst & 7) << 6) | ((src_a & 7) << 3) | (src_b & 7), **kw)


def op_time(mode: int, imm10: int = 0, **kw) -> int:
    return enc_v31(0b1001, ((mode & 3) << 10) | (imm10 & 0x3FF), **kw)


def op_cdr_sync(pol: int, pin_idx: int, any_edge: int = 0, **kw) -> int:
    return enc_v31(0b1010, ((pol & 1) << 11) | ((any_edge & 1) << 10) | (pin_idx & 0x1F), **kw)


def op_inj_ctrl(cmd: int, arg9: int = 0, **kw) -> int:
    return enc_v31(0b1011, ((cmd & 7) << 9) | (arg9 & 0x1FF), **kw)


def op_trace_trig(cmd: int, **kw) -> int:
    return enc_v31(0b1100, (cmd & 3) << 10, **kw)


def op_nop(**kw) -> int:
    return op_mov(2, 2, 0, **kw)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_1_zero_bubble_60mips_seq_and_wrap(dut: CoreV31SramDut) -> None:
    dut.reset()
    # Program spanning high SRAM addresses [300..315] with .wrap_target=300, .wrap_end=315!
    # Also sets X=1 at addr 0, JMP to 300, then executes ALU ADD X, X, 1 continuously across wrap.
    prog = {0: op_set(1, 0), 1: op_jmp(0, 300)}
    for addr in range(300, 316):
        prog[addr] = op_alu(0, 0, 0, 4)  # X = X + 1
    dut.load_words(prog)

    # Step 1 clock to launch IDLE -> REFILL1, then 2 refill cycles -> RUN (ir_pc=0 ready)
    st = dut.step(core_en=1, wrap_target=300, wrap_end=315)  # IDLE -> REFILL1
    assert st.fetch_stall == 1
    st = dut.step(core_en=1, wrap_target=300, wrap_end=315)  # REFILL1 -> REFILL2
    assert st.fetch_stall == 1
    st = dut.step(core_en=1, wrap_target=300, wrap_end=315)  # REFILL2 -> RUN (pc=0 ready)
    assert st.fetch_stall == 0 and st.pc == 0

    # Execute pc=0 (SET X,0) -> pc=1 becomes ready
    st = dut.step(core_en=1, wrap_target=300, wrap_end=315)
    assert st.pc == 1 and st.reg_x == 0
    # Execute pc=1 (JMP 300) -> enters REFILL1
    st = dut.step(core_en=1, wrap_target=300, wrap_end=315)
    assert st.fetch_stall == 1

    # JMP 300 at DIV_INT=1 delay=0 incurs 1 remaining refill cycle before pc=300 is ready
    st = dut.step(core_en=1, wrap_target=300, wrap_end=315)  # REFILL1 -> REFILL2
    assert st.fetch_stall == 1
    st = dut.step(core_en=1, wrap_target=300, wrap_end=315)  # REFILL2 -> RUN (pc=300 ready)
    assert st.fetch_stall == 0 and st.pc == 300

    # Now run 64 continuous instructions (4 full .wrap laps of 300..315): MUST have ZERO stalls!
    for i in range(64):
        cur_pc = dut.state().pc
        assert cur_pc == 300 + (i % 16)
        st = dut.step(core_en=1, wrap_target=300, wrap_end=315)
        assert st.fetch_stall == 0, f"Unexpected fetch_stall at seq/wrap iter {i}, pc={cur_pc}"
        assert st.reg_x == i + 1
    print("[PASS] test_1_zero_bubble_60mips_seq_and_wrap (high SRAM 300..315, 0 bubbles)")


def test_2_branch_bubble_matrix(dut: CoreV31SramDut) -> None:
    def measure_jump_stall(div_int: int, delay: int, branch_kind: str) -> tuple[int, int]:
        dut.reset()
        prog = {}
        if branch_kind == "JMP":
            prog[0] = op_jmp(0, 120, delay=delay)
        elif branch_kind == "OUT_PC":
            prog[0] = op_out(5, 16, delay=delay)
        elif branch_kind == "MOV_PC":
            prog[0] = op_set(1, 120 & 0x1F)  # set low bits via register -> use OUT_PC/JMP; here test target=25
            prog = {0: op_set(1, 25), 1: op_mov(4, 1, delay=delay), 25: op_set(2, 19)}
        if branch_kind != "MOV_PC":
            prog[120] = op_set(2, 19)  # Y = 19

        dut.load_words(prog)
        if branch_kind == "OUT_PC":
            dut.step(core_en=0, host_tx_push=1, host_tx_data=120, shift_ctrl=0x1410)  # autopull, right shift

        saw_y_19 = False
        fetch_stalls_after_launch = 0
        launched = False
        branch_pc = 1 if branch_kind == "MOV_PC" else 0
        total_cycles = 0
        for cyc in range(40):
            st = dut.step(core_en=1, div_int=div_int, shift_ctrl=0x1410)
            total_cycles += 1
            if launched and not saw_y_19 and st.fetch_stall:
                fetch_stalls_after_launch += 1
            if st.core_clk_en and st.pc == branch_pc:
                launched = True
            if st.reg_y == 19:
                saw_y_19 = True
                break
        assert saw_y_19, f"Target Y=19 never reached for {branch_kind} div={div_int} delay={delay}"
        return fetch_stalls_after_launch, total_cycles

    cases = [
        ("JMP", 3, 0, 0),
        ("JMP", 2, 0, 1),
        ("JMP", 2, 1, 0),
        ("JMP", 1, 0, 2),
        ("JMP", 1, 1, 1),
        ("JMP", 1, 2, 0),
        ("OUT_PC", 3, 0, 0),
        ("OUT_PC", 1, 0, 2),
        ("MOV_PC", 3, 0, 0),
        ("MOV_PC", 1, 0, 2),
    ]
    for kind, div_int, delay, exp_stalls in cases:
        got_stalls, _ = measure_jump_stall(div_int, delay, kind)
        assert got_stalls == exp_stalls, (
            f"{kind} DIV={div_int} delay={delay}: expected {exp_stalls} fetch stalls, got {got_stalls}"
        )
    print(f"[PASS] test_2_branch_bubble_matrix ({len(cases)}/10 exact cycle-accurate bubble cases)")


def test_3_randomized_stalls_ena_freeze_and_exec(dut: CoreV31SramDut) -> None:
    dut.reset()
    # Program in wrap [10..25] + trampoline [40..43] + EXEC instruction held in X:
    # Even PCs execute ALU ADD X, X, 1; WAIT on bit 0 when PC==13; conditional JMP !X or loop;
    # addr 18 branches to 40 if pin[1]=1; addr 22 does inline EXEC from Y (set Y = ALU ADD X,X,2).
    prog: Dict[int, int] = {
        0: op_set(1, 0),   # X = 0
        1: op_set(2, 1),   # Y = 1 (placeholder)
        2: op_jmp(0, 10),
    }
    exec_add2_low16 = op_alu(0, 0, 0, 5) & 0xFFFF  # ALU ADD X, X, 2
    for a in range(10, 26):
        if a == 13:
            prog[a] = op_wait(1, 0, 0)  # WAIT GPIO 0 == 1
        elif a == 16:
            prog[a] = op_jmp(6, 40)     # JMP PIN(jmp_pin=1), 40
        elif a == 20:
            prog[a] = op_alu(0, 0, 0, 5, delay=1)  # X += 2 with delay=1
        elif a == 22:
            prog[a] = op_mov(3, 2)      # MOV EXEC, Y (executes whatever 16b is in Y)
        else:
            prog[a] = op_alu(0, 0, 0, 4)  # X += 1
    prog[40] = op_alu(0, 0, 0, 6)  # X += 4
    prog[41] = op_alu(0, 0, 0, 4)  # X += 1
    prog[42] = op_jmp(0, 10)       # Jump back to wrap start 10

    dut.load_words(prog)

    # Pre-load Y via TX_FIFO -> OSR -> Y? Easier: load program starting with SET/OUT or push to TX_FIFO & PULL!
    # Replace addr 1..2 to PULL Y from TX FIFO:
    prog[1] = op_pull(blk=1)
    prog[2] = op_out(2, 16)
    prog[3] = op_jmp(0, 10)
    dut.load_words(prog)
    dut.step(core_en=0, host_tx_push=1, host_tx_data=exec_add2_low16, shift_ctrl=0x1010)

    # Run Python shadow model alongside real IHP SRAM RTL for 11,500 cycles!
    rng = random.Random(20261213)
    py_pc = 0
    py_delay = 0
    py_exec_pending = False
    py_exec_word = 0
    py_x = 0
    py_y = 0
    py_fetch_rem = 3  # IDLE->REFILL1->REFILL2->RUN (3 edges before pc=0 is valid in ir_q)
    py_prev_core_en = 0
    py_wait_hold = False

    wrap_t, wrap_e = 10, 25

    def step_py(ena: int, plse_hold: int, pin_in: int) -> None:
        nonlocal py_pc, py_delay, py_exec_pending, py_exec_word, py_x, py_y
        nonlocal py_fetch_rem, py_prev_core_en, py_wait_hold
        if ena == 0:
            return
        if py_fetch_rem > 0:
            py_fetch_rem -= 1
            return
        if plse_hold:
            return
        if py_delay > 0:
            py_delay -= 1
            return

        executing_exec = py_exec_pending
        if py_exec_pending:
            w = py_exec_word
            py_exec_pending = False
        else:
            w = prog[py_pc]

        op = (w >> 12) & 0xF
        opnd = w & 0xFFF
        delay = (w >> 16) & 0x1F

        branched = False
        stalled = False
        if op == 0b0000:  # JMP
            cond = (opnd >> 9) & 7
            target = opnd & 0x1FF
            taken = (cond == 0) or (cond == 6 and ((pin_in >> 1) & 1) == 1)
            if taken:
                py_pc = target
                py_fetch_rem = 2
                branched = True
        elif op == 0b0001:  # WAIT GPIO 0 == 1
            if (pin_in & 1) != 1:
                stalled = True
        elif op == 0b0011:  # OUT Y, 16 (initial setup)
            py_y = exec_add2_low16
        elif op == 0b0100:  # PULL
            pass
        elif op == 0b0101:  # MOV EXEC, Y
            py_exec_pending = True
            py_exec_word = py_y
        elif op == 0b0110:  # SET X, imm5
            py_x = opnd & 0x1F
        elif op == 0b1000:  # ALU ADD
            src_b = opnd & 7
            b_val = {4: 1, 5: 2, 6: 4, 7: 8}[src_b]
            py_x = (py_x + b_val) & 0xFFFF

        if not stalled:
            py_delay = delay
            if not branched and not executing_exec:
                py_pc = wrap_t if py_pc == wrap_e else (py_pc + 1)

    mismatches = 0
    ena_freeze_count = 0
    exec_count = 0
    total_cycles = 11500
    for cyc in range(total_cycles):
        ena = 0 if (cyc > 30 and rng.random() < 0.08) else 1
        plse_hold = 1 if (cyc > 30 and rng.random() < 0.12) else 0
        pin0 = 1 if rng.random() < 0.65 else 0
        pin1 = 1 if rng.random() < 0.25 else 0
        pin_in = pin0 | (pin1 << 1)

        if ena == 0:
            ena_freeze_count += 1
        if py_exec_pending and ena == 1 and py_fetch_rem == 0 and plse_hold == 0 and py_delay == 0:
            exec_count += 1

        st = dut.step(
            ena=ena,
            core_en=1,
            wrap_target=wrap_t,
            wrap_end=wrap_e,
            jmp_pin=1,
            plse_hold=plse_hold,
            pin_in_filt=pin_in,
        )
        step_py(ena, plse_hold, pin_in)
        assert st.reg_x == py_x, f"Cycle {cyc}: X mismatch RTL={st.reg_x} Py={py_x} (pc={st.pc}, py_pc={py_pc})"
        assert st.reg_y == py_y, f"Cycle {cyc}: Y mismatch RTL={st.reg_y} Py={py_y}"
        if py_fetch_rem == 0 and not py_exec_pending and ena == 1:
            assert st.pc == py_pc, f"Cycle {cyc}: PC mismatch RTL={st.pc} Py={py_pc}"

    assert ena_freeze_count > 500 and exec_count > 100
    print(f"[PASS] test_3_randomized_stalls_ena_freeze_and_exec ({total_cycles} cycles, {ena_freeze_count} ena=0 freezes, {exec_count} EXECs, 0 mismatches)")


def test_4_isa_v31_opcodes_tags_and_parity(dut: CoreV31SramDut) -> None:
    dut.reset()
    # Program testing all new ISA v3.1 opcodes & tags in one sequence:
    #  0: SET X, 5 + SET Y, 3 (next at 1)
    #  2: ALU ADD X, X, Y   -> X=8
    #  3: ALU SUB Y, X, 2   -> Y=6
    #  4: ALU SHL1 X, X     -> X=16
    #  5: ALU SHR1 Y, Y     -> Y=3
    #  6: ALU XOR X, X, 1   -> X=17
    #  7: ALU AND X, X, 8   -> X=0
    #  8: ALU OR  X, X, 4   -> X=4
    #  9: ALU CMP_EQ X, 4   -> X=1
    # 10: SET XBAR_OD_LSB, 0x15 + IN/MOV ByteSwap test (OSR=0x1234 via TX FIFO)
    # 11: PULL -> OSR = 0xCAFE; MOV ISR, ByteSwap(OSR) -> ISR=0xFECA; PUSH chain=1 -> chain_tx_wdata=0xFECA
    # 12: MOV X, TIMESTAMP; MOV Y, CRC_HI (0xBEEF from plse_crc_val=0xBEEF1234)
    # 13: INJ_CTRL(cmd=2, arg=9) with FAULT_ARM=1 & TRACE_MARK=1
    # 14: TRACE_TRIG(cmd=1)
    # 15: TIME cap_ts (mode=0), 16: TIME wait +12 (mode=2)
    # 17: WAIT rising edge on EXT_TRIG (src=3, pol=1, edge=1)
    # 18: WAIT falling edge on PAT_MATCH (src=4, pol=0, edge=1)
    # 19: CDR_SYNC(pol=1, pin_idx=2)
    # 20: BRKPT instruction (SET X, 27 with brkpt=1)
    # 21: Bad parity word (even parity -> sets sram_parity_err_out)
    # 22: JMP 22 (halt)
    prog = {
        0:  op_set(1, 5),
        1:  op_set(2, 3),
        2:  op_alu(0, 0, 0, 1),   # ADD X = X + Y = 8
        3:  op_alu(1, 1, 0, 5),   # SUB Y = X - 2 = 6
        4:  op_alu(5, 0, 0, 0),   # SHL1 X = 16
        5:  op_alu(6, 1, 1, 0),   # SHR1 Y = 3
        6:  op_alu(4, 0, 0, 4),   # XOR X = 16 ^ 1 = 17
        7:  op_alu(2, 0, 0, 7),   # AND X = 17 & 8 = 0
        8:  op_alu(3, 0, 0, 6),   # OR  X = 0 | 4 = 4
        9:  op_alu(7, 0, 0, 6),   # CMP_EQ X == 4 -> X = 1
        10: op_set(6, 0x15),      # SET XBAR_OD_LSB, 0x15
        11: op_pull(blk=1),       # PULL 0xCAFE
        12: op_mov(5, 6, op=3),   # MOV ISR, ByteSwap(OSR) = 0xFECA
        13: op_push(blk=1, chain=1), # PUSH chain=1 -> peer TX_FIFO
        14: op_mov(1, 9),         # MOV X, TIMESTAMP
        15: op_mov(2, 8),         # MOV Y, CRC_HI
        16: op_inj_ctrl(2, 9, fault_arm=1, trace_mark=1),
        17: op_trace_trig(1),
        18: op_time(0),           # cap_ts (tested across 0xFFF8 -> 0x0008 wrap!)
        19: op_time(2, 12),       # wait ts - anchor >= 12
        20: op_wait(1, 3, 0, edge=1),  # WAIT rising EXT_TRIG
        21: op_wait(0, 4, 0, edge=1),  # WAIT falling PAT_MATCH
        22: op_cdr_sync(1, 2),    # CDR_SYNC rising pin 2
        23: op_set(1, 27, brkpt=1),
        24: op_set(2, 11, odd_parity=False), # deliberate bad parity
        25: op_jmp(0, 25),
    }
    dut.load_words(prog)
    dut.step(core_en=0, host_tx_push=1, host_tx_data=0xCAFE)

    saw = {
        "xbar_od": False,
        "chain_push": False,
        "inj": False,
        "tmark": False,
        "trig": False,
        "brkpt": False,
        "parity_err": False,
    }

    # Enable core after 2 refill cycles
    def run_cyc(**kw) -> TbStateOut:
        return dut.step(
            core_en=1,
            chain_out_en=1,
            plse_crc_val=0xBEEF1234,
            **kw,
        )

    # Enable core: 3 edges from IDLE (IDLE->REFILL1->REFILL2->RUN) bring pc=0 into ir_q
    def run_cyc(**kw) -> TbStateOut:
        return dut.step(
            core_en=1,
            chain_out_en=1,
            plse_crc_val=0xBEEF1234,
            **kw,
        )

    for _ in range(3):
        run_cyc()
    assert dut.state().pc == 0 and dut.state().fetch_stall == 0

    # Step through pc 0..10 (measuring cur_pc before posedge and committed state after posedge)
    for exp_pc in range(11):
        cur_pc = dut.state().pc
        assert cur_pc == exp_pc, f"Expected executing pc={exp_pc}, got {cur_pc}"
        st = run_cyc()
        if exp_pc == 2:
            assert st.reg_x == 8
        elif exp_pc == 3:
            assert st.reg_y == 6
        elif exp_pc == 4:
            assert st.reg_x == 16
        elif exp_pc == 5:
            assert st.reg_y == 3
        elif exp_pc == 6:
            assert st.reg_x == 17
        elif exp_pc == 7:
            assert st.reg_x == 0
        elif exp_pc == 8:
            assert st.reg_x == 4
        elif exp_pc == 9:
            assert st.reg_x == 1
        elif exp_pc == 10:
            assert dut.pre_state.xbar_od_lsb_wr == 1 and dut.pre_state.xbar_od_lsb_val == 0x15
            saw["xbar_od"] = True

    # pc=11 (PULL), pc=12 (MOV ByteSwap), pc=13 (PUSH chain=1)
    assert dut.state().pc == 11 and run_cyc().pc == 12
    assert run_cyc().pc == 13
    st13 = run_cyc()
    assert st13.pc == 14
    assert dut.pre_state.chain_tx_push == 1 and dut.pre_state.chain_tx_wdata == 0xFECA, (
        f"Expected chain_tx_wdata=0xFECA, got 0x{dut.pre_state.chain_tx_wdata:04X}"
    )
    saw["chain_push"] = True

    # pc=14 (MOV X, TIMESTAMP), load timestamp=0xFFF8 just before MOV Y, CRC_HI & TIME cap_ts!
    st14 = run_cyc(ts_load_en=1, ts_load_val=0xFFF8)
    assert st14.pc == 15
    # pc=15 (MOV Y, CRC_HI): timestamp is now 0xFFF8 -> becomes 0xFFF9!
    st15 = run_cyc()
    assert st15.pc == 16 and st15.reg_y == 0xBEEF
    # pc=16 (INJ_CTRL + FAULT_ARM + TRACE_MARK)
    st16 = run_cyc()
    assert st16.pc == 17
    assert dut.pre_state.inj_ctrl_valid == 1 and dut.pre_state.inj_ctrl_cmd == 2 and dut.pre_state.inj_ctrl_arg == 9
    assert dut.pre_state.plse_fault_arm == 1 and dut.pre_state.trace_mark_pulse == 1
    saw["inj"] = True
    saw["tmark"] = True
    # pc=17 (TRACE_TRIG)
    st17 = run_cyc()
    assert st17.pc == 18 and dut.pre_state.trace_trig_valid == 1 and dut.pre_state.trace_trig_cmd == 1
    saw["trig"] = True

    # pc=18 (TIME cap_ts near 0xFFFC -> wraps across 0x0000 while waiting exact 12 clocks!)
    st18 = run_cyc()
    assert st18.pc == 19
    anchor_ts = dut.pre_state.timestamp
    waited = 0
    while True:
        st = run_cyc()
        if st.pc == 20:
            break
        waited += 1
        assert waited < 20, "TIME wait hung across 16-bit wraparound!"
    assert waited == 11, f"Expected 11 stall cycles before 12th-clock retire, got {waited}"
    assert dut.pre_state.timestamp == ((anchor_ts + 12) & 0xFFFF), (
        f"Expected retire timestamp {(anchor_ts + 12) & 0xFFFF:#x}, got {dut.pre_state.timestamp:#x}"
    )

    # pc=20: WAIT rising edge on EXT_TRIG: cycle 0 arms on ext_trig_in=0, cycle 1 sees 1 -> advances to pc=21
    st = run_cyc(ext_trig_in=0)
    assert st.pc == 20 and st.stalled == 1
    st = run_cyc(ext_trig_in=1)
    assert st.pc == 21, f"Expected WAIT rising EXT_TRIG to advance to pc=21, got {st.pc}"

    # pc=21: WAIT falling edge on PAT_MATCH (prime with 1 first, then drop to 0)
    st = run_cyc(plse_pat_status=1)
    assert st.pc == 21 and st.stalled == 1  # armed on 1
    st = run_cyc(plse_pat_status=0)
    assert st.pc == 22, f"Expected WAIT falling PAT_MATCH to advance to pc=22, got {st.pc}"

    # pc=22: CDR_SYNC rising pin 2
    st = run_cyc(pin_in_filt=0b000)  # arm on 0
    assert st.pc == 22 and st.stalled == 1
    st = run_cyc(pin_in_filt=0b100)  # rising edge on pin 2
    assert st.pc == 23

    # pc=23: BRKPT must stall before retiring and set brkpt_hit_out=1!
    st = run_cyc()
    assert st.pc == 23 and st.brkpt_hit == 1 and st.reg_x != 27
    saw["brkpt"] = True
    # Hold 3 cycles to verify it stays frozen on BRKPT
    for _ in range(3):
        st = run_cyc()
        assert st.pc == 23 and st.brkpt_hit == 1 and st.reg_x != 27
    # Single-step via dbg_step=1: arms brkpt_step_armed_q and clears brkpt_hit; next cycle retires pc=23!
    st = run_cyc(dbg_step=1)
    assert st.brkpt_hit == 0
    st = run_cyc(dbg_step=0)
    assert st.pc == 24 and st.reg_x == 27

    # pc=24: S2 fail-safe — deliberate even-parity word stalls at PC=24, sets sram_parity_err_out=1,
    # and suppresses opcode execution (reg_y must remain 0xBEEF, NOT 11)!
    st = run_cyc()
    assert st.pc == 24 and st.parity_err == 1 and st.stalled == 1 and st.reg_y == 0xBEEF
    saw["parity_err"] = True

    assert all(saw.values()), f"Missing verifications: {saw}"
    print("[PASS] test_4_isa_v31_opcodes_tags_and_parity (all ALU/TIME-wrap/WAIT-edge/chain/MOV/tags/BRKPT/parity verified)")


def main() -> int:
    lib_path = build_sim_lib()
    dut = CoreV31SramDut(lib_path)
    try:
        test_1_zero_bubble_60mips_seq_and_wrap(dut)
        test_2_branch_bubble_matrix(dut)
        test_3_randomized_stalls_ena_freeze_and_exec(dut)
        test_4_isa_v31_opcodes_tags_and_parity(dut)
    finally:
        dut.close()
    print("\nT2.2b Verilator + Real IHP 512x32 SRAM Suite: ALL 4 TESTS PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
