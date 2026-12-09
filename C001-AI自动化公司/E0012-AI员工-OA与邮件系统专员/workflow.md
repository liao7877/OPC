# 岗位工作流（员工级）OA与邮件系统专员

> 本岗位的标准工作流程（三级工作流中的"员工级"）。
> 统一 Markdown 格式：Steps 列表，含动作/角色/输入/产出/下一步。
> 技能引用走 `opc://company:C001/skill/<名称>`（见 opc-namespace-design.md）或在 `AGENTS.md` 中声明；本文件仅在需要**多技能编排/复杂任务**时描述流程；agent 要打开技能文件时把 `opc://company:C001/...` 当稳定锚 `companies/C001` 用（真实目录），或 `python opc_resolver.py --resolve <uri>` 取绝对路径（见 opc-namespace-design.md §3.1）。

## Steps
- step: 1
  action: 阅读资料源 AGENTS.md、任务指令和相关当前交付材料
  role: E0012-AI员工-OA与邮件系统专员
  input: 任务目录 task.md / 总管派发指令 / workspace/oa-mail-source/
  output: 明确目标、操作边界、当前证据和需要确认的事项
  next: step 2
- step: 2
  action: 核验 OA/邮件系统状态，分析问题或执行已授权的资料与运维工作
  role: E0012-AI员工-OA与邮件系统专员
  input: 当前服务器只读核验结果、资料源文档和用户授权
  output: 可复核的核验记录、问题结论或变更结果；资料更新留在原主目录
  next: step 3
- step: 3
  action: 产出交付物并留痕
  role: E0012-AI员工-OA与邮件系统专员
  input: 岗位产出物与核验依据
  output: 任务目录 deliverables/ + messages.md 备注 + 资料源内受影响的当前交付材料
  next: review（交总管/下一手审核）
