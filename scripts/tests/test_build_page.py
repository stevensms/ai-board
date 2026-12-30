"""Build-side invariants ported from CC's tests_django/test_ai_board.py.

Run from the repo root: python3 -m unittest scripts.tests.test_build_page
"""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from scripts import ai_board, build_page, refresh as collector


def quote(sku, inp, out, intelligence=None):
    return {"id": sku, "name": sku.partition("/")[2], "org": sku.partition("/")[0],
            "input": inp, "output": out, "featured": True, "intelligence": intelligence}


def ranking_row(i, org="openai", name=None, samples=1234):
    return {"name": name or f"GPT-{i} (High)", "org": org, "rank": i, "samples": samples,
            "score": 1500.5 - i, "low": 1450.0 - i, "high": 1550.0 - i}


class BuildPageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch.object(ai_board, "DIRECTORY", Path(folder.name)))
        self.now = datetime.now(timezone.utc)

    def save(self, key, rows, **extra):
        extra.setdefault("published", self.now.date().isoformat())
        collector.save(key, {"fetched": self.now.isoformat(), "rows": rows, **extra})

    def test_money_and_model_id(self):
        self.assertEqual(build_page._money(Decimal("10")), "10.00")
        self.assertEqual(build_page._money(Decimal("0.015")), "0.015")
        self.assertEqual(build_page._money(Decimal("5")), "5.00")
        self.assertEqual(build_page._money(Decimal("0.1")), "0.10")
        self.assertEqual(ai_board.model_id("zai", "GLM-5.3 (Max)"), "z-ai/glm-5.3")
        self.assertNotEqual(ai_board.model_id("openai", "GPT-1 (Preview)"), "openai/gpt-1")

    def test_ranking_sheet_joins_prices_and_formats(self):
        self.save("prices", [quote("openai/gpt-1", "10", "20", 42), quote("acme/other", "0.5", "2")])
        self.save("text", [ranking_row(1), ranking_row(2, org="acme")])
        doc = build_page.build()
        rows = doc["boards"]["text"]["rows"]
        first, second = rows[0], rows[1]
        self.assertEqual(first["org"], "OpenAI")
        self.assertEqual((first["input"], first["output"], first["intelligence"]), ("10.00", "20.00", 42))
        self.assertEqual(first["score"], "1499.5")
        self.assertEqual(first["samples"], "1,234")
        self.assertTrue(all(k in first for k in ("low_pos", "score_pos", "high_pos")))
        self.assertEqual(second["org"], "Acme")
        self.assertIsNone(second["input"])
        self.assertEqual(doc["boards"]["text"]["scale_min"], "1448.0")
        self.assertEqual(doc["boards"]["text"]["scale_max"], "1549.0")

    def test_agent_rows_use_three_decimals(self):
        row = {"name": "Agent A", "org": "openai", "rank": 1, "samples": 42,
               "score": 0.1378, "low": 0.12, "high": 0.15}
        self.save("agent", [row])
        doc = build_page.build()
        self.assertEqual(doc["boards"]["agent"]["rows"][0]["score"], "0.138")

    def test_pricing_sheet_featured_only_with_observed_columns(self):
        self.save("prices", [
            {**quote("openai/gpt-1", "0.015", "0.06"), "or_speed": 91.0, "or_latency": 1587.0},
            quote("openai/gpt-2", "10", "20"),
            {**quote("openai/gpt-3", "5", "10"), "featured": False},
        ])
        doc = build_page.build()
        rows = {row["id"]: row for row in doc["boards"]["prices"]["rows"]}
        self.assertEqual(set(rows), {"openai/gpt-1", "openai/gpt-2"})
        self.assertEqual(rows["openai/gpt-1"]["cost"], "0.0027")
        self.assertEqual(rows["openai/gpt-1"]["or_speed"], "91")
        self.assertEqual(rows["openai/gpt-1"]["or_latency"], "1.59")
        self.assertIsNone(rows["openai/gpt-2"]["or_speed"])

    def test_aa_ranks_and_watch_rows(self):
        rows = [{"id": "m/top", "name": "Top Model", "org": "OpenAI", "intelligence": 99, "speed": 99.0,
                 "input": "1", "output": "2"}]
        rows += [{"id": f"m/f{i}", "name": f"Filler {i}", "org": "Other", "intelligence": 98 - i,
                  "speed": float(i), "input": "1", "output": "2"} for i in range(22)]
        rows += [
            {"id": "m/ds", "name": "DeepSeek V9", "org": "DeepSeek", "intelligence": 40, "speed": 50.0,
             "input": "0.1", "output": "0.2"},
            {"id": "m/kimi", "name": "Kimi K9 (Max)", "org": "Kimi", "intelligence": 44, "speed": 60.0,
             "input": "0.3", "output": "0.4"},
            {"id": "m/kimi2", "name": "Kimi K8 (Low)", "org": "Kimi", "intelligence": 30, "speed": 61.0,
             "input": "0.3", "output": "0.4"},
            {"id": "m/qw", "name": "Qwen9 Max", "org": "Alibaba", "intelligence": 45, "speed": 70.0,
             "input": "0.5", "output": "0.6"},
            {"id": "m/glm", "name": "GLM-9 (Max)", "org": "Z.ai", "intelligence": 38, "speed": 80.0,
             "input": "0.7", "output": "0.8"},
            {"id": "m/none", "name": "Unrated", "org": "Other", "intelligence": None, "speed": None,
             "input": None, "output": None},
        ]
        self.save("aa", rows)
        doc = build_page.build()
        aa = doc["boards"]["aa"]
        ranks = {r["id"]: r["rank"] for r in aa["rows"]}
        self.assertEqual(ranks["m/top"], 1)
        self.assertIsNone(ranks["m/none"])
        watch = {row["id"]: row for row in aa["watch"]}
        self.assertEqual(list(watch), ["m/ds", "m/kimi", "m/qw", "m/glm"])
        self.assertEqual(watch["m/qw"]["rank"], 24)
        self.assertEqual(watch["m/kimi"]["rank"], 25)
        self.assertEqual(watch["m/ds"]["rank"], 26)
        self.assertEqual(watch["m/glm"]["rank"], 27)
        self.assertEqual(watch["m/ds"]["speed"], "50.0")
        self.assertNotIn("m/kimi2", watch)

    def test_statuses_flag_stale_and_failed(self):
        self.save("text", [ranking_row(1)], published=self.now.date().isoformat())
        doc = build_page.build()
        self.assertFalse(doc["boards"]["text"]["ranking"]["stale"])
        self.save("text", [ranking_row(1)], published=self.now.date().isoformat(),
                  fetched=(self.now - timedelta(days=2)).isoformat())
        doc = build_page.build()
        self.assertTrue(doc["boards"]["text"]["ranking"]["stale"])
        self.save("text", [ranking_row(1)], published=(self.now.date() - timedelta(days=8)).isoformat())
        doc = build_page.build()
        self.assertTrue(doc["boards"]["text"]["ranking"]["stale"])
        self.save("text", [ranking_row(1)], published=self.now.date().isoformat(), failed=True)
        doc = build_page.build()
        self.assertTrue(doc["boards"]["text"]["ranking"]["stale"])

    def test_empty_snapshots_degrade_to_empty_boards(self):
        doc = build_page.build()
        for key in ("text", "chinese", "coding", "vision", "agent", "prices", "azure", "aa"):
            self.assertEqual(doc["boards"][key]["rows"], [])
        self.assertEqual(doc["boards"]["aa"]["watch"], [])
        self.assertEqual(len(doc["tabs"]), 6)
        self.assertEqual(len(doc["chips"]), 5)


if __name__ == "__main__":
    unittest.main()
