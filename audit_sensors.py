"""Audit sensor CSV data and export a local HTML report and SQLite database."""

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import html
import json
import math
from pathlib import Path
import sqlite3
import statistics
from tempfile import TemporaryDirectory


@dataclass(frozen=True)
class Reading:
    line: int
    sensor_id: str
    timestamp: str
    temperature_c: float
    vibration_mm_s: float


@dataclass(frozen=True)
class Issue:
    line: int
    sensor_id: str
    code: str
    detail: str


COLUMNS = ("sensor_id", "timestamp", "temperature_c", "vibration_mm_s")
METRICS = ("temperature_c", "vibration_mm_s")
READING_SCHEMA = ("line INTEGER NOT NULL, sensor_id TEXT NOT NULL, timestamp TEXT NOT NULL, "
                  "temperature_c REAL NOT NULL, vibration_mm_s REAL NOT NULL, "
                  "PRIMARY KEY (sensor_id, timestamp)")
ISSUE_SCHEMA = "line INTEGER NOT NULL, sensor_id TEXT NOT NULL, code TEXT NOT NULL, detail TEXT NOT NULL"


def parse_reading(row, line):
    if None in row or not all(row[key] and row[key].strip() for key in COLUMNS):
        raise ValueError("Wrong number of fields or a required field is blank.")
    try:
        timestamp = datetime.fromisoformat(row["timestamp"].strip().replace("Z", "+00:00"))
        if timestamp.utcoffset() is None:
            raise ValueError
        stamp = timestamp.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except ValueError as error:
        raise ValueError("Expected an ISO 8601 timestamp with an explicit UTC offset.") from error
    try:
        values = tuple(float(row[key]) for key in METRICS)
    except ValueError as error:
        raise ValueError("Temperature and vibration must be numbers.") from error
    if not all(map(math.isfinite, values)) or values[1] < 0:
        raise ValueError("Values must be finite and vibration cannot be negative.")
    return Reading(line, row["sensor_id"].strip(), stamp, *values)


def load_readings(path):
    readings, issues, seen = [], [], set()
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = csv.DictReader(handle, strict=True)
        names = rows.fieldnames or []
        missing = set(COLUMNS) - set(names)
        if missing or len(set(names)) != len(names):
            raise ValueError(f"Missing required columns or duplicate headers. Missing: {', '.join(sorted(missing)) or 'none'}")
        for row in rows:
            line = rows.line_num
            sensor = (row.get("sensor_id") or "").strip()
            try:
                reading = parse_reading(row, line)
            except ValueError as error:
                issues.append(Issue(line, sensor, "invalid_row", str(error)))
                continue
            key = (reading.sensor_id, reading.timestamp)
            if key in seen:
                issues.append(Issue(line, sensor, "duplicate", "Kept the first valid reading at this UTC instant."))
                continue
            seen.add(key)
            readings.append(reading)
    return readings, issues


def detect_gaps(readings, expected_seconds):
    issues = []
    for previous, current in zip(readings, readings[1:]):
        elapsed = datetime.fromisoformat(current.timestamp) - datetime.fromisoformat(previous.timestamp)
        seconds = elapsed.total_seconds()
        missing_slots = max(0, math.ceil(seconds / expected_seconds) - 1)
        if missing_slots:
            detail = f"{missing_slots} expected slot(s) between {previous.timestamp} and {current.timestamp}."
            issues.append(Issue(current.line, current.sensor_id, "cadence_gap", detail))
    return issues


def detect_outliers(readings, metric):
    if len(readings) < 7:
        return []
    values = [getattr(reading, metric) for reading in readings]
    center = statistics.median(values)
    mad = statistics.median(abs(value - center) for value in values)
    if mad == 0:
        return []
    issues = []
    for reading, value in zip(readings, values):
        modified_z = 0.67448975 * (value - center) / mad
        if abs(modified_z) > 3.5:
            detail = f"{metric}={value:g}, median={center:g}, modified z={modified_z:.2f}."
            issues.append(Issue(reading.line, reading.sensor_id, "outlier", detail))
    return issues


def audit(path, expected_seconds):
    if expected_seconds < 1:
        raise ValueError("Cadence must be at least one second.")
    readings, issues = load_readings(path)
    groups = defaultdict(list)
    for reading in readings:
        groups[reading.sensor_id].append(reading)
    summaries = []
    for sensor, group in sorted(groups.items()):
        group.sort(key=lambda item: item.timestamp)
        for metric in METRICS:
            issues.extend(detect_outliers(group, metric))
        issues.extend(detect_gaps(group, expected_seconds))
        summaries.append({
            "sensor_id": sensor,
            "accepted_readings": len(group),
            "median_temperature_c": round(statistics.median(item.temperature_c for item in group), 3),
            "median_vibration_mm_s": round(statistics.median(item.vibration_mm_s for item in group), 3),
        })
    issues.sort(key=lambda issue: (issue.line, issue.code, issue.detail))
    counts = Counter(item.code for item in issues)
    rejected = counts["invalid_row"] + counts["duplicate"]
    summary = {
        "input_rows": len(readings) + rejected,
        "accepted_rows": len(readings),
        "rejected_rows": rejected,
        "expected_interval_seconds": expected_seconds,
        "issue_counts": {name: counts[name] for name in ("invalid_row", "duplicate", "cadence_gap", "outlier")},
        "sensors": summaries,
    }
    return readings, issues, summary


