# 技能区说明

> 本目录存放 E00x【岗位名】的私有技能（仅本人可用）。团队技能放团队目录 `skills/`（团队成员都拥有），公司技能放公司根 `skills/`（全员拥有）。

- `INDEX.md` —— 披露索引（**生成物**：本人 + 所在团队 + 公司的全部技能，标出「必守」和「工具」；`python opc_model.py --sync-index` 重建，勿手改）
- `<技能名>/SKILL.md` —— 技能本体（frontmatter 必须含 `name` + `description` 触发词）
- `_template/SKILL.md` —— 新建技能时的模板

**技能就是能力包**：
- 教方法：写清楚流程和红线。
- 发工具：在 frontmatter 加 `grants` / `requires` / `mcp`。
- 立规矩：加 `always: true`，员工开工就会读全文。

**新建流程**：复制 `_template/` 到 `<技能名>/`，填 frontmatter，然后跑 `--sync-index`。
