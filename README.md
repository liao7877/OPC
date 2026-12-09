# OPC

> **Organization for AI-Agent Companies** —— 一套「用 AI Agent 跑公司」的组织级框架与规范库。
> 本仓库沉淀：跨 Agent 平台的接入规范、组织级设计原则、机制方案、系统说明，以及一个可复制的 AI 自动化公司示例（`C001`）与开箱模板（`company-template`）。

---

## 这是什么

OPC 不是某个具体产品，而是一套**方法论 + 目录规范 + 技能体系**，用来在同一组织内运行多个由 AI Agent 扮演「员工 / 团队」的公司。核心理念是：

- **文件系统即真相**：领域事实只存在于文件系统，看板 / 报表 / 界面只是它的投影（可重建、不污染真相）。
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
├── PRINCIPLES.md           # 组织级设计原则（P1~P31：架构哲学/技能体系/工程实践/协作流程/红线/跨平台/内容治理）
├── MECHANISM_PLAN.md       # 机制方案（运行 / 协作 / 派活机制的设计与规划）
├── opc_mcp.py              # 聊天派活入口（MCP 服务）：在任意可视化 Agent 里对话派活，自动登记
├── opc_ask.py              # 员工运行时内核：找人/判项目/员工工牌/回报与项目进展/后台 CLI 会话
├── opc_resolver.py / opc_model.py / opc_tickets.py / opc_dashboards.py  # 命名空间运行时 + 机制层生成器（公司目录零机制代码）
├── companies/C001/          # 示例公司稳定锚（junction→真实公司目录）：完整跑通的 AI 自动化公司
│   ├── company.md          #   公司档案（定位 / 编制 / 边界）
│   ├── AGENTS.md / CLAUDE.md # 公司级角色与红线（跨平台兜底）
│   ├── E0000-AI员工-总管/ 等 E0000~E0002/  #   员工级工作区（决策 #17：ID-说明后缀命名，显示名登记于 roster 岗位列，各含 mydesk/worklog/skills）
│   ├── T001/     #   团队级工作区（含 teamboard / 团队技能）
│   ├── P0004-…/             #   项目目录（实体即目录，归属用字段声明；决策 #17 ID-说明后缀）
│   ├── workbench/           #   工单看板系统（tasks/ 为唯一真相，看板 HTML 为投影）
│   ├── skills/              #   公司级技能实体（junction 接入平台披露）
│   ├── dashboard.html                      # 公司看板（数据由 OPC 根生成器产出）
│   └── page-templates/      #   dashboard / mydesk / teamboard 模板
├── company-template/        # 新公司脚手架：复制即可开一家新公司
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
| [`USER_GUIDE.html`](USER_GUIDE.html) | **用户手册**（浏览器打开）：怎么派活、怎么和员工对话、机制地图、命令速查、常见情况处置。 |
| [`SYSTEM_GUIDE.html`](SYSTEM_GUIDE.html) | 系统总览（浏览器打开）：对外讲解 OPC 的理念、架构与机制亮点。 |
| [`PRINCIPLES.md`](PRINCIPLES.md) | 组织级通用原则（P1~P31）。搭任何新东西前先通读。 |
| [`AGENT_ECOSYSTEM.md`](AGENT_ECOSYSTEM.md) | 多 Agent 平台接入规范：各平台技能目录、渐进式披露、junction 接法。 |
| [`MECHANISM_PLAN.md`](MECHANISM_PLAN.md) | 运行 / 协作 / 派活机制的设计方案与评审拍板记录。 |

---

## 系统初始化（新电脑三步，约 2 分钟）

> **这条流水线已高度自举**：第 2 步一条命令自动完成全部「事先准备」，不依赖你懂机制。任何 AI agent 开工前必须先跑 `--doctor`（自带自愈，见下），全绿才进业务。机制详情见 [`opc-namespace-design.md`](opc-namespace-design.md) §5 跨平台。

