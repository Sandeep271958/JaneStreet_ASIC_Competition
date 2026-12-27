#!/usr/bin/env python3
"""
U-PLSE v3.6 Phase 1A Verification Suite (`test_v36_silicon_batch.py`).

Tests differentially against `sim_golden.ProtocolEmulatorGolden`:
  1. `test_v36_crc_residue_universal`: Host-aligned 1-32b CRC + `CRC_RESIDUE` (`0x1C`/`0x34` write side)
     + `rd_residue_sel` + TX `crc_xorout_inv` + sticky RX frame-end `crc_mismatch_q` (mid-frame == 0,
     `SYS_STATUS[15]`, plus BUG-41 same-cycle `SET PLSE, 0b00001` reset winning-verdict cases) across
     CAN-15 (0x0), CAN-FD CRC-17/21 (0x0), USB-LS Token CRC-5 (0x6), USB-LS Data CRC-16 (0xB001),
     HDLC CRC-16 (0xF0B8), and 10BASE-T Ethernet CRC-32 (0xDEBB20E3).
  2. `test_v36_sram_parity_failsafe`: S2 bad-parity word w/ `SIDE 0b111` + `SET PINS`/`SET PINDIRS`
     halts BEFORE side-set and opcode execution, suppresses pin/OE writes, latches `sram_parity_err`,
     asserts `SYS_STATUS[15]` & `STATUS_IRQ`, resists `dbg_step`, and clears cleanly on `sw_rst`.
  3. `test_v36_wrap_write_interlock`: F4 runtime `WRAP_TARGET`/`WRAP_END` writes are ignored while
     `core*_en == 1` and accepted when `core*_en == 0` on both cores.
  4. `test_v36_drive_fight_and_hiz_reflex`: (d') open-drain shared-bus immunity (`XBAR_OD_MASK`),
     push-pull dual-core `uio[0]` OE contention -> `c0_err_byte[7]` -> `PHY_ERR_TRAP` -> `hiz_on_hit`
     releasing `uio_oe = 0` + W1C recovery, and internal Core 0/1 `uo_out[2]` mask overlap.
  5. `test_v36_registered_reflex_hooks_and_assert_bus`: S3 `assert_bus == trace_bus` (`PROTO_IN[1:0]`
     observed, `HOST_MISO`/`STATUS_IRQ` absent), `halt_cores_on_hit` clearing `SYS_CTRL[1:0]` with clean
     resume, `arm_fault_on_hit` arming TX fault at `DIV_INT=6`, and `chain_r0_to_r1` gating Rule 1.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))

import pasm
from sim_golden import (
    ProtocolEmulatorGolden,
    RegAddr,
    compute_crc_reference,
    host_align_crc,
    pack_crc_ctrl,
    pack_plse_cfg,
    pack_wrap_end,
    pack_wrap_target,
)
from test_core import (
    DutAdapter,
    HAS_COCOTB,
    _reset_both,
    _spi_load_program,
    _spi_read_reg,
    _spi_write_reg,
    _step_both,
)

if HAS_COCOTB:
    import cocotb
    from test_core import start_cocotb_dut


def _sel_cfg(rtype: int, pin_a: int = 0, pin_b: int = 0, opt: int = 0, mask: int = 0, val: int = 0) -> int:
    return (
        ((val & 0xFF) << 24)
        | ((mask & 0xFF) << 16)
        | ((opt & 0xF) << 12)
        | ((pin_b & 0xF) << 8)
        | ((pin_a & 0xF) << 4)
        | (rtype & 0x7)
    )


async def _step_n(adapter: DutAdapter, golden: ProtocolEmulatorGolden, cyc: int, n: int, ui_in: int = 0x01, uio_in: int = 0x00) -> int:
    for _ in range(n):
        await _step_both(adapter, golden, cyc, ui_in=ui_in, uio_in=uio_in)
        cyc += 1
    return cyc


def _make_rx_stream_prog(n_msg_bits: int, n_fcs_bits: int, end_ctrl: str = "0b00000") -> pasm.AssembledProgram:
    lines = [".origin 0", "    WAIT  1 EXT_TRIG", "    SET   PLSE, 0b00011"]
    for _ in range(n_msg_bits + n_fcs_bits):
        lines.append("    IN    PINS, 1")
    lines.extend([f"    SET   PLSE, {end_ctrl}", "done:", "    JMP   done"])
    return pasm.assemble("\n".join(lines))


async def _run_rx_crc_frame(
    adapter: DutAdapter,
    golden: ProtocolEmulatorGolden,
    cyc: int,
    *,
    width: int,
    poly: int,
    init: int,
    reflect: bool,
    xor_out: int,
    residue: int,
    msg: bytes,
    corrupt_bit: bool = False,
    end_ctrl: str = "0b00000",
) -> tuple[int, int, int]:
    """Stream msg+FCS into Core 0 RX CRC engine; return (end_dbg0, end_sys_st, cyc)."""
    if reflect:
        msg_bits = [(b >> i) & 1 for b in msg for i in range(8)]
    else:
        msg_bits = [(b >> (7 - i)) & 1 for b in msg for i in range(8)]
    fcs = compute_crc_reference(msg_bits, poly, init, width, reflect=reflect, xor_out=xor_out)
    if reflect:
        fcs_bits = [(fcs >> i) & 1 for i in range(width)]
    else:
        fcs_bits = [(fcs >> (width - 1 - i)) & 1 for i in range(width)]
    if corrupt_bit:
        msg_bits[0] ^= 1

    poly_a, init_a, res_a = host_align_crc(poly, init, width, reflect=reflect, residue=residue)
    prog = _make_rx_stream_prog(len(msg_bits), len(fcs_bits), end_ctrl=end_ctrl)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
    cyc = await _spi_load_program(adapter, golden, prog.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 4, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.C0_PLSE_BIT_CLKS, 4, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 0, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(prog.addr_map) - 1), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, ((1 if reflect else 0) << 13) | 16, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(tx_fsm_en=False, rx_fsm_en=False), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_POLY, poly_a, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_INIT, init_a, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_CRC_VAL, res_a, 4, cyc)
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=reflect, reset=True, direction=1), 1, cyc
    )
    # Read back residue via rd_residue_sel=1
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=reflect, direction=1, rd_residue_sel=True), 1, cyc
    )
    res_rb, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_CRC_VAL, 4, cyc)
    assert res_rb == res_a, f"CRC_RESIDUE readback mismatch: got 0x{res_rb:08X}, exp 0x{res_a:08X}"
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=reflect, direction=1, rd_residue_sel=False), 1, cyc
    )

    all_bits = msg_bits + fcs_bits
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)
    cyc = await _step_n(adapter, golden, cyc, 8, ui_in=0x01, uio_in=all_bits[0])
    while not (golden.cores[0].pc == 0 and golden.cores[0].div_cnt == 0 and golden.cores[0].stalled):
        await _step_both(adapter, golden, cyc, ui_in=0x01, uio_in=all_bits[0])
        cyc += 1
    await _step_both(adapter, golden, cyc, ui_in=0x09, uio_in=all_bits[0])
    cyc += 1
    while not (golden.cores[0].pc == 1 and golden.cores[0].div_cnt == 0):
        await _step_both(adapter, golden, cyc, ui_in=0x09, uio_in=all_bits[0])
        cyc += 1
    cyc = await _step_n(adapter, golden, cyc, 4, ui_in=0x01, uio_in=all_bits[0])

    # Mid-frame check: crc_mismatch MUST stay 0 while crc_en == 1
    for idx, b in enumerate(all_bits):
        for k in range(4):
            nxt_b = all_bits[idx + 1] if (k >= 2 and idx + 1 < len(all_bits)) else b
            await _step_both(adapter, golden, cyc, ui_in=0x01, uio_in=nxt_b)
            cyc += 1
        if idx == len(msg_bits) // 2:
            assert not golden.cores[0].plse.crc_mismatch, "Mid-frame crc_mismatch asserted before frame-end!"

    cyc = await _step_n(adapter, golden, cyc, 10, ui_in=0x01, uio_in=0x00)
    dbg0, cyc = await _spi_read_reg(adapter, golden, RegAddr.C0_DBG_STATUS, 2, cyc)
    sys_st, cyc = await _spi_read_reg(adapter, golden, RegAddr.SYS_STATUS, 2, cyc)
    return dbg0, sys_st, cyc


async def run_test_v36_crc_residue_universal(adapter: DutAdapter) -> None:
    """Universal 1-32b host-aligned CRC + TX crc_xorout_inv + RX CRC_RESIDUE pass/fail."""
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # 1. Verify TX crc_xorout_inv (bit 3) automatically inverts CRC-16 readback & MOV CRC
    prog_tx = pasm.assemble(
        """
        .origin 0
            PULL BLOCK
            SET  PLSE, 0b00011
            SET  X, 15
        lp: OUT  PINS, 1
            JMP  X--, lp
            SET  PLSE, 0b00000
        done: JMP done
        """
    )
    p_usb16, i_usb16, _ = host_align_crc(0x8005, 0xFFFF, 16, reflect=True)
    cyc = await _spi_load_program(adapter, golden, prog_tx.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 2, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(prog_tx.addr_map) - 1), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 16, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_POLY, p_usb16, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_INIT, i_usb16, 4, cyc)
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=True, reset=True, direction=0, xorout_inv=True), 1, cyc
    )
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0xA55A, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)
    cyc = await _step_n(adapter, golden, cyc, 90)
    raw_bits = [(0xA55A >> i) & 1 for i in range(16)]
    exp_raw = compute_crc_reference(raw_bits, 0x8005, 0xFFFF, 16, reflect=True, xor_out=0)
    got_inv, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_CRC_VAL, 4, cyc)
    assert got_inv == ((~exp_raw) & 0xFFFF_FFFF), f"TX crc_xorout_inv mismatch: got 0x{got_inv:08X}, exp 0x{(~exp_raw) & 0xFFFFFFFF:08X}"

    # 1b. Verify single shared 32-bit CRC_RESIDUE (`0x1C` write <-> `0x34` read and vice versa)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_CRC_VAL, 0x1234_5678, 4, cyc)
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE1_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=False, direction=1, rd_residue_sel=True), 1, cyc
    )
    rb_c1, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_CRC_VAL, 4, cyc)
    assert rb_c1 == 0x1234_5678, f"Shared CRC_RESIDUE C0->C1 mismatch: got 0x{rb_c1:08X}"
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_CRC_VAL, 0xDEAD_C0DE, 4, cyc)
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=False, direction=1, rd_residue_sel=True), 1, cyc
    )
    rb_c0, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_CRC_VAL, 4, cyc)
    assert rb_c0 == 0xDEAD_C0DE, f"Shared CRC_RESIDUE C1->C0 mismatch: got 0x{rb_c0:08X}"
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=False, direction=0, rd_residue_sel=False), 1, cyc
    )
    cyc = await _spi_write_reg(
        adapter, golden, RegAddr.CORE1_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=False, direction=0, rd_residue_sel=False), 1, cyc
    )

    # 2. RX CRC_RESIDUE pass & 1-bit corrupt fail across standard protocols (incl. CAN-FD 17/21!)
    protocols = [
        ("CAN-15",      15, 0x0000_4599, 0x0000_0000, False, 0x0000_0000, 0x0000_0000, b"\x12\x34"),
        ("CAN-FD-17",   17, 0x0001_685B, 0x0001_0000, False, 0x0000_0000, 0x0000_0000, b"\x5A\x3C"),
        ("CAN-FD-21",   21, 0x0010_2899, 0x0010_0000, False, 0x0000_0000, 0x0000_0000, b"\xA1\xB2"),
        ("USB-CRC5",     5, 0x0000_0005, 0x0000_001F, True,  0x0000_001F, 0x0000_0006, b"\x81\x02"),
        ("USB-CRC16",   16, 0x0000_8005, 0x0000_FFFF, True,  0x0000_FFFF, 0x0000_B001, b"\xC3\x55"),
        ("HDLC-CRC16",  16, 0x0000_1021, 0x0000_FFFF, True,  0x0000_FFFF, 0x0000_F0B8, b"\x7E\x01"),
        ("ETH-CRC32",   32, 0x04C1_1DB7, 0xFFFF_FFFF, True,  0xFFFF_FFFF, 0xDEBB_20E3, b"\x11\x22"),
    ]
    for name, w, poly, init, refl, xout, res, msg in protocols:
        dbg_ok, sys_ok, cyc = await _run_rx_crc_frame(
            adapter, golden, cyc, width=w, poly=poly, init=init, reflect=refl, xor_out=xout, residue=res, msg=msg, corrupt_bit=False
        )
        assert ((dbg_ok >> 15) & 1) == 0 and ((sys_ok >> 15) & 1) == 0, (
            f"{name} valid RX frame failed CRC_RESIDUE check: dbg=0x{dbg_ok:04X} sys=0x{sys_ok:04X}"
        )
        # Only verify corrupt_bit on a subset to keep simulation fast
        if name in ("CAN-15", "USB-CRC16", "ETH-CRC32"):
            dbg_bad, sys_bad, cyc = await _run_rx_crc_frame(
                adapter, golden, cyc, width=w, poly=poly, init=init, reflect=refl, xor_out=xout, residue=res, msg=msg, corrupt_bit=True
            )
            assert ((dbg_bad >> 15) & 1) == 1 and ((sys_bad >> 15) & 1) == 1, (
                f"{name} corrupt RX frame did not latch crc_mismatch/SYS_STATUS[15]: dbg=0x{dbg_bad:04X} sys=0x{sys_bad:04X}"
            )
            # Verify CRC reset clears sticky crc_mismatch_q
            cyc = await _spi_write_reg(
                adapter, golden, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=refl, reset=True, direction=1), 1, cyc
            )
            dbg_clr, cyc = await _spi_read_reg(adapter, golden, RegAddr.C0_DBG_STATUS, 2, cyc)
            assert ((dbg_clr >> 15) & 1) == 0, f"{name} CRC reset failed to clear sticky crc_mismatch"

    # 3. BUG-41: Same-cycle crc_en 1->0 + inline CRC reset (`SET PLSE, 0b00001`) preserves RX verdict
    for name, w, poly, init, refl, xout, res, msg in protocols:
        if name not in ("CAN-15", "ETH-CRC32"):
            continue
        dbg_ok, sys_ok, cyc = await _run_rx_crc_frame(
            adapter, golden, cyc, width=w, poly=poly, init=init, reflect=refl, xor_out=xout, residue=res,
            msg=msg, corrupt_bit=False, end_ctrl="0b00001",
        )
        assert ((dbg_ok >> 15) & 1) == 0 and ((sys_ok >> 15) & 1) == 0, (
            f"{name} BUG-41 pass+reset RX frame false-tripped CRC_RESIDUE: dbg=0x{dbg_ok:04X} sys=0x{sys_ok:04X}"
        )
        dbg_bad, sys_bad, cyc = await _run_rx_crc_frame(
            adapter, golden, cyc, width=w, poly=poly, init=init, reflect=refl, xor_out=xout, residue=res,
            msg=msg, corrupt_bit=True, end_ctrl="0b00001",
        )
        assert ((dbg_bad >> 15) & 1) == 1 and ((sys_bad >> 15) & 1) == 1, (
            f"{name} BUG-41 corrupt+reset RX frame dropped crc_mismatch/SYS_STATUS[15]: dbg=0x{dbg_bad:04X} sys=0x{sys_bad:04X}"
        )
        cyc = await _spi_write_reg(
            adapter, golden, RegAddr.CORE0_PLSE_CTRL, pack_crc_ctrl(en=False, reflect=refl, reset=True, direction=1), 1, cyc
        )
        dbg_clr, cyc = await _spi_read_reg(adapter, golden, RegAddr.C0_DBG_STATUS, 2, cyc)
        assert ((dbg_clr >> 15) & 1) == 0, f"{name} BUG-41 CRC reset failed to clear sticky crc_mismatch"


async def run_test_v36_sram_parity_failsafe(adapter: DutAdapter) -> None:
    """S2: Bad-parity word with SIDE 0b111 + SET PINS/PINDIRS halts cleanly & suppresses all writes."""
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # PC 0: SET PINDIRS, 0x01; PC 1: SET PINS, 0x00; PC 2: bad-parity (SIDE 0b111 + SET PINS, 0x0F)
    w_bad = pasm.assemble("SET PINS, 0x0F SIDE 0b111").to_contiguous_words()[0] ^ 0x8000_0000
    prog = [
        pasm.assemble("SET PINDIRS, 0x01").to_contiguous_words()[0],
        pasm.assemble("SET PINS, 0x00").to_contiguous_words()[0],
        w_bad,
        pasm.assemble("JMP 3").to_contiguous_words()[0],
    ]
    cyc = await _spi_load_program(adapter, golden, prog, 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (0 << 10) | (0 << 5) | 0, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_SIDE, (2 << 10) | (3 << 5) | 1, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_WIDTH, 0x44, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_SHIFT_CTRL, (1 << 14) | 16, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0, ss_oe_en=True), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(3), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)
    cyc = await _step_n(adapter, golden, cyc, 20)

    uo, uio_out, uio_oe = adapter.read_outputs()
    dbg0, cyc = await _spi_read_reg(adapter, golden, RegAddr.C0_DBG_STATUS, 2, cyc)
    sys_st, cyc = await _spi_read_reg(adapter, golden, RegAddr.SYS_STATUS, 2, cyc)
    assert (dbg0 & 0x1FF) == 2, f"Expected halt at corrupt PC=2, got {dbg0 & 0x1FF}"
    assert ((dbg0 >> 12) & 1) == 1 and ((sys_st >> 15) & 1) == 1
    assert ((uo >> 1) & 1) == 1, "Expected STATUS_IRQ asserted on SRAM parity error"
    assert uio_out == 0x00 and uio_oe == 0x0B and (uio_oe & 0x04) == 0, (
        f"Bad-parity side-set/opcode leaked onto pins! out=0x{uio_out:02X} oe=0x{uio_oe:02X}"
    )

    # dbg_step must NOT bypass SRAM parity fail-safe halt
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x41, 1, cyc)
    cyc = await _step_n(adapter, golden, cyc, 12)
    dbg_after, cyc = await _spi_read_reg(adapter, golden, RegAddr.C0_DBG_STATUS, 2, cyc)
    assert (dbg_after & 0x1FF) == 2 and ((dbg_after >> 12) & 1) == 1

    # sw_rst clears parity error & STATUS_IRQ
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
    dbg_clr, cyc = await _spi_read_reg(adapter, golden, RegAddr.C0_DBG_STATUS, 2, cyc)
    assert ((dbg_clr >> 12) & 1) == 0


async def run_test_v36_wrap_write_interlock(adapter: DutAdapter) -> None:
    """F4: Host SPI writes to WRAP_TARGET / WRAP_END are ignored while core*_en == 1."""
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    nop = pasm.assemble("NOP").to_contiguous_words()[0]
    cyc = await _spi_load_program(adapter, golden, [nop] * 4, 0, 0, cyc)
    cyc = await _spi_load_program(adapter, golden, [nop] * 4, 1, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, 0x0001, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, 0x0003, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, 0x0000, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, 0x0002, 2, cyc)

    # Enable Core 0 only: C0 WRAP_* locked, C1 WRAP_* still writable
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, 0x0007, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, 0x000F, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, 0x0001, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, 0x0003, 2, cyc)
    v, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, 2, cyc)
    assert v == 0x0001
    v, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_WRAP_END, 2, cyc)
    assert v == 0x0003
    v, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, 2, cyc)
    assert v == 0x0001
    v, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_WRAP_END, 2, cyc)
    assert v == 0x0003

    # Stop Core 0, start Core 1: C0 WRAP_* writable, C1 WRAP_* locked
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x02, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, 0x0002, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, 0x0006, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, 0x0009, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, 0x000A, 2, cyc)
    v, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, 2, cyc)
    assert v == 0x0002
    v, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE0_WRAP_END, 2, cyc)
    assert v == 0x0006
    v, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, 2, cyc)
    assert v == 0x0001
    v, cyc = await _spi_read_reg(adapter, golden, RegAddr.CORE1_WRAP_END, 2, cyc)
    assert v == 0x0003


async def run_test_v36_drive_fight_and_hiz_reflex(adapter: DutAdapter) -> None:
    """(d') Open-drain shared-bus immunity, dual-core push-pull uio[0] contention -> hiz_on_hit, & uo_out overlap."""
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # Rule 0: PHY_ERR_TRAP on c0_err_byte[7] (drive_fight_err), hiz_on_hit (bit 10) + irq_on_hit (bit 8)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_IDX, 0x3C, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_SEL_CFG, _sel_cfg(3, opt=0, mask=0x80), 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_CTRL, 0x0501, 2, cyc)  # en[0] | irq[8] | hiz[10]

    # 1. Open-drain shared-bus immunity: both Core 0 and Core 1 drive uio[0] low w/ XBAR_OD_MASK=0x01 -> no trip
    prog_od = pasm.assemble(
        """
        .origin 0
            SET PINDIRS, 1
            SET PINS, 0
        .wrap_target
            NOP
        .wrap
        """
    )
    cyc = await _spi_load_program(adapter, golden, prog_od.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_load_program(adapter, golden, prog_od.to_contiguous_words(), 1, 0, cyc)
    for base_addr, wt_addr, we_addr, pw_addr in (
        (RegAddr.CORE0_PIN_BASE, RegAddr.CORE0_WRAP_TARGET, RegAddr.CORE0_WRAP_END, RegAddr.CORE0_PIN_WIDTH),
        (RegAddr.CORE1_PIN_BASE, RegAddr.CORE1_WRAP_TARGET, RegAddr.CORE1_WRAP_END, RegAddr.CORE1_PIN_WIDTH),
    ):
        cyc = await _spi_write_reg(adapter, golden, base_addr, 0, 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, pw_addr, 0x11, 1, cyc)
        cyc = await _spi_write_reg(adapter, golden, wt_addr, pack_wrap_target(prog_od.wrap_target), 2, cyc)
        cyc = await _spi_write_reg(adapter, golden, we_addr, pack_wrap_end(prog_od.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_OD_MASK, 0x01, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, 1, cyc)
    cyc = await _step_n(adapter, golden, cyc, 16, ui_in=0x01, uio_in=0x00)
    st_od, cyc = await _spi_read_reg(adapter, golden, RegAddr.ASSERT_STATUS, 2, cyc)
    assert (st_od & 0x01) == 0, f"Shared open-drain bus false-tripped overlap! ASSERT_STATUS=0x{st_od:04X}"

    # 2. Push-pull dual-core uio[0] OE contention (XBAR_OD_MASK=0x00) -> hiz_on_hit sets uio_oe=0 + W1C recovery
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, 1, cyc)
    prog_pp = pasm.assemble(
        """
        .origin 0
            SET PINDIRS, 1
            SET PINS, 1
        .wrap_target
            NOP
        .wrap
        """
    )
    cyc = await _spi_load_program(adapter, golden, prog_pp.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_load_program(adapter, golden, prog_pp.to_contiguous_words(), 1, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.XBAR_OD_MASK, 0x00, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, 1, cyc)
    cyc = await _step_n(adapter, golden, cyc, 12, ui_in=0x01, uio_in=0x00)
    _, _, oe_hiz = adapter.read_outputs()
    assert oe_hiz == 0x00, f"Expected hiz_on_hit to force uio_oe=0x00, got 0x{oe_hiz:02X}"
    st_df, cyc = await _spi_read_reg(adapter, golden, RegAddr.ASSERT_STATUS, 2, cyc)
    assert (st_df & 0x01) == 1 and (st_df >> 8) == 1, (
        f"Dual-core push-pull contention failed (expected 1 violation)! st=0x{st_df:04X}"
    )

    # Stop both cores, W1C clear ASSERT_STATUS, re-enable ONLY Core 0 -> uio_oe[0] recovers cleanly
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_STATUS, 0xFF01, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)
    cyc = await _step_n(adapter, golden, cyc, 8, ui_in=0x01, uio_in=0x00)
    _, _, oe_rec = adapter.read_outputs()
    assert (oe_rec & 0x01) == 0x01, f"Expected uio_oe[0] restored after W1C clear, got 0x{oe_rec:02X}"

    # 3. Internal dual-core uo_out mask overlap (both cores drive uo_out[2] / pin 10)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_CTRL, 0x0000, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_STATUS, 0xFF01, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, 1, cyc)
    p_ov = pasm.assemble(".origin 0\n SET PINS, 1\n JMP 1").to_contiguous_words()
    cyc = await _spi_load_program(adapter, golden, p_ov, 0, 0, cyc)
    cyc = await _spi_load_program(adapter, golden, p_ov, 1, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, (0 << 10) | (10 << 5) | 10, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_BASE, (0 << 10) | (10 << 5) | 10, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_WIDTH, 0x11, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_PIN_WIDTH, 0x11, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(1), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, pack_wrap_end(1), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_CTRL, 0x0001, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, 1, cyc)
    cyc = await _step_n(adapter, golden, cyc, 12)
    st_ov, cyc = await _spi_read_reg(adapter, golden, RegAddr.ASSERT_STATUS, 2, cyc)
    assert (st_ov & 0x01) == 1, f"Internal dual-core uo_out overlap failed to trip err_byte[7]! st=0x{st_ov:04X}"


async def run_test_v36_registered_reflex_hooks_and_assert_bus(adapter: DutAdapter) -> None:
    """(b) & S3: Unified assert_bus==trace_bus, halt_cores_on_hit, arm_fault_on_hit, chain_r0_to_r1."""
    golden = ProtocolEmulatorGolden()
    cyc = await _reset_both(adapter, golden)

    # 1. Verify S3: assert_bus[9:8] == PROTO_IN[1:0] (ui_in[5:4]), NOT MISO/STATUS_IRQ
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_IDX, 0x3C, 1, cyc)  # rule 0
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_SEL_CFG, _sel_cfg(0, opt=0x8, mask=0x03, val=0x03), 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_THRESH, 1, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_CTRL, 0x0001, 2, cyc)
    # Drive STATUS_IRQ high via Core 0 IRQ SET 0 while PROTO_IN[1:0] == 00 -> MUST NOT trip!
    p_irq = pasm.assemble(".origin 0\n IRQ SET 0\n JMP 1").to_contiguous_words()
    cyc = await _spi_load_program(adapter, golden, p_irq, 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(1), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)
    cyc = await _step_n(adapter, golden, cyc, 12, ui_in=0x01)
    st, cyc = await _spi_read_reg(adapter, golden, RegAddr.ASSERT_STATUS, 2, cyc)
    assert (st & 0x01) == 0
    # Now assert PROTO_IN[1:0] == 11 (ui_in[5:4]=2'b11 -> 0x30) -> MUST trip!
    cyc = await _step_n(adapter, golden, cyc, 6, ui_in=0x31)
    st, cyc = await _spi_read_reg(adapter, golden, RegAddr.ASSERT_STATUS, 2, cyc)
    assert (st & 0x01) == 1
    cyc = await _spi_write_reg(adapter, golden, RegAddr.IRQ_FLAGS, 0xFF, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x0C, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_CTRL, 0x0000, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_STATUS, 0xFF03, 2, cyc)

    # 2. chain_r0_to_r1 (bit 14): Rule 1 watches uio_in[1], Rule 0 watches uio_in[0]
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_IDX, 0x3C, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_SEL_CFG, _sel_cfg(0, opt=0, mask=0x01, val=0x01), 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_THRESH, 1, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_IDX, 0x3D, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_SEL_CFG, _sel_cfg(0, opt=0, mask=0x02, val=0x02), 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_THRESH, 1, 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_CTRL, (1 << 14) | 0x0003, 2, cyc)
    cyc = await _step_n(adapter, golden, cyc, 6, ui_in=0x01, uio_in=0x02)  # Rule 1 alone -> blocked!
    st, cyc = await _spi_read_reg(adapter, golden, RegAddr.ASSERT_STATUS, 2, cyc)
    assert (st & 0x03) == 0
    cyc = await _step_n(adapter, golden, cyc, 6, ui_in=0x01, uio_in=0x01)  # Rule 0 fires -> unlocks Rule 1!
    st, cyc = await _spi_read_reg(adapter, golden, RegAddr.ASSERT_STATUS, 2, cyc)
    assert (st & 0x03) == 1
    cyc = await _step_n(adapter, golden, cyc, 6, ui_in=0x01, uio_in=0x02)  # Rule 1 now fires!
    st, cyc = await _spi_read_reg(adapter, golden, RegAddr.ASSERT_STATUS, 2, cyc)
    assert (st & 0x03) == 3

    # 3. halt_cores_on_hit (bit 2) & arm_fault_on_hit (bit 6) at DIV_INT=6
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_CTRL, 0x0000, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_STATUS, 0xFF03, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_IDX, 0x3C, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_SEL_CFG, _sel_cfg(0, opt=0, mask=0x04, val=0x04), 4, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_THRESH, 1, 4, cyc)
    # Test halt_cores_on_hit clears SYS_CTRL[1:0] cleanly (load both cores for shared-SRAM Cocotb/GLS)
    p_cnt = pasm.assemble(".origin 0\n SET X, 0\n.wrap_target\n NOP\n.wrap")
    cyc = await _spi_load_program(adapter, golden, p_cnt.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_load_program(adapter, golden, p_cnt.to_contiguous_words(), 1, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 6, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_DIV_INT, 6, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(p_cnt.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(p_cnt.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_TARGET, pack_wrap_target(p_cnt.wrap_target), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE1_WRAP_END, pack_wrap_end(p_cnt.wrap_end), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_CTRL, 0x0005, 2, cyc)  # en[0] | halt_cores[2]
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x03, 1, cyc)
    cyc = await _step_n(adapter, golden, cyc, 6, ui_in=0x01, uio_in=0x04)
    sys_ctrl_rb, cyc = await _spi_read_reg(adapter, golden, RegAddr.SYS_CTRL, 1, cyc)
    assert (sys_ctrl_rb & 0x03) == 0, f"Expected halt_cores_on_hit to clear SYS_CTRL[1:0], got 0x{sys_ctrl_rb:02X}"

    # Test arm_fault_on_hit (bit 6) arms invert_1_bit fault (bit_idx=0) so Core 0 inverts its next TX bit
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_CTRL, 0x0000, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_STATUS, 0xFF03, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x04, 1, cyc)
    p_tx1 = pasm.assemble(
        """
        .origin 0
            SET  PINDIRS, 1
            WAIT 1 EXT_TRIG
            PULL BLOCK
            OUT  PINS, 1
        done: JMP done
        """
    )
    cyc = await _spi_load_program(adapter, golden, p_tx1.to_contiguous_words(), 0, 0, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_BASE, 0, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PIN_WIDTH, 0x11, 1, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_DIV_INT, 6, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(0), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_WRAP_END, pack_wrap_end(len(p_tx1.addr_map) - 1), 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(tx_fsm_en=False), 2, cyc)
    # Disarmed invert_1_bit at bit_idx=0 (0x0020 = mode 01, arm=0)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_FAULT_CFG, 0x0020, 2, cyc)
    cyc = await _spi_write_reg(adapter, golden, RegAddr.CORE0_TX_FIFO, 0x0000, 2, cyc)  # clean bit 0 == 0
    cyc = await _spi_write_reg(adapter, golden, RegAddr.ASSERT_CTRL, 0x0041, 2, cyc)  # en[0] | arm_fault[6]
    cyc = await _spi_write_reg(adapter, golden, RegAddr.SYS_CTRL, 0x01, 1, cyc)
    cyc = await _step_n(adapter, golden, cyc, 18, ui_in=0x01, uio_in=0x04)  # trigger Rule 0 -> arm_fault!
    cyc = await _step_n(adapter, golden, cyc, 24, ui_in=0x09, uio_in=0x00)  # release EXT_TRIG -> OUT PINS 0
    _, uio_out, _ = adapter.read_outputs()
    assert (uio_out & 0x01) == 1, f"Expected arm_fault_on_hit to invert TX bit 0 (0->1), got uio_out=0x{uio_out:02X}"


NATIVE_VERILATOR_TESTS = [
    ("test_v36_crc_residue_universal", run_test_v36_crc_residue_universal),
    ("test_v36_sram_parity_failsafe", run_test_v36_sram_parity_failsafe),
    ("test_v36_wrap_write_interlock", run_test_v36_wrap_write_interlock),
    ("test_v36_drive_fight_and_hiz_reflex", run_test_v36_drive_fight_and_hiz_reflex),
    ("test_v36_registered_reflex_hooks_and_assert_bus", run_test_v36_registered_reflex_hooks_and_assert_bus),
]


if HAS_COCOTB:

    @cocotb.test()
    async def test_v36_crc_residue_universal(dut) -> None:
        await run_test_v36_crc_residue_universal(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_v36_sram_parity_failsafe(dut) -> None:
        await run_test_v36_sram_parity_failsafe(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_v36_wrap_write_interlock(dut) -> None:
        await run_test_v36_wrap_write_interlock(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_v36_drive_fight_and_hiz_reflex(dut) -> None:
        await run_test_v36_drive_fight_and_hiz_reflex(await start_cocotb_dut(dut))

    @cocotb.test()
    async def test_v36_registered_reflex_hooks_and_assert_bus(dut) -> None:
        await run_test_v36_registered_reflex_hooks_and_assert_bus(await start_cocotb_dut(dut))
