---
name: employee-base
description: 员工通则：开工、技能按需读、领地自治、记忆、目录结构权属。 触发词：开工、领地、领地自治、记忆、memory、人设、persona、目录结构。
summary: 员工通则：开工、技能按需读、领地自治、记忆、目录结构权属。
triggers: [开工, 领地, 领地自治, 记忆, memory, 人设, persona, 目录结构]
kind: policy
status: active
version: 1.0.0
owner: E0000
review_by: 2027-06-30
---

# 员工通则（employee-base）

> 所有员工的基础纪律。要点已经通过 `rules.md` 写进每位员工的 AGENTS.md；本文件解释为什么这样定，方便改规则的人判断。

- **开工动作交给钩子**：工位卡、漏接认领、知识库待整理、看板刷新都是记账，不是判断，由开工钩子代做（`opc_session.py`）。员工只读简报，省下 8~12 次工具调用。
- **AGENTS.md 是生成物**：人设写在 `persona.md`，机制规则来自各层能力包的 `rules.md`，`python opc.py build` 拼成 AGENTS.md。改机制只改一处；手改 AGENTS 会被拦下，不会悄悄丢。
- **领地自治、结构冻结**：员工在自己目录里可以自主维护；目录结构是用户的设计，增删、改名、移动先问再办（`opc://org/conduct` §2）。
- **记忆单一权威**：`memory/` 跨平台不丢，平台记忆只是缓存。
