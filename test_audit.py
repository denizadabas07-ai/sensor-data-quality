import csv
from pathlib import Path
import sqlite3
import tempfile
import unittest

from audit_sensors import audit, write_outputs


FIXTURE = Path(__file__).parent / "examples" / "sensors.csv"


class SensorAuditTests(unittest.TestCase):
    def test_fixture_and_sqlite_outputs(self):
        readings, issues, summary = audit(FIXTURE, 60)
        self.assertEqual((summary["input_rows"], summary["accepted_rows"], summary["rejected_rows"]), (20, 17, 3))
        self.assertEqual(summary["issue_counts"], dict(invalid_row=2, duplicate=1, cadence_gap=2, outlier=2))
        self.assertEqual(next(issue.line for issue in issues if issue.code == "duplicate"), 10)
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            for _ in range(2):
                write_outputs(FIXTURE, output, readings, issues, summary)
            with (output / "issues.csv").open(encoding="utf-8", newline="") as handle:
                self.assertEqual(len(list(csv.DictReader(handle))), 7)
            database = sqlite3.connect(output / "audit.sqlite")
            try:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM readings").fetchone(), (17,))
                self.assertEqual(database.execute("SELECT COUNT(*) FROM issues").fetchone(), (7,))
            finally:
                database.close()
            self.assertIn("Sensor data quality report", (output / "report.html").read_text(encoding="utf-8"))

    def test_offset_required_and_html_escaped(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "sensor.csv"
            source.write_text("sensor_id,timestamp,temperature_c,vibration_mm_s\n"
                              "<tag>,2026-01-01T10:00:00,20,1\n"
                              "<tag>,2026-01-01T10:01:00Z,20,1\n", encoding="utf-8")
            readings, issues, summary = audit(source, 60)
            self.assertEqual(summary["issue_counts"]["invalid_row"], 1)
            self.assertEqual(summary["issue_counts"]["outlier"], 0)
            write_outputs(source, Path(tmp) / "result", readings, issues, summary)
            report = (Path(tmp) / "result" / "report.html").read_text(encoding="utf-8")
            self.assertIn("&lt;tag&gt;", report)
            self.assertNotIn("<tag>", report)

    def test_missing_required_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "sensor.csv"
            source.write_text("sensor_id,timestamp\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Missing required columns"):
                audit(source, 60)


if __name__ == "__main__":
    unittest.main()
