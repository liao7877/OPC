#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""opc_ask — 员工运行时（决策 2026-12-09）：一句话把任务交给员工，员工在自己的工位上干活。

用户/总管只说「什么事、找谁」（谁也可以不说）；「在哪个目录开会话、看哪些资料、用什么工具、
是哪个项目、接着上次哪段对话」由员工自己的档案决定：

  roster.md        找谁（岗位 + 职责）
  employee.toml    怎么拉起他：平台、模型、权限、工具、MCP、负责的项目台账（别名/资料目录）
  .opc-runtime/    机器态（不入库）：每个「员工 × 项目」续接的会话 ID、每次派活的运行记录

平台中立（P27）：脚本里没有任何 CLI 名分支。各平台的命令行形状写在 opc.toml
[agent_runtime.platforms.<名>]，接新平台 = 加一段配置。人类在环（P28/P29）：员工无人值守运行，
权限由 employee.toml 白名单决定；缺信息/需拍板时停下并在回报块里提问，绝不代决策。

用法（在 OPC 根）：
  python opc_ask.py --company C001 "把邮件域名切换的进展更新一下"          # 自动找人+判项目，后台跑
  python opc_ask.py --company C001 --to E0012 --wait "OA 404 复查一下"     # 指定员工，前台等结果
  python opc_ask.py --company C001 --ticket TSK00017                       # 按工单 owner 派
  python opc_ask.py --company C001 --plan "..."                            # 只看派给谁/哪个项目/什么命令
  python opc_ask.py --company C001 --status [RUN_ID]                       # 查看运行记录
退出码：0 成功/已受理；1 失败；3 需要人来定（找人或项目有歧义，候选已列出）。
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

import opc_runtime

opc_runtime.ensure_supported()
import tomllib  # noqa: E402  (≥3.11 由 ensure_supported 保证)

import opc_model  # noqa: E402
import opc_resolver  # noqa: E402

RUNTIME_DIRNAME = ".opc-runtime"
PROFILE_NAME = "employee.toml"
EXIT_OK, EXIT_FAIL, EXIT_AMBIGUOUS = 0, 1, 3
REPORT_STATUSES = ("done", "blocked", "need_input", "failed")
_REPORT_RE = re.compile(r"<<<OPC-REPORT[ \t]*\r?\n(.*?)\r?\n?[ \t]*OPC-REPORT>>>", re.S)
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_MENTION_RE = re.compile(r"@([^\s@，,。:：]+)")
MIN_AUTO_SCORE = 4   # 低于此分（仅零星字词重合）不自动派，交人定：派错人比多问一句代价大

DEFAULT_RUNTIME = {
    "platform": "",            # 空 = opc.toml [agent_runtime].default_platform
    "model": "",
    "permission_mode": "default",
    "allowed_tools": [],
    "disallowed_tools": [],
    "mcp_config": "",
    "extra_dirs": [],
    "timeout_minutes": 30,
}

CONTRACT = """# OPC 员工运行时契约（run {run_id}）
你是 {eid}（{role}），此刻由 OPC 员工运行时{where}，处理总管转交的任务。
- 你的人设、工作流、记忆、技能照常生效：按 AGENTS.md 开工（读 workflow.md、memory/MEMORY.md，命中触发词再读技能全文）。
- 无人值守：没有人能实时回答你。缺信息、需要授权或拍板（生产变更、删除、对外发送、花钱）时停在安全点，把问题写进回报，不要猜，不要越权。
- 工具权限由你的 employee.toml 决定；被拒绝的操作不要绕过，写进回报。
- 开工仪式按需精简：工位卡与 worklog 照常；跳过「开工保活 run_boards」（看板由 OPC 服务刷新），不必「向总管报到等待任务」——任务就在下面。
- 项目：任务里已判定项目就按它处理；未判定就对照你的项目台账自己判断，判断不了填 unknown 并提问。
- 职业素养（opc://org/conduct）：带方案来——提问附选项并标推荐；自主分级——领地内可撤回的自己办，跨领地/生产/删除或覆盖交付物/花钱/对外/权限/改用户设计的结构先问；文件按 opc://org/files 放——正式交付进项目主目录，过程材料进 _AI工作区/，已交付的不覆盖。
- 规矩与方法冲突：上层的规矩（公司/团队级、必守）优先于你自己的做法；方法类同名时近层优先；两份规定说法矛盾时先按规矩做，并在 findings 写「需拍板」。
- 主动发现：干活时顺带看到的矛盾、过期、到期、隐患、断点写进 findings，标 已处理 / 建议 / 需拍板；没有写 无，不凑数。
- 结束时在最后输出一个回报块（运行时据此回报总管、续接会话；不要放进代码块）：
<<<OPC-REPORT
status: done | blocked | need_input | failed
project: <项目台账 id；判断不了填 unknown>
summary: <一句话结论>
deliverables:
- <交付物路径，没有就写 无>
questions:
- <需要用户回答的问题（附选项与推荐），没有就写 无>
findings:
- <[已处理|建议|需拍板] 问题 —— 影响 —— 已做/建议，没有就写 无>
assignments:
- <只有团队负责人拆活时写：员工ID: 子任务（含验收标准）；其余情况写 无>
OPC-REPORT>>>"""


# ---------------------------------------------------------------------------
# 配置：组织级平台适配（opc.toml）+ 员工档案（employee.toml）
# ---------------------------------------------------------------------------

def _root() -> str:
    root = opc_resolver._find_root()
    if not root:
        raise SystemExit("[ask] 未找到 opc.toml（请在 OPC 根运行）")
    return root


def org_config(root: str | None = None) -> dict:
    with open(os.path.join(root or _root(), "opc.toml"), "rb") as fh:
        return tomllib.load(fh).get("agent_runtime") or {}


def platform_config(org: dict, name: str) -> dict:
    name = name or org.get("default_platform", "")
    plat = (org.get("platforms") or {}).get(name)
    if not name or not isinstance(plat, dict) or not plat.get("command"):
        known = "、".join(sorted((org.get("platforms") or {}).keys())) or "无"
        raise ValueError(f"平台「{name or '（未设置）'}」未在 opc.toml [agent_runtime.platforms] 配置（已配置：{known}）")
    return dict(plat, name=name)


# 项目生命周期：active 正常接活；paused 暂停（仍可路由，员工先确认是否恢复）；closed 已结项（不再按别名自动路由，点名仍可查）
PROJECT_STATUSES = ("active", "paused", "closed")


def _live(projects: list[dict]) -> list[dict]:
    return [p for p in projects if p.get("status", "active") != "closed"]


def load_profile(emp_dir: str | os.PathLike) -> dict:
    """读 employee.toml（缺失 = 全默认、无项目台账）。只做结构校验，不解析路径。"""
    path = Path(emp_dir) / PROFILE_NAME
    data = {}
    if path.is_file():
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    runtime = dict(DEFAULT_RUNTIME)
    runtime.update(data.get("runtime") or {})
    projects, seen = [], set()
    for p in data.get("projects") or []:
        pid = str(p.get("id", "")).strip()
        if not _ID_RE.match(pid) or pid in seen:
            raise ValueError(f"{path}：项目 id 非法或重复：{pid!r}（允许字母数字 _ -）")
        seen.add(pid)
        st = str(p.get("status") or "active").strip().lower()
        if st not in PROJECT_STATUSES:
            raise ValueError(f"{path}：项目 {pid} 的 status={st!r} 非法（可选：{'/'.join(PROJECT_STATUSES)}）")
        projects.append({
            "id": pid,
            "name": str(p.get("name") or pid),
            "aliases": [str(a) for a in p.get("aliases") or [] if str(a).strip()],
            "paths": [str(x) for x in p.get("paths") or []],
            "opc_project": str(p.get("opc_project") or ""),
            "notes": str(p.get("notes") or ""),
            "status": st,
        })
    return {"path": str(path), "exists": path.is_file(), "runtime": runtime, "projects": projects}


def _resolve_dir(emp_dir: str, ref: str) -> str:
    """employee.toml 里的目录引用 -> 真实绝对路径（opc:// 走 resolver；相对路径按员工目录；跟随链接）。"""
    p = opc_resolver.resolve(ref) if ref.startswith("opc://") else os.path.join(emp_dir, ref)
    return os.path.realpath(p)


# ---------------------------------------------------------------------------
# 找人：@提及 / --to / 工单 owner / 按职责与项目别名打分
# ---------------------------------------------------------------------------

def list_employees(cid: str, root: str | None = None) -> list[dict]:
    import opc_dashboards
    cfg = opc_resolver.load_company(cid, root)
    warnings = []
    with contextlib.redirect_stdout(io.StringIO()):
        roster = opc_dashboards.parse_roster(cfg.roster_abs, warnings)
    out = []
    for eid, row in roster.items():
        try:
            emp_dir = os.path.realpath(opc_resolver.resolve_entity(cid, "employee", eid))
        except Exception:
            continue
        try:
            profile = load_profile(emp_dir)
        except Exception as exc:          # 档案坏了也要能被点名，只是不参与项目匹配
            profile = {"path": "", "exists": False, "runtime": dict(DEFAULT_RUNTIME), "projects": [], "error": str(exc)}
        out.append({"eid": eid, "role": row.get("role", ""), "status": row.get("status", ""),
                    "note": row.get("note", ""), "dir": emp_dir, "profile": profile,
                    "teams": row.get("teams") or [], "rank": row.get("rank", "")})
    return out


