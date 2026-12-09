# OPC 组织级规范（AGENTS）

> **本文件是所有公司、团队、员工的最上级规范**，会话钩子每次开会话都会注入——只放**每个 agent 都必须遵守**的规则。
> 机制 / 基础设施 / 跨公司治理 / 发布 工作，另读 [`MAINTAINER.md`](MAINTAINER.md)（`opc://org/maintainer`）。

## 开工
- 会话钩子已自动跑开工门禁并注入上级规范链；注入首行显示「全绿」即可开工。显示未过 → 按提示修复；无钩子的平台手动跑 `python opc_resolver.py --doctor`（macOS/Linux 用 `python3`）。

## 所有 agent 的铁律
- **命名空间**：跨文件引用统一 `opc://company:<cid>/...`（文档层）或 `companies/<cid>/` 稳定锚（运行时层）；禁止裸写 `../` 或绝对路径（PRINCIPLES P26）。拿到 `opc://` 要打开文件：当 `companies/<cid>/...` 用，或 `python opc_resolver.py --resolve <uri>`。
- **提交门禁**：pre-commit 自动跑 `opc --check` 拦截失效引用；被拦就修引用，不要绕过。
- **内容治理（P31，廖哥明令）**：新建或改动规范、原则、技能类文件，按三问法归位（普遍→根层 / 公司政策→公司层正文+他层引用 / 单角色→员工技能），表达「精准高效、本质而非肤浅」——每句话要么改变行为要么帮助定位；**例外**：记忆/日志/worklog/messages 等事实记录类内容以保证细节不丢为先，不受精简约束。
- **规范链**：本层 AGENTS 只声明**直属**上级 `opc://`，不复述上层规则（钩子已注入）；带日期的变更说明不写进 AGENTS。
- **推送红线 ⛔**：禁止 `git push origin`（`origin` 是公开远程，工作仓库含私有内容；pre-push 守卫会拦）。任何推送 / 发布 / 备份动作先读 `opc://company:C001/skill/privacy-publish`。
