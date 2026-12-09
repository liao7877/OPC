#!/usr/bin/env python3
"""OPC 员工包：把一位员工的「岗位能力」打包带走、装进另一家公司、随版本升级（P3）。

员工目录分两层：
  Profile（可移植，进包）：persona.md、workflow.md、skills/、标了 portable: true 的 knowledge 条目、
                           lessons.md（经验蒸馏）、employee.toml 的 [runtime]（去掉本机路径）
  Instance（本公司私有，永不进包）：memory/、workspace/、其余 knowledge/、项目归属 [[projects]]、
                           工位卡、平台配置、私有清单里点名的文件

    python opc.py employee pack E0014 [--version 1.0.0] [--redact]   打包（先扫隐私，命中即拦）
    python opc.py employee install <包.zip> [--role 岗位名] [--dry-run] 安装为新员工（新编号、登记花名册、生成 AGENTS）
    python opc.py employee upgrade E0014 <包.zip> [--dry-run]          升级 Profile 层（本地改过的文件不覆盖）
    python opc.py employee distill E0014                               从 memory 提炼 lessons.md 候选（人审）
    python opc.py employee distill E0014 --accept <候选文件>           把勾选 [x] 的条目并入 lessons.md
    python opc.py employee scan <目录或文件>                           只跑隐私扫描

隐私扫描（默认拦截，fail-closed）：
  · 路径：opc_privacy 私有段 + 仓库根 `.opc-private-paths.txt` 点名的文件 → 不进包（报告里列出）
  · 硬拦：密钥 / Token / 私钥 / 带值的密码 → 必须改源文件，--redact 也不放行
  · 拦截（--redact 可在包内替换为占位符，源文件不动）：邮箱、手机号、本机绝对路径、IP、
    members.toml（私有）里的成员姓名称呼与 [privacy] terms
  · 提示：网址、实体编号（E0004/T001/TSK… 在别的公司不存在）、二进制文件
报告写 PACK_REPORT；人看过再决定（P28：机器只发现）。
"""
from __future__ import annotations

import opc_runtime

opc_runtime.ensure_supported()

import datetime  # noqa: E402
import hashlib  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402
import tomllib  # noqa: E402
import zipfile  # noqa: E402
from pathlib import Path  # noqa: E402

import opc_model  # noqa: E402
import opc_privacy  # noqa: E402
import opc_resolver  # noqa: E402

MANIFEST = "opc-employee.toml"
FORMAT = 1
PROFILE_FILES = ("persona.md", "workflow.md", "lessons.md")
SKIP_SKILL = {"INDEX.md"}
RUNTIME_DROP = {"mcp_config", "extra_dirs"}            # 本机路径类，进包没意义还泄露目录结构
MAX_FILE = 2 * 1024 * 1024
CID_TOKEN = "{cid}"
EID_TOKEN = "{eid}"

# ---------------------------------------------------------------- 隐私扫描
SECRET_RULES = [
    ("私钥", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("API Key", re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
                           r"AKIA[0-9A-Z]{16}|xox[abpr]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{30,})")),
    ("带值的凭据", re.compile(r"(?i)(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|密码|口令)"
                         r"\s*[:=：]\s*[\"']?(?!<|【|\{|\$|\*{3}|x{3}|…|\.\.\.)[^\s\"'`，。；,;]{6,}")),
]
BLOCK_RULES = [
    ("邮箱", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "【邮箱】"),
    ("手机号", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "【手机号】"),
    ("本机绝对路径", re.compile(r"(?:/Users/|/home/)[^/\s`'\"）)]+|[A-Za-z]:\\\\?Users\\\\?[^\\\s`'\"]+"), "【本机路径】"),
    ("IP 地址", re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])"), "【IP】"),
]
WARN_RULES = [
    ("网址", re.compile(r"https?://[^\s)>\]`'\"]+")),
    ("实体编号", re.compile(r"(?<![A-Za-z0-9])(?:C\d{3}|E\d{4}|T\d{3}|P\d{4}|TSK\d{3,5})(?![A-Za-z0-9])")),
]
_SAFE_EMAIL = re.compile(r"@(?:example\.(?:com|org|net)|users\.noreply\.github\.com)$", re.I)
_SAFE_IP = {"127.0.0.1", "0.0.0.0", "255.255.255.255"}
_SAFE_URL = re.compile(r"https?://(?:127\.0\.0\.1|localhost|example\.(?:com|org))", re.I)


