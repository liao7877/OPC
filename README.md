# OPC

> **Organization for AI-Agent Companies**：让多个 AI 岗位围绕同一项需求分工、交接和验收的本地优先框架。

## 第一次来，从这里开始

假设总管、文案、开发和测试都说官网改完了。你需要知道：**测试的是哪一版？谁验收了？哪些事还没获准做？** 两册用同一项离线改版演示，下载到同一目录后用浏览器打开即可，不必先启动服务。

| 你想解决的问题 | 建议读法 |
|---|---|
| 第一次用，只想知道怎么交代工作 | [用户手册 v2 · 零安装练习](USER_GUIDE_v2.html#try) → [打开工位](USER_GUIDE_v2.html#setup) → [复制派活示例](USER_GUIDE_v2.html#brief) → [检查结果](USER_GUIDE_v2.html#review) |
| 想弄懂整个系统为什么这样设计 | [系统指南 v2 · 总体回路](SYSTEM_GUIDE_v2.html#overview) → [工牌与执行](SYSTEM_GUIDE_v2.html#run) → [工单与双账](SYSTEM_GUIDE_v2.html#walk) → [设计取舍](SYSTEM_GUIDE_v2.html#design) |
| 看板不对、没有结果或外部没更新 | [按现象排查](USER_GUIDE_v2.html#help) → [看板批次](SYSTEM_GUIDE_v2.html#views) → [巡检 21 项](SYSTEM_GUIDE_v2.html#patrol) → [外部冲突演示](SYSTEM_GUIDE_v2.html#sync) |
| 负责部署、改机制或接手维护 | [原则、决策与命令索引](SYSTEM_GUIDE_v2.html#map) → [维护者手册](MAINTAINER.md) → [跨平台接入](AGENT_ECOSYSTEM.md) |

**先认清三个边界**：派工返回 `assigned` 可能只是拿到工牌；运行回报 `done` 不等于业务验收；看板同步 `ok` 不等于外部写回成功。分别看实际执行记录、验收结论和外部回读证据。

## 这是什么

AI 宿主提供模型和可用工具，OPC 的 Python 程序管理定位、派工、记录、检查与看板。组织根放通用机制，`C001` 是公司实例，`company-template/` 是新公司母版。OPC 不会凭一个员工目录自动运行模型，也不替用户批准上线、外发或跨权限操作。

- **文件系统即真相**：本地工单、工作记录和正式知识以源文件为准，外部资源按绑定和字段归属对账，看板 / 报表 / 界面只是它的投影（可重建、不污染真相）。
- **单一真相**：任何事实只有一个权威出处，用引用（路径 / 声明）代替复制。
- **技能分层隔离**：公司级 / 团队级 / 私有，谁需要就放哪层。
- **多 Agent 平台统一接入**：WorkBuddy / Claude Code / Codex 各自机制不同，本仓库统一记录「怎么接入」。

---

## 目录结构

```
OPC/
├── AGENTS.md / MAINTAINER.md  # 根规范：AGENTS=全员规则（每次会话注入）；MAINTAINER=机制维护者手册（总管/维护者按需读）
├── CONDUCT.md              # 员工职业守则：带方案来、自主分级、主动发现、岗位主动性（opc://org/conduct）
├── FILES.md                # 文件与资料规范：给人看/给 agent 看放哪、格式、写法、版本（opc://org/files）
├── AGENT_ECOSYSTEM.md      # 多 Agent 平台接入规范（WorkBuddy/Claude Code/Codex 目录、披露机制、junction 接法）
├── PRINCIPLES.md           # 组织级设计原则（P1–P33：架构哲学/技能体系/工程实践/协作流程/红线/跨平台/内容治理/机制讲解/知识分层）
├── MECHANISM_PLAN.md       # 机制方案（运行 / 协作 / 派活机制的设计与规划）
├── opc.toml                # 根定位、公司注册、实体前缀、服务、运行时与巡检配置
├── opc_mcp.py              # 聊天派活入口（MCP 服务）：在已接入且有权限的宿主中查人、派活、回报和查运行记录
├── opc_ask.py              # 员工运行时内核：找人/判项目/员工工牌/回报与项目进展/后台 CLI 会话
├── opc_resolver.py / opc_model.py / opc_tickets.py / opc_dashboards.py  # 命名空间运行时 + 机制层生成器（公司目录零机制代码）
├── opc_service.py / opc_patrol.py / opc_projection.py  # 本机服务、巡检、批次发布
├── opc_build.py / opc_session.py / opc_employee.py / opc_init.py  # 规则生成、会话、员工包、建司
├── opc_schema.py / opc_runtime.py / opc.py  # 状态契约、解释器选择、统一命令
├── opc_sync.py / opc_integrations.py / opc_integration_bridge.py / integrations/  # 对账、契约、桥接与连接器
├── opc_privacy.py / opc_publish.py  # 隐私策略与隔离构建
├── companies/C001/          # 示例公司稳定锚（junction 或 symlink → 真实公司目录）
│   ├── company.md          #   公司档案（定位 / 编制 / 边界）
│   ├── AGENTS.md / CLAUDE.md # 公司级角色与红线（跨平台兜底）
│   ├── E0000-AI员工-总管/ 等  #   员工级工作区（当前目录可带说明后缀，显示名登记于 roster 岗位列，各含 mydesk/worklog/skills）
│   ├── T001-…/   #   团队级工作区（含 teamboard / 团队技能）
│   ├── P0004-…/             #   项目目录（实体即目录，归属用字段声明，目录可带说明后缀）
│   ├── workbench/           #   工单看板系统（tasks/ 记工单，affairs/ 记常设事务，看板 HTML 为投影）
│   ├── knowledge/           #   公司共享知识、术语表与索引；个人记忆与项目原件不在此汇总
│   ├── skills/              #   公司级技能实体（junction 接入平台披露）
│   ├── dashboard.html                      # 公司看板（数据由 OPC 根生成器产出）
│   └── page-templates/      #   dashboard / mydesk / teamboard 模板
├── company-template/        # 新公司脚手架：由 init 填充、登记并装配
│   ├── company.md / workflow.md / 目录结构说明书.md
│   ├── E0000-AI员工-总管/    #   总管岗模板
│   └── skills/ / templates/ / workbench/ / page-templates/
└── create-company/
    └── SKILL.md             # 「开公司」技能：按模板 + 规范一键拉起新公司
```

---

## 核心文档

| 文件 | 作用 |
|---|---|
| [用户手册 v2](USER_GUIDE_v2.html) | 浏览器阅读：11 章，含模拟验收、派活话术、交接、看板、提醒和排障。 |
| [系统指南 v2](SYSTEM_GUIDE_v2.html) | 浏览器阅读：20 章，含机制图解、案例分支、数据来源、失败与恢复，以及源码定位。 |
| [原用户手册](USER_GUIDE.html) · [原系统指南](SYSTEM_GUIDE.html) | 历史版本，保留作对照；操作和实现说明优先看 v2 与当前代码。 |
| [`PRINCIPLES.md`](PRINCIPLES.md) | 组织级通用原则（P1–P33）。搭任何新东西前先通读。 |
| [`AGENT_ECOSYSTEM.md`](AGENT_ECOSYSTEM.md) | 多 Agent 平台接入规范：各平台技能目录、渐进式披露、junction 接法。 |
| [`MECHANISM_PLAN.md`](MECHANISM_PLAN.md) | 运行 / 协作 / 派活机制的设计方案与评审拍板记录。 |

---

## 系统初始化（首次使用或换电脑）

> 以下在含 `opc.toml` 的组织根执行。只读文档不需要自举。自举会写本机配置、安装钩子并默认注册和尝试启动服务；已有外部绑定时，先确认对账和写回范围。开工门禁未通过先排障。详见 [命名空间设计](opc-namespace-design.md) 与 [用户手册](USER_GUIDE_v2.html#setup)。

1. **装 Python ≥ 3.11**（核心脚本要求；resolver 依赖标准库 `tomllib`）：Windows 用 `python --version` 验证，macOS/Linux 用 `python3 --version`（下文按你的平台替换 `python3`/`python`）。也可运行 `python3 opc_runtime.py` 查看 OPC 实际选用的解释器；入口脚本从旧版 Python 启动时会自动寻找受支持版本，找不到时设置 `OPC_PYTHON`。
2. **一键自举**：在 OPC 根执行 `python3 opc_resolver.py --bootstrap`，它会自动完成——
   - 重建稳定锚 `companies/<cid>` 与各层技能披露链接（OS 级链接不入库，clone 后必缺）；
   - 安装 pre-commit 门禁钩子（提交前拦截失效引用）；
   - 重建看板数据与技能索引（产物不入库，clone 后必缺）；
   - **注册 OPC 服务自启**（决策 #18：常驻后台中枢——看板实时化/巡检/风险预警通知全由一个 headless 进程承载，`http://127.0.0.1:8765`）
     - Windows 用启动文件夹，macOS 用 launchd，Linux 用 crontab。`--no-heartbeat` 跳过本次服务注册和拉起，不代表不写其他配置，也不会关闭已有服务。
3. **验证**：运行 `python3 opc_resolver.py --doctor`，检查 `[fix]`、警告、服务根身份和最终结果。doctor 有自愈动作；`python3 opc.py check` 用于静态检查。明确标为未挂载的私有资料仍然不可用。

```bash
# —— 新电脑自举与终检——
python3 opc_resolver.py --bootstrap     # 一键自举（含 OPC 服务自动注册+拉起；Windows 把 python3 换成 python）
python3 opc_resolver.py --doctor        # 终检，全绿才开工（含「OPC 服务在跑」探活）
python3 opc.py resolve opc://company:C001/employee/E0000  # 示例：定位总管实际工位

# —— 各模块内置自测（维护者在隔离环境按需选用，不是初始化步骤）——
python3 opc_resolver.py --selftest && python3 opc_model.py --selftest
python3 opc_tickets.py --selftest && python3 opc_dashboards.py --selftest && python3 opc_patrol.py --selftest
python3 opc_sync.py --selftest && python3 integrations/feishu.py --selftest  # 在线协作内核 + 飞书 fake HTTP
python3 opc.py selftest                 # 或一条命令跑全部模块自测

# —— 统一入口（旧脚本照常可用；`python3 opc.py help` 看全部）——
python3 opc.py help                    # 一行一条，按目的选用，不要串成管道
python3 opc.py check                   # 静态引用检查
python3 opc.py ticket --company C001 --verify  # 只读核验工单投影
python3 opc_dashboards.py --company C001 --verify  # 核验看板数据和深链
# build、hooks、patrol、boards、employee pack 等涉及生成或写入，按需确认后执行
# python3 opc.py employee pack E0014      # 员工打包（先扫隐私，命中即拦，报告在 _AI工作区/员工包/）
# python3 opc.py members                  # 成员与角色（私有 members.toml）
# 想在任意目录敲 `opc`：在 OPC 根 `pip install -e .`（只支持可编辑安装，不发布 PyPI）

# —— 看板不同步时（新电脑 / 目录搬家 / 多份 clone）——
python3 opc_resolver.py --doctor   # 服务探活含「根身份校验」：端口上是别的根的服务会点名 + 给处置命令；失效旧目标可自愈，有效的其他副本要人工核对

# —— 公司目录改名/迁移后（引用自愈）——
python3 opc_resolver.py --ensure-links  # 零参数，按 company.md 的「公司 ID」扫描发现，幂等
```

**跨平台说明**
- 稳定锚：Windows 用 junction（`mklink /J`，普通用户可建）；macOS/Linux 用 symlink（`os.symlink`）。二者对浏览器/OS 透明，运行时层 HTML 双击即用。
- `.ps1` 脚本必须以 UTF-8 **带 BOM** 落盘（Windows PowerShell 5.1 对无 BOM 的 UTF-8 中文按 GBK 误读会语法错）。
- 巡检、通知与看板定期更新由 `opc_service.py` 调度。自启方式见下方服务说明。GitHub Actions 配置了三系统测试矩阵；本机登录、通知权限及外部平台仍需单独核验。

---

## 怎么用

**0. 先派一件事**：用 `python3 opc.py resolve opc://company:C001/employee/E0000` 找到示例公司总管的真实目录，用 AI 宿主把它作为工作区打开新会话。先确认身份和可用能力，再说目标、资料、交付物、时限和验收方式。多公司时显式指定公司，不能只按员工 ID 区分。见[派活范例](USER_GUIDE_v2.html#brief)。

**1. 开一家新公司（先预演）**
- `python3 opc.py init --name 公司名 --biz 一句话业务域`：复制母版、填编号、登记 opc.toml、建锚、生成 AGENTS、索引、看板、钩子、引用校验一次做完（加 `--dry-run` 先看）。若后处理失败，先核对公司是否已经登记，避免重复创建。
- 员工人设写在各员工目录的 `persona.md`，AGENTS.md 是 `python3 opc.py build` 的生成物（不手改）。
- 纪律类技能（如 ticket-system，以同步清单为准）真相源在实例：改完实例侧跑 `python opc_resolver.py --sync-skills` 单向刷进模板（C 方案），`--diff-template` 复核归一。

**2. 接平台披露（以 WorkBuddy 为例）**
- 把技能实体放 `{层}/skills/<name>/SKILL.md`；
- 建 junction：`` New-Item -ItemType Junction -Path "{层}\.workbuddy\skills" -Target "{层}\skills" ``（macOS/Linux 用 `ln -sfn`，或直接 `python opc_resolver.py --ensure-links` 全层幂等重建，`--doctor` 会校验）；
- 技能触发词索引：`python opc_model.py --sync-index` 一键重生成各层 `skills/INDEX.md`（生成物，勿手改；`--list-skills` 实时查看）；
- **新开会话**后技能被平台渐进式披露（会话启动时扫描，当前会话不刷新）。

**3. OPC 服务**：自举默认尝试注册开机自启并即时拉起，两步结果分别核对。服务负责看板、巡检和通知，不是驻场的 AI 执行者。

| 能力 | 说明 |
|---|---|
| 看板更新 | 看板从 `http://127.0.0.1:8765/{公司ID}/dashboard.html` 打开，服务按变动与周期重算。“同步”会触发重算及已配置的外部对账，可能写回远端；不是普通页面刷新 |
| 巡检实时化 | 数据变动即巡检 + 周期兜底（阻塞解锁/认领缺口/脱期事务/升级信箱/号池水位/**工单逾期与停滞预警**…），异常写入 `workbench/patrol-log.md` |
| 主动通知 | 符合通知策略的新发现可触发系统通知（Windows/macOS/Linux 各自原生弹窗；`opc.toml [patrol].notify` 可关），默认每天 `09:00` 汇总重提未处理项 |
| HTTP 边界 | GET `/api/ping` 查根与租户，GET `/api/{公司ID}/` 下的 `tickets`、`dashboard`、`patrol`、`ping` 分别查投影、巡检与健康状态。唯一动作接口为同源 POST `/api/{公司ID}/sync`。 |

- 服务启动时读取 `opc.toml` 登记的公司逐家装配，新建公司后核实租户清单。`[service]` 配端口、周期、摘要等，`[patrol]` 控制巡检通知及勿扰时段。
- 跨平台自启：Windows=启动文件夹 `OPC-Service.vbs`（headless 无窗口）；macOS=launchd LaunchAgent；Linux=crontab `@reboot` 标记块。删自启项即卸载；`python opc_service.py` 可前台手动跑（`--open` 顺带开浏览器）。

**3.1 在线协作 Level 3（飞书第一版）**
- 员工先加载公司级 `feishu-bitable` / `feishu-knowledge` Skill；执行通道优先采用已核验 CLI 或官方 HTTP API，MCP 仅作可选 fallback。
- 平台中立契约在 `opc_integrations.py`，reconcile/冲突/墓碑/事件账本在 `opc_sync.py`，飞书 HTTP 边界在 `integrations/feishu.py`；运行态写入公司根 `.opc-sync/`（已忽略，不入库）。
- 使用 `integrations/feishu.example.json` 复制出**仓库外的本机私有配置**后替换测试资源 ID，核对绑定方向、字段归属、白名单并取得写回授权后，再运行 `python opc_sync.py --root <公司根> --config <私有配置.json> --reconcile`。示例文件不含凭据；真实 `FEISHU_APP_ID` / `FEISHU_APP_SECRET` 只放环境变量或系统凭据库。
- `python opc_sync.py --root <公司根> --status` 查看连接/绑定/shadow/冲突数量；`--project` 重建给看板和巡检读取的标准 projection。
- 第一版开放多维表格读取与字段白名单的单条有限更新、Wiki/DOCX 只读；批量、删除、表结构、权限和知识自动晋升默认关闭。

**4. 跑看板**
- 服务启动后，默认在 `http://127.0.0.1:8765/{公司ID}/dashboard.html` 托管看板。进程存活不代表数据最新，必要时核对服务根、公司、生成错误及批次。
- 离线应急可在公司根执行 `run_boards.bat`（Windows）/ `./run_boards.sh`（macOS/Linux；其他 shell 先核对脚本兼容性）：薄壳自动反查本公司 ID 并调 OPC 根 `opc_tickets.py` / `opc_dashboards.py` 一次性重算（已降级为手动应急工具，决策 #18）；工单以 `workbench/tasks/` 为准，其他视图还汇总花名册、个人账与事务。手动生成固定文件不等于发布新的 API 批次。

> 详细跨平台接入与子 Agent 派活机制见 [`AGENT_ECOSYSTEM.md`](AGENT_ECOSYSTEM.md)；原则与红线见 [`PRINCIPLES.md`](PRINCIPLES.md)。

---

## 仓库约定

- **双远程模型**：`origin`（github.com/liao7877/OPC）是**公开**远程，供他人 fork，只收「剥离私有路径后」的干净 `main`；另设私有远程（默认名 `backup`，建议 Private）承载**含私有的全量** `main` = 版本管理 + 异地备份。详见下方「对外发布」。
- `.gitignore` 已排除 `.workbuddy/`、`node_modules`、`*.log`、`.env`、`.pem` 等；发布时再按 `.opc-private-paths.txt` 二次剥离，双重保险。
- 默认分支 `main`；提交信息用中文，聚焦「做了什么」。

---

## 对外发布与私有备份
公开远程只接收经 opc_privacy.py 过滤的 main 全历史；pre-push 拒绝直推公开地址及其别名。私有备份目标必须实际确认并登记 opc.privateRemote；未配置远程时可使用仓库外的版本化文件备份。本地同盘副本不等于异地保护。

- scripts/opc-publish.sh / .ps1：默认离线构建并验证历史和命名空间，不上传。已登记 `opc.privateRemote` 后，`main` 每次提交由 `post-commit` 自动先推送私有全量，再推送公开脱敏版；公开发布失败会明确提示。
- --preview-working：离线包含未提交修复，不能同时 --push。
- --push：要求工作树干净、main 已提交，验证通过后才上传公开目标。
- 依赖 Python 3.11+、git-filter-repo；入口通过 opc_runtime.py 选择受支持解释器。
- 私有目录按任意层级匹配，私有实体按 ID 匹配，附加路径在 .opc-private-paths.txt。唯一合成回归测试例外由共享策略明示。
- 完整执行标准：opc://company:C001/skill/privacy-publish。

## 运行状态判读

doctor 显示私有实体“未挂载”表示资料尚未恢复；显式声明只解释缺席，不能让已挂载实体的断链通过。恢复时挂回原始私有目录后重跑 `python3 opc_resolver.py --ensure-links` 和 `--doctor`；不要创建占位文件来消除提示。/sync 的 ok 表示本地生成，partial=true 或 integration_ok=false 表示外部集成仍有问题。HTTP 仅开放白名单看板页面、数据、查询 API 和上述 POST 同步动作；原始资料通过本地文件系统访问。

服务启动共用跨进程单实例锁，防止自启与即时启动竞争。手动、监听、周期重算共用生成锁，内容哈希检测删除与快速修改，发布前复查源快照。回归入口：python _AI工作区/回归测试/test_runtime.py；CI 覆盖 Windows/macOS/Linux × Python 3.11/3.13。

初始化验收：bootstrap 保留生成器、自启注册与服务启动的真实失败并返回非零；自启失败仍独立尝试即时启动。公开发布使用远端 main 的已观测版本作为 force-with-lease 条件，远端变动则拒绝覆盖。

### 隔离验证与编码边界

CI 环境的 doctor/bootstrap 跳过机器自启项修改与服务拉起；不注册或启动服务的自举使用 --no-heartbeat，终检不会重新注册服务。模板 diff 忽略 .opc-*.lock 运行锁，保留依赖锁文件比较。管道输入用 BOM 识别 UTF-16，其余优先 UTF-8 再回退本机编码；跨平台自测固定覆盖 cp1252 与 GBK，不假定系统代码页支持中文。

所有核心 CLI 的 stdout/stderr 由 opc_runtime.configure_output 统一为 UTF-8，管道重定向不依赖 Windows 控制台代码页。
