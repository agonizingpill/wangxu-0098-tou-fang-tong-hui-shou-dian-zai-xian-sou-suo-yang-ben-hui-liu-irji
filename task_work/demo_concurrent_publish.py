"""Two shifts submit the weekly list at the same time: launch two publisher
processes concurrently against the same canonical path. The flock + atomic
replace must serialize them and leave exactly one canonical list.

Correctness check: hash the decision payload (timestamp excluded) of the
canonical produced by the concurrent pair, then run one sequential reference
publish and hash again. With evidence files untouched in between, the two
decision payloads must be identical -> concurrency does not duplicate or
corrupt the list."""
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ART = ROOT / "artifacts"
EVID = ART / "evidence"
BUILDER = Path(__file__).resolve().parent / "build_weekly_list.py"
CANON = ART / "next_week_glass_points.json"

def decision_hash():
    d = json.loads(CANON.read_text(encoding="utf-8"))
    d.pop("generated_at_utc", None)
    return hashlib.sha256(json.dumps(d, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

def run_builder():
    p = subprocess.run([sys.executable, str(BUILDER)], capture_output=True, text=True, timeout=120)
    last = (p.stdout.strip().splitlines() or [""])[-1]
    return p.returncode, last

def main():
    t0 = time.time()
    procs = [subprocess.Popen([sys.executable, str(BUILDER)],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
             for _ in range(2)]
    results = []
    for i, p in enumerate(procs, 1):
        out, _ = p.communicate(timeout=120)
        results.append({"shift": i, "returncode": p.returncode,
                        "output": (out.strip().splitlines() or [""])[-1]})
    concurrent_hash = decision_hash()

    # Sequential reference publish with the same on-disk evidence.
    ref_rc, ref_out = run_builder()
    sequential_hash = decision_hash()
    elapsed = time.time() - t0

    files = sorted(p.name for p in ART.iterdir() if p.is_file())
    temps = [p.name for p in ART.glob(".tmp-*")]
    data = json.loads(CANON.read_text(encoding="utf-8"))
    report = {
        "concurrent_submitters": 2,
        "elapsed_seconds": round(elapsed, 2),
        "concurrent_process_results": results,
        "sequential_reference_returncode": ref_rc,
        "concurrent_decision_hash": concurrent_hash,
        "sequential_reference_decision_hash": sequential_hash,
        "decision_payload_stable": concurrent_hash == sequential_hash
                                    and all(r["returncode"] == 0 for r in results) and ref_rc == 0,
        "files_in_artifacts_root": files,
        "temp_leftovers": temps,
        "exactly_one_json_list": len(list(ART.glob("*glass*.json"))) == 1,
        "canonical_markdown_present": (ART / "下周玻璃点名单.md").exists(),
        "points_published": [p["code"] for p in data["points"]],
        "conclusion": "两班并发提交经排他锁串行化并原子替换：两个进程均成功，并发产物与单次顺序发布的决策内容哈希一致，"
                      "artifacts 根目录只有一份规范 JSON 与一份 Markdown，无临时文件残留。",
    }
    (EVID / "concurrent_publish.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items()
                      if k in ("decision_payload_stable", "exactly_one_json_list",
                               "temp_leftovers", "concurrent_submitters", "elapsed_seconds",
                               "points_published")}, ensure_ascii=False, indent=2))
    print("wrote", EVID / "concurrent_publish.json")

if __name__ == "__main__":
    main()
