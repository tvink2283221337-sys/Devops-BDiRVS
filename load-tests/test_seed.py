import unittest
from urllib.error import HTTPError
from unittest.mock import Mock

import seed


class SeedTests(unittest.TestCase):
    def test_complete_synthetic_dataset(self):
        readers = [seed.reader(n, "fixture") for n in range(1, seed.READERS + 1)]
        self.assertEqual(len({r["username"] for r in readers}), 20_000)
        self.assertEqual(len({r["email"] for r in readers if r["email"].endswith("@example.org")}), 20_000)
        titles = {seed.book(n)["title"] for n in range(1, seed.TITLES + 1)}
        self.assertEqual(len(titles), 50_000)
        self.assertEqual(sum(seed.quantity(n) for n in range(1, seed.TITLES + 1)), 150_000)
        self.assertEqual(seed.quantity(1), 1)

    def test_resume_keeps_existing_title_and_copies(self):
        gateway = Mock()
        gateway.send.side_effect = [
            {"items": [{"id": 17, "title": seed.book(1)["title"], "archived_at": None}]},
            {"total": 1},
        ]
        self.assertEqual(seed.ensure_book(gateway, 1), 17)
        self.assertEqual(gateway.send.call_count, 2)

    def test_copy_creation_has_stable_key(self):
        def insert():
            gateway = Mock()
            gateway.send.side_effect = [{"items": []}, {"id": 23}, {"total": 0}, {"items": []}]
            self.assertEqual(seed.ensure_book(gateway, 3), 23)
            args = gateway.send.call_args
            self.assertEqual(args.args[2]["quantity"], 3)
            return args.kwargs["key"]
        self.assertEqual(insert(), insert())

    def test_reader_conflict_must_match(self):
        gateway = Mock()
        gateway.send.side_effect = [HTTPError(None, 409, "conflict", {}, None), {"items": []}]
        with self.assertRaisesRegex(RuntimeError, "Conflicting account"):
            seed.ensure_reader(gateway, 1, "fixture")

    def test_inconsistent_copies_stop_seed(self):
        gateway = Mock()
        gateway.send.side_effect = [{"items": []}, {"id": 45}, {"total": 2}]
        with self.assertRaisesRegex(RuntimeError, "Unexpected number"):
            seed.ensure_book(gateway, 4)
