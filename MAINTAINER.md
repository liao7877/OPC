# OPC 机制维护者手册（MAINTAINER）

> **谁读**：在 OPC 根做机制 / 基础设施 / 跨公司治理的 agent（总管 E0000、机制维护者）。引用：`opc://org/maintainer`。
> **谁不必读**：只在自己领地干业务活的员工——他们遵守 [`AGENTS.md`](AGENTS.md) 即可（会话钩子每次都给员工注入根 AGENTS，本文件不注入，省上下文）。
> 本文件内容 2026-12-09 自根 AGENTS.md 拆出，条款原样保留，未删减。

## 启动门禁（init）
- OPC 要求 Python 3.11 或更高版本；在 OPC 根可先跑 `python3 opc_runtime.py` 查看实际解释器。随后运行 `python opc_resolver.py --doctor`（Windows 用 `python`，macOS/Linux 用 `python3`）：**全绿（输出「初始化自检通过」）才允许开工**。入口脚本从旧版 Python 启动时会自动寻找受支持版本。doctor **自带自愈**：缺锚/缺技能披露链接/缺钩子/缺看板数据会在检查前自动补齐（打印 `[fix]` 行）——新 clone 后跑一次 doctor 即完成自举。
- 仍不绿时跑 `python opc_resolver.py --bootstrap`（一键自举：链接+钩子+看板数据+技能索引+**OPC 服务自启项**），再跑 doctor 终检；人工补齐仅用于 bootstrap 也修不了的场景（如权限）。
- 这相当于函数 `init()`：命名空间符号化 + 稳定锚物理入口 + 提交门禁是系统正常跑的硬前置，未达标不许进入业务。
- 改名公司目录后，重跑 `python opc_resolver.py --ensure-links`（或 scripts/link-company.{ps1,sh}）即可自动重指向，无需改任何其他文件。
- 门禁性能预算：会话钩子每次开会话都跑，须保持亚秒级。新增全文扫描必须并上 `opc_resolver.NON_DOC_DIRS`（不扫 `.opc-data` 等可重建产物）；看板 release 由 `opc.toml [projection]` 保留策略自动清理，手动清理 `python opc_projection.py --prune`。

## 机制铁律
- **机制改动波及面**：C001 实例 + 其总管(E0000) + company-template 新建模板 + 根文档，四处须同步。
- **共享读取器**：实体卡 frontmatter 读取统一走 OPC 根 `opc_model.py::parse_frontmatter`（PRINCIPLES P25）。
- **跨平台三系统（P30，廖哥明令）**：一切修改与机制设计必须 Windows/macOS/Linux 三系统可运行；平台差异收口在机制层 `sys.platform` 分支，新增行为必须进 selftest 过 CI 三平台矩阵。
- **对外讲解同步（P32，廖哥明令）**：机制更新/改动/新增与好设计，同一提交内同步 SYSTEM_GUIDE.html 机制亮点章节——外人看得懂亮点，好想法留档不遗忘。
- **规范链**：根 AGENTS 是所有公司的上级规范；公司/团队/员工 AGENTS 只声明**直属**上级 `opc://`，不重复直挂更上层。唯一真相是 roster「团队」列；常驻 OPC 服务监听组织数据变动后被动重建链，`--ensure-links` 是手动/初始化兜底；会话钩子自动注入当前层以上的链，当前层由平台原生加载。
- **代码路径依赖（廖哥明令 2026-08-31）**：脚本/代码禁止硬编码组织路径，统一运行时走 resolver（`--resolve` 或 import `opc_resolver`），改名即免疫；文档引用遵守 P26 散文口径。
- **能力包 = 技能**：技能 frontmatter 的 `always`/`grants`/`requires`/`mcp` 让「教方法、发工具、立规矩」走同一个插件机制；归属按放置层（本人 / roster 团队 / 公司，近层同名覆盖远层），读取单点 `opc_model.employee_skills`，运行时、索引、doctor 共用。
- **AGENTS 只写现行规则**：带日期的变更说明写进 `company-template/CHANGELOG.md`（模板）或 worklog / practice-log（实例），不追加进 AGENTS——AGENTS 每次开会话都被注入，变更记录在里面只烧上下文。下层 AGENTS 不复述上层规则（规范链已注入）。