def list_teams(cid: str, root: str | None = None, emps: list[dict] | None = None) -> dict:
    """团队 -> {tid: {dir, name, lead, members}}。成员与 lead 的唯一真相是 roster「团队」「角色」列。"""
    home = opc_resolver.load_company(cid, root).home_abs
    pfx = opc_resolver.entity_types().get("team", "T")
    emps = list_employees(cid, root) if emps is None else emps
    teams = {}
    for d in sorted(os.listdir(home)) if os.path.isdir(home) else []:
        m = re.match(rf"^({pfx}\d+)(?:-(.+))?$", d)
        if m and os.path.isdir(os.path.join(home, d)):
            teams[m.group(1)] = {"dir": os.path.realpath(os.path.join(home, d)), "name": m.group(2) or m.group(1),
                                 "lead": None, "members": []}
    for e in emps:
        if e["status"] not in ("在职", ""):
            continue
        for tid in e.get("teams") or []:
            if tid in teams:
                teams[tid]["members"].append(e["eid"])
                if str(e.get("rank", "")).lower() == "lead":
                    teams[tid]["lead"] = e["eid"]
    return teams


def workspace_targets(cid: str, root: str | None = None) -> list[dict]:
    """用户可能直接开会话的工位：公司目录（找总管）、每位在职员工（单聊）、每个团队（找团队）。"""
    home = os.path.realpath(opc_resolver.load_company(cid, root).home_abs)
    out = [{"dir": home, "kind": "company", "cid": cid, "env": {"OPC_COMPANY": cid}}]
    try:
        emps = list_employees(cid, root)
    except Exception:
        emps = []
    for e in emps:
        if e["status"] in ("在职", "") and os.path.isdir(e["dir"]):
            out.append({"dir": e["dir"], "kind": "employee", "cid": cid, "id": e["eid"], "emp": e,
                        "env": {"OPC_COMPANY": cid, "OPC_EMPLOYEE": e["eid"]}})
    try:
        teams = list_teams(cid, root, emps)
    except Exception:
        teams = {}
    for tid, t in teams.items():
        out.append({"dir": t["dir"], "kind": "team", "cid": cid, "id": tid,
                    "env": {"OPC_COMPANY": cid, "OPC_TEAM": tid}})
    return out


# Claude 交互会话的权限模式（employee.toml permission_mode → settings permissions.defaultMode）
_INTERACTIVE_MODES = {"acceptEdits": "acceptEdits", "plan": "plan"}


def workspace_config(target: dict, root: str | None = None) -> dict:
    """工位本机配置的期望内容：MCP 服务（opc + 能力包工具服务）、放行/禁止的工具、权限模式。
    员工单聊时用的就是这份——与派活时工牌里的权限同源（employee.toml + 能力包）。"""
    servers, allow, deny, mode = {}, [], [], None
    if target["kind"] == "employee":
        emp = target["emp"]
        rt = emp["profile"]["runtime"]
        caps = employee_capabilities(target["cid"], emp["dir"], root)
        allow = list(rt.get("allowed_tools") or [])
        allow += [g for c in caps for g in c["grants"] if g not in allow]
        deny = list(rt.get("disallowed_tools") or [])
        deny += [d for c in caps for d in c.get("denies") or [] if d not in deny]
        allow = [a for a in allow if a not in deny]
        mode = _INTERACTIVE_MODES.get(rt.get("permission_mode") or "")
        for c in caps:
            if c["mcp"]:
                servers.update((_read_json(Path(c["dir"]) / c["mcp"], {}) or {}).get("mcpServers") or {})
        if rt.get("mcp_config"):
            try:
                servers.update((_read_json(Path(_resolve_dir(emp["dir"], rt["mcp_config"])), {}) or {}).get("mcpServers") or {})
            except Exception:
                pass
    return {"servers": servers, "allow": allow, "deny": deny, "mode": mode}


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "").lower()


def _bigrams(s: str) -> set[str]:
    s = re.sub(r"[^\w\u4e00-\u9fff]+", "", _norm(s))
    return {s[i:i + 2] for i in range(len(s) - 1)}


def _alias_hits(project: dict, text: str) -> list[str]:
    """命中的别名（项目名/id/别名按归一化去重：id「oa」与别名「OA」只算一次）。"""
    t, seen, hits = _norm(text), set(), []
    for a in [project["name"], project["id"], *project["aliases"]]:
        n = _norm(a)
        if len(n) >= 2 and n in t and n not in seen:
            seen.add(n)
            hits.append(a)
    return hits


def score_employee(emp: dict, text: str) -> tuple[int, list[str]]:
    score, why = 0, []
    for p in _live(emp["profile"]["projects"]):
        hits = _alias_hits(p, text)
        if hits:
            score += 10 + 2 * (len(hits) - 1)
            why.append(f"项目「{p['name']}」命中「{'、'.join(hits[:3])}」")
    if emp["role"] and _norm(emp["role"]) in _norm(text):
        score += 8
        why.append(f"岗位「{emp['role']}」")
    overlap = len(_bigrams(text) & _bigrams(emp["role"] + emp["note"]))
    if overlap:
        score += min(overlap, 6)
        why.append(f"职责词重合 {overlap}")
    return score, why


def match_employee(emps: list[dict], name: str) -> dict | None:
    """按员工 ID / 岗位名点名；岗位名允许唯一的部分匹配（「@OA与邮件」）。"""
    n = _norm(name)
    exact = [e for e in emps if n in (_norm(e["eid"]), _norm(e["role"]))]
    if exact:
        return exact[0]
    part = [e for e in emps if len(n) >= 2 and n in _norm(e["role"])]
    return part[0] if len(part) == 1 else None


def find_employee(emps: list[dict], text: str, to: str | None = None,
                  pool: list[dict] | None = None) -> tuple[dict | None, list[tuple[int, dict, list[str]]], str]:
    """返回 (选中员工, 候选打分表, 依据)。选不出唯一人选时员工为 None，调用方按候选问人。
    pool：限定候选范围（派给团队时 = 团队成员）。"""
    wanted = [to] if to else _MENTION_RE.findall(text)
    for w in wanted:
        e = match_employee(emps, w)
        if e is not None:
            if e["status"] not in ("在职", ""):
                raise ValueError(f"{e['eid']} {e['role']} 当前状态是「{e['status']}」，不能派活——请换人或先改花名册")
            return e, [], f"点名 @{w}"
        if to:
            raise ValueError(f"花名册里没有「{to}」（可写员工 ID 或岗位名）")
    if pool is None:
        pool = [e for e in emps if not e["eid"].endswith("0000")]
    pool = [e for e in pool if e["status"] in ("在职", "")]
    ranked = sorted(((*score_employee(e, text), e) for e in pool), key=lambda x: -x[0])
    ranked = [(s, e, why) for s, why, e in ranked if s > 0]
    if not ranked:
        return None, [], "没有员工的职责或项目别名与任务相符"
    top = ranked[0]
    if top[0] < MIN_AUTO_SCORE:
        return None, ranked[:3], "匹配信号太弱（只有零星字词重合），请指定员工"
    if len(ranked) == 1 or (top[0] >= ranked[1][0] * 1.5 and top[0] - ranked[1][0] >= 4):
        return top[1], ranked[:3], "；".join(top[2])
    return None, ranked[:3], "多名员工得分接近"


def resolve_project(profile: dict, text: str, explicit: str | None = None) -> tuple[dict | None, str]:
    """返回 (项目, 依据)。项目为 None 表示交给员工自己判断（他比关键词更懂自己的活）。"""
    projects = profile["projects"]
    if explicit:
        for p in projects:
            if explicit in (p["id"], p["name"], p["opc_project"]):
                return p, "点名"
        raise ValueError(f"员工项目台账里没有「{explicit}」（已有：{'、'.join(p['id'] for p in projects) or '无'}）")
    projects = _live(projects)
    if not projects:
        return None, "员工无进行中的项目"
    scored = sorted(((len(_alias_hits(p, text)), p) for p in projects), key=lambda x: -x[0])
    if scored[0][0] and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return scored[0][1], "别名命中：" + "、".join(_alias_hits(scored[0][1], text)[:3])
    if len(projects) == 1 and not scored[0][0]:
        return projects[0], "唯一项目"
    return None, "交给员工自己判断（别名未命中或命中多个）"


def find_ticket(cid: str, ticket: str) -> tuple[str, dict]:
    cfg = opc_resolver.load_company(cid)
    tasks = Path(cfg.workbench_abs) / "tasks"
    for d in sorted(tasks.glob(f"{ticket}*")) if tasks.is_dir() else []:
        if d.is_dir() and (d / "task.md").is_file():
            fm = opc_model.parse_frontmatter((d / "task.md").read_text(encoding="utf-8"))[0] or {}
            return str(d.resolve()), fm
    raise ValueError(f"找不到工单 {ticket}（{tasks}）")


# ---------------------------------------------------------------------------
# 机器态：会话续接表 + 运行记录（员工目录/.opc-runtime，gitignore）
# ---------------------------------------------------------------------------

def _rt_dir(emp_dir: str) -> Path:
    d = Path(emp_dir) / RUNTIME_DIRNAME
    (d / "runs").mkdir(parents=True, exist_ok=True)
    return d


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(path: Path, value) -> None:
    opc_model.atomic_write(str(path), json.dumps(value, ensure_ascii=False, indent=2))


