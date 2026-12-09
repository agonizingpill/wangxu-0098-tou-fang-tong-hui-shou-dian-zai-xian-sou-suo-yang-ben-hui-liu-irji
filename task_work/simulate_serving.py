"""Re-run the application's REAL serving selection against the live DB for
next-week (2026-12-14..20, UTC+8) representative slots. Read-only: no HTTP
writes, no Redis use (we call the pure selection functions directly)."""
import json
import os
import sys
from datetime import datetime, timezone, timedelta

os.environ.setdefault("DATABASE_URL",
    "postgresql://wangxu:wangxu-local-only@host.docker.internal:17897/wangxu")
os.environ.setdefault("REDIS_URL", "redis://host.docker.internal:6379/0")
os.environ.setdefault("PROJECT_ID", "wangxu-0098")
os.environ.setdefault("JWT_SECRET", "f6d91042b2e96750fe3e056c6247696d5ed76063430ff30296a8fc058f00dbbc")

sys.path.insert(0, "/workspace/backend")

import psycopg
from psycopg.rows import dict_row

from domain.contracts import SearchInput
from domain import serving

BJ = timezone(timedelta(hours=8))
SLOTS = [
    ("Mon 08:30 早班开场", "2026-12-14T08:30:00+08:00", 10, 10),
    ("Mon 10:00 上午高峰", "2026-12-14T10:00:00+08:00", 10, 10),
    ("Mon 12:30 午间",     "2026-12-14T12:30:00+08:00", 10, 10),
    ("Mon 16:30 环桥已闭", "2026-12-14T16:30:00+08:00", 10, 10),
    ("Mon 18:30 河埠已闭", "2026-12-14T18:30:00+08:00", 10, 10),
    ("Mon 20:00 晚班",     "2026-12-14T20:00:00+08:00", 10, 10),
    ("Sun 23:30 夜值将闭", "2026-12-20T23:30:00+08:00", 10, 10),
    ("Mon 20:00 网格(11,11)夜值门口", "2026-12-14T20:00:00+08:00", 11, 11),
]

def slim(rows):
    out = []
    for rank, r in enumerate(rows, start=1):
        out.append({k: r[k] for k in ("point_code", "name", "revision_id", "distance", "intake_score")} | {"rank": rank})
    return out

out = []
with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=5) as conn:
    for label, at, gx, gy in SLOTS:
        ev = datetime.fromisoformat(at)
        for maxr in (5, 1):
            q = SearchInput(event_at=ev, material="glass", grid_x=gx, grid_y=gy, max_results=maxr)
            prim = serving.primary(conn, q)
            fall = serving.fallback(conn, q)
            out.append({
                "slot": label, "event_at": at, "grid": [gx, gy], "max_results": maxr,
                "primary_chain": slim(prim),
                "fallback_checklist": slim(fall),
            })
    # contamination check: every glass-eligible candidate across the week must
    # never include the paper-only DEPOT under the real eligibility filter.
    depot_leak = []
    for day in range(14, 21):
        for minute in range(0, 1440, 15):
            ev = datetime(2026, 12, day, minute // 60, minute % 60, tzinfo=BJ)
            q = SearchInput(event_at=ev, material="glass", grid_x=10, grid_y=10, max_results=10)
            codes = {r["point_code"] for r in serving.eligible(conn, q).values()}
            if "DEPOT" in codes:
                depot_leak.append((ev.isoformat(), sorted(codes)))
    result = {"simulation": out, "depot_leak_count": len(depot_leak), "depot_leak_samples": depot_leak[:5]}

with open("/workspace/task_work/serving_simulation.json", "w", encoding="utf-8") as f:
    json.dump(result, f, ensure_ascii=False, indent=2)

for row in out:
    print(f"\n## {row['slot']} @ {row['event_at']} grid={row['grid']} max={row['max_results']}")
    print("  primary :", [(r["point_code"], f"d{r['distance']}", f"s{r['intake_score']}", f"rev{r['revision_id']}") for r in row["primary_chain"]])
    print("  fallback:", [(r["point_code"], f"d{r['distance']}", f"s{r['intake_score']}", f"rev{r['revision_id']}") for r in row["fallback_checklist"]])
print("\nDEPOT glass-leak slots:", result["depot_leak_count"])
