"""Refresh the public board snapshots: python -m scripts.refresh (stdlib only).

Writes data/raw/<key>.json (atomic replace). AA_API_KEY is optional: without it
the aa group is skipped and every other group still runs. Any group failing
marks that group failed and keeps its previous data — the others are unaffected,
and the process exits 1 so the caller can flag the run.
"""
import json
import math
import os
import re
import tempfile
from datetime import date, datetime, timezone
from decimal import Decimal
from urllib.parse import quote
from urllib.request import Request, urlopen

from scripts import ai_board as board

ARENA = "https://datasets-server.huggingface.co/"
OPENROUTER = "https://openrouter.ai/api/v1/models"
AZURE = "https://prices.azure.com/api/retail/prices?$filter=" + quote(
    "serviceName eq 'Foundry Models' and armRegionName eq 'eastus2' and contains(meterName, 'Gl 1M Tokens')"
)
# Observed performance (public JSON, no key): p50 throughput (tok/s) and latency (ms).
ORPERF = "https://openrouter.ai/api/frontend/v1/public/stats/rankings/performance"
# Pick the newest paid text SKU in each line, not the first models in API order.
LINES = {
    "openai": (r"gpt-[\d.]+(?:-astra)?", r"gpt-[\d.]+-sol", r"gpt-[\d.]+-(?:luna|mini)"),
    "anthropic": (r"claude-opus-.+", r"claude-sonnet-.+", r"claude-fable-.+", r"claude-haiku-.+"),
    "google": (r"gemini-.*(?:pro|carbon|argon|neon|helium|hydrogen)", r"gemini-.*flash"),
    "deepseek": (r"deepseek-.*pro(?:-\d+)?", r"deepseek-.*flash(?:-\d+)?",),
    "moonshotai": (r"kimi-.*pro", r"kimi-.*flash"), "qwen": (r"qwen.*max", r"qwen.*flash"),
    "z-ai": (r"glm-[\d.]+",), "minimax": (r"minimax-m[\d.]+",), "tencent": (r"hy[\d.]+(?:-flash)?",),
    "x-ai": (r"grok-[\d.]+",), "xiaomi": (r"mimo-.*pro",),
}


def download(url, headers=None):
    req = Request(url, headers={"Accept": "application/json", "User-Agent": "Sheng-Model-Board/1.0", **(headers or {})})
    limit = 6 * 1024 * 1024
    # A cold Arena category filter can time out while HF prepares the result.
    for attempt in range(2):
        try:
            with urlopen(req, timeout=40) as response:
                data = response.read(limit + 1)
            break
        except TimeoutError:
            if attempt:
                raise
    if len(data) > limit:
        raise ValueError("oversized response")
    return json.loads(data)


def text(value):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= 130:
        raise ValueError("invalid name")
    return value.strip()


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("invalid metric")
    return value


def arena(key):
    category = key if key in ("chinese", "coding") else "overall"
    config = key if category == "overall" else "text"
    endpoint = "rows" if category == "overall" else "filter"
    url = (f"{ARENA}{endpoint}?dataset=lmarena-ai%2Fleaderboard-dataset&config={config}"
           f"&split=latest&offset=0&length={board.TOP}")
    if endpoint == "filter":
        url += "&where=" + quote(f'"category"=\'{category}\'')
    rows, dates = [], set()
    for item in download(url)["rows"]:
        row = item["row"]
        if item.get("truncated_cells") or row["category"] != category:
            raise ValueError("wrong category or incomplete row")
        dates.add(date.fromisoformat(row["leaderboard_publish_date"]))
        if key == "agent":
            score, low, high, samples = "score", "score_ci_lower", "score_ci_upper", "session_count"
        else:
            score, low, high, samples = "rating", "rating_lower", "rating_upper", "vote_count"
        count = number(row[samples])
        if not number(row[low]) <= number(row[score]) <= number(row[high]) or count < 0 or int(count) != count:
            raise ValueError("invalid score interval or sample count")
        rows.append({
            "name": text(row["model_name"]), "org": text(row["organization"]), "rank": number(row["rank"]),
            "score": row[score], "low": row[low], "high": row[high], "samples": int(count),
        })
    rows.sort(key=lambda r: r["rank"])
    if ([r["rank"] for r in rows] != list(range(1, board.TOP + 1)) or len(dates) != 1
            or len({r["name"] for r in rows}) != board.TOP):
        raise ValueError("incomplete or inconsistent top list")
    for row in rows:
        row["rank"] = int(row["rank"])
    published = dates.pop()
    if published > datetime.now(timezone.utc).date():
        raise ValueError("future publication")
    return {"published": published.isoformat(), "rows": rows}


def rate(value, multiplier=1):
    if not re.fullmatch(r"\d{1,6}(?:\.\d{1,15})?", str(value)):
        raise ValueError("invalid price")
    return str(Decimal(str(value)) * multiplier)


