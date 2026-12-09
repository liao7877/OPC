#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""opc_mcp — OPC 的 MCP 服务（2026-12-09）：让用户在任何可视化 Agent 里像聊天一样派活。

用户不碰命令行：在 WorkBuddy / Claude / Cursor / Codex / ZCode 等支持 MCP 的界面里，
对总管说「让 OA 专员看下邮件域名切换的进展」，宿主 Agent 自己调用这里的工具——界面上
是一张张工具卡，不是 shell 命令。

工具：
  opc_team    公司里有谁、各管哪些项目（宿主据此理解「找谁」）
  opc_assign  派活：自动找人、判项目，返回「员工工牌」由宿主用自己的子代理执行（默认）；
              mode=background 则由 OPC 在后台拉起员工自己的 CLI 会话
  opc_report  员工干完后交回报：落运行记录、记项目进展（下次同项目自动接上）
  opc_runs    看进展：最近的派活与结论 / 某一单详情

实现：纯标准库，MCP stdio（每行一条 JSON-RPC 2.0 消息）；日志只写 stderr。
登记：bootstrap/doctor 自动写 OPC 根与各公司目录的 .mcp.json、.cursor/mcp.json；其他平台见 AGENT_ECOSYSTEM「MCP 接入」。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import traceback

import opc_runtime

opc_runtime.ensure_supported()
import opc_ask  # noqa: E402

SERVER_INFO = {"name": "opc", "title": "OPC 数字员工", "version": "0.1.0"}
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

INSTRUCTIONS = """OPC 是用户的数字员工公司。用户在对话里交代工作（找某员工做某事、问某项目进展、跟进某工单）时：
1. 调 opc_assign，把用户原话放进 task（用户点名了员工/项目就填 employee/project）。
2. 返回「需要用户选」时，用一句话把候选摆给用户选，不要猜。
3. 返回员工工牌时，用你平台的子代理/子任务能力启动员工，把工牌整段作为它的指令，不要自己代做；
   平台没有子代理就在当前会话按工牌切换为该员工身份完成，再切回。
4. 员工结束后把它的最终输出原样交给 opc_report，再用一两句人话告诉用户结论；有待答问题就原样问用户，
   回报里有负责人拆出的子任务就逐个 opc_assign 给组员；
   员工顺带发现的问题里「需拍板」的要转告用户；
   用户答复后再 opc_assign 同一员工（同项目会自动带上上次进展）。
5. 用户要给员工/团队/公司加、改、弃用、删除技能/工具/流程时用 opc_skills：先 impact 看影响，
   删除（retire）和跨层修改要把影响讲给用户、得到同意后才带 confirm=true。
用户永远不需要输入任何命令。"""

def instructions() -> str:
    """按会话所在工位给宿主不同的接待方式：总管 / 员工单聊 / 团队接待。"""
    eid, tid = os.environ.get("OPC_EMPLOYEE", ""), os.environ.get("OPC_TEAM", "")
    if eid and not eid.endswith("0000"):
        return (f"这是员工 {eid} 的工位会话：你就是 {eid}（人设见本目录 AGENTS.md）。用户直接交代的活你自己干，"
                "不要用 opc_assign 派给自己；明显属于别的同事的活，才用 opc_assign 转出去。\n"
                "收工时项目有进展：调 opc_report（不带 run_id），output 写一个 OPC-REPORT 回报块（status/project/summary/"
                "deliverables/questions/findings），进展记进与派活共用的一本账，下次派活或单聊都能接上。\n"
                "用户让你加、改、弃用、删技能/工具/流程时用 opc_skills（不填 layer = 你自己的）；动别人或上层的先问用户。"
                "用户永远不需要输入任何命令。")
    if tid:
        try:
            t = opc_ask.list_teams(_cid({})).get(tid) or {}
        except Exception:
            t = {}
        return (f"这是团队 {tid}（{t.get('name', '')}）的接待会话，负责人 {t.get('lead') or '未设'}。"
                f"用户交代的活默认派给本团队：调 opc_assign（team 已默认 {tid}）——能明确给一个组员就给他，"
                "需要多人协作就交负责人拆分；返回工牌后用子代理执行，交 opc_report。负责人回报里有子任务就逐个派给组员，"
                "全部回来后汇总给用户。\n" + INSTRUCTIONS)
    return INSTRUCTIONS


