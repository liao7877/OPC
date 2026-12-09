#!/usr/bin/env python3
"""OPC 插件化与员工 AGENTS 生成（opc build）。

员工 AGENTS.md 由三部分拼成，**生成物，勿手改**：
  persona.md          人写：角色、职责、主动职责、岗位专属规范与红线（员工领地，用户一句话就能改）
  花名册              机器：编号、岗位、团队、负责人
  能力包 rules.md     机器：公司 / 团队 / 本人各层能力包（插件）贡献的机制规则，按层生效、可按人关闭

改一条机制规则 = 改那个能力包的 rules.md 一处；开工门禁会自动重建过期的 AGENTS（内容只由输入决定）。
「规范链」节仍由 `opc_resolver --ensure-links` 按 roster 维护，build 原样保留。
手改保护：生成时在文末记内容指纹；发现 AGENTS 被手改（指纹对不上）就不覆盖，提示把改动挪进 persona.md。

能力包 = 技能目录（SKILL.md），可选附带：
  rules.md      注入 AGENTS 的行为规则（≤15 行；{cid} 替换为公司 ID）
  plugin.toml   扩展点：[hooks] session_start = "hooks.py:函数"（开工简报追加行）；
                [checks] patrol = "checks.py:函数"（巡检 #21）；[config] 默认配置（opc.toml [plugins.<名>] 覆盖）
关闭插件：opc.toml [plugins] disable = [...]（全组织）或 employee.toml [plugins] disable = [...]（单人）。
关掉上层的纪律类能力包属于「先问再办」（opc://org/conduct §6）。
"""
from __future__ import annotations

import opc_runtime

opc_runtime.ensure_supported()

import hashlib  # noqa: E402
import importlib.util  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402
import tomllib  # noqa: E402
from pathlib import Path  # noqa: E402

import opc_model  # noqa: E402
import opc_resolver  # noqa: E402

PERSONA = "persona.md"
RULES = "rules.md"
MANIFEST = "plugin.toml"
RULES_MAX_LINES = 15
HEADER = ("<!-- 生成物：`python opc.py build` 由 persona.md（人设，人写）+ 花名册 + 能力包 rules.md（机制规则）生成。"
          "改人设改 persona.md，改机制改对应能力包的 rules.md；勿手改本文件。 -->")
_SIG_RE = re.compile(r"\n?<!-- opc-build sha256=([0-9a-f]{16}) -->\s*$")
_CHAIN_HEAD = "## 规范链"

# ---------------------------------------------------------------- 迁移：从旧 AGENTS 拆出 persona（一次性）
# 只认得「逐字复制进每个人 AGENTS 的机制段」；认不得的一律留在 persona.md（宁可多留，不可误删）。
_DROP_SECTIONS = ("## 规范链", "## 启动三动作")
_DROP_STEPS = (r"读取本文件（AGENTS\.md）——人设（平台自动加载：WorkBuddy/Codex）",
               r"读取 workflow\.md —— 岗位工作流", r"读取 memory/MEMORY\.md —— 工作记忆",
               r"向总管/用户报到，等待任务")
_DROP_BULLETS = ("私有技能（渐进式披露）：", "工单协作（公司级技能）：", "工作自记录（公司级技能）：",
                 "并发协作（公司级技能）：", "公司级技能直引：", "工作流：见 workflow.md", "工作区：./workspace/",
                 "记忆：./memory/", "开工前必读：AGENTS.md（本文件）", "**启动三动作**", "**领地自治**",
                 "只动自己的工作区和被派任务目录，不越界", "决策与坑沉淀进 memory/MEMORY.md（五要素格式）",
                 "**知识库（2026-08-30 决策 #19", "员工 ID：", "编号：", "岗位：", "归属团队：")


