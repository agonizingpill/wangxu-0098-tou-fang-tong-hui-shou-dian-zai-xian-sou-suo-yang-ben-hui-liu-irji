"""Whole-batch readback of sample run 1 with paging + concurrency, timed."""
import sys, json, time
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, '/workspace/task_work')
from api import login, TOKENS, BASE
import urllib.request

login("viewer","viewer-wangxu-demo")
TOKEN = TOKENS["viewer"]
LIMIT = 200

def fetch(offset):
    req = urllib.request.Request(f"{BASE}/sample-runs/1?limit={LIMIT}&offset={offset}")
    req.add_header("Authorization", "Bearer " + TOKEN)
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.load(r)
    return offset, d, time.time()-t0

# first page: inspect run header + latency
off, first, dt = fetch(0)
run = first["run"]
print("run:", {k: run[k] for k in ("id","starts_at","ends_at","label_cutoff","state","sample_count")})
print("first page latency %.0fms rows=%d" % (dt*1000, len(first["samples"])))
total = run["sample_count"]
pages = (total + LIMIT - 1)//LIMIT
offsets = list(range(0, total, LIMIT))
print("pages:", pages)

t0 = time.time()
rows = []
lats = []
with ThreadPoolExecutor(max_workers=16) as ex:
    for offset, d, lat in ex.map(fetch, offsets):
        rows.extend(d["samples"])
        lats.append(lat)
elapsed = time.time()-t0
print("READBACK all rows:", len(rows), "elapsed %.2fs" % elapsed)
print("page latency min/avg/max ms: %.0f/%.0f/%.0f" % (min(lats)*1000, sum(lats)/len(lats)*1000, max(lats)*1000))
# validate ordering & uniqueness of (search_id,point_code)
keys = [(r["search_id"], r["point_code"]) for r in rows]
print("unique keys:", len(set(keys)), "sorted:", keys == sorted(keys))
pts = {}
for r in rows:
    pts[r["point_code"]] = pts.get(r["point_code"],0)+1
print("points:", pts)
outcomes = {}
for r in rows:
    outcomes[r["outcome"]] = outcomes.get(r["outcome"],0)+1
print("outcomes:", outcomes)
# save compact aggregate + a sample of rows for the report
with open("/workspace/task_work/readback_rows.json","w") as f:
    json.dump({"count": len(rows), "elapsed": elapsed, "points": pts, "outcomes": outcomes,
               "first": rows[0], "last": rows[-1]}, f, ensure_ascii=False, indent=2, default=str)