def privacy_terms(root: str) -> list[str]:
    """要拦的专有名词，只从私有文件 members.toml 读：成员姓名/称呼 + [privacy] terms（公司名、客户名等）。
    不放 opc.toml——它随仓库公开，把私有词写进去本身就是泄露。"""
    out = []
    try:
        mem = tomllib.loads(Path(root, "members.toml").read_text(encoding="utf-8"))
        for m in (mem.get("members") or {}).values():
            out += [str(m.get(k)) for k in ("name", "call") if m.get(k)]
        out += [str(t) for t in (mem.get("privacy") or {}).get("terms") or []]
    except (OSError, tomllib.TOMLDecodeError):
        pass
    return sorted({t.strip() for t in out if len(t.strip()) >= 2}, key=len, reverse=True)


def _ip_ok(s: str) -> bool:
    parts = s.split(".")
    return s in _SAFE_IP or any(int(p) > 255 for p in parts) or parts[0] == "0"


def scan_text(text: str, terms=()) -> list[dict]:
    """-> [{level: secret|block|warn, kind, line, hit}]。"""
    out = []
    for no, line in enumerate(text.splitlines(), 1):
        for kind, rx in SECRET_RULES:
            for m in rx.finditer(line):
                out.append({"level": "secret", "kind": kind, "line": no, "hit": m.group(0)[:12] + "…"})
        for kind, rx, _ in BLOCK_RULES:
            for m in rx.finditer(line):
                h = m.group(0)
                if (kind == "邮箱" and _SAFE_EMAIL.search(h)) or (kind == "IP 地址" and _ip_ok(h)):
                    continue
                out.append({"level": "block", "kind": kind, "line": no, "hit": h})
        for t in terms:
            if t in line:
                out.append({"level": "block", "kind": "姓名/专有名词", "line": no, "hit": t})
        for kind, rx in WARN_RULES:
            for m in rx.finditer(line):
                if kind == "网址" and _SAFE_URL.match(m.group(0)):
                    continue
                out.append({"level": "warn", "kind": kind, "line": no, "hit": m.group(0)})
    return out


def redact(text: str, terms=()) -> str:
    for kind, rx, ph in BLOCK_RULES:
        def _sub(m, kind=kind, ph=ph):
            h = m.group(0)
            if (kind == "邮箱" and _SAFE_EMAIL.search(h)) or (kind == "IP 地址" and _ip_ok(h)):
                return h
            return ph
        text = rx.sub(_sub, text)
    for t in terms:
        text = text.replace(t, "【专有名词】")
    return text


def templatize(text: str, cid: str, eid: str = "") -> str:
    """本公司编号 → {cid}、本人编号 → {eid} 占位，装到别的公司时换成对方的编号。"""
    text = (text.replace(f"opc://company:{cid}/", f"opc://company:{CID_TOKEN}/")
                .replace(f"companies/{cid}/", f"companies/{CID_TOKEN}/"))
    return re.sub(rf"(?<![A-Za-z0-9]){eid}(?![A-Za-z0-9])", EID_TOKEN, text) if eid else text


# ---------------------------------------------------------------- 收集 Profile
def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _is_text(data: bytes) -> bool:
    try:
        data.decode("utf-8")
        return b"\x00" not in data
    except UnicodeDecodeError:
        return False


def _runtime_toml(emp_dir) -> str:
    """employee.toml 只带 [runtime]（去本机路径）；项目归属是本公司的事，装好后由对方填。"""
    p = Path(emp_dir) / "employee.toml"
    rt = {}
    if p.is_file():
        try:
            rt = tomllib.loads(p.read_text(encoding="utf-8")).get("runtime") or {}
        except tomllib.TOMLDecodeError:
            rt = {}
    lines = ["# 员工包带来的运行时档案；[[projects]] 项目归属由安装方按本公司填写。", "[runtime]"]
    for k, v in rt.items():
        if k not in RUNTIME_DROP:
            lines.append(f"{k} = {json.dumps(v, ensure_ascii=False)}")
    return "\n".join(lines) + "\n"


