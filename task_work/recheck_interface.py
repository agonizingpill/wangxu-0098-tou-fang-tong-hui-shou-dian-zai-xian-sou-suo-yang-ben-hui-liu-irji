"""Call the live 名单接口 (GET /points) and supporting read endpoints to
re-check the three candidate next-week glass points and their basis.
Read-only against business data (only /auth/login is POST, audited)."""
import json
import sys
import time
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import login, call  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
EVID = ROOT / "artifacts" / "evidence"
EVID.mkdir(parents=True, exist_ok=True)

SLOTS = [
    ("2026-12-14T08:30:00+08:00", "下周一 08:30 早班开场（CANAL 09:00 才开）"),
    ("2026-12-14T10:00:00+08:00", "下周一 10:00 上午高峰（三处白班点均在窗）"),
    ("2026-12-14T16:30:00+08:00", "下周一 16:30（RING 16:00 已闭）"),
    ("2026-12-14T18:30:00+08:00", "下周一 18:30（RIVER 18:00 已闭，NIGHT 已开）"),
    ("2026-12-14T20:00:00+08:00", "下周一 20:00 晚班（仅 NIGHT 在窗）"),
    ("2026-12-15T10:00:00+08:00", "下周二 10:00 复核"),
    ("2026-12-20T20:00:00+08:00", "下周日 20:00 周末晚班"),
]

def hm(m):
    return f"{m//60:02d}:{m%60:02d}"

def main():
    login("operator", "operator-wangxu-demo")
    out = {"captured_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "base": "http://host.docker.internal:18397", "checks": []}

    st, pol, dt = call("GET", "/serving-policy", "operator")
    out["serving_policy"] = {"status": st, "elapsed_ms": round(dt * 1000), "body": pol}

    st, run, dt = call("GET", "/sample-runs/1?limit=1&offset=0", "operator")
    out["sample_run_api"] = {"status": st, "elapsed_ms": round(dt * 1000),
                             "run": run.get("run"), "first_sample_keys": list(run.get("samples", [{}])[0].keys()) if run.get("samples") else []}

    st, job, dt = call("GET", "/jobs/1", "operator")
    out["job_1"] = {"status": st, "elapsed_ms": round(dt * 1000), "body": job}

    for at, label in SLOTS:
        t0 = time.perf_counter()
        st, body, dt = call("GET", "/points?at=" + quote(at, safe=""), "operator")
        entry = {"at": at, "label": label, "status": st, "elapsed_ms": round(dt * 1000), "points": []}
        if st == 200:
            for p in body["points"]:
                entry["points"].append({
                    "code": p["code"], "name": p["name"], "district": p["district"],
                    "grid": [p["grid_x"], p["grid_y"]], "revision_id": p["revision_id"],
                    "effective_at": p["effective_at"], "materials": p["materials"],
                    "opens_hm": hm(p["opens"]), "closes_hm": hm(p["closes"]),
                    "intake_score": p["intake_score"], "active": p["active"],
                })
        else:
            entry["error"] = body
        out["checks"].append(entry)
        live = {p["code"]: f"{p['opens_hm']}-{p['closes_hm']} {','.join(p['materials'])} rev{p['revision_id']}"
                for p in entry["points"]}
        print(f"{at} {label} -> {st} {live}")

    path = EVID / "points_recheck.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("wrote", path)

if __name__ == "__main__":
    main()
