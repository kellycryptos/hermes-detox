"""Regression tests for EvidenceStore connection reaping.

A connection per calling thread used to be retained for the life of the
process, so every tool call from a worker thread leaked ~2 fds (db + WAL).
These tests pin the reaping behaviour that closes that leak.
"""

import tempfile
import threading
import time
import unittest
from pathlib import Path

from hermes_detox.store import EvidenceStore, set_storage_dir_override


class TestConnectionReaping(unittest.TestCase):
    """Connection handles from dead or idle threads must be released."""

    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp(prefix="detox_reap_"))
        set_storage_dir_override(self.test_dir)
        EvidenceStore._instance = None

    def tearDown(self):
        set_storage_dir_override(None)
        EvidenceStore._instance = None

    def test_handle_from_dead_thread_is_reaped(self):
        store = EvidenceStore(self.test_dir / "detox.db")
        opened = {}

        def worker():
            opened["conn"] = store._get_conn()

        t = threading.Thread(target=worker)
        t.start()
        t.join()
        self.assertEqual(len(store._connections), 1)

        # The next call from a different thread reaps the dead thread's handle.
        conn = store._get_conn()
        self.assertEqual(len(store._connections), 1)
        self.assertIsNot(conn, opened["conn"])
        store.close()

    def test_closed_handle_is_reopened_not_reused(self):
        store = EvidenceStore(self.test_dir / "detox.db")
        first = store._get_conn()
        first.close()
        second = store._get_conn()
        self.assertIsNot(second, first)
        second.execute("SELECT 1")
        store.close()

    def test_idle_handle_from_live_thread_is_reaped(self):
        store = EvidenceStore(self.test_dir / "detox.db")
        store.IDLE_SECONDS = 0
        ready = threading.Event()
        release = threading.Event()

        def worker():
            store._get_conn()
            ready.set()
            release.wait(5)

        t = threading.Thread(target=worker)
        t.start()
        ready.wait(5)
        self.assertEqual(len(store._connections), 1)

        time.sleep(0.01)
        store._reap_connections()
        self.assertEqual(len(store._connections), 0)

        release.set()
        t.join()
        store.close()

    def test_live_handle_within_idle_window_is_kept(self):
        store = EvidenceStore(self.test_dir / "detox.db")
        ready = threading.Event()
        release = threading.Event()

        def worker():
            store._get_conn()
            ready.set()
            release.wait(5)

        t = threading.Thread(target=worker)
        t.start()
        ready.wait(5)

        store._reap_connections()
        self.assertEqual(len(store._connections), 1)

        release.set()
        t.join()
        store.close()

    def test_close_clears_owner_and_usage_maps(self):
        store = EvidenceStore(self.test_dir / "detox.db")
        store._get_conn()
        self.assertEqual(len(store._conn_owner), 1)
        store.close()
        self.assertEqual(store._connections, [])
        self.assertEqual(store._conn_owner, {})
        self.assertEqual(store._conn_used, {})


if __name__ == "__main__":
    unittest.main()
