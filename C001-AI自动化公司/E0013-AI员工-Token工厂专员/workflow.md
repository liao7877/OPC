# 岗位工作流（员工级）Token工厂专员

> 本岗位的标准工作流程（三级工作流中的"员工级"）。
> 统一 Markdown 格式：Steps 列表，含动作/角色/输入/产出/下一步。
> 技能引用走 `opc://company:C001/skill/<名称>`（见 opc-namespace-design.md）或在 `AGENTS.md` 中声明；本文件仅在需要**多技能编排/复杂任务**时描述流程；agent 要打开技能文件时把 `opc://company:C001/...` 当稳定锚 `companies/C001` 用（真实目录），或 `python opc_resolver.py --resolve <uri>` 取绝对路径（见 opc-namespace-design.md §3.1）。

## Steps
- step: 1
  action: 阅读 Token 工厂运维说明、任务指令和相关的当前资料
  role: E0013-AI员工-Token工厂专员
  input: 任务目录 task.md / 总管派发指令 / workspace/token-factory-source/
  output: 明确任务范围、目标系统、证据要求和操作授权边界
  next: step 2
- step: 2
  action: 进行只读核验、问题分析或已获明确授权的 Token 工厂维护与运维变更
  role: E0013-AI员工-Token工厂专员
  input: 当前运行证据、资料源文档、明确授权及备份/回退方案
  output: 可复核的核验结论、变更记录或交付材料；原始资料继续留在主目录
  next: step 3
- step: 3
  action: 产出交付物并留痕
  role: E0013-AI员工-Token工厂专员
  input: 岗位产物与验证证据
  output: 任务目录 deliverables/ + messages.md 备注 + 主资料源内受影响的当前文档
  next: review（交总管/下一手审核）
