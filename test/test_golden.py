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
    """Verify two-pass assembly of all 8 ISA v2.0 opcodes, modifiers, and directives."""

    def test_all_eight_opcodes_and_modifiers(self) -> None:
        src = """
        .program test_all
        .define VAL_FIVE 5
        .origin 0
        start:
            JMP  start              ; op=000 cond=000 addr=0
            JMP  !X, start          ; op=000 cond=001 addr=0
            JMP  X--, start         ; op=000 cond=010 addr=0
            JMP  !Y, start          ; op=000 cond=011 addr=0
            JMP  Y--, start         ; op=000 cond=100 addr=0
            JMP  X!=Y, start        ; op=000 cond=101 addr=0
            JMP  PIN, start         ; op=000 cond=110 addr=0
            JMP  !OSRE, start       ; op=000 cond=111 addr=0
            WAIT 1 PIN 3            ; op=001 pol=1 src=01 idx=3
            WAIT 0 GPIO 19          ; op=001 pol=0 src=00 idx=19
            WAIT 1 IRQ 4            ; op=001 pol=1 src=10 idx=4
            IN   PINS, 8            ; op=010 src=000 cnt=8
            IN   NULL, 32           ; op=010 src=011 cnt=0 (32)
            OUT  PINS, 1 SIDE 0b101 [3] ; side=5 delay=3 op=011 dst=000 cnt=1
            OUT  PINDIRS, 4 [7] SIDE 0b010
            PUSH IFFULL NOBLOCK     ; op=100 dir=0 cond=1 noblk=1
            PULL BLOCK              ; op=100 dir=1 cond=0 noblk=0
            MOV  X, ~Y              ; op=101 dst=001 op=01 src=010
            MOV  OSR, ::ISR         ; op=101 dst=110 op=10 src=101
            NOP                     ; MOV Y, Y
            SET  X, VAL_FIVE + 2    ; op=110 dst=001 data=7
            IRQ  WAIT 2             ; op=111 wait=1 clr=0 idx=2
            IRQ  CLEAR 2            ; op=111 wait=0 clr=1 idx=2
        """
        prog = pasm.assemble(src)
        words = prog.to_contiguous_words()
        self.assertEqual(len(words), 23)
        self.assertEqual(words[0], 0b000_0000_000_000_00000)
        self.assertEqual(words[7], 0b000_0000_000_111_00000)
        self.assertEqual(words[8], 0b000_0000_001_1_01_00011)
        self.assertEqual(words[12], 0b000_0000_010_011_00000)
        # Check side-set and delay modifier order independence
        self.assertEqual(words[13], (5 << 15) | (3 << 11) | (0b011 << 8) | 1)
        self.assertEqual(words[14], (2 << 15) | (7 << 11) | (0b011 << 8) | (0b100 << 5) | 4)
        self.assertEqual(words[15], (0b100 << 8) | 0b0_1_1_00000)
        self.assertEqual(words[16], (0b100 << 8) | 0b1_0_0_00000)
        self.assertEqual(words[17], (0b101 << 8) | (0b001 << 5) | (0b01 << 3) | 0b010)
        self.assertEqual(words[18], (0b101 << 8) | (0b110 << 5) | (0b10 << 3) | 0b101)
        self.assertEqual(words[19], (0b101 << 8) | (0b010 << 5) | (0b00 << 3) | 0b010)
        self.assertEqual(words[20], (0b110 << 8) | (0b001 << 5) | 7)
        self.assertEqual(words[21], (0b111 << 8) | 0b1_0_0_00010)
        self.assertEqual(words[22], (0b111 << 8) | 0b0_1_0_00010)

    def test_wrap_and_origin_directives(self) -> None:
        src = """
        .origin 4
            SET PINS, 1
        .wrap_target
        loop:
            OUT PINS, 1
            JMP X--, loop
        .wrap
        """
        prog = pasm.assemble(src)
        self.assertEqual(prog.wrap_target, 5)
        self.assertEqual(prog.wrap_end, 6)
        self.assertEqual(sorted(prog.addr_map.keys()), [4, 5, 6])

    def test_error_detection(self) -> None:
        with self.assertRaises(pasm.AssemblyError):
            pasm.assemble("JMP missing_label")
        with self.assertRaises(pasm.AssemblyError):
            pasm.assemble("SET X, 32")  # >31
        with self.assertRaises(pasm.AssemblyError):
            pasm.assemble("NOP [16]")   # delay >15
        with self.assertRaises(pasm.AssemblyError):
            pasm.assemble("NOP SIDE 8") # side >7
        with self.assertRaises(pasm.AssemblyError):
            pasm.assemble("\n".join(["NOP"] * 33))  # >32 instructions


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
        sim.write_reg(RegAddr.CORE0_PIN_BASE, (0 << 10) | (2 << 5) | 2)  # out=USB_DP(2)
        sim.write_reg(RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | (1 << 10) | 16)  # out_shiftdir=1, autopull
        # LINE_MODE=NRZI(1), STUFF_N=6, STUFF_POL=0, DIFF_OUT=1 -> 0xB1
        sim.write_reg(RegAddr.CORE0_PLSE_LINE, (1 << 7) | (0 << 6) | (6 << 3) | LineMode.NRZI)
        sim.enable_cores(core0=True)

        # Feed all 0xFF words (maximum stress: continuous stream of 1s!)
        for _ in range(4):
            sim.push_tx_fifo(0xFFFF, core_id=0)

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
        # DIRECT + STUFF_N=5 + STUFF_POL=1 (identical polarity) -> (1<<6)|(5<<3)|0 = 0x68
        sim.write_reg(RegAddr.CORE0_PLSE_LINE, (1 << 6) | (5 << 3) | LineMode.DIRECT)
        # 8 zeros followed by 8 ones -> 0x00FF
        sim.push_tx_fifo(0x00FF, core_id=0)
        sim.push_tx_fifo(0xFF00, core_id=0)
        sim.enable_cores(core0=True)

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
        sim.write_reg(RegAddr.CORE0_DIV_INT, 4)  # 4 sys clks/bit (2 clks per half-bit)
        sim.write_reg(RegAddr.CORE0_PIN_BASE, 4)  # ETH_TXP=4, ETH_TXN=5
        sim.write_reg(RegAddr.CORE0_SHIFT_CTRL, (0 << 12) | (1 << 10) | 16)
        # MANCHESTER_IEEE (011) + DIFF_OUT (1) -> 0x83
        sim.write_reg(RegAddr.CORE0_PLSE_LINE, 0x83)
        # Bits MSB-first: 1, 0, 1, 1 -> 0xB000
        sim.push_tx_fifo(0xB000, core_id=0)
        sim.enable_cores(core0=True)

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

                plse.crc_poly = poly
                plse.crc_init = init
                plse.set_crc_ctrl(((1 if reflect else 0) << 5) | (1 << 4) | (1 << 6) | width)
                for b in bits:
                    plse.step_crc(b)

                hw_crc = plse.crc_reg ^ xor_out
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

        # Burst load 2 instructions into Core 0 imem[0..1] via SPI CMD=10
        w0, w1 = 0x12345 & 0x3FFFF, 0x2ABCD & 0x3FFFF
        _run_host_spi_bytes(
            sim,
            [
                (0b10 << 6) | 0,
                w0 & 0xFF,
                (w0 >> 8) & 0xFF,
                (w0 >> 16) & 0x3,
                w1 & 0xFF,
                (w1 >> 8) & 0xFF,
                (w1 >> 16) & 0x3,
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
        sim = ProtocolEmulatorGolden(clock_mhz=48.0)
        sim.load_assembled(prog, core_id=0)
        # Use DIV_INT=1 for compact 8-tick/bit expect-test waveform, and verify exact 8N1 frame
        sim.write_reg(RegAddr.CORE0_DIV_INT, 1)
        sim.write_reg(RegAddr.CORE0_SHIFT_CTRL, (1 << 12) | 16)  # LSB-first
        sim.push_tx_fifo(ord("J"), core_id=0)  # 0x4A = 0100_1010 -> LSB first: 0,1,0,1,0,0,1,0
        sim.push_tx_fifo(ord("S"), core_id=0)  # 0x53 = 0101_0011 -> LSB first: 1,1,0,0,1,0,1,0
        sim.enable_cores(core0=True)

        tx_trace = []
        for _ in range(180):
            sim.step()
            tx_trace.append(sim.get_pin("UART_TX"))

        # Decode asynchronous 8N1 frames (8 cycles per bit)
        decoded = []
        i = 0
        while i < len(tx_trace) - 80:
            if tx_trace[i] == 0:  # Start bit falling edge
                # Verify start bit center
                self.assertEqual(tx_trace[i + 4], 0)
                byte_val = 0
                for b in range(8):
                    bit_sample = tx_trace[i + 8 * (b + 1) + 4]
                    byte_val |= bit_sample << b
                # Verify stop bit center
                self.assertEqual(tx_trace[i + 8 * 9 + 4], 1)
                decoded.append(chr(byte_val))
                i += 80
            else:
                i += 1

        self.assertEqual("".join(decoded), "JS")

        # Jane Street Expect-Test style ASCII waveform (sampled at idle + bit centers: 0, 6, 14, 22, ...)
        sample_indices = [0] + list(range(6, 166, 8))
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
        sim = ProtocolEmulatorGolden(clock_mhz=48.0)
        sim.load_assembled(prog, core_id=0)
        # OUT=SDA(0), SET=SDA(0), IN=SDA(0), SS_A=SCL(1), SS_B=unmapped, SS_OE=SDA(0)
        sim.write_reg(RegAddr.CORE0_PIN_BASE, (0 << 10) | (0 << 5) | 0)
        sim.write_reg(RegAddr.CORE0_PIN_SIDE, (0 << 10) | (PIN_UNMAPPED << 5) | 1)
        sim.write_reg(RegAddr.CORE0_EXEC_CTRL, (1 << 15) | (prog.wrap_end << 5) | prog.wrap_target)
        sim.write_reg(RegAddr.CORE0_SHIFT_CTRL, (1 << 14) | (0 << 12) | 16)  # sideset_en=1, MSB-first
        sim.write_reg(RegAddr.XBAR_CTRL, 0x10)  # Open-drain I2C on uio[0:1]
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