TOOLS = [
    {
        "name": "opc_team",
        "title": "查看员工",
        "description": "列出公司在职员工：岗位、职责、各自负责的项目。用于理解「这事该找谁」，或回答用户「谁管什么」。",
        "inputSchema": {"type": "object", "properties": {
            "company": {"type": "string", "description": "公司 ID，默认当前会话所在公司"}}},
    },
    {
        "name": "opc_assign",
        "title": "派活给员工",
        "description": ("把用户交代的工作派给对的员工。自动按职责和项目别名找人、判项目；返回员工工牌（交给你的子代理执行）"
                        "或需要用户选择的候选。用户原话直接放进 task。"),
        "inputSchema": {"type": "object", "required": ["task"], "properties": {
            "task": {"type": "string", "description": "用户交代的工作，尽量用原话"},
            "employee": {"type": "string", "description": "用户点名的员工 ID 或岗位名（可空）"},
            "team": {"type": "string", "description": "派给团队：团队 ID 或团队名（可空；在团队目录开的会话默认本团队）"},
            "project": {"type": "string", "description": "用户点名的项目（可空，员工会自己判断）"},
            "ticket": {"type": "string", "description": "关联工单号 TSKxxxxx（可空）"},
            "mode": {"type": "string", "enum": ["subagent", "background"],
                     "description": "subagent（默认）= 你用自己的子代理执行工牌；background = OPC 后台拉起员工自己的 CLI 会话"},
            "company": {"type": "string", "description": "公司 ID，默认当前会话所在公司"}}},
    },
    {
        "name": "opc_report",
        "title": "员工交回报",
        "description": ("员工干完后交回报：记录结论、交付物、待答问题、顺带发现，并记住项目进展（派活与单聊共用一本账）。"
                        "派活：带 run_id 原样交子代理的最终输出；单聊：员工收工时不带 run_id 记一笔。"),
        "inputSchema": {"type": "object", "required": ["output"], "properties": {
            "run_id": {"type": "string", "description": "opc_assign 返回的 run_id；用户直接找员工单聊时不填"},
            "output": {"type": "string", "description": "员工最终输出全文（含 OPC-REPORT 回报块）；单聊收工时写一个回报块即可"},
            "employee": {"type": "string", "description": "单聊时的员工 ID（在员工工位开的会话自动带上）"},
            "project": {"type": "string", "description": "单聊时的项目 id（回报块里写了就不用填）"},
            "company": {"type": "string", "description": "公司 ID，默认当前会话所在公司"}}},
    },
    {
        "name": "opc_runs",
        "title": "查看进展",
        "description": "查看最近派出的工作及结论；给 run_id 看单条详情（交付物、待答问题）。用于回答用户「XX 做得怎么样了」。",
        "inputSchema": {"type": "object", "properties": {
            "run_id": {"type": "string", "description": "可空；给出则看详情"},
            "employee": {"type": "string", "description": "可空；只看某员工"},
            "company": {"type": "string", "description": "公司 ID，默认当前会话所在公司"}}},
    },
    {
        "name": "opc_skills",
        "title": "管理技能与工具",
        "description": ("员工技能/工具/流程（能力包）的全生命周期：list 看清单与到期提醒；create 在某层新建（草稿，写好正文后 set_status active）；impact 改或删之前看影响（谁在用、谁引用、给了哪些工具）；"
                        "set_status 改状态（draft/active/deprecated/archived，弃用写 replaced_by 与 sunset）；bump 升版本；"
                        "retire 退役删除（仅 archived 且无引用，可恢复）。改动自动记技能 CHANGELOG 并刷新索引。"
                        "retire、以及员工改别人或上层的技能，要先把 impact 结果告诉用户、得到同意后带 confirm=true 再调。"),
        "inputSchema": {"type": "object", "required": ["action"], "properties": {
            "action": {"type": "string", "enum": ["list", "create", "impact", "set_status", "bump", "retire"]},
            "name": {"type": "string", "description": "技能名（list 不需要）"},
            "layer": {"type": "string", "description": "同名技能有多份时指定哪层：公司 / 团队 ID / 员工 ID"},
            "status": {"type": "string", "enum": ["draft", "active", "deprecated", "archived"]},
            "replaced_by": {"type": "string", "description": "弃用时：换用哪个技能"},
            "sunset": {"type": "string", "description": "弃用时：哪天转 archived（YYYY-MM-DD）"},
            "review_by": {"type": "string", "description": "下次复审日期（YYYY-MM-DD）"},
            "part": {"type": "string", "enum": ["major", "minor", "patch"], "description": "bump 升哪一位，默认 patch"},
            "summary": {"type": "string", "description": "create：一句话说明做什么"},
            "triggers": {"type": "array", "items": {"type": "string"}, "description": "create：触发词"},
            "kind": {"type": "string", "enum": ["policy", "method"], "description": "create：policy 纪律（上层说了算）/ method 手艺（就近覆盖）"},
            "always": {"type": "boolean", "description": "create：开工必读（流程/方法论类）"},
            "grants": {"type": "array", "items": {"type": "string"}, "description": "create：放行的工具，如 Bash(dws:*)、mcp__pm"},
            "denies": {"type": "array", "items": {"type": "string"}, "description": "create：禁止的工具（压过任何放行）"},
            "requires": {"type": "array", "items": {"type": "string"}, "description": "create：依赖的本机命令"},
            "note": {"type": "string", "description": "为什么改（记进 CHANGELOG）"},
            "confirm": {"type": "boolean", "description": "用户已同意（retire 与越领地修改必填）"},
            "company": {"type": "string", "description": "公司 ID，默认当前会话所在公司"}}},
    },
]


