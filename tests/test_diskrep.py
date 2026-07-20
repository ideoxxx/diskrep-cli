import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import diskrep


def write_file(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'x' * size)


class CollectUsageTest(unittest.TestCase):
    def test_totals_sizes_per_child(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_file(root / 'alpha' / 'a.txt', 120)
            write_file(root / 'alpha' / 'b.txt', 80)
            write_file(root / 'beta' / 'c.txt', 50)
            write_file(root / 'loose.txt', 999)
            report = diskrep.collect_usage(root, min_bytes=0)
            names = [entry.name for entry in report.entries]
            self.assertEqual(names, ['alpha', 'beta'])
            self.assertEqual(report.entries[0].size_bytes, 200)
            self.assertEqual(report.entries[0].file_count, 2)
            self.assertEqual(report.total_bytes, 250)

    def test_minimum_filters_small_directories(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_file(root / 'small' / 'a.txt', 10)
            write_file(root / 'large' / 'b.txt', 30)
            report = diskrep.collect_usage(root, min_bytes=20)
            self.assertEqual([entry.name for entry in report.entries], ['large'])

    def test_top_limits_after_sorting(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_file(root / 'one' / 'a.txt', 10)
            write_file(root / 'two' / 'b.txt', 40)
            write_file(root / 'three' / 'c.txt', 20)
            report = diskrep.collect_usage(root, top=2)
            self.assertEqual([entry.name for entry in report.entries], ['two', 'three'])

    def test_missing_minimum_keeps_directory_out(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'empty').mkdir()
            report = diskrep.collect_usage(root, min_bytes=1)
            self.assertEqual(report.entries, [])


class StoreTest(unittest.TestCase):
    def test_save_and_read_recent(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'data'
            write_file(root / 'logs' / 'a.txt', 12)
            report = diskrep.collect_usage(root)
            db_path = Path(temp) / 'reports.sqlite3'
            connection = diskrep.connect(db_path)
            try:
                diskrep.init_db(connection)
                report_id = diskrep.save_report(connection, report)
                rows = diskrep.recent_reports(connection)
            finally:
                connection.close()
            self.assertEqual(report_id, 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['root'], str(root))
            self.assertEqual(rows[0]['total_bytes'], 12)


class CliTest(unittest.TestCase):
    def test_json_output_does_not_save(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'data'
            write_file(root / 'cache' / 'a.txt', 16)
            out = io.StringIO()
            with redirect_stdout(out):
                code = diskrep.main([str(root), '--min-mb', '0', '--no-save', '--json'])
            payload = json.loads(out.getvalue())
            self.assertEqual(code, 0)
            self.assertEqual(payload['entries'][0]['name'], 'cache')
            self.assertEqual(payload['total_bytes'], 16)

    def test_bad_root_returns_two(self):
        with tempfile.TemporaryDirectory() as temp:
            missing = Path(temp) / 'missing'
            with redirect_stdout(io.StringIO()):
                code = diskrep.main([str(missing), '--no-save'])
            self.assertEqual(code, 2)


if __name__ == '__main__':
    unittest.main()