def profile_files(root: str, emp_dir) -> tuple[dict, list[str]]:
    """-> ({包内路径: bytes}, 因私有规则排除的路径)。"""
    emp = Path(emp_dir)
    patterns, ids = opc_privacy.policy(root)
    files, excluded = {}, []

    def take(p: Path):
        rel = p.relative_to(emp).as_posix()
        try:
            repo_rel = Path(os.path.realpath(p)).relative_to(os.path.realpath(root)).as_posix()
        except ValueError:
            repo_rel = rel
        if opc_privacy.private_path(rel, patterns, ids) or opc_privacy.private_path(repo_rel, patterns, ids):
            excluded.append(rel)
            return
        if p.stat().st_size > MAX_FILE:
            excluded.append(f"{rel}（超过 2MB）")
            return
        files[rel] = p.read_bytes()

    for name in PROFILE_FILES:
        if (emp / name).is_file():
            take(emp / name)
    skills = emp / "skills"
    for p in sorted(skills.rglob("*")) if skills.is_dir() else []:
        rel = p.relative_to(skills).parts
        if p.is_file() and not p.is_symlink() and p.name not in SKIP_SKILL and rel[0] not in ("_retired",) \
                and not any(x.startswith(".") for x in rel) and p.name != ".DS_Store":
            take(p)
    kb = emp / "knowledge"
    for p in sorted(kb.rglob("*.md")) if kb.is_dir() else []:
        fm = opc_model.parse_frontmatter(opc_model._read(p))[0]
        if str(fm.get("portable") or "").lower() in ("true", "yes", "1"):
            take(p)
    files["employee.toml"] = _runtime_toml(emp_dir).encode("utf-8")
    return files, excluded


# ---------------------------------------------------------------- 打包
def _employee(root: str, cid: str, eid: str) -> dict:
    import opc_ask
    emp = opc_ask.match_employee(opc_ask.list_employees(cid, root), eid)
    if not emp:
        raise SystemExit(f"[employee] {cid} 里找不到员工「{eid}」")
    return emp