def extract_persona(agents_text: str) -> tuple[str, list[str]]:
    """旧 AGENTS → (persona 文本, 被识别为机制复制段而去掉的行)。"""
    out, dropped = [], []
    lines = agents_text.splitlines()
    i, n = 0, len(lines)
    while i < n:
        ln = lines[i]
        if ln.startswith("## ") and ln.startswith(_DROP_SECTIONS):
            j = i + 1
            while j < n and not lines[j].startswith("## "):
                j += 1
            dropped += lines[i:j]
            i = j
            continue
        m = re.match(r"^\d+\.\s+(.*)$", ln)
        if m and any(re.fullmatch(p, m.group(1).strip()) for p in _DROP_STEPS):
            dropped.append(ln)
            i += 1
            continue
        if ln.startswith("- ") and ln[2:].startswith(_DROP_BULLETS):
            dropped.append(ln)
            i += 1
            while i < n and lines[i].startswith("  ") and lines[i].strip():   # 子条目随父条目
                dropped.append(lines[i])
                i += 1
            continue
        out.append(ln)
        i += 1
    # 清理：去掉清空了的小节、规整启动流程、压缩空行
    text = "\n".join(out)
    text = re.sub(r"(?m)^## 启动流程（每次会话固定动作）$", "## 开工必读（本岗位）", text)
    text = re.sub(r"(?m)^## 身份信息（AGENTS\.md 自描述字段）$", "## 身份补充", text)
    sections = re.split(r"(?m)^(?=## )", text)
    kept = [s for s in sections if not (s.startswith("## ") and not s.split("\n", 1)[-1].strip())]
    text = "".join(kept)
    renum = []
    for part in re.split(r"(?m)^(?=## )", text):     # 去掉通用步骤后，各小节内的编号重新从 1 排
        k = 0
        rows = []
        for row in part.split("\n"):
            m = re.match(r"^\d+\.(\s.*)$", row)
            if m:
                k += 1
                row = f"{k}.{m.group(1)}"
            rows.append(row)
        renum.append("\n".join(rows))
    text = "".join(renum)
    text = re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"
    return text, dropped


# ---------------------------------------------------------------- 插件（能力包）
def manifest(pack_dir) -> dict:
    p = Path(pack_dir) / MANIFEST
    if not p.is_file():
        return {}
    with p.open("rb") as fh:
        return tomllib.load(fh)


def disabled_packs(root: str, emp_dir=None) -> set[str]:
    """组织级 opc.toml [plugins].disable ∪ 员工 employee.toml [plugins].disable。"""
    out = set()
    for f in [Path(root) / "opc.toml", *([Path(emp_dir) / "employee.toml"] if emp_dir else [])]:
        if f.is_file():
            try:
                with f.open("rb") as fh:
                    out |= {str(x) for x in ((tomllib.load(fh).get("plugins") or {}).get("disable") or [])}
            except (OSError, tomllib.TOMLDecodeError):
                continue
    return out


def rule_packs(company_dir, emp_dir, cid: str, root: str) -> list[dict]:
    """员工生效且带 rules.md 的能力包，上层在前（公司 → 团队 → 本人），纪律在前。"""
    skills = [s for s in opc_model.employee_skills(company_dir, emp_dir, cid)   # 已按开关过滤
              if (Path(s["dir"]) / RULES).is_file()]
    order = {"公司": 0}
    return sorted(skills, key=lambda s: (order.get(s["level"], 1 if s["level"].startswith("团队") else 2),
                                         0 if s["kind"] == "policy" else 1, s["name"]))


def pack_rules(pack: dict, cid: str) -> list[str]:
    lines = [ln.rstrip() for ln in opc_model._read(Path(pack["dir"]) / RULES).splitlines() if ln.strip()]
    lines = [ln for ln in lines if not ln.lstrip().startswith(("#", "<!--"))]
    return [ln.replace("{cid}", cid) for ln in lines[:RULES_MAX_LINES]]


def plugin_entry(pack_dir, spec: str):
    """「文件.py:函数」→ 可调用对象（加载失败抛异常，由调用方兜住）。"""
    fname, _, func = spec.partition(":")
    path = Path(pack_dir) / fname
    mod_name = "opc_plugin_" + hashlib.sha1(str(path).encode()).hexdigest()[:10]
    spec_obj = importlib.util.spec_from_file_location(mod_name, path)
    mod = importlib.util.module_from_spec(spec_obj)
    spec_obj.loader.exec_module(mod)
    return getattr(mod, func or "main")


def plugin_config(root: str, pack_dir, name: str) -> dict:
    cfg = {k: (v.get("default") if isinstance(v, dict) else v) for k, v in (manifest(pack_dir).get("config") or {}).items()}
    try:
        with open(os.path.join(root, "opc.toml"), "rb") as fh:
            cfg.update(((tomllib.load(fh).get("plugins") or {}).get(name) or {}))
    except (OSError, tomllib.TOMLDecodeError):
        pass
    return cfg


