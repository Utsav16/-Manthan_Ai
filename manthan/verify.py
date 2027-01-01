"""The answer check: every number in an answer should come from the user's data.

Evidence = numbers in SQL results, calculator results, the passages the model read,
the question and the user's memory. A number that is not evidence but equals a simple
sum / difference / ratio / % change of two evidence numbers is marked "derived"."""

from __future__ import annotations

import itertools

from manthan.numbers import FoundNumber, find_numbers


def evidence_numbers(texts: list[str], values: list[float]) -> list[float]:
    nums: list[float] = []
    for v in values:
        if isinstance(v, bool) or v is None:
            continue
        try:
            nums.append(float(v))
        except (TypeError, ValueError):
            continue
    for t in texts:
        for n in find_numbers(t, strip=False):
            nums.append(n.value)
    # de-duplicate while keeping order
    seen, out = set(), []
    for n in nums:
        key = round(n, 9)
        if key not in seen:
            seen.add(key)
            out.append(n)
    return out


def _matches(claim: FoundNumber, value: float) -> bool:
    if abs(claim.value - value) <= claim.tol:
        return True
    if claim.percent and abs(claim.value - value * 100) <= claim.tol:
        return True
    return False


def check_answer(answer: str, texts: list[str], values: list[float], max_pairs: int = 80) -> dict:
    claims = [c for c in find_numbers(answer) if not c.plain_small and not c.year_like]
    evidence = evidence_numbers(texts, values)
    found, derived, unverified = [], [], []
    pool = evidence[:max_pairs]
    for c in claims:
        if any(_matches(c, e) for e in evidence):
            found.append(c.raw)
            continue
        how = _derive(c, pool)
        if how:
            derived.append({"number": c.raw, "how": how})
        else:
            unverified.append(c.raw)
    return {
        "checked": len(claims),
        "found": found,
        "derived": derived,
        "unverified": unverified,
        "ok": not unverified,
    }


def _short(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:.4g}"


def _derive(claim: FoundNumber, pool: list[float]) -> str | None:
    for a, b in itertools.permutations(pool, 2):
        candidates = [
            (a + b, f"{_short(a)} + {_short(b)}"),
            (a - b, f"{_short(a)} − {_short(b)}"),
        ]
        if b:
            candidates += [
                (a / b, f"{_short(a)} ÷ {_short(b)}"),
                ((a - b) / b * 100, f"({_short(a)} − {_short(b)}) ÷ {_short(b)} × 100"),
                (a / b * 100, f"{_short(a)} ÷ {_short(b)} × 100"),
            ]
        for value, how in candidates:
            if _matches(claim, value):
                return how
    return None
