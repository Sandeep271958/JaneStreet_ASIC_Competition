#!/usr/bin/env python3
"""Unit and formal verification tests for tools/linecode_verify.py (Sprint S3 T3.2)."""

import os
import random
import shutil
import sys
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools import linecode_verify as lv


BINARY_PRESETS = (
    "nrz",
    "nrzi",
    "nrzi_inv",
    "manchester_ieee",
    "manchester_thomas",
    "diff_manchester",
    "bmc",
    "miller",
    "rz",
)


class LinecodeVerifyTest(unittest.TestCase):
    def test_all_binary_presets_invertible_and_10k_roundtrip(self):
        rng = random.Random(20270118)
        for name in BINARY_PRESETS:
            spec = lv.PRESETS[name]
            rep = lv.verify_line_code(spec)
            self.assertTrue(rep.invertible, f"{name} failed invertibility: {rep.failure_reason}")
            self.assertIsNotNone(rep.rx_packed)
            self.assertEqual(len(rep.tx_packed), 8)
            self.assertEqual(len(rep.rx_packed), 16)

            tx_lut = [lv.TxEntry.unpack(w) for w in rep.tx_packed]
            rx_lut = [lv.RxEntry.unpack(w) for w in rep.rx_packed]

            # 10,000-bit randomized TX -> RX round-trip simulation
            tx_st = spec.init_state
            rx_st = spec.init_state
            for step in range(10000):
                b = rng.randint(0, 1)
                te = tx_lut[(tx_st << 1) | b]
                rh1 = te.sym_h1 if spec.half_bit_en else te.sym_h2
                rh2 = te.sym_h2
                re = rx_lut[(rx_st << 2) | (rh2 << 1) | rh1]
                self.assertEqual(re.line_err, 0, f"{name} line_err at step {step}")
                self.assertEqual(re.bit_valid, 1, f"{name} bit_valid=0 at step {step}")
                self.assertEqual(re.decoded_bit, b, f"{name} decoded bit mismatch at step {step}")
                self.assertEqual(re.next_state, te.next_state, f"{name} state desync at step {step}")
                tx_st = te.next_state
                rx_st = re.next_state

            # Illegal transition completeness check on reachable RX states
            for st in rep.reachable_states:
                emitted = {(tx_lut[(st << 1) | 0].sym_h2, tx_lut[(st << 1) | 0].sym_h1 if spec.half_bit_en else tx_lut[(st << 1) | 0].sym_h2),
                           (tx_lut[(st << 1) | 1].sym_h2, tx_lut[(st << 1) | 1].sym_h1 if spec.half_bit_en else tx_lut[(st << 1) | 1].sym_h2)}
                for rh2 in (0, 1):
                    for rh1 in (0, 1):
                        if (rh2, rh1) not in emitted:
                            re = rx_lut[(st << 2) | (rh2 << 1) | rh1]
                            self.assertEqual(re.line_err, 1, f"{name} missed illegal symbol ({st}, {rh2}, {rh1})")
                            self.assertEqual(re.bit_valid, 0)

    def test_exact_rmax_and_cdr_drift_bounds(self):
        # Unstuffed Manchester family -> 2 half-bits (1.0 bit)
        for name in ("manchester_ieee", "manchester_thomas", "diff_manchester", "bmc"):
            rep = lv.verify_line_code(lv.PRESETS[name], stuff_n=0)
            self.assertEqual(rep.r_max_halfbits, 2, f"{name} R_max_hb != 2")
            self.assertAlmostEqual(rep.r_max_bits, 1.0)

        # Miller / MFM -> 4 half-bits (2.0 bits)
        miller_rep = lv.verify_line_code(lv.PRESETS["miller"], stuff_n=0)
        self.assertEqual(miller_rep.r_max_halfbits, 4)
        self.assertAlmostEqual(miller_rep.r_max_bits, 2.0)

        # USB NRZI + stuff_n=6 (ones-only) -> 14 half-bits (7.0 bits)
        usb_rep = lv.verify_line_code(lv.PRESETS["nrzi"], stuff_n=6, stuff_pol=0, div_int=40)
        self.assertEqual(usb_rep.r_max_halfbits, 14)
        self.assertAlmostEqual(usb_rep.r_max_bits, 7.0)
        self.assertIsNotNone(usb_rep.cdr_drift_at_div)
        self.assertGreaterEqual(usb_rep.cdr_drift_at_div, 0.065)

        # CAN NRZ + stuff_n=5 (identical-polarity) -> 10 half-bits (5.0 bits)
        can_rep = lv.verify_line_code(lv.PRESETS["nrz"], stuff_n=5, stuff_pol=1, div_int=60)
        self.assertEqual(can_rep.r_max_halfbits, 10)
        self.assertAlmostEqual(can_rep.r_max_bits, 5.0)

        # Unstuffed NRZ / NRZI / RZ -> unbounded run detected
        for name in ("nrz", "nrzi", "rz"):
            rep = lv.verify_line_code(lv.PRESETS[name], stuff_n=0)
            self.assertIsNone(rep.r_max_halfbits, f"{name} without stuffing must be unbounded")

    def test_mlt3_4state_cycle(self):
        spec = lv.PRESETS["mlt3"]
        rep = lv.verify_line_code(spec)
        self.assertFalse(rep.invertible)
        self.assertEqual(rep.reachable_states, (0, 1, 2, 3))
        st = spec.init_state
        ones_syms = []
        for _ in range(4):
            e = spec.tx_lut[(st << 1) | 1]
            self.assertEqual(e.sym_h1, e.sym_h2)
            ones_syms.append(e.sym_h1)
            hold = spec.tx_lut[(e.next_state << 1) | 0]
            self.assertEqual(hold.next_state, e.next_state)
            self.assertEqual(hold.sym_h1, e.sym_h1)
            st = e.next_state
        # Start s=0: 1 -> +1 (s=1) -> 0 (s=2) -> -1 (s=3) -> 0 (s=0)
        self.assertEqual(ones_syms, [lv.SYM_1, lv.SYM_SE0, lv.SYM_0, lv.SYM_SE0])
        self.assertEqual(st, 0)

    def test_negative_controls_rejected_with_counterexample(self):
        # 1. Colliding TX LUT: state 0 maps both 0 and 1 to (SYM_1, SYM_0)
        bad_collision = lv.LineCodeSpec(
            name="bad_collision",
            description="Deliberately ambiguous TX LUT",
            init_state=0,
            half_bit_en=True,
            diff_out=False,
            binary_rx_invertible=True,
            tx_lut=lv._tx({
                (0, 0): (0, lv.SYM_1, lv.SYM_0),
                (0, 1): (1, lv.SYM_1, lv.SYM_0),
            }),
        )
        rep1 = lv.verify_line_code(bad_collision)
        self.assertFalse(rep1.invertible)
        self.assertIn("Collision", rep1.failure_reason or "")
        self.assertIsNotNone(rep1.counterexample_bits)

        # 2. half_bit_en=0 with asymmetric half-bits
        bad_hb = lv.LineCodeSpec(
            name="bad_halfbit",
            description="Single-sample mode with half-bit transition",
            init_state=0,
            half_bit_en=False,
            diff_out=False,
            binary_rx_invertible=True,
            tx_lut=lv._tx({
                (0, 0): (0, lv.SYM_1, lv.SYM_0),
                (0, 1): (0, lv.SYM_0, lv.SYM_1),
            }),
        )
        rep2 = lv.verify_line_code(bad_hb)
        self.assertFalse(rep2.invertible)
        self.assertIn("half_bit_en=0", rep2.failure_reason or "")
        self.assertIsNotNone(rep2.counterexample_bits)

    def test_z3_smt2_when_available(self):
        if shutil.which("z3") is None:
            self.skipTest("z3 binary not installed on PATH")
        for name in BINARY_PRESETS:
            spec = lv.PRESETS[name]
            rep = lv.verify_line_code(spec, use_z3=True)
            self.assertEqual(rep.z3_status, "unsat", f"Z3 did not return unsat for {name}: {rep.z3_status}")

        # Negative control: break one decoded_bit in RX LUT -> Z3 must return sat
        spec = lv.PRESETS["miller"]
        ok, _err, _cex, _reach, rx_lut = lv.synthesize_and_verify_rx(spec.tx_lut, spec.init_state, spec.half_bit_en)
        self.assertTrue(ok)
        broken_rx = list(rx_lut)
        e0 = broken_rx[(0 << 2) | (0 << 1) | 0]
        broken_rx[(0 << 2) | (0 << 1) | 0] = dataclasses_replace_bit(e0)
        smt2_bad = lv.build_smt2_invertibility_query(spec.tx_lut, broken_rx, spec.init_state, spec.half_bit_en)
        self.assertEqual(lv.run_z3_query(smt2_bad), "sat")


def dataclasses_replace_bit(e: lv.RxEntry) -> lv.RxEntry:
    return lv.RxEntry(
        next_state=e.next_state,
        decoded_bit=e.decoded_bit ^ 1,
        bit_valid=e.bit_valid,
        line_err=e.line_err,
    )


if __name__ == "__main__":
    unittest.main(verbosity=2)
