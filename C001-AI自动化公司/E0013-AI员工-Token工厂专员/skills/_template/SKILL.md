---
name: 技能名-kebab-case
description: 一句话说明本技能做什么 + 触发词（用户提到这些场景时加载）。触发词：触发词1、触发词2。
summary: 一句话说明本技能做什么 + 触发词（用户提到这些场景时加载）。
triggers: [触发词1, 触发词2]
# ---- 能力包字段（可选；技能 = 能力包：放在哪层，哪层的员工就拥有它——本人 skills/ / 团队 T*/skills/ / 公司 skills/）----
# always: true                    # 规矩/流程/方法论类：开工即读全文并遵守（不等触发词）
# grants: ["Bash(dws:*)"]         # 工具权限：拥有此技能的员工运行时自动放行（命令行前缀、MCP 工具名 mcp__<服务>）
# requires: [dws]                 # 依赖的本机命令：没装时开工自检提示、员工停下请示
# mcp: mcp.json                   # 本技能目录内的 MCP 配置片段 {"mcpServers": {...}}：员工后台会话自动挂载（自研工具服务走这里）
# denies: ["Bash(rm -rf:*)"]     # 禁用工具：拥有此技能的员工一律不许用（禁止优先，压过任何 grants）
# kind: method                    # policy=纪律（上层说了算，下层同名改不动）/ method=手艺（就近覆盖）；不写：always 或公司/团队层→policy，本人层→method
# derived_from: opc://company:<cid>/skill/<名称>   # 覆盖上层同名手艺时必填：声明改自哪份（不写 = 未声明冲突，doctor 报警）
# ---- 生命周期（可选；不写 = active）----
# status: active                  # draft（只本人可见）/ active / deprecated（仍生效但提醒换用）/ archived（不再生效，可删）
# version: 1.0.0                  # 改了行为就升版本，并在本目录 CHANGELOG.md 记一行
# owner: E0001                    # 维护人：负责更新、回复冲突与弃用
# review_by: 2027-06-30           # 到期复审：巡检到期提醒维护人确认是否仍适用
# replaced_by: 新技能名            # deprecated 时填：换用谁
# sunset: 2027-03-31              # deprecated 时填：哪天转 archived
---

# 技能标题

> 自解释：本技能告诉你怎么完成【场景】。按步骤执行即可。工具类技能写清：能做什么、典型命令、红线（哪些操作先问用户）。

## 步骤
1. ...
2. ...

## 红线
- ...（凭据只写保管位置，不写原文——能力包可分享给别人用）

## 模板/示例
（可选）