# ---------------------------------------------------------------------------
# 工具实现（返回给宿主的文本：写给 Agent 看，指令明确、人话结论在前）
# ---------------------------------------------------------------------------

def _cid(args: dict) -> str:
    """公司：显式参数 > 登记时写入的 OPC_COMPANY（在公司目录开的会话）> manifest 第一家。"""
    cid = args.get("company") or os.environ.get("OPC_COMPANY")
    if cid:
        return cid
    ids = opc_ask.opc_resolver.all_company_ids()
    if not ids:
        raise ValueError("opc.toml 里没有公司")
    return ids[0]


def tool_team(args: dict) -> str:
    cid = _cid(args)
    lines = [f"公司 {cid} 在职员工："]
    for e in opc_ask.list_employees(cid):
        if e["status"] not in ("在职", ""):
            continue
        projs = "、".join(f"{p['name']}({p['id']})" for p in e["profile"]["projects"]) or "—"
        lines.append(f"- {e['eid']} {e['role']}：{(e['note'] or '').strip()[:80]}｜项目：{projs}")
    return "\n".join(lines)


def tool_assign(args: dict) -> str:
    cid = _cid(args)
    team = args.get("team") or (None if args.get("employee") else os.environ.get("OPC_TEAM"))
    plan = opc_ask.plan_run(cid, args.get("task") or "", args.get("employee") or None,
                            args.get("project") or None, args.get("ticket") or None, team=team or None)
    if plan["status"] != "ready":
        cands = "；".join(f"{c['eid']} {c['role']}" for c in plan["candidates"]) or "（无匹配，请用户点名）"
        return (f"需要用户选：{plan['reason']}。候选：{cands}。\n"
                "请用一句话问用户交给谁（可列候选），得到答复后带 employee 再调 opc_assign。不要猜。")
    proj = plan["project"]
    head = (f"已安排：{plan['eid']} {plan['role']}（依据：{plan['why']}）；"
            f"项目：{(proj['name'] + '（' + proj['id'] + '）') if proj else '由员工自己判断'}")
    if args.get("mode") == "background":
        run_id = opc_ask.detach(plan)
        return (f"{head}；已在后台运行（run_id={run_id}，员工自己的 CLI 会话，同项目续接上次对话）。\n"
                "告诉用户已交给该员工、完成后会通知；之后用 opc_runs 查看结论。")
    run_id, brief = opc_ask.assign_subagent(plan)
    return (f"{head}；run_id={run_id}\n"
            "下一步（由你完成，用户无需任何操作）：\n"
            "1. 用你平台的子代理/子任务能力启动该员工，把下方「员工工牌」整段作为它的指令，不要删改、不要自己代做；"
            "没有子代理能力就在当前会话按工牌切换为该员工身份完成，再切回总管。\n"
            f"2. 员工结束后，把它的最终输出原样交给 opc_report（run_id={run_id}）。\n"
            "3. 用一两句人话告诉用户结论；有待答问题就原样问用户。\n"
            "----- 员工工牌 -----\n" + brief)


