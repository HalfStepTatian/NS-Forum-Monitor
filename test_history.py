import tempfile
import unittest
from pathlib import Path
import history


class HistoryTests(unittest.TestCase):
    def test_record_limit_clear_and_corrupt_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(history.load(root), [])

            site = {"id": "dmit", "name": "DMIT 补货", "type": "dmit"}
            plan = {
                "id": "253",
                "title": "LAX.AS3.Pro.TINY",
                "price": "$11.9/月",
                "tags": ["美国洛杉矶", "Pro 精品线路"],
                "link": "https://www.dmit.io/cart.php?a=add&pid=253",
                "event_time": "2027-01-01 12:00:00",
            }
            item = history.record(root, site, plan, action="restock", notified=True, via="实时")
            self.assertEqual(item["merchant"], "DMIT")
            self.assertEqual(item["action"], "restock")
            self.assertTrue(item["notified"])
            self.assertEqual(len(history.load(root)), 1)

            # Cap at MAX_ITEMS
            for i in range(history.MAX_ITEMS + 10):
                history.record(root, site, dict(plan, id=str(i), title=f"P-{i}"), action="soldout", notified=False, via="快照校准")
            items = history.load(root)
            self.assertEqual(len(items), history.MAX_ITEMS)
            self.assertEqual(items[0]["title"], f"P-{history.MAX_ITEMS + 9}")

            history.clear(root)
            self.assertEqual(history.load(root), [])

            # Corrupt JSON safely returns []
            (root / history.PATH_NAME).write_text("{bad json", encoding="utf-8")
            self.assertEqual(history.load(root), [])


if __name__ == "__main__":
    unittest.main()
