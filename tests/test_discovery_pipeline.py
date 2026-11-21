"""Unit coverage for the discovery modules (WP5/WP6) and the two workers.

These modules shipped without tests, which is how a query that builds
``IN ()`` with an empty candidate set survived: nothing ever exercised the
"confirmed seeds but no new candidates" branch. Every test here drives the
production entry point against a real SQLite store in a private state root.
"""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from content_screening import analyzer_worker, content_queue, dedup, discovery_dashboard
from content_screening import feedback_loop, graph_explorer, orchestrator, profile_refresh
from content_screening import scheduler as scheduler_module
from content_screening import similarity_finder, social_signal, status_report, thread_miner
from content_screening.analyzer_worker import AnalyzerWorker
from content_screening.candidate_pool import CandidatePool
from content_screening.db_access import provision_legacy
from content_screening.interests.scoring import define_topic
from content_screening.orchestrator import Orchestrator
from content_screening.runtime_context import (
    RuntimeContext, RuntimeErrorBase, clear_context, set_context,
)
from content_screening.scheduler import Scheduler

ROOT = Path(__file__).resolve().parents[1]
JOB_ID = "a" * 28 + "abcd"


class DiscoveryFixture:
    """A private state root with the full migrated store and a bound context."""

    def __init__(self):
        (ROOT / "tmp").mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / "tmp", ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        (self.root / "profiles").mkdir(parents=True)
        (self.root / "config").mkdir(parents=True)
        (self.root / "profiles/default.json").write_bytes((ROOT / "examples/policy.example.json").read_bytes())
        (self.root / "config/collection.json").write_bytes((ROOT / "examples/collection.example.json").read_bytes())
        self.db_path = self.root / "data/festival.sqlite3"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        provision_legacy(self.db_path)
        self.context = RuntimeContext(
            self.root / "deployment.json", ROOT, self.root,
            {"test_isolated": True, "database": {"relative_path": "data/festival.sqlite3"}})
        set_context(self.context)

    def close(self):
        clear_context()
        self.tmp.cleanup()

    # --- writes -------------------------------------------------------
    def db(self):
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        return connection

    def execute(self, statement, params=()):
        with closing(self.db()) as db, db:
            db.execute(statement, params)

    def add_account(self, account_key, identity_mode="public_source"):
        platform, account_id = account_key.split(":", 1)
        self.execute(
            "INSERT INTO accounts(account_key, platform, account_id, nickname, identity_source,"
            " identity_mode, first_seen_at, last_seen_at) VALUES (?,?,?,?,?,?,?,?)",
            (account_key, platform, account_id, account_id, "test", identity_mode,
             "2026-11-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"))

    def add_source(self, source_hash, payload):
        self.execute("INSERT INTO v2_sources VALUES (?,?,?)",
                     (source_hash, source_hash, json.dumps(payload, ensure_ascii=False)))

    def add_link(self, account_key, source_hash, object_type="comment", content_id=None):
        platform = account_key.split(":", 1)[0]
        self.execute(
            "INSERT INTO account_content_links(account_key, platform, object_type, content_id,"
            " source_hash, first_seen_at, last_seen_at) VALUES (?,?,?,?,?,?,?)",
            (account_key, platform, object_type, content_id or source_hash,
             source_hash, "2026-11-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"))

    def add_profile(self, account_key, topic, score):
        self.execute(
            "INSERT INTO interest_profiles(account_key, topic, score, profile_version, updated_at)"
            " VALUES (?,?,?,?,?)",
            (account_key, topic, score, "v1", "2026-11-01T00:00:00+00:00"))

    def add_observation(self, source_hash, keyword):
        self.execute("INSERT INTO v2_observations(input_hash, line, source_hash, keyword, raw_hash,"
                     " input_file) VALUES (?,?,?,?,?,?)",
                     (source_hash, 1, source_hash, keyword, source_hash, "fixture.jsonl"))

    def add_candidate(self, platform, account_id, path="social_graph", **extra):
        pool = CandidatePool(self.context)
        try:
            return pool.add_candidate(platform, account_id, path, extra.pop("confidence", 0.4), **extra)
        finally:
            pool.close()

    def candidate_rows(self):
        with closing(self.db()) as db:
            return [dict(row) for row in db.execute("SELECT * FROM discovery_candidates ORDER BY id")]


class FixtureCase(unittest.TestCase):
    def setUp(self):
        self.fx = DiscoveryFixture()
        self.addCleanup(self.fx.close)


class DedupTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.raw = self.fx.root / "raw.jsonl"
        self.raw.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in [
            {"platform": "douyin", "object_type": "post",
             "data": {"content_id": "1", "text": "示例活动找搭子"}},
            {"platform": "douyin", "object_type": "post",
             "data": {"content_id": "1", "text": "同一条重复出现"}},
            {"platform": "bilibili", "object_type": "comment",
             "data": {"comment_id": "c1", "text": "评论"}},
            {"platform": "douyin", "object_type": "post", "data": {"content_id": "", "text": "无 id"}},
        ]) + "\n", encoding="utf-8")
        self.index = dedup.open_index(self.fx.root / "data/dedup.sqlite3")
        self.addCleanup(self.index.close)

    def test_ingest_is_idempotent_and_counts_only_new_rows(self):
        self.assertEqual(dedup.ingest_raw(self.index, self.raw, "collection-1"), 2)
        self.assertEqual(dedup.ingest_raw(self.index, self.raw, "collection-1"), 0)
        self.assertEqual(dedup.stats(self.index)["total"], 2)
        self.assertEqual(dedup.stats(self.index)["by_platform"]["douyin"], 1)

    def test_filter_unseen_keeps_one_copy_per_batch(self):
        dedup.ingest_raw(self.index, self.raw, "collection-1")
        output = self.fx.root / "unseen.jsonl"
        kept, skipped = dedup.filter_unseen(self.index, self.raw, output)
        self.assertEqual((kept, skipped), (1, 3), "仅无 id 的行保留，其余三条已被索引")
        self.assertIn("无 id", output.read_text(encoding="utf-8"))

    def test_malformed_lines_and_missing_identity_are_ignored(self):
        bad = self.fx.root / "bad.jsonl"
        bad.write_text('{"platform": "douyin"}\nnot json\n\n', encoding="utf-8")
        self.assertEqual(dedup.ingest_raw(self.index, bad, None), 0)


class ContentQueueTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.raw = self.fx.root / "raw.jsonl"
        self.raw.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in [
            {"platform": "douyin", "object_type": "post", "data": {"content_id": "1", "text": "示例活动找搭子"}},
            {"platform": "douyin", "object_type": "post", "data": {"content_id": "2", "text": "示例活动求同行"}},
            {"platform": "bilibili", "object_type": "post", "data": {"content_id": "3", "text": "示例活动"}},
            {"platform": "douyin", "data": {"object_type": "post", "text": "缺 id"}},
        ]) + "\n", encoding="utf-8")
        self.queue = content_queue.open_queue(self.fx.root / "data/content_queue.sqlite3")
        self.addCleanup(self.queue.close)

    def test_enqueue_dedups_and_claim_returns_a_batch(self):
        self.assertEqual(content_queue.enqueue_from_raw(self.queue, self.raw, "c1"), 3)
        self.assertEqual(content_queue.enqueue_from_raw(self.queue, self.raw, "c2"), 0)
        self.assertTrue(content_queue.is_seen(self.queue, "douyin", "post", "1"))

        claimed = content_queue.claim(self.queue, 2, "w1")
        self.assertEqual(len(claimed), 2)
        self.assertEqual({item["status"] for item in claimed}, {"claimed"})
        self.assertEqual(content_queue.stats(self.queue)["claimed"], 2)
        self.assertEqual(content_queue.claim(self.queue, 0, "w1"), [], "零额度不应认领")

    def test_finish_retry_and_stale_reclaim(self):
        content_queue.enqueue_from_raw(self.queue, self.raw, "c1")
        claimed = content_queue.claim(self.queue, 2, "w1")
        done, failed = claimed[0]["id"], claimed[1]["id"]
        content_queue.finish(self.queue, [done], {failed: "boom"})
        stats = content_queue.stats(self.queue)
        self.assertEqual((stats["done"], stats["failed"], stats["pending"]), (1, 1, 1))

        self.assertEqual(content_queue.retry_failed(self.queue, max_attempts=3), 1)
        self.assertEqual(content_queue.stats(self.queue)["pending"], 2)

        content_queue.claim(self.queue, 2, "w2")
        self.queue.execute("UPDATE queue SET claimed_at='2000-01-01T00:00:00.000000+00:00'"
                           " WHERE status='claimed'")
        self.queue.commit()
        self.assertEqual(content_queue.unclaim_stale(self.queue), 2)

    def test_failures_accumulate_attempts_and_stop_retrying(self):
        content_queue.enqueue_from_raw(self.queue, self.raw, "c1")
        for attempt in range(3):
            claimed = content_queue.claim(self.queue, 1, "w1")
            self.assertEqual(len(claimed), 1)
            content_queue.fail(self.queue, [claimed[0]["id"]], "boom")
            if attempt < 2:
                # Put the same row back so the next attempt hits it again.
                content_queue.retry_failed(self.queue, max_attempts=99)
        row = self.queue.execute("SELECT attempts, status FROM queue WHERE status='failed'").fetchone()
        self.assertEqual((row["attempts"], row["status"]), (3, "failed"))
        self.assertEqual(content_queue.retry_failed(self.queue, max_attempts=3), 0)


