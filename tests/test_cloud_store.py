"""Cloud status, bounded query history and backend failure behavior."""

import json
import sys
import threading
import time
import types
import unittest
from unittest.mock import Mock, patch

from cloud_store import CloudStore, _HISTORY_QUEUE_LIMIT


class CloudStoreTests(unittest.TestCase):
    def test_status_is_redacted_and_does_not_connect(self):
        store = CloudStore(
            database_url="mysql://user:secret@db.example/xiazi",
            redis_url="redis://:private@cache.example/0")
        status = store.status()
        self.assertEqual(status["history"]["status"], "not_checked")
        self.assertEqual(status["cache"]["status"], "not_checked")
        self.assertFalse(status["network_probe_performed"])
        self.assertNotIn("secret", json.dumps(status))
        self.assertNotIn("private", json.dumps(status))
        self.assertIsNone(store._mysql)
        self.assertIsNone(store._redis)

    def test_redis_connection_failure_is_retried_after_backoff(self):
        redis_client = Mock()
        redis_client.ping.side_effect = OSError("offline")
        redis_module = types.SimpleNamespace(Redis=Mock())
        redis_module.Redis.from_url.side_effect = lambda *args, **kwargs: redis_client
        store = CloudStore(redis_url="redis://cache.example/0")

        with patch.dict(sys.modules, {"redis": redis_module}), patch("cloud_store.time.monotonic", return_value=100):
            self.assertIsNone(store.cache_get("one"))
            self.assertIsNone(store.cache_get("two"))
            redis_module.Redis.from_url.assert_called_once()
            self.assertEqual(store.status()["cache"]["status"], "degraded")

        with patch.dict(sys.modules, {"redis": redis_module}), patch("cloud_store.time.monotonic", return_value=131):
            self.assertIsNone(store.cache_get("three"))
            self.assertEqual(redis_module.Redis.from_url.call_count, 2)

    def test_cache_corruption_fails_open_and_backend_errors_degrade(self):
        redis_client = Mock()
        redis_client.ping.return_value = True
        redis_client.get.return_value = b"not-json"
        redis_module = types.SimpleNamespace(Redis=Mock())
        redis_module.Redis.from_url.return_value = redis_client
        store = CloudStore(redis_url="redis://cache.example/0")
        with patch.dict(sys.modules, {"redis": redis_module}):
            self.assertIsNone(store.cache_get("broken"))
            self.assertEqual(store.status()["cache"]["hits"], 0)
            redis_client.get.side_effect = OSError("connection lost")
            self.assertIsNone(store.cache_get("offline"))
            self.assertFalse(store.redis_enabled)
            self.assertEqual(store.status()["cache"]["status"], "degraded")

    def test_history_queue_is_bounded_and_contains_only_hashes(self):
        store = CloudStore(database_url="mysql://user:secret@db.example/xiazi")
        for index in range(_HISTORY_QUEUE_LIMIT):
            row = store._history_row("web", "/search", f"private-{index}", None, None, False)
            store._history.put_nowait(row)
        store.record_query_async("web", "/search", "distinct private query")
        self.assertEqual(store._history.qsize(), _HISTORY_QUEUE_LIMIT)
        self.assertEqual(store.status()["history"]["dropped"], 1)
        self.assertTrue(all(len(row[2]) == 64 for row in list(store._history.queue)))

    def test_mysql_writes_are_serialized_and_store_only_hashes(self):
        state_lock = threading.Lock()
        state = {"active": 0, "maximum": 0, "rows": []}

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def execute(self, statement, values=None):
                with state_lock:
                    state["active"] += 1
                    state["maximum"] = max(state["maximum"], state["active"])
                time.sleep(0.005)
                if values:
                    state["rows"].append(values)
                with state_lock:
                    state["active"] -= 1

        connection = Mock()
        connection.cursor.side_effect = Cursor
        pymysql_module = types.SimpleNamespace(connect=Mock(return_value=connection))
        store = CloudStore(database_url="mysql://user:secret@db.example/xiazi")
        with patch.dict(sys.modules, {"pymysql": pymysql_module}):
            workers = [threading.Thread(target=store.record_query,
                                        args=("web", "/search", f"private query {i}"))
                       for i in range(4)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(timeout=5)

        self.assertTrue(all(not worker.is_alive() for worker in workers))
        pymysql_module.connect.assert_called_once()
        self.assertEqual(state["maximum"], 1)
        self.assertEqual(len(state["rows"]), 4)
        self.assertTrue(all(len(row[2]) == 64 for row in state["rows"]))
        self.assertNotIn("private query", repr(state["rows"]))


if __name__ == "__main__":
    unittest.main()
