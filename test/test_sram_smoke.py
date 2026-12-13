"""Cocotb smoke test for T2.0: 3 x RM_IHPSG13_1P_512x32_c2_bm_bist."""

import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge


CMD_READ = 0
CMD_ADDR = 1
CMD_WRITE = 2
CMD_SEL = 3


async def reset_dut(dut, cycles=5):
    dut.ena.value = 1
    dut.rst_n.value = 0
    dut.ui_in.value = CMD_SEL
    dut.uio_in.value = 0
    for _ in range(cycles):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)


async def set_addr(dut, bank, addr):
    addr_msb = (addr >> 8) & 1
    dut.ui_in.value = (addr_msb << 6) | ((bank & 3) << 2) | CMD_ADDR
    dut.uio_in.value = addr & 0xFF
    await RisingEdge(dut.clk)


async def write_byte(dut, bank, addr, lane, data):
    await set_addr(dut, bank, addr)
    dut.ui_in.value = ((lane & 3) << 4) | CMD_WRITE
    dut.uio_in.value = data & 0xFF
    await RisingEdge(dut.clk)
    # One idle cycle lets SRAM complete the registered write before next address
    dut.ui_in.value = CMD_SEL
    await RisingEdge(dut.clk)


async def write_word(dut, bank, addr, word):
    await set_addr(dut, bank, addr)
    for lane in range(4):
        dut.ui_in.value = (lane << 4) | CMD_WRITE
        dut.uio_in.value = (word >> (8 * lane)) & 0xFF
        await RisingEdge(dut.clk)
    dut.ui_in.value = CMD_SEL
    await RisingEdge(dut.clk)


async def read_word(dut, bank, addr):
    await set_addr(dut, bank, addr)
    dut.ui_in.value = ((bank & 3) << 2) | CMD_READ
    await RisingEdge(dut.clk)
    # Cycle 1: SRAM latches read controls and updates A_DOUT
    dut.ui_in.value = ((bank & 3) << 2) | CMD_SEL
    await RisingEdge(dut.clk)
    # Cycle 2: top-level registers dout*_q from sram_dout*
    await RisingEdge(dut.clk)

    word = 0
    for lane in range(4):
        dut.ui_in.value = (lane << 4) | ((bank & 3) << 2) | CMD_SEL
        await RisingEdge(dut.clk)
        await FallingEdge(dut.clk)
        byte_val = int(dut.uo_out.value) & 0xFF
        word |= byte_val << (8 * lane)
    return word


@cocotb.test()
async def test_reset_and_io_hygiene(dut):
    """Verify reset zeroes read output and bidirectional outputs remain hi-Z."""
    clock = Clock(dut.clk, 16666, unit="ps")  # 60.0 MHz (RP2350 120 MHz / 2)
    cocotb.start_soon(clock.start())

    await reset_dut(dut)
    await FallingEdge(dut.clk)
    assert int(dut.uo_out.value) == 0, f"Expected uo_out=0 after reset, got {dut.uo_out.value}"
    assert int(dut.uio_oe.value) == 0, f"Expected uio_oe=0, got {dut.uio_oe.value}"
    assert int(dut.uio_out.value) == 0, f"Expected uio_out=0, got {dut.uio_out.value}"


@cocotb.test()
async def test_three_banks_byte_mask_and_address_bits(dut):
    """Exercise all 3 SRAM macros, all 4 byte masks, and all 9 address bits."""
    clock = Clock(dut.clk, 16666, unit="ps")  # 60.0 MHz (RP2350 120 MHz / 2)
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    key_addrs = [0, 1, 2, 4, 8, 16, 32, 64, 128, 256, 511]
    expected = {}

    for bank in range(3):
        for addr in key_addrs:
            val = ((0xA0 + bank * 0x17) << 24) | ((addr ^ 0x155) << 12) | ((bank + 1) * 0x137 + addr)
            val &= 0xFFFFFFFF
            expected[(bank, addr)] = val
            await write_word(dut, bank, addr, val)

    # Partial byte overwrite test on one address per bank to verify A_BM selectivity
    for bank in range(3):
        addr = key_addrs[bank + 1]
        patch = 0x5A ^ (bank * 0x11)
        lane = bank % 4
        await write_byte(dut, bank, addr, lane, patch)
        old = expected[(bank, addr)]
        mask = 0xFF << (8 * lane)
        expected[(bank, addr)] = (old & ~mask) | (patch << (8 * lane))

    for bank in range(3):
        for addr in key_addrs:
            got = await read_word(dut, bank, addr)
            exp = expected[(bank, addr)]
            assert got == exp, (
                f"Mismatch bank={bank} addr={addr}: expected 0x{exp:08X}, got 0x{got:08X}"
            )


@cocotb.test()
async def test_random_sram_stress_and_ena_gate(dut):
    """Run deterministic pseudo-random byte writes/reads and verify ena gating."""
    clock = Clock(dut.clk, 16666, unit="ps")  # 60.0 MHz (RP2350 120 MHz / 2)
    cocotb.start_soon(clock.start())
    await reset_dut(dut)

    rng = random.Random(20261210)
    mirror = {}

    for _ in range(48):
        bank = rng.randint(0, 2)
        addr = rng.randint(0, 511)
        if (bank, addr) not in mirror:
            seed = rng.randint(0, 0xFFFFFFFF)
            mirror[(bank, addr)] = seed
            await write_word(dut, bank, addr, seed)
        else:
            lane = rng.randint(0, 3)
            val = rng.randint(0, 255)
            await write_byte(dut, bank, addr, lane, val)
            mask = 0xFF << (8 * lane)
            mirror[(bank, addr)] = (mirror[(bank, addr)] & ~mask) | (val << (8 * lane))

        got = await read_word(dut, bank, addr)
        exp = mirror[(bank, addr)]
        assert got == exp, (
            f"Random verify failed bank={bank} addr={addr}: exp 0x{exp:08X}, got 0x{got:08X}"
        )

    # Confirm ena=0 blocks updates to output latch/SRAM controls
    a0 = next((k[1] for k in mirror if k[0] == 0), 0)
    if (0, a0) not in mirror:
        mirror[(0, a0)] = 0x12345678
        await write_word(dut, 0, a0, mirror[(0, a0)])
    await set_addr(dut, 0, a0)
    dut.ena.value = 0
    dut.ui_in.value = CMD_WRITE
    dut.uio_in.value = 0xFF
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)
    dut.ena.value = 1
    got_after = await read_word(dut, 0, a0)
    assert got_after == mirror[(0, a0)], (
        f"ena=0 did not protect SRAM bank 0 addr {a0}: exp 0x{mirror[(0, a0)]:08X}, got 0x{got_after:08X}"
    )