def get_session(emp_dir: str, project_key: str, platform: str) -> str | None:
    item = _read_json(_rt_dir(emp_dir) / "sessions.json", {}).get(project_key) or {}
    return item.get("session_id") if item.get("platform") == platform else None


def save_session(emp_dir: str, project_key: str, platform: str, session_id: str, run_id: str) -> None:
    path = _rt_dir(emp_dir) / "sessions.json"
    with opc_model.file_lock(path):
        data = _read_json(path, {})
        prev = data.get(project_key) or {}
        data[project_key] = {"platform": platform, "session_id": session_id, "last_run": run_id,
                             "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                             "runs": int(prev.get("runs", 0)) + 1 if prev.get("session_id") == session_id else 1}
        _write_json(path, data)


def parse_report(text: str) -> dict:
    """解析最后一个回报块；缺失时返回 {}（运行时会把它记成 status=unreported）。"""
    blocks = _REPORT_RE.findall(text or "")
    if not blocks:
        return {}
    lists = ("deliverables", "questions", "findings", "assignments")
    report, key = {k: [] for k in lists}, None
    for raw in blocks[-1].splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"^([a-z_]+)\s*[:：]\s*(.*)$", line)
        if m and m.group(1) in ("status", "project", "summary") + lists:
            key, val = m.group(1), m.group(2).strip()
            if key in lists:
                if val and val not in ("无", "none", "-"):
                    report[key].append(val)
            else:
                report[key] = val.split("|")[0].strip() if key == "status" else val
            continue
        if key in lists and line.startswith(("-", "*", "•")):
            item = line.lstrip("-*• ").strip()
            if item and item not in ("无", "none"):
                report[key].append(item)
        elif key == "summary":
            report["summary"] = (report.get("summary", "") + " " + line).strip()
    if report.get("status") not in REPORT_STATUSES:
        report["status"] = "unreported"
    return report


# ---------------------------------------------------------------------------
# 组装：提示词 + 平台命令行（模板驱动，无 CLI 名分支）
# ---------------------------------------------------------------------------

def last_progress(emp_dir: str, project_id: str | None) -> dict:
    """该员工在该项目上最近一次回报（子代理模式没有会话续接，靠它把上下文接上）。"""
    if not project_id:
        return {}
    return _read_json(_rt_dir(emp_dir) / "progress.json", {}).get(project_id) or {}


def save_progress(emp_dir: str, project_id: str, record: dict) -> None:
    path = _rt_dir(emp_dir) / "progress.json"
    rep = record.get("report") or {}
    with opc_model.file_lock(path):
        data = _read_json(path, {})
        data[project_id] = {"run_id": record.get("run_id"), "at": record.get("finished_at"),
                            "status": record.get("status"), "task": (record.get("text") or "")[:200],
                            "summary": record.get("summary") or "", "deliverables": rep.get("deliverables") or [],
                            "questions": rep.get("questions") or [], "findings": rep.get("findings") or []}
        _write_json(path, data)


def capability_lines(caps: list[dict], missing_cmds: list[str]) -> list[str]:
    """员工能力（能力包）写进任务说明：必守的规矩开工即读；工具权限来自哪个能力包。"""
    lines = []
    must = [c for c in caps if c.get("always")]
    tools = [c for c in caps if c.get("grants")]
    if must:
        lines.append("【必守规矩】开工先读全文并遵守：" + "；".join(f"{c['name']}（{c['level']}，{c['ref']}）" for c in must))
    if tools:
        lines.append("【你可用的工具】" + "；".join(f"{'、'.join(c['grants'])}（来自 {c['name']}·{c['level']}，用法读 {c['ref']}）"
                                              for c in tools))
    dep = [c for c in caps if c.get("status") == "deprecated"]
    if dep:
        lines.append("【弃用提醒】" + "；".join(
            f"{c['name']}（{c['level']}）已弃用" + (f"，改用 {c['replaced_by']}" if c.get("replaced_by") else "")
            + (f"，{c['sunset']} 停用" if c.get("sunset") else "") for c in dep))
    denies = sorted({d for c in caps for d in c.get("denies") or []})
    if denies:
        lines.append(f"【禁止的工具】{'、'.join(denies)}（上层规矩禁止，任何放行都不覆盖）")
    if missing_cmds:
        lines.append(f"【工具缺失】本机未安装：{'、'.join(missing_cmds)}——相关操作做不了就写进回报请示，不要找替代方案绕过。")
    others = [c for c in caps if not c.get("always")]
    if others:
        lines.append(f"【技能】共 {len(others)} 项（含团队级/公司级），清单与触发词见 skills/INDEX.md，命中再读全文。")
    return lines


def build_prompts(run_id, emp, profile, text, project, reason, ticket_dir, chain_docs,
                  where="在你自己的工位（当前目录）上拉起", caps=None, missing_cmds=None, team=None):
    system = CONTRACT.format(run_id=run_id, eid=emp["eid"], role=emp["role"] or "员工", where=where)
    if chain_docs:
        system += "\n\n# 上级规范链（运行时注入；当前层 AGENTS 由平台原生加载）"
        for uri, _path, body in chain_docs:
            system += f"\n\n===== {uri} =====\n{body.rstrip()}"
    lines = [f"【任务】{text.strip() or '（见工单）'}"]
    if ticket_dir:
        lines.append(f"【工单】{ticket_dir}（按 ticket-system 更新 task.md 状态与 messages.md 留痕）")
    else:
        lines.append("【工单】无（直聊小活：按 worklog 纪律记一条）")
    if project:
        paths = "、".join(project["paths"]) or "（未登记资料目录）"
        lines.append(f"【项目】{project['name']}（id={project['id']}，判定依据：{reason}）；资料：{paths}")
    else:
        lines.append(f"【项目】未自动判定（{reason}）：请对照下面的项目台账自己判断。")
    prev = last_progress(emp["dir"], project["id"] if project else None)
    if prev:
        lines.append(f"【上次在这个项目】{prev.get('at') or ''}｜{prev.get('status')}｜任务：{prev.get('task')}｜结论：{prev.get('summary')}")
        if prev.get("questions"):
            lines.append("  当时待用户回答：" + "；".join(prev["questions"]) + "（本次任务可能就是答复）")
    if team and team.get("orchestrate"):
        roster_txt = "；".join(f"{m['eid']} {m['role']}" for m in team["members"])
        lines.append(f"【团队任务】这是派给团队 {team['id']}（{team['name']}）的活，你是负责人。成员：{roster_txt}。"
                     "先判断怎么分：你自己能做的直接做；需要组员做的，在回报块 assignments 里每行写「- 员工ID: 子任务（含验收标准）」，"
                     "宿主会逐个派出去，结果回来后由你或总管汇总。不要替组员把他们的活做掉。")
    lines += capability_lines(caps or [], missing_cmds or [])
    if profile["projects"]:
        lines.append("【你的项目台账】")
        for p in profile["projects"]:
            alias = "、".join(p["aliases"][:8]) or "无"
            extra = f"｜{p['notes']}" if p["notes"] else ""
            tag = {"paused": "【暂停中，接活先确认是否恢复】", "closed": "【已结项，只查不改，新需求先问】"}.get(p.get("status"), "")
            lines.append(f"- {p['id']}｜{tag}{p['name']}｜别名：{alias}｜资料：{'、'.join(p['paths']) or '无'}{extra}")
    return system, "\n".join(lines)


def _fill(token: str, values: dict) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), m.group(0))), token)


def build_argv(plat: dict, *, prompt: str, system_prompt: str, session_id: str | None, runtime: dict,
               add_dirs: list[str], mcp_config: str, last_message_file: str) -> list[str]:
    """按 opc.toml 模板生成命令行。模板里 "{options}" 是选项插入点（缺省追加在末尾）。"""
    opts = plat.get("options") or {}
    values = {"prompt": prompt, "session_id": session_id or "", "system_prompt": system_prompt,
              "last_message_file": last_message_file}
    options: list[str] = []

    def frag(key, value):
        tpl = opts.get(key)
        if tpl and value not in (None, "", []):
            options.extend(_fill(t, {**values, "value": value}) for t in tpl)

    perm = runtime.get("permission_mode") or ""
    perm = (plat.get("permission_map") or {}).get(perm, perm)
    frag("model", runtime.get("model"))
    frag("permission_mode", perm)
    for tool in runtime.get("allowed_tools") or []:
        frag("allowed_tool", tool)
    for tool in runtime.get("disallowed_tools") or []:
        frag("disallowed_tool", tool)
    for d in add_dirs:
        frag("add_dir", d)
    frag("mcp_config", mcp_config)
    if plat.get("chain", "inject") == "inject":
        frag("system_prompt", system_prompt)

    template = plat["resume_command"] if session_id and plat.get("resume_command") else plat["command"]
    argv, placed = [], False
    for t in template:
        if t == "{options}":
            argv.extend(options)
            placed = True
        else:
            argv.append(_fill(t, values))
    if not placed:
        argv.extend(options)
    exe = shutil.which(argv[0])
    if exe:
        argv[0] = exe
    return argv


