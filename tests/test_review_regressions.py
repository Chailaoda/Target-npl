import copy
import json
from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from content_screening.db_access import provision_legacy
from content_screening.normalization import normalize
from content_screening.rules_v2 import load_policy, local_analyze, apply_decision
from content_screening import workflow


class ReviewRegressions(unittest.TestCase):
    def setUp(self):
        self.policy = load_policy(Path(__file__).resolve().parents[1] / 'profiles/default.json')

    def decide(self, text):
        record = normalize({'platform': 'douyin', 'content_id': 'fixture', 'text': text})
        return apply_decision(local_analyze(record, self.policy), record, self.policy)

    def test_negation_object_and_real_cancellation(self):
        for text in ('示例活动不想一个人去，找搭子一起打球', '不想再一个人打示例活动，找搭子一起', '示例活动找搭子，不想被黄牛骗'):
            with self.subTest(text=text):
                self.assertTrue(self.decide(text)['accepted'])
        for text in ('示例活动找搭子，算了不去了', '示例活动找搭子，不想去了', '示例活动找搭子，退票去不了'):
            with self.subTest(text=text):
                self.assertFalse(self.decide(text)['accepted'])

    def test_main_workflow_accepts_101_and_500_without_network(self):
        for budget in (101, 500):
            with self.subTest(budget=budget), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                source = root / 'raw.jsonl'
                source.write_text(json.dumps({'platform': 'douyin', 'content_id': 'fixture', 'text': '示例活动找搭子'}), encoding='utf-8')
                policy = root / 'policy.json'
                policy.write_text(json.dumps(self.policy), encoding='utf-8')
                with patch('content_screening.connectors.load_connection', return_value={'ark': {'model': 'fixture', 'base_url': 'fixture'}}):
                    result = workflow.run(source, policy, root / 'db.sqlite3', root / 'output', mode='ark', max_calls=budget,
                                          analyzer=lambda record, context: local_analyze(record, self.policy, context))
                self.assertEqual(result['status'], 'completed')
                self.assertEqual(result['api_calls'], 1)


class PendingQueueTotal(unittest.TestCase):
    """The queue reports its real size, not the size of the current page."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.job_id = "a" * 28 + "abcd"
        self.db_path = Path(self.temp.name) / "queue.sqlite3"
        provision_legacy(self.db_path)
        with closing(sqlite3.connect(self.db_path)) as db, db:
            for index in range(60):
                source_hash = f"source-{index:03d}"
                analysis_key = f"analysis{index:024d}"[:32]
                db.execute("INSERT INTO v2_sources VALUES (?,?,?)",
                           (source_hash, f"key-{index}", json.dumps({"platform": "douyin", "content_id": str(index),
                                                                    "text": f"示例活动找搭子 {index}"},
                                                                   ensure_ascii=False)))
                db.execute("INSERT INTO v2_analyses VALUES (?,?,?,?,?,?)",
                           (analysis_key, source_hash, "policy", "{}",
                            json.dumps({"score": 70, "stance": "positive", "intent": "seeking_company"},
                                       ensure_ascii=False), "2026-01-01T00:00:00+00:00"))
                db.execute("INSERT INTO v2_tasks(job_id, source_hash, analysis_key, status) VALUES (?,?,?,?)",
                           (self.job_id, source_hash, analysis_key, "needs_review"))

    def test_total_counts_the_whole_queue_not_the_page(self):
        page = workflow.pending_reviews(self.db_path, limit=50)
        self.assertEqual(len(page["items"]), 50)
        self.assertEqual(page["total"], 60, "总数必须来自 COUNT(*)，不能被 LIMIT 截断")

    def test_run_filter_applies_to_the_total_too(self):
        page = workflow.pending_reviews(self.db_path, run_id=self.job_id, limit=10)
        self.assertEqual(len(page["items"]), 10)
        self.assertEqual(page["total"], 60)
        other = workflow.pending_reviews(self.db_path, run_id="f" * 32, limit=10)
        self.assertEqual(other["total"], 0)


if __name__ == '__main__':
    unittest.main()