def run_hooks(kind: str, root: str, cid: str, emp: dict) -> list[str]:
    """跑员工生效插件的某类钩子（如 session_start）→ 追加到开工简报的行；单个插件失败只记一行。"""
    import opc_resolver as _r
    home = _r.load_company(cid, root).home_abs
    off = disabled_packs(root, emp["dir"])
    out = []
    for sk in opc_model.employee_skills(home, emp["dir"], cid):
        spec = (manifest(sk["dir"]).get("hooks") or {}).get(kind)
        if not spec or sk["name"] in off:
            continue
        try:
            got = plugin_entry(sk["dir"], spec)({"root": root, "cid": cid, "employee": emp,
                                                 "config": plugin_config(root, sk["dir"], sk["name"])})
            out += [f"- [{sk['name']}] {x}" for x in (got or [])][:3]
        except Exception as e:
            out.append(f"- [{sk['name']}] 插件钩子出错（告知总管）：{e}")
    return out


def run_checks(root: str, cid: str) -> list[dict]:
    """全公司插件巡检项（巡检 #21 消费）→ [{msg, ref, owner}]。同一能力包只跑一次。"""
    home = opc_resolver.load_company(cid, root).home_abs
    off = disabled_packs(root)
    out, seen = [], set()
    for layer, _ in opc_model._skill_layers_with_scope(home):
        for sk in opc_model.list_skills(layer):
            spec = (manifest(sk["dir"]).get("checks") or {}).get("patrol")
            if not spec or sk["name"] in off or sk["status"] == "archived" or sk["dir"] in seen:
                continue
            seen.add(sk["dir"])
            try:
                for it in plugin_entry(sk["dir"], spec)({"root": root, "cid": cid, "company_dir": home,
                                                         "config": plugin_config(root, sk["dir"], sk["name"])}) or []:
                    out.append({"msg": f"[{sk['name']}] {it.get('msg', it)}", "ref": f"{sk['name']}:{it.get('ref', '')}",
                                "owner": it.get("owner", sk["owner"])})
            except Exception as e:
                out.append({"msg": f"[{sk['name']}] 插件巡检出错：{e!r}", "ref": f"{sk['name']}:error", "owner": sk["owner"]})
    return out


# ---------------------------------------------------------------- 生成
def _sig(body: str) -> str:
    """内容指纹：去掉指纹行本身、规范链节（ensure-links 合法改写，可能插在任意位置）与空行。"""
    core = _SIG_RE.sub("", body)
    core = re.sub(r"(?m)^## 规范链\n(?:(?:>.*|- 上级规范.*|[ \t]*)\n)*", "", core)
    core = re.sub(r"\n[ \t]*(?=\n)", "", core)              # 空行不算内容（规范链插入会带进空行）
    return hashlib.sha256(core.strip().encode("utf-8")).hexdigest()[:16]


def _chain_section(text: str) -> str:
    m = re.search(r"(?ms)^## 规范链\n.*?(?=^## |\Z)", text or "")
    return m.group(0).rstrip() + "\n" if m else ""


def _identity(emp: dict | None, teams: dict) -> list[str]:
    if not emp:
        return ["- 编号：E00x【替换】；岗位：【替换】；团队：按花名册"]
    mine = [f"{tid} {t['name']}" + ("（你是负责人）" if t.get("lead") == emp["eid"] else "")
            for tid, t in teams.items() if emp["eid"] in t["members"]]
    return [f"- 编号：{emp['eid']}；岗位：{emp['role']}；团队：{'、'.join(mine) or '-（公司直属）'}"]


def render(persona: str, chain: str, identity: list[str], packs: list[dict], cid: str) -> str:
    persona = persona.strip()
    title, _, body = persona.partition("\n")
    if not title.startswith("# "):
        title, body = "# 员工", persona
    out = [title, HEADER, ""]
    if chain:
        out += [chain.rstrip(), ""]
    out += [body.strip(), "", "## 身份（花名册）", *identity, ""]
    if packs:
        out += ["## 机制规则（能力包按层生效；全文按触发词读对应技能）"]
        for p in packs:
            where = p["level"] if p["level"] != "本人" else "本人"
            out += [f"### {p.get('summary') or p['name']}（{where} · {p['ref']}）".replace("。（", "（"),
                    *pack_rules(p, cid), ""]
    body_text = "\n".join(out).rstrip() + "\n"
    return body_text + f"\n<!-- opc-build sha256={_sig(body_text)} -->\n"


