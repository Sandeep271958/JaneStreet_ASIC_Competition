#!/usr/bin/env python3
"""
Deterministic Invented-Protocol Generator (`tools/proto_gen.py`).

Generates `N >= 200` randomly invented post-fabrication protocol specs spanning:
  - Random 1-, 2-, 3-, and 4-state TX Mealy line-code automata (filtered by
    `tools/linecode_verify.py` 0-lookahead invertibility + optional Z3),
  - Random `half_bit_en ∈ {False, True}`, `diff_out`, `open_drain`,
  - Random bit-stuffing (`stuff_n ∈ {0, 1..7}`, `stuff_pol ∈ {0, 1}`),
  - Random `1..32`-bit CRCs (`width`, odd `poly`, `init`, `reflect`,
    `xor_out ∈ {0, all-ones, arbitrary_custom}`) exercising `hw_lut`,
    `rx_crc_inv`, and `fw_4op` RX check paths,
  - Random `bit_clks ∈ {6, 12, 18, 24, 30, 36, 42, 48, 54, 60}`,

plus an explicit deterministic **hardware-boundary reject batch** covering:
  - `non_invertible_lut`
  - `sync_slave_gt_5p6mhz`
  - `i3c_read_gt_5p0mhz`
  - `i3c_write_gt_12mhz`
  - `half_bit_clks_lt_4`
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from linecode_verify import LineCodeSpec, TxEntry, compute_reachable_states, verify_line_code


def _sample_invertible_lut(
    rng: random.Random,
    target_states: int,
    half_bit_en: bool,
) -> Tuple[List[List[int]], int, bool]:
    """Sample a random 1..4-state binary invertible TX Mealy FSM LUT."""
    for _ in range(500):
        init_state = rng.randrange(target_states)
        tx_lut: List[List[int]] = [[0, 0, 0] for _ in range(8)]
        for s in range(target_states):
            if half_bit_en:
                syms = [(0, 0), (0, 1), (1, 0), (1, 1)]
                rng.shuffle(syms)
                s0, s1 = syms[0], syms[1]
            else:
                b = rng.randint(0, 1)
                s0 = (b, b)
                s1 = (b ^ 1, b ^ 1)
            n0 = rng.randrange(target_states)
            n1 = rng.randrange(target_states)
            tx_lut[(s << 1) | 0] = [n0, s0[0], s0[1]]
            tx_lut[(s << 1) | 1] = [n1, s1[0], s1[1]]
        entries = tuple(TxEntry(e[0], e[1], e[2]) for e in tx_lut)
        reach, _ = compute_reachable_states(entries, init_state)
        if len(reach) != target_states:
            continue
        lc = LineCodeSpec(
            name="cand",
            description="",
            init_state=init_state,
            half_bit_en=half_bit_en,
            diff_out=False,
            binary_rx_invertible=True,
            tx_lut=entries,
        )
        rep = verify_line_code(lc, use_z3=False)
        if rep.invertible:
            return tx_lut, init_state, True
    # Fallback guaranteed invertible NRZ
    return (
        [[0, 0, 0], [0, 1, 1], [0, 0, 0], [0, 1, 1], [0, 0, 0], [0, 1, 1], [0, 0, 0], [0, 1, 1]],
        0,
        False,
    )


def _sample_crc_cfg(rng: random.Random, idx: int) -> Dict[str, Any] | None:
    """Sample a diverse 1..32b CRC exercising hw_lut, rx_crc_inv, fw_4op, and none."""
    bucket = idx % 8
    if bucket == 0:
        return None
    if bucket == 1:
        # Known standard preset families (`hw_lut`)
        presets = [
            {"width": 5, "poly": 0x05, "init": 0x1F, "reflect": True, "xor_out": 0x1F},
            {"width": 8, "poly": 0x07, "init": 0x00, "reflect": False, "xor_out": 0x00},
            {"width": 15, "poly": 0x4599, "init": 0x0000, "reflect": False, "xor_out": 0x0000},
            {"width": 16, "poly": 0x8005, "init": 0xFFFF, "reflect": True, "xor_out": 0xFFFF},
            {"width": 16, "poly": 0x1021, "init": 0xFFFF, "reflect": True, "xor_out": 0xFFFF},
            {"width": 32, "poly": 0x04C11DB7, "init": 0xFFFFFFFF, "reflect": True, "xor_out": 0xFFFFFFFF},
        ]
        return dict(presets[rng.randrange(len(presets))])
    if bucket in (2, 3):
        # Random 1..32b CRC with xor_out = all-ones -> exercises `rx_crc_inv`!
        w = rng.choice([4, 5, 6, 7, 8, 10, 12, 15, 16, 20, 24, 32])
        mask = (1 << w) - 1
        poly = (rng.getrandbits(w) | 1) & mask
        init = rng.getrandbits(w) & mask
        reflect = rng.choice([False, True])
        return {"width": w, "poly": poly, "init": init, "reflect": reflect, "xor_out": mask}
    if bucket in (4, 5):
        # Random 1..32b CRC with arbitrary custom xor_out -> exercises `fw_4op`!
        w = rng.choice([3, 5, 7, 8, 11, 13, 16, 17, 21, 24, 31, 32])
        mask = (1 << w) - 1
        poly = (rng.getrandbits(w) | 1) & mask
        init = rng.getrandbits(w) & mask
        reflect = rng.choice([False, True])
        xor_out = rng.randint(1, max(1, mask - 1)) if w > 1 else 1
        return {"width": w, "poly": poly, "init": init, "reflect": reflect, "xor_out": xor_out}
    # Random 1..32b CRC with xor_out = 0 -> exercises `hw_lut` (residue_sel=0)
    w = rng.randint(1, 32)
    mask = (1 << w) - 1
    poly = (rng.getrandbits(w) | 1) & mask
    init = rng.getrandbits(w) & mask
    reflect = rng.choice([False, True])
    return {"width": w, "poly": poly, "init": init, "reflect": reflect, "xor_out": 0}


def generate_valid_specs(count: int = 220, seed: int = 20270103) -> List[Dict[str, Any]]:
    rng = random.Random(seed)
    specs: List[Dict[str, Any]] = []
    bit_clk_choices = [6, 12, 18, 24, 30, 36, 42, 48, 54, 60]
    for i in range(count):
        target_states = (i % 4) + 1  # Balanced 1, 2, 3, 4 states
        half_bit_en = bool(rng.randint(0, 1))
        tx_lut, init_state, _ = _sample_invertible_lut(rng, target_states, half_bit_en)
        crc = _sample_crc_cfg(rng, i)
        if crc is None:
            msb_first = rng.choice([False, True])
        else:
            msb_first = not crc["reflect"]
        # Bit stuffing (0 = disabled ~40%, else N=1..7, pol=0/1)
        if rng.random() < 0.40:
            stuff_n, stuff_pol = 0, 0
        else:
            stuff_n = rng.randint(2, 7)  # Note: N=1 also valid; N=2..7 keeps frames compact
            if i % 19 == 0:
                stuff_n = 1
            stuff_pol = rng.randint(0, 1)
        diff_out = rng.random() < 0.35
        open_drain = (not diff_out) and (rng.random() < 0.30)
        bit_clks = rng.choice(bit_clk_choices)
        payload_bytes = rng.choice([2, 2, 4])
        payload = [rng.getrandbits(8) for _ in range(payload_bytes)]
        specs.append(
            {
                "name": f"inv_{i:03d}_s{target_states}",
                "description": f"Generated {target_states}-state {'HB' if half_bit_en else 'NRZ'} protocol #{i}",
                "init_state": init_state,
                "half_bit_en": half_bit_en,
                "diff_out": diff_out,
                "open_drain": open_drain,
                "stuff_n": stuff_n,
                "stuff_pol": stuff_pol,
                "bit_clks": bit_clks,
                "msb_first": msb_first,
                "payload_bytes": payload_bytes,
                "payload": payload,
                "tx_lut": tx_lut,
                "crc": crc,
                "role": "tx",
            }
        )
    return specs


def generate_boundary_reject_specs() -> List[Tuple[str, Dict[str, Any]]]:
    """Explicit hardware-boundary reject batch (honest characterization data)."""
    nrz_lut = [[0, 0, 0], [0, 1, 1], [0, 0, 0], [0, 1, 1], [0, 0, 0], [0, 1, 1], [0, 0, 0], [0, 1, 1]]
    colliding_lut = [[0, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0]]
    return [
        (
            "non_invertible_lut",
            {"name": "rej_collision", "init_state": 0, "half_bit_en": False, "bit_clks": 12, "tx_lut": colliding_lut},
        ),
        (
            "non_invertible_lut",
            {
                "name": "rej_hb_mismatch",
                "init_state": 0,
                "half_bit_en": False,
                "bit_clks": 12,
                "tx_lut": [[0, 1, 0], [0, 0, 1]] + [[0, 0, 0]] * 6,
            },
        ),
        (
            "sync_slave_gt_5p6mhz",
            {
                "name": "rej_spi_slave_6m",
                "init_state": 0,
                "half_bit_en": False,
                "bit_clks": 6,
                "role": "sync_slave",
                "target_rate_hz": 6_000_000,
                "tx_lut": nrz_lut,
            },
        ),
        (
            "i3c_read_gt_5p0mhz",
            {
                "name": "rej_i3c_rd_6m",
                "init_state": 0,
                "half_bit_en": False,
                "bit_clks": 6,
                "role": "i3c_read",
                "target_rate_hz": 6_000_000,
                "tx_lut": nrz_lut,
            },
        ),
        (
            "i3c_write_gt_12mhz",
            {
                "name": "rej_i3c_wr_15m",
                "init_state": 0,
                "half_bit_en": False,
                "bit_clks": 6,
                "role": "i3c_write",
                "target_rate_hz": 15_000_000,
                "tx_lut": nrz_lut,
            },
        ),
        (
            "half_bit_clks_lt_4",
            {
                "name": "rej_hb_bitclks_2",
                "init_state": 0,
                "half_bit_en": True,
                "bit_clks": 2,
                "role": "rx",
                "target_rate_hz": 5_000_000,
                "tx_lut": [[0, 1, 0], [0, 0, 1]] + [[0, 0, 0]] * 6,
            },
        ),
    ]


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate random invented protocol specs for U-PLSE")
    ap.add_argument("--count", type=int, default=220)
    ap.add_argument("--seed", type=int, default=20270103)
    ap.add_argument("-o", "--output", type=Path, default=None)
    args = ap.parse_args()
    data = {
        "seed": args.seed,
        "count": args.count,
        "valid_specs": generate_valid_specs(args.count, args.seed),
        "boundary_rejects": [{"category": c, "spec": s} for c, s in generate_boundary_reject_specs()],
    }
    rendered = json.dumps(data, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
