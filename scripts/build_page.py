"""Build data/board.json — the single file the static page renders.

python -m scripts.build_page (stdlib only). All value formatting, ranks,
range-bar positions and freshness flags are decided here, so the browser only
sorts, filters and paginates what this step emits. A missing or contract-
breaking snapshot degrades to an empty board; this step still succeeds.
"""
import json
import os
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from scripts import ai_board as board

OUT = board.DIRECTORY.parent / "board.json"
BEIJING = ZoneInfo("Asia/Shanghai")


def _status(key, snapshot):
    now = datetime.now(timezone.utc)
    fetched = datetime.fromisoformat(snapshot["fetched"])
    stale = now - fetched > timedelta(hours=36)
    if key in board.RANKINGS:
        published = date.fromisoformat(snapshot["published"])
        stale |= now.date() - published > timedelta(days=7)
    return {
        "time": fetched.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M"),
        "published": snapshot.get("published"),
        "stale": stale or snapshot.get("failed", False),
    }


def _money(amount):
    # Preserve small fractions of a dollar, without scientific notation.
    whole, _, fraction = format(amount, "f").partition(".")
    return whole + "." + fraction.rstrip("0").ljust(2, "0")


def _aa_format(row):
    row["input"] = _money(Decimal(row["input"])) if row.get("input") is not None else None
    row["output"] = _money(Decimal(row["output"])) if row.get("output") is not None else None
    row["speed"] = f"{row['speed']:.1f}" if row.get("speed") is not None else None


def _rates(snapshot):
    rates = {}
    for row in snapshot.get("rows", []):
        inp, out = Decimal(row["input"]), Decimal(row["output"])
        rates[row["id"]] = {
            **row, "input": _money(inp), "output": _money(out), "cost": _money(inp / 10 + out / 50),
            "intelligence": row.get("intelligence"),
        }
    return rates


def _ranked_rows(snapshot, rates, agent):
    rows = snapshot["rows"]
    low, high = min(r["low"] for r in rows), max(r["high"] for r in rows)
    span = high - low or 1
    for row in rows:
        rate = rates.get(board.model_id(row["org"], row["name"]), {})
        row.update(input=rate.get("input"), output=rate.get("output"), intelligence=rate.get("intelligence"))
        for field in ("low", "score", "high"):
            row[field + "_pos"] = f"{(row[field] - low) / span * 100:.3f}"
            row[field] = f"{row[field]:.3f}" if agent else f"{row[field]:.1f}"
        row["samples"] = f"{row['samples']:,}"
    return rows


def _brand(row):
    org = row["org"]
    row["org"] = board.BRANDS.get(org, org.capitalize() if org.islower() else org)


def _prices_meta():
    data = board.read_snapshot("prices")
    prices, rates = {}, {}
    try:
        prices = _status("prices", data)
        rates = _rates(data)
    except (KeyError, TypeError, ValueError, InvalidOperation):
        rates, prices = {}, {}
    return rates, prices


def _ranking_sheet(key, rates, prices_meta):
    data = board.read_snapshot(key)
    ranking, rows = {}, []
    try:
        ranking = _status(key, data)
        rows = _ranked_rows(data, rates, key == "agent")
    except (KeyError, TypeError, ValueError):
        ranking, rows = {}, []
    for row in rows:
        _brand(row)
    scale_min = min((r["low"] for r in rows), key=float) if rows else None
    scale_max = max((r["high"] for r in rows), key=float) if rows else None
    return {"rows": rows, "ranking": ranking, "prices": prices_meta,
            "label": board.RANKINGS[key], "channel": board.PRICES["prices"], "pricing": False,
            "scale_min": scale_min, "scale_max": scale_max}


def _pricing_sheet(key):
    data = board.read_snapshot(key)
    prices, rows = {}, []
    try:
        prices = _status(key, data)
        rates = _rates(data)
        rows = [row for row in rates.values() if row["featured"]]
        for row in rows:
            _brand(row)
            row["or_speed"] = f"{row['or_speed']:.0f}" if row.get("or_speed") is not None else None
            row["or_latency"] = f"{row['or_latency'] / 1000:.2f}" if row.get("or_latency") is not None else None
    except (KeyError, TypeError, ValueError, InvalidOperation):
        prices, rows = {}, []
    return {"rows": rows, "prices": prices, "ranking": {},
            "label": board.PRICES[key], "channel": board.PRICES[key], "pricing": True}


def _aa_sheet():
    data = board.read_snapshot("aa")
    rows, ranking = [], {}
    try:
        ranking = _status("aa", data)
        rows = [dict(row) for row in data["rows"]]
    except (KeyError, TypeError, ValueError):
        rows, ranking = [], {}
    for position, row in enumerate(
            sorted((r for r in rows if r.get("intelligence") is not None), key=lambda r: -r["intelligence"]), 1):
        row["rank"] = position
    for row in rows:
        row.setdefault("rank", None)
    watched = []
    for key in board.WATCHED:
        candidates = [r for r in rows if r["rank"] is not None and key in f"{r['name']} {r['org']}".lower()]
        if candidates:
            watched.append(min(candidates, key=lambda r: r["rank"]))
    watch = []
    for row in watched:
        row = dict(row)
        _aa_format(row)
        watch.append(row)
    for row in rows:
        _aa_format(row)
    return {"rows": rows, "watch": watch, "ranking": ranking, "label": board.AA_BOARD["aa"], "aa": True}


def build():
    rates, prices_meta = _prices_meta()
    boards = {}
    for key in board.RANKINGS:
        boards[key] = _ranking_sheet(key, rates, prices_meta)
    for key in board.PRICES:
        boards[key] = _pricing_sheet(key)
    boards["aa"] = _aa_sheet()
    return {
        "generated": datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M"),
        "top": board.TOP,
        "tabs": [[key, board.RANKINGS[key]] for key in board.RANKINGS]
                + [[key, board.AA_BOARD[key]] for key in board.AA_BOARD],
        "price_tabs": [[key, board.PRICES[key]] for key in board.PRICES],
        "chips": [list(chip) for chip in board.AA_CHIPS],
        "china_orgs": sorted(board.CHINA_ORGS),
        "boards": boards,
    }


def main():
    document = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fd, path = tempfile.mkstemp(dir=OUT.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp:
            json.dump(document, tmp, allow_nan=False, ensure_ascii=False)
        os.replace(path, OUT)
    finally:
        if os.path.exists(path):
            os.unlink(path)
    for key, sheet in document["boards"].items():
        print(f"{key}: {len(sheet['rows'])} page rows", flush=True)
    print(f"board.json: {OUT.stat().st_size} bytes", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
