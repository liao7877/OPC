#!/usr/bin/env python3
"""OPC 会话仪式（开工 / 收工）：机械动作由平台钩子完成，LLM 只读一段开工简报。

原来每位员工开工要自己走 8~12 次工具调用（建工位卡、扫分身、查漏接单、刷看板、扫知识库、
写 worklog 开工条目），收工靠自觉翻卡。这些都是记账，不是判断，交给机器：

  start  （SessionStart 钩子，随开工门禁一起跑）
    · 静默建工位卡（带平台会话号；resume/compact 复用同一张，不重复建）
    · 列出同员工其他「工作中」的卡（并发提示）与超过 24 小时的遗留卡
    · 漏接工单代认领：owner=自己、backlog、worklog 无条目 → 机器写「计划中」条目 + messages 回执
      （认领 = 登记，不是开工；priority 高的在简报里置顶，由员工按 ticket-system 决定开工）
    · 知识库待整理文件计数；OPC 服务没跑时后台刷新一次看板
    · 输出 ≤15 行开工简报
  finish （SessionEnd 钩子；无钩子平台由下次开工的遗留卡检查兜底）
    · 关本会话工位卡；memory/inbox 分片未合并 → 卡上标注，下次开工简报提醒

任务分级（L0/L1/L2，判据见 worklog-discipline）：L0 问答不记账；L1 直聊小活产出文件 → 员工收工
opc_report 时机器写 worklog 一行（opc_ask.submit_report）；L2 工单任务照全套。
人类在环（P28/P29）：机器只登记与提醒，不替员工决定开工、不改工单状态。
"""
from __future__ import annotations

import opc_runtime

opc_runtime.ensure_supported()

import datetime  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import secrets  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402
from pathlib import Path  # noqa: E402

import opc_model  # noqa: E402
import opc_resolver  # noqa: E402

SEAT_DIR = ("workspace", "sessions")
STALE_HOURS = 24
BRIEF_MAX = 15
_KB_SKIP = opc_model.KB_SKIP_FILES | {"README.md"}   # 与索引器同一份结构文件清单（glossary 是工具不是条目）


# ---------------------------------------------------------------- 钩子输入
def hook_input(timeout: float = 0.5) -> dict:
    """平台钩子从 stdin 传 JSON（Claude Code：session_id / source / cwd）。没有就返回 {}。
    读线程带超时：有的平台不关 stdin，阻塞读会把开工卡死。"""
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    box = {}

    def _read():
        try:
            box["raw"] = sys.stdin.read()
        except Exception:
            pass

    t = threading.Thread(target=_read, daemon=True)
    t.start()
    t.join(timeout)
    try:
        data = json.loads(box.get("raw") or "{}")
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


# ---------------------------------------------------------------- 定位员工
def employee_at(root: str, workspace: str) -> dict | None:
    """工位目录 → {cid, eid, role, dir}；不是员工工位（根/公司/团队目录）返回 None。"""
    import opc_ask
    ws = os.path.realpath(workspace)
    for cid in opc_resolver.all_company_ids(root):
        try:
            emps = opc_ask.list_employees(cid, root)
        except Exception:
            continue
        for e in emps:
            if e.get("dir") and os.path.realpath(e["dir"]) == ws:
                return {"cid": cid, "eid": e["eid"], "role": e["role"], "dir": e["dir"]}
    return None


# ---------------------------------------------------------------- 工位卡
def _seat_dir(emp_dir) -> Path:
    return Path(emp_dir).joinpath(*SEAT_DIR)


def _cards(emp_dir) -> list[tuple[Path, dict]]:
    d = _seat_dir(emp_dir)
    out = []
    for p in sorted(d.glob("seat-*.md")) if d.is_dir() else []:
        fm = opc_model.parse_frontmatter(opc_model._read(p))[0]
        out.append((p, fm))
    return out


def _opened(fm, p: Path) -> datetime.datetime:
    s = opc_model.normalize_dt(str(fm.get("opened") or ""))
    try:
        return datetime.datetime.fromisoformat(s) if s else datetime.datetime.fromtimestamp(p.stat().st_mtime)
    except ValueError:
        return datetime.datetime.fromtimestamp(p.stat().st_mtime)


