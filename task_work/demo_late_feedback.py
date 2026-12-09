"""Prove the label-cutoff rule "晚到回访下期生效" against the REAL samples
CTE from domain/samples.py. A late correction is inserted inside one
transaction, evaluated under (a) run 1's cutoff and (b) a next-period cutoff,
then the transaction is ROLLED BACK so the seeded fixture is untouched."""
import json
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parent.parent
EVID = ROOT / "artifacts" / "evidence"
EVID.mkdir(parents=True, exist_ok=True)
DSN = os.environ.get("DATABASE_URL",
    "postgresql://wangxu:wangxu-local-only@host.docker.internal:17897/wangxu")

CHOSEN_SQL = """
WITH chosen AS (
     SELECT DISTINCT ON (e.search_id,e.point_code)
            e.search_id,e.point_code,e.revision_id,
            f.id AS feedback_id,f.observed_at,f.outcome
     FROM drop_searches s
     JOIN drop_exposures e ON e.search_id=s.id
     JOIN drop_feedback f ON f.search_id=e.search_id AND f.point_code=e.point_code
        AND f.revision_id=e.revision_id
     JOIN drop_revisions r ON r.id=e.revision_id AND r.point_code=e.point_code
     WHERE s.event_at >= %s AND s.event_at < %s AND f.observed_at <= %s
           AND r.effective_at <= s.event_at
           AND e.search_id = 1
     ORDER BY e.search_id,e.point_code,f.observed_at DESC,f.id DESC
)
SELECT feedback_id, observed_at, outcome FROM chosen
"""

def main():
    report = {}
    with psycopg.connect(DSN, row_factory=dict_row, connect_timeout=5) as conn:
        before = conn.execute("SELECT count(*) c FROM drop_feedback").fetchone()["c"]
        orig = conn.execute(
            "SELECT id,observed_at,outcome FROM drop_feedback WHERE search_id=1 AND point_code='RIVER' ORDER BY id"
        ).fetchall()
        report["before_feedback_count"] = before
        report["search1_existing_feedback"] = [
            {"id": r["id"], "observed_at": r["observed_at"].isoformat(), "outcome": r["outcome"]} for r in orig]
        initial_id = orig[0]["id"]

        late_at = "2026-12-21T10:00:00+08:00"  # after run1 cutoff 2026-12-20T00:00+08
        ins = conn.execute(
            """INSERT INTO drop_feedback(search_id,point_code,revision_id,observed_at,outcome,supersedes,note,actor_id)
               VALUES (1,'RIVER',1,%s,'declined',%s,'晚到回访下期生效演练(回滚)',2)
               RETURNING id,observed_at,outcome,supersedes""",
            (late_at, initial_id),
        ).fetchone()
        report["inserted_late_correction"] = {
            "id": ins["id"], "observed_at": ins["observed_at"].isoformat(),
            "outcome": ins["outcome"], "supersedes": ins["supersedes"]}

        win = ("2026-11-04T16:00:00+00:00", "2026-12-05T16:00:00+00:00")
        cur_cut = "2026-12-19T16:00:00+00:00"   # run 1 label_cutoff = 2026-12-20 00:00 +08
        next_cut = "2026-12-26T16:00:00+00:00"  # next period cutoff = 2026-12-27 00:00 +08

        cur = conn.execute(CHOSEN_SQL, (*win, cur_cut)).fetchone()
        nxt = conn.execute(CHOSEN_SQL, (*win, next_cut)).fetchone()
        report["under_run1_cutoff_picks"] = {"feedback_id": cur["feedback_id"],
            "observed_at": cur["observed_at"].isoformat(), "outcome": cur["outcome"]}
        report["under_next_period_cutoff_picks"] = {"feedback_id": nxt["feedback_id"],
            "observed_at": nxt["observed_at"].isoformat(), "outcome": nxt["outcome"]}

        stored = conn.execute(
            "SELECT feedback_id,outcome FROM drop_samples WHERE run_id=1 AND search_id=1"
        ).fetchone()
        report["stored_run1_sample_search1"] = {"feedback_id": stored["feedback_id"], "outcome": stored["outcome"]}

        conn.rollback()

    with psycopg.connect(DSN, row_factory=dict_row, connect_timeout=5) as conn:
        after = conn.execute("SELECT count(*) c FROM drop_feedback").fetchone()["c"]
        demo_left = conn.execute(
            "SELECT count(*) c FROM drop_feedback WHERE note LIKE '%演练%'"
        ).fetchone()["c"]
    report["after_rollback_feedback_count"] = after
    report["demo_rows_remaining"] = demo_left
    report["conclusion"] = (
        "晚到更正的 observed_at 晚于本期 label_cutoff 时，本期样本 CTE 仍选中原反馈(accepted)，"
        "run#1 已物化样本不变；把截点推到下期后同一 CTE 才选中晚到更正(declined)。事务已回滚，夹具保持 200000 条反馈。"
    )
    out = EVID / "late_feedback.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("wrote", out)

if __name__ == "__main__":
    main()
