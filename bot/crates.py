"""Crate opening. open_one() never awaits, so two presses can't spend the same crate."""
from __future__ import annotations

import math
import random


def _whole(value, default, low, high):
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError, OverflowError):
        return default


def _weight(drop) -> float:
    try:
        value = float(drop.get("weight", drop.get("chance", 1)))
    except (AttributeError, TypeError, ValueError):
        return 0
    return value if math.isfinite(value) and value > 0 else 0


def _name(drop) -> str:
    return str(drop.get("name") or drop.get("item") or drop.get("item_id") or drop.get("id") or "")[:80]


def open_one(crate: dict, record: dict, crate_id: str, rng=random, operation: str | None = None) -> tuple[str, int, bool]:
    """Spend one crate and grant one drop. Returns (item, quantity, whether pity forced it).

    Pity: with crate["pity"] = N, the Nth opening in a row without a rarest drop is a rarest drop.
    "Rarest" means the lowest drop weight. N = 0 turns it off."""
    operations = record.setdefault("crate_ops", {})
    if operation is not None:
        operation = str(operation)
        if not operation or len(operation) > 64:
            raise ValueError("Invalid crate-opening operation ID.")
        previous = operations.get(operation)
        if isinstance(previous, dict) and previous.get("crate_id") == crate_id:
            return str(previous["item"]), int(previous["quantity"]), bool(previous["forced"])
    inventory = record.get("crates")
    stock = _whole(inventory.get(crate_id, 0), 0, 0, 100000) if isinstance(inventory, dict) else 0
    if not stock:
        raise ValueError("You don't have that crate. Earn crates by defeating raid bosses.")
    raw = crate.get("drops")
    drops = [d for d in (raw if isinstance(raw, list) else []) if _weight(d) and _name(d)]
    if not drops:
        raise ValueError("This crate has no valid drops configured. Ask an administrator to update its drop table.")
    lowest = min(map(_weight, drops))
    rare = [d for d in drops if _weight(d) == lowest]
    limit = _whole(crate.get("pity", 0), 0, 0, 1000)
    misses = _whole(record.get("pity", {}).get(crate_id, 0), 0, 0, 1000)
    forced = bool(limit) and misses + 1 >= limit
    pool = rare if forced else drops
    chosen = rng.choices(pool, weights=[_weight(d) for d in pool], k=1)[0]
    low = _whole(chosen.get("min_quantity", chosen.get("min", chosen.get("quantity", 1))), 1, 1, 100)
    high = _whole(chosen.get("max_quantity", chosen.get("max", chosen.get("quantity", low))), low, low, 100)
    item, quantity = _name(chosen), rng.randint(low, high)
    if stock > 1:
        inventory[crate_id] = stock - 1
    else:
        inventory.pop(crate_id)
    items = record.get("items")
    if not isinstance(items, dict):
        items = record["items"] = {}
    items[item] = min(100000, _whole(items.get(item, 0), 0, 0, 100000) + quantity)
    record.setdefault("pity", {})[crate_id] = 0 if chosen in rare else misses + 1
    if operation is not None:
        operations[operation] = {"crate_id": crate_id, "item": item, "quantity": quantity, "forced": forced}
        # Keep recent Discord interaction IDs for retry protection without unbounded growth.
        while len(operations) > 200:
            operations.pop(next(iter(operations)))
    return item, quantity, forced
