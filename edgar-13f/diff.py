"""Quarter-over-quarter diff entre dois filings 13F do mesmo CIK."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass
class Change:
    cusip: str
    issuer_name: str
    change_type: str            # NEW, EXITED, INCREASED, REDUCED, UNCHANGED
    prev_shares: int | None
    curr_shares: int | None
    delta_shares: int | None
    delta_pct: float | None     # variação % de shares (NEW/EXITED → None)
    prev_value_usd: float | None
    curr_value_usd: float | None
    delta_value_usd: float | None


def _key(h) -> tuple:
    # Suporta tanto dict-row do SQLite quanto HoldingRow (dataclass).
    cusip = h["cusip"] if isinstance(h, dict) or hasattr(h, "keys") else h.cusip
    class_title = (
        h["class_title"] if isinstance(h, dict) or hasattr(h, "keys") else h.class_title
    ) or ""
    put_call = (
        h["put_call"] if isinstance(h, dict) or hasattr(h, "keys") else h.put_call
    ) or ""
    return (cusip, class_title, put_call)


def _get(h, attr: str):
    if hasattr(h, "keys"):
        return h[attr]
    return getattr(h, attr)


def compute_changes(previous: Iterable, current: Iterable) -> list[Change]:
    prev_map = {_key(h): h for h in previous}
    curr_map = {_key(h): h for h in current}

    changes: list[Change] = []
    for key in prev_map.keys() | curr_map.keys():
        p = prev_map.get(key)
        c = curr_map.get(key)

        if p is None and c is not None:
            changes.append(Change(
                cusip=_get(c, "cusip"),
                issuer_name=_get(c, "issuer_name"),
                change_type="NEW",
                prev_shares=None, curr_shares=_get(c, "shares"),
                delta_shares=_get(c, "shares"), delta_pct=None,
                prev_value_usd=None,
                curr_value_usd=_get(c, "value_usd"),
                delta_value_usd=_get(c, "value_usd"),
            ))
            continue

        if c is None and p is not None:
            changes.append(Change(
                cusip=_get(p, "cusip"),
                issuer_name=_get(p, "issuer_name"),
                change_type="EXITED",
                prev_shares=_get(p, "shares"), curr_shares=None,
                delta_shares=-_get(p, "shares"), delta_pct=None,
                prev_value_usd=_get(p, "value_usd"),
                curr_value_usd=None,
                delta_value_usd=-_get(p, "value_usd"),
            ))
            continue

        prev_sh = _get(p, "shares") or 0
        curr_sh = _get(c, "shares") or 0
        delta_sh = curr_sh - prev_sh
        prev_val = _get(p, "value_usd") or 0.0
        curr_val = _get(c, "value_usd") or 0.0
        delta_val = curr_val - prev_val

        if delta_sh == 0:
            ctype = "UNCHANGED"
        elif delta_sh > 0:
            ctype = "INCREASED"
        else:
            ctype = "REDUCED"

        delta_pct = (delta_sh / prev_sh * 100.0) if prev_sh else None

        changes.append(Change(
            cusip=_get(c, "cusip"),
            issuer_name=_get(c, "issuer_name"),
            change_type=ctype,
            prev_shares=prev_sh, curr_shares=curr_sh,
            delta_shares=delta_sh, delta_pct=delta_pct,
            prev_value_usd=prev_val, curr_value_usd=curr_val,
            delta_value_usd=delta_val,
        ))

    return changes


def top_movements(changes: Iterable[Change], n: int = 20) -> dict[str, list[Change]]:
    """Agrupa e ordena por |delta_value_usd| dentro de cada bucket."""
    buckets: dict[str, list[Change]] = {
        "NEW": [], "EXITED": [], "INCREASED": [], "REDUCED": [],
    }
    for c in changes:
        if c.change_type in buckets:
            buckets[c.change_type].append(c)

    for k in buckets:
        buckets[k].sort(
            key=lambda x: abs(x.delta_value_usd or 0.0), reverse=True
        )
        buckets[k] = buckets[k][:n]
    return buckets
