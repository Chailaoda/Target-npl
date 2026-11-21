"""Fail the build when private material would enter the public repository.

Two rule families, because a public source release leaks in two ways:

1. paths that must stay local (``.workbuddy/``, ``config/``, ``profiles/`` …)
   and file types that are runtime state instead of source;
2. machine-specific absolute paths copy-pasted into source.

Project-specific words (personal goals, account names) are deliberately NOT in
this file: a blocklist of the very terms that must stay private would itself
publish them. They live in a gitignored file next to the checkout
(``.hygiene-private.json``) or in ``HYGIENE_PRIVATE_RULES``, and are merged at
runtime. Without that file the generic rules still run, which is what CI sees.

A line may opt out with the marker ``hygiene: allow`` when it is documentation
*about* the ban rather than an instance of it.

Usage:
  python scripts/check_repo_hygiene.py            # every tracked file
  python scripts/check_repo_hygiene.py --staged   # only files staged for commit
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRIVATE_RULES_NAME = ".hygiene-private.json"

# Directories whose contents are runtime state, personal configuration or
# build output. They are gitignored; tracking them again is the failure.
FORBIDDEN_PREFIXES = (
    ".workbuddy/",
    ".private-archive/",
    "config/",
    "profiles/",
    "data/",
    "output/",
    "cache/",
    "tmp/",
    "vendor/",
    ".venv/",
    "control-web/node_modules/",
    "control-web/dist/",
)

FORBIDDEN_SUFFIXES = (
    ".sqlite3", ".sqlite", ".db", ".log", ".zip", ".pem", ".key", ".p12",
    ".pfx", ".ppk", ".tsbuildinfo", ".hygiene-private.json",
)

# Dumps of the whole project and review packages have leaked here before.
FORBIDDEN_NAME_PATTERNS = (
    re.compile(r"^project_dump"),
    re.compile(r"^review_package"),
    re.compile(r"^\.hygiene-private\.json$"),
)

# Machine-specific paths, written as character classes so this file does not
# match itself. The drive-letter rule is generic on purpose: every user-owned
# absolute Windows path is a leak, no matter whose machine produced it.
# Standard system locations (Program Files, Windows, ProgramData) are not
# personal data and stay allowed so documented defaults keep working.
TEXT_RULES = (
    ("windows-drive-path", re.compile(
        r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/]"
        r"(?!(?:Program Files(?: \(x86\))?|Windows|ProgramData)\b)(?![*?])")),
    ("posix-home-path", re.compile(
        r"/(?:home|Users)/(?!user\b|runner\b|ubuntu\b|vscode\b)[A-Za-z0-9._-]{2,}/")),
)

ALLOW_MARKER = "hygiene: allow"
TEXT_SUFFIXES = {
    ".py", ".md", ".json", ".jsonl", ".ts", ".tsx", ".js", ".cjs", ".mjs",
    ".css", ".html", ".ps1", ".bat", ".cmd", ".vbs", ".sh", ".yml", ".yaml",
    ".toml", ".txt", ".example", "",
}


class PrivateRules:
    """Local-only blocklist; never printed, never committed."""

    __slots__ = ("terms", "accounts", "source")

    def __init__(self, terms=(), accounts=(), source=None):
        self.terms = tuple(terms)
        self.accounts = tuple(
            re.compile(re.escape(account), re.IGNORECASE) for account in accounts)
        self.source = source

    def describe(self):
        if not self.terms and not self.accounts:
            return "未加载本地私有词表（仅通用规则）"
        return f"已加载本地私有词表：{len(self.terms)} 条术语 / {len(self.accounts)} 个账号名"


def load_private_rules(root=None):
    root = Path(root or ROOT)
    override = os.environ.get("HYGIENE_PRIVATE_RULES")
    path = Path(override) if override else root / PRIVATE_RULES_NAME
    if not path.is_file():
        return PrivateRules()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SystemExit(f"私有词表无法解析：{type(error).__name__}") from None
    if not isinstance(data, dict):
        raise SystemExit("私有词表应是 JSON 对象：{\"terms\": [...], \"accounts\": [...]}")

    def words(field):
        values = data.get(field, [])
        if not isinstance(values, list):
            raise SystemExit(f"私有词表的 {field} 必须是数组")
        return [str(value).strip() for value in values if str(value).strip()]

    return PrivateRules(words("terms"), words("accounts"), source=str(path))


def _git(*args):
    # core.quotePath=false keeps non-ASCII (Chinese) filenames as real UTF-8
    # instead of quoted octal escapes. Without it, Path(path).suffix becomes
    # '.md"' and the file is silently skipped on Linux / ubuntu-latest CI.
    result = subprocess.run(
        ["git", "-c", "core.quotePath=false", "-C", str(ROOT), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode:
        raise SystemExit(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return [line for line in result.stdout.splitlines() if line.strip()]


def candidates(staged):
    if staged:
        return _git("diff", "--cached", "--name-only", "--diff-filter=ACMR")
    return _git("ls-files")


def path_violations(path):
    findings = []
    if path.startswith(FORBIDDEN_PREFIXES):
        findings.append("禁止入库路径")
    if path.lower().endswith(FORBIDDEN_SUFFIXES):
        findings.append("禁止入库文件类型")
    name = Path(path).name
    if any(pattern.search(name) for pattern in FORBIDDEN_NAME_PATTERNS):
        findings.append("禁止入库产物")
    return findings


def text_violations(path, private=None):
    """Line-level scan; binary and unsupported files are skipped, not trusted."""
    private = private or PrivateRules()
    if Path(path).suffix.lower() not in TEXT_SUFFIXES:
        return []
    target = ROOT / path
    if not target.is_file():
        return []
    try:
        raw = target.read_bytes()
    except OSError:
        return []
    if b"\0" in raw[:1024]:
        return []
    findings = []
    for number, line in enumerate(raw.decode("utf-8", "replace").splitlines(), 1):
        if ALLOW_MARKER in line:
            continue
        for name, pattern in TEXT_RULES:
            if pattern.search(line):
                findings.append((number, f"本机绝对路径泄露（{name}）"))
        for term in private.terms:
            if term in line:
                findings.append((number, "命中本地私有术语"))
        for pattern in private.accounts:
            if pattern.search(line):
                findings.append((number, "命中本地账号名"))
    return findings


def main(argv=None):
    parser = argparse.ArgumentParser(description="公开仓库脱敏门禁")
    parser.add_argument("--staged", action="store_true", help="只扫描暂存区")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    private = load_private_rules()
    problems = 0
    files = candidates(args.staged)
    for path in files:
        for reason in path_violations(path):
            problems += 1
            print(f"BLOCK {path}: {reason}")
        for number, reason in text_violations(path, private):
            problems += 1
            print(f"BLOCK {path}:{number}: {reason}")

    if problems:
        print(f"\n{problems} 处越界内容。按 docs/DISTRIBUTION.md 处理后再提交；"
              f"确属说明性文字可在该行加 `{ALLOW_MARKER}` 标记。", file=sys.stderr)
        return 1
    if not args.quiet:
        print(f"PASS 已扫描 {len(files)} 个文件；{private.describe()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
