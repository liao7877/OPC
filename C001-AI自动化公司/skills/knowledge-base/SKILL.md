---
name: knowledge-base
description: 知识库：三级知识库的查询、登记、上浮与只读纪律。 触发词：知识库、knowledge、上浮、沉淀、登记条目、KB。
summary: 知识库：三级知识库的查询、登记、上浮与只读纪律。
triggers: [知识库, knowledge, 上浮, 沉淀, 登记条目, KB]
kind: policy
status: active
version: 1.0.0
owner: E0000
review_by: 2027-06-30
---

# 知识库（knowledge-base）

> 规则全文与条目模板在 `opc://company:C001/knowledge/KB.md`（权威）；本能力包把每位员工都要守的要点通过 `rules.md` 写进 AGENTS.md。

- **三级同构**：员工级 `knowledge/` 可写；团队级、公司级只读，由 lead 和总管维护。
- **memory 和 knowledge 分工**：memory 是时序流水，细节优先，不进索引、不上浮；knowledge 是提炼过的条目，进索引、可上浮。
- **上浮准入**：脱离原作者和原上下文仍成立，并且跨 2 个以上角色有用。上浮由总管审批，`python opc.py promote <条目> --to company`。
- **腐烂防护**：巡检 #14/#15/#16 只发现过期、重复、长期零命中，处置由人裁决，永不自动删除。