def tool_report(args: dict) -> str:
    cid = _cid(args)
    rec = opc_ask.submit_report(cid, args.get("run_id") or None, args.get("output") or "",
                                employee=args.get("employee") or os.environ.get("OPC_EMPLOYEE"),
                                project=args.get("project") or None)
    rep = rec.get("report") or {}
    lines = [f"已记录：{rec['eid']} {rec.get('role') or ''}｜状态：{rec['status']}｜项目：{rec.get('project') or '未定'}",
             f"结论：{rec.get('summary') or '（员工未给结论）'}"]
    lines += [f"交付物：{d}" for d in rep.get("deliverables") or []]
    qs = rep.get("questions") or []
    lines += [f"待用户回答：{q}" for q in qs]
    fs = [f for f in rep.get("findings") or [] if f not in ("无", "none")]
    lines += [f"员工顺带发现：{f}" for f in fs]
    asg = [a for a in rep.get("assignments") or [] if a not in ("无", "none")]
    if asg:
        lines.append("负责人拆出的子任务（请逐个调 opc_assign(employee=员工ID, task=子任务) 派出，照常执行与回报，全部回来后汇总给用户）：")
        lines += [f"  - {a}" for a in asg]
    if rec["status"] == "unreported":
        lines.append("（员工没有按格式回报，已整段留档；请据原文向用户转述）")
    if rec.get("worklog"):
        lines.append(f"（已自动记 worklog {rec['worklog']}，员工不用再手写）")
    elif rec.get("worklog_error"):
        lines.append(f"（自动记 worklog 失败：{rec['worklog_error']}——请员工按 worklog-discipline 手动补一条）")
    tail = "请用人话把结论告诉用户"
    if qs:
        tail += "，并原样问出待答问题（带上员工给的推荐）；用户答复后带同一员工再调 opc_assign"
    if fs:
        tail += "；顺带发现里「需拍板」的必须转告用户，「已处理」的一句带过，「建议」的挑重要的说"
    lines.append(tail + "。")
    return "\n".join(lines)


def tool_runs(args: dict) -> str:
    cid = _cid(args)
    if args.get("run_id"):
        hit = opc_ask.find_run(cid, args["run_id"])
        return opc_ask.format_record(hit[0], full=True) if hit else f"没有运行记录 {args['run_id']}"
    runs = opc_ask.all_runs(cid)
    who = args.get("employee") or os.environ.get("OPC_EMPLOYEE")
    if who:
        want = who.strip().lower()
        runs = [r for r in runs if want in (str(r.get("eid", "")).lower(), str(r.get("role", "")).lower())]
    return "\n".join(opc_ask.format_record(r) for r in runs[:10]) or "暂无派活记录"


def _skill_copy(cd: str, name: str, layer: str | None) -> dict:
    copies = opc_ask.opc_model.find_skill_copies(cd, name)
    if layer:
        copies = [c for c in copies if c["label"].lower() == layer.strip().lower()]
    if not copies:
        raise ValueError(f"找不到技能「{name}」" + (f"（{layer} 层）" if layer else "") + "——先用 action=list 看清单")
    if len(copies) > 1:
        raise ValueError(f"「{name}」有 {len(copies)} 份：{'、'.join(c['label'] for c in copies)}——用 layer 指定改哪份")
    return copies[0]


def _impact_text(imp: dict) -> str:
    lines = [f"技能「{imp['name']}」影响分析："]
    lines += [f"- 副本：{c['label']}｜{c['status']}｜v{c['version'] or '-'}｜owner {c['owner'] or '-'}" for c in imp["copies"]]
    used = "、".join(f"{u['eid']}（{u['level']}版）" for u in imp["users"]) or "无"
    lines.append(f"- 正在用的员工 {len(imp['users'])} 人：{used}")
    lines.append(f"- 规范/配置引用 {len(imp['refs'])} 处：" + ("、".join(imp["refs"][:8]) + ("…" if len(imp["refs"]) > 8 else "") or "无"))
    if imp["grants"] or imp["denies"]:
        lines.append(f"- 工具：放行 {imp['grants'] or '无'}；禁止 {imp['denies'] or '无'}（停用后这些权限随之收回/解除）")
    if imp["derived"]:
        lines.append(f"- 下层改编版 {len(imp['derived'])} 份（声明改自它，上游变动要通知其 owner）")
    if imp["successors"]:
        lines.append(f"- 它是这些旧技能的替代品：{'、'.join(imp['successors'])}")
    return "\n".join(lines)