def _report(path: Path, title: str, findings: dict, excluded: list[str], extra: list[str]) -> None:
    lines = [f"# {title}", "", f"生成：{datetime.datetime.now():%Y-%m-%d %H:%M}", ""]
    lines += extra
    if excluded:
        lines += ["", "## 按私有规则排除（不进包）", *[f"- {x}" for x in excluded]]
    for level, head in (("secret", "## 硬拦：密钥/凭据（改源文件后重打；--redact 不放行）"),
                        ("block", "## 拦截：个人信息与本机痕迹（改源文件，或加 --redact 在包内替换）"),
                        ("warn", "## 提示：装到别的公司可能失效或外泄的内容（人看一眼）")):
        rows = [(f, h) for f, hs in findings.items() for h in hs if h["level"] == level]
        if rows:
            lines += ["", head]
            lines += [f"- {f}:{h['line']} {h['kind']}：`{h['hit']}`" for f, h in rows[:200]]
    if not any(findings.values()):
        lines += ["", "隐私扫描：未发现问题。"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def pack(root: str, cid: str, eid: str, version: str = "", out_dir: str | None = None,
         do_redact: bool = False) -> dict:
    """-> {ok, zip, report, blocked:{secret,block,warn}}。有拦截项不出包（fail-closed）。"""
    emp = _employee(root, cid, eid)
    files, excluded = profile_files(root, emp["dir"])
    terms = privacy_terms(root)
    findings, binaries = {}, []
    for rel, data in list(files.items()):
        if not _is_text(data):
            binaries.append(rel)
            findings[rel] = [{"level": "warn", "kind": "二进制文件（未扫描）", "line": 0, "hit": rel}]
            continue
        text = templatize(data.decode("utf-8"), cid, emp["eid"])
        hs = scan_text(text, terms)
        if do_redact and any(h["level"] == "block" for h in hs):
            text = redact(text, terms)
            for h in hs:
                if h["level"] == "block":
                    h["level"], h["kind"] = "warn", f"{h['kind']}（包内已替换）"
        files[rel] = text.encode("utf-8")
        if hs:
            findings[rel] = hs
    n = {lv: sum(1 for hs in findings.values() for h in hs if h["level"] == lv) for lv in ("secret", "block", "warn")}
    role = re.sub(r"[\\/:*?\"<>|\s]+", "-", emp["role"]).strip("-") or emp["eid"]
    version = version or _installed_version(emp["dir"]) or "1.0.0"
    out = Path(out_dir or Path(root) / "_AI工作区" / "员工包")
    stem = f"{role}-{version}"
    report = out / f"PACK_REPORT-{stem}.md"
    ok = n["secret"] == 0 and n["block"] == 0
    _report(report, f"员工包隐私报告：{role} v{version}", findings, excluded,
            [f"- 结论：{'可以打包' if ok else '已拦截，未出包'}（硬拦 {n['secret']}、拦截 {n['block']}、提示 {n['warn']}）",
             f"- 进包文件 {len(files)} 个；排除 {len(excluded)} 个" + ("；已用 --redact 在包内替换" if do_redact else "")])
    res = {"ok": ok, "report": str(report), "counts": n, "files": sorted(files), "excluded": excluded, "zip": ""}
    if not ok:
        return res
    manifest = ["# OPC 员工包清单（安装与升级据此校验）", f"format = {FORMAT}", f"name = {json.dumps(role, ensure_ascii=False)}",
                f"role = {json.dumps(emp['role'], ensure_ascii=False)}", f"version = {json.dumps(version)}",
                f"created = {json.dumps(f'{datetime.date.today():%Y-%m-%d}')}", "", "[files]"]
    manifest += [f"{json.dumps(rel, ensure_ascii=False)} = {json.dumps(_sha(data))}" for rel, data in sorted(files.items())]
    zpath = out / f"{stem}.opcpack.zip"
    out.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(MANIFEST, "\n".join(manifest) + "\n")
        for rel, data in sorted(files.items()):
            z.writestr(f"profile/{rel}", data)
    res["zip"] = str(zpath)
    return res


# ---------------------------------------------------------------- 读包
def read_pack(zpath) -> tuple[dict, dict]:
    """-> (清单, {包内路径: bytes})。校验格式、路径安全（防 zip slip）、哈希；包里有密钥直接拒收。"""
    with zipfile.ZipFile(zpath) as z:
        man = tomllib.loads(z.read(MANIFEST).decode("utf-8"))
        if man.get("format") != FORMAT:
            raise ValueError(f"不认识的员工包格式 {man.get('format')}（本机支持 {FORMAT}）")
        files = {}
        for rel, sha in (man.get("files") or {}).items():
            parts = Path(rel).parts
            if Path(rel).is_absolute() or ".." in parts or rel.startswith(("/", "\\")) or ":" in rel:
                raise ValueError(f"包内路径不安全：{rel}")
            data = z.read(f"profile/{rel}")
            if _sha(data) != sha:
                raise ValueError(f"文件校验不符（包被改过或损坏）：{rel}")
            files[rel] = data
    for rel, data in files.items():
        if _is_text(data) and any(h["level"] == "secret" for h in scan_text(data.decode("utf-8"))):
            raise ValueError(f"包里有密钥/凭据，拒收：{rel}")
    return man, files


def _materialize(data: bytes, cid: str, eid: str) -> bytes:
    if not _is_text(data):
        return data
    return data.decode("utf-8").replace(CID_TOKEN, cid).replace(EID_TOKEN, eid).encode("utf-8")


# ---------------------------------------------------------------- employee.toml [profile] 段
def _profile_section(man: dict, files: dict, cid: str, eid: str) -> str:
    lines = ["[profile]", "# 由员工包安装/升级维护：记录来源版本与每个 Profile 文件装入时的指纹（本地改过就不覆盖）",
             f"pack = {json.dumps(man['name'], ensure_ascii=False)}", f"version = {json.dumps(man['version'])}",
             f"installed = {json.dumps(f'{datetime.date.today():%Y-%m-%d}')}", "", "[profile.files]"]
    lines += [f"{json.dumps(rel, ensure_ascii=False)} = {json.dumps(_sha(_materialize(d, cid, eid)))}"
              for rel, d in sorted(files.items()) if rel != "employee.toml"]
    return "\n".join(lines) + "\n"


def _set_profile(toml_path: Path, section: str) -> None:
    text = toml_path.read_text(encoding="utf-8") if toml_path.is_file() else ""
    text = re.sub(r"(?ms)^\[profile(?:\.[^\]]+)?\]\n.*?(?=^\[(?!profile)|\Z)", "", text).rstrip("\n")
    opc_model.atomic_write(toml_path, (text + "\n\n" if text else "") + section)


def _installed(emp_dir) -> dict:
    p = Path(emp_dir) / "employee.toml"
    try:
        return tomllib.loads(p.read_text(encoding="utf-8")).get("profile") or {}
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _installed_version(emp_dir) -> str:
    return str(_installed(emp_dir).get("version") or "")


# ---------------------------------------------------------------- 安装
def _next_eid(root: str, cid: str) -> str:
    import opc_ask
    home = opc_resolver.load_company(cid, root).home_abs
    nums = [int(e["eid"][1:]) for e in opc_ask.list_employees(cid, root) if e["eid"][1:].isdigit()]
    nums += [int(m.group(1)) for d in os.listdir(home) if (m := re.match(r"^E(\d{4})", d))]
    return f"E{(max(nums) + 1 if nums else 1):04d}"


def _roster_add(roster: Path, row: str) -> None:
    lines = roster.read_text(encoding="utf-8").splitlines()
    last = max((i for i, ln in enumerate(lines) if re.match(r"^\|\s*E\d{4}\s*\|", ln)), default=None)
    if last is None:
        raise ValueError(f"花名册里没找到员工表：{roster}")
    lines.insert(last + 1, row)
    opc_model.atomic_write(roster, "\n".join(lines) + "\n")


def _refresh(root: str, cid: str) -> list[str]:
    """装/升级后：生成 AGENTS、重建技能索引、补披露链接、给新工位装钩子。每步独立容错。"""
    import contextlib
    done = []
    steps = [("生成 AGENTS.md", lambda: __import__("opc_build").build_all(root, cid, templates=False)),
             ("技能与知识索引", lambda: opc_model.sync_index(root, cid)),
             ("披露链接与规范链", lambda: (opc_resolver.ensure_links(root),
                                          __import__("opc_build").build_all(root, cid, templates=False))),
             ("会话钩子与派活配置", lambda: (opc_resolver.install_session_gates(root), opc_resolver.install_mcp_servers(root)))]
    for name, fn in steps:
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                fn()
            done.append(f"{name} ✓")
        except Exception as e:
            done.append(f"{name} ✗ {e}")
    return done


def install(root: str, cid: str, zpath: str, role: str = "", dry: bool = False) -> dict:
    man, files = read_pack(zpath)
    cfg = opc_resolver.load_company(cid, root)
    home = Path(cfg.home_abs)
    eid = _next_eid(root, cid)
    role = role or man.get("role") or man["name"]
    safe = re.sub(r'[\\/:*?"<>|\s]+', "-", role)
    dname = f"{eid}-AI员工-{safe}"
    dest = home / dname
    plan = {"eid": eid, "dir": str(dest), "role": role, "pack": man["name"], "version": man["version"],
            "files": sorted(files), "dry": dry}
    if dry:
        return plan
    if dest.exists():
        raise ValueError(f"目标目录已存在：{dest}")
    tpl = home / "templates" / "employee-template"
    if tpl.is_dir():
        shutil.copytree(tpl, dest, symlinks=True, ignore=shutil.ignore_patterns("AGENTS.md", ".DS_Store"))
    else:
        for d in ("memory", "workspace", "knowledge", "skills"):
            (dest / d).mkdir(parents=True, exist_ok=True)
        (dest / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
    for rel, data in files.items():
        if rel == "employee.toml":
            continue
        p = dest / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        data = _materialize(data, cid, eid)
        if rel == "persona.md" and role != man.get("role"):     # 改了岗位名：标题跟着改
            data = re.sub(rf"(?m)\A(# .*\| *){re.escape(str(man.get('role')))} *$", lambda m: m.group(1) + role,
                          data.decode("utf-8"), count=1).encode("utf-8")
        p.write_bytes(data)
    rt = files.get("employee.toml", b"").decode("utf-8")
    tpl_toml = dest / "employee.toml"
    base = tpl_toml.read_text(encoding="utf-8") if tpl_toml.is_file() else ""
    if rt.strip():
        base = re.sub(r"(?ms)^\[runtime\]\n.*?(?=^\[|\Z)", "", base).rstrip("\n")
        base = (base + "\n\n" if base else "") + rt
    opc_model.atomic_write(tpl_toml, base)
    _set_profile(tpl_toml, _profile_section(man, files, cid, eid))
    _roster_add(Path(cfg.roster_abs), f"| {eid} | {dname}/ | {role} | 在职 | - | - | "
                                      f"由员工包 {man['name']} v{man['version']} 安装（{datetime.date.today():%Y-%m-%d}）；项目归属待填 employee.toml |")
    plan["refresh"] = _refresh(root, cid)
    return plan


# ---------------------------------------------------------------- 升级
def upgrade(root: str, cid: str, eid: str, zpath: str, dry: bool = False, force_name: bool = False) -> dict:
    man, files = read_pack(zpath)
    emp = _employee(root, cid, eid)
    d = Path(emp["dir"])
    cur = _installed(d)
    if cur.get("pack") and cur["pack"] != man["name"] and not force_name:
        raise ValueError(f"{eid} 装的是「{cur['pack']}」，这个包是「{man['name']}」（确认要换岗位能力加 --force）")
    known = cur.get("files") or {}
    res = {"eid": emp["eid"], "from": cur.get("version") or "（未登记）", "to": man["version"],
           "replaced": [], "added": [], "kept_local": [], "removed": [], "dry": dry}
    stamp = f"{datetime.date.today():%Y%m%d}-v{res['from']}".replace("（未登记）", "unknown")
    backup = d / "_AI工作区" / f"升级备份-{stamp}"
    for rel, data in sorted(files.items()):
        if rel == "employee.toml":
            continue
        p, new = d / rel, _materialize(data, cid, emp["eid"])
        if not p.exists():
            res["added"].append(rel)
        elif p.read_bytes() == new or (rel in known and _sha(new) == known[rel]):
            continue                                # 已是新版，或上游这份没变（本地改动照留）
        elif rel in known and _sha(p.read_bytes()) == known[rel]:
            res["replaced"].append(rel)
        else:
            res["kept_local"].append(rel)          # 本地改过（或没有安装记录）：不覆盖，新版旁放 .upgrade-new
        if dry:
            continue
        if rel in res["kept_local"]:
            Path(f"{p}.upgrade-new").write_bytes(new)
            continue
        if p.exists():
            (backup / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, backup / rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(new)
    for rel, sha in known.items():                  # 旧版有、新版没有：没改过才移走（进备份）
        p = d / rel
        if rel not in files and p.is_file():
            if _sha(p.read_bytes()) == sha:
                res["removed"].append(rel)
                if not dry:
                    (backup / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(p), backup / rel)
            else:
                res["kept_local"].append(f"{rel}（新版已不含，本地改过，保留）")
    if not dry:
        _set_profile(d / "employee.toml", _profile_section(man, files, cid, emp["eid"]))
        res["backup"] = str(backup) if backup.exists() else ""
        res["refresh"] = _refresh(root, cid)
    return res


# ---------------------------------------------------------------- 经验蒸馏
def _memory_entries(text: str) -> list[tuple[str, str]]:
    out, cur, buf = [], None, []
    for ln in text.splitlines():
        if ln.startswith("## "):
            if cur and "".join(buf).strip():
                out.append((cur, "\n".join(buf).strip()))
            cur, buf = ln[3:].strip(), []
        elif cur is not None:
            buf.append(ln)
    if cur and "".join(buf).strip():
        out.append((cur, "\n".join(buf).strip()))
    return out


def distill(root: str, cid: str, eid: str) -> dict:
    """memory/MEMORY.md → lessons 候选（人审）。只提议：含个人信息的标出来，不自动并入（P28）。"""
    emp = _employee(root, cid, eid)
    d = Path(emp["dir"])
    mem = d / "memory" / "MEMORY.md"
    entries = _memory_entries(opc_model._read(mem)) if mem.is_file() else []
    have = set(re.findall(r"(?m)^## (.+)$", opc_model._read(d / "lessons.md"))) if (d / "lessons.md").is_file() else set()
    terms = privacy_terms(root)
    lines = [f"# {emp['eid']} {emp['role']} · 经验蒸馏候选（{datetime.date.today():%Y-%m-%d}）", "",
             "> 从 memory/MEMORY.md 提出的候选。lessons.md 会随员工包带给别的公司，只收**脱离本公司仍成立**的经验。",
             "> 审法：要收的把 `[ ]` 改成 `[x]`（可顺手改写正文去掉本公司细节），然后跑",
             f"> `python opc.py employee distill {emp['eid']} --accept <本文件>`。标 〔⚠️〕 的含个人信息/本机痕迹，改写后再勾（不改写会被拒收）。", ""]
    n = 0
    for title, body in entries:
        if title in have:
            continue
        hs = [h for h in scan_text(templatize(body, cid, emp["eid"]), terms) if h["level"] in ("secret", "block")]
        ids = [h for h in scan_text(body) if h["kind"] == "实体编号"]
        flag = (" 〔⚠️ " + "、".join(sorted({h["kind"] for h in hs})) + "〕") if hs else (" 〔提到实体编号，改写成通用说法〕" if ids else "")
        lines += [f"## [ ] {title}{flag}", "", body, ""]
        n += 1
    out = d / "_AI工作区" / f"lessons-候选-{datetime.date.today():%Y%m%d}.md"
    if n:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(lines), encoding="utf-8")
    return {"eid": emp["eid"], "candidates": n, "file": str(out) if n else "", "skipped_existing": len(have)}


def accept(root: str, cid: str, eid: str, cand: str) -> dict:
    emp = _employee(root, cid, eid)
    d = Path(emp["dir"])
    text = Path(cand).read_text(encoding="utf-8")
    picked = re.findall(r"(?ms)^## \[[xX]\] (.+?)\n(.*?)(?=^## \[|\Z)", text)
    lessons = d / "lessons.md"
    cur = opc_model._read(lessons) if lessons.is_file() else f"# {emp['role']} · 可移植经验（随员工包带走）\n"
    have = set(re.findall(r"(?m)^## (.+)$", cur))
    added, refused = [], []
    for title, body in picked:
        title = re.sub(r"\s*〔[^〕]*〕\s*$", "", title).strip()
        if title in have:
            continue
        if any(h["level"] in ("secret", "block") for h in scan_text(templatize(body, cid), privacy_terms(root))):
            refused.append(title)                    # 勾了但还含个人信息：不收，等改写
            continue
        cur = cur.rstrip("\n") + f"\n\n## {title}\n\n{body.strip()}\n"
        added.append(title)
    if added:
        opc_model.atomic_write(lessons, cur)
    return {"added": added, "refused": refused}


# ---------------------------------------------------------------- 自测
def selftest() -> int:
    import tempfile
    ok = True

    def check(name, cond):
        nonlocal ok
        print(f"  [{'✓' if cond else '✗'}] {name}")
        ok = ok and bool(cond)

    print("[employee] 自测")
    t = "联系 zhang.san@corp.cn 或 13812345678；资料在 /Users/alice/docs；服务器 10.2.3.4；示例 a@example.com 127.0.0.1"
    hs = scan_text(t, ["张三"])
    kinds = {h["kind"] for h in hs if h["level"] == "block"}
    check("扫描：邮箱/手机/本机路径/IP 拦截，示例地址放行", kinds == {"邮箱", "手机号", "本机绝对路径", "IP 地址"}
          and not any("example.com" in h["hit"] or h["hit"] == "127.0.0.1" for h in hs))
    sec = scan_text("api_key = sk-abcdefghijklmnopqrstu\npassword: hunter22x\n密码：<保管在1Password>")
    check("扫描：密钥与带值密码硬拦，占位写法放行", sum(h["level"] == "secret" for h in sec) == 3
          and not any(h["line"] == 3 for h in sec))
    check("扫描：姓名专有名词拦截、可替换", scan_text("找张三确认", ["张三"])[0]["level"] == "block"
          and redact("找张三确认 bob@corp.cn", ["张三"]) == "找【专有名词】确认 【邮箱】")
    check("模板化：本公司编号、本人编号换占位", templatize("# E0001 | 运维 opc://company:C009/skill/a companies/C009/x E00011",
                                                  "C009", "E0001") == "# {eid} | 运维 opc://company:{cid}/skill/a companies/{cid}/x E00011"
          and _materialize(b"{eid}@{cid}", "C002", "E0020") == b"E0020@C002")
    tmp = Path(tempfile.mkdtemp(prefix="opc_emp_"))
    try:
        root = tmp / "root"
        emp = root / "C009-x" / "E0001-x"
        (emp / "skills" / "ops" / "references").mkdir(parents=True)
        (emp / "skills" / "personal-workbench").mkdir(parents=True)
        (emp / "knowledge").mkdir()
        (emp / "memory").mkdir()
        (emp / "persona.md").write_text("# E0001 | AI员工 | 运维\n用 opc://company:C009/skill/ops\n", encoding="utf-8")
        (emp / "skills" / "ops" / "SKILL.md").write_text("---\nname: ops\n---\n巡检步骤\n", encoding="utf-8")
        (emp / "skills" / "INDEX.md").write_text("生成物", encoding="utf-8")
        (emp / "skills" / "personal-workbench" / "config.json").write_text("{}", encoding="utf-8")
        (emp / "knowledge" / "a.md").write_text("---\ntitle: a\nportable: true\n---\n通用经验\n", encoding="utf-8")
        (emp / "knowledge" / "b.md").write_text("---\ntitle: b\n---\n本公司细节\n", encoding="utf-8")
        (emp / "memory" / "MEMORY.md").write_text("# m\n\n## 坑一\n- 磁盘满先查日志\n\n## 坑二\n- 找 13812345678\n", encoding="utf-8")
        (emp / "employee.toml").write_text('[runtime]\npermission_mode = "acceptEdits"\nextra_dirs = ["/Users/alice"]\n'
                                           '\n[[projects]]\nid = "ops"\n', encoding="utf-8")
        (root / ".opc-private-paths.txt").write_text("*/skills/personal-workbench/config.json\n", encoding="utf-8")
        import unittest.mock as um
        with um.patch.object(opc_privacy, "policy", lambda r: (["*/skills/personal-workbench/config.json"], [])):
            files, excl = profile_files(str(root), emp)
        check("收集：只收 Profile 层，INDEX 生成物/非 portable 知识/私有清单文件不进包",
              set(files) == {"persona.md", "skills/ops/SKILL.md", "knowledge/a.md", "employee.toml"}
              and any("config.json" in x for x in excl))
        rt = files["employee.toml"].decode()
        check("收集：employee.toml 只带 runtime、去本机路径与项目归属", "permission_mode" in rt and "extra_dirs" not in rt
              and "projects" not in rt.replace("[[projects]] 项目归属", ""))
        man = {"name": "运维", "version": "1.0.0", "role": "运维"}
        sec = _profile_section(man, {"persona.md": b"x {cid}"}, "C002", "E0002")
        tp = tmp / "e.toml"
        tp.write_text('[runtime]\nmodel = ""\n\n[profile]\nversion = "0.1"\n\n[[projects]]\nid = "p"\n', encoding="utf-8")
        _set_profile(tp, sec)
        got = tomllib.loads(tp.read_text(encoding="utf-8"))
        check("档案：[profile] 段替换不伤 runtime/projects", got["profile"]["version"] == "1.0.0"
              and got["projects"][0]["id"] == "p" and got["profile"]["files"]["persona.md"] == _sha(b"x C002"))
        z = tmp / "p.zip"
        with zipfile.ZipFile(z, "w") as zz:
            zz.writestr(MANIFEST, f'format = 1\nname = "x"\nversion = "1"\n[files]\n"../evil" = "{_sha(b"1")}"\n')
            zz.writestr("profile/../evil", b"1")
        try:
            read_pack(z)
            check("读包：拒绝越界路径（zip slip）", False)
        except ValueError:
            check("读包：拒绝越界路径（zip slip）", True)
        ents = _memory_entries((emp / "memory" / "MEMORY.md").read_text(encoding="utf-8"))
        check("蒸馏：按 ## 拆记忆条目", [e[0] for e in ents] == ["坑一", "坑二"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("自测全部通过 ✓" if ok else "自测有失败 ✗")
    return 0 if ok else 1


# ---------------------------------------------------------------- CLI
def main(argv=None) -> int:
    import argparse
    opc_runtime.configure_output()
    ap = argparse.ArgumentParser(description="OPC 员工包：pack / install / upgrade / distill / scan")
    ap.add_argument("action", nargs="?", choices=["pack", "install", "upgrade", "distill", "scan"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--company", default="")
    ap.add_argument("--version", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--role", default="")
    ap.add_argument("--accept", default="")
    ap.add_argument("--redact", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.action:
        ap.print_help()
        return 2
    root = opc_resolver._find_root()
    if not root:
        print("[employee] 找不到 opc.toml")
        return 1
    cid = a.company or __import__("opc").infer_company()
    try:
        if a.action == "pack":
            r = pack(root, cid, a.args[0], a.version, a.out or None, a.redact)
            c = r["counts"]
            print(f"[employee] 进包 {len(r['files'])} 个文件，排除 {len(r['excluded'])} 个；硬拦 {c['secret']}、拦截 {c['block']}、提示 {c['warn']}")
            print(f"[employee] {'已出包：' + r['zip'] if r['ok'] else '已拦截，未出包'}；报告：{r['report']}")
            return 0 if r["ok"] else 1
        if a.action == "scan":
            terms = privacy_terms(root)
            target = Path(a.args[0])
            n = 0
            for p in ([target] if target.is_file() else sorted(target.rglob("*"))):
                if p.is_file() and p.stat().st_size <= MAX_FILE and _is_text(p.read_bytes()):
                    for h in scan_text(p.read_text(encoding="utf-8"), terms):
                        if h["level"] != "warn":
                            n += 1
                            print(f"  {h['level']:<6} {p}:{h['line']} {h['kind']}：{h['hit']}")
            print(f"[employee] 拦截级命中 {n} 处")
            return 1 if n else 0
        if a.action == "install":
            r = install(root, cid, a.args[0], a.role, a.dry_run)
            print(f"[employee] {'预演：将' if a.dry_run else '已'}安装为 {r['eid']} {r['role']}（{r['pack']} v{r['version']}）→ {r['dir']}")
            for x in r.get("refresh", []):
                print(f"  - {x}")
            return 0
        if a.action == "upgrade":
            r = upgrade(root, cid, a.args[0], a.args[1], a.dry_run, a.force)
            print(f"[employee] {r['eid']} {r['from']} → {r['to']}{'（预演）' if a.dry_run else ''}")
            for k, lab in (("replaced", "替换"), ("added", "新增"), ("removed", "移走（进备份）"), ("kept_local", "本地改过，未覆盖（新版放 .upgrade-new）")):
                if r[k]:
                    print(f"  {lab}：{'、'.join(r[k][:10])}")
            if r.get("backup"):
                print(f"  备份：{r['backup']}")
            return 0
        if a.action == "distill":
            if a.accept:
                r = accept(root, cid, a.args[0], a.accept)
                print(f"[employee] 并入 lessons.md {len(r['added'])} 条" + (f"；仍含个人信息未收：{'、'.join(r['refused'])}" if r["refused"] else ""))
                return 0
            r = distill(root, cid, a.args[0])
            print(f"[employee] {r['eid']} 候选 {r['candidates']} 条" + (f"：{r['file']}（勾选后 --accept）" if r["file"] else "（没有新经验）"))
            return 0
    except (ValueError, KeyError, IndexError, zipfile.BadZipFile) as e:
        print(f"[employee] {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