class CandidatePoolTests(FixtureCase):
    def test_merge_confidence_and_status_transitions(self):
        first = self.fx.add_candidate("douyin", "u1", confidence=0.4)
        self.assertTrue(first["is_new"])
        second = self.fx.add_candidate("douyin", "u1", path="deep_thread", confidence=0.5)
        self.assertFalse(second["is_new"])
        self.assertAlmostEqual(second["merged_confidence"], 0.7, places=6)

        pool = CandidatePool(self.fx.context)
        self.addCleanup(pool.close)
        self.assertTrue(pool.promote("douyin:u1", "confirmed"))
        self.assertFalse(pool.promote("douyin:missing", "confirmed"))
        with self.assertRaises(ValueError):
            pool.promote("douyin:u1", "unknown-status")
        self.assertEqual(pool.stats()["by_status"]["confirmed"], 1)

    def test_known_account_is_registered_as_duplicate(self):
        self.fx.add_account("douyin:u2")
        result = self.fx.add_candidate("douyin", "u2")
        self.assertEqual(result["status"], "duplicate")

    def test_invalid_discovery_path_and_confidence_are_refused(self):
        with self.assertRaises(ValueError):
            self.fx.add_candidate("douyin", "u3", path="not-a-path")
        with self.assertRaises(ValueError):
            self.fx.add_candidate("douyin", "u3", confidence=1.5)

    def test_top_candidates_filters_by_path_and_confidence(self):
        self.fx.add_candidate("douyin", "a", confidence=0.9)
        self.fx.add_candidate("xhs", "b", path="deep_thread", confidence=0.2)
        pool = CandidatePool(self.fx.context)
        self.addCleanup(pool.close)
        self.assertEqual([row["account_id"] for row in pool.top_candidates(min_confidence=0.5)], ["a"])
        self.assertEqual(len(pool.top_candidates(discovery_path="deep_thread")), 1)

    def test_table_creation_belongs_to_the_migration_layer(self):
        """Opening the pool must never run DDL: a stale store fails closed."""
        self.fx.execute("DROP TABLE discovery_candidates")
        with self.assertRaises(RuntimeErrorBase) as caught:
            CandidatePool(self.fx.context)
        self.assertEqual(caught.exception.code, "DB_SCHEMA_NOT_READY")


class GraphExplorerTests(FixtureCase):
    def setUp(self):
        super().setUp()
        for key, score in (("bilibili:seed1", 80), ("bilibili:seed2", 60), ("bilibili:low", 10)):
            self.fx.add_account(key)
            self.fx.add_profile(key, "示例活动", score)
        # Two seeds comment in the same thread; a third account comments too.
        for source_hash, key in (("s1", "bilibili:seed1"), ("s2", "bilibili:seed2"),
                                 ("s3", "bilibili:neighbor")):
            self.fx.add_source(source_hash, {"platform": "bilibili", "content_id": source_hash,
                                             "root_id": "thread-1", "text": "同帖评论"})
            self.fx.add_link(key, source_hash)
        self.fx.add_account("bilibili:neighbor")
        self.fx.add_source("s4", {"platform": "bilibili", "content_id": "s4",
                                  "root_id": "thread-2", "text": "别的帖子"})
        self.fx.add_link("bilibili:outsider", "s4")
        self.fx.add_account("bilibili:outsider")

    def test_seed_accounts_are_ordered_by_score(self):
        self.assertEqual(graph_explorer.seed_accounts(self.fx.context, min_score=50),
                         ["bilibili:seed1", "bilibili:seed2"])

    def test_shared_thread_registers_one_social_graph_candidate(self):
        result, seeds, commenters = graph_explorer.explore_and_register(self.fx.context)
        self.assertEqual((seeds, commenters), (2, 1))
        self.assertEqual(result["added"], 1)
        candidate = self.fx.candidate_rows()[0]
        self.assertEqual((candidate["account_key"], candidate["discovery_path"]),
                         ("bilibili:neighbor", "social_graph"))

    def test_reviewed_candidates_are_not_re_registered(self):
        graph_explorer.explore_and_register(self.fx.context)
        pool = CandidatePool(self.fx.context)
        try:
            pool.promote("bilibili:neighbor", "rejected")
        finally:
            pool.close()
        result, _, _ = graph_explorer.explore_and_register(self.fx.context)
        self.assertEqual(result["added"], 0)
        self.assertEqual(len(self.fx.candidate_rows()), 1)

    def test_no_seeds_returns_zero_without_touching_the_pool(self):
        result, seeds, commenters = graph_explorer.explore_and_register(
            self.fx.context, min_score=999)
        self.assertEqual((result["added"], seeds, commenters), (0, 0, 0))


