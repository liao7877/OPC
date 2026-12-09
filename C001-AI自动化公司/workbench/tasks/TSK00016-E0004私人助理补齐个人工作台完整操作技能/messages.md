
## 2026-11-10 E0000

- 用户交办：检查 E0004 私人助理是否有全套操作个人工作台的能力，缺失则补齐，目标是"能和总管一样操作工作台"。
- 检查发现实质缺口：E0004 技能目录仅 `SKILL.md` 一个 1.8KB 薄壳文件（接办七步 + 私有档案指针），**无任何执行件**——缺 `scripts/wb.py`（唯一执行器）、`config.json`（页面节点 + 四表 ID）、`references/data-contract.md`、`references/local-notes.md`。触发词仅 8 个正式词，用户口语化指令（"记一下"、"做完了"、"这周要干啥"）不会触发加载。即"知道自己该管工作台，但没有工具、也不会被叫醒"。
- 处置一（执行通道）：从使用者级技能 `~/.workbuddy/skills/personal-workbench/` 部署执行件镜像到 `skills/personal-workbench/`（scripts/wb.py 779 行、references 两份、config.json）。沙箱禁止符号链接，改用实体复制，并在 `guides/employee-boundary.md` 写明权威方向为原档案 + 同步命令，防漂移。
- 处置二（主干重写）：SKILL.md 由薄壳扩为 72 行正文路由器，含开工三件事、执行器命令表、8 条铁律（含标准档授权范围、写后必回读、不碰进度/排序、不自审自批）、数据模型核心、按需加载表。
- 处置三（细节分层）：按 P31 拆 `guides/secretary-playbook.md`（操作判断表/卡片质量标准/拆解规则/优先级/收事巡检收工流程/输出规范）与 `guides/employee-boundary.md`（目录权属/执行件同步/私有件发布/能力核验/两套账边界）。镜像是 `scripts+references+config.json`，员工自有是 `SKILL.md+guides`，权属分离。
- 处置四（触发词）：由 8 个扩至 27 个，覆盖口语化记录、状态变化、拆解、查询四类表达；`python opc_model.py --sync-index` 已重建 INDEX.md。
- 处置五（员工 AGENTS.md）：职责 4 补齐执行器命令与"禁止绕过脚本调 API"；行为规范新增两条——个人工作台数据边界（两套账不混、私人信息不进公司知识库）、执行件同步纪律（权威方向为原档案，改 wb.py 须先上报）。
- 处置六（隐私）：`config.json` 含真实页面节点与四表 ID、`local-notes.md` 含使用者偏好与明文凭据隐患，两者原 skill 明确"不可随包分享"；已在仓库 `.opc-private-paths.txt` 登记剥离规则。
- 验证（只读端到端，未写线上任何数据）：在员工技能目录实测 `state` 返回真实数据（卡片 190、未完成 111、已逾期 8、空壳 3）、`alert --days 7` 列出逾期与临期明细、`find --title IT审计` 正确返回 2 条并提示重名需按 record_id 确认、`list --status 进行中` 返回 14 条含 record_id。
- 门禁：`opc_resolver.py --doctor` 全绿，含「SKILL.md 正文体量全部达标 ✓」（正文 72 行，未超 P31 上限 120 行）。
- 边界声明：`write_access` 仍为 `not_verified`——只读通道与执行器已实测可用，但未擅自向用户私人工作台写入测试数据。首次实际写入应由 E0004 按最小改动试写 + 回读确认，再批量操作。
- 状态进入 review，交用户验收；不自行标 done，worklog 保持进行中与在途工单口径一致。
