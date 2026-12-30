"""Shared constants and snapshot readers for the public AI board.

Snapshots live under data/raw as <key>.json, written only by scripts.refresh
and read by scripts.build_page. Shape: {"rows": [...], "fetched": ISO8601} plus
optional "published" / "failed". No framework, no database, no keys here.

Contract: every row must carry string `org` and `name`, and each key must carry
its own field set below — read_snapshot() treats a file violating the contract
as absent. Skipping the org/name check renders the join columns as “—” across
the whole page with no error anywhere; keep new snapshot types in step with the
field map when adding one.
"""
import json
import re
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parents[1] / "data" / "raw"
RANKINGS = {"text": "文本", "chinese": "中文", "coding": "编程", "vision": "视觉", "agent": "智能体"}
PRICES = {"prices": "OpenRouter", "azure": "Azure Foundry"}
AA_BOARD = {"aa": "AA 榜"}
# Watched Chinese vendors on the AA board; the best-ranked model of each is pinned on page 1.
WATCHED = ("deepseek", "kimi", "qwen", "z.ai")
# Quick-search chips on the AA board; "china" filters to Chinese mainstream vendors.
AA_CHIPS = (("deepseek", "deepseek"), ("claude", "claude"), ("openai", "openai"),
            ("gemini", "gemini"), ("china", "china · 中国主流"))
CHINA_ORGS = {"deepseek", "kimi", "alibaba", "z.ai", "minimax", "tencent", "xiaomi"}
TOP = 20
# Arena organization -> OpenRouter namespace. Never join on a family name alone.
VENDORS = {
    "openai": "openai", "anthropic": "anthropic", "google": "google", "alibaba": "qwen",
    "moonshot": "moonshotai", "deepseek": "deepseek", "minimax": "minimax", "tencent": "tencent",
    "zai": "z-ai", "z-ai": "z-ai", "zhipu": "z-ai", "xai": "x-ai", "x-ai": "x-ai", "xiaomi": "xiaomi",
}
BRANDS = {
    "openai": "OpenAI", "minimax": "MiniMax", "deepseek": "DeepSeek", "moonshotai": "Moonshot AI",
    "moonshot": "Moonshot AI", "zai": "Z.ai", "z-ai": "Z.ai", "xai": "xAI", "x-ai": "xAI",
}


def model_id(organization, name):
    # Reasoning effort is a run setting, not a different base SKU. Keep other suffixes.
    name = re.sub(r" \((?:Low|Medium|High|xHigh|Max)\)$", "", name, flags=re.I)
    return VENDORS.get(organization.lower(), "") + "/" + name.lower().replace(" ", "-")


def read_snapshot(key):
    try:
        snapshot = json.loads((DIRECTORY / f"{key}.json").read_text(encoding="utf-8"))
        if not isinstance(snapshot, dict) or not isinstance(snapshot["rows"], list) or not snapshot["rows"]:
            return {}
        if key in RANKINGS:
            fields = ("name", "org", "rank", "samples", "score", "low", "high")
        elif key in AA_BOARD:
            fields = ("name", "org", "id", "intelligence", "speed", "input", "output")
        elif key == "orperf":
            fields = ("id", "name", "org", "throughput", "latency")
        else:
            fields = ("name", "org", "id", "input", "output", "featured")
        for row in snapshot["rows"]:
            if not isinstance(row, dict) or not all(field in row for field in fields):
                return {}
            if not isinstance(row["org"], str) or not isinstance(row["name"], str):
                return {}
        return snapshot
    except (OSError, ValueError, KeyError):
        return {}
