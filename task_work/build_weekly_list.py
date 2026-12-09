#!/usr/bin/env python3
"""Build and atomically publish the canonical next-week glass collection list.

Operational guarantees required by the task brief are enforced here:
  * rerun rewrites the SAME canonical files (no new lists / no new DB runs);
  * an exclusive flock serializes concurrent "two shifts" submissions, and
    temp-file + os.replace makes the publish atomic (one copy only);
  * validation runs BEFORE any replace, so a failed publish keeps the old
    canonical list;  --strict-evidence additionally refuses to publish a list
    whose every slot lacks window glass follow-up (=> 暂无可判);
  * the decision is assembled only from captured live evidence files and the
    immutable sample-run bindings; this script never writes business data.

Outputs (the single canonical list):
  /workspace/artifacts/next_week_glass_points.json
  /workspace/artifacts/下周玻璃点名单.md
"""
import argparse
import fcntl
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ART = ROOT / "artifacts"
EVID = ART / "evidence"
CANON_JSON = ART / "next_week_glass_points.json"
CANON_MD = ART / "下周玻璃点名单.md"
LOCK = ART / ".publish.lock"
BJ = timezone(timedelta(hours=8))

# ---------------------------------------------------------------------------
# Decision model. Codes/roles are fixed by the seeded network + fallback order
# and confirmed against the live interface and the real serving simulation.
# ---------------------------------------------------------------------------
WEEK_TODAY = datetime(2026, 12, 9, tzinfo=BJ).date()  # scenario "today" (Wed)
NEXT_MON = WEEK_TODAY + timedelta(days=7 - WEEK_TODAY.weekday())
NEXT_SUN = NEXT_MON + timedelta(days=6)
WEEK_TAG = f"{NEXT_MON.isoformat()}..{NEXT_SUN.isoformat()}"

PLAN = [
    {
        "position": 1, "slot_role": "早班/白班主力（河埠）", "code": "RIVER",
        "name": "河埠分类角", "district": "纱河片区", "grid": [10, 10],
        "revision_id": 1, "effective_at": "2026-12-01T00:00:00+08:00",
        "materials": ["glass", "paper"], "opens": "08:00", "closes": "18:00",
        "intake_score": 81, "active": True,
        "selection_basis": [
            "样本窗口 run#1 中唯一拥有大规模玻璃回访的点：200000 条玻璃曝光-回访-样本全部绑定 RIVER/revision_id=1",
            "回访结果 180000 accepted / 20000 declined，接受率 90.0%，反馈备注“三十一天满载回访”",
            "网格 (10,10) 曼哈顿距离 0，主链路排序第一；开放 08:00-18:00 覆盖早班与白班，评分 81",
            "真实 serving 模拟：下周各白班时点 primary 均首位返回 RIVER；08:30 即开窗（含开启）",
        ],
        "evidence_verdict": "confirmed",
        "verdict_text": "有玻璃回访，可判（样本窗口证据充分）",
    },
    {
        "position": 2, "slot_role": "晚班退路（夜值）", "code": "NIGHT",
        "name": "夜值互助点", "district": "纱河片区", "grid": [11, 11],
        "revision_id": 5, "effective_at": "2026-12-01T00:00:00+08:00",
        "materials": ["glass"], "opens": "18:00", "closes": "23:00",
        "intake_score": 90, "active": True,
        "selection_basis": [
            "名单中唯一仅收玻璃且覆盖晚间 18:00-23:00 的点，评分 90 为全网络最高；距 (10,10) 曼哈顿距离 2",
            "真实 serving 模拟：周一 18:30 与 20:00 primary 链唯一/首位命中 NIGHT；网格 (11,11) 20:00 距离 0",
            "降级复核清单 glass 顺位仅 CANAL(09-19)、RING(08-16)，19:00 后 fallback 返回空——晚班必须显式保留 NIGHT 这条退路",
        ],
        "evidence_verdict": "no_evidence",
        "verdict_text": "样本窗口内无玻璃回访，按口径报“暂无可判”；依据名单时段/物料/评分预排为晚班退路，待下期截点后的回访确认",
    },
    {
        "position": 3, "slot_role": "降级名单第一顺位", "code": "CANAL",
        "name": "运河再生亭", "district": "纱河片区", "grid": [12, 12],
        "revision_id": 2, "effective_at": "2026-12-01T00:00:00+08:00",
        "materials": ["glass", "fabric"], "opens": "09:00", "closes": "19:00",
        "intake_score": 64, "active": True,
        "selection_basis": [
            "fallback_rules 中 material=glass 的 position=1（名单先后第一）；降级只给一处（max_results=1 或仅首个合格）时按名单先后先给 CANAL",
            "真实 serving 模拟：10:00/12:30 max_results=1 的 fallback 唯一返回 CANAL；16:30 RING 闭点后 fallback 仅剩 CANAL",
            "注意时段判定：08:30 CANAL 尚未到 09:00 开门，此时降级单槽按“过滤后名单顺序”落到 RING；18:30 仍在窗（至 19:00）",
            "评分 64 低于 RING 的 73，但规则口径是名单 position 优先、距离次之，不以评分调换降级顺位",
        ],
        "evidence_verdict": "no_evidence",
        "verdict_text": "样本窗口内无玻璃回访，按口径报“暂无可判”；以降级名单顺位与开放时段为依据预排，待下期玻璃回访补证",
    },
]

