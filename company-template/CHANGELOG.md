# company-template 变更日志（机制版本）

> 红线 4：模板升级不自动跟进已建公司（各公司独立演进）。本日志是唯一的模板演进记录——
> 各公司总管入职/巡检时对照本日志与自家 `公司.md` 的「机制基线」字段，决定是否手动跟进。

## [v2] 2026-08-28 · 机制上提 + 自转机制
- 生成器机制代码上提 OPC 根（opc_tickets.py / opc_dashboards.py），公司目录只留 run_boards 薄壳；
- 新增 opc_patrol.py 心跳巡检（公司自转：不依赖用户注意力）+ skills/patrol 清单；
- 新增 opc_schema.py（状态机唯一真相源）；opc_tickets/dashboards/patrol 均带 --selftest；
- workflow.md 新增：返工协议（5.5）/ 入口 B 护栏（5.6）/ 双总管仲裁（5.7）/ 超时升级（5）；
- ticket-system 新增：§1.55 自助取号并发安全 / §1.66 超时升级 / §3.5 离职转移；
- roster 按表头解析（插列/换列序安全）；记忆归一规则（memory/ 权威）；总管重启卡。

## [v1] 2026-08-28 · 初版（命名空间 + 稳定锚 + 工单系统 + 三级看板）

## 2026-11-09
- 同步隐私发布、巡检、工作日志技能和看板模板；缺席私有资料状态、统一生成锁、外部集成部分成功与三平台自启遵循根层机制。

## 2026-12-09 · 开工提速与规范瘦身
- 删除公司 AGENTS、总管 AGENTS 末尾 4 条「沿用根层」复述（运行验收 / 初始化失败 / CI 隔离 / CLI 编码）：规范链已注入根层，复述违反「不重复直挂上层」，条款回收到根 `MAINTAINER.md`「运行边界与验收」。
- 总管 AGENTS 新增「机制维护者手册」引用 `opc://org/maintainer`：根 AGENTS 只留全员规则，机制维护细节拆入 MAINTAINER.md。
- 已建公司跟进：同样删除上述 4 条、给总管补引用行即可；无数据迁移。看板 release 保留策略在根层 `opc.toml [projection]`，对所有公司自动生效。

## 2026-12-09 · 三种对话方式、能力冲突与全生命周期
- 每个工位（公司 / 员工 / 团队目录）由 `--install-hooks` 生成本机配置（MCP、门禁、放行/禁止工具，不入库）：在员工目录开会话即与该员工单聊，`opc_report` 不带 run_id 记进展；在团队目录开会话或「@团队」即派给团队，负责人用回报块 `assignments` 拆给组员。`team.md` 不再列成员，只看 roster。
- 技能新增 `kind`（policy 纪律从上 / method 手艺从近）、`denies`（禁止优先）、`derived_from`（覆盖上层须声明）与生命周期字段 `status / version / owner / review_by / replaced_by / sunset`；技能模板已带。`opc_skills` 工具：新建、影响分析、改状态、升版本、退役（移入 `_retired/`，可恢复）。
- 项目 `status`（active / paused / closed）；巡检新增 #20 技能生命周期与冲突；`CONDUCT.md` §6、`FILES.md` §5 写明规则。
- 已建公司跟进：删掉 `team.md` 里的成员名单；同步巡检技能表 #20 行与技能模板；跑 `python opc_resolver.py --install-hooks` 生成各工位配置；`python opc_model.py --skill-conflicts` 看有无冲突。

## 2026-12-09 · 能力包与职业素养
- 技能即能力包：SKILL.md frontmatter 新增可选 `always`（开工必守）、`grants`（放行工具）、`requires`（本机依赖，doctor 提示）、`mcp`（挂自研工具服务）。归属按放置层：本人 / 所在团队（roster「团队」列）/ 公司；员工 `skills/INDEX.md` 现在也列出团队级技能。
- 根层新增 `CONDUCT.md`（职业守则）与 `FILES.md`（文件与资料规范），核心条款进根 AGENTS「员工职业素养」；回报块新增 `findings`（顺带发现：已处理 / 建议 / 需拍板）。
- 员工 AGENTS 新增「主动职责」段（模板已带占位）；总管职责新增第 6 条「员工赋能」（按层建能力包）。巡检新增 #19 工位整洁度。
- 已建公司跟进：给每位员工补「主动职责」段；总管 AGENTS 同步第 6 条；跑 `python opc_model.py --sync-index` 重建技能索引。

## 2026-12-09 · 员工运行时：聊天派活（opc_mcp + opc_ask）
- 用户在可视化 Agent 里像平时聊天一样派活，不碰命令行：OPC 以 MCP 服务 `opc_mcp.py` 提供 `opc_team / opc_assign / opc_report / opc_runs`，bootstrap/doctor 自动登记（Claude Code/Cursor 项目级 `.mcp.json`；其他平台见 AGENT_ECOSYSTEM「MCP 接入」）。
- 派活自动找人、判项目，返回「员工工牌」由宿主子代理执行；`opc_report` 记结论并记住「员工×项目」进展，下次自动带上。后台模式（`mode=background`）由员工自己的 CLI 会话跑并续接会话。
- 员工骨架新增可选 `employee.toml`（权限/工具/项目台账）。总管 AGENTS「员工调度」与 dispatch-sop 新增模式 C（对话派发，首选；A/B 兜底）。
- 已建公司跟进：同步 dispatch-sop 与总管 AGENTS 第 3 条；需要自动判项目/放行工具的员工补 `employee.toml`（没有也能派）。平台适配在根层 `opc.toml [agent_runtime]`，对所有公司生效。


## 2026-12-09 · 开工钩子、人设与规则分离、员工包、一条命令建公司
- 开工仪式机器化（`opc_session.py`）：SessionStart 钩子建工位卡、提示分身与遗留卡、代认领漏接工单、数知识库待整理文件、服务没跑时后台刷看板，输出 ≤15 行开工简报；员工工位加 SessionEnd 钩子翻卡。任务分 L0/L1/L2（worklog-discipline §零）。
- 员工 AGENTS.md 改为生成物：人写 `persona.md`，`opc build` 拼上花名册身份与各层能力包 `rules.md`，带内容指纹；doctor 自动重建过期的、手改的只提示。新增能力包 `employee-base`、`knowledge-base`，ticket-system / worklog-discipline / concurrent-work 增加 `rules.md`。能力包可带 `plugin.toml`（开工钩子、巡检 #21、配置），`[plugins] disable` 关闭。
- 员工包（`opc_employee.py`）：pack（隐私扫描默认拦截）/ install / upgrade（本地改过的不覆盖）/ distill（记忆 → lessons 候选，人审）。
- `opc init` 一条命令建公司（替代 create-company 手工五步）；私有 `members.toml` 记成员角色（owner / approver / member）、通知渠道与隐私词。`opc <命令>` 统一入口；`pyproject.toml` 仅支持本仓可编辑安装。
- 已建公司跟进：总管跑一次 `python opc.py build --migrate`（从现有 AGENTS 抽出 persona.md，报告写 `_AI工作区/persona迁移报告.md`，过目后 `python opc.py build --force`）；再跑 `python opc.py hooks` 装收工钩子。
