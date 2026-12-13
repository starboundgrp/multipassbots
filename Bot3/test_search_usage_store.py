import json
from datetime import date
from pathlib import Path
import tempfile
import unittest

try:
    from search_usage_store import get_daily_search_count, record_search
except ModuleNotFoundError:
    from Bot3.search_usage_store import get_daily_search_count, record_search


class SearchUsageStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.path = str(Path(self.temporary_directory.name) / "usage.json")
        self.today = date(2026, 9, 16)

    def test_records_searches_per_user(self):
        self.assertEqual(get_daily_search_count(self.path, 123, self.today), 0)
        self.assertEqual(record_search(self.path, 123, self.today), 1)
        self.assertEqual(record_search(self.path, 123, self.today), 2)
        self.assertEqual(record_search(self.path, 456, self.today), 1)
        self.assertEqual(get_daily_search_count(self.path, 123, self.today), 2)
        self.assertEqual(get_daily_search_count(self.path, 456, self.today), 1)

    def test_new_day_resets_count_and_removes_stale_entries(self):
        yesterday = date(2026, 9, 15)
        record_search(self.path, 123, yesterday)
        record_search(self.path, 456, yesterday)

        self.assertEqual(get_daily_search_count(self.path, 123, self.today), 0)
        self.assertEqual(record_search(self.path, 123, self.today), 1)

        with open(self.path, "r", encoding="utf-8") as usage_file:
            stored = json.load(usage_file)
        self.assertEqual(stored, {"123": {"count": 1, "date": "2026-09-16"}})

    def test_invalid_entries_do_not_break_the_counter(self):
        with open(self.path, "w", encoding="utf-8") as usage_file:
            json.dump({"123": {"date": self.today.isoformat(), "count": "bad"}}, usage_file)

        self.assertEqual(get_daily_search_count(self.path, 123, self.today), 0)
        self.assertEqual(record_search(self.path, 123, self.today), 1)


if __name__ == "__main__":
    unittest.main()