def child_env(plat: dict, run_id: str, eid: str) -> dict:
    env = {k: v for k, v in os.environ.items()
           if not any(k.startswith(p) for p in plat.get("env_unset_prefixes") or [])}
    env.update({str(k): str(v) for k, v in (plat.get("env_set") or {}).items()})   # 如代理；密钥不要写这里
    env.update({"OPC_RUN_ID": run_id, "OPC_EMPLOYEE": eid, "PYTHONIOENCODING": "utf-8"})
    return env


def parse_output(plat: dict, stdout: str, last_message_file: str) -> dict:
    """平台输出 -> {result, session_id, is_error, cost}。格式由 [platforms.x].output 声明。"""
    kind = plat.get("output", "text")
    out = {"result": "", "session_id": None, "is_error": False, "cost": None}
    if kind == "json":
        try:
            data = json.loads(stdout.strip().splitlines()[-1] if stdout.strip() else "{}")
        except ValueError:
            data = {}
        out["result"] = str(data.get(plat.get("result_field", "result")) or stdout)
        out["session_id"] = data.get(plat.get("session_id_field", "session_id"))
        out["is_error"] = bool(data.get(plat.get("error_field", "is_error")))
        out["cost"] = data.get(plat.get("cost_field", ""))
    elif kind == "jsonl":
        ev_type, key = plat.get("session_event_type", ""), plat.get("session_event_key", "")
        for line in stdout.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if isinstance(ev, dict) and ev.get("type") == ev_type and ev.get(key):
                out["session_id"] = ev[key]
        out["result"] = stdout
    else:
        out["result"] = stdout
    if last_message_file and os.path.isfile(last_message_file):
        out["result"] = Path(last_message_file).read_text(encoding="utf-8", errors="replace")
    return out


# ---------------------------------------------------------------------------
# 派活：plan（组装）→ execute（拉起 + 记录 + 回报）
# ---------------------------------------------------------------------------

def find_team(teams: dict, text: str, team: str | None = None) -> str | None:
    """团队：显式参数，或任务原话里 @T001 / @团队名（「@开发团队」可部分匹配，唯一才算）。"""
    names = [team] if team else _MENTION_RE.findall(text)
    for w in names:
        n = _norm(w)
        hits = [tid for tid, t in teams.items() if n in (_norm(tid), _norm(t["name"]))]
        hits = hits or [tid for tid, t in teams.items() if len(n) >= 2 and n in _norm(t["name"])]
        if len(hits) == 1:
            return hits[0]
        if team:
            known = "、".join(f"{k} {v['name']}" for k, v in teams.items())
            raise ValueError(f"没有团队「{team}」（可写 {known}）")
    return None


def plan_run(cid: str, text: str, to: str | None = None, project: str | None = None,
             ticket: str | None = None, team: str | None = None) -> dict:
    root = _root()
    org = org_config(root)
    ticket_dir, fm = (None, {})
    if ticket:
        ticket_dir, fm = find_ticket(cid, ticket)
        text = text or f"处理工单 {ticket}：{fm.get('title', '')}"
        to = to or (str(fm.get("owner") or "") or None)
    emps = list_employees(cid)
    teams = list_teams(cid, emps=emps)
    tid = None if to else find_team(teams, text, team)
    team_info = None
    if tid:
        t = teams[tid]
        members = [e for e in emps if e["eid"] in t["members"]]
        team_info = {"id": tid, "name": t["name"], "lead": t["lead"],
                     "members": [{"eid": e["eid"], "role": e["role"]} for e in members]}
        emp, ranked, why = find_employee(emps, text, None, pool=members)
        if emp is not None:
            why = f"团队 {tid} 内：{why}"
        elif t["lead"]:                       # 团队的活分不清给谁 / 需要多人 → 交负责人拆
            emp = next(e for e in emps if e["eid"] == t["lead"])
            why = f"派给团队 {tid}（{t['name']}），由负责人拆分协调"
            team_info["orchestrate"] = True
    else:
        emp, ranked, why = find_employee(emps, text, to)
    plan = {"cid": cid, "text": text, "ticket": ticket, "ticket_dir": ticket_dir, "team": team_info,
            "candidates": [{"eid": e["eid"], "role": e["role"], "score": s, "why": w} for s, e, w in ranked]}
    if emp is None:
        plan.update(status="need_employee", reason=why if not tid else f"团队 {tid} 没有负责人，且{why}")
        if tid and not plan["candidates"]:
            plan["candidates"] = [{"eid": m["eid"], "role": m["role"], "score": 0, "why": ["团队成员"]}
                                  for m in team_info["members"]]
        return plan
    profile = emp["profile"]
    if profile.get("error"):
        raise ValueError(f"{emp['eid']} 的 employee.toml 有误：{profile['error']}")
    proj, preason = resolve_project(profile, text, project or (str(fm.get("project") or "") or None))
    plat = platform_config(org, profile["runtime"].get("platform", ""))
    add_dirs, missing = [], []
    refs = [x for p in ([proj] if proj else profile["projects"]) for x in p["paths"]]
    refs += profile["runtime"].get("extra_dirs") or []
    refs += [f"opc://company:{cid}/skills", f"opc://company:{cid}/knowledge"]
    for ref in refs:
        try:
            d = _resolve_dir(emp["dir"], ref)
        except Exception:
            missing.append(ref)
            continue
        if os.path.isdir(d) and d not in add_dirs and not d.startswith(emp["dir"] + os.sep) and d != emp["dir"]:
            add_dirs.append(d)
        elif not os.path.isdir(d):
            missing.append(ref)
    if ticket_dir and ticket_dir not in add_dirs:
        add_dirs.append(ticket_dir)
    caps = employee_capabilities(cid, emp["dir"])
    for c in caps:                     # 团队级技能目录在公司 skills/ 之外，同样授权可读
        sd = os.path.realpath(os.path.dirname(c["dir"]))
        if c["level"].startswith("团队") and sd not in add_dirs:
            add_dirs.append(sd)
    allowed = list(profile["runtime"].get("allowed_tools") or [])
    allowed += [g for c in caps for g in c["grants"] if g not in allowed]
    denied = list(profile["runtime"].get("disallowed_tools") or [])
    denied += [d for c in caps for d in c.get("denies") or [] if d not in denied]
    allowed = [a for a in allowed if a not in denied]          # 禁止优先于任何放行
    missing_cmds = sorted({r for c in caps if c["grants"] or c["always"] for r in c["requires"] if not shutil.which(r)})
    mcp_sources = []
    if profile["runtime"].get("mcp_config"):
        mcp_sources.append(_resolve_dir(emp["dir"], profile["runtime"]["mcp_config"]))
    mcp_sources += [os.path.join(c["dir"], c["mcp"]) for c in caps if c["mcp"]]
    mcp = mcp_sources[0] if len(mcp_sources) == 1 else ""
    project_key = proj["id"] if proj else "_triage"
    session_id = get_session(emp["dir"], project_key, plat["name"]) if proj else None
    plan.update(status="ready", eid=emp["eid"], role=emp["role"], emp_dir=emp["dir"], why=why,
                project=proj, project_reason=preason, project_key=project_key, platform=plat["name"],
                session_id=session_id, add_dirs=add_dirs, missing_dirs=missing, mcp_config=mcp,
                mcp_sources=mcp_sources, allowed_tools=allowed, denied_tools=denied, missing_cmds=missing_cmds,
                capabilities=[{k: c.get(k) for k in ("name", "level", "ref", "always", "grants", "denies", "requires",
                                                     "dir", "mcp", "kind", "status", "replaced_by", "sunset")}
                              for c in caps],
                timeout_minutes=float(profile["runtime"].get("timeout_minutes") or 30))
    return plan


def employee_capabilities(cid: str, emp_dir: str, root: str | None = None) -> list[dict]:
    """员工拥有的能力包（本人 + 所在团队 + 公司技能；同名近层覆盖远层）。"""
    try:
        home = opc_resolver.load_company(cid, root).home_abs
    except Exception:
        return []
    return opc_model.employee_skills(home, emp_dir, cid)


def merged_mcp_config(plan: dict, emp_dir: str, run_id: str) -> str:
    """多个 MCP 来源（员工档案 + 能力包）合并成一份给后台会话；只有一个就直接用它。"""
    sources = [p for p in plan.get("mcp_sources") or [] if os.path.isfile(p)]
    if len(sources) <= 1:
        return sources[0] if sources else ""
    servers = {}
    for p in sources:
        servers.update((_read_json(Path(p), {}) or {}).get("mcpServers") or {})
    out = _rt_dir(emp_dir) / "runs" / f"{run_id}.mcp.json"
    _write_json(out, {"mcpServers": servers})
    return str(out)


def _new_run_id(eid: str, emp_dir: str | None = None) -> str:
    """新运行号；顺手清理该员工过期的运行记录（新活来时清旧账，不需要额外定时任务）。"""
    if emp_dir:
        try:
            prune_runs(emp_dir)
        except Exception:
            pass
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{eid}-{secrets.token_hex(2)}"


RUNS_KEEP_DAYS, RUNS_KEEP_MIN = 30, 20
_LIVE_RUN = ("running", "queued", "assigned", "busy")


