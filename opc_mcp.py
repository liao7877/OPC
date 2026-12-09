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
   员工顺带发现的问题里「需拍板」的要转告用户；
   用户答复后再 opc_assign 同一员工（同项目会自动带上上次进展）。
用户永远不需要输入任何命令。"""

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
            "project": {"type": "string", "description": "用户点名的项目（可空，员工会自己判断）"},
            "ticket": {"type": "string", "description": "关联工单号 TSKxxxxx（可空）"},
            "mode": {"type": "string", "enum": ["subagent", "background"],
                     "description": "subagent（默认）= 你用自己的子代理执行工牌；background = OPC 后台拉起员工自己的 CLI 会话"},
            "company": {"type": "string", "description": "公司 ID，默认当前会话所在公司"}}},
    },
    {
        "name": "opc_report",
        "title": "员工交回报",
        "description": "员工（子代理）干完后，把它的最终输出原样交回：记录结论、交付物、待用户回答的问题，并记住项目进展。",
        "inputSchema": {"type": "object", "required": ["run_id", "output"], "properties": {
            "run_id": {"type": "string", "description": "opc_assign 返回的 run_id"},
            "output": {"type": "string", "description": "员工最终输出全文（含 OPC-REPORT 回报块）"},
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
    plan = opc_ask.plan_run(cid, args.get("task") or "", args.get("employee") or None,
                            args.get("project") or None, args.get("ticket") or None)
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
    rec = opc_ask.submit_report(cid, args["run_id"], args.get("output") or "")
    rep = rec.get("report") or {}
    lines = [f"已记录：{rec['eid']} {rec.get('role') or ''}｜状态：{rec['status']}｜项目：{rec.get('project') or '未定'}",
             f"结论：{rec.get('summary') or '（员工未给结论）'}"]
    lines += [f"交付物：{d}" for d in rep.get("deliverables") or []]
    qs = rep.get("questions") or []
    lines += [f"待用户回答：{q}" for q in qs]
    fs = [f for f in rep.get("findings") or [] if f not in ("无", "none")]
    lines += [f"员工顺带发现：{f}" for f in fs]
    if rec["status"] == "unreported":
        lines.append("（员工没有按格式回报，已整段留档；请据原文向用户转述）")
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
    if args.get("employee"):
        want = args["employee"].strip().lower()
        runs = [r for r in runs if want in (str(r.get("eid", "")).lower(), str(r.get("role", "")).lower())]
    return "\n".join(opc_ask.format_record(r) for r in runs[:10]) or "暂无派活记录"


HANDLERS = {"opc_team": tool_team, "opc_assign": tool_assign, "opc_report": tool_report, "opc_runs": tool_runs}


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
                         "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS})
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
    check("tools/list：四个工具", names == ["opc_team", "opc_assign", "opc_report", "opc_runs"])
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