def open_seat(emp_dir, session_id: str = "", now: datetime.datetime | None = None) -> tuple[str, bool]:
    """建（或复用）本会话工位卡 -> (卡号, 是否新建)。同一平台会话（resume/compact）复用原卡。"""
    now = now or datetime.datetime.now()
    if session_id:
        for p, fm in _cards(emp_dir):
            if str(fm.get("session") or "") == session_id:
                if fm.get("status") != "工作中":
                    opc_model.atomic_write(p, re.sub(r"(?m)^status:.*$", "status: 工作中", opc_model._read(p), 1))
                return p.stem, False
    d = _seat_dir(emp_dir)
    d.mkdir(parents=True, exist_ok=True)
    seat = f"seat-{now:%H%M%S}-{secrets.randbelow(100):02d}"
    while (d / f"{seat}.md").exists():
        seat = f"seat-{now:%H%M%S}-{secrets.randbelow(100):02d}"
    body = (f"---\nseat: {seat}\nopened: {now:%Y-%m-%d %H:%M}\nkind: 直聊\nticket: \nidentity: 执行\n"
            f"status: 工作中\nsession: {session_id}\n---\n"
            "开工钩子自动建卡。接工单时把 kind 改成 工单 并填 ticket；收工由钩子翻卡（无钩子平台自己改 status: 已收口）。\n")
    opc_model.atomic_write(d / f"{seat}.md", body)
    return seat, True


def scan_seats(emp_dir, mine: str, now: datetime.datetime | None = None) -> tuple[list[str], list[str]]:
    """-> (其他工作中的卡, 遗留卡)。遗留 = 工作中且开卡超过 STALE_HOURS，或收工时 inbox 未合并。"""
    now = now or datetime.datetime.now()
    active, stale = [], []
    for p, fm in _cards(emp_dir):
        if p.stem == mine:
            continue
        if fm.get("pending"):
            stale.append(f"{p.stem}（{fm['pending']}）")
        elif fm.get("status") == "工作中":
            if (now - _opened(fm, p)).total_seconds() > STALE_HOURS * 3600:
                stale.append(f"{p.stem}（{fm.get('opened') or '?'} 开卡未收口）")
            else:
                active.append(f"{p.stem}（{fm.get('kind') or '?'}{' ' + str(fm['ticket']) if fm.get('ticket') else ''}）")
    return active, stale


def close_seat(emp_dir, session_id: str, now: datetime.datetime | None = None) -> str | None:
    """收工翻卡（按平台会话号找本会话的卡）。memory/inbox/<卡号>.md 有内容 → 标 pending，下次开工提醒合并。"""
    if not session_id:
        return None
    now = now or datetime.datetime.now()
    for p, fm in _cards(emp_dir):
        if str(fm.get("session") or "") != session_id or fm.get("status") != "工作中":
            continue
        text = re.sub(r"(?m)^status:.*$", "status: 已收口", opc_model._read(p), 1)
        extra = f"closed: {now:%Y-%m-%d %H:%M}\n"
        inbox = Path(emp_dir) / "memory" / "inbox" / f"{p.stem}.md"
        if inbox.is_file() and inbox.read_text(encoding="utf-8", errors="replace").strip():
            extra += "pending: memory/inbox 分片未合并进 MEMORY.md\n"
        text = re.sub(r"(?m)^status: 已收口$", "status: 已收口\n" + extra.rstrip("\n"), text, 1)
        opc_model.atomic_write(p, text)
        return p.stem
    return None


# ---------------------------------------------------------------- 漏接工单代认领
def _worklog_tickets(emp_dir) -> set[str]:
    ws = Path(emp_dir) / "workspace"
    files = [ws / "worklog.md", *sorted((ws / "worklog-archive").glob("worklog-*.md"))]
    out = set()
    for f in files:
        if f.is_file():
            out |= set(re.findall(r"(?m)^ticket:\s*(TSK\w+)", opc_model._read(f)))
    return out


def append_worklog(emp_dir, fields: dict) -> str:
    """机器写一条 worklog（走与 --append 同一道门禁：wid 自动分配、A2 校验、锁内写）-> wid。"""
    target = Path(emp_dir) / "workspace" / "worklog.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    keys = ("date", "title", "status", "type", "ticket", "aff", "project", "deliverable", "note")
    block = "---\n" + "\n".join(f"{k}: {str(fields.get(k) or '').replace(chr(10), ' ')}" for k in keys) + "\n---\n"
    got = {}

    def _gate(existing):
        new, notes = opc_model.worklog_gate(block, opc_model.worklog_wid_pool(str(target), existing))
        got["wid"] = re.search(r"(?m)^wid:\s*(\S+)", new).group(1)
        sep = "" if not existing or existing.endswith("\n\n") else ("\n" if existing.endswith("\n") else "\n\n")
        return existing + sep + new

    opc_model.locked_worklog_update(str(target), _gate)
    return got["wid"]