def tool_skills(args: dict) -> str:
    cid = _cid(args)
    model = opc_ask.opc_model
    root = opc_ask._root()
    cd = opc_ask.opc_resolver.load_company(cid, root).home_abs
    act, name = args.get("action"), (args.get("name") or "").strip()
    me = os.environ.get("OPC_EMPLOYEE", "")
    if act == "list":
        emp = next((e for e in opc_ask.list_employees(cid, root) if me and e["eid"] == me), None)
        if emp:
            skills, confs = model.resolve_employee_skills(cd, emp["dir"], cid)
            head = f"{me} 生效的技能 {len(skills)} 个："
            rows = [f"- {s['name']}｜{s['level']}｜{s['kind']}｜{s['status']}｜v{s['version'] or '-'}"
                    + (f"｜弃用→{s['replaced_by'] or '?'}" if s["status"] == "deprecated" else "") for s in skills]
        else:
            confs = model.skill_conflicts(cd, cid)
            head = f"公司 {cid} 全部技能："
            rows = [f"- {sk['name']}｜{model._layer_label(cd, layer)}｜{sk['status']}｜v{sk['version'] or '-'}｜owner {sk['owner'] or '-'}"
                    for layer, _ in model._skill_layers_with_scope(cd) for sk in model.list_skills(layer)
                    if "template" not in layer]
        due = model.skill_lifecycle_audit(cd)
        tail = [f"冲突 {len(confs)} 处：" + "；".join(c["msg"] for c in confs[:3])] if confs else []
        tail += ["到期提醒：" + "；".join(d["msg"] for d in due[:5])] if due else []
        return "\n".join([head, *rows, *tail])
    if not name:
        raise ValueError("请给出技能名 name")
    if act == "impact":
        return _impact_text(model.skill_impact(cd, name, cid))
    if act == "create":
        label = args.get("layer") or me or "公司"
        if me and label != me and not args.get("confirm"):
            return (f"在{label}层新建技能会影响该层所有员工，不是你（{me}）的领地——先问再办。"
                    "把要建什么、为什么告诉用户，同意后带 confirm=true 再调；只给自己用就不填 layer。")
        fields = {k: args[k] for k in ("kind", "always", "grants", "denies", "requires") if args.get(k)}
        d = model.create_skill(cd, label, name, (args.get("summary") or "").strip() or name,
                               args.get("triggers") or [], me or "用户（经宿主）", fields)
        model.sync_index(root, cid)
        same = [c["label"] for c in model.find_skill_copies(cd, name) if os.path.realpath(c["dir"]) != os.path.realpath(d)]
        return (f"已新建技能草稿：{d}/SKILL.md（draft，只本层作者可见）。下一步：把步骤与红线写进正文，"
                f"再调 set_status status=active 生效。" + (f"\n注意：{'、'.join(same)} 已有同名技能——"
                "纪律类会被上层拦下；手艺类请在 frontmatter 写 derived_from 声明改自哪份。" if same else ""))
    c = _skill_copy(cd, name, args.get("layer"))
    foreign = bool(me) and c["label"] != me
    if act in ("set_status", "bump") and foreign and not args.get("confirm"):
        return (f"「{name}」在{c['label']}层，不是你（{me}）的领地——属于「先问再办」。\n" + _impact_text(model.skill_impact(cd, name, cid))
                + "\n把上面影响和你的建议告诉用户；用户同意后带 confirm=true 再调，或请该层 owner 来改。")
    actor = me or "用户（经宿主）"
    if act == "set_status":
        ups = {k: args[k] for k in ("status", "replaced_by", "sunset", "review_by") if args.get(k)}
        if not ups:
            raise ValueError("set_status 至少给 status / replaced_by / sunset / review_by 之一")
        res = model.set_skill_meta(c["dir"], ups, actor, args.get("note", ""))
    elif act == "bump":
        res = model.bump_skill_version(c["dir"], args.get("part") or "patch", actor, args.get("note", ""))
    elif act == "retire":
        res = model.retire_skill(cd, c["dir"], confirm=bool(args.get("confirm")), cid=cid, actor=actor)
        if res["blockers"]:
            return "还不能退役：\n" + "\n".join(f"- {b}" for b in res["blockers"]) + "\n" + _impact_text(res["impact"])
        if not res["retired_to"]:
            return (_impact_text(res["impact"]) + "\n检查通过，可以退役（移入 _retired/，可恢复）。"
                    "把上面影响告诉用户，用户同意后带 confirm=true 再调。")
        model.sync_index(root, cid)
        return f"已退役「{name}」：移入 {res['retired_to']}（恢复 = 移回 skills/ 并改 status）。索引已刷新。"
    else:
        raise ValueError(f"未知 action：{act}")
    model.sync_index(root, cid)
    if not res["changed"]:
        return "没有变化（字段已是目标值）"
    what = "；".join(f"{k}: {o or '（空）'} → {n}" for k, (o, n) in res["changed"].items())
    return (f"已更新「{name}」（{c['label']}层）：{what}。已记 CHANGELOG、刷新索引。"
            + ("\n提醒：" + "；".join(res["warnings"]) if res["warnings"] else ""))


