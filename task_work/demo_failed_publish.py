"""Verify "发布失败保留旧版" through the real admin API:
  1) invalid window (opens >= closes) -> 422, nothing persisted;
  2) duplicate (point_code, effective_at) -> 409, nothing persisted;
then re-read the list interface and the catalog table to prove the old
RIVER revision (id=1) is untouched. Read-only apart from the two rejected
POSTs (which are audited as 422/409)."""
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import quote

import psycopg
from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import login, call  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
EVID = ROOT / "artifacts" / "evidence"
EVID.mkdir(parents=True, exist_ok=True)
DSN = os.environ.get("DATABASE_URL",
    "postgresql://wangxu:wangxu-local-only@host.docker.internal:17897/wangxu")

def river_snapshot(conn):
    return conn.execute(
        "SELECT id,point_code,effective_at,materials,opens,closes,intake_score,active "
        "FROM drop_revisions WHERE point_code='RIVER' ORDER BY id"
    ).fetchall()

def main():
    login("admin", "admin-wangxu-demo")
    report = {"captured_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "attempts": []}

    with psycopg.connect(DSN, row_factory=dict_row) as conn:
        report["river_before"] = [
            {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()}
            for r in river_snapshot(conn)]
        report["revision_count_before"] = conn.execute("SELECT count(*) c FROM drop_revisions").fetchone()["c"]

    # Attempt 1: window validation failure (opens must be < closes).
    bad_window = {"effective_at": "2026-12-14T00:00:00+08:00", "materials": ["glass"],
                  "opens": 600, "closes": 600, "intake_score": 80, "active": True}
    st, body, dt = call("POST", "/points/RIVER/revisions", "admin", body=bad_window)
    report["attempts"].append({"name": "invalid_hours_opens_equals_closes", "request": bad_window,
                               "status": st, "elapsed_ms": round(dt * 1000), "response": body})

    # Attempt 2: duplicate effective time of the existing seed revision.
    dup = {"effective_at": "2026-12-01T00:00:00+08:00", "materials": ["glass", "paper"],
           "opens": 480, "closes": 1080, "intake_score": 81, "active": True}
    st, body, dt = call("POST", "/points/RIVER/revisions", "admin", body=dup)
    report["attempts"].append({"name": "duplicate_effective_at", "request": dup,
                               "status": st, "elapsed_ms": round(dt * 1000), "response": body})

    # Interface re-read after the failed publishes.
    st, pts, dt = call("GET", "/points?at=" + quote("2026-12-14T10:00:00+08:00", safe=""), "admin")
    river_api = next((p for p in pts.get("points", []) if p["code"] == "RIVER"), None) if st == 200 else None
    report["river_after_via_interface"] = river_api
    report["interface_status"] = st

    with psycopg.connect(DSN, row_factory=dict_row) as conn:
        after = river_snapshot(conn)
        report["river_after"] = [
            {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()} for r in after]
        report["revision_count_after"] = conn.execute("SELECT count(*) c FROM drop_revisions").fetchone()["c"]

    report["old_version_preserved"] = (
        report["revision_count_before"] == report["revision_count_after"] == 5
        and len(report["river_after"]) == 1 and report["river_after"][0]["id"] == 1
        and report["river_after"][0]["opens"] == 480 and report["river_after"][0]["closes"] == 1080
        and report["river_after"][0]["intake_score"] == 81
        and river_api is not None and river_api["revision_id"] == 1)
    out = EVID / "failed_publish.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for a in report["attempts"]:
        print(a["name"], "->", a["status"], json.dumps(a["response"], ensure_ascii=False)[:160])
    print("river via API:", json.dumps(river_api, ensure_ascii=False))
    print("counts:", report["revision_count_before"], "->", report["revision_count_after"],
          "old_version_preserved:", report["old_version_preserved"])
    print("wrote", out)

if __name__ == "__main__":
    main()
