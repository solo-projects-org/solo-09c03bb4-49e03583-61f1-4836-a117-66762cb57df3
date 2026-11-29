# 实操作业连续提交统计

按 **UTC 周一** 划周，统计学员从首次交实操作业那周起的连续提交周数，并按
“首交周 + 周数” 查询入组人数与连续交满该周数的人数。

## 运行

```bash
docker compose up --build -d
curl -s http://localhost:8000/health
```

API 文档：<http://localhost:8000/openapi.json>（FastAPI 自带）。

本地直接跑（不用 Docker）：

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
APP_DB_PATH=data/tracker.db uvicorn app.main:app --port 8000
```

测试：`pip install pytest httpx && pytest -q`。

## 接口

### POST /submissions/batch — 批量上报

```json
{
  "submissions": [
    {"submission_id": "a-w1", "student_id": "alice", "submitted_at": "2026-03-02T09:00:00Z"},
    {"submission_id": "a-w2", "student_id": "alice", "submitted_at": "2026-03-09T00:00:00+08:00"},
    {"submission_id": "a-w3", "student_id": "alice", "status": "revoked"}
  ]
}
```

- `submitted_at` 必须带时区（`Z` 或偏移），入库统一换算为 UTC；不带时区返回 422。
- **同号改期**：同 `submission_id` 再次上报，覆盖时间。
- **同号撤销**：`status: "revoked"`，可带新时间（只改周次）或不带（沿用原时间）。
- **原样重报只算一次**：内容完全相同不产生写入，响应里计入 `unchanged`。
- 撤销不存在的号是空操作，不会预先占用该号。
- 同一个 `submission_id` 换学员上报返回 409；整批回滚。
- 响应：`{"received": 3, "applied": 2, "unchanged": 1, "affected_students": ["alice"]}`。

### GET /stats?first_week=2026-03-02&weeks=3

```json
{"first_week": "2026-03-02", "weeks": 3, "cohort_size": 2, "continuous_count": 1}
```

- `first_week` 必须是 UTC 周一，否则 422。
- `cohort_size`：首交周为该周的学员数。
- `continuous_count`：同一批人中连续周数 ≥ `weeks` 的人数。

### GET /cohorts

所有首交周及其入组人数，按周升序。

## 统计口径

- 一周内有 ≥1 条有效提交即算该周有效；同周多条只算一周。
- 连续周从**首交周**开始逐周检查，遇到第一个缺口即停止；缺口之后的周即使
  再往后连续，也不计入当前首交周的连续数。
- **补齐断周**：补上缺口那一周后，后续已有作业的周会重新接上前面的连续段。
- **首交周变动**：新增更早的提交或撤销最早一条，会重算该学员的首交周与连续周；
  旧首交周汇总扣除该学员，新首交周从新起点算连续周数。
- 入库只重算本批出现的学员；未涉及的学员汇总保持不变。查询只读汇总表。

## 一致性与并发

- 明细写入、学员状态重算、汇总更新在**同一个 SQLite 事务**中提交；任何一步
  失败（含 409 冲突）整批回滚，明细与汇总都保持原状。
- 连接开启 WAL 与 `BEGIN IMMEDIATE`，避免并发写丢失更新。