HANDLERS = {"opc_skills": tool_skills, "opc_team": tool_team, "opc_assign": tool_assign, "opc_report": tool_report, "opc_runs": tool_runs}


# ---------------------------------------------------------------------------
# MCP stdio（JSON-RPC 2.0，每行一条）
# ---------------------------------------------------------------------------

def handle(msg: dict) -> dict | None:
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:                       # 通知（initialized / cancelled …）无需应答
        return None
    if method == "initialize":
        want = (msg.get("params") or {}).get("protocolVersion")
        return _ok(mid, {"protocolVersion": want if want in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                         "capabilities": {"tools": {"listChanged": False}},
                         "serverInfo": SERVER_INFO, "instructions": instructions()})
    if method == "ping":
        return _ok(mid, {})
    if method == "tools/list":
        return _ok(mid, {"tools": TOOLS})
    if method == "tools/call":
        params = msg.get("params") or {}
        fn = HANDLERS.get(params.get("name"))
        if not fn:
            return _err(mid, -32602, f"未知工具：{params.get('name')}")
        try:
            with contextlib.redirect_stdout(io.StringIO()):     # 绝不让业务输出污染协议通道
                text = fn(params.get("arguments") or {})
            return _ok(mid, {"content": [{"type": "text", "text": text}], "isError": False})
        except (ValueError, FileNotFoundError, KeyError) as exc:
            return _ok(mid, {"content": [{"type": "text", "text": f"失败：{exc}"}], "isError": True})
        except Exception as exc:          # 未预期错误：回给宿主并记 stderr，服务不退出
            traceback.print_exc(file=sys.stderr)
            return _ok(mid, {"content": [{"type": "text", "text": f"内部错误：{exc!r}"}], "isError": True})
    return _err(mid, -32601, f"不支持的方法：{method}")


def _ok(mid, result):
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _err(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def serve(stdin=None, stdout=None) -> int:
    stdin = stdin or io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace")
    stdout = stdout or io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n")
    os.chdir(opc_ask._root())
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            reply = _err(None, -32700, "JSON 解析失败")
        else:
            reply = [r for r in map(handle, msg) if r] if isinstance(msg, list) else handle(msg)
        if reply:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0


def selftest() -> int:
    """真实子进程握手：initialize → tools/list → tools/call（不依赖任何 Agent CLI）。"""
    import subprocess
    ok = True

    def check(name, cond):
        nonlocal ok
        print(f"  [{'✓' if cond else '✗'}] {name}")
        ok = ok and bool(cond)

    print("[mcp] 自测")
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "nope", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
         "params": {"name": "opc_runs", "arguments": {"run_id": "no-such-run", "company": "__none__"}}},
        {"jsonrpc": "2.0", "id": 5, "method": "bogus"},
    ]
    p = subprocess.run([sys.executable, os.path.abspath(__file__)], input="\n".join(json.dumps(r) for r in reqs) + "\n",
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    replies = {}
    bad_lines = 0
    for line in p.stdout.splitlines():
        try:
            m = json.loads(line)
            replies[m.get("id")] = m
        except ValueError:
            bad_lines += 1
    check("stdout 只有协议消息", bad_lines == 0 and p.returncode == 0)
    init = replies.get(1, {}).get("result", {})
    check("initialize：协议版本/工具能力/使用说明", init.get("protocolVersion") == "2025-06-18"
          and "tools" in init.get("capabilities", {}) and "opc_assign" in init.get("instructions", ""))
    names = [t["name"] for t in replies.get(2, {}).get("result", {}).get("tools", [])]
    check("tools/list：五个工具", names == ["opc_team", "opc_assign", "opc_report", "opc_runs", "opc_skills"])
    check("通知不应答", None not in replies and len(replies) == 5)
    check("未知工具 → 参数错误", replies.get(3, {}).get("error", {}).get("code") == -32602)
    r4 = replies.get(4, {}).get("result", {})
    check("工具异常 → isError 而非崩溃", r4.get("isError") is True)
    check("未知方法 → -32601", replies.get(5, {}).get("error", {}).get("code") == -32601)
    print("自测全部通过 ✓" if ok else "自测有失败 ✗")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        opc_runtime.configure_output()
        sys.exit(selftest())
    sys.exit(serve())