## 对外发布与隐私剥离（单仓双远程）
- **红线 ⛔ 禁止 `git push origin`**：`origin`（github.com/liao7877/OPC）是**公开**远程，而工作仓库 `main` **含私有内容**。pre-push 守卫已启用（`opc.publicRemote=origin`），直推会被拦下。
- **发布到公开仓库只走** `scripts/opc-publish.sh`（Windows PowerShell 用 `scripts/opc-publish.ps1`）：默认在临时克隆过滤并校验全部历史；显式 --push 才发布已提交的干净 `main` 到 `origin`。
- **备份边界**：已确认私有的远程须登记 opc.privateRemote 才可推全量；本仓 `main` 的 `post-commit` 会自动先推私有全量、再走脱敏公开发布；任一环节失败都明确报错。未配置私有远程时自动同步跳过，使用仓库外的本地版本化备份并校验恢复，不得声称已有异地备份。
- **清单维护**：私有路径点名写进仓库根 `.opc-private-paths.txt`（每行一相对路径，`*` 通配、`**` 跨目录，`#` 注释）。判据：**拿不准就加**——多剥无害，漏剥是事故。
- 唯一权威流程见 `opc://company:C001/skill/privacy-publish`（对外发布与隐私剥离）。机制改动波及面四处须同步：C001 实例 + E0000 总管 + company-template + 根文档。

## 关键文件
| 文件 | 作用 |
|---|---|
| [`README.md`](README.md) | 系统初始化 / 使用说明（开工前先读「系统初始化」） |
| [`opc-namespace-design.md`](opc-namespace-design.md) | 命名空间机制设计规范（动机 / URI / resolver / 跨平台 / 落地） |
| [`PRINCIPLES.md`](PRINCIPLES.md) | 组织级设计原则 P1~P31 |
| [`AGENT_ECOSYSTEM.md`](AGENT_ECOSYSTEM.md) | 多 Agent 平台接入规范 |
| [`CONDUCT.md`](CONDUCT.md) / [`FILES.md`](FILES.md) | 员工职业守则（带方案、自主分级、主动发现）/ 文件与资料规范（放哪、什么格式、怎么写、版本）；核心条款在根 AGENTS「员工职业素养」，运行时契约同步引用 |
| `opc_resolver.py` / `opc_model.py` / `opc.toml` | 命名空间运行时（DI 容器 / 共享读取器 / 配置） |
| `opc_tickets.py` / `opc_dashboards.py` | 看板机制层生成器（公司目录零机制代码，run_boards 薄壳调用） |
| `opc_ask.py` | **员工运行时内核**（2026-12-09）：按 roster + 员工 `employee.toml` 找人、判项目，在员工工位用其平台/工具/授权目录拉起，员工工牌（子代理模式）或后台 CLI 会话、「员工×项目」进展/会话续接，回报块 + 系统通知；平台命令行形状只在 `opc.toml [agent_runtime.platforms]`（P27）；机器态在员工 `.opc-runtime/`（gitignore） |
| `opc_mcp.py` | **聊天派活入口**（MCP stdio 服务，纯标准库）：`opc_team/assign/report/runs/skills` 五个工具，宿主说明按工位切换（总管 / 员工单聊 / 团队接待）；`install_mcp_servers` 给每个工位（根、公司、员工、团队目录）生成本机配置：`.mcp.json`、`.cursor/mcp.json`、非根工位的 `.claude/settings.json`（门禁钩子 + 能力包放行/禁止工具），已托管条目记在 `.opc-runtime/managed.json` 以便撤销、保留用户自加条目；含本机路径故 gitignore，会话门禁与 doctor 自愈 |
| 技能生命周期 | `opc_model`：`resolve_employee_skills`（纪律从上、手艺从近、禁止优先、冲突显式）、`skill_impact / set_skill_meta / bump_skill_version / create_skill / retire_skill / skill_lifecycle_audit`；规则正文在 `CONDUCT.md` §6、`FILES.md` §5；doctor 报冲突、巡检 #20 报到期与冲突 |
| `opc.py` | **统一命令入口**：`opc <命令>` 转发到各脚本、参数原样透传，缺 `--company` 时按当前目录推断；`opc selftest` 跑全部模块自测；`pyproject.toml` 只支持本仓 `pip install -e .`（各脚本按自身位置找 opc.toml，普通安装找不到根；不发布 PyPI） |
| `opc_session.py` | **开工/收工仪式**：SessionStart 门禁里静默建工位卡、扫分身与遗留卡、代认领漏接工单（认领≠开工）、数知识库待整理、服务没跑时后台刷看板，输出 ≤15 行简报；员工工位的 SessionEnd 钩子翻卡（inbox 未合并标 pending）。每步独立容错，失败只记一行 |
| `opc_build.py` | **AGENTS 生成**：`persona.md` + 花名册身份 + 各层生效能力包 `rules.md`（公司→团队→本人，policy 优先）→ AGENTS.md，尾部内容指纹（去掉规范链节与空行计算）；规范链节由 `--ensure-links` 维护、生成时保留。doctor `_repair` 自动重建过期的、手改的只报。插件：`plugin.toml` 的 `[hooks] session_start`（进简报）、`[checks] patrol`（巡检 #21）、`[config]`（opc.toml `[plugins.<名>]` 覆盖）；`[plugins] disable` 在 opc.toml / employee.toml。`--migrate` 从旧 AGENTS 抽 persona |
| `opc_employee.py` | **员工包**：Profile（persona/workflow/skills/portable 知识/lessons/[runtime]）进包、Instance 永不进包；`opc_privacy` 路径规则排除 + 内容扫描（密钥硬拦；邮箱/手机/本机路径/IP/`members.toml` 称呼与隐私词拦截，`--redact` 包内替换；网址/实体编号提示）。本公司与本人编号模板化为 `{cid}`/`{eid}`；读包校验格式、路径（防 zip slip）、哈希、密钥。升级按 `employee.toml [profile.files]` 指纹判断本地改动，不覆盖 |
| `opc_init.py` | **建公司 + 成员**：`init` 复制母版（跳过生成物 AGENTS 与母版链接）→ 填 `C00x`/`<本司ID>` → opc.toml 登记 → 链接 → build → 规范链 → build → 索引 → 看板 → 钩子 → `--check`；复制/登记失败回滚。`members.toml` 私有（`.opc-private-paths.txt`），`approvers()` / `notify_targets()` 供验收与通知取人 |
| 沙箱测试 | 在仓库副本里跑 doctor/bootstrap 前先 `export CI=1`：否则 doctor 会把整机自启项（LaunchAgent / 启动文件夹 / crontab）重指向副本。doctor 只在原目标已不存在时自愈重指，原目标仍是一份有效 OPC 时只提示 |
| `opc_projection.py` | 看板投影 release（不可变批次 + 原子 current 指针 + 保留策略） |
| `opc_service.py` | **OPC 服务**（决策 #18：组织级常驻后台中枢，升级自 opc_board_server.py）：进程=宿主、公司=租户（扫描 opc.toml 全公司自动装载）；承载看板实时化（`同步`按钮直算 + 秒级监听）、巡检（含工单逾期/停滞预警）、实时通知与每日摘要、只读 API（`/api/{CID}/tickets|dashboard|patrol`，唯一写边界=POST `/sync` 同站校验）；`--register` 挂开机自启；看板从 `http://127.0.0.1:8765/{CID}/dashboard.html` 打开 |