def employee_build_inputs(root: str, cid: str, company_dir, emp_dir, emp=None, teams=None):
    persona = opc_model._read(Path(emp_dir) / PERSONA)
    if not persona.strip():
        raise FileNotFoundError(f"{emp_dir} 没有 persona.md（先跑 python opc.py build --migrate）")
    old = opc_model._read(Path(emp_dir) / "AGENTS.md")
    packs = rule_packs(company_dir, emp_dir, cid, root)
    return persona, old, render(persona, _chain_section(old), _identity(emp, teams or {}), packs, cid)


def build_one(root: str, cid: str, company_dir, emp_dir, emp=None, teams=None, force=False, dry=False) -> str:
    """-> 'ok'（已最新）/ 'built' / 'hand-edited'（手改过，未覆盖）/ 'no-persona'。"""
    if not (Path(emp_dir) / PERSONA).is_file():
        return "no-persona"
    _, old, new = employee_build_inputs(root, cid, company_dir, emp_dir, emp, teams)
    if old == new:
        return "ok"
    m = _SIG_RE.search(old or "")
    if old and not force and (not m or m.group(1) != _sig(old)):
        return "hand-edited"
    if not dry:
        opc_model.atomic_write(Path(emp_dir) / "AGENTS.md", new)
    return "built"


def _employees(root, cid):
    import opc_ask
    emps = opc_ask.list_employees(cid, root)
    return emps, opc_ask.list_teams(cid, root, emps)


def template_dirs(root: str) -> list[tuple[str, str, str]]:
    """模板里的员工骨架：(公司根, 员工骨架目录, 显示用公司 ID)。"""
    out = []
    ct = Path(root) / "company-template"
    for d in [ct / "templates" / "employee-template", *sorted(ct.glob("E*0000-*"))]:
        if (d / PERSONA).is_file():
            out.append((str(ct), str(d), "C00x"))
    for cid in opc_resolver.all_company_ids(root):
        home = opc_resolver.load_company(cid, root).home_abs
        d = Path(home) / "templates" / "employee-template"
        if (d / PERSONA).is_file():
            out.append((home, str(d), cid))
    return out


def build_all(root: str, cid: str | None = None, force=False, dry=False, templates=True) -> dict:
    """-> {结果: [路径...]}。员工没有 persona.md 的跳过（还没迁移）。"""
    res = {}
    for c in [cid] if cid else opc_resolver.all_company_ids(root):
        home = opc_resolver.load_company(c, root).home_abs
        emps, teams = _employees(root, c)
        for e in emps:
            if e.get("dir"):
                st = build_one(root, c, home, e["dir"], e, teams, force, dry)
                res.setdefault(st, []).append(e["eid"])
    if templates:
        for home, d, shown in template_dirs(root):
            if cid and shown != cid:              # 只建某公司时只带它自己的员工模板
                continue
            st = build_one(root, shown, home, d, None, {}, force, dry)
            res.setdefault(st, []).append(os.path.relpath(d, root))
    return res


def migrate(root: str, cid: str | None = None, report_path: str | None = None) -> list[tuple[str, int, int]]:
    """一次性迁移：没有 persona.md 的员工/模板，从现有 AGENTS 拆出 persona.md（去掉的机制行写进报告）。
    返回 [(位置, 保留行数, 去掉行数)]。只建 persona.md，不动 AGENTS（随后 build 生成）。"""
    targets = []
    for c in [cid] if cid else opc_resolver.all_company_ids(root):
        emps, _ = _employees(root, c)
        targets += [e["dir"] for e in emps if e.get("dir")]
        targets.append(os.path.join(opc_resolver.load_company(c, root).home_abs, "templates", "employee-template"))
    if not cid:
        ct = Path(root) / "company-template"
        targets += [str(ct / "templates" / "employee-template"), *map(str, sorted(ct.glob("E*0000-*")))]
    out, report = [], ["# persona.md 迁移报告（被识别为机制复制段而去掉的行）", ""]
    for d in targets:
        agents, persona = Path(d) / "AGENTS.md", Path(d) / PERSONA
        if persona.exists() or not agents.is_file():
            continue
        text, dropped = extract_persona(agents.read_text(encoding="utf-8"))
        opc_model.atomic_write(persona, text)
        rel = os.path.relpath(d, root)
        out.append((rel, len(text.splitlines()), len(dropped)))
        report += [f"## {rel}（保留 {len(text.splitlines())} 行，去掉 {len(dropped)} 行）", "", "```", *dropped, "```", ""]
    if report_path and out:
        Path(report_path).parent.mkdir(parents=True, exist_ok=True)
        opc_model.atomic_write(report_path, "\n".join(report) + "\n")
    return out