def _or_performance(index, sku):
    # Join observed-performance rows onto catalog SKUs across date-suffix styles.
    for candidate in dict.fromkeys((sku, re.sub(r"-\d{8}$", "", sku), re.sub(r"-\d{4}$", "", sku))):
        entries = index.get(candidate)
        if not entries:
            continue
        revision = re.search(r"-(\d{4})$", sku)
        if revision:
            preferred = [row for row in entries if row["id"].endswith(revision.group(1))]
            if preferred:
                return preferred[0]
        return max(entries, key=lambda row: row["id"])
    return None


def openrouter():
    payload = download(OPENROUTER)
    data = payload["data"]
    if payload.get("links", {}).get("next") or len(data) != payload.get("total_count", len(data)):
        raise ValueError("partial catalog")
    rates = {}
    for model in sorted(data, key=lambda m: m["created"], reverse=True):
        sku = text(model["id"])
        if (sku.partition("/")[0] not in LINES or ":" in sku
                or model["architecture"]["output_modalities"] != ["text"]):
            continue
        price = model["pricing"]
        if sku in rates:
            raise ValueError("duplicate price")
        aa = (model.get("benchmarks") or {}).get("artificial_analysis") or {}
        intelligence = aa.get("intelligence_index")
        if type(intelligence) is not int:
            intelligence = None
        rates[sku] = {
            "id": sku, "name": text(model["name"].split(": ", 1)[-1]), "org": sku.split("/")[0],
            "input": rate(price["prompt"], 10**6), "output": rate(price["completion"], 10**6),
            "featured": False, "intelligence": intelligence,
        }
    performance = {}
    for row in board.read_snapshot("orperf").get("rows", []):
        performance.setdefault(re.sub(r"-\d{8}$", "", row["id"]), []).append(row)
    for row in rates.values():
        observed = _or_performance(performance, row["id"]) if performance else None
        row["or_speed"] = observed["throughput"] if observed else None
        row["or_latency"] = observed["latency"] if observed else None
    featured = []
    for vendor, lines in LINES.items():
        for line in lines:
            for sku, row in rates.items():
                if re.fullmatch(f"{vendor}/{line}", sku) and Decimal(row["input"]) > 0 and Decimal(row["output"]) > 0:
                    row["featured"] = True
                    featured.append(row)
                    break
    for entry in board.read_snapshot("text").get("rows", [])[:10]:
        row = rates.get(board.model_id(entry["org"], entry["name"]))
        if row is not None and not row["featured"] and Decimal(row["input"]) > 0 and Decimal(row["output"]) > 0:
            row["featured"] = True
            featured.append(row)
    if len(featured) < 10 or not {"openai", "anthropic", "google"} <= {r["org"] for r in featured}:
        raise ValueError("insufficient model coverage")
    return {"rows": featured + [row for row in rates.values() if not row["featured"]]}


# Strict allowlist: no batch, cached tokens, fine tuning, long context or Data Zone meters.
GPT = re.compile(r"(\d(?:\.\d+)?|61)[- ](astra|sol|terra|luna) (?:ShortCo|ShCo) (Inp|Opt) Std Gl 1M Tokens", re.I)
BASETEN = re.compile(r"(Kimi K[\d.]+|GLM [\d.]+(?: Flash)?|V4\.1 Flash1017) (Inp|Opt) Gl 1M Tokens", re.I)


def azure():
    pairs = {}
    for skip in range(0, 5000, 1000):
        page = download(AZURE + (f"&$skip={skip}" if skip else ""))
        for item in page["Items"]:
            if (item["armRegionName"] != "eastus2" or item["currencyCode"] != "USD" or item["type"] != "Consumption"
                    or item["unitOfMeasure"] != "1M" or item["tierMinimumUnits"] != 0
                    or date.fromisoformat(item["effectiveStartDate"][:10]) > datetime.now(timezone.utc).date()):
                continue
            product, meter = item["productName"], item["meterName"]
            if product.startswith("Azure OpenAI GPT") and (match := GPT.fullmatch(meter)):
                version, family, side = match.groups()
                name = f"GPT-{'6.1' if version == '61' else version} {family.title()}"
                vendor = "Azure OpenAI"
            elif product == "Azure Baseten Models" and (match := BASETEN.fullmatch(meter)):
                name, side = match.groups()
                name = name.replace("V4.1 Flash1017", "DeepSeek V4.1 Flash 1017")
                vendor = "Azure Baseten"
            else:
                continue
            pair = pairs.setdefault((vendor, name), {})
            field = "input" if side.lower() == "inp" else "output"
            value = rate(item["retailPrice"])
            if field in pair and pair[field] != value:
                raise ValueError("ambiguous meter")
            pair[field] = value
        if not page["NextPageLink"]:
            break
        if len(page["Items"]) != 1000:
            raise ValueError("unexpected page size")
    else:
        raise ValueError("too many pages")
    rows = [{"id": f"{vendor}/{name}", "name": name, "org": vendor, "featured": True, **pair}
            for (vendor, name), pair in sorted(pairs.items(), reverse=True) if len(pair) == 2]
    if len(rows) < 5:
        raise ValueError("too few complete meter pairs")
    return {"rows": rows}


