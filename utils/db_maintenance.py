"""Periodic retention and compaction of the scheduler and history databases."""

import logging
import os
import sqlite3
import threading
import time
from contextlib import closing

from filelock import FileLock, Timeout

DAY = 86400
PRUNABLE_STATES = ("completed", "failed", "cancelled", "worker_lost")
# Prompts that recovery, delivery retry, cloud upload or disk accounting may still need.
PROTECTION_QUERIES = (
    "SELECT DISTINCT prompt_id FROM scheduler_cloud_calls WHERE state NOT IN ('succeeded','failed','cancelled')",
    "SELECT DISTINCT prompt_id FROM scheduler_api_recovery WHERE state='pending'",
    "SELECT prompt_id FROM scheduler_delivery_retries WHERE state IN ('retryable','requeued')",
    "SELECT prompt_id FROM scheduler_cloud_tasks WHERE cloud_status IN ('pending','uploading')",
    "SELECT prompt_id FROM scheduler_disk_reservations",
)
ACTIVE_JOBS_QUERY = (
    "SELECT 1 FROM scheduler_jobs WHERE status IN ('queued','waiting') "
    "OR (status = 'running' AND COALESCE(heartbeat_at, started_at, submitted_at) > ?) LIMIT 1"
)
# A running row without a heartbeat for this long is a leftover of a dead worker.
ACTIVE_HEARTBEAT_SECONDS = 600
VACUUM_MIN_FREE_RATIO = 0.25
VACUUM_MIN_FREE_BYTES = 16 * 1024 * 1024

logger = logging.getLogger("ComfyUI-Account-Manager")


def _connect(path):
    connection = sqlite3.connect(path, timeout=15, isolation_level=None)
    connection.execute("PRAGMA busy_timeout=15000")
    return connection


def _protected_prompts(connection):
    prompts = set()
    for query in PROTECTION_QUERIES:
        try:
            prompts.update(row[0] for row in connection.execute(query))
        except sqlite3.OperationalError:
            pass  # table not created in this deployment
    return prompts


def prune_scheduler_jobs(path, retention_days, now=None, batch=200):
    """Delete finished jobs older than retention_days with their logs; return the count."""
    if retention_days <= 0 or not os.path.exists(path):
        return 0
    cutoff = (now if now is not None else time.time()) - retention_days * DAY
    placeholders = ",".join("?" * len(PRUNABLE_STATES))
    deleted = 0
    with closing(_connect(path)) as connection:
        protected = _protected_prompts(connection)
        candidates = [
            row[0]
            for row in connection.execute(
                f"SELECT prompt_id FROM scheduler_jobs WHERE status IN ({placeholders}) "
                "AND COALESCE(finished_at, submitted_at) < ? ORDER BY sequence",
                (*PRUNABLE_STATES, cutoff),
            )
            if row[0] not in protected
        ]
        for start in range(0, len(candidates), batch):
            chunk = candidates[start:start + batch]
            marks = ",".join("?" * len(chunk))
            connection.execute("BEGIN IMMEDIATE")
            try:
                # Re-check the state inside the write lock: a job could have been requeued.
                result = connection.execute(
                    f"DELETE FROM scheduler_jobs WHERE prompt_id IN ({marks}) "
                    f"AND status IN ({placeholders}) AND COALESCE(finished_at, submitted_at) < ?",
                    (*chunk, *PRUNABLE_STATES, cutoff),
                )
                deleted += result.rowcount
                for table in ("scheduler_job_logs", "scheduler_api_logs"):
                    connection.execute(
                        f"DELETE FROM {table} WHERE prompt_id IN ({marks}) AND prompt_id NOT IN "
                        "(SELECT prompt_id FROM scheduler_jobs)",
                        chunk,
                    )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
    return deleted


def vacuum_if_fragmented(path, require_idle_scheduler=False):
    """Run VACUUM when free pages are a large part of the file; return True if it ran."""
    if not os.path.exists(path):
        return False
    with closing(_connect(path)) as connection:
        page_size = connection.execute("PRAGMA page_size").fetchone()[0]
        pages = connection.execute("PRAGMA page_count").fetchone()[0]
        free = connection.execute("PRAGMA freelist_count").fetchone()[0]
        if not pages or free * page_size < VACUUM_MIN_FREE_BYTES or free / pages < VACUUM_MIN_FREE_RATIO:
            return False
        if require_idle_scheduler and connection.execute(
            ACTIVE_JOBS_QUERY, (time.time() - ACTIVE_HEARTBEAT_SECONDS,)
        ).fetchone():
            return False
        connection.execute("VACUUM")
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return True


class DatabaseMaintenance:
    """Prune and compact the databases at startup and then every interval."""

    def __init__(
        self,
        scheduler_path=None,
        history_store=None,
        history_max_items=0,
        retention_days=0,
        vacuum=False,
        lock_path=None,
        initial_delay=120,
        interval=DAY,
    ):
        self.scheduler_path = scheduler_path
        self.history_store = history_store
        self.history_max_items = history_max_items
        self.retention_days = retention_days
        self.vacuum = vacuum
        self.lock = FileLock(lock_path, timeout=0) if lock_path else None
        self.initial_delay = initial_delay
        self.interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="account-manager-db-maintenance", daemon=True)

    @property
    def enabled(self):
        return bool(self.retention_days > 0 or self.vacuum or self.history_max_items)

    def start(self):
        if self.enabled:
            self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        delay = self.initial_delay
        while not self._stop.wait(delay):
            delay = self.interval
            try:
                if self.lock is None:
                    self.run_once()
                else:
                    with self.lock:
                        self.run_once()
            except Timeout:
                pass  # another ComfyUI instance is doing the same work
            except Exception:
                logger.exception("Database maintenance failed")

    def run_once(self):
        if self.scheduler_path and self.retention_days > 0:
            deleted = prune_scheduler_jobs(self.scheduler_path, self.retention_days)
            if deleted:
                logger.info("Removed %d finished scheduler jobs older than %d days", deleted, self.retention_days)
        if self.history_store is not None and self.history_max_items:
            removed = self.history_store.trim(self.history_max_items)
            if removed:
                logger.info("Removed %d history entries above the %d item limit", removed, self.history_max_items)
        if self.vacuum:
            if self.scheduler_path and vacuum_if_fragmented(self.scheduler_path, require_idle_scheduler=True):
                logger.info("Compacted %s", self.scheduler_path)
            if self.history_store is not None and vacuum_if_fragmented(self.history_store.database):
                logger.info("Compacted %s", self.history_store.database)
