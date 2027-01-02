#!/usr/bin/env python3
"""
Independent Spec-Driven Wire Decoder (`tools/ref_decoder.py`).

CRITICAL INDEPENDENCE CONTRACT:
  - Imports **ONLY** Python standard library modules.
  - Shares **ZERO** code, lookup helpers, or CRC functions with
    `tools/spec_compile.py`, `tools/linecode_verify.py`, `assembler/pasm.py`,
    or `test/sim_golden.py`.

Decodes raw captured `(pin_p[, pin_n])` wire waveforms directly from a raw
protocol specification dictionary (`tx_lut`, `init_state`, `half_bit_en`,
`diff_out`, `stuff_n`, `stuff_pol`, `crc`, `msb_first`, `bit_clks`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class DecodedFrame:
    payload_bytes: List[int]
    raw_unstuffed_bits: List[int]
    wire_bits: List[int]
    crc_expected: Optional[int]
    crc_received: Optional[int]
    crc_ok: bool
    stuff_bits_removed: int


def _independent_crc(bits: Sequence[int], width: int, poly: int, init: int, reflect: bool, xor_out: int) -> int:
    mask = (1 << width) - 1
    if reflect:
        rpoly = 0
        rinit = 0
        for i in range(width):
            if (poly >> i) & 1:
                rpoly |= 1 << (width - 1 - i)
            if (init >> i) & 1:
                rinit |= 1 << (width - 1 - i)
        reg = rinit
        for b in bits:
            if (reg ^ (b & 1)) & 1:
                reg = (reg >> 1) ^ rpoly
            else:
                reg >>= 1
        return (reg ^ xor_out) & mask
    else:
        reg = init & mask
        msb = 1 << (width - 1)
        for b in bits:
            top = 1 if (reg & msb) else 0
            reg = ((reg << 1) & mask)
            if top ^ (b & 1):
                reg ^= poly & mask
        return (reg ^ xor_out) & mask


def _independent_stuff_count(payload_bits: Sequence[int], n: int, pol: int) -> int:
    """Count number of stuff bits inserted by hardware stuffer rules."""
    if n <= 0:
        return 0
    cnt = 0
    last = 0
    added = 0
    for b in payload_bits:
        b &= 1
        if pol == 0:
            if b == 1:
                cnt += 1
                if cnt >= n:
                    added += 1
                    cnt = 0
            else:
                cnt = 0
        else:
            if cnt == 0 or b != last:
                cnt = 1
                last = b
            else:
                cnt += 1
                if cnt >= n:
                    added += 1
                    last = b ^ 1
                    cnt = 1
    return added


def expected_stuffed_bits(
    spec: Dict[str, Any],
    payload_bytes: Sequence[int],
) -> List[int]:
    """Compute exact unstuffed payload+FCS bits and stuffed wire bits independently."""
    crc = spec.get("crc")
    has_crc = bool(crc and int(crc.get("width", 0)) > 0)
    msb_first = (not bool(crc["reflect"])) if has_crc else bool(spec.get("msb_first", True))

    msg_bits: List[int] = []
    for byte in payload_bytes:
        if msb_first:
            for i in range(7, -1, -1):
                msg_bits.append((byte >> i) & 1)
        else:
            for i in range(8):
                msg_bits.append((byte >> i) & 1)

    if has_crc:
        w = int(crc["width"])
        fcs = _independent_crc(msg_bits, w, int(crc["poly"]), int(crc.get("init", 0)), bool(crc.get("reflect", False)), int(crc.get("xor_out", 0)))
        if bool(crc.get("reflect", False)):
            fcs_bits = [(fcs >> i) & 1 for i in range(w)]
        else:
            fcs_bits = [(fcs >> (w - 1 - i)) & 1 for i in range(w)]
        raw = msg_bits + fcs_bits
    else:
        raw = list(msg_bits)

    n = int(spec.get("stuff_n", 0))
    pol = int(spec.get("stuff_pol", 0))
    if n <= 0:
        return raw
    out: List[int] = []
    cnt = 0
    last = 0
    for b in raw:
        out.append(b)
        if pol == 0:
            if b == 1:
                cnt += 1
                if cnt >= n:
                    out.append(0)
                    cnt = 0
            else:
                cnt = 0
        else:
            if cnt == 0 or b != last:
                cnt = 1
                last = b
            else:
                cnt += 1
                if cnt >= n:
                    sb = b ^ 1
                    out.append(sb)
                    last = sb
                    cnt = 1
    return out


def decode_waveform(
    spec: Dict[str, Any],
    wire_samples: Sequence[Tuple[int, int]],
    start_idx: int,
    n_wire_bits: int,
) -> DecodedFrame:
    """Decode captured `(pin_p, pin_n)` waveform directly from raw spec dictionary."""
    bit_clks = int(spec["bit_clks"])
    half_bit_en = bool(spec.get("half_bit_en", False))
    diff_out = bool(spec.get("diff_out", False))
    tx_lut = spec["tx_lut"]
    state = int(spec.get("init_state", 0))
    stuff_n = int(spec.get("stuff_n", 0))
    stuff_pol = int(spec.get("stuff_pol", 0))
    crc = spec.get("crc")
    has_crc = bool(crc and int(crc.get("width", 0)) > 0)
    msb_first = (not bool(crc["reflect"])) if has_crc else bool(spec.get("msb_first", True))

    q1 = bit_clks >> 2
    mid = bit_clks >> 1
    q3 = (bit_clks >> 1) + (bit_clks >> 2)

    wire_bits: List[int] = []
    for k in range(n_wire_bits):
        base = start_idx + k * bit_clks
        assert base + bit_clks <= len(wire_samples), f"Waveform truncated at bit {k}"
        if diff_out:
            p_m, n_m = wire_samples[base + mid]
            assert (p_m ^ n_m) == 1, f"Non-complementary diff pair at bit {k}: ({p_m}, {n_m})"
        if half_bit_en:
            h1 = wire_samples[base + q1][0] & 1
            h2 = wire_samples[base + q3][0] & 1
            obs = (h1, h2)
        else:
            m = wire_samples[base + mid][0] & 1
            obs = (m, m)

        e0 = tx_lut[(state << 1) | 0]
        e1 = tx_lut[(state << 1) | 1]
        sym0 = (e0[1], e0[2]) if half_bit_en else (e0[2], e0[2])
        sym1 = (e1[1], e1[2]) if half_bit_en else (e1[2], e1[2])
        if obs == sym0:
            wire_bits.append(0)
            state = e0[0]
        elif obs == sym1:
            wire_bits.append(1)
            state = e1[0]
        else:
            raise AssertionError(
                f"Illegal line-code symbol {obs} at bit {k} state {state} (expected {sym0} or {sym1})"
            )

    # Independent bit-destuffer
    unstuffed: List[int] = []
    removed = 0
    if stuff_n <= 0:
        unstuffed = list(wire_bits)
    else:
        cnt = 0
        last = 0
        expect_stuff = False
        expect_val = 0
        for idx, b in enumerate(wire_bits):
            if expect_stuff:
                assert b == expect_val, f"Destuff violation at wire bit {idx}: got {b}, expected {expect_val}"
                expect_stuff = False
                removed += 1
                if stuff_pol == 0:
                    cnt = 0
                else:
                    cnt = 1
                    last = b
                continue
            unstuffed.append(b)
            if stuff_pol == 0:
                if b == 1:
                    cnt += 1
                    if cnt >= stuff_n:
                        expect_stuff = True
                        expect_val = 0
                        cnt = 0
                else:
                    cnt = 0
            else:
                if cnt == 0 or b != last:
                    cnt = 1
                    last = b
                else:
                    cnt += 1
                    if cnt >= stuff_n:
                        expect_stuff = True
                        expect_val = b ^ 1
                        cnt = 0

    payload_bits_len = int(spec.get("payload_bytes", 2)) * 8
    msg_bits = unstuffed[:payload_bits_len]
    payload_bytes: List[int] = []
    for i in range(0, len(msg_bits), 8):
        if msb_first:
            payload_bytes.append(sum(msg_bits[i + j] << (7 - j) for j in range(8)))
        else:
            payload_bytes.append(sum(msg_bits[i + j] << j for j in range(8)))

    if has_crc:
        w = int(crc["width"])
        fcs_bits = unstuffed[payload_bits_len : payload_bits_len + w]
        assert len(fcs_bits) == w, f"Truncated FCS: got {len(fcs_bits)} bits, expected {w}"
        if bool(crc.get("reflect", False)):
            crc_rx = sum(fcs_bits[i] << i for i in range(w))
        else:
            crc_rx = sum(fcs_bits[i] << (w - 1 - i) for i in range(w))
        crc_exp = _independent_crc(
            msg_bits, w, int(crc["poly"]), int(crc.get("init", 0)), bool(crc.get("reflect", False)), int(crc.get("xor_out", 0))
        )
        crc_ok = crc_rx == crc_exp
    else:
        crc_rx = None
        crc_exp = None
        crc_ok = True

    return DecodedFrame(
        payload_bytes=payload_bytes,
        raw_unstuffed_bits=unstuffed,
        wire_bits=wire_bits,
        crc_expected=crc_exp,
        crc_received=crc_rx,
        crc_ok=crc_ok,
        stuff_bits_removed=removed,
    )
