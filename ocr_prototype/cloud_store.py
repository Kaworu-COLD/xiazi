"""Optional MySQL history and Redis cache with bounded, fault-tolerant work."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import threading
import time
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)
_CACHE_TTL_DEFAULT = 3600
_CONNECT_RETRY_DELAY = 30
_HISTORY_QUEUE_LIMIT = 64
_HISTORY_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS query_history ("
    "id BIGINT AUTO_INCREMENT PRIMARY KEY, user_id VARCHAR(64) NOT NULL,"
    "kind VARCHAR(32) NOT NULL, query_hash CHAR(64) NOT NULL,"
    "result_hash CHAR(64), latency_ms INT, cache_hit TINYINT(1) DEFAULT 0,"
    "created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,"
    "INDEX idx_user_time (user_id, created_at)"
    ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class CloudStore:
    """One shared instance; each backend has its own serialized connection.

    Status reports the last observed state and never probes a backend. History
    is best-effort: a single daemon consumes a bounded queue containing hashes,
    and pending entries may be dropped at shutdown or when the queue is full.
    """

    def __init__(self, database_url: str | None = None, redis_url: str | None = None) -> None:
        self._database_url = (os.environ.get("XIAZI_DATABASE_URL", "")
                              if database_url is None else database_url).strip()
        self._redis_url = (os.environ.get("XIAZI_REDIS_URL", "")
                           if redis_url is None else redis_url).strip()
        self._mysql: Any = None
        self._redis: Any = None
        self._mysql_ready = self._redis_ready = self._schema_checked = False
        self._mysql_retry_after = self._redis_retry_after = 0.0
        self._lock = threading.Lock()
        self._redis_lock = threading.Lock()
        self._worker_lock = threading.Lock()
        self._metrics_lock = threading.Lock()
        self._history = queue.Queue(maxsize=_HISTORY_QUEUE_LIMIT)
        self._worker: threading.Thread | None = None
        self._closed = threading.Event()
        self._metrics = dict(history_writes=0, history_dropped=0, cache_hits=0, cache_misses=0)

    _digest = staticmethod(_digest)

    @property
    def mysql_enabled(self) -> bool:
        return self._mysql_ready

    @property
    def redis_enabled(self) -> bool:
        return self._redis_ready

    @property
    def enabled(self) -> bool:
        return self._mysql_ready or self._redis_ready

    def _count(self, name: str) -> None:
        with self._metrics_lock:
            self._metrics[name] += 1

    def status(self) -> dict:
        """Return redacted last-known connection state without network I/O."""
        def state(configured, ready, retry_after):
            if self._closed.is_set():
                return "closed"
            return ("unconfigured" if not configured else "connected" if ready
                    else "degraded" if retry_after else "not_checked")
        with self._metrics_lock:
            metrics = self._metrics.copy()
        return {
            "history": {"configured": bool(self._database_url),
                        "status": state(self._database_url, self._mysql_ready, self._mysql_retry_after),
                        "writes": metrics["history_writes"],
                        "dropped": metrics["history_dropped"],
                        "queue_depth": self._history.qsize(),
                        "stores_query_text": False, "stores_images": False},
            "cache": {"configured": bool(self._redis_url),
                      "status": state(self._redis_url, self._redis_ready, self._redis_retry_after),
                      "hits": metrics["cache_hits"], "misses": metrics["cache_misses"]},
            "network_probe_performed": False,
        }

    @staticmethod
    def _close_client(client) -> None:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    def _failed(self, backend: str, exc: Exception) -> None:
        client_name = "_" + backend
        self._close_client(getattr(self, client_name))
        setattr(self, client_name, None)
        setattr(self, client_name + "_ready", False)
        setattr(self, client_name + "_retry_after", time.monotonic() + _CONNECT_RETRY_DELAY)
        if backend == "mysql":
            self._schema_checked = False
        # Driver error messages may include endpoint or credential information.
        logger.warning("%s unavailable (%s); retry deferred.", backend, type(exc).__name__)

    def _init_mysql(self) -> None:
        if (self._closed.is_set() or self._mysql_ready or not self._database_url
                or time.monotonic() < self._mysql_retry_after):
            return
        try:
            import pymysql
            self._mysql = pymysql.connect(
                **self._parse_mysql_url(self._database_url), charset="utf8mb4",
                connect_timeout=5, read_timeout=8, write_timeout=8, autocommit=True)
            self._mysql_ready = True
        except Exception as exc:
            self._failed("mysql", exc)

    def _init_redis(self) -> None:
        if (self._closed.is_set() or self._redis_ready or not self._redis_url
                or time.monotonic() < self._redis_retry_after):
            return
        try:
            import redis
            self._redis = redis.Redis.from_url(
                self._redis_url, socket_connect_timeout=1, socket_timeout=1)
            self._redis.ping()
            self._redis_ready = True
        except Exception as exc:
            self._failed("redis", exc)

    @staticmethod
    def _parse_mysql_url(url: str) -> dict:
        from urllib.parse import unquote, urlsplit
        parts = urlsplit(url)
        if parts.scheme not in ("mysql", "mysql+pymysql") or not parts.hostname:
            raise ValueError("Expected a MySQL URL with a hostname.")
        return {"host": parts.hostname, "port": parts.port or 3306,
                "user": unquote(parts.username or "root"),
                "password": unquote(parts.password or ""),
                "database": unquote(parts.path.lstrip("/")) or "xiazi"}

    def _ensure_schema(self) -> None:
        if not self._schema_checked:
            with self._mysql.cursor() as cur:
                cur.execute(_HISTORY_SCHEMA)
            self._schema_checked = True

    def cache_get(self, key: str) -> Any | None:
        if not key:
            return None
        with self._redis_lock:
            self._init_redis()
            if not self._redis_ready:
                return None
            try:
                raw = self._redis.get(f"xiazi:{key}")
            except Exception as exc:
                self._failed("redis", exc)
                return None
            if raw is None:
                self._count("cache_misses")
                return None
            try:
                value = json.loads(raw)
            except (ValueError, TypeError, UnicodeError):
                self._count("cache_misses")
                return None
            self._count("cache_hits")
            return value

    def cache_set(self, key: str, value: Any, ttl: int = _CACHE_TTL_DEFAULT) -> bool:
        if not key or type(ttl) is not int or ttl <= 0:
            return False
        try:
            encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError):
            return False
        with self._redis_lock:
            self._init_redis()
            if not self._redis_ready:
                return False
            try:
                self._redis.setex(f"xiazi:{key}", ttl, encoded)
                return True
            except Exception as exc:
                self._failed("redis", exc)
                return False

    @staticmethod
    def _history_row(user_id, kind, query, result_hash, latency_ms, cache_hit):
        return (user_id[:64], kind[:32], _digest(query) if query else "",
                result_hash, latency_ms, int(bool(cache_hit)))

    def _write_history(self, row) -> None:
        with self._lock:
            self._init_mysql()
            if not self._mysql_ready:
                self._count("history_dropped")
                return
            try:
                self._ensure_schema()
                with self._mysql.cursor() as cur:
                    cur.execute(
                        "INSERT INTO query_history "
                        "(user_id,kind,query_hash,result_hash,latency_ms,cache_hit) "
                        "VALUES (%s,%s,%s,%s,%s,%s)", row)
                self._count("history_writes")
            except Exception as exc:
                self._failed("mysql", exc)
                self._count("history_dropped")

    def record_query(self, user_id: str, kind: str, query: str,
                     result_hash: str | None = None, latency_ms: int | None = None,
                     cache_hit: bool = False) -> None:
        if not self._database_url or self._closed.is_set():
            return
        self._write_history(self._history_row(
            user_id, kind, query, result_hash, latency_ms, cache_hit))

    def _consume_history(self) -> None:
        while not self._closed.is_set():
            try:
                row = self._history.get(timeout=0.25)
            except queue.Empty:
                continue
            try:
                self._write_history(row)
            finally:
                self._history.task_done()

    def record_query_async(self, user_id: str, kind: str, query: str,
                           result_hash: str | None = None, latency_ms: int | None = None,
                           cache_hit: bool = False) -> None:
        if not self._database_url or self._closed.is_set():
            return
        row = self._history_row(user_id, kind, query, result_hash, latency_ms, cache_hit)
        with self._worker_lock:
            if self._closed.is_set():
                return
            try:
                self._history.put_nowait(row)
            except queue.Full:
                self._count("history_dropped")
                return
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._consume_history,
                                                name="xiazi-query-history", daemon=True)
                self._worker.start()

    def cached(self, key: str, producer: Callable[[], Any],
               ttl: int = _CACHE_TTL_DEFAULT) -> tuple[Any, bool]:
        value = self.cache_get(key)
        if value is not None:
            return value, True
        value = producer()
        self.cache_set(key, value, ttl)
        return value, False

    def close(self) -> None:
        with self._worker_lock:
            self._closed.set()
            while True:
                try:
                    self._history.get_nowait()
                except queue.Empty:
                    break
                self._count("history_dropped")
                self._history.task_done()
        with self._lock:
            self._close_client(self._mysql)
            self._mysql = None
            self._mysql_ready = self._schema_checked = False
        with self._redis_lock:
            self._close_client(self._redis)
            self._redis = None
            self._redis_ready = False


_store: CloudStore | None = None
_store_lock = threading.Lock()


def get_store() -> CloudStore:
    global _store
    with _store_lock:
        if _store is None:
            _store = CloudStore()
        return _store