def prune_runs(emp_dir: str, keep_days: float | None = None, keep_min: int = RUNS_KEEP_MIN,
               now: float | None = None) -> list[str]:
    """删除过期运行记录：超过 keep_days（opc.toml [agent_runtime].runs_keep_days，默认 30）且已结束的；
    每人至少保留最近 keep_min 条；进行中的不动。项目进展另存 progress.json，不受影响。返回删掉的 run_id。"""
    if keep_days is None:
        try:
            keep_days = float(org_config().get("runs_keep_days", RUNS_KEEP_DAYS))
        except Exception:
            keep_days = RUNS_KEEP_DAYS
    if keep_days <= 0:
        return []
    d = _rt_dir(emp_dir) / "runs"
    files = sorted(d.glob("*.json"), reverse=True) if d.is_dir() else []
    cutoff, gone = (now or time.time()) - keep_days * 86400, []
    for p in files[keep_min:]:
        rec = _read_json(p, None)
        if isinstance(rec, dict) and rec.get("status") in _LIVE_RUN:
            continue
        if p.stat().st_mtime < cutoff:
            p.unlink(missing_ok=True)
            gone.append(p.stem)
    return gone


def _run_path(emp_dir: str, run_id: str) -> Path:
    return _rt_dir(emp_dir) / "runs" / f"{run_id}.json"


def execute(plan: dict, run_id: str, wait_lock: float = 5.0) -> dict:
    """拉起员工会话并等待结束；全程写运行记录。返回最终记录。"""
    root = _root()
    org = org_config(root)
    emp = next(e for e in list_employees(plan["cid"]) if e["eid"] == plan["eid"])
    profile = emp["profile"]
    plat = platform_config(org, plan["platform"])
    rec_path = _run_path(emp["dir"], run_id)
    record = _read_json(rec_path, {}) or {k: plan.get(k) for k in (
        "cid", "eid", "role", "text", "ticket", "platform", "project_key", "project_reason")}
    record.update(run_id=run_id, status="running", started_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
                  pid=os.getpid(), project=(plan["project"] or {}).get("id"))
    _write_json(rec_path, record)
    lock_target = _rt_dir(emp["dir"]) / f"project-{plan['project_key']}"
    try:
        with opc_model.file_lock(lock_target, timeout=wait_lock):
            chain = []
            if plat.get("chain", "inject") == "inject":
                try:
                    chain = opc_resolver._agent_chain_docs(emp["dir"], root)
                except Exception as exc:
                    record["chain_error"] = str(exc)
            system, prompt = build_prompts(run_id, emp, profile, plan["text"], plan["project"],
                                           plan["project_reason"], plan["ticket_dir"], chain,
                                           caps=plan.get("capabilities"), missing_cmds=plan.get("missing_cmds"),
                                           team=plan.get("team"))
            session_id = get_session(emp["dir"], plan["project_key"], plat["name"]) if plan["project"] else None
            outcome = _launch(plat, emp, profile, plan, run_id, prompt, system, session_id)
            if session_id and outcome["exit_code"] != 0 and not outcome.get("timed_out"):
                record["resume_failed"] = session_id          # 会话过期/被删：开新会话重试一次
                outcome = _launch(plat, emp, profile, plan, run_id, prompt, system, None)
    except TimeoutError:
        record.update(status="busy", finished_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
                      summary=f"{plan['eid']} 正在处理项目 {plan['project_key']} 的另一项任务，请稍后再派或改派")
        _write_json(rec_path, record)
        return record
    report = parse_report(outcome["result"])
    known = {p["id"] for p in profile["projects"]}
    final_project = report.get("project") if report.get("project") in known else (plan["project"] or {}).get("id")
    if outcome["session_id"] and outcome["exit_code"] == 0 and not outcome["is_error"]:   # 失败会话不续接
        save_session(emp["dir"], final_project or "_general", plat["name"], outcome["session_id"], run_id)
    result_md = rec_path.with_suffix(".md")
    opc_model.atomic_write(str(result_md), outcome["result"] or outcome["stderr_tail"] or "")
    if outcome.get("timed_out"):
        status = "timeout"
    elif outcome["exit_code"] != 0 or outcome["is_error"]:
        status = "failed"
    else:
        status = report.get("status", "unreported")
    record.update(status=status, finished_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
                  exit_code=outcome["exit_code"], session_id=outcome["session_id"], project=final_project,
                  report=report, summary=report.get("summary") or _first_line(outcome["result"] or outcome["stderr_tail"]),
                  cost=outcome["cost"], result_file=str(result_md), stderr_tail=outcome["stderr_tail"],
                  argv_preview=outcome["argv_preview"])
    _write_json(rec_path, record)
    if final_project and status not in ("failed", "timeout"):
        save_progress(emp["dir"], final_project, record)
    _notify_done(org, record)
    return record


def _first_line(text: str) -> str:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()[:160]
    return ""


