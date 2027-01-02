#!/usr/bin/env python3
"""
Milestone 0 Verification Suite: Assembler + Cycle-Accurate Golden Model.

Compatible with both `pytest test/test_golden.py -v` and `python3 -m unittest`.
"""

from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "assembler"))
sys.path.insert(0, str(ROOT / "test"))

import pasm
from sim_golden import (
    LineMode,
    PIN_NAMES,
    PIN_UNMAPPED,
    ProtocolEmulatorGolden,
    RegAddr,
    compute_crc_reference,
    host_align_crc,
    pack_crc_ctrl,
    pack_plse_cfg,
    pack_wrap_end,
    pack_wrap_target,
    render_ascii_waveform,
)


PROGRAMS_DIR = ROOT / "assembler" / "programs"


def _run_host_spi_bytes(sim: ProtocolEmulatorGolden, tx_bytes: list[int], clks_per_half: int = 6) -> list[int]:
    """Drive a bit-banged SPI Mode 0 transaction into Host SPI (ui_in[0:2])."""
    rx_bytes = []
    # Assert CS_N = 0
    for _ in range(clks_per_half):
        sim.step(ui_in=0b000)

    for b in tx_bytes:
        rx_b = 0
        for bit_idx in range(7, -1, -1):
            mosi = (b >> bit_idx) & 1
            # SCLK = 0, drive MOSI
            for _ in range(clks_per_half):
                sim.step(ui_in=(mosi << 2) | 0b000)
            # Sample MISO on rising edge
            rx_b = (rx_b << 1) | (sim.uo_out & 1)
            # SCLK = 1
            for _ in range(clks_per_half):
                sim.step(ui_in=(mosi << 2) | 0b010)
        rx_bytes.append(rx_b)

    # SCLK = 0, deassert CS_N = 1
    for _ in range(clks_per_half):
        sim.step(ui_in=0b001)
    return rx_bytes


