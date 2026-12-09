#!/usr/bin/env bash
# Reproduce the wangxu-0098 next-week glass list decision and all evidence.
# Runs against the already-up stack via host.docker.internal published ports
# (gateway 18397, backend 19397, postgres 17897). Read-only on business
# data except the two intentionally-rejected publish calls (422/409) and
# logins; the late-feedback experiment is rolled back.
set -euo pipefail
cd "$(dirname "$0")"
PY=${PYTHON:-python3}

echo "== 1/8 real serving simulation (primary vs fallback, next-week slots)"
$PY simulate_serving.py >/dev/null

echo "== 2/8 whole-batch readback of run#1 (200k rows, <10s SLA)"
$PY batch_readback.py

echo "== 3/8 list-interface re-check (GET /points + policy + run/job)"
$PY recheck_interface.py >/dev/null

echo "== 4/8 late-feedback cutoff experiment (transaction rolled back)"
$PY demo_late_feedback.py >/dev/null

echo "== 5/8 failed-publish preservation demo (admin API, expect 422/409)"
$PY demo_failed_publish.py >/dev/null

echo "== 6/8 bundle supporting evidence into artifacts/"
cp serving_simulation.json ../artifacts/evidence/serving_simulation.json
if [ -f readback_rows.json ]; then
  cp readback_rows.json ../artifacts/evidence/api_paged_readback_summary.json
fi

echo "== 7/8 concurrent two-shift submit demo (evidence before final build)"
$PY demo_concurrent_publish.py >/dev/null

echo "== 8/8 publish canonical list (flock + atomic replace; embeds all evidence)"
$PY build_weekly_list.py

echo
echo "DONE. Canonical deliverables:"
echo "  /workspace/artifacts/next_week_glass_points.json"
echo "  /workspace/artifacts/下周玻璃点名单.md"
echo "Evidence: /workspace/artifacts/evidence/"
echo
echo "Optional strict-evidence failure check (must exit 1 and keep old list):"
echo "  $PY build_weekly_list.py --strict-evidence"
echo "Optional full paged-API readback of all 200k rows (~80s):"
echo "  $PY readback.py"