AA_API = "https://artificialanalysis.ai/api/v2/language/models/free"


def _aa_price(value):
    if value is None:
        return None
    if type(value) in (int, float):
        if value != value:  # NaN
            return None
        value = f"{value:.15f}".rstrip("0").rstrip(".") or "0"
    return rate(value, 1)


def _aa_row(item):
    evaluations = item.get("evaluations") or {}
    intelligence = evaluations.get("artificial_analysis_intelligence_index")
    if type(intelligence) is not int:
        intelligence = None
    speed = (item.get("performance_v3") or {}).get("mean_output_tokens_per_second")
    if type(speed) not in (int, float) or speed != speed:
        speed = None
    pricing = item.get("pricing") or {}
    return {
        "id": text(item["slug"]),
        "name": text(item["name"]),
        "org": text((item.get("model_creator") or {}).get("name") or "未知厂商"),
        "intelligence": intelligence,
        "speed": float(speed) if speed is not None else None,
        "input": _aa_price(pricing.get("price_1m_input_tokens")),
        "output": _aa_price(pricing.get("price_1m_output_tokens")),
    }


def aa():
    """Artificial Analysis free-tier language model list (no key -> LookupError)."""
    key = os.environ.get("AA_API_KEY", "").strip()
    if not key:
        raise LookupError("AA_API_KEY not configured")
    rows, page, size = {}, 1, None
    while page <= 10:
        payload = download(f"{AA_API}?page={page}", headers={"x-api-key": key})
        data = payload.get("data")
        if not isinstance(data, list):
            raise ValueError("missing data list")
        if not data:
            break
        size = size or len(data)
        for item in data:
            row = _aa_row(item)
            rows.setdefault(row["id"], row)
        pagination = payload.get("pagination") or {}
        total_pages = pagination.get("total_pages")
        if isinstance(total_pages, int) and page >= total_pages:
            break
        if len(data) < size:
            break
        page += 1
    else:
        raise ValueError("pagination overrun")
    if not rows:
        raise ValueError("empty catalog")
    return {"rows": list(rows.values())}


def orperf():
    """OpenRouter observed p50 throughput (tok/s) and latency (ms) per model."""
    payload = download(ORPERF)
    data = payload.get("data")
    if not isinstance(data, list):
        raise ValueError("missing data list")
    rows, seen = [], set()
    for item in data:
        try:
            row = {"id": text(item["id"]), "name": text(item["name"]),
                   "org": text(item.get("author") or "unknown"),
                   "throughput": number(item["p50_throughput"]), "latency": number(item["p50_latency"])}
        except (KeyError, TypeError, ValueError):
            continue
        if row["throughput"] <= 0 or row["latency"] <= 0 or row["id"] in seen:
            continue
        seen.add(row["id"])
        rows.append(row)
    if len(rows) < 20:
        raise ValueError("too few performance rows")
    return {"rows": rows}


def save(key, snapshot):
    board.DIRECTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, path = tempfile.mkstemp(dir=board.DIRECTORY)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp:
            json.dump(snapshot, tmp, allow_nan=False, ensure_ascii=False)
        os.replace(path, board.DIRECTORY / f"{key}.json")
    finally:
        if os.path.exists(path):
            os.unlink(path)


def refresh(key):
    previous = board.read_snapshot(key)
    try:
        if key in board.RANKINGS:
            snapshot = arena(key)
            if snapshot["published"] < previous.get("published", ""):
                raise ValueError("older publication")
        elif key == "aa":
            snapshot = aa()
        elif key == "orperf":
            snapshot = orperf()
        else:
            snapshot = openrouter() if key == "prices" else azure()
        snapshot["fetched"] = datetime.now(timezone.utc).isoformat()
        save(key, snapshot)
    except Exception as exc:  # An unavailable source must not block the other boards.
        print(f"{key}: failed ({type(exc).__name__})", flush=True)
        if previous and not previous.get("failed"):
            try:
                save(key, {**previous, "failed": True})
            except OSError as error:
                print(f"{key}: could not mark stale ({type(error).__name__})", flush=True)
        return False
    print(f"{key}: {len(snapshot['rows'])} rows {snapshot.get('published', '')}", flush=True)
    return True


def main():
    keys = [*board.RANKINGS, "orperf", *board.PRICES]
    if os.environ.get("AA_API_KEY", "").strip():
        keys.append("aa")
    else:
        print("aa: skipped (AA_API_KEY not configured)", flush=True)
    results = [refresh(key) for key in keys]
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