def claim_missed(cid: str, eid: str, emp_dir, root: str | None = None,
                 now: datetime.datetime | None = None) -> list[dict]:
    """owner=自己、backlog、worklog 全档无条目的工单 → 机器补认领（worklog 计划中 + messages 回执）。"""
    now = now or datetime.datetime.now()
    tasks = Path(opc_resolver.load_company(cid, root).workbench_abs) / "tasks"
    have = _worklog_tickets(emp_dir)
    out = []
    for d in sorted(tasks.glob("TSK*")) if tasks.is_dir() else []:
        card = d / "task.md"
        if not card.is_file():
            continue
        fm = opc_model.parse_frontmatter(opc_model._read(card))[0]
        tid = str(fm.get("id") or d.name.split("-")[0])
        if str(fm.get("owner") or "") != eid or str(fm.get("status") or "") != "backlog" or tid in have:
            continue
        title = str(fm.get("title") or d.name)
        append_worklog(emp_dir, {"date": f"{now:%Y-%m-%d}", "title": f"认领 {tid} {title}"[:80], "status": "计划中",
                                 "type": "工单", "ticket": tid, "project": fm.get("project") or "",
                                 "note": "开工钩子代认领（认领≠开工）"})
        opc_model.locked_append(d / "messages.md",
                                f"\n## {now:%Y-%m-%d} {eid}\n\n- {now:%H:%M} 认领（开工钩子代登记；status 保持 backlog）。\n")
        out.append({"id": tid, "title": title, "priority": str(fm.get("priority") or "")})
    return out


# ---------------------------------------------------------------- 其他开工检查
def knowledge_raw(emp_dir) -> int:
    """knowledge/ 下没有 frontmatter 的文件数（待整理资料，决策 #19 ④）。"""
    kb = Path(emp_dir) / "knowledge"
    n = 0
    for p in kb.rglob("*.md") if kb.is_dir() else []:
        if p.name in _KB_SKIP or any(part.startswith((".", "_")) for part in p.relative_to(kb).parts):
            continue
        if not opc_model.parse_frontmatter(opc_model._read(p))[2]:
            n += 1
    return n


def refresh_boards_background(root: str, cid: str) -> bool:
    """OPC 服务没跑时后台刷一次看板（不阻塞开工；失败静默——看板陈旧会自己亮黄条）。"""
    home = opc_resolver.load_company(cid, root).home_abs
    cmds = [[sys.executable, os.path.join(root, m), "--dir", home] for m in ("opc_tickets.py", "opc_dashboards.py")]
    script = ("import json,subprocess,sys\n"
              f"for c in json.loads({json.dumps(json.dumps(cmds))}):\n"
              "    subprocess.run(c, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n")
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "cwd": root}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen([sys.executable, "-c", script], **kw)
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- 入口
def start(root: str, workspace: str, session_id: str = "", service_down: bool = False,
          now: datetime.datetime | None = None) -> list[str]:
    """开工仪式 -> 简报行（非员工工位返回 []）。每步独立容错：一步失败只记一行，不拖垮开工。"""
    emp = employee_at(root, workspace)
    if emp is None:
        return []
    now = now or datetime.datetime.now()
    lines, notes = [], []
    seat, created = "", False
    try:
        seat, created = open_seat(emp["dir"], session_id, now)
        lines.append(f"- 工位卡 {seat}（{'已自动建好' if created else '续用本会话原卡'}；接工单时把 kind 改成 工单 并填 ticket）")
        active, stale = scan_seats(emp["dir"], seat, now)
        if active:
            lines.append(f"- 同时在岗的分身 {len(active)} 个：{'、'.join(active[:3])}——同一工单按 concurrent-work §三协作，不抢活")
        if stale:
            lines.append(f"- 遗留卡 {len(stale)} 张：{'、'.join(stale[:3])}——按 concurrent-work §八 收编或判废")
    except Exception as e:
        notes.append(f"工位卡：{e}")
    try:
        claimed = claim_missed(emp["cid"], emp["eid"], emp["dir"], root, now)
        hi = [c for c in claimed if c["priority"] == "高"]
        if claimed:
            lines.append(f"- 已代你认领 {len(claimed)} 张漏接工单：" + "、".join(f"{c['id']}「{c['title'][:20]}」" for c in claimed[:4]))
        if hi:
            lines.append(f"- 其中高优先级 {len(hi)} 张按 ticket-system §2 本次就开工：{'、'.join(c['id'] for c in hi)}")
    except Exception as e:
        notes.append(f"漏接检查：{e}")
    try:
        raw = knowledge_raw(emp["dir"])
        if raw:
            lines.append(f"- knowledge/ 有 {raw} 个待整理文件（无 frontmatter）：提炼登记，分类拿不准再问")
    except Exception as e:
        notes.append(f"知识库：{e}")
    try:
        if service_down and created and refresh_boards_background(root, emp["cid"]):
            lines.append("- OPC 服务没跑：已在后台刷新一次看板")
    except Exception as e:
        notes.append(f"看板刷新：{e}")
    try:
        import opc_build
        lines += opc_build.run_hooks("session_start", root, emp["cid"], emp)
    except Exception as e:
        notes.append(f"插件钩子：{e}")
    if notes:
        lines.append("- 自动检查有异常（不影响开工，请告知总管）：" + "；".join(notes)[:200])
    head = (f"[OPC 开工简报] 你是 {emp['eid']} {emp['role']}。以下开工动作已由钩子完成，不用再手动做；"
            "任务分级：问答不记账，直聊产出文件收工 opc_report 自动记 worklog，工单任务照全套。")
    return [head, *lines[:BRIEF_MAX - 1]]


