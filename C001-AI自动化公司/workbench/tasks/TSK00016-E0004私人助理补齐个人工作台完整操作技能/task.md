---
id: TSK00016
title: E0004私人助理补齐个人工作台完整操作技能
status: review
owner: E0000
project: 
priority: 中
type: 任务
due: 
tags: []
created: 2026-11-10
updated: 2026-11-10

---

用户 2026-11-10 要求：检查私人助理（E0004）是否有全套操作个人工作台（https://www.workbuddy.link/p/5xPV3gxauFdaX9sQO6rPVN）的技能，没有就补齐，使其具备与总管同等的实操能力。

**检查结论（缺口）**：E0004 原技能只有 1.8KB 薄壳 SKILL.md，含「接办七步 + 私有档案指针」，但**完全没有执行通道**——无 `scripts/wb.py`（唯一执行器）、无 `config.json`（页面与四表连接）、无 `references/data-contract.md`（字段契约）、无 `references/local-notes.md`（使用者授权档位与已定决策）。触发词仅 8 个正式词，用户口语化记录（"记一下"、"做完了"）不会触发加载。结论：**知道自己该管工作台，但没有任何实际读写工具**。

**处置**：部署执行件 + 重写主干 + 拆分细节层 + 扩充触发词 + 登记隐私 + 更新员工 AGENTS.md 职责与边界。

**验收标准**：
1. E0004 在无总管介入下能独立执行 `state/list/find/add/update/status/log/alert`。
2. 口语化表达能命中触发词并加载技能。
3. 铁律与授权档位（标准档）在她的技能正文可见，不依赖外部记忆。
4. 公司门禁 doctor 全绿（含 P31 正文 ≤120 行）。
5. 私有件（config.json / local-notes.md）已进仓库隐私剥离清单。