1. **装 Python ≥ 3.11**（唯一硬前提，resolver 依赖标准库 `tomllib`）：Windows 用 `python --version` 验证，macOS/Linux 用 `python3 --version`（下文按你的平台替换 `python3`/`python`）。
2. **一键自举**：在 OPC 根执行 `python opc_resolver.py --bootstrap`，它会自动完成——
   - 重建稳定锚 `companies/<cid>` 与各层技能披露链接（OS 级链接不入库，clone 后必缺）；
   - 安装 pre-commit 门禁钩子（提交前拦截失效引用）；
   - 重建看板数据与技能索引（产物不入库，clone 后必缺）；
   - **注册 OPC 服务自启**（决策 #18：常驻后台中枢——看板实时化/巡检/风险预警通知全由一个 headless 进程承载，`http://127.0.0.1:8765`）
     - 自启项写启动文件夹 `OPC-Service.vbs`（唯一的机器级副作用）：`--no-heartbeat` 跳过、删该文件即撤销。通知自带去重：只报新发现，已在待办里的不再弹。
3. **验证**：`python opc_resolver.py --doctor` 输出 `[ok] 初始化自检通过` 即可正常使用（doctor 自带自愈，会先打印 `[fix]` 行告诉你自动补了什么，再检查五项：Python 版本 / 稳定锚 / 钩子 / 命名空间 / 技能披露链接）。

```bash
# —— 新电脑全流程（三条）——
python3 opc_resolver.py --bootstrap     # 一键自举（含 OPC 服务自动注册+拉起；Windows 把 python3 换成 python）
python3 opc_resolver.py --doctor        # 终检，全绿才开工（含「OPC 服务在跑」探活）
run_boards.bat once                     # 可选：手动重建看板数据（bootstrap 已做过；macOS/Linux: ./run_boards.sh once）

# —— 各模块内置自测（不碰真实数据，排查问题时用）——
python3 opc_resolver.py --selftest && python3 opc_model.py --selftest
python3 opc_tickets.py --selftest && python3 opc_dashboards.py --selftest && python3 opc_patrol.py --selftest
python3 opc_sync.py --selftest && python3 integrations/feishu.py --selftest  # 在线协作内核 + 飞书 fake HTTP
python3 opc.py selftest                 # 或一条命令跑全部模块自测

# —— 统一入口（旧脚本照常可用；`python3 opc.py help` 看全部）——
python3 opc.py doctor | check | build | hooks | patrol | boards
python3 opc.py employee pack E0014      # 员工打包（先扫隐私，命中即拦，报告在 _AI工作区/员工包/）
python3 opc.py members                  # 成员与角色（私有 members.toml）
# 想在任意目录敲 `opc`：在 OPC 根 `pip install -e .`（只支持可编辑安装，不发布 PyPI）

# —— 看板不同步时（新电脑 / 目录搬家 / 多份 clone）——
python3 opc_resolver.py --doctor   # 服务探活含「根身份校验」：端口上是别的根的服务会点名 + 给处置命令；自启项指向旧目录则自动重写

# —— 公司目录改名/迁移后（引用自愈）——
python3 opc_resolver.py --ensure-links  # 零参数，按 company.md 的「公司 ID」扫描发现，幂等
```

**跨平台说明**
- 稳定锚：Windows 用 junction（`mklink /J`，普通用户可建）；macOS/Linux 用 symlink（`os.symlink`）。二者对浏览器/OS 透明，运行时层 HTML 双击即用。
- `.ps1` 脚本必须以 UTF-8 **带 BOM** 落盘（Windows PowerShell 5.1 对无 BOM 的 UTF-8 中文按 GBK 误读会语法错）。
- 巡检/通知/看板实时化的调度唯一来源在 `opc_service.py`（OPC 服务进程内线程，决策 #18）；开机自启走启动文件夹 `OPC-Service.vbs`，免管理员，删文件即卸载。
- ✅ Windows 已实跑全流程；macOS/Linux 分支逻辑正确，且已纳入 GitHub Actions 三平台矩阵持续验证（每次 push 自动跑 bootstrap 等价流程）。

---

## 怎么用

**0. 想派活（日常使用入口，小白从这开始）**：把 `companies/C001/E0000/`（每家公司各自的 E0000 总管目录）当工作区打开一个 agent 会话——总管的身份、职责、技能会自动加载，用自然语言说需求即可；系统的命名/看板/巡检/门禁维护由机制层与总管兜底，你不需要了解实现，也不需要手动维护任何文件。完整使用手册（怎么对话/机制地图/FAQ）：浏览器打开 [`USER_GUIDE.html`](USER_GUIDE.html)。