class SimilarityFinderTests(FixtureCase):
    def setUp(self):
        super().setUp()
        for key, score in (("douyin:seed1", 70), ("douyin:seed2", 60)):
            self.fx.add_account(key)
            self.fx.add_profile(key, "示例活动", score)
        # Both seeds arrived through the same keyword -> productive keyword.
        for source_hash, key in (("h1", "douyin:seed1"), ("h2", "douyin:seed2"),
                                 ("h3", "douyin:similar")):
            self.fx.add_source(source_hash, {"platform": "douyin", "content_id": source_hash,
                                             "text": "示例活动"})
            self.fx.add_link(key, source_hash, object_type="post")
            self.fx.add_observation(source_hash, "示例活动")
        self.fx.add_account("douyin:similar")

    def test_shared_keyword_registers_a_content_similar_candidate(self):
        result, seeds, pending = similarity_finder.find_and_register(self.fx.context, min_score=50)
        self.assertEqual((seeds, pending), (2, 1))
        self.assertEqual(result["added"], 1)
        candidate = self.fx.candidate_rows()[0]
        self.assertEqual(candidate["discovery_path"], "content_similar")
        self.assertEqual(json.loads(candidate["metadata_json"])["keywords"], ["示例活动"])

    def test_keyword_used_by_a_single_seed_is_not_productive(self):
        with closing(self.fx.db()) as db:
            keywords = similarity_finder._productive_keywords(
                db, {"h1"}, seed_accounts_by_source={"h1": {"douyin:seed1"}})
        self.assertEqual(keywords, {}, "单个种子命中不算高产关键词")


class SocialSignalTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.fx.add_account("bilibili:seed")
        self.fx.add_source("t1", {"platform": "bilibili", "content_id": "t1",
                                  "root_id": "thread-9", "text": "同帖评论"})
        for key in ("bilibili:seed", "bilibili:peer"):
            self.fx.add_link(key, "t1")

    def test_confirmed_neighbor_raises_priority(self):
        pool = CandidatePool(self.fx.context)
        try:
            pool.add_candidate("bilibili", "seed", "social_graph", 0.9)
            pool.promote("bilibili:seed", "confirmed")
            pool.add_candidate("bilibili", "peer", "social_graph", 0.3)
        finally:
            pool.close()
        self.assertEqual(social_signal.enhance_priorities(self.fx.context), 1)
        peer = next(row for row in self.fx.candidate_rows() if row["account_key"] == "bilibili:peer")
        self.assertGreater(peer["priority"], 30)

    def test_summary_without_new_candidates_does_not_raise(self):
        """Regression: an empty candidate batch used to build ``IN ()``."""
        pool = CandidatePool(self.fx.context)
        try:
            pool.add_candidate("bilibili", "seed", "social_graph", 0.9)
            pool.promote("bilibili:seed", "confirmed")
        finally:
            pool.close()
        summary = social_signal.signal_summary(self.fx.context)
        self.assertEqual(summary["confirmed_count"], 1)
        self.assertEqual(summary["new_with_neighbors"], 0)
        self.assertGreaterEqual(summary["avg_neighbor_score"], 0.0)
        self.assertEqual(social_signal.enhance_priorities(self.fx.context), 0)

    def test_summary_without_the_candidate_table(self):
        self.fx.execute("DROP TABLE discovery_candidates")
        self.assertEqual(social_signal.signal_summary(self.fx.context)["confirmed_count"], 0)


class DiscoveryDashboardTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.fx.add_account("douyin:confirmed")
        self.fx.add_source("k1", {"platform": "douyin", "content_id": "k1", "text": "示例活动"})
        self.fx.add_link("douyin:confirmed", "k1", object_type="post")
        self.fx.add_observation("k1", "示例活动")
        self.fx.add_profile("douyin:confirmed", "示例活动", 80)
        pool = CandidatePool(self.fx.context)
        try:
            pool.add_candidate("douyin", "confirmed", "keyword_search", 0.9)
            pool.promote("douyin:confirmed", "confirmed")
            pool.add_candidate("douyin", "fresh", "deep_thread", 0.3)
            pool.add_candidate("douyin", "noise", "deep_thread", 0.9)
            pool.promote("douyin:noise", "rejected")
        finally:
            pool.close()

    def test_dashboard_reports_funnel_paths_and_keywords(self):
        report = discovery_dashboard.dashboard(self.fx.context, min_score=50)
        self.assertEqual(report["funnel"]["deep_thread"]["new"], 1)
        self.assertEqual(report["funnel"]["deep_thread"]["confirmation_rate"], 0.0)
        self.assertEqual(report["funnel"]["keyword_search"]["confirmation_rate"], 1.0)
        self.assertEqual(report["path_stats"]["deep_thread"]["max_confidence"], 0.9)
        self.assertEqual(report["keyword_productivity"][0]["keyword"], "示例活动")
        self.assertEqual(report["multi_path_accounts"]["count"], 0)

    def test_multi_path_count_uses_discovery_count(self):
        pool = CandidatePool(self.fx.context)
        try:
            pool.add_candidate("douyin", "fresh", "deep_thread", 0.4)
        finally:
            pool.close()
        report = discovery_dashboard.dashboard(self.fx.context, min_score=50)
        self.assertEqual(report["multi_path_accounts"]["count"], 1)
        self.assertEqual(report["multi_path_accounts"]["top_examples"][0]["account_id"], "fresh")

    def test_short_circuit_without_candidate_table(self):
        self.fx.execute("DROP TABLE discovery_candidates")
        report = discovery_dashboard.dashboard(self.fx.context)
        self.assertEqual(report["funnel"], {})
        self.assertEqual(report["signal_coverage"], 0.0)


class FeedbackLoopTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.fx.add_account("douyin:seed")
        self.fx.add_profile("douyin:seed", "示例活动", 90)

    def _decide(self, path, confirmed, rejected):
        pool = CandidatePool(self.fx.context)
        try:
            for index in range(confirmed + rejected):
                account_id = f"{path}-{index}"
                pool.add_candidate("douyin", account_id, path, 0.5)
                pool.promote(f"douyin:{account_id}", "confirmed" if index < confirmed else "rejected")
            if confirmed:
                pool.add_candidate("douyin", "seed", path, 0.8)
                pool.promote("douyin:seed", "confirmed")
        finally:
            pool.close()

    def test_confirmation_rate_needs_a_minimum_sample(self):
        self._decide("deep_thread", 2, 0)
        effectiveness = feedback_loop.path_effectiveness(self.fx.context)
        self.assertIsNone(effectiveness["deep_thread"]["confirmation_rate"])
        self.assertEqual(feedback_loop.confidence_multipliers(self.fx.context)["deep_thread"], 1.0)

    def test_high_and_low_rates_move_the_multiplier(self):
        self._decide("deep_thread", 5, 0)
        self._decide("content_similar", 1, 5)
        multipliers = feedback_loop.confidence_multipliers(self.fx.context)
        self.assertGreater(multipliers["deep_thread"], 1.0)
        self.assertLess(multipliers["content_similar"], 1.0)
        self.assertEqual(multipliers["social_graph"], 1.0, "无样本的路径保持中性")

    def test_adjust_priorities_writes_only_changed_rows(self):
        self._decide("content_similar", 1, 5)
        self.fx.add_candidate("douyin", "pending-one", path="content_similar", confidence=0.5)
        self.assertEqual(feedback_loop.adjust_priorities(self.fx.context), 1)
        self.assertEqual(feedback_loop.adjust_priorities(self.fx.context), 0, "重复调用应幂等")
        pending = next(row for row in self.fx.candidate_rows()
                       if row["account_key"] == "douyin:pending-one")
        self.assertLess(pending["priority"], 50, "低确认率路径必须降权")

    def test_confirmed_seed_requires_a_qualifying_profile(self):
        self._decide("deep_thread", 1, 0)
        self.assertEqual(feedback_loop.confirmed_seed_accounts(self.fx.context, min_score=80),
                         ["douyin:seed"])
        self.assertEqual(feedback_loop.confirmed_seed_accounts(self.fx.context, min_score=99), [])

    def test_feedback_stats_shape(self):
        self._decide("deep_thread", 6, 0)
        stats = feedback_loop.feedback_stats(self.fx.context)
        self.assertEqual(set(stats), {"path_effectiveness", "multipliers", "confirmed_seeds"})
        self.assertIn("deep_thread", stats["path_effectiveness"])


class ThreadMinerTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.fx.add_account("douyin:author")
        self.fx.add_profile("douyin:author", "示例活动", 80)
        self.fx.add_source("post-1", {"platform": "douyin", "content_id": "post-content-1",
                                      "text": "示例活动主帖"})
        self.fx.add_link("douyin:author", "post-1", object_type="post", content_id="post-content-1")
        self.fx.add_account("douyin:commenter")
        self.fx.add_source("c-1", {"platform": "douyin", "content_id": "c-1",
                                   "parent_id": "post-content-1", "text": "评论"})
        self.fx.add_link("douyin:commenter", "c-1", content_id="c-1")

    def test_high_value_posts_only_returns_scored_post_links(self):
        posts = thread_miner.high_value_posts(self.fx.context, min_score=50)
        self.assertEqual([p["source_hash"] for p in posts], ["post-1"])

    def test_commenters_are_extracted_by_parent_id(self):
        commenters = thread_miner.extract_commenters(self.fx.context, ["post-1"])
        self.assertEqual([c["account_key"] for c in commenters], ["douyin:commenter"])
        self.assertEqual(commenters[0]["parent_content_id"], "post-content-1")

    def test_mine_and_register_writes_a_deep_thread_candidate(self):
        result, posts, commenters = thread_miner.mine_and_register(self.fx.context, min_score=50)
        self.assertEqual((posts, commenters, result["added"]), (1, 1, 1))
        row = self.fx.candidate_rows()[0]
        self.assertEqual((row["discovery_path"], row["account_key"]),
                         ("deep_thread", "douyin:commenter"))
        self.assertEqual(row["source_account_key"], "douyin:author")

    def test_no_posts_short_circuits(self):
        result, posts, commenters = thread_miner.mine_and_register(self.fx.context, min_score=999)
        self.assertEqual((result["added"], posts, commenters), (0, 0, 0))


class ProfileRefreshTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.definition = define_topic("胶片摄影")
        self.fx.execute(
            "INSERT INTO interest_topic_definitions(topic_key, definition_json, definition_hash,"
            " status, created_at, finished_at) VALUES (?,?,?,?,?,?)",
            (self.definition["topic"], json.dumps(self.definition, ensure_ascii=False),
             self.definition["definition_hash"], "completed",
             "2026-11-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"))
        self.fx.add_account("bilibili:film")
        self.fx.add_source("f1", {"platform": "bilibili", "content_id": "f1",
                                  "identity_mode": "public_source", "author_key": "bilibili:film",
                                  "object_type": "post", "text": "我喜欢胶片摄影，记录显影参数与拍摄经验。",
                                  "url": "https://example.invalid/f1",
                                  "published_at": "2026-11-01T00:00:00+00:00"})
        self.fx.add_link("bilibili:film", "f1", object_type="post", content_id="f1")
        self.fx.execute("INSERT INTO v2_analyses VALUES (?,?,?,?,?,?)",
                        ("e" * 32, "f1", "policy", "{}",
                         json.dumps({"engine": "local_rules", "accepted": True, "score": 80}),
                         "2026-11-01T00:00:00+00:00"))
        self.fx.execute("INSERT INTO v2_tasks(job_id, source_hash, analysis_key, status)"
                        " VALUES (?,?,?,?)", (JOB_ID, "f1", "e" * 32, "completed"))

    def test_job_refresh_writes_a_profile_from_cached_analysis(self):
        refreshed, topics = profile_refresh.refresh_for_job(self.fx.context, JOB_ID)
        self.assertEqual((refreshed, topics), (1, 1))
        with closing(self.fx.db()) as db:
            profile = db.execute("SELECT score, evidence_count FROM interest_profiles"
                                 " WHERE account_key='bilibili:film'").fetchone()
            evidence = db.execute("SELECT quote FROM interest_evidence").fetchall()
            cached = db.execute("SELECT decision FROM interest_content_analysis").fetchall()
        self.assertGreater(profile["score"], 0)
        self.assertEqual(profile["evidence_count"], 1)
        self.assertIn("胶片摄影", evidence[0]["quote"])
        self.assertEqual(cached[0]["decision"], "accepted")

    def test_second_refresh_reuses_the_cache(self):
        profile_refresh.refresh_for_job(self.fx.context, JOB_ID)
        profile_refresh.refresh_for_job(self.fx.context, JOB_ID)
        with closing(self.fx.db()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM interest_content_analysis").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM interest_profiles").fetchone()[0], 1)

    def test_unknown_job_or_no_definitions_returns_zero(self):
        self.assertEqual(profile_refresh.refresh_for_job(self.fx.context, "f" * 32), (0, 0))
        self.fx.execute("DELETE FROM interest_topic_definitions")
        self.assertEqual(profile_refresh.refresh_for_job(self.fx.context, JOB_ID), (0, 0))

    def test_only_completed_definitions_are_active(self):
        with closing(self.fx.db()) as db:
            self.assertEqual(len(profile_refresh._active_definitions(db)), 1)
            self.fx.execute("UPDATE interest_topic_definitions SET status='failed'")
        with closing(self.fx.db()) as db:
            self.assertEqual(profile_refresh._active_definitions(db), [])


