"""Refresh-side invariants ported from CC's tests_django/test_ai_board.py.

Run from the repo root: python3 -m unittest scripts.tests.test_refresh
"""
import os
import tempfile
import unittest
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from scripts import ai_board, refresh as collector


def arena_data(day, category="overall"):
    return {"rows": [{"row": {
        "leaderboard_publish_date": day, "category": category, "model_name": f"GPT-{i} (High)",
        "organization": "openai", "rank": float(i), "rating": 1500 - i, "rating_lower": 1450 - i,
        "rating_upper": 1550 - i, "vote_count": 1234.0,
    }} for i in range(ai_board.TOP, 0, -1)]}


class DownloadTests(unittest.TestCase):
    @patch.object(collector, "urlopen")
    def test_one_retry_for_slow_filter(self, urlopen):
        urlopen.side_effect = [TimeoutError, BytesIO(b'{"rows":[]}')]
        self.assertEqual(collector.download(collector.ARENA), {"rows": []})
        self.assertEqual(urlopen.call_count, 2)
        urlopen.reset_mock()
        urlopen.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            collector.download(collector.ARENA)
        self.assertEqual(urlopen.call_count, 2)


class RefreshTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch.object(ai_board, "DIRECTORY", Path(folder.name)))
        self.now = datetime.now(timezone.utc)
        self.day = self.now.date().isoformat()
        self.fetch = self.enterContext(patch.object(collector, "download", return_value=arena_data(self.day)))

    def test_refresh_stores_top_list_and_marks_failed_until_recovery(self):
        self.assertTrue(collector.refresh("text"))
        saved = ai_board.read_snapshot("text")
        self.assertEqual([r["rank"] for r in saved["rows"]], list(range(1, ai_board.TOP + 1)))
        invalid = arena_data(self.day)
        invalid["rows"][0]["row"]["rating"] = float("nan")
        duplicate = arena_data(self.day)
        duplicate["rows"][0]["row"]["rank"] = 1
        for bad in ({"rows": []}, invalid, duplicate, arena_data("2000-01-01")):
            self.fetch.return_value = bad
            self.assertFalse(collector.refresh("text"))
            self.assertTrue(ai_board.read_snapshot("text")["failed"])
        self.fetch.return_value = arena_data(self.day)
        self.assertTrue(collector.refresh("text"))
        self.assertNotIn("failed", ai_board.read_snapshot("text"))

    def test_category_and_agent_metric(self):
        self.fetch.return_value = arena_data(self.day, "chinese")
        self.assertTrue(collector.refresh("chinese"))
        self.assertIn("&config=text&", self.fetch.call_args.args[0])
        self.assertIn("chinese", self.fetch.call_args.args[0])
        self.fetch.return_value = arena_data(self.day)
        for item in self.fetch.return_value["rows"]:
            item["row"].update(score=0.1378, score_ci_lower=0.12, score_ci_upper=0.15, session_count=42)
        self.assertTrue(collector.refresh("agent"))
        row = ai_board.read_snapshot("agent")["rows"][0]
        self.assertEqual(row["score"], 0.1378)
        self.assertEqual(row["samples"], 42)

    def test_main_marks_only_failing_group_and_returns_failure(self):
        collector.save("prices", {"fetched": self.now.isoformat(), "rows": [
            {"id": "openai/seed", "name": "seed", "org": "openai", "featured": True, "input": "1", "output": "2"}]})
        with patch.object(collector, "openrouter", side_effect=TimeoutError), \
                patch.object(collector, "azure", return_value={"rows": [
                    {"id": "azure/example", "name": "example", "org": "azure", "featured": True,
                     "input": "1", "output": "5"}]}), \
                patch.object(collector, "orperf", return_value={"rows": [{"id": f"v/m{i}", "name": f"m{i}", "org": "v",
                                                                          "throughput": 10.0, "latency": 100.0}
                                                                         for i in range(25)]}), \
                patch.object(collector, "arena", return_value=collector.arena("text")):
            self.assertEqual(collector.main(), 1)
        self.assertTrue(ai_board.read_snapshot("prices")["failed"])
        self.assertTrue(ai_board.read_snapshot("azure")["rows"])
        self.assertTrue(ai_board.read_snapshot("orperf")["rows"])


class OpenRouterTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch.object(ai_board, "DIRECTORY", Path(folder.name)))
        self.now = datetime.now(timezone.utc)

    def model(self, sku, created=1):
        return {"created": created, "id": sku, "name": sku.split("/")[1],
                "architecture": {"output_modalities": ["text"]},
                "pricing": {"prompt": "0.000000015", "completion": "0.00000006"}}

    def test_paid_text_only_newest_per_line(self):
        data = [self.model(sku) for sku in ("openai/gpt-5", "anthropic/claude-opus-5", "google/gemini-3-pro",
                "openai/gpt-6-sol", "openai/gpt-6-luna", "minimax/minimax-m4", "z-ai/glm-5.4", "x-ai/grok-4",
                "qwen/qwen4-max", "tencent/hy4", "openai/gpt-7:free")]
        data[0]["benchmarks"] = {"artificial_analysis": {"intelligence_index": "60"}}  # non-int is ignored
        gpt6 = self.model("openai/gpt-6", 2)
        gpt6["benchmarks"] = {"artificial_analysis": {"intelligence_index": 60, "coding_index": None}}
        data.append(gpt6)
        data.append({**self.model("openai/gpt-8", 3), "architecture": {"output_modalities": ["text", "image"]}})
        with patch.object(collector, "download", return_value={"data": data}):
            rows = collector.openrouter()["rows"]
        self.assertEqual(len(rows), 11)
        self.assertEqual(rows[0]["id"], "openai/gpt-6")
        self.assertEqual(rows[0]["intelligence"], 60)
        self.assertIsNone(next(r for r in rows if r["id"] == "openai/gpt-5")["intelligence"])
        self.assertFalse(rows[-1]["featured"])
        with patch.object(collector, "download", return_value={"data": data, "total_count": len(data) + 1}):
            with self.assertRaises(ValueError):
                collector.openrouter()

    def test_merges_text_top10_and_attaches_observed_performance(self):
        skus = ["openai/gpt-6", "openai/gpt-6-sol", "openai/gpt-6-luna", "openai/gpt-5",
                "anthropic/claude-opus-5", "anthropic/claude-haiku-5", "google/gemini-3-pro",
                "google/gemini-3-flash", "minimax/minimax-m4", "z-ai/glm-5.4", "x-ai/grok-4",
                "qwen/qwen4-max", "tencent/hy4"]
        collector.save("text", {"fetched": self.now.isoformat(), "published": "2026-01-01", "rows": [
            {"name": "GPT-5 (High)", "org": "openai", "rank": 1, "samples": 1, "score": 1500, "low": 1400, "high": 1600},
        ] + [{"name": f"Fill {i}", "org": "acme", "rank": i, "samples": 1, "score": 1, "low": 0, "high": 2}
             for i in range(2, 11)]})
        collector.save("orperf", {"fetched": self.now.isoformat(), "rows": [
            {"id": "openai/gpt-6-20260101", "name": "GPT-6", "org": "openai", "throughput": 120.5, "latency": 800.0}]})
        with patch.object(collector, "download", return_value={"data": [self.model(sku) for sku in skus]}):
            rows = collector.openrouter()["rows"]
        by_id = {row["id"]: row for row in rows}
        self.assertIn("openai/gpt-5", [r["id"] for r in rows if r["featured"]])
        self.assertEqual(by_id["openai/gpt-6"]["or_speed"], 120.5)
        self.assertEqual(by_id["openai/gpt-6"]["or_latency"], 800.0)
        self.assertIsNone(by_id["openai/gpt-6-sol"]["or_speed"])

    def test_or_performance_join_matches_revisions_and_plain_ids(self):
        import re
        index = {}
        for rid in ("deepseek/deepseek-v4.1-flash-20260910", "deepseek/deepseek-v4.1-flash-20261214"):
            index.setdefault(re.sub(r"-\d{8}$", "", rid), []).append({"id": rid})
        self.assertEqual(
            collector._or_performance(index, "deepseek/deepseek-v4.1-flash-1214")["id"],
            "deepseek/deepseek-v4.1-flash-20261214")
        self.assertIsNone(collector._or_performance(index, "deepseek/deepseek-v4-pro-0813"))
        index.setdefault("openai/gpt-6", []).append({"id": "openai/gpt-6"})
        self.assertEqual(collector._or_performance(index, "openai/gpt-6")["id"], "openai/gpt-6")


class AzureTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch.object(ai_board, "DIRECTORY", Path(folder.name)))

    def test_requires_complete_matching_standard_pairs(self):
        def meter(v, side):
            return {"productName": "Azure OpenAI GPT6", "meterName": f"{v} astra ShortCo {side} Std Gl 1M Tokens",
                    "armRegionName": "eastus2", "currencyCode": "USD", "type": "Consumption", "unitOfMeasure": "1M",
                    "tierMinimumUnits": 0, "retailPrice": 8 if side == "Inp" else 40, "effectiveStartDate": "2025-01-01"}

        items = [meter(v, side) for v in ("6", "6.1", "6.2", "6.3", "6.4") for side in ("Inp", "Opt")]
        items.extend([meter("6.4", "Cd Inp"), meter("7", "Inp"), {**meter("7", "Opt"), "unitOfMeasure": "1K"}])
        with patch.object(collector, "download", return_value={"Items": items, "NextPageLink": None}):
            rows = collector.azure()["rows"]
        self.assertEqual(len(rows), 5)
        items.append({**meter("6.4", "Inp"), "retailPrice": 2})
        with patch.object(collector, "download", return_value={"Items": items, "NextPageLink": None}):
            with self.assertRaises(ValueError):
                collector.azure()


class AaTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch.object(ai_board, "DIRECTORY", Path(folder.name)))
        self.now = datetime.now(timezone.utc)

    def item(self, slug, intelligence=50, speed=100.0, inp=1.0, out=2.0):
        payload = {"slug": slug, "name": slug.title(), "model_creator": {"name": "TestVendor"},
                   "evaluations": {}, "performance_v3": {}, "pricing": {}}
        if intelligence is not None:
            payload["evaluations"]["artificial_analysis_intelligence_index"] = intelligence
        if speed is not None:
            payload["performance_v3"]["mean_output_tokens_per_second"] = speed
        if inp is not None:
            payload["pricing"]["price_1m_input_tokens"] = inp
        if out is not None:
            payload["pricing"]["price_1m_output_tokens"] = out
        return payload

    def test_aa_paginates_dedupes_and_requires_key(self):
        pages = {"1": {"data": [self.item("m/one", 55), self.item("m/two", None), self.item("m/one", 99)]},
                 "2": {"data": [self.item("m/three", 40, speed=None, inp=None, out=None)]}}
        calls = []

        def fake_download(url, headers=None):
            self.assertEqual(headers, {"x-api-key": "test-key"})
            calls.append(url.rsplit("page=", 1)[1])
            return pages[calls[-1]]

        with patch.dict(os.environ, {"AA_API_KEY": "test-key"}):
            with patch.object(collector, "download", side_effect=fake_download):
                snapshot = collector.aa()
        self.assertEqual(calls, ["1", "2"])
        rows = {row["id"]: row for row in snapshot["rows"]}
        self.assertEqual(set(rows), {"m/one", "m/two", "m/three"})
        self.assertEqual(rows["m/one"]["intelligence"], 55)
        self.assertEqual(rows["m/one"]["input"], "1")
        self.assertIsNone(rows["m/two"]["intelligence"])
        self.assertIsNone(rows["m/three"]["speed"])
        with patch.dict(os.environ, {"AA_API_KEY": ""}):
            with self.assertRaises(LookupError):
                collector.aa()


class OrPerfTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch.object(ai_board, "DIRECTORY", Path(folder.name)))

    def test_fetch_filters_bad_rows_and_requires_rows(self):
        items = [{"id": f"vendor/model-{i}-2026120{i % 9 + 1}", "name": f"M{i}",
                  "p50_throughput": 10.0 + i, "p50_latency": 100 + i} for i in range(25)]
        items.append({"id": "vendor/bad", "name": "Bad", "p50_throughput": None, "p50_latency": 5})
        with patch.object(collector, "download", return_value={"data": items}):
            rows = collector.orperf()["rows"]
        self.assertEqual(len(rows), 25)
        self.assertEqual(rows[0]["throughput"], 10.0)
        with patch.object(collector, "download", return_value={"data": items[:5]}):
            with self.assertRaises(ValueError):
                collector.orperf()


if __name__ == "__main__":
    unittest.main()