def _launch(plat, emp, profile, plan, run_id, prompt, system, session_id) -> dict:
    last_msg = str(_rt_dir(emp["dir"]) / "runs" / f"{run_id}.last.txt")
    runtime = {**profile["runtime"], "allowed_tools": plan.get("allowed_tools", profile["runtime"].get("allowed_tools")),
               "disallowed_tools": plan.get("denied_tools", profile["runtime"].get("disallowed_tools"))}
    argv = build_argv(plat, prompt=prompt, system_prompt=system, session_id=session_id,
                      runtime=runtime, add_dirs=plan["add_dirs"],
                      mcp_config=merged_mcp_config(plan, emp["dir"], run_id), last_message_file=last_msg)
    preview = [a if a not in (prompt, system) else f"<{len(a)} chars>" for a in argv]
    timeout = max(60.0, plan["timeout_minutes"] * 60)
    try:
        r = subprocess.run(argv, cwd=emp["dir"], env=child_env(plat, run_id, emp["eid"]),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        rc, stdout, stderr, timed_out = r.returncode, r.stdout, r.stderr, False
    except subprocess.TimeoutExpired as exc:
        rc, timed_out = -1, True
        stdout = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace")
        stderr = f"超时（{plan['timeout_minutes']} 分钟）已终止"
    except OSError as exc:
        rc, stdout, stderr, timed_out = -1, "", f"无法启动平台命令 {argv[0]}：{exc}", False
    parsed = parse_output(plat, stdout, last_msg)
    return {**parsed, "exit_code": rc, "timed_out": timed_out,
            "stderr_tail": "\n".join((stderr or "").strip().splitlines()[-15:]), "argv_preview": preview}


def _notify_done(org: dict, record: dict) -> None:
    if not org.get("notify", True):
        return
    try:
        import opc_patrol
        opc_patrol.send_notification(f"OPC {record['eid']} {record['status']}",
                                     (record.get("summary") or record.get("text") or "")[:180])
    except Exception:
        pass        # 通知是增益不是依赖（P11）


def detach(plan: dict) -> str:
    """后台受理：先落「queued」记录，再拉起脱离当前会话的 worker 进程（三平台）。"""
    run_id = _new_run_id(plan["eid"], plan["emp_dir"])
    rec_path = _run_path(plan["emp_dir"], run_id)
    _write_json(rec_path, {**{k: plan.get(k) for k in ("cid", "eid", "role", "text", "ticket", "platform",
                                                       "project_key", "project_reason")},
                           "run_id": run_id, "status": "queued", "plan": plan,
                           "queued_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    log = open(rec_path.with_suffix(".log"), "ab")
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": log, "cwd": _root()}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = (getattr(subprocess, "DETACHED_PROCESS", 0x8)
                                   | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
                                   | getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen([sys.executable, os.path.abspath(__file__), "--_worker", str(rec_path)], **kwargs)
    log.close()
    return run_id


# ---------------------------------------------------------------------------
# 宿主子代理模式（默认）：OPC 出「员工工牌」，可视化 Agent 用自己的子代理能力执行
# —— 不另起 CLI 进程：沿用宿主 App 的登录/网络/界面，员工干活在聊天里就是一张子任务卡
# ---------------------------------------------------------------------------

def build_brief(plan: dict, run_id: str) -> str:
    emp = next(e for e in list_employees(plan["cid"]) if e["eid"] == plan["eid"])
    profile = emp["profile"]
    root = _root()
    try:
        chain = [p for _u, p, _t in opc_resolver._agent_chain_docs(emp["dir"], root)]
    except Exception:
        chain = []
    system, prompt = build_prompts(run_id, emp, profile, plan["text"], plan["project"], plan["project_reason"],
                                   plan["ticket_dir"], [], where="以子代理身份接手（工位见下）",
                                   caps=plan.get("capabilities"), missing_cmds=plan.get("missing_cmds"),
                                           team=plan.get("team"))
    allowed = plan.get("allowed_tools", profile["runtime"].get("allowed_tools")) or []
    tools = "、".join(allowed) or "只读（Read/Grep/Glob）"
    lines = [f"# 员工工牌 · {emp['eid']} {emp['role']} · run {run_id}",
             "", "## 工位",
             f"- 工位目录：{emp['dir']}（相对路径一律以它为准；读写用绝对路径）",
             f"- 开工先读：{emp['dir']}/AGENTS.md → workflow.md → memory/MEMORY.md；技能先查 skills/INDEX.md，命中触发词再读全文",
             f"- 上级规范（需要时读）：{'；'.join(chain) or '无'}"]
    for d in plan["add_dirs"]:
        lines.append(f"- 授权资料目录：{d}")
    if plan.get("mcp_sources"):
        lines.append("- 工具服务（MCP）：" + "、".join(plan["mcp_sources"])
                     + "——宿主没挂载这些服务时，相关操作写进回报请示（可改用 mode=background 由员工自己的会话挂载）")
    if not any(t.split("(")[0] in ("Bash", "Shell") for t in allowed):
        tools += "；**不得执行任何命令行**（列目录、看文件也用 Read/Glob/Grep，不用 ls/cat/head）"
    elif not any(t in ("Bash", "Shell") for t in allowed):
        tools += "；命令行只限括号内列出的命令前缀"
    lines += [f"- 允许的操作：{tools}；不在其内的操作不要做，写进回报请示。"
              "子代理模式下这是你的职业纪律（宿主不一定替你拦），越权即事故",
              "", "## 任务", prompt, "", "## 规则", system]
    return "\n".join(lines)


def assign_subagent(plan: dict) -> tuple[str, str]:
    run_id = _new_run_id(plan["eid"], plan["emp_dir"])
    _write_json(_run_path(plan["emp_dir"], run_id), {
        **{k: plan.get(k) for k in ("cid", "eid", "role", "text", "ticket", "project_key", "project_reason")},
        "run_id": run_id, "mode": "subagent", "status": "assigned",
        "project": (plan["project"] or {}).get("id"), "assigned_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    return run_id, build_brief(plan, run_id)


def find_run(cid: str, run_id: str) -> tuple[dict, Path, dict] | None:
    for e in list_employees(cid):
        d = Path(e["dir"]) / RUNTIME_DIRNAME / "runs"
        for p in sorted(d.glob(f"{run_id}*.json")) if d.is_dir() else []:
            rec = _read_json(p, None)
            if isinstance(rec, dict) and rec.get("run_id"):
                return rec, p, e
    return None


def submit_report(cid: str, run_id: str | None, text: str, employee: str | None = None,
                  project: str | None = None) -> dict:
    """收员工回报：解析回报块、落运行记录、记项目进展（下次同项目自动带上）。
    没有 run_id = 用户直接找员工单聊：按员工建一条 direct 记录，进展与派活共用一本账。"""
    if run_id:
        hit = find_run(cid, run_id)
        if not hit:
            raise ValueError(f"没有运行记录 {run_id}")
        rec, path, emp = hit
    else:
        if not employee:
            raise ValueError("单聊记进展需要员工（在员工工位开的会话会自动带上）")
        emp = match_employee(list_employees(cid), employee)
        if emp is None:
            raise ValueError(f"花名册里没有「{employee}」")
        run_id = _new_run_id(emp["eid"], emp["dir"])
        path = _run_path(emp["dir"], run_id)
        rec = {"cid": cid, "eid": emp["eid"], "role": emp["role"], "run_id": run_id, "mode": "direct",
               "text": "（用户直接单聊）", "project": project}
    report = parse_report(text)
    if not report:                      # 子代理没按格式回报：整段当结论收下，不丢信息
        report = {"status": "unreported", "summary": _first_line(text), "deliverables": [], "questions": []}
    known = {p["id"] for p in emp["profile"]["projects"]}
    project = report.get("project") if report.get("project") in known else rec.get("project")
    opc_model.atomic_write(str(path.with_suffix(".md")), text or "")
    rec.update(status=report["status"], report=report, project=project, summary=report.get("summary") or "",
               finished_at=time.strftime("%Y-%m-%dT%H:%M:%S"), result_file=str(path.with_suffix(".md")))
    if project:
        save_progress(emp["dir"], project, rec)
    try:
        wid = log_small_job(emp, rec)
        if wid:
            rec["worklog"] = wid
    except Exception as exc:              # 记账失败不丢回报：写进记录，巡检/看板会发现
        rec["worklog_error"] = str(exc)
    _write_json(path, rec)
    return rec


_WL_STATUS = {"done": "已完成", "need_input": "进行中", "blocked": "进行中"}


def log_small_job(emp: dict, rec: dict) -> str:
    """任务分级 L1（直聊/派活小活、无工单、产出了文件）：机器替员工写 worklog 一行 -> wid。
    L0（没产出文件）不记账；L2（有工单）由员工按 worklog-discipline 全套记，机器不插手防重复。"""
    report = rec.get("report") or {}
    dels = [str(d).strip() for d in report.get("deliverables") or [] if str(d).strip()]
    if rec.get("ticket") or not dels:
        return ""
    import opc_session
    deliverable = ""
    for d in dels:
        cand = d.split("（")[0].split(" ")[0].strip("`")
        p = Path(cand) if os.path.isabs(cand) else Path(emp["dir"]) / cand
        if cand and p.exists():
            deliverable = os.path.relpath(p, emp["dir"]).replace(os.sep, "/")
            break
    proj = next((p for p in emp["profile"]["projects"] if p["id"] == rec.get("project")), None)
    title = (report.get("summary") or rec.get("summary") or rec.get("text") or "直聊小活").strip()
    return opc_session.append_worklog(emp["dir"], {
        "title": _first_line(title)[:80], "status": _WL_STATUS.get(report.get("status"), "进行中"),
        "type": "直聊", "project": (proj or {}).get("opc_project") or "", "deliverable": deliverable,
        "note": ("交付：" + "；".join(dels[:3]))[:200] if not deliverable or len(dels) > 1 else ""})


def _worker(rec_path: str) -> int:
    rec = _read_json(Path(rec_path), {})
    plan = rec.get("plan")
    if not plan:
        return EXIT_FAIL
    final = execute(plan, rec["run_id"], wait_lock=30 * 60)    # 后台任务排队等同项目上一单结束
    return EXIT_OK if final["status"] in ("done", "need_input", "blocked") else EXIT_FAIL


# ---------------------------------------------------------------------------
# 查看：运行记录
# ---------------------------------------------------------------------------

def all_runs(cid: str) -> list[dict]:
    runs = []
    for e in list_employees(cid):
        d = Path(e["dir"]) / RUNTIME_DIRNAME / "runs"
        for p in d.glob("*.json") if d.is_dir() else []:
            rec = _read_json(p, None)
            if isinstance(rec, dict) and rec.get("run_id"):
                runs.append(rec)
    return sorted(runs, key=lambda r: r["run_id"], reverse=True)


def format_record(rec: dict, full: bool = False) -> str:
    rep = rec.get("report") or {}
    head = (f"[{rec.get('status')}] {rec['run_id']}  {rec.get('eid')} {rec.get('role') or ''}"
            f"  项目={rec.get('project') or rec.get('project_key') or '-'}")
    lines = [head, f"  任务：{(rec.get('text') or '')[:120]}"]
    if rec.get("summary"):
        lines.append(f"  结论：{rec['summary']}")
    if full:
        for d in rep.get("deliverables") or []:
            lines.append(f"  交付：{d}")
        for q in rep.get("questions") or []:
            lines.append(f"  待你回答：{q}")
        for f in rep.get("findings") or []:
            lines.append(f"  顺带发现：{f}")
        if rec.get("result_file"):
            lines.append(f"  全文：{rec['result_file']}")
        if rec.get("status") in ("failed", "timeout") and rec.get("stderr_tail"):
            lines.append("  错误：" + rec["stderr_tail"].replace("\n", "\n        "))
        if rec.get("session_id") and rec.get("status") not in ("failed", "timeout"):
            lines.append(f"  会话：{rec['session_id']}（同项目下次自动续接）")
    return "\n".join(lines)


def print_plan(plan: dict) -> None:
    if plan["status"] != "ready":
        print(f"[ask] 需要你来定找谁：{plan['reason']}")
        for c in plan["candidates"]:
            print(f"  - {c['eid']} {c['role']}（得分 {c['score']}：{'；'.join(c['why'])}）")
        print("  → 用 --to <员工ID> 或在任务里 @员工ID 指定")
        return
    proj = plan["project"]
    print(f"[ask] 派给 {plan['eid']} {plan['role']}（{plan['why']}）")
    print(f"  项目：{(proj['name'] + '（' + proj['id'] + '）') if proj else '由员工自己判断'}  ← {plan['project_reason']}")
    print(f"  平台：{plan['platform']}  会话：{'续接 ' + plan['session_id'] if plan['session_id'] else '新开'}")
    print(f"  工位：{plan['emp_dir']}")
    for d in plan["add_dirs"]:
        print(f"  授权目录：{d}")
    for m in plan["missing_dirs"]:
        print(f"  [警告] 资料目录不存在：{m}")
    caps = plan.get("capabilities") or []
    must = [c["name"] for c in caps if c["always"]]
    print(f"  能力：{len(caps)} 项技能（本人/团队/公司）" + (f"；必守：{'、'.join(must)}" if must else "")
          + f"；放行工具：{'、'.join(plan.get('allowed_tools') or []) or '只读'}")
    for m in plan.get("missing_cmds") or []:
        print(f"  [警告] 能力包依赖的本机命令未安装：{m}")


# ---------------------------------------------------------------------------
# 自测（假平台：一个打印 JSON 的 python 脚本，三平台可跑，不碰真实 CLI）
# ---------------------------------------------------------------------------

def selftest() -> int:
    import tempfile
    ok = True

    def check(name, cond):
        nonlocal ok
        print(f"  [{'✓' if cond else '✗'}] {name}")
        ok = ok and bool(cond)

    print("[ask] 自测")
    rep = parse_report("blah\n<<<OPC-REPORT\nstatus: need_input\nproject: mail\nsummary: 需要确认\n  继续\n"
                       "deliverables:\n- a.md\n- b.md\nquestions:\n- 选 A 还是 B？\nOPC-REPORT>>>\n")
    check("回报块：字段/列表/多行摘要", rep["status"] == "need_input" and rep["project"] == "mail"
          and rep["deliverables"] == ["a.md", "b.md"] and rep["questions"] == ["选 A 还是 B？"]
          and rep["summary"] == "需要确认 继续")
    check("回报块：缺失 → 空", parse_report("no report") == {})
    check("回报块：非法状态 → unreported",
          parse_report("<<<OPC-REPORT\nstatus: maybe\nOPC-REPORT>>>")["status"] == "unreported")

    mail = {"id": "mail", "name": "邮件系统", "aliases": ["邮件", "Mailcow", "域名"], "paths": [], "opc_project": "", "notes": ""}
    oa = {"id": "oa", "name": "OA系统", "aliases": ["OA", "勾股"], "paths": [], "opc_project": "", "notes": ""}
    prof = {"projects": [mail, oa], "runtime": dict(DEFAULT_RUNTIME)}
    check("项目：别名命中唯一", resolve_project(prof, "把邮件域名切换的进展更新一下")[0] is mail)
    check("项目：命中多个且持平 → 员工自判", resolve_project(prof, "OA 和 邮件 都看看")[0] is None)
    check("项目：点名", resolve_project(prof, "随便", "oa")[0] is oa)
    check("项目：唯一项目兜底", resolve_project({"projects": [oa]}, "帮我看下")[0] is oa)

    emps = [
        {"eid": "E0000", "role": "总管", "status": "在职", "note": "调度", "dir": "", "profile": {"projects": []}},
        {"eid": "E0012", "role": "OA与邮件系统专员", "status": "在职", "note": "专责 OA 与邮件系统", "dir": "", "profile": prof},
        {"eid": "E0014", "role": "IT运维", "status": "在职", "note": "专责IT运维 服务器", "dir": "", "profile": {"projects": []}},
    ]
    check("找人：别名+职责 → E0012", find_employee(emps, "Mailcow 邮件收不到了")[0]["eid"] == "E0012")
    check("找人：@岗位名", find_employee(emps, "@IT运维 看下服务器")[0]["eid"] == "E0014")
    check("找人：无匹配 → 交人定", find_employee(emps, "写一首诗")[0] is None)
    check("找人：弱信号不自动派", find_employee(emps, "看看系统怎么样")[0] is None)

    closed = {**oa, "status": "closed"}
    check("项目生命周期：已结项不按别名自动路由、点名仍可查",
          resolve_project({"projects": [closed]}, "OA 看下")[0] is None
          and resolve_project({"projects": [closed]}, "x", "oa")[0] is closed
          and score_employee({"role": "", "note": "", "profile": {"projects": [closed]}}, "OA 勾股")[0] == 0)
    teams = {"T001": {"name": "AI开发团队", "lead": "E0012", "members": []},
             "T002": {"name": "内容创作团队", "lead": "", "members": []}}
    check("团队：@ID / @团队名部分匹配 / 无点名", find_team(teams, "@T001 做个页面") == "T001"
          and find_team(teams, "@内容创作 写稿") == "T002" and find_team(teams, "写一首诗") is None)
    try:
        find_team(teams, "x", "T009")
        bad_team = False
    except ValueError as exc:
        bad_team = "T001 AI开发团队" in str(exc)
    check("团队：点名不存在的团队报出可选项", bad_team)
    check("团队：限定成员池只在池内找人",
          find_employee(emps, "Mailcow 邮件收不到了", pool=[emps[2]])[0] is None)

    with tempfile.TemporaryDirectory(prefix="opc_prune_") as tmp:    # 运行记录保留：过期且已结束的才清，每人至少留 N 条
        runs = Path(tmp) / RUNTIME_DIRNAME / "runs"
        runs.mkdir(parents=True)
        for i in range(26):
            f = runs / f"2026{i:02d}-E1.json"
            f.write_text(json.dumps({"run_id": f.stem, "status": "running" if i == 0 else "done"}), encoding="utf-8")
            os.utime(f, (1_000_000, 1_000_000))
        gone = prune_runs(tmp, keep_days=30, keep_min=20, now=1_000_000 + 40 * 86400)
        check("运行记录：过期已结束的清掉、最近 N 条与进行中的保留",
              len(gone) == 5 and (runs / "202600-E1.json").is_file() and len(list(runs.glob("*.json"))) == 21)
        check("运行记录：没过期不清", prune_runs(tmp, keep_days=30, keep_min=0, now=1_000_000 + 86400) == [])
    with tempfile.TemporaryDirectory(prefix="opc_direct_") as tmp:   # 单聊记进展：不带 run_id，与派活共用一本账
        real = globals()["list_employees"]
        globals()["list_employees"] = lambda cid, root=None: [
            {"eid": "E0012", "role": "OA与邮件系统专员", "dir": tmp, "profile": prof}]
        try:
            rec = submit_report("C9", None, "<<<OPC-REPORT\nstatus: done\nproject: oa\nsummary: 补了 OA 导航\nOPC-REPORT>>>",
                                employee="OA与邮件")
        finally:
            globals()["list_employees"] = real
        check("单聊收工：建 direct 记录 + 记项目进展（下次派活接得上）",
              rec["mode"] == "direct" and rec["project"] == "oa" and last_progress(tmp, "oa").get("summary") == "补了 OA 导航")
        check("任务分级 L0：没产出文件不记 worklog", "worklog" not in rec and not (Path(tmp) / "workspace" / "worklog.md").exists())
        (Path(tmp) / "导航.md").write_text("x", encoding="utf-8")
        globals()["list_employees"] = lambda cid, root=None: [
            {"eid": "E0012", "role": "OA与邮件系统专员", "dir": tmp, "profile": prof}]
        try:
            rec2 = submit_report("C9", None, "<<<OPC-REPORT\nstatus: done\nproject: oa\nsummary: 写好 OA 导航\n"
                                 "deliverables:\n- 导航.md\nOPC-REPORT>>>", employee="E0012")
        finally:
            globals()["list_employees"] = real
        wl = (Path(tmp) / "workspace" / "worklog.md").read_text(encoding="utf-8")
        check("任务分级 L1：产出文件 → 机器记 worklog 一行（已完成、挂交付物）",
              rec2.get("worklog", "").startswith("W-") and "status: 已完成" in wl and "deliverable: 导航.md" in wl
              and "type: 直聊" in wl)

    plat = {"name": "fake", "command": ["x", "-p", "{prompt}", "{options}"],
            "resume_command": ["x", "-p", "{prompt}", "--resume", "{session_id}", "{options}"],
            "options": {"add_dir": ["--add-dir", "{value}"], "allowed_tool": ["--allowedTools", "{value}"],
                        "permission_mode": ["--permission-mode", "{value}"], "system_prompt": ["--sys", "{value}"]},
            "permission_map": {"default": "dontAsk"}}
    argv = build_argv(plat, prompt="P", system_prompt="S", session_id="sid1",
                      runtime={**DEFAULT_RUNTIME, "allowed_tools": ["Read", "Edit"]},
                      add_dirs=["/a", "/b"], mcp_config="", last_message_file="")
    check("命令行：续接模板+选项+权限映射", argv[1:] == ["-p", "P", "--resume", "sid1", "--permission-mode", "dontAsk",
                                              "--allowedTools", "Read", "--allowedTools", "Edit",
                                              "--add-dir", "/a", "--add-dir", "/b", "--sys", "S"])
    check("命令行：无会话走新开模板", "--resume" not in build_argv(plat, prompt="P", system_prompt="S", session_id=None,
                                                          runtime=dict(DEFAULT_RUNTIME), add_dirs=[], mcp_config="",
                                                          last_message_file=""))
    os.environ["OPC_SELFTEST_HOST_VAR"] = "1"
    env = child_env({"env_unset_prefixes": ["OPC_SELFTEST_"], "env_set": {"HTTPS_PROXY": "http://p:1"}}, "r1", "E1")
    os.environ.pop("OPC_SELFTEST_HOST_VAR", None)
    check("环境：剥离宿主变量 + 补设平台变量", "OPC_SELFTEST_HOST_VAR" not in env and env["OPC_RUN_ID"] == "r1"
          and env["HTTPS_PROXY"] == "http://p:1")

    with tempfile.TemporaryDirectory(prefix="opc_ask_") as tmp:
        fake = Path(tmp) / "fake_cli.py"
        fake.write_text(
            "import json,os,sys\n"
            "a=sys.argv[1:]\n"
            "sid=a[a.index('--resume')+1] if '--resume' in a else 'sess-new'\n"
            "if sid=='sess-gone': print(json.dumps({'is_error':True,'result':'no session'})); sys.exit(1)\n"
            "body='cwd='+os.path.basename(os.getcwd())+' run='+os.environ['OPC_RUN_ID']\n"
            "rep='\\n<<<OPC-REPORT\\nstatus: done\\nproject: mail\\nsummary: '+body+'\\nOPC-REPORT>>>'\n"
            "print(json.dumps({'result':'ok'+rep,'session_id':sid,'is_error':False,'total_cost_usd':0.01}))\n",
            encoding="utf-8")
        emp_dir = Path(tmp) / "E0012-x"
        emp_dir.mkdir()
        plat2 = {"name": "fake", "command": [sys.executable, str(fake), "{options}"],
                 "resume_command": [sys.executable, str(fake), "--resume", "{session_id}", "{options}"],
                 "output": "json", "cost_field": "total_cost_usd", "chain": "native"}
        emp = {"eid": "E0012", "role": "专员", "dir": str(emp_dir), "profile": prof}
        plan = {"add_dirs": [], "mcp_config": "", "timeout_minutes": 1, "project": None, "project_key": "_triage"}
        out = _launch(plat2, emp, prof, plan, "r-1", "P", "S", None)
        rep = parse_report(out["result"])
        check("拉起：在员工工位运行 + 回报回传", out["exit_code"] == 0 and "cwd=E0012-x" in rep.get("summary", "")
              and "run=r-1" in rep["summary"] and out["session_id"] == "sess-new" and out["cost"] == 0.01)
        save_session(str(emp_dir), "mail", "fake", out["session_id"], "r-1")
        check("续接：员工×项目 记住会话", get_session(str(emp_dir), "mail", "fake") == "sess-new"
              and get_session(str(emp_dir), "mail", "other") is None)
        gone = _launch(plat2, emp, prof, plan, "r-2", "P", "S", "sess-gone")
        check("续接：会话失效返回失败（execute 会开新会话重试）", gone["exit_code"] == 1 and gone["is_error"])
        check("机器态目录在员工工位且可被 gitignore", (emp_dir / RUNTIME_DIRNAME / "sessions.json").is_file())
        rec = {"run_id": "r-9", "finished_at": "t", "status": "need_input", "text": "域名切换",
               "summary": "等 DNS", "report": {"questions": ["何时切？"]}}
        save_progress(str(emp_dir), "mail", rec)
        sysm, pr = build_prompts("r-10", emp, prof, "继续", mail, "点名", None, [], where="X")
        check("进展：同项目下次自动带上上次结论与待答问题", "【上次在这个项目】" in pr and "等 DNS" in pr
              and "何时切？" in pr and "运行时X" in sysm)
    check(".opc-runtime 不进全文扫描面", RUNTIME_DIRNAME in opc_resolver.NON_DOC_DIRS)

    rep = parse_report("<<<OPC-REPORT\nstatus: done\nfindings:\n- [需拍板] 证书 1/6 到期\n- [已处理] 导航补全\nOPC-REPORT>>>")
    check("回报块：findings 列表", rep["findings"] == ["[需拍板] 证书 1/6 到期", "[已处理] 导航补全"])

    with tempfile.TemporaryDirectory(prefix="opc_caps_") as tmp:     # 能力包：公司/团队/本人三层下发
        co = Path(tmp)

        def skill(layer, name, extra=""):
            d = co / layer / "skills" / name
            d.mkdir(parents=True, exist_ok=True)
            (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {name}。\ntriggers: [{name}]\n{extra}---\n正文\n",
                                        encoding="utf-8")
            return d
        (co / "E0000").mkdir()
        (co / "E0000" / "roster.md").write_text(
            "| 员工 ID | 路径 | 岗位 | 状态 | 团队 | 角色 | 备注 |\n|---|---|---|---|---|---|---|\n"
            "| E0001 | E0001/ | 分析 | 在职 | T001 | 成员 | x |\n| E0002 | E0002/ | 运维 | 在职 | - | - | y |\n",
            encoding="utf-8")
        (co / "E0001").mkdir()
        (co / "E0002").mkdir()
        skill(".", "pm-flow", "always: true\n")
        skill(".", "shared", "summary: 公司版\n")
        skill(".", "tips", "summary: 公司方法\nkind: method\n")
        skill(".", "tips2", "summary: 公司方法2\nkind: method\n")
        skill(".", "old-way", "status: deprecated\nreplaced_by: new-way\n")
        skill(".", "gone", "status: archived\n")
        skill("T001-开发", "team-draft", "status: draft\n")
        skill(".", "no-shell", 'denies: ["Bash(rm:*)"]\n')
        d = skill("T001-开发", "dingtalk", 'grants: ["Bash(dws:*)"]\nrequires: [opc-no-such-cmd]\nmcp: mcp.json\n')
        (d / "mcp.json").write_text('{"mcpServers": {"pm": {"command": "pm"}}}', encoding="utf-8")
        skill("E0001", "shared", "summary: 本人版\n")
        skill("E0001", "tips", "summary: 本人方法\nderived_from: opc://company:C009/skill/tips@1.0\n")
        skill("E0001", "tips2", "summary: 本人方法2\n")
        caps, conflicts = opc_model.resolve_employee_skills(co, co / "E0001", "C009")
        by = {c["name"]: c for c in caps}
        check("能力包：本人 + 所在团队 + 公司三层都拿到",
              {"pm-flow", "shared", "dingtalk", "tips", "no-shell"} <= set(by))
        check("冲突：上层规矩同名 → 上层生效、下层被拦并报冲突",
              by["shared"]["summary"] == "公司版" and any(c["name"] == "shared" and c["type"] == "blocked" for c in conflicts))
        check("冲突：方法类同名 → 近层生效；写了 derived_from 不报",
              by["tips"]["summary"] == "本人方法" and not any(c["name"] == "tips" for c in conflicts))
        check("冲突：方法类覆盖没写 derived_from → 报 undeclared",
              by["tips2"]["summary"] == "本人方法2" and any(c["name"] == "tips2" and c["type"] == "undeclared" for c in conflicts))
        check("生命周期：归档不加载、上层草稿不下发、弃用照常加载并带替代品",
              "gone" not in by and "team-draft" not in by and by["old-way"]["replaced_by"] == "new-way")
        lines_dep = "\n".join(capability_lines(caps, []))
        check("禁止优先 + 弃用提醒写进任务说明", "Bash(rm:*)" in lines_dep and "改用 new-way" in lines_dep)
        check("能力包：团队级用团队 opc:// 引用",
              by["dingtalk"]["ref"] == "opc://company:C009/team/T001/skills/dingtalk/SKILL.md")
        check("能力包：不在团队的员工拿不到团队能力",
              "dingtalk" not in {c["name"] for c in opc_model.employee_skills(co, co / "E0002", "C009")})
        lines = "\n".join(capability_lines(caps, ["opc-no-such-cmd"]))
        check("能力包：必守规矩/工具来源/缺失依赖写进任务说明",
              "【必守规矩】" in lines and "pm-flow" in lines and "Bash(dws:*)（来自 dingtalk·团队 T001" in lines
              and "opc-no-such-cmd" in lines)
        emp_dir = co / "E0001"
        (emp_dir / "own.json").write_text('{"mcpServers": {"own": {"command": "o"}}}', encoding="utf-8")
        merged = merged_mcp_config({"mcp_sources": [str(emp_dir / "own.json"), str(d / "mcp.json")]}, str(emp_dir), "r-m")
        check("能力包：多个 MCP 来源合并给后台会话",
              set(json.loads(Path(merged).read_text(encoding="utf-8"))["mcpServers"]) == {"own", "pm"})
    print("自测全部通过 ✓" if ok else "自测有失败 ✗")
    return EXIT_OK if ok else EXIT_FAIL


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    opc_runtime.configure_output()
    ap = argparse.ArgumentParser(description="OPC 员工运行时：一句话把任务交给员工")
    ap.add_argument("text", nargs="?", default="", help="任务（可含 @员工ID 或 @岗位名）")
    ap.add_argument("--company", default="C001")
    ap.add_argument("--to", help="指定员工（员工 ID 或岗位名）")
    ap.add_argument("--project", help="指定项目（员工项目台账 id/名称）")
    ap.add_argument("--ticket", help="关联工单（未指定员工时派给工单 owner）")
    ap.add_argument("--wait", action="store_true", help="前台等员工干完再返回（默认后台受理立即返回）")
    ap.add_argument("--plan", action="store_true", help="只显示派给谁/哪个项目/授权目录，不拉起")
    ap.add_argument("--status", nargs="?", const="", default=None, metavar="RUN_ID", help="查看运行记录")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--_worker", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if a._worker:
        return _worker(a._worker)
    if a.status is not None:
        runs = all_runs(a.company)
        if a.status:
            hit = [r for r in runs if r["run_id"].startswith(a.status)]
            if not hit:
                print(f"[ask] 没有运行记录 {a.status}")
                return EXIT_FAIL
            print(format_record(hit[0], full=True))
        else:
            print("\n".join(format_record(r) for r in runs[:15]) or "[ask] 暂无运行记录")
        return EXIT_OK
    if not a.text and not a.ticket:
        ap.error("需要任务文本或 --ticket")
    try:
        plan = plan_run(a.company, a.text, a.to, a.project, a.ticket)
    except (ValueError, FileNotFoundError) as exc:
        print(f"[ask] {exc}")
        return EXIT_FAIL
    print_plan(plan)
    if plan["status"] != "ready":
        return EXIT_AMBIGUOUS
    if a.plan:
        return EXIT_OK
    if not a.wait:
        run_id = detach(plan)
        print(f"[ask] 已受理：{run_id}（后台运行，完成后系统通知）")
        print(f"  查看：python opc_ask.py --company {a.company} --status {run_id}")
        return EXIT_OK
    run_id = _new_run_id(plan["eid"], plan["emp_dir"])
    print(f"[ask] {plan['eid']} 开工：{run_id}（前台等待，最长 {plan['timeout_minutes']:g} 分钟）", flush=True)
    rec = execute(plan, run_id)
    print(format_record(rec, full=True))
    return EXIT_OK if rec["status"] in ("done", "need_input", "blocked") else EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