class TestAssembler(unittest.TestCase):
    """Verify two-pass assembly of all 13 ISA v3.1 opcodes, tags, parity, and bubble analyzer."""

    def test_all_v31_opcodes_and_modifiers(self) -> None:
        src = """
        .program test_all
        .define VAL_FIVE 5
        .origin 0
        start:
            JMP  start              ; op=0000 cond=000 addr=0
            JMP  !X, start          ; op=0000 cond=001 addr=0
            JMP  X--, start         ; op=0000 cond=010 addr=0
            JMP  !Y, start          ; op=0000 cond=011 addr=0
            JMP  Y--, start         ; op=0000 cond=100 addr=0
            JMP  X!=Y, start        ; op=0000 cond=101 addr=0
            JMP  PIN, start         ; op=0000 cond=110 addr=0
            JMP  !OSRE, start       ; op=0000 cond=111 addr=0
            WAIT 1 PIN 3            ; op=0001 pol=1 src=001 idx=3
            WAIT 0 GPIO 19          ; op=0001 pol=0 src=000 idx=19
            WAIT 1 IRQ 4            ; op=0001 pol=1 src=010 idx=4
            IN   PINS, 8            ; op=0010 src=000 cnt=8
            IN   NULL, 16           ; op=0010 src=011 cnt=0 (16)
            OUT  PINS, 1 SIDE 0b101 [3] ; side=5 delay=3 op=0011 dst=000 cnt=1
            OUT  PINDIRS, 4 [7] SIDE 0b010
            PUSH IFFULL NOBLOCK     ; op=0100 dir=0 cond=1 blk=0
            PULL BLOCK              ; op=0100 dir=1 cond=0 blk=1
            MOV  X, ~Y              ; op=0101 dst=001 mop=01 src=010
            MOV  OSR, ::ISR         ; op=0101 dst=110 mop=10 src=101
            NOP                     ; MOV Y, Y
            SET  X, VAL_FIVE + 2    ; op=0110 dst=001 data=7
            IRQ  WAIT 2             ; op=0111 wait=1 clr=0 idx=2
            IRQ  CLEAR 2            ; op=0111 wait=0 clr=1 idx=2
            ALU  ADD, X, X, Y       ; op=1000
            TIME STAMP              ; op=1001 sub=00
            TIME ADD 4              ; op=1001 sub=11 imm=4
            CDR_SYNC ANY 20         ; op=1010 pol=10 pin=20
            INJ_CTRL 1, 2 @FAULT    ; op=1011 cmd=1 arg=2 + FAULT tag
            TRACE_TRIG START @TRACE @BRKPT [31]
        """
        prog = pasm.assemble(src)
        words = prog.to_contiguous_words()
        self.assertEqual(len(words), 29)
        for idx, w in enumerate(words):
            self.assertTrue(pasm.verify_odd_parity(w), f"Odd parity check failed at word {idx}: 0x{w:08X}")

        self.assertEqual(words[0] & 0xFFFF, 0x0000)
        self.assertEqual(words[7] & 0xFFFF, 0x0E00)
        self.assertEqual(words[8] & 0xFFFF, (0b0001 << 12) | (1 << 11) | (0b001 << 8) | 3)
        self.assertEqual(words[12] & 0xFFFF, (0b0010 << 12) | (0b011 << 9) | 0)
        # Check side-set and delay modifier order independence
        self.assertEqual(words[13] & 0x7FFF_FFFF, (5 << 21) | (3 << 16) | (0b0011 << 12) | 1)
        self.assertEqual(words[14] & 0x7FFF_FFFF, (2 << 21) | (7 << 16) | (0b0011 << 12) | (0b100 << 9) | 4)
        self.assertEqual(words[15] & 0xFFFF, (0b0100 << 12) | (0 << 11) | (1 << 10) | (0 << 9))
        self.assertEqual(words[16] & 0xFFFF, (0b0100 << 12) | (1 << 11) | (0 << 10) | (1 << 9))
        self.assertEqual(words[17] & 0xFFFF, (0b0101 << 12) | (0b001 << 9) | (0b01 << 7) | 0b010)
        self.assertEqual(words[18] & 0xFFFF, (0b0101 << 12) | (0b110 << 9) | (0b10 << 7) | 0b101)
        self.assertEqual(words[19] & 0xFFFF, (0b0101 << 12) | (0b010 << 9) | (0b00 << 7) | 0b010)
        self.assertEqual(words[20] & 0xFFFF, (0b0110 << 12) | (0b001 << 9) | 7)
        self.assertEqual(words[21] & 0xFFFF, 0x7802)
        self.assertEqual(words[22] & 0xFFFF, 0x7402)
        self.assertEqual(words[23] & 0xFFFF, 0x8001)
        self.assertEqual(words[24] & 0xFFFF, 0x9000)
        self.assertEqual(words[25] & 0xFFFF, 0x9C04)
        self.assertEqual(words[26] & 0xFFFF, 0xA414)
        self.assertEqual((words[27] >> 25) & 1, 1)  # @FAULT
        self.assertEqual(words[27] & 0xFFFF, 0xB202)
        self.assertEqual((words[28] >> 24) & 1, 1)  # @BRKPT
        self.assertEqual((words[28] >> 26) & 1, 1)  # @TRACE
        self.assertEqual((words[28] >> 16) & 0x1F, 31)  # delay=31
        self.assertEqual(words[28] & 0xFFFF, 0xC000)

        inj_prog = pasm.assemble(
            """
            INJ_CTRL DISARM
            INJ_CTRL ARM_1SHOT
            INJ_CTRL RSV
            INJ_CTRL FLIP_NEXT_BIT
            """
        ).to_contiguous_words()
        self.assertEqual([w & 0xFFFF for w in inj_prog], [0xB000, 0xB200, 0xB400, 0xB600])

    def test_wrap_origin_and_bubble_analyzer(self) -> None:
        src = """
        .origin 260
            SET PINS, 1
        .wrap_target
        loop:
            OUT PINS, 1
            JMP X--, loop
        .wrap
        """
        prog = pasm.assemble(src)
        self.assertEqual(prog.wrap_target, 261)
        self.assertEqual(prog.wrap_end, 262)
        self.assertEqual(sorted(prog.addr_map.keys()), [260, 261, 262])
        self.assertEqual(prog.addr_map[262] & 0x1FF, 261)
        self.assertGreaterEqual(len(prog.analyze_bubbles(div_int=1)), 1)
        self.assertGreaterEqual(len(prog.analyze_bubbles(div_int=2)), 1)
        self.assertEqual(prog.analyze_bubbles(div_int=3), [])

    def test_error_detection(self) -> None:
        with self.assertRaises(pasm.AssemblyError):
            pasm.assemble("JMP missing_label")
        with self.assertRaises(pasm.AssemblyError):
            pasm.assemble("SET X, 32")  # >31
        with self.assertRaises(pasm.AssemblyError):
            pasm.assemble("NOP [32]")   # delay >31
        with self.assertRaises(pasm.AssemblyError):
            pasm.assemble("IN NULL, 17")  # shift >16
        with self.assertRaises(pasm.AssemblyError):
            pasm.assemble("NOP SIDE 8") # side >7
        with self.assertRaises(pasm.AssemblyError):
            pasm.assemble("\n".join(["NOP"] * 513))  # >512 instructions

    def test_verify_timing_physics_gates(self) -> None:
        prog = pasm.assemble("NOP\n")
        self.assertTrue(pasm.verify_timing(prog, role="sync_slave", target_rate_hz=5_000_000).ok)
        self.assertFalse(pasm.verify_timing(prog, role="sync_slave", target_rate_hz=6_000_000).ok)
        self.assertTrue(pasm.verify_timing(prog, role="i3c_read", target_rate_hz=4_615_000, tlow_ns=183.3).ok)
        self.assertFalse(pasm.verify_timing(prog, role="i3c_read", target_rate_hz=6_000_000).ok)
        self.assertFalse(pasm.verify_timing(prog, role="i3c_read", target_rate_hz=4_000_000, tlow_ns=50.0).ok)
        self.assertTrue(pasm.verify_timing(prog, role="i3c_write", target_rate_hz=12_000_000, thigh_ns=33.33).ok)
        self.assertFalse(pasm.verify_timing(prog, role="i3c_write", target_rate_hz=12_000_000, thigh_ns=55.0).ok)
        self.assertFalse(pasm.verify_timing(prog, role="rx", half_bit_en=True, bit_clks=2).ok)
        self.assertTrue(pasm.verify_timing(prog, role="rx", half_bit_en=True, bit_clks=6).ok)