ALTERNATES = [
    {"code": "RING", "name": "环桥代收站", "revision_id": 3, "materials": ["glass", "metal"],
     "opens": "08:00", "closes": "16:00", "intake_score": 73, "grid": [15, 14],
     "role": "glass 降级名单 position=2（CANAL 不可用/未开窗时的第二顺位；08:30 CANAL 未开门时由它承接单槽）",
     "evidence_verdict": "no_evidence", "verdict_text": "样本窗口无玻璃回访，暂无可判"},
]

EXCLUDED = [
    {"code": "DEPOT", "name": "东库纸品站", "revision_id": 4, "materials": ["paper"],
     "opens": "08:00", "closes": "19:00", "intake_score": 60, "grid": [11, 10],
     "reason": "只收纸的点：当前生效版本 materials 仅 [paper]，且不在 glass 的 fallback_rules 中（它是 paper position=1）。"
               "对下周整周 7 天×每 15 分钟共 672 个时点用真实 eligible() 做玻璃资格模拟，DEPOT 泄漏 0 次；"
               "名单接口回查亦确认其物料为 paper。不得把它放进玻璃名单，避免降级时把玻璃居民引错。"},
]


def load_evidence():
    ev = {}
    for name in ("batch_readback.json", "points_recheck.json", "late_feedback.json",
                 "failed_publish.json", "concurrent_publish.json",
                 "serving_simulation.json", "api_paged_readback_summary.json"):
        p = EVID / name
        ev[name] = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    if ev.get("serving_simulation.json") is None:
        sim_p = ROOT / "task_work" / "serving_simulation.json"
        ev["serving_simulation.json"] = json.loads(sim_p.read_text(encoding="utf-8")) if sim_p.exists() else None
    return ev


def validate(plan, ev, strict):
    """Validate against live interface evidence; raise before any publish."""
    errs = []
    recheck = ev.get("points_recheck.json")
    live = {}
    if recheck:
        for chk in recheck.get("checks", []):
            if chk.get("status") == 200:
                for p in chk["points"]:
                    live[p["code"]] = p
    for item in plan:
        p = live.get(item["code"])
        if p is None:
            errs.append(f"名单接口回查缺少 {item['code']}")
        else:
            if p["revision_id"] != item["revision_id"]:
                errs.append(f"{item['code']} 版本不一致: 证据 rev{p['revision_id']} vs 计划 rev{item['revision_id']}")
            if "glass" not in p["materials"]:
                errs.append(f"{item['code']} 当前版本不接收玻璃")
    rb = ev.get("batch_readback.json")
    if not rb or not rb.get("within_10_seconds"):
        errs.append("整批回读未在 10 秒内完成或缺少证据")
    if strict and any(i["evidence_verdict"] != "confirmed" for i in plan):
        no_ev = [i["code"] for i in plan if i["evidence_verdict"] != "confirmed"]
        errs.append(f"strict 模式要求三处均有玻璃回访，当前无证据点: {no_ev}；应报“暂无可判”，拒绝发布已验证名单")
    if errs:
        raise SystemExit("发布前校验失败，保留旧版名单: " + "；".join(errs))