# ---------------------------------------------------------------- 插件开关
def set_disabled(toml_path, name: str, disable: bool) -> bool:
    """在 opc.toml / employee.toml 的 [plugins] disable 列表里加 / 删一个名字（保留文件其余内容与注释）。"""
    p = Path(toml_path)
    text = opc_model._read(p) if p.is_file() else ""
    cur = set()
    if text:
        cur = {str(x) for x in ((tomllib.loads(text).get("plugins") or {}).get("disable") or [])}
    want = (cur | {name}) if disable else (cur - {name})
    if want == cur:
        return False
    line = f"disable = {json.dumps(sorted(want), ensure_ascii=False)}"
    sec = re.search(r"(?ms)^\[plugins\]\s*\n(.*?)(?=^\[|\Z)", text)
    if sec and re.search(r"(?m)^disable\s*=.*$", sec.group(1)):
        body = re.sub(r"(?m)^disable\s*=.*$", line, sec.group(1), 1)
        text = text[:sec.start(1)] + body + text[sec.end(1):]
    elif sec:
        text = text[:sec.start(1)] + line + "\n" + text[sec.start(1):]
    else:
        text = text.rstrip("\n") + ("\n\n" if text.strip() else "") + "[plugins]\n" + line + "\n"
    tomllib.loads(text)                      # 写坏了就别落盘
    opc_model.atomic_write(p, text)
    return True


# ---------------------------------------------------------------- 体检（doctor / 门禁消费）
def audit(root: str, auto_fix: bool = False) -> tuple[list[str], list[str]]:
    """-> (已自动重建, 需要人处理)。过期的生成物自动重建（内容只由输入决定，安全）；手改过的不碰。"""
    fixed, todo = [], []
    res = build_all(root, dry=not auto_fix)
    fixed += res.get("built", [])
    if res.get("hand-edited"):
        todo.append(f"AGENTS.md 被手改过（{'、'.join(res['hand-edited'][:5])}）：把改动挪进 persona.md 后跑 "
                    "`python opc.py build`（确认不要那些改动就加 --force）")
    return fixed, todo


