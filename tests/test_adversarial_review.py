"""Adversarial review: capability gaps, direct-only collection and gate strictness.

Every assertion here drives production code. An earlier revision copied the
production formula into the test body and asserted its own local variable,
which could never fail when the real code regressed.
"""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from content_screening.control_server import RuleStore
from content_screening.normalization import normalize
from content_screening.rules_v2 import apply_decision, local_analyze
from content_screening.task_contract import apply_patch, capabilities, validate_execution
from content_screening.task_planner import compile_goal
from content_screening.task_service import TaskService

ROOT = Path(__file__).resolve().parents[1]


def example_policy():
    """Neutral, committed fixture: no test may depend on a machine's profile."""
    return json.loads((ROOT / "examples/policy.example.json").read_text(encoding="utf-8-sig"))


def compile_envelope(changes, assumptions=(), unresolved=()):
    """Minimal Ark tool-call envelope, shaped exactly like the real response."""
    arguments = {"changes": changes, "assumptions": list(assumptions), "unresolved": list(unresolved)}
    return {
        "choices": [{
            "finish_reason": "tool_calls",
            "message": {"tool_calls": [{"function": {
                "name": "draft_screening_task",
                "arguments": json.dumps(arguments, ensure_ascii=False),
            }}]},
        }],
        "usage": {"total_tokens": 10},
    }