## 运行边界与验收
- 缺席私有实体须在 opc.toml 的 private_entities 显式声明和说明；保留历史，显示未挂载，不生成虚假交付物，不放过普通断链。
- 手动、监听、周期重算共用公司生成锁；哈希快照捕获删除及快速修改。源数据在生成中变化时保留待重试状态，不发布不一致批次。
- 同步接口分别报告本地生成与外部集成：partial / integration_ok 不可被解释为全量成功。
- HTTP 只服务看板白名单与只读 API，校验 loopback Host；原始文件从本地路径访问。macOS 用 launchd、Windows 用启动文件夹、Linux 用有超时的 crontab。
- 初始化验收：bootstrap 保留生成器、自启注册与服务启动的真实失败并返回非零；自启失败仍独立尝试即时启动。公开发布使用远端 main 的已观测版本作为 force-with-lease 条件，远端变动则拒绝覆盖。
- CI 环境的 doctor/bootstrap 不改机器自启项、不拉起服务；离线 bootstrap 使用 --no-heartbeat，终检同样保持此边界。模板比较排除 .opc-*.lock 运行锁，依赖锁文件仍参与比较。
- 核心 CLI 输出编码统一交给 opc_runtime.configure_output；跨平台回归须覆盖 ANSI 管道下的真实子进程。
- 私有实体未挂载不代表资料恢复，外部集成失败不得报全量成功；初始化任一步失败须返回失败；发布遵循 privacy-publish 的远端版本租约，禁止覆盖未检查的新提交；CI/离线初始化不把运行锁误报为模板漂移。（2026-12-09 自各公司/总管 AGENTS 末尾回收至此，原四处复述删除）
