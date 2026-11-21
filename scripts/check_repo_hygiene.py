"""Fail the build when private material would enter the public repository.

Three rule families, because a public source release leaks in three ways:

1. paths that must stay local (``.workbuddy/``, ``config/``, ``profiles/`` …);
2. machine-specific absolute paths and account names copy-pasted into source;
3. personal goals, preference words and real sample text.

A line may opt out with the marker ``hygiene: allow`` when it is documentation
*about* the ban rather than an instance of it.

Usage:
  python scripts/check_repo_hygiene.py            # every tracked file
  python scripts/check_repo_hygiene.py --staged   # only files staged for commit
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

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
    ".pfx", ".ppk", ".tsbuildinfo",
)

# Dumps of the whole project and review packages have leaked here before.
FORBIDDEN_NAME_PATTERNS = (
    re.compile(r"^project_dump"),
    re.compile(r"^review_package"),
)

# Machine-specific paths. Kept as character classes rather than literal
# strings so this file does not match itself.
TEXT_RULES = (
    ("windows-user-path", re.compile(r"[A-Za-z]:[\\/]{1,2}Users[\\/][^\\/\s\"']+")),
    ("workspace-absolute-path", re.compile(r"[A-Za-z]:[\\/]{1,2}[REDACTED][\\/]?", re.IGNORECASE)),
    ("posix-home-record", re.compile(r"/home/(?!user|runner|ubuntu|vscode)[a-z][a-z0-9_-]{2,}/")),
)

# Personal goals, preference words and real sample markers used before the
# codebase was desensitised. Generic interest words are deliberately absent:
# the fixture corpus may legitimately discuss any public topic.
# Written as escapes so this file never matches itself.
PERSONAL_TERMS = (
    "\u5973\u751f\u642d\u5b50",
    "\u5c0f\u8d1d",
    "\u5973\u8d1d",
)

ALLOW_MARKER = "hygiene: allow"
TEXT_SUFFIXES = {
    ".py", ".md", ".json", ".jsonl", ".ts", ".tsx", ".js", ".cjs", ".mjs",
    ".css", ".html", ".ps1", ".bat", ".cmd", ".vbs", ".sh", ".yml", ".yaml",
    ".toml", ".txt", ".example", "",
}


def _git(*args):
    result = subprocess.run(
        ["git", "-C", str(ROOT), *args],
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


def text_violations(path):
    """Line-level scan; binary and unsupported files are skipped, not trusted."""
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
                findings.append((number, f"本机路径/账号泄露（{name}）"))
        for term in PERSONAL_TERMS:
            if term in line:
                findings.append((number, f"个人偏好词（{term}）"))
    return findings


def main(argv=None):
    parser = argparse.ArgumentParser(description="公开仓库脱敏门禁")
    parser.add_argument("--staged", action="store_true", help="只扫描暂存区")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    problems = 0
    files = candidates(args.staged)
    for path in files:
        for reason in path_violations(path):
            problems += 1
            print(f"BLOCK {path}: {reason}")
        for number, reason in text_violations(path):
            problems += 1
            print(f"BLOCK {path}:{number}: {reason}")

    if problems:
        print(f"\n{problems} 处越界内容。按 docs/DISTRIBUTION.md 处理后再提交；"
              f"确属说明性文字可在该行加 `{ALLOW_MARKER}` 标记。", file=sys.stderr)
        return 1
    if not args.quiet:
        print(f"PASS 已扫描 {len(files)} 个文件，未发现越界路径或敏感词")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
