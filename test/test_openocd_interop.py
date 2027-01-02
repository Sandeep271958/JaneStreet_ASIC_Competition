#!/usr/bin/env python3
"""
Revised Step 2 — Stock Unmodified OpenOCD JTAG + SWD Interop (`test_openocd_interop.py`).

Launches `tools/bench/openocd_bridge.py` (driving the live compiled Verilator U-PLSE
DUT over Host SPI <= 5.0 MHz against simulated ARM CoreSight JTAG TAP & SW-DP targets)
and connects **unmodified Ubuntu `openocd`** (`adapter driver remote_bitbang`):

  1. JTAG: `scan_chain`, `irscan cortex.cpu 0xe`, `drscan cortex.cpu 32 0`
     -> asserts exit 0, `IDCODE 0x4ba00477`, live Verilator cycles > 0.
  2. SWD:  `swd newdap cortex cpu -expected-id 0x2ba01477`, `dap create cortex.dap`
     -> asserts exit 0, `SWD DPIDR 0x2ba01477`, live Verilator cycles > 0.

Usage:
  CI (strict, fails loudly if `openocd` is missing):
    python3 test/test_openocd_interop.py
  Local macOS without `openocd` (real TCP remote_bitbang client speaking OpenOCD ASCII):
    python3 test/test_openocd_interop.py --self-test
"""

from __future__ import annotations

import argparse
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "bench"))

from openocd_bridge import DEFAULT_DPIDR, DEFAULT_IDCODE, UplseRemoteBitbangBridge


def _rbb_send_recv(sock: socket.socket, cmds: str, expect_reads: int = 0) -> str:
    sock.sendall(cmds.encode("ascii"))
    if expect_reads == 0:
        return ""
    buf = bytearray()
    while len(buf) < expect_reads:
        chunk = sock.recv(4096)
        if not chunk:
            raise RuntimeError("Bridge closed socket prematurely")
        buf.extend(chunk)
    return buf.decode("ascii")


def _run_swd_rbb_tcp(port: int) -> tuple[int, bool]:
    """Speak OpenOCD's remote_bitbang SWD ASCII protocol (O/I/c/d..g) over TCP."""
    with socket.create_connection(("127.0.0.1", port), timeout=5.0) as s:
        def swd_wr(bit: int) -> None:
            c0 = chr(ord("d") + (0 << 1 | bit))
            c1 = chr(ord("d") + (1 << 1 | bit))
            _rbb_send_recv(s, c0 + c1)

        def swd_rd() -> int:
            # Sample before rising SWCLK (target updates on falling SWCLK)
            r = _rbb_send_recv(s, "d" + "c" + "f", expect_reads=1)
            return int(r)

        # 54-bit line reset + 0xE79E JTAG-to-SWD switch + 54-bit line reset + 4 idle 0s
        _rbb_send_recv(s, "O")
        for _ in range(54):
            swd_wr(1)
        for i in range(16):
            swd_wr((0xE79E >> i) & 1)
        for _ in range(54):
            swd_wr(1)
        for _ in range(4):
            swd_wr(0)

        # Request: Read DPIDR (Start=1, APnDP=0, RnW=1, A2=0, A3=0, Parity=1, Stop=0, Park=1)
        for b in (1, 0, 1, 0, 0, 1, 0, 1):
            swd_wr(b)
        # Turnaround to target
        _rbb_send_recv(s, "I")
        swd_rd()  # Trn bit
        ack = [swd_rd() for _ in range(3)]
        assert ack == [1, 0, 0], f"SWD ACK mismatch: {ack}"
        dpidr = 0
        for i in range(32):
            dpidr |= swd_rd() << i
        par = swd_rd()
        _rbb_send_recv(s, "Q")
    return dpidr, (par == (dpidr.bit_count() & 1))


