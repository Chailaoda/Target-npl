"""跨平台、跨批次的全局日预算控制器。

每日预算以 UTC 日期为周期，通过 JSON 文件持久化。
采集和分析组件各自实例化，共享同一天的预算文件。
每次读写均从磁盘加载最新数据，避免多实例缓存覆盖。

并发批次先 reserve 再调用模型，结束后 release 未使用的部分：额度是
"先占后用"的，两个批次不会在读写间隙里同时读到同一个余额。
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import time

from .task_service import atomic_json

logger = logging.getLogger("budget")

_DEFAULT_BUDGET = {
    "daily_api_calls": 2000,
    "daily_collection_posts": 500,
}
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Atomic replace on Windows can briefly hold the target file, so a read that
# races a writer must retry instead of declaring the budget corrupt.
_LOAD_ATTEMPTS = 4
_LOAD_RETRY_SECONDS = 0.02


def _utctoday():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class BudgetController:
    def __init__(self, root, config=None):
        self.root = Path(root).resolve()
        self.config = {**_DEFAULT_BUDGET, **(config or {})}
        self._budget_dir = self.root / "data/budget"
        self._budget_dir.mkdir(parents=True, exist_ok=True)

    def _path(self, date):
        return self._budget_dir / f"{date}.json"

    @contextmanager
    def _exclusive(self):
        """Short cross-process lock so all read-modify-write updates serialize.

        The lock file is persistent and the OS owns the byte lock: a crashed
        process releases it automatically. Creating/unlinking a lock file per
        call races on Windows (a waiter can delete the new owner's file), so the
        handle itself is the authority here.
        """
        lock = self._budget_dir / "budget.lock"
        stream = lock.open("a+b")
        try:
            if stream.tell() == 0:
                stream.write(b"0")
                stream.flush()
            deadline = time.monotonic() + 5
            while True:
                try:
                    stream.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.02)
            try:
                yield
            finally:
                stream.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        finally:
            stream.close()

    def _load_date(self, date):
        """Read one day's file, tolerating a replace that is still in flight."""
        if not _DATE_RE.match(date):
            raise ValueError(f"预算日期无效：{date}")
        path = self._path(date)
        if not path.exists():
            return self._new(date)
        for attempt in range(_LOAD_ATTEMPTS):
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                logger.warning("预算文件损坏，重新初始化：%s", path.name)
                return self._new(date)
            except OSError:
                # A concurrent os.replace holds the handle for a few ms.
                if attempt == _LOAD_ATTEMPTS - 1:
                    logger.warning("预算文件暂不可读，按空预算继续：%s", path.name)
                    return self._new(date)
                time.sleep(_LOAD_RETRY_SECONDS)
        return self._new(date)

    def _load(self):
        return self._load_date(_utctoday())

    def _new(self, date):
        return {
            "date": date,
            "api_calls": 0,
            "collection_posts": 0,
            "by_platform": {},
            "rounds": 0,
            "created_at": _utcnow(),
        }

    def _save(self, data):
        data["updated_at"] = _utcnow()
        atomic_json(self._path(data["date"]), data)

    def reserve_api_calls(self, count, with_date=False):
        """Reserve up to `count` calls atomically; returns how many were granted.

        ``with_date=True`` also returns the budget date the calls were charged
        to. A batch that spans UTC midnight must release against that same file:
        releasing against "today" would refund tomorrow's budget for calls that
        never touched it.
        """
        count = max(0, int(count))
        if count == 0:
            granted, date = 0, _utctoday()
        else:
            with self._exclusive():
                data = self._load()
                date = data["date"]
                remaining = max(0, self.config["daily_api_calls"] - data["api_calls"])
                granted = min(count, remaining)
                if granted:
                    data["api_calls"] += granted
                    self._save(data)
        if granted < count:
            logger.warning("今日模型额度不足，仅获批 %d/%d 次调用", granted, count)
        return (granted, date) if with_date else granted

    def release_api_calls(self, count, date=None):
        """Give back reserved but unused calls to the day they were charged to."""
        count = max(0, int(count))
        if count == 0:
            return 0
        with self._exclusive():
            data = self._load_date(date or _utctoday())
            released = min(count, data["api_calls"])
            if released:
                data["api_calls"] -= released
                self._save(data)
        return released

    def available_api_calls(self):
        """返回今日剩余 API 调用配额。"""
        with self._exclusive():
            data = self._load()
            return max(0, self.config["daily_api_calls"] - data["api_calls"])

    def record_api_calls(self, count):
        """记录已消耗的 API 调用数（调用方未预留时使用）。"""
        if count <= 0:
            return
        with self._exclusive():
            data = self._load()
            data["api_calls"] += count
            self._save(data)
        remaining = self.config["daily_api_calls"] - data["api_calls"]
        if remaining <= 0:
            logger.warning("今日 API 预算已耗尽（%d/%d）",
                           data["api_calls"], self.config["daily_api_calls"])

    def available_collection_posts(self):
        """返回今日剩余采集内容配额。"""
        with self._exclusive():
            data = self._load()
            return max(0, self.config["daily_collection_posts"]
                       - data["collection_posts"])

    def record_collection(self, platform, new_posts):
        """记录平台采集消耗（与分析预留共享同一把锁）。"""
        if new_posts <= 0:
            return
        with self._exclusive():
            data = self._load()
            data["collection_posts"] += new_posts
            bp = data.setdefault("by_platform", {})
            bp[platform] = bp.get(platform, 0) + new_posts
            self._save(data)

    def record_round(self):
        """记录完成的编排轮次。"""
        with self._exclusive():
            data = self._load()
            data["rounds"] += 1
            self._save(data)

    def record_tick(self, collections, round_increment=1):
        """批量记录一轮编排的所有采集消耗和轮次增量，单次磁盘写入。

        collections: list of (platform, new_posts) tuples
        """
        with self._exclusive():
            data = self._load()
            for platform, new_posts in collections:
                if new_posts <= 0:
                    continue
                data["collection_posts"] += new_posts
                bp = data.setdefault("by_platform", {})
                bp[platform] = bp.get(platform, 0) + new_posts
            data["rounds"] += round_increment
            self._save(data)

    def status(self):
        """返回当日预算使用摘要。"""
        with self._exclusive():
            data = self._load()
            api_limit = self.config["daily_api_calls"]
            post_limit = self.config["daily_collection_posts"]
            return {
                "date": data["date"],
                "api_calls": {
                    "used": data["api_calls"],
                    "limit": api_limit,
                    "remaining": max(0, api_limit - data["api_calls"]),
                },
                "collection_posts": {
                    "used": data["collection_posts"],
                    "limit": post_limit,
                    "remaining": max(0, post_limit - data["collection_posts"]),
                },
                "rounds": data["rounds"],
                "by_platform": data.get("by_platform", {}),
                "updated_at": data.get("updated_at"),
            }