class AdversarialReviewTests(unittest.TestCase):
    def setUp(self):
        # A private state root built from committed examples: reproducible on a
        # clean clone, and never reading the operator's own profile.
        temp = tempfile.TemporaryDirectory(dir=ROOT / "tmp" if (ROOT / "tmp").is_dir() else None)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for folder in ("profiles", "config"):
            (self.root / folder).mkdir()
        (self.root / "profiles/default.json").write_bytes((ROOT / "examples/policy.example.json").read_bytes())
        (self.root / "config/collection.json").write_bytes((ROOT / "examples/collection.example.json").read_bytes())
        self.store = RuleStore(self.root)
        self.service = TaskService(self.store)
        self.bundle = copy.deepcopy(self.service.get()["bundle"])

    def _compile(self, envelope, goal="找示例活动的同行搭子", bundle=None):
        config = {"ark": {
            "base_url": "https://ark.cn-beijing.volces.com/api/v3",
            "model": "ep-test",
            "proxy_mode": "direct",
            "credential_target": "Target-npl/VolcengineArk",
        }}
        with patch("content_screening.task_planner.load_connection", return_value=config), \
             patch("content_screening.task_planner.read_key", return_value="not-a-real-key"), \
             patch("content_screening.task_planner.request",
                   return_value=(json.dumps(envelope).encode(), {})), \
             patch("content_screening.task_planner.atomic_json"):
            return compile_goal(goal, bundle if bundle is not None else self.bundle, {})

    def test_adv_1_capability_gaps_become_assumptions_and_never_block(self):
        """平台无法自动完成的条件只做透明说明，不能把可执行目标卡死。"""
        gap = "平台无原生过滤，无法自动核对个人敏感属性，只能通过关键词召回与人工核对，无法保证该条件。"
        envelope = compile_envelope(
            changes=[
                {"op": "replace", "path": "/task/scope/locations", "value": ["示例城市甲"]},
                {"op": "replace", "path": "/collection/keywords",
                 "value": ["示例活动 同行", "示例活动 搭子"]},
            ],
            assumptions=["活动地点按示例城市甲后处理"],
            unresolved=[gap],
        )
        proposal, usage = self._compile(envelope)

        self.assertEqual(proposal["task"]["unresolved"], [], "能力缺口不得留在 unresolved")
        self.assertEqual(proposal["task"]["scope"]["locations"], ["示例城市甲"])
        self.assertIn(gap, proposal["task"]["assumptions"], "缺口必须原文保留在 assumptions")
        self.assertEqual(proposal["task"]["assumptions"][0], "活动地点按示例城市甲后处理")
        self.assertTrue(validate_execution(proposal), "清理阻断后必须允许保存和执行")
        self.assertEqual(usage["total_tokens"], 10)

    def test_adv_1b_genuinely_undecodable_goal_still_blocks(self):
        """反向对照：真正互相冲突的目标仍然阻断，缺口放宽不是全面放行。"""
        envelope = compile_envelope(changes=[], unresolved=["目标同时要求互斥的地点与时间，无法解析"])
        proposal, _ = self._compile(envelope)
        self.assertEqual(len(proposal["task"]["unresolved"]), 1)
        with self.assertRaisesRegex(ValueError, "未解决"):
            validate_execution(proposal)

    def test_adv_1c_red_line_requests_are_never_demoted(self):
        """红线需求即便被写成“无法自动完成”也不得降级放行。"""
        from content_screening.task_planner import demote_capability_gaps

        blocking, notes = demote_capability_gaps([
            "平台无原生过滤，无法自动核对个人敏感属性，只能通过关键词召回与人工核对。",
            "无法自动私信对方，需要人工发送。",
            "需要绕过登录验证码才能批量采集。",
        ])
        self.assertEqual(len(notes), 1, "只有能力缺口降级为说明")
        self.assertEqual(len(blocking), 2, "私信与绕过验证码必须继续阻断")
        self.assertTrue(any("私信" in item for item in blocking))
        self.assertTrue(any("验证码" in item for item in blocking))

        envelope = compile_envelope(
            changes=[{"op": "replace", "path": "/task/description", "value": "自动私信并批量互动"}],
            unresolved=["无法自动私信，需要人工逐条发送"])
        proposal, _ = self._compile(envelope, goal="自动私信并批量互动")
        self.assertEqual(len(proposal["task"]["unresolved"]), 1)
        with self.assertRaisesRegex(ValueError, "未解决"):
            validate_execution(proposal)

    def test_adv_1d_demotion_rejects_malformed_input(self):
        from content_screening.task_planner import demote_capability_gaps

        for value in ("not-a-list", [1], ["   "]):
            with self.subTest(value=value):
                try:
                    blocking, notes = demote_capability_gaps(value)
                except ValueError:
                    continue
                self.assertEqual((blocking, notes), ([], []))

    def test_adv_2_direct_only_and_capability_contract(self):
        """采集渠道严格直连；多平台额度是共享总池，由生产契约声明。"""
        invalid = copy.deepcopy(self.bundle)
        invalid["collection"]["proxy_mode"] = "http://127.0.0.1:8080"
        with self.assertRaisesRegex(ValueError, "直连"):
            self.service.check_budget(invalid, self.bundle)

        caps = capabilities()
        self.assertEqual(caps["multi_platform"]["limits"], "shared_pool_budget")
        self.assertEqual(caps["multi_platform"]["execution"], "sequential")

        oversized = copy.deepcopy(self.bundle)
        oversized["collection"]["max_posts"] = self.bundle["collection"]["max_posts"] + 1
        with self.assertRaisesRegex(ValueError, "超出当前预设采集额度"):
            self.service.check_budget(oversized, self.bundle)

    def test_adv_3_strict_gatekeeper_quality_control(self):
        """筛选门槛从严：单身自述、取消计划不得入选，明确同行必须命中。"""
        policy = example_policy()

        alone = normalize({"platform": "douyin", "content_id": "1",
                           "text": "示例活动我一个人去，也挺好"})
        result_alone = local_analyze(alone, policy)
        self.assertNotEqual(result_alone["intent"], "seeking_company",
                            "纯一个人自述不能判成找搭子")
        self.assertFalse(apply_decision(result_alone, alone, policy)["accepted"])

        cancelled = normalize({"platform": "douyin", "content_id": "2",
                               "text": "示例活动本来想找搭子一起去，退票去不了，好遗憾"})
        decision_cancel = apply_decision(local_analyze(cancelled, policy), cancelled, policy)
        self.assertFalse(decision_cancel["accepted"], "取消计划者必须排除")
        self.assertIn("cancelled_plan", decision_cancel["quality_flags"])

        match = normalize({"platform": "douyin", "content_id": "3",
                           "text": "下周示例城市甲示例活动求组队同行，有没有一起的小伙伴，求搭子！"})
        decision_match = apply_decision(local_analyze(match, policy), match, policy)
        self.assertTrue(decision_match["accepted"], "明确找同行必须入选")
        self.assertEqual(decision_match["intent"], "seeking_company")
        self.assertEqual(decision_match["evidence_level"], "explicit")

    def test_adv_4_large_patch_count_accepted(self):
        """配置更新不再受 30 条僵死上限限制。"""
        operations = [{"op": "add", "path": f"/task/exclusions/terms/{i}", "value": f"排除词_{i}"}
                      for i in range(35)]
        patched = apply_patch(self.bundle, operations)
        self.assertEqual(len(patched["task"]["exclusions"]["terms"]), 35)

    def test_adv_5_overload_protection_boundary(self):
        """过载保护边界：调用上限、采集频率都不能被自动放开。"""
        overloaded = copy.deepcopy(self.bundle)
        overloaded["task"]["execution"]["max_api_calls"] = 600
        with self.assertRaisesRegex(ValueError, "超出系统允许的最大模型调用上限"):
            self.service.check_budget(overloaded, self.bundle)

        safe = copy.deepcopy(self.bundle)
        safe["task"]["execution"]["max_api_calls"] = 200
        self.service.check_budget(safe, self.bundle)

        faster = copy.deepcopy(self.bundle)
        faster["collection"]["request_interval_seconds"] = 1
        with self.assertRaisesRegex(ValueError, "采集频率"):
            self.service.check_budget(faster, self.bundle)


if __name__ == "__main__":
    unittest.main()