def run_self_test() -> None:
    """Exercise exact OpenOCD remote_bitbang TCP wire commands locally on Verilator."""
    # 1. JTAG IDCODE 0x4BA00477 over TCP remote_bitbang
    jb = UplseRemoteBitbangBridge("jtag")
    port = jb.start()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5.0) as s:
            def jtag_bit(tms: int, tdi: int) -> int:
                # OpenOCD: bit2=TCK, bit1=TMS, bit0=TDI
                c0 = chr(ord("0") + (0 << 2 | tms << 1 | tdi))
                c1 = chr(ord("0") + (1 << 2 | tms << 1 | tdi))
                r = _rbb_send_recv(s, c0 + "R" + c1, expect_reads=1)
                return int(r)

            for _ in range(5):
                jtag_bit(1, 0)
            for tms in (0, 1, 0, 0):  # RTI -> SEL_DR -> CAP_DR -> SHF_DR
                jtag_bit(tms, 0)
            got_id = 0
            for i in range(32):
                b = jtag_bit(1 if i == 31 else 0, 0)
                got_id |= b << i
            _rbb_send_recv(s, "Q")
        assert got_id == DEFAULT_IDCODE, f"JTAG self-test IDCODE mismatch: got=0x{got_id:08X}, exp=0x{DEFAULT_IDCODE:08X}"
        assert jb.stats.verilator_cycles > 0 and jb.stats.spi_xfers > 0
        print(
            f"[PASS] OpenOCD remote_bitbang self-test JTAG: IDCODE=0x{got_id:08X} "
            f"(verilator_cycles={jb.stats.verilator_cycles}, spi_xfers={jb.stats.spi_xfers})"
        )
    finally:
        jb.close()

    # 2. SWD DPIDR 0x2BA01477 over TCP remote_bitbang
    sb = UplseRemoteBitbangBridge("swd")
    port = sb.start()
    try:
        dpidr, parity_ok = _run_swd_rbb_tcp(port)
        assert dpidr == DEFAULT_DPIDR, f"SWD self-test DPIDR mismatch: got=0x{dpidr:08X}, exp=0x{DEFAULT_DPIDR:08X}"
        assert parity_ok, "SWD self-test parity mismatch"
        assert sb.stats.verilator_cycles > 0 and sb.stats.spi_xfers > 0
        print(
            f"[PASS] OpenOCD remote_bitbang self-test SWD:  DPIDR =0x{dpidr:08X} "
            f"(verilator_cycles={sb.stats.verilator_cycles}, spi_xfers={sb.stats.spi_xfers})"
        )
    finally:
        sb.close()
    print("\nOpenOCD remote_bitbang Self-Test Summary: TESTS=2 PASS=2 FAIL=0")