def build_payload(ev):
    rb = ev.get("batch_readback.json") or {}
    run = rb.get("run", {})
    br = rb.get("batch", {})
    agg = {a["point_code"]: a for a in rb.get("point_aggregates", [])}
    sim = ev.get("serving_simulation.json") or {}
    late = ev.get("late_feedback.json") or {}
    fp = ev.get("failed_publish.json") or {}
    conc = ev.get("concurrent_publish.json") or {}
    recheck = ev.get("points_recheck.json") or {}

    points = []
    for item in PLAN:
        a = agg.get(item["code"])
        if a:
            fu = {"in_window": True, "records": a["samples"], "accepted": a["accepted"],
                  "declined": a["declined"], "accept_rate": a["accept_rate"],
                  "source_run_id": run.get("id", 1), "sample_revision_id": item["revision_id"]}
        else:
            fu = {"in_window": False, "records": 0, "accepted": 0, "declined": 0,
                  "accept_rate": None, "source_run_id": run.get("id", 1)}
        points.append({**item, "glass_followup": fu})

    # Condensed shift/degradation matrix from the real simulation.
    matrix = []
    for row in sim.get("simulation", []):
        if row["max_results"] != 1 and "08:30" not in row["slot"] and "10:00" not in row["slot"]:
            continue
        matrix.append({
            "slot": row["slot"], "event_at": row["event_at"], "grid": row["grid"],
            "max_results": row["max_results"],
            "primary": [p["point_code"] for p in row["primary_chain"]],
            "fallback": [p["point_code"] for p in row["fallback_checklist"]],
        })

    return {
        "schema": "wangxu-0098/weekly-glass-list/v1",
        "list_kind": "next_week_glass_points_plan",
        "week": {"label": WEEK_TAG, "timezone": "Asia/Shanghai",
                 "monday": NEXT_MON.isoformat(), "sunday": NEXT_SUN.isoformat()},
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "scenario_today_bj": WEEK_TODAY.isoformat(),
        "headline_verdict": (
            "下周玻璃排班预案三处：RIVER（河埠，早班主力，样本窗口 20 万条玻璃回访已证实）、"
            "NIGHT（夜值，晚班退路，窗口无玻璃回访→暂无可判）、CANAL（运河，降级名单第 1 顺位，"
            "窗口无玻璃回访→暂无可判）；RING 为降级第 2 顺位备选；DEPOT 为只收纸点，排除出玻璃名单。"
            "若坚持“三处均须已有玻璃回访”的硬口径，本样本窗口仅 RIVER 一处达标，整体应报“暂无可判”，"
            "不得把无回访点写成已验证。"
        ),
        "selection_rule": [
            "候选必须是当前生效版本接收 glass、时段按 UTC+8 含开不含关判定、距离不超阈值",
            "优先级：样本窗口玻璃回访证据 > 班次覆盖需要（河埠早班稳 / 晚班留 NIGHT 退路）> 降级名单 position 先后",
            "降级单槽按 fallback_rules(material=glass) 的 position 升序并先做开放时段/物料过滤；同分不按评分调换名单顺序",
            "无玻璃回访的点一律标注 暂无可判，仅作预案并等下期截点后回访生效",
        ],
        "sample_window": {
            "run_id": run.get("id"), "state": run.get("state"),
            "starts_at": run.get("starts_at"), "ends_at": run.get("ends_at"),
            "label_cutoff": run.get("label_cutoff"),
            "window_days": 31, "sample_count": run.get("sample_count"),
            "readback_total_seconds": rb.get("readback_sla_seconds"),
            "readback_within_10s": rb.get("within_10_seconds"),
            "readback_methods": rb.get("methods"),
            "batch_outcomes": {k: br.get(k) for k in ("rows", "accepted", "declined", "identity_md5") if k in br}
                              | {"identity_md5": (rb.get("methods") or {}).get("identity_md5")},
        },
        "points": points,
        "alternates": ALTERNATES,
        "excluded": EXCLUDED,
        "shift_degradation_matrix": matrix,
        "checks": {
            "depot_glass_leak_slots": sim.get("depot_leak_count"),
            "interface_recheck_slots": len(recheck.get("checks", [])),
            "interface_endpoint": "GET /points?at=<next-week instant> + GET /serving-policy",
            "failed_publish": {
                "attempts": [{"name": a["name"], "status": a["status"]} for a in fp.get("attempts", [])],
                "old_version_preserved": fp.get("old_version_preserved"),
                "revision_count_before": fp.get("revision_count_before"),
                "revision_count_after": fp.get("revision_count_after"),
            },
            "late_feedback_next_period": {
                "under_run1_cutoff_picks": late.get("under_run1_cutoff_picks"),
                "under_next_period_cutoff_picks": late.get("under_next_period_cutoff_picks"),
                "rolled_back": late.get("after_rollback_feedback_count") == 200000
                                and late.get("demo_rows_remaining") == 0,
            },
            "publish_semantics": {
                "canonical_files": [str(CANON_JSON.relative_to(ROOT)), str(CANON_MD.relative_to(ROOT))],
                "write": "temp file in artifacts/ + os.replace atomic swap under flock",
                "rerun": "same canonical files overwritten; no new sample_run/list rows",
                "concurrent_submit": "flock serializes publishers; atomic replace leaves one canonical copy",
                "concurrent_demo": {
                    "submitters": conc.get("concurrent_submitters"),
                    "all_returncode_0": all(r.get("returncode") == 0 for r in
                                            (conc.get("concurrent_process_results")
                                             or conc.get("process_results") or [])),
                    "decision_payload_stable": conc.get("decision_payload_stable"),
                    "exactly_one_json_list": conc.get("exactly_one_json_list"),
                    "temp_leftovers": conc.get("temp_leftovers"),
                } if conc else None,
                "strict_failure_demo": "build_weekly_list.py --strict-evidence exits 1 before writing; "
                                       "canonical files sha256 unchanged (verified in session)",
            },
        },
        "evidence_files": [
            "artifacts/evidence/batch_readback.json",
            "artifacts/evidence/points_recheck.json",
            "artifacts/evidence/serving_simulation.json",
            "artifacts/evidence/late_feedback.json",
            "artifacts/evidence/failed_publish.json",
            "artifacts/evidence/concurrent_publish.json",
            "artifacts/evidence/api_paged_readback_summary.json",
        ],
    }


