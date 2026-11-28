# 证明题过程分核定服务

一道证明题有多条解法、同一行作答可能支撑多个评分点时，用本服务核定过程分：
录入评分点（分值、可用答卷行号、可选前置组合），服务求出**最高总分**，
给出一份**注明证据行的给分表**；只在部分最高分方案中得分的点会**标记给老师复核**。

## 快速开始（Docker Compose）

```bash
docker compose up -d --build
# 打开 http://localhost:8000/docs 交互试算（内置一道双证法路径的示例，可直接 Try it out）
docker compose down
```

本地开发（无需 Docker）：

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload        # http://localhost:8000/docs
pytest tests/ -q                     # 运行自测
```

## 评分规则（模型）

- 最多录入 **12** 个评分点；每点注明：分值（可含小数）、可作证该点的答卷行号列表、可选前置组合。
- 每个得分点**选一行作证**；**同一行最多用一次**；**每点只计一次**。
- 前置组合 `prereq_groups` 是"或-与"结构：至少一组内的点**全部得分**，本点才可给分；
  组内用 1-based 序号引用，**只能引用排在前面的点**（录入时校验）。
- 在所有满足约束的给分方案中取总分最高者；达到最高分的方案可能有多份。

## API

`POST /api/grade`

```json
{
  "points": [
    {"label": "设定与辅助线", "score": 2, "lines": [1]},
    {"label": "全等路径核心", "score": 3, "lines": [2], "prereq_groups": [[1]]},
    {"label": "相似路径核心", "score": 3, "lines": [2], "prereq_groups": [[1]]},
    {"label": "结论",         "score": 2, "lines": [4], "prereq_groups": [[2], [3]]}
  ]
}
```

响应（`table` 即选定的一份最优给分表，`evidence_line` 为作证行号）：

```json
{
  "max_score": 7.0,
  "optimal_plan_count": 2,
  "table": [
    {"point": 1, "label": "设定与辅助线", "score": 2.0, "awarded": true,  "evidence_line": 1, "needs_review": false},
    {"point": 2, "label": "全等路径核心", "score": 3.0, "awarded": true,  "evidence_line": 2, "needs_review": true},
    {"point": 3, "label": "相似路径核心", "score": 3.0, "awarded": false, "evidence_line": null, "needs_review": true},
    {"point": 4, "label": "结论",         "score": 2.0, "awarded": true,  "evidence_line": 4, "needs_review": false}
  ],
  "review_points": ["全等路径核心", "相似路径核心"]
}
```

字段说明：

| 字段 | 含义 |
| --- | --- |
| `max_score` | 最高总分 |
| `optimal_plan_count` | 达到最高分的方案数（按得分点集合计，不区分证据行选法） |
| `table[].awarded` / `evidence_line` | 选定方案中该点是否给分及作证行号 |
| `table[].needs_review` / `review_points` | 该点只在**一部分**最高分方案中得分，标给老师复核 |

并列最高分时，展示的给分表按"给分点更多优先、再取序号最小者"确定，保证同一请求结果稳定。

## 实现要点

- `app/solver.py`：点数 ≤ 12，枚举全部 2^12 个子集；前置约束逐一校验，
  证据行冲突用**二分图匹配（增广路）**判定可行性；收集所有最优子集，
  统计每个点在最优方案中的出现次数，介于 0 与方案数之间的即复核点。
  分值用 `Decimal` 精确求和。12 点最坏情况求解约 50 ms。
- `app/schemas.py`：Pydantic 录入校验（1–12 点、行号 ≥ 1、分值 > 0、
  前置只引用前面的点、前置组非空、label 唯一），错误返回 422 及中文提示。
- `app/main.py`：FastAPI 装配，`GET /health`、`GET /`、`POST /api/grade`，文档在 `/docs`。

## 自测

- `pytest tests/ -q`：19 个用例（独立给分、同行冲突取高分、匹配挤占行、
  并列最优触发复核、前置与/或/永不满足、小数分值、12 点上限及各类 422 校验）。
- 另用独立朴素实现（子集 × 全排列分配）对拍 600 个随机用例，最高分全部一致。

## 余项 / 说明

- 复核判定按"得分点集合"统计方案数；同一集合的不同证据行选法不重复计数。
- 未做持久化与多用户：每次请求独立计算，重启无状态。
- 本仓库交付环境无 Docker 守护进程，镜像构建未实际执行；
  `Dockerfile`/`docker-compose.yml` 所用依赖版本与本地自测环境（Python 3.11）一致。
