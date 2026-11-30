# Sensor Data Quality

A Python CLI for reviewing tabular sensor data before analysis. It validates CSV records, normalizes timestamps to UTC, deduplicates readings, checks sampling cadence, and surfaces robust outlier signals per sensor and metric.

![HTML report from the synthetic fixture](examples/report-preview.png)

## Run the included example

Requires Python 3.10 or newer. It uses the standard library.

```bash
python audit_sensors.py examples/sensors.csv --out outputs/demo --interval-seconds 60
python -m unittest -v
```

Open `outputs/demo/report.html` in a browser. The command also writes `summary.json`, `issues.csv`, and `audit.sqlite`. See the checked-in [example summary](examples/summary.json) and [issue log](examples/issues.csv). The database provides `readings` and `issues` tables for follow-up queries.

```sql
SELECT sensor_id, code, COUNT(*) AS occurrences
FROM issues
GROUP BY sensor_id, code
ORDER BY sensor_id, code;
```

## Data and rules

The fictional pump and fan CSV contains 20 rows. Its required fields are `sensor_id`, `timestamp` (ISO 8601 with a UTC offset), `temperature_c`, and `vibration_mm_s`. The first valid row per sensor and UTC instant is retained. Invalid and duplicate rows are logged and excluded from the database's `readings` table.

Cadence checks count the expected sample slots strictly between adjacent accepted readings. They use the previous accepted timestamp as the reference and do not check leading or trailing gaps. A row rejected by validation can leave a gap in the accepted data. Outliers use an absolute modified z-score above 3.5, based on median absolute deviation (MAD). The check is skipped when fewer than seven readings exist or MAD is zero. Signals are review candidates, not diagnoses. A global baseline can miss seasonal behavior or flag legitimate regime changes.

## Türkçe özet

Araç, sensör kayıtlarını analiz öncesinde kontrol eder. Zaman damgalarını UTC’ye dönüştürür, yinelenen ve geçersiz kayıtları ayırır, örnekleme boşluklarını ve aykırı değer adaylarını raporlar. Örnek veri kurgusaldır.

*AI-assisted portfolio project. The fixture and tests make the example reproducible.*