**1. 开一家新公司（一条命令）**
- `python3 opc.py init --name 公司名 --biz 一句话业务域`：复制母版、填编号、登记 opc.toml、建锚、生成 AGENTS、索引、看板、钩子、引用校验一次做完（`--dry-run` 先看）；聊天里对总管说「再建一家公司」即可。
- 员工人设写在各员工目录的 `persona.md`，AGENTS.md 是 `python3 opc.py build` 的生成物（不手改）。
- 纪律类技能（ticket-system 等 7 项）真相源在实例：改完实例侧跑 `python opc_resolver.py --sync-skills` 单向刷进模板（C 方案），`--diff-template` 复核归一。

**2. 接平台披露（以 WorkBuddy 为例）**
- 把技能实体放 `{层}/skills/<name>/SKILL.md`；
- 建 junction：`` New-Item -ItemType Junction -Path "{层}\.workbuddy\skills" -Target "{层}\skills" ``（macOS/Linux 用 `ln -sfn`，或直接 `python opc_resolver.py --ensure-links` 全层幂等重建，`--doctor` 会校验）；
- 技能触发词索引：`python opc_model.py --sync-index` 一键重生成各层 `skills/INDEX.md`（生成物，勿手改；`--list-skills` 实时查看）；
- **新开会话**后技能被平台渐进式披露（会话启动时扫描，当前会话不刷新）。

**3. OPC 服务（bootstrap 自动搞定，你不需要知道这个进程）**——`--bootstrap` 第 ⑤ 步会**自动注册开机自启并当场拉起**，新 clone 跑完第 2 步即全部生效（决策 #18）。它是 OPC 的常驻后台中枢，承载一切「必须有进程才能实现」的机制：

