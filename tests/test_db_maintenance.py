import os
import pathlib
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import closing

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "utils"))

from db_maintenance import DAY, prune_history_assets, prune_scheduler_jobs, vacuum_if_fragmented  # noqa: E402
from history_store import HistoryStore  # noqa: E402
from scheduler_store import SchedulerStore  # noqa: E402

NOW = time.time()


def add_job(path, prompt_id, status, finished_days_ago, payload="[]"):
    finished = NOW - finished_days_ago * DAY
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "INSERT INTO scheduler_jobs (prompt_id, owner_id, priority, payload, status, "
            "concurrency_limit, submitted_at, finished_at) VALUES (?, 'u', 0, ?, ?, 1, ?, ?)",
            (prompt_id, payload, status, finished - 60, finished),
        )
        db.execute(
            "INSERT INTO scheduler_job_logs (prompt_id, log_file, start_offset, end_offset, content, "
            "content_bytes, captured_at) VALUES (?, 'x.log', 0, 1, x'00', 1, ?)",
            (prompt_id, finished),
        )


def job_ids(path):
    with closing(sqlite3.connect(path)) as db:
        return {row[0] for row in db.execute("SELECT prompt_id FROM scheduler_jobs")}


class SchedulerRetentionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "scheduler.sqlite3")
        SchedulerStore(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_prunes_only_old_unprotected_finished_jobs(self):
        add_job(self.path, "old-done", "completed", 40)
        add_job(self.path, "old-failed", "failed", 40)
        add_job(self.path, "recent-done", "completed", 5)
        add_job(self.path, "old-running", "running", 40)
        add_job(self.path, "old-recovering", "worker_lost", 40)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE scheduler_api_recovery (prompt_id TEXT, state TEXT)")
            db.execute("INSERT INTO scheduler_api_recovery VALUES ('old-recovering', 'pending')")

        deleted = prune_scheduler_jobs(self.path, 30, now=NOW)

        self.assertEqual(deleted, 2)
        self.assertEqual(job_ids(self.path), {"recent-done", "old-running", "old-recovering"})
        with closing(sqlite3.connect(self.path)) as db:
            logs = {row[0] for row in db.execute("SELECT prompt_id FROM scheduler_job_logs")}
        self.assertEqual(logs, {"recent-done", "old-running", "old-recovering"})

    def test_zero_retention_keeps_everything(self):
        add_job(self.path, "old-done", "completed", 400)
        self.assertEqual(prune_scheduler_jobs(self.path, 0, now=NOW), 0)
        self.assertEqual(job_ids(self.path), {"old-done"})


class VacuumTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "scheduler.sqlite3")
        SchedulerStore(self.path)
        big = "x" * 200_000
        for index in range(120):
            add_job(self.path, f"job-{index}", "completed", 40, payload=big)
        prune_scheduler_jobs(self.path, 30, now=NOW)

    def tearDown(self):
        self.tmp.cleanup()

    def test_vacuum_shrinks_fragmented_database(self):
        before = os.path.getsize(self.path)
        self.assertTrue(vacuum_if_fragmented(self.path, require_idle_scheduler=True))
        self.assertLess(os.path.getsize(self.path), before / 4)
        self.assertFalse(vacuum_if_fragmented(self.path))

    def test_vacuum_waits_for_idle_scheduler(self):
        add_job(self.path, "active", "queued", 0)
        self.assertFalse(vacuum_if_fragmented(self.path, require_idle_scheduler=True))

    def test_stale_running_row_does_not_block_vacuum(self):
        add_job(self.path, "dead-worker", "running", 40)
        self.assertTrue(vacuum_if_fragmented(self.path, require_idle_scheduler=True))


class HistoryTrimTests(unittest.TestCase):
    def test_trim_keeps_newest_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = HistoryStore(os.path.join(tmp, "history.sqlite3"))
            for index in range(5):
                store.save(f"p{index}", {"user_id": "u", "prompt": [0, f"p{index}", {}, {}, []]}, 100)
            self.assertEqual(store.trim(2), 3)
            self.assertEqual(list(store.load(100)), ["p3", "p4"])


class HistoryAssetsCleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.output = os.path.join(self.tmp.name, "output")
        self.scheduler = os.path.join(self.tmp.name, "scheduler.sqlite3")
        SchedulerStore(self.scheduler).upsert_asset(
            "asset-gone", "u", "gone", 0, {"subfolder": "alice/history_assets/gone", "filename": "a.png"}
        )
        SchedulerStore(self.scheduler).upsert_asset(
            "asset-output", "u", "gone", 0, {"subfolder": "alice", "filename": "b.png"}
        )
        for prompt_id, age in (("kept", 7200), ("gone", 7200), ("fresh", 60)):
            folder = os.path.join(self.output, "alice", "history_assets", prompt_id)
            os.makedirs(folder)
            pathlib.Path(folder, "a.png").write_bytes(b"x")
            os.utime(folder, (NOW - age, NOW - age))
        pathlib.Path(self.output, "alice", "b.png").write_bytes(b"x")

    def tearDown(self):
        self.tmp.cleanup()

    def test_removes_only_old_folders_without_history(self):
        forgotten = []
        removed = prune_history_assets(
            self.output, {"kept"}, self.scheduler, now=NOW, forget_assets=forgotten.extend
        )

        self.assertEqual(removed, 1)
        assets = pathlib.Path(self.output, "alice", "history_assets")
        self.assertEqual(sorted(p.name for p in assets.iterdir()), ["fresh", "kept"])
        self.assertTrue(pathlib.Path(self.output, "alice", "b.png").exists())
        self.assertEqual(forgotten, [str(assets / "gone" / "a.png")])
        with closing(sqlite3.connect(self.scheduler)) as db:
            ids = {row[0] for row in db.execute("SELECT asset_id FROM scheduler_assets")}
        self.assertEqual(ids, {"asset-output"})


if __name__ == "__main__":
    unittest.main()
