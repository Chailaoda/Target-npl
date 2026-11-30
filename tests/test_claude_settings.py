"""本地推送辅助拦截规则的回归样例测试，真正的 main 保护由 GitHub 规则集负责。"""

import fnmatch
import json
import unittest
from pathlib import Path

SETTINGS_PATH = Path(__file__).resolve().parents[1] / ".claude/settings.json"


def _match_bash_rule(command: str, rule: str) -> bool:
    """模拟 Claude Code 对单条 Bash(...) 规则的匹配逻辑。"""
    if not (rule.startswith("Bash(") and rule.endswith(")")):
        return False
    pattern = rule[len("Bash(") : -1]
    if pattern.endswith(":*"):
        prefix = pattern[:-2]
        return command == prefix or command.startswith(f"{prefix} ")
    return fnmatch.fnmatchcase(command, pattern)


def evaluate_bash_command(command: str, permissions: dict) -> str:
    """按 deny -> ask -> pass 顺序判定一条 Bash 命令的最终结果。"""
    deny_rules = permissions.get("deny", [])
    if any(_match_bash_rule(command, rule) for rule in deny_rules):
        return "deny"

    ask_rules = permissions.get("ask", [])
    if any(_match_bash_rule(command, rule) for rule in ask_rules):
        return "ask"

    return "pass"


class ClaudeSettingsPushGuardTest(unittest.TestCase):
    """校验 .claude/settings.json 中 git push 相关权限规则。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.settings = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        cls.permissions = cls.settings["permissions"]

    def test_settings_json_valid_and_allow_has_no_git_push(self) -> None:
        """配置可正常解析，且 permissions.allow 中不存在任何 Bash(git push 规则。"""
        self.assertIsInstance(self.settings, dict)
        self.assertIsInstance(self.permissions, dict)
        allow_rules = self.permissions.get("allow", [])
        self.assertIsInstance(allow_rules, list)

        push_allow_rules = [
            rule
            for rule in allow_rules
            if isinstance(rule, str) and rule.startswith("Bash(git push")
        ]
        self.assertEqual(
            push_allow_rules,
            [],
            f"permissions.allow 不得包含 git push 放行规则：{push_allow_rules!r}",
        )

    def test_git_push_rule_regression_cases(self) -> None:
        """按验收样例表逐条验证 deny / pass / ask 判定结果。"""
        cases = [
            # 拦截组：推送到 main 或强制推送
            ("git push origin main", "deny"),
            ("git push -u origin main", "deny"),
            ("git push upstream main", "deny"),
            ("git push origin main --tags", "deny"),
            ("git push origin HEAD:main", "deny"),
            ("git push origin x:main", "deny"),
            ("git push origin HEAD:refs/heads/main", "deny"),
            ("git push --force", "deny"),
            ("git push --force-with-lease", "deny"),
            ("git push -f", "deny"),
            ("git push origin -f", "deny"),
            ("git push -f origin feat", "deny"),
            ("git push origin +feat", "deny"),
            # 放行组：普通非 main 分支推送
            ("git push origin main-fix", "pass"),
            ("git push origin x:main-fix", "pass"),
            ("git push origin feat-f", "pass"),
            ("git push origin domain-fix", "pass"),
            ("git push origin claude/12-domain-fix", "pass"),
            ("git push -u origin agy/8-push-guard", "pass"),
            # 需确认组：未指定目标的裸推送
            ("git push", "ask"),
        ]

        for command, expected in cases:
            with self.subTest(command=command):
                actual = evaluate_bash_command(command, self.permissions)
                self.assertEqual(
                    actual,
                    expected,
                    f"命令 {command!r} 期望 {expected!r}，实际为 {actual!r}",
                )


if __name__ == "__main__":
    unittest.main()