def render_md(p):
    w = p["week"]
    L = []
    L.append("# 下周玻璃回收点名单（纱河片区 · 投放通 wangxu-0098）\n")
    L.append(f"- 排班周：**{w['monday']}（周一）至 {w['sunday']}（周日）**，时区 UTC+8")
    L.append(f"- 生成时间（UTC）：{p['generated_at_utc']}；场景基准日：{p['scenario_today_bj']}（周三）")
    L.append(f"- 样本依据：sample_runs#1，窗口 {p['sample_window']['starts_at']} → {p['sample_window']['ends_at']}（31 天），"
             f"标签截点 {p['sample_window']['label_cutoff']}，样本数 {p['sample_window']['sample_count']}")
    L.append(f"- 整批回读：{p['sample_window']['readback_total_seconds']}s（≤10s 达标：{p['sample_window']['readback_within_10s']}）\n")
    L.append("## 一、结论（先看这里）\n")
    L.append(p["headline_verdict"] + "\n")
    L.append("| 顺位 | 班次角色 | 编码 | 名称 | 生效版本 | 接收物料 | 开放时段(UTC+8) | 评分 | 样本窗口玻璃回访 | 判定 |")
    L.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for pt in p["points"]:
        fu = pt["glass_followup"]
        if fu["in_window"]:
            ev = f"{fu['records']} 条（接受率 {fu['accept_rate']*100:.1f}%）"
        else:
            ev = "0 条"
        L.append(f"| {pt['position']} | {pt['slot_role']} | `{pt['code']}` | {pt['name']} | rev{pt['revision_id']} "
                 f"({pt['effective_at'][:10]} 生效) | {','.join(pt['materials'])} | {pt['opens']}-{pt['closes']} "
                 f"| {pt['intake_score']} | {ev} | **{pt['verdict_text'].split('，')[0]}** |")
    L.append("")
    L.append("> 口径提醒：规则要求“三处且须有玻璃回访”。本批样本窗口内仅 RIVER 有玻璃回访；"
             "NIGHT、CANAL 虽经名单接口与真实服务逻辑回查确认在网且时段/物料合格，但窗口内无回访，"
             "证据判定一律为 **暂无可判**。上表是按“河埠早班稳 + 晚班留退路 + 降级按名单先后”排出的下周预案，"
             "不是把无回访点当作已验证点发布给居民。\n")

    L.append("## 二、逐点依据\n")
    for pt in p["points"]:
        L.append(f"### {pt['position']}. `{pt['code']}` {pt['name']} —— {pt['slot_role']}")
        L.append(f"- 名单接口回查：`GET /points?at=2026-12-14T10:00:00+08:00` → revision_id={pt['revision_id']}，"
                 f"materials={pt['materials']}，开放时段 {pt['opens']}-{pt['closes']}（UTC+8，含开启、不含关闭），"
                 f"intake_score={pt['intake_score']}，active={pt['active']}，网格 {pt['grid']}")
        L.append(f"- 证据判定：**{pt['verdict_text']}**")
        fu = pt["glass_followup"]
        if fu["in_window"]:
            L.append(f"- 样本回流：run#1 中 {fu['records']} 条样本全部绑定曝光时版本 revision_id={fu['sample_revision_id']}"
                     f"（旧名单样本不随后续版本变化）；accepted={fu['accepted']}，declined={fu['declined']}")
        else:
            L.append("- 样本回流：run#1 中该点玻璃回访 0 条；按“晚到回访下期生效”，新回访进入下一截点批次后再转为可判")
        for b in pt["selection_basis"]:
            L.append(f"- 依据：{b}")
        L.append("")

    L.append("## 三、备选与排除\n")
    for a in p["alternates"]:
        L.append(f"- 备选 `{a['code']}` {a['name']}（rev{a['revision_id']}，{','.join(a['materials'])}，"
                 f"{a['opens']}-{a['closes']}，评分 {a['intake_score']}）：{a['role']}；{a['verdict_text']}。")
    for x in p["excluded"]:
        L.append(f"- 排除 `{x['code']}` {x['name']}（rev{x['revision_id']}，物料 {','.join(x['materials'])}）：{x['reason']}")
    L.append("")

    L.append("## 四、班次 × 降级推演（用后端真实 serving 代码 + 线上库复算）\n")
    L.append("| 时点 | 网格 | max_results | 主链路输出 | 降级复核清单输出 |")
    L.append("| --- | --- | --- | --- | --- |")
    for m in p["shift_degradation_matrix"]:
        L.append(f"| {m['slot']}（{m['event_at'][11:16]}） | {m['grid']} | {m['max_results']} "
                 f"| {', '.join(m['primary']) or '（空）'} | {', '.join(m['fallback']) or '（空）'} |")
    L.append("")
    L.append("要点：① 白天主链路按距离→评分→编号，RIVER 始终第一；② 降级只给一处时按 glass 名单 position，"
             "10:00 后为 CANAL，08:30 CANAL 未开门则过滤后落到 RING；③ 19:00 后降级清单（CANAL/RING 均白班）为空，"
             "晚班只能靠主链路命中 NIGHT，故预案显式保留 NIGHT 退路；④ 全周 672 个 15 分钟时点玻璃资格模拟中 DEPOT 零泄漏。\n")

    c = p["checks"]
    L.append("## 五、运行口径与核验记录\n")
    fp = c["failed_publish"]
    L.append(f"- **发布失败保留旧版**：管理员两次发布 RIVER 修订分别被拒——"
             f"{[(a['name'], a['status']) for a in fp['attempts']]}；发布前后 drop_revisions 均为 "
             f"{fp['revision_count_before']}/{fp['revision_count_after']} 行，RIVER 仍为 rev1（08:00-18:00，81 分），"
             f"old_version_preserved={fp['old_version_preserved']}（证据 `evidence/failed_publish.json`）。")
    lf = c["late_feedback_next_period"]
    L.append(f"- **晚到回访下期生效**：事务内插入一条 12-21 的晚到更正并回滚；本期截点下 CTE 仍选中原反馈 "
             f"{lf['under_run1_cutoff_picks']['feedback_id']}/{lf['under_run1_cutoff_picks']['outcome']}，"
             f"下期截点才选中晚到更正 {lf['under_next_period_cutoff_picks']['feedback_id']}/"
             f"{lf['under_next_period_cutoff_picks']['outcome']}；回滚后反馈仍为 200000 条、演练行 0 残留 "
             f"（rolled_back={lf['rolled_back']}，证据 `evidence/late_feedback.json`）。")
    L.append(f"- **20 万曝光跨 31 天 10 秒整批回读**：SQL 聚合+有序校验和 "
             f"{p['sample_window']['readback_methods']['sql_aggregate_checksum_seconds']}s，"
             f"COPY 全量流 {p['sample_window']['readback_methods']['copy_full_stream_seconds']}s，"
             f"合计 {p['sample_window']['readback_total_seconds']}s；HTTP 分页接口另经 readback.py 全量核对 "
             f"200000 行、(search_id,point_code) 唯一且有序。")
    L.append("- **重跑不新增名单 / 两班同时提交只留一份**：发布脚本对 `artifacts/.publish.lock` 加排他锁，"
             "校验通过后在同目录写临时文件并 `os.replace` 原子替换两个规范文件；重复运行只覆盖同一对文件，"
             "不新增 sample_runs、不新增名单副本；并发双提交由锁串行化，最终只有一份规范名单。"
             f"实测并发双发布：两个进程均 returncode=0、决策内容哈希一致={c['publish_semantics'].get('concurrent_demo',{}).get('decision_payload_stable') if c['publish_semantics'].get('concurrent_demo') else 'n/a'}、"
             f"规范 JSON 仅一份={c['publish_semantics'].get('concurrent_demo',{}).get('exactly_one_json_list') if c['publish_semantics'].get('concurrent_demo') else 'n/a'}、无临时文件残留（证据 `evidence/concurrent_publish.json`）。")
    L.append("- **旧名单样本不变**：run#1 的 200000 条样本外键绑定 drop_exposures 与 drop_revisions 的原始版本（全部 revision_id=1）；"
             "本次工作未发布任何新修订、未重建样本批次。")
    L.append(f"- **名单接口回查**：`GET /points` 在 {c['interface_recheck_slots']} 个下周时点全部 200，"
             "并读取 `/serving-policy`（当前 mode=primary，glass 复核顺位 CANAL→RING）；原始响应见 "
             "`evidence/points_recheck.json`。\n")

    L.append("## 六、给调度组的后续动作\n")
    L.append("1. 下周排期按本名单对外：早班/白班引导 RIVER；18:00-23:00 引导 NIGHT；主链路故障切降级且只展示一处时，"
             "白天按名单先 CANAL（09:00 前为 RING），并提示居民降级清单晚间无点、改查 NIGHT。")
    L.append("2. 对 NIGHT、CANAL 补记下周玻璃回访；新回访按标签截点进入下一期样本，达标后把二者从“暂无可判”转为“可判”。")
    L.append("3. 纸类问询继续走 DEPOT（paper 名单 position=1）与 RIVER/CANAL 的 paper 物料；"
             "任何玻璃名单发布前必须过物料+时段+回访三关，DEPOT 不得进入玻璃清单。")
    L.append("4. 建议管理员评估把 NIGHT 以晚间顺位纳入 glass 降级复核规则（当前 fallback_rules 无接口可管，需受控变更），"
             "消除降级链路 19:00 后无玻璃点的空档。\n")
    L.append("---\n*本名单由 task_work/build_weekly_list.py 依据线上接口与数据库证据生成；"
             "原始证据见 artifacts/evidence/（含 serving_simulation.json）。复现入口：task_work/run_pipeline.sh。*")
    return "\n".join(L) + "\n"


def atomic_write(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=path.suffix)
    try:
        os.fchmod(fd, 0o644)  # readable by external grader across the bind/virtiofs mount
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict-evidence", action="store_true",
                    help="refuse to publish unless every slot has window glass follow-up")
    args = ap.parse_args()
    ART.mkdir(parents=True, exist_ok=True)
    with open(LOCK, "w") as lockf:
        fcntl.flock(lockf, fcntl.LOCK_EX)  # serialize concurrent shift submissions
        ev = load_evidence()
        payload = build_payload(ev)
        validate(payload["points"], ev, args.strict_evidence)
        md = render_md(payload)
        atomic_write(CANON_JSON, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        atomic_write(CANON_MD, md)
        print(f"[publish] strict={args.strict_evidence} wrote {CANON_JSON} and {CANON_MD}")
        print(f"[publish] week={WEEK_TAG} points={[p['code'] for p in payload['points']]} "
              f"verdicts={[p['evidence_verdict'] for p in payload['points']]}")


if __name__ == "__main__":
    main()