| 能力 | 说明 |
|---|---|
| 看板实时化 | 看板从 `http://127.0.0.1:8765/{公司ID}/dashboard.html` 打开，「同步」按钮=即时重算数据，自动刷新秒级生效 |
| 巡检实时化 | 数据变动即巡检 + 周期兜底（阻塞解锁/认领缺口/脱期事务/升级信箱/号池水位/**工单逾期与停滞预警**…），异常写入 `workbench/patrol-log.md` |
| 主动通知 | 新发现实时弹系统通知（Windows/macOS/Linux 各自原生弹窗；`opc.toml [patrol].notify` 可关），每天 `09:00` 汇总重提未处理项 |
| 只读 API + 唯一写边界 | GET `/api/{公司ID}/tickets、/dashboard、/patrol、/ping` 供 agent 与外部服务查询；唯一带副作用的动作是 POST `/api/{公司ID}/sync`（重算看板数据，同站校验）——文件仍是唯一真相 |

- 进程=宿主、公司=租户：扫描 `opc.toml` 全部公司逐家装配，新公司自动纳管；`opc.toml [service]` 可配端口/巡检周期/每日摘要时间/通知通道。
- 跨平台自启：Windows=启动文件夹 `OPC-Service.vbs`（headless 无窗口）；macOS=launchd LaunchAgent；Linux=crontab `@reboot` 标记块。删自启项即卸载；`python opc_service.py` 可前台手动跑（`--open` 顺带开浏览器）。

**3.1 在线协作 Level 3（飞书第一版）**
- 员工先加载公司级 `feishu-bitable` / `feishu-knowledge` Skill；执行通道优先采用已核验 CLI 或官方 HTTP API，MCP 仅作可选 fallback。
- 平台中立契约在 `opc_integrations.py`，reconcile/冲突/墓碑/事件账本在 `opc_sync.py`，飞书 HTTP 边界在 `integrations/feishu.py`；运行态写入公司根 `.opc-sync/`（已忽略，不入库）。
- 使用 `integrations/feishu.example.json` 复制出**仓库外的本机私有配置**后替换测试资源 ID，再运行 `python opc_sync.py --root <公司根> --config <私有配置.json> --reconcile`。示例文件不含凭据；真实 `FEISHU_APP_ID` / `FEISHU_APP_SECRET` 只放环境变量或系统凭据库。
- `python opc_sync.py --root <公司根> --status` 查看连接/绑定/shadow/冲突数量；`--project` 重建给看板和巡检读取的标准 projection。
- 第一版开放多维表格读取与字段白名单的单条有限更新、Wiki/DOCX 只读；批量、删除、表结构、权限和知识自动晋升默认关闭。

**4. 跑看板**
- 日常**无需手动**：OPC 服务已在 `http://127.0.0.1:8765/{公司ID}/dashboard.html` 托管看板并实时刷新。
- 离线应急可在公司根执行 `run_boards.bat`（Windows）/ `./run_boards.sh`（macOS/Linux/Git-Bash）：薄壳自动反查本公司 ID 并调 OPC 根 `opc_tickets.py` / `opc_dashboards.py` 一次性重算（已降级为手动应急工具，决策 #18）；`workbench/tasks/` 是唯一真相，看板是投影（数据文件不入库，删了重跑即重建）。

> 详细跨平台接入与子 Agent 派活机制见 [`AGENT_ECOSYSTEM.md`](AGENT_ECOSYSTEM.md)；原则与红线见 [`PRINCIPLES.md`](PRINCIPLES.md)。

---

## 仓库约定

- **双远程模型**：`origin`（github.com/liao7877/OPC）是**公开**远程，供他人 fork，只收「剥离私有路径后」的干净 `main`；另设私有远程（默认名 `backup`，建议 Private）承载**含私有的全量** `main` = 版本管理 + 异地备份。详见下方「对外发布」。
- `.gitignore` 已排除 `.workbuddy/`、`node_modules`、`*.log`、`.env`、`.pem` 等；发布时再按 `.opc-private-paths.txt` 二次剥离，双重保险。
- 默认分支 `main`；提交信息用中文，聚焦「做了什么」。

---

## 对外发布与私有备份
公开远程只接收经 opc_privacy.py 过滤的 main 全历史；pre-push 拒绝直推公开地址及其别名。私有备份目标必须实际确认并登记 opc.privateRemote；未配置远程时可使用仓库外的版本化文件备份。本地同盘副本不等于异地保护。

- scripts/opc-publish.sh / .ps1：默认离线构建并验证历史和命名空间，不上传。
- --preview-working：离线包含未提交修复，不能同时 --push。
- --push：要求工作树干净、main 已提交，验证通过后才上传公开目标。
- 依赖 Python 3.11+、git-filter-repo；入口通过 opc_runtime.py 选择受支持解释器。
- 私有目录按任意层级匹配，私有实体按 ID 匹配，附加路径在 .opc-private-paths.txt。唯一合成回归测试例外由共享策略明示。
- 完整执行标准：opc://company:C001/skill/privacy-publish。

## 运行状态判读

doctor 显示私有实体“未挂载”表示资料尚未恢复；显式声明只解释缺席，不能让已挂载实体的断链通过。/sync 的 ok 表示本地生成，partial=true 或 integration_ok=false 表示外部集成仍有问题。HTTP 仅开放看板页面、看板数据和只读 API；原始资料通过本地文件系统访问。

服务启动共用跨进程单实例锁，防止自启与即时启动竞争。手动、监听、周期重算共用生成锁，内容哈希检测删除与快速修改，发布前复查源快照。回归入口：python _AI工作区/回归测试/test_runtime.py；CI 覆盖 Windows/macOS/Linux × Python 3.11/3.13。

初始化验收：bootstrap 保留生成器、自启注册与服务启动的真实失败并返回非零；自启失败仍独立尝试即时启动。公开发布使用远端 main 的已观测版本作为 force-with-lease 条件，远端变动则拒绝覆盖。

### 隔离验证与编码边界

CI 环境的 doctor/bootstrap 跳过机器自启项修改与服务拉起；离线自举使用 --no-heartbeat，终检不会重新注册服务。模板 diff 忽略 .opc-*.lock 运行锁，保留依赖锁文件比较。管道输入用 BOM 识别 UTF-16，其余优先 UTF-8 再回退本机编码；跨平台自测固定覆盖 cp1252 与 GBK，不假定系统代码页支持中文。

所有核心 CLI 的 stdout/stderr 由 opc_runtime.configure_output 统一为 UTF-8，管道重定向不依赖 Windows 控制台代码页。