class StatusReportTests(FixtureCase):
    def test_report_covers_every_component(self):
        (self.fx.root / "data/scheduler").mkdir(parents=True, exist_ok=True)
        (self.fx.root / "data/scheduler/state.json").write_text(json.dumps({
            "round": 3, "updated_at": "2026-11-01T00:00:00+00:00",
            "platforms": {"douyin": {"last_run_at": "2026-11-01T00:00:00+00:00",
                                     "consecutive_failures": 0, "total_runs": 3,
                                     "total_new_records": 9}},
        }), encoding="utf-8")
        report = status_report.system_status(self.fx.root, context=self.fx.context)
        self.assertEqual(report["scheduler"]["round"], 3)
        self.assertTrue(report["scheduler"]["platforms"]["douyin"]["healthy"])
        self.assertEqual(report["budget"]["api_calls"]["used"], 0)
        self.assertIn("candidates", report)
        self.assertIn("discovery_dashboard", report)
        self.assertEqual(report["analysis"]["sources"], 0)

    def test_corrupt_scheduler_state_is_reported_not_raised(self):
        (self.fx.root / "data/scheduler").mkdir(parents=True, exist_ok=True)
        (self.fx.root / "data/scheduler/state.json").write_text("{not json", encoding="utf-8")
        report = status_report.system_status(self.fx.root)
        self.assertEqual(report["scheduler"], {"error": "状态文件损坏"})


class SchedulerTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.scheduler = Scheduler(self.fx.root)
        self.addCleanup(self.scheduler.close)

    def test_browser_readiness_gates_platform_selection(self):
        with patch.object(scheduler_module, "_check_browser", return_value=False):
            self.assertEqual(self.scheduler.available_platforms(), [])
            self.assertIsNone(self.scheduler.next_platform())
        with patch.object(scheduler_module, "_check_browser", return_value=True):
            self.assertEqual([p for p, _ in self.scheduler.available_platforms()], ["douyin"])

    def test_cooldown_removes_a_platform_until_the_round_passes(self):
        self.scheduler.state["round"] = 2
        self.scheduler._ps("douyin")["cooldown_until_round"] = 5
        with patch.object(scheduler_module, "_check_browser", return_value=True):
            self.assertEqual(self.scheduler.available_platforms(), [])
            self.scheduler.state["round"] = 6
            self.assertEqual(len(self.scheduler.available_platforms()), 1)

    def test_successful_collection_enqueues_and_resets_failures(self):
        raw = self.fx.root / "run-raw.jsonl"
        raw.write_text(json.dumps({"platform": "douyin", "object_type": "post",
                                   "data": {"content_id": "1", "text": "示例活动找搭子"}},
                                  ensure_ascii=False) + "\n", encoding="utf-8")
        self.scheduler._ps("douyin")["consecutive_failures"] = 2
        with patch("content_screening.multi_collection.collect_selected",
                   return_value={"status": "completed", "raw_file": str(raw), "records": 1}):
            result = self.scheduler.run_collection("douyin")
        self.assertEqual(result["new_records"], 1)
        self.assertEqual(self.scheduler._ps("douyin")["consecutive_failures"], 0)
        self.assertEqual(self.scheduler.queue.execute(
            "SELECT count(*) FROM queue WHERE status='pending'").fetchone()[0], 1)
        saved = json.loads(self.scheduler.state_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["platforms"]["douyin"]["total_new_records"], 1)

    def test_consecutive_failures_enter_cooldown(self):
        self.scheduler.state["round"] = 1
        with patch("content_screening.multi_collection.collect_selected",
                   return_value={"status": "error", "raw_file": None, "records": 0}):
            for _ in range(self.scheduler.config["max_consecutive_failures"]):
                self.scheduler.run_collection("douyin")
        ps = self.scheduler._ps("douyin")
        self.assertEqual(ps["consecutive_failures"], 3)
        self.assertEqual(ps["cooldown_until_round"],
                        1 + self.scheduler.config["cooldown_rounds"])

    def test_tick_skips_while_a_manual_task_runs(self):
        with patch.object(scheduler_module, "_any_task_running", return_value=True):
            result = self.scheduler.tick()
        self.assertEqual(result["skipped"], "manual_task_running")
        self.assertNotIn("platform", result)


class OrchestratorTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.raw = self.fx.root / "collect-raw.jsonl"
        self.raw.write_text(json.dumps({"platform": "douyin", "object_type": "post",
                                        "data": {"content_id": "1", "text": "示例活动找搭子"}},
                                       ensure_ascii=False) + "\n", encoding="utf-8")
        self.orchestrator = Orchestrator(self.fx.root, {"max_collectors": 1,
                                                        "enable_analyzer": False})
        self.addCleanup(self.orchestrator.close)

    def test_tick_collects_enqueues_and_records_the_budget(self):
        with patch.object(orchestrator, "_collect_in_thread",
                          return_value={"status": "completed", "raw_file": str(self.raw),
                                        "records": 1}), \
             patch.object(scheduler_module, "_check_browser", return_value=True):
            result = self.orchestrator.tick()
        self.assertEqual(result["round"], 1)
        self.assertEqual(result["collections"]["douyin"]["new_records"], 1)
        self.assertEqual(result["dedup"]["total"], 1)
        self.assertEqual(result["budget"]["collection_posts"]["used"], 1)
        self.assertEqual(self.orchestrator.scheduler._ps("douyin")["total_runs"], 1)

    def test_tick_skips_when_the_collection_budget_is_spent(self):
        self.orchestrator.budget.record_collection("douyin", 500)
        result = self.orchestrator.tick()
        self.assertEqual(result["skipped"], "budget_exhausted")

    def test_tick_skips_while_a_manual_task_runs(self):
        with patch.object(orchestrator, "_any_task_running", return_value=True):
            result = self.orchestrator.tick()
        self.assertEqual(result["skipped"], "manual_task_running")

    def test_collector_exception_is_isolated_per_platform(self):
        def boom(*args, **kwargs):
            raise RuntimeError("collector exploded")
        with patch.object(orchestrator, "_collect_in_thread", side_effect=boom), \
             patch.object(scheduler_module, "_check_browser", return_value=True):
            result = self.orchestrator.tick()
        self.assertEqual(result["collections"]["douyin"]["status"], "error")
        self.assertEqual(self.orchestrator.scheduler._ps("douyin")["consecutive_failures"], 1)


class AnalyzerWorkerTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.queue = content_queue.open_queue(self.fx.root / "data/content_queue.sqlite3")
        self.raw = self.fx.root / "queue-raw.jsonl"
        self.raw.write_text(json.dumps({"platform": "douyin", "object_type": "post",
                                        "data": {"content_id": "1", "text": "示例活动找搭子"}},
                                       ensure_ascii=False) + "\n", encoding="utf-8")
        content_queue.enqueue_from_raw(self.queue, self.raw, "c1")
        self.queue.close()

    def _worker(self, **config):
        worker = AnalyzerWorker(self.fx.root, {"batch_size": 5, "max_calls": 10, **config})
        self.addCleanup(worker.close)
        return worker

    def test_completed_batch_marks_rows_done(self):
        worker = self._worker()
        with patch.object(analyzer_worker, "workflow_run",
                          return_value={"status": "completed", "job_id": JOB_ID, "api_calls": 1}):
            result = worker.process_batch()
        self.assertEqual((result["claimed"], result["done"], result["failed"]), (1, 1, 0))
        stats = content_queue.stats(worker.queue)
        self.assertEqual(stats["done"], 1)

    def test_unknown_workflow_status_fails_the_batch(self):
        worker = self._worker()
        with patch.object(analyzer_worker, "workflow_run", return_value={"status": "weird"}):
            result = worker.process_batch()
        self.assertEqual((result["done"], result["failed"]), (0, 1))
        self.assertEqual(content_queue.stats(worker.queue)["failed"], 1)

    def test_exhausted_budget_stops_before_claiming(self):
        worker = self._worker(daily_api_calls=1)
        worker.budget.record_api_calls(1)
        self.assertEqual(worker.process_batch(), {"claimed": 0, "budget_exhausted": True})
        self.assertEqual(content_queue.stats(worker.queue)["pending"], 1)

    def test_empty_queue_returns_zero(self):
        worker = self._worker()
        with worker.queue as db:
            db.execute("DELETE FROM queue")
        self.assertEqual(worker.process_batch(), {"claimed": 0})

    def test_invalid_configuration_is_refused(self):
        for config in ({"batch_size": 0}, {"max_calls": 501}, {"worker_id": " "}, {"interval": 0}):
            with self.subTest(config=config), self.assertRaises(ValueError):
                AnalyzerWorker(self.fx.root, config)


if __name__ == "__main__":
    unittest.main()
