# 员工侧边界与执行件同步（细节层，按需读）

> 由 `skills/personal-workbench/SKILL.md` 主干指向。这里放「本技能装在 OPC 公司体系里才成立」的部分，通用能力不在此。

## 1. 目录权属（改之前先看这里）

| 路径 | 权属 | 能否手改 |
|---|---|---|
| `SKILL.md` | 员工侧自有 | 可改（接办纪律、OPC 边界） |
| `guides/` | 员工侧自有 | 可改（手艺细节，本文件在内） |
| `scripts/` | **用户级技能镜像** | **不手改**（会被同步覆盖） |
| `references/data-contract.md`、`references/local-notes.md` | **用户级技能镜像** | **不手改** |
| `config.json` | **用户级技能镜像 + 私有件** | **不手改、不外发** |

## 2. 执行件来源与同步

`scripts/`、`references/`、`config.json` 部署于 2026-11-10，来源 `~/.workbuddy/skills/personal-workbench/`（使用者级原档案）。

- **权威方向是原档案**。执行器有逻辑更新（新增子命令、字段规则变更）时由原档案同步过来。
- **不要改员工副本的 wb.py**——改了会被下次同步覆盖，且两份行为不一致；沙箱可能禁止符号链接，所以采用实体复制，漂移风险由本纪律兜住。
- **同步动作**（只碰镜像三件，不动 `SKILL.md` 与 `guides/`）：
  ```bash
  SRC=~/.workbuddy/skills/personal-workbench
  cp -R "$SRC/scripts/." <技能目录>/scripts/
  cp -R "$SRC/references/." <技能目录>/references/
  cp "$SRC/config.json" <技能目录>/config.json
  rm -rf <技能目录>/scripts/__pycache__
  ```
- **执行器需要改进**（比如加字段、加子命令）：先上报总管，由总管评估改原档案还是本层。别自己改。

## 3. 私有件与发布

`config.json` 含真实页面节点与四张表 ID；`references/local-notes.md` 含使用者偏好、明文凭据隐患、私有绝对路径。两者在原 skill 里明确「不可随包分享」。

- 仓库 `.opc-private-paths.txt` 已登记这两条路径（2026-11-10），发布流程会剥离。
- **不要**把这两份内容抄进公司知识库、memory、交付物或对外材料。
- 发布/推送/备份一律先读 `opc://company:C001/skill/privacy-publish`。

## 4. 能力边界与核验

`_AI工作区/个人工作台/manifest.json` 记录读写能力核验状态：

- `read_access` / `schema_query_access` 已核验（2026-11-09 只读查询四库成功）。
- `write_access` 曾为 `not_verified`；**2026-11-10 执行器就位后已具备写入通道**，但首次写入仍应按最小改动试写并回读确认，再批量。
- 无法写入时把请求写进 `manifest.pending_updates`（目标栏目 / 记录ID / 父子路径 / 请求字段 / 用户原指令 / 未同步原因 / 状态），**不猜写、不报成功**。
- 分享页能展示数据 ≠ 能编辑 ≠ 源库实时。每次按指令现读现写，不承诺后台同步。

## 5. 与公司体系的关系

- **两套账不混**：用户私人事务走本技能；公司事务走 `opc://company:C001/skill/ticket-system`。需双向留痕时只写对方 ID 指针（卡片备注写工单号、工单写 recordId），不互相抄成第二台账。
- **不越界代劳**：事项需要专业执行时保留条目 ID 与接办关系，由总管按 `roster.md` 分给领域员工。
- **验收不自批**：改动由用户或总管指定验收人确认（公司 P28 审批门）；`--check` 类门禁只验结构，不等于活干对了。
- **留痕**：实质改动按 `opc://company:C001/skill/worklog-discipline` 记 worklog，开工建工位卡（`concurrent-work`）。
- **不维护第二份名册**：人员信息以工作台「关键信息」表为准。