def finish(root: str, workspace: str, session_id: str = "") -> str | None:
    emp = employee_at(root, workspace)
    return close_seat(emp["dir"], session_id) if emp else None


def selftest() -> int:
    import shutil
    import tempfile
    ok = True

    def check(name, cond):
        nonlocal ok
        print(f"  [{'✓' if cond else '✗'}] {name}")
        ok = ok and bool(cond)

    print("[session] 自测")
    tmp = Path(tempfile.mkdtemp(prefix="opc_session_"))
    try:
        emp = tmp / "E0007-x"
        (emp / "workspace").mkdir(parents=True)
        t0 = datetime.datetime(2026, 12, 9, 9, 0)
        s1, new1 = open_seat(emp, "sess-a", t0)
        s1b, new1b = open_seat(emp, "sess-a", t0 + datetime.timedelta(minutes=5))
        check("工位卡：自动建卡、同一会话 resume 复用", new1 and not new1b and s1 == s1b)
        s2, _ = open_seat(emp, "sess-b", t0)
        act, stale = scan_seats(emp, s2, t0 + datetime.timedelta(hours=1))
        check("工位卡：列出同时在岗的分身", len(act) == 1 and s1 in act[0] and not stale)
        act, stale = scan_seats(emp, s2, t0 + datetime.timedelta(hours=30))
        check("工位卡：超 24 小时未收口算遗留", len(stale) == 1 and not act)
        (emp / "memory" / "inbox").mkdir(parents=True)
        (emp / "memory" / "inbox" / f"{s1}.md").write_text("待合并", encoding="utf-8")
        check("收工：按会话号翻卡", close_seat(emp, "sess-a") == s1 and close_seat(emp, "sess-a") is None)
        fm = opc_model.parse_frontmatter((emp / "workspace" / "sessions" / f"{s1}.md").read_text(encoding="utf-8"))[0]
        check("收工：inbox 未合并 → 标 pending、下次开工提醒",
              fm.get("status") == "已收口" and fm.get("pending") and any(s1 in x for x in scan_seats(emp, s2, t0)[1]))
        check("收工：无会话号不乱翻别人的卡", close_seat(emp, "") is None)
        wid = append_worklog(emp, {"title": "补 OA 导航", "status": "已完成", "type": "直聊", "ticket": "TSK1",
                                   "date": "2026-12-09"})
        wl = (emp / "workspace" / "worklog.md").read_text(encoding="utf-8")
        check("机器写 worklog：走门禁（wid 自动、非工单清 ticket）", wid == "W-20261209-001" and "ticket: \n" in wl)
        append_worklog(emp, {"title": "第二条", "status": "计划中", "type": "工单", "ticket": "TSK00009", "date": "2026-12-09"})
        check("机器写 worklog：序号递增、工单条目可被漏接检查识别",
              "W-20261209-002" in (emp / "workspace" / "worklog.md").read_text(encoding="utf-8")
              and _worklog_tickets(emp) == {"TSK00009"})
        kb = emp / "knowledge"
        kb.mkdir()
        (kb / "INDEX.md").write_text("x", encoding="utf-8")
        (kb / "裸文件.md").write_text("没有头", encoding="utf-8")
        (kb / "条目.md").write_text("---\ntitle: x\n---\n正文", encoding="utf-8")
        check("知识库：只数无 frontmatter 的待整理文件", knowledge_raw(emp) == 1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("自测全部通过 ✓" if ok else "自测有失败 ✗")
    return 0 if ok else 1


def main(argv=None) -> int:
    import argparse
    opc_runtime.configure_output()
    ap = argparse.ArgumentParser(description="OPC 会话仪式：开工简报 / 收工翻卡（平台钩子调用）")
    ap.add_argument("action", nargs="?", choices=["start", "finish"], help="start 开工 / finish 收工")
    ap.add_argument("--workspace", default=os.getcwd())
    ap.add_argument("--session", default="", help="平台会话号（钩子 stdin 里有则自动读取）")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.action:
        ap.error("需要 start 或 finish")
    root = opc_resolver._find_root()
    if not root:
        print("[session] 找不到 opc.toml")
        return 0
    sid = a.session or str(hook_input().get("session_id") or "")
    if a.action == "start":
        print("\n".join(start(root, a.workspace, sid)))
    else:
        got = finish(root, a.workspace, sid)
        print(f"[session] 已收口 {got}" if got else "[session] 无需翻卡")
    return 0


if __name__ == "__main__":
    sys.exit(main())