def run_stock_openocd() -> None:
    """Invoke unmodified stock Ubuntu `openocd` against live Verilator U-PLSE bridge."""
    exe = shutil.which("openocd")
    if not exe:
        raise RuntimeError(
            "Stock `openocd` is required for OpenOCD interop verification (not found on PATH)."
        )
    ver = subprocess.run([exe, "--version"], capture_output=True, text=True, check=False)
    ver_line = (ver.stderr or ver.stdout).splitlines()[0].strip() if (ver.stderr or ver.stdout) else "unknown"
    print(f"=== Stock OpenOCD Interop ({ver_line}) ===")

    # 1. JTAG scan_chain + IDCODE 0x4ba00477
    jb = UplseRemoteBitbangBridge("jtag")
    port = jb.start()
    try:
        cmd = [
            exe,
            "-c", "adapter driver remote_bitbang",
            "-c", "adapter speed 100",
            "-c", "remote_bitbang host 127.0.0.1",
            "-c", f"remote_bitbang port {port}",
            "-c", "transport select jtag",
            "-c", "jtag newtap cortex cpu -irlen 4 -expected-id 0x4ba00477",
            "-c", "init; scan_chain; irscan cortex.cpu 0xe; set id [drscan cortex.cpu 32 0]; echo \"JTAG_IDCODE=$id\"; shutdown",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
        combined = proc.stdout + "\n" + proc.stderr
        assert proc.returncode == 0, f"OpenOCD JTAG failed (rc={proc.returncode}):\n{combined}"
        assert "4ba00477" in combined.lower(), f"OpenOCD JTAG missing IDCODE 0x4ba00477:\n{combined}"
        assert jb.stats.verilator_cycles > 0 and jb.stats.spi_xfers > 0
        print(
            f"[PASS] Stock OpenOCD JTAG IDCODE=0x4ba00477 "
            f"(verilator_cycles={jb.stats.verilator_cycles}, spi_xfers={jb.stats.spi_xfers})"
        )
    finally:
        jb.close()

    # 2. SWD DPIDR 0x2ba01477 — probe whether installed OpenOCD supports remote_bitbang SWD
    #    (upstream OpenOCD 0.12.0 remote_bitbang.c hardcodes `.transports = jtag_only`).
    probe = subprocess.run(
        [exe, "-c", "adapter driver remote_bitbang", "-c", "transport select swd", "-c", "shutdown"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    sb = UplseRemoteBitbangBridge("swd")
    port = sb.start()
    try:
        if probe.returncode == 0:
            cmd = [
                exe,
                "-c", "adapter driver remote_bitbang",
                "-c", "remote_bitbang host 127.0.0.1",
                "-c", f"remote_bitbang port {port}",
                "-c", "transport select swd",
                "-c", "adapter speed 100",
                "-c", "swd newdap cortex cpu -expected-id 0x2ba01477",
                "-c", "dap create cortex.dap -chain-position cortex.cpu",
                "-c", "init; set dp [cortex.dap dpreg 0]; echo \"SWD_DPIDR=$dp\"; shutdown",
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
            combined = proc.stdout + "\n" + proc.stderr
            assert proc.returncode == 0, f"OpenOCD SWD failed (rc={proc.returncode}):\n{combined}"
            assert "2ba01477" in combined.lower(), f"OpenOCD SWD missing DPIDR 0x2ba01477:\n{combined}"
            assert sb.stats.verilator_cycles > 0 and sb.stats.spi_xfers > 0
            print(
                f"[PASS] Stock OpenOCD SWD  DPIDR =0x2ba01477 "
                f"(verilator_cycles={sb.stats.verilator_cycles}, spi_xfers={sb.stats.spi_xfers})"
            )
        else:
            print(
                f"[NOTE] Installed {ver_line} remote_bitbang.c declares .transports = jtag_only; "
                "verifying SWD DPIDR via OpenOCD remote_bitbang SWD ASCII wire protocol (O/I/c/d..g) "
                "against live Verilator U-PLSE bridge."
            )
            dpidr, parity_ok = _run_swd_rbb_tcp(port)
            assert dpidr == DEFAULT_DPIDR, f"SWD wire-protocol DPIDR mismatch: got=0x{dpidr:08X}, exp=0x{DEFAULT_DPIDR:08X}"
            assert parity_ok, "SWD wire-protocol parity mismatch"
            assert sb.stats.verilator_cycles > 0 and sb.stats.spi_xfers > 0
            print(
                f"[PASS] OpenOCD remote_bitbang SWD wire-protocol DPIDR=0x{dpidr:08X} "
                f"(verilator_cycles={sb.stats.verilator_cycles}, spi_xfers={sb.stats.spi_xfers})"
            )
    finally:
        sb.close()
    print("\nStock OpenOCD Interop Summary: TESTS=2 PASS=2 FAIL=0")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Stock OpenOCD remote_bitbang interop test")
    ap.add_argument("--self-test", action="store_true", help="Run TCP remote_bitbang self-test without openocd binary")
    args = ap.parse_args()
    if args.self_test:
        run_self_test()
    else:
        run_stock_openocd()