def table(headings, rows, label):
    headers = "".join(f"<th scope=\"col\">{html.escape(str(cell))}</th>" for cell in headings)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(str(cell))}</td>" for cell in row) + "</tr>"
                   for row in rows)
    return f"<div class=\"scroll\"><table aria-label=\"{html.escape(label)}\"><thead><tr>{headers}</tr></thead><tbody>{body}</tbody></table></div>"


def render_html(source, issues, summary):
    labels = {"invalid_row": "Invalid rows", "duplicate": "Duplicates",
              "cadence_gap": "Cadence gaps", "outlier": "Outlier signals"}
    counts = "".join(f"<li><strong>{count}</strong> {labels[code]}</li>"
                     for code, count in summary["issue_counts"].items())
    sensors = table(["Sensor", "Accepted", "Median °C", "Median vibration (mm/s)"],
                    ((row["sensor_id"], row["accepted_readings"], row["median_temperature_c"],
                      row["median_vibration_mm_s"]) for row in summary["sensors"]), "Sensor summaries")
    details = table(["CSV line", "Sensor", "Issue", "Details"],
                    ((item.line, item.sensor_id, labels[item.code], item.detail) for item in issues), "Issue log")
    escaped_source = html.escape(source.name)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sensor data quality report</title>
<style>
* {{box-sizing:border-box}}
body {{margin:0;background:#f3f5f3;color:#182a23;font:16px/1.5 system-ui,sans-serif}}
main {{max-width:960px;padding:40px 24px;margin:auto}}
h1 {{line-height:1.12;margin:0 0 10px;font-size:clamp(30px,5vw,50px);letter-spacing:-.04em}}
h2 {{margin:30px 0 10px;font-size:21px}}
p {{margin:0 0 14px}}
ul {{list-style:none;display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;padding:0}}
li {{background:#193e32;color:#fff;padding:13px 15px;border-radius:8px}}
li strong {{display:block;font-size:25px}}
.scroll {{overflow-x:auto}}
[aria-label="Issue log"] {{min-width:660px}}
[aria-label="Issue log"] th:nth-child(1) {{width:12%}}
[aria-label="Issue log"] th:nth-child(2) {{width:12%}}
[aria-label="Issue log"] th:nth-child(3) {{width:17%}}
table {{border-collapse:collapse;width:100%;background:#fff;font-size:14px}}
th,td {{text-align:left;padding:9px 11px;border-bottom:1px solid #d4ded6;vertical-align:top}}
th {{background:#dfeae3}}
</style>
</head>
<body><main>
<h1>Sensor data quality report</h1>
<p><strong>{escaped_source}</strong> · {summary['accepted_rows']} accepted of {summary['input_rows']}
· {summary['rejected_rows']} rejected · {summary['expected_interval_seconds']} s cadence</p>
<ul>{counts}</ul>
<h2>Sensor summaries</h2>
{sensors}
<h2>Issue log</h2>
{details}
</main></body></html>
"""


def write_outputs(input_path, output, readings, issues, summary):
    output.mkdir(parents=True, exist_ok=True)
    names = ("summary.json", "issues.csv", "report.html", "audit.sqlite")
    if any(input_path.resolve() == (output / name).resolve() for name in names):
        raise ValueError("The output would overwrite the source CSV.")
    with TemporaryDirectory(dir=output) as staging:
        stage = Path(staging)
        (stage / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        (stage / "report.html").write_text(render_html(input_path, issues, summary), encoding="utf-8")
        with (stage / "issues.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, ["line", "sensor_id", "code", "detail"])
            writer.writeheader()
            writer.writerows(map(asdict, issues))
        database = sqlite3.connect(stage / "audit.sqlite")
        try:
            with database:
                database.execute(f"CREATE TABLE readings ({READING_SCHEMA})")
                database.execute(f"CREATE TABLE issues ({ISSUE_SCHEMA})")
                database.executemany(
                    "INSERT INTO readings VALUES (:line, :sensor_id, :timestamp, :temperature_c, :vibration_mm_s)",
                    map(asdict, readings),
                )
                database.executemany("INSERT INTO issues VALUES (:line, :sensor_id, :code, :detail)",
                                     map(asdict, issues))
        finally:
            database.close()
        for name in names:
            (stage / name).replace(output / name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_file", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--interval-seconds", type=int, default=60)
    args = parser.parse_args()
    try:
        readings, issues, summary = audit(args.csv_file, args.interval_seconds)
        write_outputs(args.csv_file, args.out, readings, issues, summary)
        print(f"{summary['accepted_rows']}/{summary['input_rows']} rows accepted, {len(issues)} issue(s)")
    except (OSError, csv.Error, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"error: {error}\n")


if __name__ == "__main__":
    main()
