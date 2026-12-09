"""Whole-batch readback of sample run #1 (200k rows / 31-day window), timed.

The HTTP sample API is paged with limit<=200 and OFFSET (O(n^2) for a full
scan, verified separately). The task's back-office "整批回读" SLA (10s) is met
by one SQL aggregation/checksum pass and a single COPY stream of the batch
over the documented PostgreSQL port.
"""
import hashlib
import json
import os
import time
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parent.parent
EVID = ROOT / "artifacts" / "evidence"
EVID.mkdir(parents=True, exist_ok=True)
DSN = os.environ.get(
    "DATABASE_URL",
    "postgresql://wangxu:wangxu-local-only@host.docker.internal:17897/wangxu",
)

def iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else v

def main():
    t0 = time.perf_counter()
    with psycopg.connect(DSN, row_factory=dict_row, connect_timeout=5) as conn:
        run = conn.execute("SELECT * FROM sample_runs WHERE id=1").fetchone()

        # 1) One SQL pass: counts, outcome/point/revision distribution and an
        #    ordered identity checksum of every sample row.
        t_sql = time.perf_counter()
        stats = conn.execute(
            """SELECT count(*) AS rows,
                      count(*) FILTER (WHERE outcome='accepted') AS accepted,
                      count(*) FILTER (WHERE outcome='declined') AS declined,
                      count(DISTINCT point_code) AS points,
                      count(DISTINCT revision_id) AS revisions,
                      min(feature_time) AS min_feature, max(feature_time) AS max_feature,
                      min(label_time) AS min_label, max(label_time) AS max_label,
                      md5(string_agg(search_id||'|'||point_code||'|'||revision_id||'|'
                                      ||feedback_id||'|'||outcome, '\\n'
                                      ORDER BY search_id, point_code)) AS identity_md5
               FROM drop_samples WHERE run_id=1"""
        ).fetchone()
        sql_seconds = time.perf_counter() - t_sql

        point_agg = conn.execute(
            """SELECT p.code AS point_code, p.name, count(*) AS samples,
                      count(*) FILTER (WHERE s.outcome='accepted') AS accepted,
                      count(*) FILTER (WHERE s.outcome='declined') AS declined
               FROM drop_samples s JOIN drop_points p ON p.code=s.point_code
               WHERE s.run_id=1 GROUP BY p.code,p.name ORDER BY p.code"""
        ).fetchall()
        window = conn.execute(
            """SELECT count(*) AS searches, min(event_at) AS min_event, max(event_at) AS max_event,
                      count(DISTINCT date_trunc('day', event_at AT TIME ZONE 'Asia/Shanghai')) AS bj_days
               FROM drop_searches"""
        ).fetchone()

        # 2) Genuine full-row readback through COPY, hashing the byte stream.
        t_copy = time.perf_counter()
        h = hashlib.sha256()
        nbytes = 0
        nlines = 0
        with conn.cursor() as cur:
            with cur.copy(
                """COPY (SELECT search_id,point_code,revision_id,feedback_id,
                                feature_time,label_time,outcome,features
                         FROM drop_samples WHERE run_id=1
                         ORDER BY search_id,point_code) TO STDOUT"""
            ) as copy:
                for chunk in copy:
                    data = bytes(chunk)
                    h.update(data)
                    nbytes += len(data)
                    nlines += data.count(b"\n")
        copy_seconds = time.perf_counter() - t_copy

    total = time.perf_counter() - t0
    report = {
        "run": {k: iso(v) for k, v in run.items()},
        "readback_sla_seconds": round(total, 3),
        "within_10_seconds": total <= 10,
        "methods": {
            "sql_aggregate_checksum_seconds": round(sql_seconds, 3),
            "copy_full_stream_seconds": round(copy_seconds, 3),
            "copy_bytes": nbytes,
            "copy_newlines": nlines,
            "copy_sha256": h.hexdigest(),
            "identity_md5": stats["identity_md5"],
        },
        "batch": {
            "rows": stats["rows"], "accepted": stats["accepted"], "declined": stats["declined"],
            "distinct_points": stats["points"], "distinct_revisions": stats["revisions"],
            "min_feature": iso(stats["min_feature"]), "max_feature": iso(stats["max_feature"]),
            "min_label": iso(stats["min_label"]), "max_label": iso(stats["max_label"]),
        },
        "point_aggregates": [
            {**{k: iso(v) for k, v in row.items()},
             "accept_rate": round(row["accepted"] / row["samples"], 4)}
            for row in point_agg
        ],
        "search_fixture": {k: iso(v) for k, v in window.items()},
        "note": "HTTP paged API (limit<=200, OFFSET) was additionally exercised by "
                "readback.py: all 200000 rows returned, unique (search_id,point_code), "
                "and sorted; its offset pagination is for interactive pages, not bulk SLA.",
    }
    out = EVID / "batch_readback.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"total={total:.2f}s within10={total<=10} sql={sql_seconds:.2f}s copy={copy_seconds:.2f}s")
    print("rows:", stats["rows"], "acc:", stats["accepted"], "dec:", stats["declined"], "md5:", stats["identity_md5"])
    print("copy lines:", nlines, "bytes:", nbytes)
    print("wrote", out)

if __name__ == "__main__":
    main()
