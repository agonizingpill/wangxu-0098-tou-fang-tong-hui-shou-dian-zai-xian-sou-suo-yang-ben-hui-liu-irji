# task_work — 下周玻璃点名单作业脚本（wangxu-0098）

本目录是完成用户调度任务的可复现脚本；**交付物在 `/workspace/artifacts/`**：

- `artifacts/next_week_glass_points.json` —— 机器可读的 canonical 名单与全部判定/核验字段
- `artifacts/下周玻璃点名单.md` —— 给调度组的中文决策报告（三点、依据、推演、核验记录）
- `artifacts/evidence/` —— 线上接口/数据库/真实服务代码的原始证据 JSON

## 一键复现

```sh
cd /workspace/task_work
./run_pipeline.sh
```

前置：compose 栈已在宿主机运行，本容器经 `host.docker.internal` 访问
网关 `:18397`、后端 `:19397`、PostgreSQL `:17897`（口令见 `/workspace/.env`）。
脚本只用标准库 + 已安装的 `psycopg`，不依赖 Docker。

## 脚本与任务条款对应

| 脚本 | 作用 | 对应任务口径 |
| --- | --- | --- |
| `simulate_serving.py` | 直接导入 `backend/domain` 的真实 `serving.primary/fallback/eligible`，连线上库复算下周各时段、各 `max_results` 的主链/降级结果，并全周 672 个时点检查 DEPOT 玻璃泄漏 | 名单先后、河埠早班、晚班退路、纸点混入 |
| `batch_readback.py` | run#1 全量 20 万样本的 SQL 聚合+有序校验和与 COPY 全流回读并计时 | 20 万曝光跨 31 天、10 秒内整批回读（实测 ~5.4s） |
| `readback.py` | 经 HTTP `/sample-runs/1` 分页（limit=200，1000 页，16 并发）全量回读，校验 200000 行唯一有序 | 接口整批回读的正确性（OFFSET 分页慢，仅作核对） |
| `recheck_interface.py` | operator 登录后调 `GET /points?at=...`（7 个下周时点）、`GET /serving-policy`、`GET /sample-runs/1`、`GET /jobs/1` 存证 | 名单接口回查三点及依据 |
| `demo_late_feedback.py` | 事务内插入晚到更正，分别按本期/下期截点跑 `samples.populate` 的真实 CTE，随后回滚 | 晚到回访下期生效；旧样本不变 |
| `demo_failed_publish.py` | admin 对 RIVER 发非法时段（422）与重复生效时间（409）修订，再回查接口/表 | 发布失败保留旧版 |
| `build_weekly_list.py` | 汇总证据→校验→flock 排他锁+临时文件 `os.replace` 原子发布 canonical JSON/MD；`--strict-evidence` 时因 NIGHT/CANAL 无回访而拒绝发布且不动旧文件 | 重跑不新增名单、两班并发只留一份、无玻璃回访报暂无可判 |
| `demo_concurrent_publish.py` | 同时拉起两个发布进程，验证锁串行、单一副本、决策哈希一致 | 两班同时提交只留一份 |
| `api.py` | 最小 HTTP/JWT 助手 | 接口调用 |

## 结论摘要

下周（2026-12-14~20）三处玻璃点预案：**RIVER 河埠分类角**（早班主力，run#1 有 20 万条玻璃回访、90% 接受，已证实）、
**NIGHT 夜值互助点**（18:00-23:00 唯一纯玻璃晚班退路，窗口无回访→暂无可判）、
**CANAL 运河再生亭**（glass 降级名单 position=1，单槽先给它；窗口无回访→暂无可判）。
RING 为降级第 2 顺位；DEPOT 东库纸品站仅收纸，排除出玻璃名单（全周资格模拟 0 泄漏）。
严格“三处均须有玻璃回访”口径下，本样本窗口仅 RIVER 达标，整体应报“暂无可判”，报告中已如实标注。
