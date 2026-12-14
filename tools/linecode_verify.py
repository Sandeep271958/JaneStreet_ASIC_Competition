#!/usr/bin/env python3
"""Formal Line-Code Compiler, Product-Automaton Invertibility Prover & CDR Drift Analyzer.

Covers Sprint S3 Task T3.2 for U-PLSE v3.1 (``docs/ARCHITECTURE.md`` §5.2):
  1. Exact 4-state TX (8 × 6-bit) and RX (16 × 5-bit) Mealy FSM LUT encodings.
  2. Deterministic 0-lookahead TX -> RX invertibility proof & automatic RX LUT synthesis.
  3. Product-automaton inductive equivalence check over all reachable (tx_state, rx_state)
     pairs plus illegal-symbol line_err completeness verification.
  4. Composite (TX FSM × Hardware Bit-Stuffer) longest-run graph traversal computing
     exact R_max (half-bits and bits) and analytical CDR clock-drift tolerance bounds.
  5. Independent SMT-LIB2 cross-verification backend via Z3 (``--z3``).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import shutil
import subprocess
import sys
import tempfile
from collections import deque
from typing import Dict, List, Optional, Sequence, Tuple

SYM_0 = 0
SYM_1 = 1
SYM_HIZ = 2
SYM_SE0 = 3

SYM_NAMES = {
    SYM_0: "0",
    SYM_1: "1",
    SYM_HIZ: "Z",
    SYM_SE0: "SE0",
}


@dataclasses.dataclass(frozen=True)
class TxEntry:
    next_state: int
    sym_h1: int
    sym_h2: int

    def pack(self) -> int:
        if not (0 <= self.next_state <= 3):
            raise ValueError(f"next_state out of range: {self.next_state}")
        if not (0 <= self.sym_h1 <= 3 and 0 <= self.sym_h2 <= 3):
            raise ValueError(f"symbol out of range: {(self.sym_h1, self.sym_h2)}")
        return ((self.sym_h2 & 0x3) << 4) | ((self.sym_h1 & 0x3) << 2) | (self.next_state & 0x3)

    @classmethod
    def unpack(cls, word: int) -> "TxEntry":
        return cls(
            next_state=word & 0x3,
            sym_h1=(word >> 2) & 0x3,
            sym_h2=(word >> 4) & 0x3,
        )


@dataclasses.dataclass(frozen=True)
class RxEntry:
    next_state: int
    decoded_bit: int
    bit_valid: int
    line_err: int

    def pack(self) -> int:
        return (
            ((self.line_err & 0x1) << 4)
            | ((self.bit_valid & 0x1) << 3)
            | ((self.decoded_bit & 0x1) << 2)
            | (self.next_state & 0x3)
        )

    @classmethod
    def unpack(cls, word: int) -> "RxEntry":
        return cls(
            next_state=word & 0x3,
            decoded_bit=(word >> 2) & 0x1,
            bit_valid=(word >> 3) & 0x1,
            line_err=(word >> 4) & 0x1,
        )


@dataclasses.dataclass(frozen=True)
class LineCodeSpec:
    name: str
    description: str
    init_state: int
    half_bit_en: bool
    diff_out: bool
    binary_rx_invertible: bool
    tx_lut: Tuple[TxEntry, ...]  # length 8, indexed by (state << 1) | raw_bit
    default_stuff_n: int = 0
    default_stuff_pol: int = 0
    default_div_int: Optional[int] = None


@dataclasses.dataclass
class VerificationReport:
    name: str
    invertible: bool
    failure_reason: Optional[str]
    counterexample_bits: Optional[Tuple[int, ...]]
    reachable_states: Tuple[int, ...]
    tx_packed: Tuple[int, ...]
    rx_packed: Optional[Tuple[int, ...]]
    r_max_halfbits: Optional[int]
    r_max_bits: Optional[float]
    cdr_drift_asymptotic: Optional[float]
    cdr_drift_at_div: Optional[float]
    div_int: Optional[int]
    stuff_n: int
    stuff_pol: int
    z3_status: str = "not_run"

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "invertible": self.invertible,
            "failure_reason": self.failure_reason,
            "counterexample_bits": list(self.counterexample_bits) if self.counterexample_bits is not None else None,
            "reachable_states": list(self.reachable_states),
            "tx_lut_hex": [f"0x{w:02X}" for w in self.tx_packed],
            "rx_lut_hex": [f"0x{w:02X}" for w in self.rx_packed] if self.rx_packed is not None else None,
            "plse_fsm_port_0_23": [f"0x{w:02X}" for w in (self.tx_packed + (self.rx_packed or ()))],
            "stuff_n": self.stuff_n,
            "stuff_pol": self.stuff_pol,
            "r_max_halfbits": self.r_max_halfbits,
            "r_max_bits": self.r_max_bits,
            "cdr_drift_asymptotic_pct": round(self.cdr_drift_asymptotic * 100.0, 4) if self.cdr_drift_asymptotic is not None else None,
            "cdr_drift_at_div_pct": round(self.cdr_drift_at_div * 100.0, 4) if self.cdr_drift_at_div is not None else None,
            "div_int": self.div_int,
            "z3_status": self.z3_status,
        }


def _tx(entries: Dict[Tuple[int, int], Tuple[int, int, int]]) -> Tuple[TxEntry, ...]:
    out: List[TxEntry] = []
    for s in range(4):
        for b in range(2):
            nxt, h1, h2 = entries.get((s, b), (0, SYM_0, SYM_0))
            out.append(TxEntry(next_state=nxt, sym_h1=h1, sym_h2=h2))
    return tuple(out)


PRESETS: Dict[str, LineCodeSpec] = {
    "nrz": LineCodeSpec(
        name="nrz",
        description="Direct NRZ (UART / SPI / I2C / CAN)",
        init_state=0,
        half_bit_en=False,
        diff_out=False,
        binary_rx_invertible=True,
        default_stuff_n=0,
        default_stuff_pol=0,
        default_div_int=60,
        tx_lut=_tx({
            (0, 0): (0, SYM_0, SYM_0),
            (0, 1): (0, SYM_1, SYM_1),
        }),
    ),
    "nrzi": LineCodeSpec(
        name="nrzi",
        description="NRZI: 0 flips, 1 holds (USB LS/FS, HDLC)",
        init_state=0,
        half_bit_en=False,
        diff_out=False,
        binary_rx_invertible=True,
        default_stuff_n=6,
        default_stuff_pol=0,
        default_div_int=40,
        tx_lut=_tx({
            (0, 0): (1, SYM_1, SYM_1),
            (0, 1): (0, SYM_0, SYM_0),
            (1, 0): (0, SYM_0, SYM_0),
            (1, 1): (1, SYM_1, SYM_1),
        }),
    ),
    "nrzi_inv": LineCodeSpec(
        name="nrzi_inv",
        description="Inverted NRZI: 1 flips, 0 holds",
        init_state=0,
        half_bit_en=False,
        diff_out=False,
        binary_rx_invertible=True,
        default_stuff_n=6,
        default_stuff_pol=0,
        default_div_int=40,
        tx_lut=_tx({
            (0, 0): (0, SYM_0, SYM_0),
            (0, 1): (1, SYM_1, SYM_1),
            (1, 0): (1, SYM_1, SYM_1),
            (1, 1): (0, SYM_0, SYM_0),
        }),
    ),
    "manchester_ieee": LineCodeSpec(
        name="manchester_ieee",
        description="IEEE 802.3 Manchester: 0 -> 10 (fall), 1 -> 01 (rise)",
        init_state=0,
        half_bit_en=True,
        diff_out=True,
        binary_rx_invertible=True,
        default_stuff_n=0,
        default_stuff_pol=0,
        default_div_int=6,
        tx_lut=_tx({
            (0, 0): (0, SYM_1, SYM_0),
            (0, 1): (0, SYM_0, SYM_1),
        }),
    ),
    "manchester_thomas": LineCodeSpec(
        name="manchester_thomas",
        description="Thomas / G.E. Manchester: 0 -> 01 (rise), 1 -> 10 (fall)",
        init_state=0,
        half_bit_en=True,
        diff_out=False,
        binary_rx_invertible=True,
        default_stuff_n=0,
        default_stuff_pol=0,
        default_div_int=6,
        tx_lut=_tx({
            (0, 0): (0, SYM_0, SYM_1),
            (0, 1): (0, SYM_1, SYM_0),
        }),
    ),
    "diff_manchester": LineCodeSpec(
        name="diff_manchester",
        description="Differential Manchester: start always flips, mid flips on 0 (Token Ring / MIL-STD)",
        init_state=0,
        half_bit_en=True,
        diff_out=False,
        binary_rx_invertible=True,
        default_stuff_n=0,
        default_stuff_pol=0,
        default_div_int=12,
        tx_lut=_tx({
            (0, 0): (0, SYM_1, SYM_0),
            (0, 1): (1, SYM_1, SYM_1),
            (1, 0): (1, SYM_0, SYM_1),
            (1, 1): (0, SYM_0, SYM_0),
        }),
    ),
    "bmc": LineCodeSpec(
        name="bmc",
        description="Biphase Mark Code: start always flips, mid flips on 1 (USB-PD / S/PDIF)",
        init_state=0,
        half_bit_en=True,
        diff_out=False,
        binary_rx_invertible=True,
        default_stuff_n=0,
        default_stuff_pol=0,
        default_div_int=12,
        tx_lut=_tx({
            (0, 0): (1, SYM_1, SYM_1),
            (0, 1): (0, SYM_1, SYM_0),
            (1, 0): (0, SYM_0, SYM_0),
            (1, 1): (1, SYM_0, SYM_1),
        }),
    ),
    "miller": LineCodeSpec(
        name="miller",
        description="Miller / Modified Frequency Modulation (NFC / RFID / Floppy): 4 states",
        init_state=0,
        half_bit_en=True,
        diff_out=False,
        binary_rx_invertible=True,
        default_stuff_n=0,
        default_stuff_pol=0,
        default_div_int=16,
        # State s = (prev_level << 1) | prev_was_zero
        tx_lut=_tx({
            (0, 0): (1, SYM_0, SYM_0),
            (0, 1): (2, SYM_0, SYM_1),
            (1, 0): (3, SYM_1, SYM_1),
            (1, 1): (2, SYM_0, SYM_1),
            (2, 0): (3, SYM_1, SYM_1),
            (2, 1): (0, SYM_1, SYM_0),
            (3, 0): (1, SYM_0, SYM_0),
            (3, 1): (0, SYM_1, SYM_0),
        }),
    ),
    "rz": LineCodeSpec(
        name="rz",
        description="Return-to-Zero: 0 -> 00, 1 -> 10",
        init_state=0,
        half_bit_en=True,
        diff_out=False,
        binary_rx_invertible=True,
        default_stuff_n=0,
        default_stuff_pol=0,
        default_div_int=12,
        tx_lut=_tx({
            (0, 0): (0, SYM_0, SYM_0),
            (0, 1): (0, SYM_1, SYM_0),
        }),
    ),
    "mlt3": LineCodeSpec(
        name="mlt3",
        description="MLT-3 3-level TX (+1/0/-1 across tx_p/tx_n via diff_out=1; TX-only preset)",
        init_state=0,
        half_bit_en=False,
        diff_out=True,
        binary_rx_invertible=False,
        default_stuff_n=0,
        default_stuff_pol=0,
        default_div_int=None,
        # Uses SYM_SE0 as 0V mid-level, SYM_1 as +1, SYM_0 as -1
        tx_lut=_tx({
            (0, 0): (0, SYM_SE0, SYM_SE0),
            (0, 1): (1, SYM_1, SYM_1),
            (1, 0): (1, SYM_1, SYM_1),
            (1, 1): (2, SYM_SE0, SYM_SE0),
            (2, 0): (2, SYM_SE0, SYM_SE0),
            (2, 1): (3, SYM_0, SYM_0),
            (3, 0): (3, SYM_0, SYM_0),
            (3, 1): (0, SYM_SE0, SYM_SE0),
        }),
    ),
}


def compute_reachable_states(tx_lut: Sequence[TxEntry], init_state: int) -> Tuple[Tuple[int, ...], Dict[int, Tuple[int, ...]]]:
    """BFS reachable TX FSM states and a shortest witness path from init_state."""
    if not (0 <= init_state <= 3):
        raise ValueError(f"init_state out of range: {init_state}")
    witness: Dict[int, Tuple[int, ...]] = {init_state: ()}
    queue = deque([init_state])
    while queue:
        s = queue.popleft()
        for b in (0, 1):
            nxt = tx_lut[(s << 1) | b].next_state
            if nxt not in witness:
                witness[nxt] = witness[s] + (b,)
                queue.append(nxt)
    return tuple(sorted(witness.keys())), witness


def synthesize_and_verify_rx(
    tx_lut: Sequence[TxEntry],
    init_state: int,
    half_bit_en: bool,
) -> Tuple[bool, Optional[str], Optional[Tuple[int, ...]], Tuple[int, ...], Optional[Tuple[RxEntry, ...]]]:
    """Synthesize a 16-entry RX LUT and prove 0-lookahead round-trip invertibility."""
    if len(tx_lut) != 8:
        raise ValueError(f"TX LUT must have 8 entries, got {len(tx_lut)}")

    reachable, witness = compute_reachable_states(tx_lut, init_state)

    for s in reachable:
        e0 = tx_lut[(s << 1) | 0]
        e1 = tx_lut[(s << 1) | 1]
        for b, e in ((0, e0), (1, e1)):
            if e.sym_h1 not in (SYM_0, SYM_1) or e.sym_h2 not in (SYM_0, SYM_1):
                return (
                    False,
                    f"State {s}, bit {b} emits non-binary symbol ({SYM_NAMES[e.sym_h1]}, {SYM_NAMES[e.sym_h2]}) incompatible with single-wire binary RX.",
                    witness[s] + (b,),
                    reachable,
                    None,
                )
            if not half_bit_en and e.sym_h1 != e.sym_h2:
                return (
                    False,
                    f"half_bit_en=0 requires sym_h1 == sym_h2, but state {s}, bit {b} emits ({e.sym_h1}, {e.sym_h2}).",
                    witness[s] + (b,),
                    reachable,
                    None,
                )
        if (e0.sym_h1, e0.sym_h2) == (e1.sym_h1, e1.sym_h2):
            return (
                False,
                f"Collision in state {s}: raw bits 0 and 1 emit identical half-bits ({e0.sym_h1}, {e0.sym_h2}).",
                witness[s] + (0,),
                reachable,
                None,
            )

    # Default every RX entry to illegal-transition marker (line_err=1, bit_valid=0)
    rx_lut: List[RxEntry] = [
        RxEntry(next_state=s, decoded_bit=0, bit_valid=0, line_err=1)
        for s in range(4)
        for _h2 in range(2)
        for _h1 in range(2)
    ]

    for s in reachable:
        for b in (0, 1):
            e = tx_lut[(s << 1) | b]
            idx = (s << 2) | (e.sym_h2 << 1) | e.sym_h1
            rx_lut[idx] = RxEntry(next_state=e.next_state, decoded_bit=b, bit_valid=1, line_err=0)

    # Exhaustive product-automaton inductive equivalence proof
    prod_visited = {(init_state, init_state)}
    prod_queue = deque([(init_state, init_state, ())])
    legal_pairs = {(s, tx_lut[(s << 1) | b].sym_h2, tx_lut[(s << 1) | b].sym_h1) for s in reachable for b in (0, 1)}

    while prod_queue:
        ts, rs, path = prod_queue.popleft()
        if ts != rs:
            return (
                False,
                f"Product automaton desynchronized: tx_state={ts} != rx_state={rs}.",
                path,
                reachable,
                None,
            )
        for b in (0, 1):
            te = tx_lut[(ts << 1) | b]
            rh1 = te.sym_h1 if half_bit_en else te.sym_h2
            rh2 = te.sym_h2
            re = rx_lut[(rs << 2) | (rh2 << 1) | rh1]
            if re.line_err != 0 or re.bit_valid != 1 or re.decoded_bit != b or re.next_state != te.next_state:
                return (
                    False,
                    f"Product check failed at (ts={ts}, rs={rs}, bit={b}): rx={re}, tx_next={te.next_state}.",
                    path + (b,),
                    reachable,
                    None,
                )
            nxt_pair = (te.next_state, re.next_state)
            if nxt_pair not in prod_visited:
                prod_visited.add(nxt_pair)
                prod_queue.append((te.next_state, re.next_state, path + (b,)))

    # Illegal symbol completeness check across all reachable RX states
    for s in reachable:
        for rh2 in (0, 1):
            for rh1 in (0, 1):
                if (s, rh2, rh1) not in legal_pairs:
                    re = rx_lut[(s << 2) | (rh2 << 1) | rh1]
                    if re.line_err != 1 or re.bit_valid != 0:
                        return (
                            False,
                            f"Illegal pair ({s}, h2={rh2}, h1={rh1}) missing line_err=1 / bit_valid=0.",
                            witness[s],
                            reachable,
                            None,
                        )

    return True, None, None, reachable, tuple(rx_lut)


def _step_stuffer_tx(
    tx_lut: Sequence[TxEntry],
    tx_state: int,
    stuff_cnt: int,
    last_bit: int,
    raw_bit: int,
    stuff_n: int,
    stuff_pol: int,
) -> Optional[Tuple[Tuple[int, int, int], Tuple[int, ...]]]:
    """Advance (TX FSM x Hardware Bit-Stuffer) matching src/pe_plse.sv lines 522-548."""
    e1 = tx_lut[(tx_state << 1) | raw_bit]
    if e1.sym_h1 not in (SYM_0, SYM_1) or e1.sym_h2 not in (SYM_0, SYM_1):
        return None
    seq = [e1.sym_h1, e1.sym_h2]
    s_cur = e1.next_state

    sc_next = stuff_cnt
    lb_next = last_bit
    stuffed_bit: Optional[int] = None

    if stuff_n != 0:
        if stuff_pol == 0:
            # Ones-only stuffing (USB / HDLC)
            if raw_bit == 1:
                if (stuff_cnt + 1) >= stuff_n:
                    stuffed_bit = 0
                    sc_next = 0
                else:
                    sc_next = stuff_cnt + 1
            else:
                sc_next = 0
        else:
            # Identical-polarity stuffing (CAN 2.0B)
            if stuff_cnt == 0 or raw_bit != last_bit:
                sc_next = 1
                lb_next = raw_bit
            elif (stuff_cnt + 1) >= stuff_n:
                stuffed_bit = raw_bit ^ 1
                lb_next = raw_bit ^ 1
                sc_next = 1
            else:
                sc_next = stuff_cnt + 1

    if stuffed_bit is not None:
        e2 = tx_lut[(s_cur << 1) | stuffed_bit]
        if e2.sym_h1 not in (SYM_0, SYM_1) or e2.sym_h2 not in (SYM_0, SYM_1):
            return None
        seq.extend([e2.sym_h1, e2.sym_h2])
        s_cur = e2.next_state

    return (s_cur, sc_next, lb_next), tuple(seq)


def _edge_run_stats(seq: Tuple[int, ...], level: int) -> Tuple[int, int, int]:
    """Return (leading_L, trailing_L, max_internal_L) for a half-bit sequence."""
    lead = 0
    for v in seq:
        if v == level:
            lead += 1
        else:
            break
    trail = 0
    for v in reversed(seq):
        if v == level:
            trail += 1
        else:
            break
    max_run = 0
    cur = 0
    for v in seq:
        if v == level:
            cur += 1
            if cur > max_run:
                max_run = cur
        else:
            cur = 0
    return lead, trail, max_run


def compute_max_run_halfbits(
    tx_lut: Sequence[TxEntry],
    init_state: int,
    stuff_n: int,
    stuff_pol: int,
) -> Optional[int]:
    """Compute exact max consecutive identical binary half-bits (None = unbounded)."""
    u0 = (init_state, 0, 0)
    adj: Dict[Tuple[int, int, int], List[Tuple[Tuple[int, int, int], Tuple[int, ...]]]] = {}
    queue = deque([u0])
    seen = {u0}

    while queue:
        u = queue.popleft()
        edges: List[Tuple[Tuple[int, int, int], Tuple[int, ...]]] = []
        for b in (0, 1):
            res = _step_stuffer_tx(tx_lut, u[0], u[1], u[2], b, stuff_n, stuff_pol)
            if res is None:
                return None
            v, seq = res
            edges.append((v, seq))
            if v not in seen:
                seen.add(v)
                queue.append(v)
        adj[u] = edges

    best_overall = 0
    for level in (0, 1):
        dag_adj: Dict[Tuple[int, int, int], List[Tuple[Tuple[int, int, int], int]]] = {u: [] for u in seen}
        indeg: Dict[Tuple[int, int, int], int] = {u: 0 for u in seen}
        enter_len: Dict[Tuple[int, int, int], int] = {u: 0 for u in seen}

        for u, edges in adj.items():
            for v, seq in edges:
                lead, trail, max_int = _edge_run_stats(seq, level)
                if max_int > best_overall:
                    best_overall = max_int
                if all(x == level for x in seq):
                    dag_adj[u].append((v, len(seq)))
                    indeg[v] += 1
                else:
                    if trail > enter_len[v]:
                        enter_len[v] = trail

        # Kahn's topological sort checks acyclicity of all-level edges cleanly
        topo_q = deque([u for u, deg in indeg.items() if deg == 0])
        topo_order: List[Tuple[int, int, int]] = []
        while topo_q:
            u = topo_q.popleft()
            topo_order.append(u)
            for v, _w in dag_adj[u]:
                indeg[v] -= 1
                if indeg[v] == 0:
                    topo_q.append(v)

        if len(topo_order) != len(seen):
            return None  # Reachable constant-level cycle -> unbounded run length

        dp: Dict[Tuple[int, int, int], int] = dict(enter_len)
        for u in topo_order:
            for v, w in dag_adj[u]:
                cand = dp[u] + w
                if cand > dp[v]:
                    dp[v] = cand

        for u, edges in adj.items():
            for _v, seq in edges:
                lead, _trail, _max_int = _edge_run_stats(seq, level)
                cand = dp[u] + lead
                if cand > best_overall:
                    best_overall = cand

    return best_overall


def compute_cdr_drift_bounds(
    r_max_halfbits: Optional[int],
    half_bit_en: bool,
    div_int: Optional[int],
) -> Tuple[Optional[float], Optional[float]]:
    if r_max_halfbits is None or r_max_halfbits <= 0:
        return None, None
    r_bits = r_max_halfbits / 2.0
    phase_budget = 0.25 if half_bit_en else 0.50
    asym = phase_budget / r_bits
    quant = None
    if div_int is not None and div_int > 0:
        quant = max(0.0, (phase_budget - (1.0 / float(div_int))) / r_bits)
    return asym, quant


def build_smt2_invertibility_query(
    tx_lut: Sequence[TxEntry],
    rx_lut: Sequence[RxEntry],
    init_state: int,
    half_bit_en: bool,
) -> str:
    """Emit SMT-LIB2 query checking 0-delay round-trip invertibility + illegal-symbol completeness."""
    reachable, _ = compute_reachable_states(tx_lut, init_state)
    lines = [
        "(set-logic QF_BV)",
        "(declare-const s (_ BitVec 2))",
        "(declare-const b (_ BitVec 1))",
        "(declare-const rh1 (_ BitVec 1))",
        "(declare-const rh2 (_ BitVec 1))",
        "(define-fun tx_next ((st (_ BitVec 2)) (bit (_ BitVec 1))) (_ BitVec 2)",
    ]
    expr = f"(_ bv{tx_lut[7].next_state} 2)"
    for idx in range(6, -1, -1):
        st_v = (idx >> 1) & 0x3
        b_v = idx & 0x1
        expr = f"(ite (and (= st (_ bv{st_v} 2)) (= bit (_ bv{b_v} 1))) (_ bv{tx_lut[idx].next_state} 2) {expr})"
    lines.append(f"  {expr})")

    for field, attr in (("tx_h1", "sym_h1"), ("tx_h2", "sym_h2")):
        lines.append(f"(define-fun {field} ((st (_ BitVec 2)) (bit (_ BitVec 1))) (_ BitVec 1)")
        e = f"(_ bv{getattr(tx_lut[7], attr) & 1} 1)"
        for idx in range(6, -1, -1):
            st_v = (idx >> 1) & 0x3
            b_v = idx & 0x1
            e = f"(ite (and (= st (_ bv{st_v} 2)) (= bit (_ bv{b_v} 1))) (_ bv{getattr(tx_lut[idx], attr) & 1} 1) {e})"
        lines.append(f"  {e})")

    for field, attr, bits in (
        ("rx_next", "next_state", 2),
        ("rx_dec", "decoded_bit", 1),
        ("rx_val", "bit_valid", 1),
        ("rx_err", "line_err", 1),
    ):
        lines.append(f"(define-fun {field} ((st (_ BitVec 2)) (h2 (_ BitVec 1)) (h1 (_ BitVec 1))) (_ BitVec {bits})")
        e = f"(_ bv{getattr(rx_lut[15], attr)} {bits})"
        for idx in range(14, -1, -1):
            st_v = (idx >> 2) & 0x3
            h2_v = (idx >> 1) & 0x1
            h1_v = idx & 0x1
            e = (
                f"(ite (and (= st (_ bv{st_v} 2)) (= h2 (_ bv{h2_v} 1)) (= h1 (_ bv{h1_v} 1))) "
                f"(_ bv{getattr(rx_lut[idx], attr)} {bits}) {e})"
            )
        lines.append(f"  {e})")

    reach_terms = " ".join(f"(= s (_ bv{r} 2))" for r in reachable)
    lines.append(f"(define-fun is_reach ((st (_ BitVec 2))) Bool (or {' '.join(f'(= st (_ bv{r} 2))' for r in reachable)}))")
    lines.append("(assert (is_reach s))")

    # Negation of:
    # (1) For any (s, b): if half_bit_en=0, tx_h1==tx_h2; RX decodes same bit, same next_state, valid=1, err=0
    # (2) For any (s, rh2, rh1) not emitted by b=0 or b=1: rx_err=1 and rx_val=0
    if half_bit_en:
        sym1_expr = "(tx_h1 s b)"
        hb_ok = "true"
    else:
        sym1_expr = "(tx_h2 s b)"
        hb_ok = "(= (tx_h1 s b) (tx_h2 s b))"

    lines.extend([
        "(define-fun roundtrip_ok () Bool",
        f"  (and {hb_ok}",
        f"       (= (rx_dec s (tx_h2 s b) {sym1_expr}) b)",
        f"       (= (rx_next s (tx_h2 s b) {sym1_expr}) (tx_next s b))",
        f"       (= (rx_val s (tx_h2 s b) {sym1_expr}) (_ bv1 1))",
        f"       (= (rx_err s (tx_h2 s b) {sym1_expr}) (_ bv0 1))))",
        "(define-fun matches_tx ((st (_ BitVec 2)) (h2 (_ BitVec 1)) (h1 (_ BitVec 1)) (bit (_ BitVec 1))) Bool",
        "  (and (= h2 (tx_h2 st bit))",
        f"       (= h1 {'(tx_h1 st bit)' if half_bit_en else '(tx_h2 st bit)'})))",
        "(define-fun illegal_ok () Bool",
        "  (=> (and (not (matches_tx s rh2 rh1 (_ bv0 1)))",
        "           (not (matches_tx s rh2 rh1 (_ bv1 1))))",
        "      (and (= (rx_err s rh2 rh1) (_ bv1 1))",
        "           (= (rx_val s rh2 rh1) (_ bv0 1)))))",
        "(assert (not (and roundtrip_ok illegal_ok)))",
        "(check-sat)",
    ])
    return "\n".join(lines) + "\n"


def run_z3_query(smt2: str) -> str:
    z3_bin = shutil.which("z3")
    if z3_bin is None:
        return "z3_unavailable"
    with tempfile.NamedTemporaryFile("w", suffix=".smt2", delete=True) as tmp:
        tmp.write(smt2)
        tmp.flush()
        proc = subprocess.run([z3_bin, tmp.name], capture_output=True, text=True, check=False)
    out = (proc.stdout or "").strip().splitlines()
    if proc.returncode != 0:
        return f"error({proc.returncode}): {(proc.stderr or proc.stdout).strip()}"
    return out[0].strip() if out else "unknown"


def verify_line_code(
    spec: LineCodeSpec,
    stuff_n: Optional[int] = None,
    stuff_pol: Optional[int] = None,
    div_int: Optional[int] = None,
    use_z3: Optional[bool] = None,
) -> VerificationReport:
    sn = spec.default_stuff_n if stuff_n is None else stuff_n
    sp = spec.default_stuff_pol if stuff_pol is None else stuff_pol
    di = spec.default_div_int if div_int is None else div_int

    tx_packed = tuple(e.pack() for e in spec.tx_lut)

    if not spec.binary_rx_invertible:
        reachable, _ = compute_reachable_states(spec.tx_lut, spec.init_state)
        return VerificationReport(
            name=spec.name,
            invertible=False,
            failure_reason="Multi-level TX line code (not single-wire binary RX invertible).",
            counterexample_bits=None,
            reachable_states=reachable,
            tx_packed=tx_packed,
            rx_packed=None,
            r_max_halfbits=None,
            r_max_bits=None,
            cdr_drift_asymptotic=None,
            cdr_drift_at_div=None,
            div_int=di,
            stuff_n=sn,
            stuff_pol=sp,
            z3_status="skipped_multilevel",
        )

    ok, err, cex, reachable, rx_lut = synthesize_and_verify_rx(spec.tx_lut, spec.init_state, spec.half_bit_en)
    rx_packed = tuple(e.pack() for e in rx_lut) if rx_lut is not None else None
    r_max_hb = compute_max_run_halfbits(spec.tx_lut, spec.init_state, sn, sp)
    r_max_bits = (r_max_hb / 2.0) if r_max_hb is not None else None
    cdr_asym, cdr_div = compute_cdr_drift_bounds(r_max_hb, spec.half_bit_en, di)

    z3_status = "not_run"
    should_z3 = (shutil.which("z3") is not None) if use_z3 is None else use_z3
    if should_z3 and ok and rx_lut is not None:
        smt2 = build_smt2_invertibility_query(spec.tx_lut, rx_lut, spec.init_state, spec.half_bit_en)
        z3_status = run_z3_query(smt2)

    return VerificationReport(
        name=spec.name,
        invertible=ok,
        failure_reason=err,
        counterexample_bits=cex,
        reachable_states=reachable,
        tx_packed=tx_packed,
        rx_packed=rx_packed,
        r_max_halfbits=r_max_hb,
        r_max_bits=r_max_bits,
        cdr_drift_asymptotic=cdr_asym,
        cdr_drift_at_div=cdr_div,
        div_int=di,
        stuff_n=sn,
        stuff_pol=sp,
        z3_status=z3_status,
    )


def format_report_text(rep: VerificationReport, spec: LineCodeSpec) -> str:
    r_str = "unbounded" if rep.r_max_halfbits is None else f"{rep.r_max_halfbits} hb ({rep.r_max_bits:.1f} bits)"
    cdr_str = (
        "unbounded_run"
        if rep.cdr_drift_asymptotic is None
        else f"+/-{rep.cdr_drift_asymptotic * 100:.2f}% asym"
        + (f", +/-{rep.cdr_drift_at_div * 100:.2f}% @DIV_INT={rep.div_int}" if rep.cdr_drift_at_div is not None else "")
    )
    status = "PROVED" if rep.invertible else ("TX_ONLY" if not spec.binary_rx_invertible else "FAILED")
    lines = [
        f"[{status}] {rep.name}: {spec.description}",
        f"  states={list(rep.reachable_states)}, half_bit_en={int(spec.half_bit_en)}, stuff=(N={rep.stuff_n}, pol={rep.stuff_pol}), z3={rep.z3_status}",
        f"  R_max={r_str} | CDR drift bound={cdr_str}",
        f"  TX LUT (0..7) : {' '.join(f'0x{w:02X}' for w in rep.tx_packed)}",
    ]
    if rep.rx_packed is not None:
        lines.append(f"  RX LUT (8..23): {' '.join(f'0x{w:02X}' for w in rep.rx_packed)}")
    if rep.failure_reason:
        lines.append(f"  NOTE: {rep.failure_reason}")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Formal U-PLSE 4-state TX/RX line-code compiler & Z3 prover.")
    parser.add_argument("--preset", choices=sorted(PRESETS.keys()), help="Compile and prove a single preset.")
    parser.add_argument("--check-all", action="store_true", help="Verify all built-in line-code presets.")
    parser.add_argument("--stuff-n", type=int, default=None, help="Override bit-stuffer N (0..7).")
    parser.add_argument("--stuff-pol", type=int, choices=(0, 1), default=None, help="Override stuffer polarity (0=ones, 1=ident).")
    parser.add_argument("--div-int", type=int, default=None, help="Integer clock divider for quantized CDR drift bound.")
    parser.add_argument("--z3", action="store_true", help="Require Z3 SMT-LIB2 unsat proof for all binary presets.")
    parser.add_argument("--format", choices=("text", "json", "spi"), default="text", help="Output format.")
    args = parser.parse_args(argv)

    if not args.check_all and not args.preset:
        args.check_all = True

    names = sorted(PRESETS.keys()) if args.check_all else [args.preset]
    use_z3 = True if args.z3 else None

    if args.z3 and shutil.which("z3") is None:
        print("ERROR: --z3 requested but 'z3' binary was not found on PATH.", file=sys.stderr)
        return 2

    reports: List[VerificationReport] = []
    failed = False
    for name in names:
        spec = PRESETS[name]
        rep = verify_line_code(spec, stuff_n=args.stuff_n, stuff_pol=args.stuff_pol, div_int=args.div_int, use_z3=use_z3)
        reports.append(rep)
        if spec.binary_rx_invertible:
            if not rep.invertible:
                failed = True
            if args.z3 and rep.z3_status != "unsat":
                failed = True

    if args.format == "json":
        print(json.dumps([r.to_dict() for r in reports], indent=2))
    elif args.format == "spi":
        for rep in reports:
            print(f"# {rep.name}")
            words = rep.tx_packed + (rep.rx_packed or ())
            for addr, word in enumerate(words):
                print(f"MEM_ADDR=0x{addr:02X} PLSE_FSM_PORT=0x{word:02X}")
    else:
        for rep in reports:
            print(format_report_text(rep, PRESETS[rep.name]))

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