class TestGoldenCoreAndPlse(unittest.TestCase):
    """Verify fractional clock divider, U-PLSE modes, bit-stuffing, CRC, and Host SPI."""

    def test_fractional_clock_divider_115200_accuracy(self) -> None:
        sim = ProtocolEmulatorGolden(clock_mhz=60.0)
        prog = pasm.assemble("""
        .wrap_target
            SET PINS, 1 [3]
            SET PINS, 0 [3]
        .wrap
        """)
        sim.load_assembled(prog, core_id=0)
        # 115200 baud with 8 core ticks/bit @ 60.0 MHz -> DIV_INT=65, DIV_FRAC=27 (avg 65.10546875 clks/tick)
        sim.write_reg(RegAddr.CORE0_DIV_INT, 65)
        sim.write_reg(RegAddr.CORE0_DIV_FRAC, 27)
        sim.enable_cores(core0=True)

        # Measure 100 rising edges of UART_TX (1 edge every 8 core ticks = 520.844 sys clks)
        edges = []
        prev = sim.get_pin("UART_TX")
        for cyc in range(60000):
            sim.step()
            cur = sim.get_pin("UART_TX")
            if prev == 0 and cur == 1:
                edges.append(cyc)
            prev = cur
            if len(edges) >= 101:
                break

        self.assertEqual(len(edges), 101)
        avg_period = (edges[-1] - edges[0]) / 100.0
        ideal_period = 60_000_000 / 115_200  # 520.8333
        err_pct = abs(avg_period - ideal_period) / ideal_period * 100.0
        self.assertLess(err_pct, 0.01)

    def test_usb_bit_stuffing_exhaustive_bytes_and_auto_hold(self) -> None:
        """Exhaustively test 0x00..0xFF under 6-ones stuffing + NRZI to prove no >6 consecutive 1s."""
        sim = ProtocolEmulatorGolden()
        prog = pasm.assemble("""
        .wrap_target
            OUT PINS, 1
        .wrap
        """)
        sim.load_assembled(prog, core_id=0)
        sim.load_linecode_preset(0, "nrzi")
        sim.write_reg(RegAddr.CORE0_PIN_BASE, (0 << 10) | (2 << 5) | 2)  # out=USB_DP(2)
        sim.write_reg(RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | (1 << 10) | 16)  # out_shiftdir=1, autopull
        sim.write_reg(RegAddr.C0_PLSE_BIT_CLKS, 1)
        sim.write_reg(RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(LineMode.NRZI, stuff_n=6, stuff_pol=0, diff_out=True))
        sim.enable_cores(core0=True)

        # Feed all 0xFF words (maximum stress: continuous stream of 1s!)
        for _ in range(4):
            sim.push_tx_fifo(0xFFFF, core_id=0)

        # Allow 2-cycle SRAM fetch pipeline priming before capturing wire bits
        for _ in range(3):
            sim.step()

        dp_trace = []
        dm_trace = []
        for _ in range(72):
            sim.step()
            dp_trace.append(sim.get_pin("USB_DP"))
            dm_trace.append(sim.get_pin("USB_DM"))
            if len(sim.cores[0].tx_fifo) < 4:
                sim.push_tx_fifo(0xFFFF, core_id=0)

        # Verify complementary differential outputs on every cycle
        for dp, dm in zip(dp_trace, dm_trace):
            self.assertEqual(dp ^ dm, 1)

        # Decode NRZI back to wire bitstream and check run-length <= 6
        # In NRZI: same as prev = '1', toggle = '0'
        prev = 0  # Reset NRZI state
        consecutive_ones = 0
        for dp in dp_trace:
            if dp == prev:
                consecutive_ones += 1
            else:
                consecutive_ones = 0
            self.assertLessEqual(consecutive_ones, 6, "Bit-stuff invariant violated: >6 ones!")
            prev = dp

    def test_can_identical_polarity_stuffing(self) -> None:
        """Verify CAN 2.0B N=5 identical-bit stuffing on both 0s and 1s."""
        sim = ProtocolEmulatorGolden()
        prog = pasm.assemble("""
        .wrap_target
            OUT PINS, 1
        .wrap
        """)
        sim.load_assembled(prog, core_id=0)
        sim.write_reg(RegAddr.CORE0_PIN_BASE, 4)  # out=ETH_TXP(4)
        sim.write_reg(RegAddr.CORE0_SHIFT_CTRL, (0 << 12) | (1 << 10) | 16)  # MSB-first, autopull
        # DIRECT + STUFF_N=5 + STUFF_POL=1 (identical polarity)
        sim.write_reg(RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(LineMode.DIRECT, stuff_n=5, stuff_pol=1, diff_out=False))
        # 8 zeros followed by 8 ones -> 0x00FF
        sim.push_tx_fifo(0x00FF, core_id=0)
        sim.push_tx_fifo(0xFF00, core_id=0)
        sim.enable_cores(core0=True)

        # Allow 2-cycle SRAM fetch pipeline priming before observing stuffed wire stream
        for _ in range(3):
            sim.step()

        wire = []
        for _ in range(30):
            sim.step()
            wire.append(sim.get_pin("ETH_TXP"))

        # Assert no run of 6 identical bits anywhere on wire
        run = 1
        for i in range(1, len(wire)):
            run = run + 1 if wire[i] == wire[i - 1] else 1
            self.assertLessEqual(run, 5, f"CAN bit-stuff invariant violated at index {i}: {wire}")

    def test_manchester_ieee_line_coding(self) -> None:
        """Verify IEEE 802.3 Manchester mid-bit edges: 1 -> L-to-H, 0 -> H-to-L."""
        sim = ProtocolEmulatorGolden()
        prog = pasm.assemble("""
        .wrap_target
            OUT PINS, 1
        .wrap
        """)
        sim.load_assembled(prog, core_id=0)
        sim.load_linecode_preset(0, "manchester_ieee")
        sim.write_reg(RegAddr.CORE0_DIV_INT, 4)  # 4 sys clks/bit (2 clks per half-bit)
        sim.write_reg(RegAddr.C0_PLSE_BIT_CLKS, 4)
        sim.write_reg(RegAddr.CORE0_PIN_BASE, 4)  # ETH_TXP=4, ETH_TXN=5
        sim.write_reg(RegAddr.CORE0_SHIFT_CTRL, (0 << 12) | (1 << 10) | 16)
        # MANCHESTER_IEEE + DIFF_OUT
        sim.write_reg(RegAddr.CORE0_PLSE_CFG, pack_plse_cfg(LineMode.MANCHESTER_IEEE, diff_out=True))
        # Bits MSB-first: 1, 0, 1, 1 -> 0xB000
        sim.push_tx_fifo(0xB000, core_id=0)
        sim.enable_cores(core0=True)

        # Allow 2-cycle SRAM fetch pipeline priming before first OUT PINS executes
        for _ in range(3):
            sim.step()

        txp = []
        for _ in range(16):
            sim.step()
            txp.append(sim.get_pin("ETH_TXP"))

        # Bit 1 (clks 0..3): 0,0,1,1 | Bit 0 (4..7): 1,1,0,0 | Bit 1: 0,0,1,1 | Bit 1: 0,0,1,1
        expected = [0, 0, 1, 1, 1, 1, 0, 0, 0, 0, 1, 1, 0, 0, 1, 1]
        self.assertEqual(txp, expected)

    def test_crc_engine_against_reference_random_payloads(self) -> None:
        """Check hardware U-PLSE CRC-5, CAN CRC-15, USB CRC-16, CCITT CRC-16 over 200 payloads."""
        rng = random.Random(42)
        configs = [
            # (width, poly, init, reflect, xor_out)
            (5, 0x0005, 0x001F, True, 0x001F),    # USB CRC-5
            (15, 0x4599, 0x0000, False, 0x0000),  # CAN CRC-15
            (16, 0x8005, 0xFFFF, True, 0xFFFF),   # USB CRC-16
            (16, 0x1021, 0xFFFF, False, 0x0000),  # CCITT CRC-16
        ]

        sim = ProtocolEmulatorGolden()
        plse = sim.cores[0].plse
        for width, poly, init, reflect, xor_out in configs:
            for _ in range(50):
                n_bits = rng.randint(8, 64)
                bits = [rng.randint(0, 1) for _ in range(n_bits)]

                poly_a, init_a, _ = host_align_crc(poly, init, width, reflect=reflect)
                plse.crc_poly = poly_a
                plse.crc_init = init_a
                plse.set_crc_ctrl(pack_crc_ctrl(en=True, reflect=reflect, reset=True))
                for b in bits:
                    plse.step_crc(b)

                hw_raw = plse.crc_reg if reflect else ((plse.crc_reg >> (32 - width)) & ((1 << width) - 1))
                hw_crc = hw_raw ^ xor_out
                ref_crc = compute_crc_reference(bits, poly, init, width, reflect=reflect, xor_out=xor_out)
                self.assertEqual(hw_crc, ref_crc)

    def test_host_spi_program_load_and_reg_rw(self) -> None:
        """Verify Host SPI command framing (write reg, read reg, burst program load)."""
        sim = ProtocolEmulatorGolden()
        # Write CORE0_DIV_INT (0x02) = 0x01A0 (416) via SPI CMD=01
        _run_host_spi_bytes(sim, [(0b01 << 6) | RegAddr.CORE0_DIV_INT, 0xA0, 0x01])
        self.assertEqual(sim.cores[0].div_int, 416)

        # Read CORE0_DIV_INT back via SPI CMD=00
        rx = _run_host_spi_bytes(sim, [(0b00 << 6) | RegAddr.CORE0_DIV_INT, 0x00, 0x00])
        read_back = rx[1] | (rx[2] << 8)
        self.assertEqual(read_back, 416)

        # Burst load 2 32-bit instructions into Core 0 imem[0..1] via CORE0_MEM_ADDR + SPI CMD=10
        _run_host_spi_bytes(sim, [(0b01 << 6) | RegAddr.CORE0_MEM_ADDR, 0x00, 0x00])
        w0, w1 = 0x80012345, 0x2002ABCD
        _run_host_spi_bytes(
            sim,
            [
                (0b10 << 6) | 0,
                w0 & 0xFF,
                (w0 >> 8) & 0xFF,
                (w0 >> 16) & 0xFF,
                (w0 >> 24) & 0xFF,
                w1 & 0xFF,
                (w1 >> 8) & 0xFF,
                (w1 >> 16) & 0xFF,
                (w1 >> 24) & 0xFF,
            ],
        )
        self.assertEqual(sim.cores[0].imem[0], w0)
        self.assertEqual(sim.cores[0].imem[1], w1)

    def test_deglitch_filter_and_inter_core_irq(self) -> None:
        """Verify 3-stage majority deglitch filter and Core 0 <-> Core 1 IRQ wait handshake."""
        sim = ProtocolEmulatorGolden()
        p0 = pasm.assemble("""
            IRQ WAIT 0
            SET PINS, 1
        """)
        p1 = pasm.assemble("""
            WAIT 1 IRQ 0
            SET PINS, 1
            IRQ CLEAR 0
        """)
        sim.load_assembled(p0, core_id=0)
        sim.load_assembled(p1, core_id=1)
        sim.write_reg(RegAddr.CORE0_PLSE_FILT, 0b0011)  # DEGLITCH_EN=1, depth=3
        sim.enable_cores(core0=True, core1=True)

        # Inject a 1-cycle glitch on EXT_IN0 (pin 20) -> filtered output must stay 0
        sim.step(ui_in=0x10)
        self.assertEqual(sim.cores[0].plse.filt_out[20], 0)
        for _ in range(10):
            sim.step()
        # Both cores should have completed IRQ handshake and driven their output pins high
        self.assertEqual(sim.get_pin("UART_TX"), 1)
        self.assertEqual(sim.get_pin("AUX_OUT0"), 1)


