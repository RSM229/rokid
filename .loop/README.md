# `.loop` 协议：阶段二持续开发

本目录是「设计稿 ↔ 代码」持续对齐的 loop 状态，对应 `docs/agent-runtime-fusion-design.md` §4/§7。

## 每步闭环（缺一不可）

1. **读**：先读设计稿对应章节与当前代码，确认差距仍成立；差距已闭合就先改文档再决定是否继续。
2. **实现**：最小可用增量，不混入无关改动。
3. **单测**：新增/更新 `cloud-backend/tests/` 用例。
4. **破坏验证**：证明旧行为确实被改变（不是只加代码）。
5. **构建检查**：Python 编译 / 前端构建（涉及哪端跑哪端）。
6. **同步文档**：更新差距表行号与结论、§4.1 状态、必要时调整设计决策。
7. **记录**：写 `.loop/log/YYYY-MM-DD-stepN.md`，更新 `.loop/state.json`。
8. **提交 + 推送**：提交信息含步骤编号；推送失败在 state 标记 pending_push 并保留本地提交。

## 门禁

- `node scripts/verify_runtime_fusion.cjs` 必须 PASS（按 `HEAD` 基线解析引用）。
- 相关单测必须通过；跳过用例要写明原因。
- 文档与代码同一提交或相邻提交，不得只改代码不改文档。

## 状态文件

`state.json`：

```json
{
  "phase": "phase2",
  "design_doc": "docs/agent-runtime-fusion-design.md",
  "updated_at": "YYYY-MM-DDTHH:mm:ss+08:00",
  "steps": [
    { "id": 1, "name": "循环与终止", "status": "completed|partial|pending|blocked", "commit": "hash", "evidence": "…" }
  ],
  "next": 3,
  "pending_push": false,
  "notes": []
}
```

## 停止条件

- 8 步全部 completed，且 `verify_runtime_fusion.cjs` 与相关单测通过，文档 §4.1 与代码一致。
- 任一步被生产约束阻塞：状态置 blocked，写清原因，不跳过继续下一步。