# ---------------------------------------------------------------- 自测 / CLI
def selftest() -> int:
    import shutil
    import tempfile
    ok = True

    def check(name, cond):
        nonlocal ok
        print(f"  [{'✓' if cond else '✗'}] {name}")
        ok = ok and bool(cond)

    print("[build] 自测")
    old = ("# E0009 | AI员工 | 后端\n\n## 规范链\n> 注\n- 上级规范：opc://company:C9/agents\n\n## 角色定位\n你是后端。\n\n"
           "## 身份信息（AGENTS.md 自描述字段）\n- 员工 ID：E0009\n- 岗位：后端\n- 资料主目录：workspace/src/\n"
           "- 工单协作（公司级技能）：`opc://...` —— 触发词\n\n## 启动流程（每次会话固定动作）\n"
           "1. 读取本文件（AGENTS.md）——人设（平台自动加载：WorkBuddy/Codex）\n2. 读取 workflow.md —— 岗位工作流\n"
           "3. 先看 workspace/src 新增资料\n4. 向总管/用户报到，等待任务\n\n## 行为规范\n- **领地自治**：x\n"
           "- **知识库（2026-08-30 决策 #19，依据 P33）**：x\n  - 子条目\n- 不碰生产库\n\n## 启动三动作（固定）\n1. 建卡\n")
    persona, dropped = extract_persona(old)
    check("迁移：去掉复制的机制段（规范链/启动三动作/公司技能行/知识库含子条目）",
          "工单协作" not in persona and "启动三动作" not in persona and "子条目" not in persona
          and "规范链" not in persona and "  - 子条目" in dropped)
    check("迁移：岗位专属内容一行不丢（资料目录、专属开工步骤、红线）",
          "资料主目录：workspace/src/" in persona and "不碰生产库" in persona and "1. 先看 workspace/src 新增资料" in persona
          and "## 开工必读（本岗位）" in persona and "## 身份补充" in persona)
    tmp = Path(tempfile.mkdtemp(prefix="opc_build_"))
    try:
        (tmp / "opc.toml").write_text("[plugins]\ndisable = []\n", encoding="utf-8")
        co, emp = tmp / "C9-甲", tmp / "C9-甲" / "E0009-后端"
        for name, rules in (("ticket-system", "- 工单按 opc://company:{cid}/skill/ticket-system\n"),
                            ("employee-base", "# 注释不进\n- 开工先读 workflow\n")):
            d = co / "skills" / name
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text(f"---\nname: {name}\nsummary: {name} 摘要\ntriggers: [x]\nalways: true\n---\n",
                                        encoding="utf-8")
            (d / RULES).write_text(rules, encoding="utf-8")
        (emp / "skills").mkdir(parents=True)
        (emp / PERSONA).write_text(persona, encoding="utf-8")
        (emp / "AGENTS.md").write_text(old, encoding="utf-8")
        e = {"eid": "E0009", "role": "后端"}
        check("生成：旧 AGENTS 没有指纹 → 视为手改，不覆盖", build_one(str(tmp), "C9", co, emp, e) == "hand-edited")
        check("生成：--force 才覆盖", build_one(str(tmp), "C9", co, emp, e, force=True) == "built")
        out = (emp / "AGENTS.md").read_text(encoding="utf-8")
        check("生成：保留规范链 + 人设 + 花名册身份 + 能力包规则（{cid} 替换、注释不进）",
              "- 上级规范：opc://company:C9/agents" in out and "你是后端。" in out and "编号：E0009" in out
              and "opc://company:C9/skill/ticket-system" in out and "注释不进" not in out and "生成物" in out)
        check("生成：幂等（再跑一次已最新）", build_one(str(tmp), "C9", co, emp, e) == "ok")
        (emp / "AGENTS.md").write_text(out.replace("- 上级规范：opc://company:C9/agents",
                                                   "- 上级规范：opc://company:C9/team/T1/agents"), encoding="utf-8")
        check("生成：ensure-links 改规范链不算手改，且被保留",
              build_one(str(tmp), "C9", co, emp, e) == "ok")
        fresh = re.sub(r"(?ms)^## 规范链\n.*?(?=^## )", "", out)          # 新员工：生成时还没有规范链
        title, _, rest = fresh.partition("\n")
        (emp / "AGENTS.md").write_text(title + "\n\n## 规范链\n> 注\n- 上级规范：opc://company:C9/agents\n\n" + rest,
                                       encoding="utf-8")                      # ensure-links 插在标题与生成注释之间
        check("生成：ensure-links 把规范链插到标题后也不算手改", _SIG_RE.search(fresh).group(1)
              == _sig((emp / "AGENTS.md").read_text(encoding="utf-8")))
        (emp / "AGENTS.md").write_text(out, encoding="utf-8")
        (emp / PERSONA).write_text(persona.replace("你是后端。", "你是后端，兼数据库。"), encoding="utf-8")
        check("生成：改 persona 后自动重建", build_one(str(tmp), "C9", co, emp, e) == "built"
              and "兼数据库" in (emp / "AGENTS.md").read_text(encoding="utf-8"))
        hand = (emp / "AGENTS.md").read_text(encoding="utf-8").replace("你是后端", "你是全栈")
        (emp / "AGENTS.md").write_text(hand, encoding="utf-8")
        (emp / PERSONA).write_text(persona, encoding="utf-8")
        check("生成：手改过的 AGENTS 不被覆盖（改动不会悄悄丢）",
              build_one(str(tmp), "C9", co, emp, e) == "hand-edited"
              and "你是全栈" in (emp / "AGENTS.md").read_text(encoding="utf-8"))
        build_one(str(tmp), "C9", co, emp, e, force=True)
        set_disabled(emp / "employee.toml", "ticket-system", True)
        check("插件开关：单人关闭后规则不再注入",
              [p["name"] for p in rule_packs(co, emp, "C9", str(tmp))] == ["employee-base"]
              and build_one(str(tmp), "C9", co, emp, e) == "built"
              and "ticket-system" not in (emp / "AGENTS.md").read_text(encoding="utf-8"))
        set_disabled(emp / "employee.toml", "ticket-system", False)
        set_disabled(tmp / "opc.toml", "employee-base", True)
        check("插件开关：组织级关闭 + 写回保留原文件结构",
              [p["name"] for p in rule_packs(co, emp, "C9", str(tmp))] == ["ticket-system"]
              and tomllib.loads((tmp / "opc.toml").read_text(encoding="utf-8"))["plugins"]["disable"] == ["employee-base"])
        hook = co / "skills" / "ticket-system"
        (hook / MANIFEST).write_text('[hooks]\nsession_start = "hooks.py:brief"\n[checks]\npatrol = "hooks.py:check"\n'
                                     '[config]\noverdue_days = { type = "int", default = 3 }\n', encoding="utf-8")
        (hook / "hooks.py").write_text("def brief(ctx):\n    return [f\"逾期阈值 {ctx['config']['overdue_days']} 天\"]\n"
                                       "def check(ctx):\n    return [{'msg': '发现一张逾期单', 'ref': 'T1'}]\n", encoding="utf-8")
        check("插件扩展点：plugin.toml 配置默认值 + 钩子入口可加载",
              plugin_entry(hook, "hooks.py:brief")({"config": plugin_config(str(tmp), hook, "ticket-system")})
              == ["逾期阈值 3 天"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("自测全部通过 ✓" if ok else "自测有失败 ✗")
    return 0 if ok else 1


def main(argv=None) -> int:
    import argparse
    opc_runtime.configure_output()
    ap = argparse.ArgumentParser(description="OPC 插件与员工 AGENTS 生成")
    sub = ap.add_subparsers(dest="cmd")
    b = sub.add_parser("build", help="由 persona.md + 花名册 + 能力包 rules.md 生成各员工 AGENTS.md")
    b.add_argument("--company")
    b.add_argument("--force", action="store_true", help="覆盖手改过的 AGENTS（改动会丢，先确认）")
    b.add_argument("--dry-run", action="store_true")
    b.add_argument("--migrate", action="store_true", help="一次性：从现有 AGENTS 拆出 persona.md（报告写进 _AI工作区）")
    pl = sub.add_parser("plugin", help="插件：list / enable <名> / disable <名>")
    pl.add_argument("action", choices=["list", "enable", "disable"])
    pl.add_argument("name", nargs="?")
    pl.add_argument("--at", default="org", help="org（全组织，默认）或员工 ID")
    pl.add_argument("--company")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    root = opc_resolver._find_root()
    if a.cmd == "build":
        if a.migrate:
            rep = os.path.join(root, "_AI工作区", "persona迁移报告.md")
            got = migrate(root, a.company, rep)
            for rel, kept, dropped in got:
                print(f"[migrate] {rel}：persona.md 保留 {kept} 行，去掉机制复制 {dropped} 行")
            print(f"[migrate] 共 {len(got)} 份；去掉的行逐条列在 {rep}" if got else "[migrate] 没有需要迁移的（都已有 persona.md）")
        res = build_all(root, a.company, a.force, a.dry_run)
        for st, who in res.items():
            print(f"[build] {st}：{len(who)} 份 {'、'.join(who[:8])}{'…' if len(who) > 8 else ''}")
        return 1 if res.get("hand-edited") and not a.force else 0
    if a.cmd == "plugin":
        cid = a.company or opc_resolver.all_company_ids(root)[0]
        home = opc_resolver.load_company(cid, root).home_abs
        if a.action == "list":
            off = disabled_packs(root)
            for layer, _ in opc_model._skill_layers_with_scope(home):
                for sk in opc_model.list_skills(layer):
                    if "template" in layer:
                        continue
                    ext = [x for x in (RULES, MANIFEST) if (Path(sk["dir"]) / x).is_file()]
                    if ext:
                        print(f"- {sk['name']}｜{opc_model._layer_label(home, layer)}｜{'、'.join(ext)}"
                              f"{'｜全组织已关闭' if sk['name'] in off else ''}")
            return 0
        if not a.name:
            ap.error("enable/disable 需要插件名")
        if a.at == "org":
            target = Path(root) / "opc.toml"
        else:
            emps, _ = _employees(root, cid)
            e = next((x for x in emps if x["eid"].lower() == a.at.lower()), None)
            if e is None:
                ap.error(f"花名册里没有 {a.at}")
            target = Path(e["dir"]) / "employee.toml"
        changed = set_disabled(target, a.name, a.action == "disable")
        print(f"[plugin] {'已' if changed else '本就'}{'关闭' if a.action == 'disable' else '开启'} {a.name}（{a.at}）")
        if changed:
            res = build_all(root)
            print(f"[plugin] 已重建 AGENTS：{len(res.get('built', []))} 份")
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