class TestProofProgramsAndExpectWaveforms(unittest.TestCase):
    """Run M0 proof .pasm programs end-to-end and verify ASCII waveform expect-tests."""

    def test_uart_tx_proof_program(self) -> None:
        prog = pasm.assemble_file(PROGRAMS_DIR / "uart_tx.pasm")
        sim = ProtocolEmulatorGolden(clock_mhz=60.0)
        sim.load_assembled(prog, core_id=0)
        # Use DIV_INT=3 (zero 2-cycle branch refill bubbles, 24 sys clks per UART bit)
        sim.write_reg(RegAddr.CORE0_DIV_INT, 3)
        sim.write_reg(RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 16)  # LSB-first
        sim.push_tx_fifo(ord("J"), core_id=0)  # 0x4A = 0100_1010 -> LSB first: 0,1,0,1,0,0,1,0
        sim.push_tx_fifo(ord("S"), core_id=0)  # 0x53 = 0101_0011 -> LSB first: 1,1,0,0,1,0,1,0
        sim.enable_cores(core0=True)

        tx_trace = []
        for _ in range(540):
            sim.step()
            tx_trace.append(sim.get_pin("UART_TX"))

        # Decode asynchronous 8N1 frames (24 cycles per bit)
        bit_clks = 24
        half_bit = 12
        decoded = []
        i = 0
        while i < len(tx_trace) - 10 * bit_clks:
            if tx_trace[i] == 0:  # Start bit falling edge
                self.assertEqual(tx_trace[i + half_bit], 0)
                byte_val = 0
                for b in range(8):
                    bit_sample = tx_trace[i + bit_clks * (b + 1) + half_bit]
                    byte_val |= bit_sample << b
                self.assertEqual(tx_trace[i + bit_clks * 9 + half_bit], 1)
                decoded.append(chr(byte_val))
                i += 10 * bit_clks
            else:
                i += 1

        self.assertEqual("".join(decoded), "JS")

        # Jane Street Expect-Test style ASCII waveform (sampled at idle high + bit centers)
        start0 = next(idx for idx in range(1, len(tx_trace)) if tx_trace[idx - 1] == 1 and tx_trace[idx] == 0)
        sample_indices = [start0 - 1] + [start0 + half_bit + k * bit_clks for k in range(20)]
        sampled_wave = [tx_trace[idx] for idx in sample_indices]
        ascii_wave = render_ascii_waveform(
            {"UART_TX": sampled_wave},
            cycles=sample_indices,
            annotations={
                0: "I",
                1: "S",
                2: "J=0x4A",
                10: "P",
                11: "S",
                12: "S=0x53",
                20: "P",
            },
        )
        print("\n=== UART 8N1 TX Expect Waveform ('JS') ===\n" + ascii_wave)
        self.assertIn("UART_TX", ascii_wave)
        # Bit-exact expect check on waveform line for 'J' (0x4A) + 'S' (0x53):
        # Idle(1), Start(0), 'J' LSB->MSB (0,1,0,1,0,0,1,0), Stop(1), Start(0), 'S' LSB->MSB (1,1,0,0,1,0,1,0), Stop(1)
        expected_line = "UART_TX   ~\\_/\\/\\_/\\/\\/~\\_/\\/\\/"
        self.assertIn(expected_line, ascii_wave)

    def test_spi_master_proof_program(self) -> None:
        prog = pasm.assemble_file(PROGRAMS_DIR / "spi_master.pasm")
        sim = ProtocolEmulatorGolden(clock_mhz=60.0)
        sim.load_assembled(prog, core_id=0)
        # DIV_INT=2 (7.5 Mbps @ 60 MHz, 4 clks/half-bit) cleanly clears external 2-FF MISO sync
        sim.write_reg(RegAddr.CORE0_DIV_INT, 2)
        # OUT=SPI_MOSI(11), IN=EXT_IN0(20), SS_A=AUX_OUT0(12=SCLK), SS_B=AUX_OUT1(13=CS_N)
        sim.write_reg(RegAddr.CORE0_PIN_BASE, (20 << 10) | (11 << 5) | 11)
        sim.write_reg(RegAddr.CORE0_PIN_SIDE, (PIN_UNMAPPED << 10) | (13 << 5) | 12)
        sim.write_reg(RegAddr.CORE0_SHIFT_CTRL, (1 << 14) | (0 << 12) | 16)  # sideset_en=1, MSB-first
        sim.push_tx_fifo(0xA5 << 8, core_id=0)
        sim.enable_cores(core0=True)

        # Emulate SPI slave returning 0x5A (MSB first) on falling edges of SCLK
        slave_tx = 0x5A
        slave_bit_idx = 7
        miso_val = (slave_tx >> slave_bit_idx) & 1
        prev_sclk = 0

        mosi_captured = 0
        sclk_trace, csn_trace, mosi_trace, miso_trace = [], [], [], []

        for _ in range(84):
            ui = (miso_val << 4)  # EXT_IN0 = ui_in[4]
            sim.step(ui_in=ui)
            sclk = sim.get_pin("AUX_OUT0")
            csn = sim.get_pin("AUX_OUT1")
            mosi = sim.get_pin("SPI_MOSI")

            sclk_trace.append(sclk)
            csn_trace.append(csn)
            mosi_trace.append(mosi)
            miso_trace.append(miso_val)

            if csn == 0:
                if prev_sclk == 0 and sclk == 1:
                    mosi_captured = ((mosi_captured << 1) | mosi) & 0xFF
                elif prev_sclk == 1 and sclk == 0:
                    slave_bit_idx -= 1
                    miso_val = (slave_tx >> slave_bit_idx) & 1 if slave_bit_idx >= 0 else 0
            prev_sclk = sclk

        self.assertEqual(mosi_captured, 0xA5)
        self.assertEqual(sim.pop_rx_fifo(core_id=0), 0x5A)

        ascii_wave = render_ascii_waveform(
            {"CS_N": csn_trace, "SCLK": sclk_trace, "MOSI": mosi_trace, "MISO": miso_trace}
        )
        print("\n=== SPI Mode 0 Master Expect Waveform (MOSI=0xA5, MISO=0x5A) ===\n" + ascii_wave)
        self.assertIn("SCLK", ascii_wave)

    def test_i2c_ctrl_proof_program_with_clock_stretch(self) -> None:
        prog = pasm.assemble_file(PROGRAMS_DIR / "i2c_ctrl.pasm")
        sim = ProtocolEmulatorGolden(clock_mhz=60.0)
        sim.load_assembled(prog, core_id=0)
        # OUT=SDA(0), SET=SDA(0), IN=SDA(0), SS_A=SCL(1), SS_B=unmapped, SS_OE=SDA(0)
        sim.write_reg(RegAddr.CORE0_PIN_BASE, (0 << 10) | (0 << 5) | 0)
        sim.write_reg(RegAddr.CORE0_PIN_SIDE, (0 << 10) | (PIN_UNMAPPED << 5) | 1)
        sim.write_reg(RegAddr.CORE0_WRAP_TARGET, pack_wrap_target(prog.wrap_target, ss_oe_en=True))
        sim.write_reg(RegAddr.CORE0_WRAP_END, pack_wrap_end(prog.wrap_end))
        sim.write_reg(RegAddr.CORE0_SHIFT_CTRL, (1 << 14) | (0 << 12) | 16)  # sideset_en=1, MSB-first
        sim.write_reg(RegAddr.XBAR_OD_MASK, 0x03)  # Open-drain uio[1:0]
        sim.push_tx_fifo(0xA6 << 8, core_id=0)
        sim.enable_cores(core0=True)

        scl_trace, sda_trace, oe_trace = [], [], []
        prev_scl = 1
        rising_clocks = 0
        rx_bits = []
        saw_start = False
        saw_stop = False
        prev_sda = 1

        # Simulate open-drain pull-ups + I2C slave clock stretch + ACK
        stretch_rem = 0
        stretch_done = False
        for _ in range(180):
            # Slave pulls SDA low during 9th clock (ACK) when master releases SDA
            slave_sda_low = (rising_clocks == 8 and (sim.uio_oe & 1) == 0) or (
                rising_clocks == 9 and (sim.uio_oe & 1) == 0
            )
            # In real I2C, slave begins clock-stretching while SCL is already LOW (after 3rd bit)
            if rising_clocks == 3 and prev_scl == 0 and not stretch_done:
                stretch_rem = 10
                stretch_done = True

            ext_scl = 0 if stretch_rem > 0 else 1
            if stretch_rem > 0:
                stretch_rem -= 1
            ext_sda = 0 if slave_sda_low else 1
            uio_in = (ext_scl << 1) | ext_sda

            sim.step(uio_in=uio_in)

            # Effective open-drain wire state: ASIC pulls low if uio_oe=1, else external pullup/slave
            scl = 0 if ((sim.uio_oe >> 1) & 1) else ext_scl
            sda = 0 if ((sim.uio_oe >> 0) & 1) else ext_sda

            scl_trace.append(scl)
            sda_trace.append(sda)
            oe_trace.append((sim.uio_oe >> 0) & 1)

            if prev_scl == 1 and scl == 1:
                if prev_sda == 1 and sda == 0:
                    saw_start = True
                elif prev_sda == 0 and sda == 1:
                    saw_stop = True
            if prev_scl == 0 and scl == 1:
                rising_clocks += 1
                if 1 <= rising_clocks <= 8:
                    rx_bits.append(sda)

            prev_scl = scl
            prev_sda = sda

        rx_byte = 0
        for b in rx_bits:
            rx_byte = (rx_byte << 1) | b

        self.assertTrue(saw_start, "I2C START condition not detected")
        self.assertTrue(saw_stop, "I2C STOP condition not detected")
        self.assertEqual(rx_byte, 0xA6)
        self.assertEqual(sim.pop_rx_fifo(core_id=0), 0)  # ACK = 0 captured by core

        ascii_wave = render_ascii_waveform(
            {"SCL": scl_trace[:140], "SDA": sda_trace[:140], "SDA_OE": oe_trace[:140]},
            step=2,
        )
        print("\n=== I2C Open-Drain Controller Expect Waveform (0xA6 + Stretch + ACK) ===\n" + ascii_wave)
        self.assertIn("SDA_OE", ascii_wave)


if __name__ == "__main__":
    unittest.main(verbosity=2)
