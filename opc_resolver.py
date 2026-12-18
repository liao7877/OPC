#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
opc_resolver —— OPC 命名空间解析器（DI 容器 / 依赖倒置的落点）

职责（单一，不碰业务逻辑）：
  - 从 opc.toml（全局单例）+ 公司级覆盖，合并出「逻辑符号 -> 物理路径」映射
  - 把 opc:// URI 解析成真实文件系统路径（支持 company 范围实体 + org 范围文档）
  - check_links：链接器自检（全文扫描所有 opc:// 引用，改名后跑一次列出失效点）
  - sync_links：稳定锚 companies/<cid> 重指向（零参数，靠 company.md ID 发现）
  - doctor：init 自检门禁（Python 版本 / 稳定锚 / pre-commit / 命名空间）

高层 consumer（opc_dashboards.py / opc_tickets.py / AGENTS.md / skill 指令）只依赖
opc:// 符号，物理路径（目录名、布局）全部下沉到 opc.toml。改目录名 = 只改 opc.toml 一行。

零第三方依赖：仅标准库（tomllib, Python 3.11+）。内置 --selftest。

URI 契约（与 opc-namespace-design.md §3 一致）：
  opc://company:<cid>                  -> 公司根（真实目录或稳定锚）
  opc://company:<cid>/<key>            -> manifest 注册 key（workbench/roster/...）
  opc://company:<cid>/<etype>/<eid>    -> 实体（skill/team/project/employee，须存在）
  opc://company:<cid>/<etype>/<eid>/<sub...> -> 实体下子路径（逐级校验存在）
  opc://org[/<name>]                   -> OPC 根文档（前缀归一发现）
  解析失败一律 raise（FileNotFoundError / ValueError），绝不静默返回假路径。
"""
import json
import os
import re
import shutil
import sys
from opc_runtime import ensure_supported, configure_output
ensure_supported()
import tomllib
import subprocess

import opc_model    # 共享读取器（P25）；注释截断等口径与模型层共用一份实现

# 实体类型内置默认（目录名前缀约定）；唯一真相在 opc.toml [entity_types]，可整体覆盖。
# 加新实体类型（如客户/供应商）= manifest 加一行，resolver/生成器/巡检/结构自检自动跟随
# （2026-08-29 拍板：实体类型注册表落地，消除「前缀正则散落 4+ 处」）。
_DEFAULT_ENTITY_TYPES = {"employee": "E", "team": "T", "project": "P"}


def _safe_path(base, *parts):
    """Resolve a configured or URI-derived path without leaving its root."""
    base_real = os.path.realpath(os.path.abspath(base))
    candidate = base_real
    for part in parts:
        if not isinstance(part, str) or not part or os.path.isabs(part):
            raise ValueError(f"非法路径段：{part!r}")
        segments = part.replace("\\", "/").split("/")
        if any(segment in ("", ".", "..") for segment in segments):
            raise ValueError(f"非法路径段：{part!r}")
        candidate = os.path.join(candidate, *segments)

    candidate_real = os.path.realpath(os.path.abspath(candidate))
    try:
        inside = os.path.commonpath((base_real, candidate_real)) == base_real
    except ValueError:
        inside = False
    if not inside:
        raise ValueError(f"路径越界：{candidate}")
    return candidate


def safe_relative_path(base, rel, label="path"):
    """Public containment check for consumer paths relative to ``base``."""
    try:
        return _safe_path(base, rel)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} 不在允许范围内：{rel!r}") from exc


def entity_types(root=None):
    """实体类型注册表：{type: 目录名前缀}。manifest [entity_types] 覆盖默认值。"""
    reg = dict(_DEFAULT_ENTITY_TYPES)
    root = root or _find_root()
    if root:
        try:
            g = _load_toml(os.path.join(root, "opc.toml"))
            for k, v in g.get("entity_types", {}).items():
                reg[str(k)] = str(v)
        except Exception:
            pass    # manifest 缺失/损坏时回退默认（doctor 会另行报告）
    return reg


def _find_root():
    """从本文件向上找含 opc.toml 的目录（= OPC 根）。"""
    d = os.path.dirname(os.path.abspath(__file__))
    while True:
        if os.path.isfile(os.path.join(d, "opc.toml")):
            return d
        nd = os.path.dirname(d)
        if nd == d:
            return None
        d = nd


def _load_toml(p):
    with open(p, "rb") as f:
        return tomllib.load(f)


class CompanyConfig:
    """某公司命名空间：逻辑名 -> 绝对路径。"""

    def __init__(self, cid, root, merged):
        self.cid = cid
        self.root = root
        self.home = merged.get("home", cid)   # 默认 home = 公司 id
        self._m = merged

    # ---- 派生绝对路径（细节注入点）----
    @property
    def home_abs(self):
        return _safe_path(self.root, self.home)

    def _abs(self, key):
        rel = self._m.get(key)
        if rel is None:
            raise KeyError(f"未定义符号：opc://company:{self.cid}/{key}")
        return _safe_path(self.home_abs, rel)

    @property
    def workbench_abs(self):
        return self._abs("workbench")

    @property
    def tasks_data_abs(self):
        return self._abs("tasks_data")

    @property
    def roster_abs(self):
        p = self._abs("roster")
        if os.path.exists(p):
            return p
        # 自愈兜底（决策 #17）：manifest 的 roster 键写死总管物理目录名，总管目录
        # 被改名/迁移后失效——按总管 ID（{员工前缀}0000）前缀扫描现场发现。
        # 实体逻辑锚（ID 前缀扫描）同样兜住机制自身的最后一条物理路径依赖。
        reg = entity_types(self.root)
        epre = reg.get("employee", "E")
        home = self.home_abs
        if os.path.isdir(home):
            for e in sorted(os.listdir(home)):
                if re.match(rf"^{epre}0{{4,}}(?:-|$)", e) \
                        and os.path.isfile(os.path.join(home, e, "roster.md")):
                    return os.path.join(home, e, "roster.md")
        return p   # 自愈无果：返回原路径，让门禁按失效引用报出

    @property
    def roster_rel(self):
        """相对公司根的路径（供脚本 os.path.join(COMPANY_DIR, ...) 复用）。"""
        return self._m.get("roster")

    @property
    def affairs_abs(self):
        return self._abs("affairs")

    @property
    def page_templates_abs(self):
        return self._abs("page_templates")


def extract_company_id(text):
    """从 company.md 文本提取「公司 ID」值：去 markdown 加粗、截内联注释。
    注释截断唯一实现在 opc_model.strip_inline_comment（P25 共用）。
    公开 API：所有「从 company.md 认公司身份」的 consumer（生成器反查、
    巡检、计划任务脚本）统一走本函数，禁止各处私写正则（P25/P26），
    否则「ID 行带注释」这类输入在不同模块解析出不同结果。"""
    m = re.search(r'\*?\*?公司\s*ID\*?\*?\s*[:：]\s*\**\s*(\S+)', text)
    if not m:
        return None
    return opc_model.strip_inline_comment(m.group(1).strip().strip('*'))


def _discover_company_home(cid, root):
    """扫描发现式兜底：root 下找 company.md 中声明「公司 ID == cid」的目录。

    不依赖 opc.toml 的 home（物理路径细节），靠实体身份锚点（company.md 的 ID）
    现场认公司。对应 DIP：高层只认逻辑 ID，物理位置细节在此按身份发现。
    返回绝对路径，找不到返回 None。
    """
    if not root or not os.path.isdir(root):
        return None
    for entry in sorted(os.listdir(root)):
        d = os.path.join(root, entry)
        if not os.path.isdir(d):
            continue
        md = os.path.join(d, "company.md")
        if not os.path.isfile(md):
            continue
        got = extract_company_id(_read_file(md))
        if got and got == cid:
            return d
    return None


def load_company(cid, root=None):
    """读全局 + 公司级覆盖，合并返回 CompanyConfig（DI：细节在此注入）。

    严格性：cid 不在 manifest（且无法扫描发现）时直接抛错——宁可失败也不解析出假路径。
    自愈：opc.toml 的 home（物理路径）失效时，按 company.md 的「公司 ID」
    扫描发现真实目录——手动改公司目录名、忘了改 manifest 也能自动定位。
    root 可注入（自测临时根/多仓场景；默认以本模块位置定位 OPC 根）。
    """
    root = root or _find_root()
    if root is None:
        raise FileNotFoundError("未找到 opc.toml（OPC 根）")
    g = _load_toml(os.path.join(root, "opc.toml"))
    companies = g.get("company", {})
    defaults = companies.get("DEFAULT", {})
    if cid not in companies:
        # manifest 无此公司段：允许扫描发现兜底（如新建公司忘了写段），但发现不到即报错
        discovered = _discover_company_home(cid, root)
        if not discovered:
            raise FileNotFoundError(f"未知公司：{cid}（opc.toml 无 [company.{cid}] 段，扫描发现亦无 company.md 声明该 ID）")
        merged = {**defaults, "home": os.path.relpath(discovered, root)}
    else:
        override = companies.get(cid, {})
        merged = {**defaults, **override}        # 公司级覆盖全局
        if "home" not in merged:
            merged["home"] = cid
        # —— 自愈兜底：manifest home 失效 → 按 company.md 的 ID 扫描发现 ——
        home_abs = os.path.join(root, merged["home"])
        if not os.path.isdir(home_abs):
            discovered = _discover_company_home(cid, root)
            if discovered:
                merged["home"] = os.path.relpath(discovered, root)
    return CompanyConfig(cid, root, merged)


# ---------------------------------------------------------------------------
# 实体解析（约定式 + 扫描发现式）—— Repository / 查询抽象层
# ---------------------------------------------------------------------------

def resolve_company(company=None, company_dir=None):
    """生成器公共入口（D1 收敛，2026-08-29）：按 --company CID（走 manifest）或
    --dir 目录（反查 ID）返回 CompanyConfig；home 断链时明确报错。
    此前「读 company.md → 正则取 ID → load_company → 校验 home」在三份
    resolve_ctx 里各抄一遍——正是 P25 想消灭的漂移点。"""
    if company is None:
        if not company_dir:
            raise ValueError("需要 --company <cid> 或 --dir <公司根目录>")
        company_dir = os.path.abspath(company_dir)
        company = extract_company_id(read_text(os.path.join(company_dir, "company.md")))
        if not company:
            raise FileNotFoundError(f"{company_dir}/company.md 缺「公司 ID」声明，无法反查公司")
    cfg = load_company(company)
    if not os.path.isdir(cfg.home_abs):
        raise FileNotFoundError(
            f"公司 {company} 根不存在：{cfg.home_abs}（锚未建或目录被删）"
            f"→ 在 OPC 根跑 `python opc_resolver.py --ensure-links` 重建锚")
    return cfg


def _require_dir(path, what):
    """严格存在性校验：目录不存在即抛错（绝不返回假路径让悬空引用漏网）。"""
    if not os.path.isdir(path):
        raise FileNotFoundError(f"失效引用：{what} -> {path}（不存在）")
    return path


def _require_file(path, what):
    if not os.path.isfile(path):
        raise FileNotFoundError(f"失效引用：{what} -> {path}（不存在）")
    return path


class PrivateEntityUnavailable(FileNotFoundError):
    """A declared private entity is intentionally absent from this checkout."""

def private_entities(root=None):
    root = root or _find_root()
    data = _load_toml(os.path.join(root, "opc.toml"))
    declarations = data.get("private_entities", {})
    if not isinstance(declarations, dict):
        raise ValueError("private_entities must be a table")
    for key, item in declarations.items():
        if (not re.fullmatch(r"[A-Z]\d{3}/[a-z_]+/[A-Z]\d+", key)
                or not isinstance(item, dict)
                or item.get("availability") != "optional"
                or not isinstance(item.get("reason"), str) or not item["reason"].strip()):
            raise ValueError(f"Invalid private entity declaration: {key}")
    return declarations

def private_reference(uri, root=None):
    prefix = "opc:" + "//company:"
    if not uri.startswith(prefix):
        return None
    cid, _, tail = uri[len(prefix):].partition("/")
    parts = tail.split("/")
    if len(parts) < 2:
        return None
    item = private_entities(root).get("/".join([cid] + parts[:2]))
    return item if isinstance(item, dict) else None

def resolve_entity(cid, etype, eid, sub=None):
    """opc://company:C001/<type>/<id>[/<sub...>] -> 绝对路径。子路径逐级校验存在。"""
    cfg = load_company(cid)
    home = cfg.home_abs

    if etype == "skill":
        # 约定式：{home}/{skills}/{name}
        base = cfg._m.get("skills", "skills")
        p = _require_dir(_safe_path(home, base, eid),
                         f"opc://company:{cid}/skill/{eid}")
    elif etype in entity_types(cfg.root):
        # 校验 eid 与注册表前缀匹配（防 team/E0000 跨类错配；前缀真相在 [entity_types]）
        prefix = entity_types(cfg.root)[etype]
        if not re.match(rf"^{prefix}\d+$", eid):
            raise ValueError(f"实体 {etype}:{eid} 编号前缀不符（{etype} 应为 {prefix}+数字）")
        # 扫描发现式：home 下找 {id}-* 目录（实体即目录，id 是稳定前缀）
        if not os.path.isdir(home):
            raise FileNotFoundError(f"公司根不存在：{home}")
        hits = [e for e in sorted(os.listdir(home))
                if (e.startswith(eid + "-") or e == eid)]
        if len(hits) > 1:
            raise ValueError(f"实体 {etype}:{eid} 目录歧义：{home} 下多个匹配 {hits}（请改用唯一前缀）")
        if not hits:
            declaration = private_entities(cfg.root).get(f"{cid}/{etype}/{eid}", {})
            if declaration.get("availability") == "optional" and declaration.get("reason"):
                raise PrivateEntityUnavailable(f"私有实体未挂载：{cid}/{etype}/{eid}；原始资料未恢复")
            raise FileNotFoundError(
                f"未找到实体 {etype}:{eid}（扫描 {home} 无匹配 {eid}-*）")
        p = _require_dir(_safe_path(home, hits[0]), f"opc://company:{cid}/{etype}/{eid}")
    else:
        # 兼容 key 模式透传（opc://company:C001/workbench 等）；
        # 带子路径时校验存在（2026-08-30：知识库等文档引用，URI 首段=knowledge manifest key，子路径必须存在）
        if etype in cfg._m:
            if not eid:
                return cfg._abs(etype)
            p = _safe_path(cfg._abs(etype), eid, *(sub or []))
            if not os.path.exists(p):
                raise FileNotFoundError(
                    f"失效引用：opc://company:{cid}/{etype}/{eid}"
                    + (f"/{'/'.join(sub)}" if sub else "") + f" -> {p}（不存在）")
            return p
        raise ValueError(f"不支持的实体类型：{etype}（可用：skill 或注册表 {sorted(entity_types(cfg.root))} 或 manifest key）")

    if sub:
        # 子路径逐级校验（SKILL.md 等具体文件）
        cur = _safe_path(p, *sub)
        if not os.path.exists(cur):
            raise FileNotFoundError(f"失效引用：opc://company:{cid}/{etype}/{eid}/{'/'.join(sub)} -> {cur}（不存在）")
        return cur
    return p


def resolve(uri):
    """opc://... -> 绝对路径。支持 company 范围（key / 实体[+子路径]）与 org 范围文档。
    解析失败 raise，不静默。"""
    if uri.startswith("opc://company:"):
        rest = uri[len("opc://company:"):]
        cid, _, path = rest.partition("/")
        parts = [p for p in path.split("/") if p]
        if len(parts) == 0:
            cfg = load_company(cid)
            return _require_dir(cfg.home_abs, uri)
        if len(parts) == 1:
            if parts[0] == "agents":
                # 公司级规范文件（四级规范链，2026-08-31）：opc://company:C001/agents -> {home}/AGENTS.md
                return _require_file(os.path.join(load_company(cid).home_abs, "AGENTS.md"), uri)
            p = load_company(cid)._abs(parts[0])
            if not os.path.exists(p):
                raise FileNotFoundError(f"失效引用：{uri} -> {p}（不存在）")
            return p
        if len(parts) == 3 and parts[0] == "team" and parts[2] == "agents":
            # 团队级规范文件：规范链生成端写 team/<TID>/agents，解析端必须与之对齐。
            team_dir = resolve_entity(cid, "team", parts[1])
            return _require_file(os.path.join(team_dir, "AGENTS.md"), uri)
        return resolve_entity(cid, parts[0], parts[1], sub=parts[2:])

    if uri.startswith("opc://org"):
        # org 范围：OPC 根下文档，按 name 归一化前缀（去非字母数字、大小写不敏感）发现
        name = uri[len("opc://org"):].lstrip("/")
        root = _find_root()
        if not name:
            if root is None:
                raise FileNotFoundError("未找到 opc.toml（OPC 根）")
            return root
        if root and os.path.isdir(root):
            norm = lambda s: "".join(c for c in s.lower() if c.isalnum())
            target = norm(name)
            candidates = []
            for entry in sorted(os.listdir(root)):
                if entry.startswith("."):
                    continue
                base = os.path.splitext(entry)[0]
                n = norm(base)
                if n == target:              # 精确命中优先返回
                    return os.path.join(root, entry)
                if n.startswith(target):
                    candidates.append(entry)
            if len(candidates) == 1:
                return os.path.join(root, candidates[0])
            if candidates:                   # 绝不静默返回假路径：多命中报歧义
                raise FileNotFoundError(
                    f"org 引用有歧义：{name} 命中 {len(candidates)} 个文档 "
                    f"{'、'.join(candidates)}——请写到可唯一定位的名字")
        raise FileNotFoundError(f"未找到 org 文档：{name}")

    raise ValueError(f"不支持的 URI 方案：{uri}（可用：opc://company:<cid>/... 或 opc://org/...）")


# ---------------------------------------------------------------------------
# 链接器自检（check-links）：全文扫描所有 opc:// 引用
# ---------------------------------------------------------------------------

# 非组织文档目录（唯一真相，2026-12-09）：VCS / 依赖 / 平台缓存 / 可重建运行时产物。
# 所有全文 walk 都必须并上它——此前 7 处 walk 各写一份 skip 集合已漂移，
# 漏跳 .opc-data（看板 release 产物）曾让每次会话门禁多扫 6.4 万文件、慢 6 秒。
NON_DOC_DIRS = frozenset({".git", "node_modules", ".workbuddy", ".opc-data", ".opc-sync", ".opc-runtime"})

_REF_RE = re.compile(r'opc://[A-Za-z0-9_:<>\-/][^\s"`\'\)\]\}>，。；！？（）：、…]*')


def scan_refs(root):
    """遍历 root，收集**组织文档面**（DOC_EXTS：md/html/txt）里的 opc:// 引用 ->
    {uri: [(file, line), ...]}。

    - 代码/脚本（.py/.js/.bat/.ps1/.json/.toml）不在默认扫描面：里面的路径串是
      示例/实现细节，当真报断链只会烧 token（2026-08-31 新环境实测后收口；
      原「根层 opc_*.py 豁免」即此口径的特例，现统一为通用规则）
    - .md 的围栏代码块/行内 span 跳过（示例不是引用）
    - 排除中文标点结尾的误吸（正文裸写 URI 后接句号/逗号，不是引用的一部分）
    - 不可解码文件（GBK 等）以 latin-1 兜底读取而非静默跳过——门禁不假绿
    """
    refs = {}
    skip_dirs = NON_DOC_DIRS | {"_AI工作区"}
    exts = DOC_EXTS
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for fn in files:
            if not fn.lower().endswith(exts):
                continue
            fp = os.path.join(dirpath, fn)
            for i, line in _iter_prose_lines(fp):
                for m in _REF_RE.finditer(line):
                    uri = m.group(0)
                    if "<" in uri or ">" in uri:   # 文档示例占位，跳过
                        continue
                    if "..." in uri:                # 省略号示例（opc://company:C001/...），跳过
                        continue
                    if "{" in uri or uri.endswith(":"):
                        continue                    # f-string 模板/裸前缀（源码内），非真实引用
                    refs.setdefault(uri, []).append((fp, i))
    return refs


def audit_structure(root=None):
    """结构审计：把『company.md 锚点必须正确』这件维护职责从「人记忆」下沉到「工具门禁」。

    扫描 OPC 根下「像公司」的目录（含 company.md 或 workbench/），校验：
      - 必须有 company.md，且声明有效「公司 ID」（否则改名后无法被 sync_links 发现）；
      - 其 ID 必须在 opc.toml 的 [company.<cid>] 中有对应段（否则解析不到实体）。
    返回问题列表。被 check_links 调用，故 pre-commit 自动覆盖锚点漂移。
    """
    root = root or _find_root()
    issues = []
    if root is None or not os.path.isdir(root):
        return issues
    g = _load_toml(os.path.join(root, "opc.toml"))
    known_cids = {k for k in g.get("company", {}).keys() if k != "DEFAULT"}
    skip = {".git", "companies", ".workbuddy", "scripts",
            "create-company", "company-template"}
    declared = {}   # cid -> [目录名]：ID 全局唯一性校验（建司漏改模板 ID 时两处同 ID）
    for entry in sorted(os.listdir(root)):
        d = os.path.join(root, entry)
        if not os.path.isdir(d) or entry in skip:
            continue
        md = os.path.join(d, "company.md")
        has_md = os.path.isfile(md)
        has_wb = os.path.isdir(os.path.join(d, "workbench"))
        if not (has_md or has_wb):
            continue  # 非公司目录（普通文档/工具目录），跳过
        if not has_md:
            issues.append(f"孤儿公司目录：{entry}/ 缺 company.md，改名后将无法被 sync_links 发现")
            continue
        txt = _read_file(md)
        if not txt:
            issues.append(f"{entry}/company.md 不可读")
            continue
        cid = extract_company_id(txt)
        if not cid:
            issues.append(f"{entry}/company.md 缺「公司 ID」声明，无法被发现")
            continue
        declared.setdefault(cid, []).append(entry)
        if known_cids and cid not in known_cids:
            issues.append(
                f"{entry}/company.md 声明公司 ID={cid}，但 opc.toml 无 [company.{cid}] 段")
    for cid, dirs in sorted(declared.items()):
        if len(dirs) > 1:
            issues.append(
                f"公司 ID={cid} 被多个目录声明：{dirs}（ID 全局唯一；建司时漏改模板 ID？）")
    return issues


def all_company_ids(root=None):
    """manifest 中声明的全部公司 ID（不含 DEFAULT）。"""
    root = root or _find_root()
    if root is None:
        return []
    g = _load_toml(os.path.join(root, "opc.toml"))
    return [k for k in g.get("company", {}) if k != "DEFAULT"]


# ---------------------------------------------------------------------------
# 裸路径散文扫描（决策 #17，2026-08-29）：显示名与物理路径解耦的执行半边。
# 机制口径：实体目录名 ID-only（允许遗留 -名称 后缀），显示名唯一真相在
# roster 岗位列 / team.md·project.md「名称」字段；正文若裸写目录名（P26 反模式），
# 该名必须与现存目录全名一致，否则视为失效引用——改名/迁移后的散文漂移由门禁兜住。
# ---------------------------------------------------------------------------

# 目录名字符集：ASCII 字母数字/下划线/连字符 + CJK（「E0001」形态）。
# 连字符也在集合内，故「E0001-*」「E0000-/」这类通配/半截写法因后段为空自动不匹配。
_DIRNAME_CHARS = r"[A-Za-z0-9_\u4e00-\u9fff\-]"
# 匹配时前面不能紧贴 ASCII 字母数字/下划线（防 TSK00010 里的 K00010 误吸；中文紧邻允许）

# 文档面行过滤：md 围栏代码块与行内 span 是示例文本，不是引用（误报=token 成本）
_MD_FENCE_RE = re.compile(r"^\s{0,3}(?:```|~~~)")
_INLINE_SPAN_RE = re.compile(r"`[^`]*`")

# 门禁/heal 的默认文件面：组织文档。代码与脚本（.py/.js/.bat/.ps1/.json/.toml）
# 退出散文门禁——里面的路径串是示例/实现细节，代码的正确性由自测与运行保证，
# 由文档扫描器管辖只会制造误报（2026-08-31 新环境实测后收口）
DOC_EXTS = (".md", ".html", ".txt")


def _skip_selftest(lines):
    """跳过 .py 的 selftest 函数体——夹具目录名是测试数据（与散文扫描同口径）。"""
    in_test = False
    for i, line in enumerate(lines, 1):
        if re.match(r"^\s*def selftest\(", line):
            in_test = True
            continue
        if in_test and re.match(r"^(def |class |if __name__)", line):
            in_test = False      # 出了 selftest 区，当行照常扫描
        if in_test:
            continue
        yield i, line


def _live_entity_dir_names(root):
    """现存公司/实体目录名集合（散文扫描的合法性判据）。
    公司名取扫描发现的真实目录（锚 companies/<cid> 的 basename 只是 ID）；"""
    live = set()
    prefixes = sorted(set(entity_types(root).values()) | {"C"})
    ent_re = re.compile(rf"^({'|'.join(prefixes)})\d{{3,}}(?:-.+)?$")
    for cid in all_company_ids(root):
        try:
            real = _discover_company_home(cid, root)
            if not real:
                real = load_company(cid).home_abs
        except Exception:
            continue
        live.add(os.path.basename(os.path.normpath(real)))
        try:
            entries = os.listdir(real)
        except OSError:
            continue
        for e in entries:
            if os.path.isdir(os.path.join(real, e)) and ent_re.match(e):
                live.add(e)
    return live


def _iter_prose_lines(fp):
    """逐行产出 (line_no, line)——**门禁扫描面 = 组织文档面**（2026-08-31 口径收口）。

    新环境实测教训：agent 把带路径的**示例**写进脚本或文档代码块（纯文本参考、
    不是真实引用），扫描器当真报断链，agent 被迫排查——误报是实打实的 token 成本。
    本函数是散文类扫描/heal 的唯一行来源，口径：
    - .md：围栏代码块（``` / ~~~）整块跳过；行内反引号 span 先剥除——示例不是引用
    - .py：selftest 函数体跳过（夹具是假数据不是组织文档；门禁默认已不扫 .py，
      此口径供 heal / 潜在深扫保持同构）
    - UTF-8 失败以 latin-1 兜底（门禁不假绿）。
    """
    try:
        fh = open(fp, encoding="utf-8")
    except OSError:
        return
    try:
        is_md = fp.lower().endswith(".md")
        in_fence = False
        if fp.lower().endswith(".py"):
            yield from _skip_selftest(fh)
            return
        for i, line in enumerate(fh, 1):
            if is_md:
                if _MD_FENCE_RE.match(line):
                    in_fence = not in_fence
                    continue
                if in_fence:
                    continue
                line = _INLINE_SPAN_RE.sub("", line)
            yield i, line
    except UnicodeDecodeError:
        try:
            with open(fp, encoding="latin-1") as fh2:
                if fp.lower().endswith(".py"):
                    yield from _skip_selftest(fh2)
                    return
                for i, line in enumerate(fh2, 1):
                    yield i, line
        except OSError:
            return
    except OSError:
        return
    finally:
        fh.close()


def scan_stale_dir_refs(root=None):
    """扫描**组织文档面**正文裸写的 {C|E|T|P}+数字-<名称> 目录名，不匹配任何现存目录即报失效。
    跳过 companies/（锚命名空间）与 company-template/（示例占位）、scripts/、.zcode/、_AI工作区/；
    代码文件不在扫描面（DOC_EXTS 口径——示例文本当真引用只会烧 token）。"""
    root = root or _find_root()
    if root is None or not os.path.isdir(root):
        return []
    live = _live_entity_dir_names(root)
    if not live:
        return []
    prefixes = "".join(sorted(set(entity_types(root).values()) | {"C"}))
    pat = re.compile(rf"(?<![A-Za-z0-9_])[{prefixes}]\d{{3,}}-(?![{prefixes}]\d{{3,}}){_DIRNAME_CHARS}*[A-Za-z0-9_一-鿿]")
    issues = []
    skip_dirs = NON_DOC_DIRS | {"companies", "company-template", "scripts", ".zcode",
                                "_AI工作区"}   # 与 scan_refs 同口径：临时工作区（构建副本/venv）不是组织文档面
    exts = DOC_EXTS
    seen = set()   # 同名多处失效只报首见（file,line），避免刷屏
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for fn in files:
            if not fn.lower().endswith(exts):
                continue
            fp = os.path.join(dirpath, fn)
            rel = os.path.relpath(fp, root)
            if _heal_excluded(rel):
                continue   # 历史留痕区（worklog/memory/archive）豁免：旧名是历史事实，不进门禁
            for i, line in _iter_prose_lines(fp):
                for m in pat.finditer(line):
                    name = m.group(0)
                    if name in live or name in seen:
                        continue
                    seen.add(name)
                    issues.append(
                        f"散文裸路径失效：{name} @ {rel}:{i}"
                        f"（不匹配任何现存目录名；若是刚改名，跑 `python opc_resolver.py "
                        f"--heal-entity-refs` 一键改写全文旧名）")
    return issues


# ---------------------------------------------------------------------------
# 实体改名与自愈（决策 #17，2026-08-29 修订）：保留自解释目录名（{ID}-{说明}），
# 「改名零改动」由两半构成——
#   引用半边 = 实体 ID 逻辑锚（前缀扫描发现）：opc:// 引用、看板生成、实体卡发现
#             在物理目录改名后天然透明，零动作自愈；
#   机械半边 = 本模块：OS 链接重建 / roster 登记列同步 / 看板数据重生成 / 散文旧名
#             按 ID 映射改写（--rename-entity 一条龙；手动改名后跑 --heal-entity-refs）。
# 历史留痕区（worklog / memory / archive）只报不改——旧名是历史事实，「只增不删」。
# ---------------------------------------------------------------------------

_HEAL_PROTECT_DIRS = {"memory", "archive"}          # 历史留痕区目录名（目录树任一层命中即排除）
_HEAL_PROTECT_FILES = {"worklog.md"}                # 历史留痕文件名
_HEAL_SKIP_DIRS = NON_DOC_DIRS | {"companies", ".zcode", "company-template", "_AI工作区"}    # 非组织文档/受管锚/模板母版
_HEAL_SKIP_EXT_GENERATED = ("-data.js", "tasks-data.json")
_DIRNAME_CHARS = r"[A-Za-z0-9_\u4e00-\u9fff\-]"     # 与散文扫描同口径


def _company_entity_dirs(root, cid):
    """一家公司 {实体ID: 现存目录名}。多公司同 ID 各归各公司（公司目录天然隔离）。"""
    prefixes = sorted(set(entity_types(root).values()))
    out = {}
    try:
        home = load_company(cid, root).home_abs
    except Exception:
        return out
    if not os.path.isdir(home):
        return out
    for e in sorted(os.listdir(home)):
        m = re.match(rf"^({'|'.join(prefixes)})(\d{{3,}})(?:-|$)", e)
        if m and os.path.isdir(os.path.join(home, e)):
            out[m.group(1) + m.group(2)] = e
    return out


def _all_entity_dir_names(root):
    """全部公司 {实体ID: [现存目录名...]}——同 ID 跨公司并存时一个 ID 对多个名字。"""
    out = {}
    for cid in all_company_ids(root):
        for eid, name in _company_entity_dirs(root, cid).items():
            out.setdefault(eid, set()).add(name)
    return {k: sorted(v) for k, v in out.items()}


# 多公司同 ID 的旧名归司判定次序（决策 #17 多公司兼容，2026-08-29）：
#   ① 行内显式公司上下文（companies/<cid>/ 或 opc://company:<cid>/ 前缀）
#   ② 文件物理位置所在公司（公司目录内的文件默认说本公司的事）
#   ③ 全局唯一（该 ID 只存在于一家公司）
#   ④ 仍定不了 → 拒绝猜测，报人工并给出候选（绝不跨公司误改）
_CONTEXT_ANCHOR_RE = re.compile(
    "companies/([A-Za-z0-9_]+)/|" + "opc:" + "//company:([A-Za-z0-9_]+)/")   # 字面量拆写：防全文扫描把源码里的 URI 样例当真引用（P26 门禁自洁净）


def _line_company(line):
    """行内显式公司上下文（跨公司引用的标准写法自带归属）。"""
    for m in _CONTEXT_ANCHOR_RE.finditer(line):
        c = m.group(1) or m.group(2)
        if c and c != "DEFAULT":
            return c
    return None


def _heal_excluded(path_rel):
    parts = path_rel.replace("\\", "/").split("/")
    if any(p in _HEAL_PROTECT_DIRS for p in parts):
        return True
    if os.path.basename(path_rel) in _HEAL_PROTECT_FILES:
        return True
    if any(p.startswith("workspace") and p.endswith("worklog.md") for p in parts):
        return True
    return False


def rewrite_stale_entity_names(root=None, dry_run=False, forced_map=None):
    """散文旧名自愈：正文中已不存在的实体目录名映射到现存目录名后改写。
    多公司兼容（2026-08-29）：同 ID 跨公司并存时按「行内锚前缀 > 文件所在公司 >
    全局唯一」归司，仍定不了拒绝猜测、报人工并给出候选——绝不跨公司误改。
    forced_map：{旧目录名: 新目录名}——--rename-entity 显式给出，优先且无歧义。
    现存目录名受保护（先占位后还原），不会误改前缀重叠的活名；.py 的 selftest
    夹具区跳过（与散文扫描同口径）。
    返回 (done:[(file, old, new)], skipped:[(file, old, reason)], issues:[str])。"""
    root = root or _find_root()
    if root is None:
        return [], [], []
    live_by_id = _all_entity_dir_names(root)
    live_names = {n for v in live_by_id.values() for n in v}
    ent_maps = {cid: _company_entity_dirs(root, cid) for cid in all_company_ids(root)}
    home_names = []
    for cid in all_company_ids(root):
        try:
            base = os.path.basename(os.path.normpath(load_company(cid, root).home_abs)).lower()
        except Exception:
            continue
        home_names.append((cid, base))
    prefixes = "".join(sorted(set(entity_types(root).values())))
    stale_re = re.compile(rf"(?<![A-Za-z0-9_])[{prefixes}]\d{{3,}}-(?![{prefixes}]\d{{3,}}){_DIRNAME_CHARS}*[A-Za-z0-9_一-鿿]")
    id_re = re.compile(r"^([A-Z])\d{3,}")
    exts = DOC_EXTS   # 与散文扫描同口径：代码文件的路径串是示例，不改写也不报

    def resolve_target(old, ln, rel):
        """单个旧名 -> (新目录名或 None, 歧义说明或 None)。None = 保持原文。"""
        if forced_map and old in forced_map:
            return forced_map[old], None
        m = id_re.match(old)
        if not m:
            return None, None
        eid = m.group(0)
        line_cid = _line_company(ln)
        if line_cid:
            ent = ent_maps.get(line_cid, {})
            if eid in ent:
                return (ent[eid], None) if ent[eid] != old else (None, None)
            return None, f"{old}：行内锚到公司 {line_cid} 但该公司无此 ID（不跨司猜测，请人工核对）"
        rel_norm = rel.replace(os.sep, "/").lower()
        file_cid = next((c for c, base in home_names if rel_norm.startswith(base + "/")), None)
        if file_cid:
            ent = ent_maps.get(file_cid, {})
            if eid in ent:
                return (ent[eid], None) if ent[eid] != old else (None, None)
        cands = live_by_id.get(eid, [])
        if len(cands) == 1:
            return (cands[0], None) if cands[0] != old else (None, None)
        if len(cands) > 1:
            return None, f"{old}：多公司同 ID（{eid} 存在于多家公司且无行内/文件上下文），候选 {' / '.join(cands)}——请人工指定"
        return None, None

    file_records = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in _HEAL_SKIP_DIRS]
        for fn in files:
            if not fn.lower().endswith(exts) or fn.endswith(_HEAL_SKIP_EXT_GENERATED):
                continue
            fp = os.path.join(dirpath, fn)
            rel = os.path.relpath(fp, root)
            try:
                text = _read_file(fp)
            except Exception:
                continue
            if not text:
                continue
            lines = text.splitlines(keepends=True)
            scanned = {i: ln for i, ln in _iter_prose_lines(fp) if i <= len(lines)}
            hits = set()
            for ln in scanned.values():
                hits.update(m.group(0) for m in stale_re.finditer(ln))
            hits = {h for h in hits if h not in live_names}
            if hits:
                file_records.append((fp, rel, lines, scanned))
    issues, done, skipped = [], [], []
    prot_names = sorted(live_names, key=len, reverse=True)
    tokens = {n: "@@OPC_PROT_%d@@" % i for i, n in enumerate(prot_names)}
    for fp, rel, lines, scanned in file_records:
        changed = False
        for i, ln in scanned.items():
            local_map, line_issues = {}, []
            for m in stale_re.finditer(ln):
                old = m.group(0)
                if old in live_names or old in local_map:
                    continue
                new, issue = resolve_target(old, ln, rel)
                if issue:
                    line_issues.append(issue)
                elif new:
                    local_map[old] = new
            issues += line_issues
            if not local_map:
                continue
            new_ln = ln
            for name in prot_names:
                if name in new_ln:
                    new_ln = new_ln.replace(name, tokens[name])
            for old in sorted(local_map, key=len, reverse=True):
                new = local_map[old]
                new_ln = new_ln.replace(old, new)
                if _heal_excluded(rel):
                    skipped.append((rel, old, "历史留痕区（只报不改）"))
                    new_ln = new_ln.replace(new, old)   # 还原，历史区不动
                else:
                    done.append((rel, old, new))
            for name in prot_names:
                if tokens[name] in new_ln:
                    new_ln = new_ln.replace(tokens[name], name)
            if new_ln != ln:
                lines[i - 1] = new_ln
                changed = True
        if changed and not dry_run:
            with open(fp, "w", encoding="utf-8", newline="") as fh:
                fh.write("".join(lines))
    return done, skipped, issues


def _sync_roster_paths(root, cid=None, dry_run=False):
    """roster「路径」列与本公司现存实体目录名同步（多公司各同步各的，同 ID 互不串）。"""
    root = root or _find_root()
    actions = []
    pfx = "|".join(entity_types(root).values())
    for c in ([cid] if cid else all_company_ids(root)):
        try:
            cfg = load_company(c, root)
        except Exception:
            continue
        rp = cfg.roster_abs
        if not os.path.isfile(rp):
            continue
        live = _company_entity_dirs(root, c)
        text = _read_file(rp)
        changed = False
        out_lines = []
        for line in text.splitlines(keepends=True):
            m = re.match(rf"^\|\s*({pfx}\d{{3,}})\s*\|\s*([^|]*)\|", line)
            if m:
                eid, cell = m.group(1), m.group(2).strip()
                new_dir = live.get(eid)
                if new_dir and cell not in (new_dir + "/", new_dir):
                    line = re.sub(rf"^(\|\s*{re.escape(eid)}\s*\|)[^|]*\|",
                                  lambda mm: mm.group(1) + f" {new_dir}/ |", line, count=1)
                    changed = True
                    actions.append(f"{os.path.relpath(rp, root)}: {eid} 路径列 -> {new_dir}/")
            out_lines.append(line)
        if changed and not dry_run:
            with open(rp, "w", encoding="utf-8", newline="") as fh:
                fh.write("".join(out_lines))
    return actions


def _code_name_hits(root, names):
    """全文件面（含代码）检索旧目录名字符串命中——**改名时机化清单**，不散扫不门禁。

    设计口径（2026-08-31 用户反馈收敛）：代码里的路径依赖**无法也不该做静态门禁**
    （示例字符串与真实依赖静态不可分，滥报烧 token；全面豁免又留改名盲区）。
    可靠的检测点是「改名」这个时刻——此时要找什么字符串是精确已知的，任何命中
    都值得人工复核，零误报。代码消除路径依赖的正道是运行时走 resolver
    （`opc_resolver.py --resolve` / import opc_resolver），改名即免疫。
    跳过 companies/（锚命名空间，同名会重复命中）与 .zcode/（会话临时态）。"""
    code_exts = (".py", ".js", ".bat", ".ps1", ".sh", ".json", ".toml")
    skip_dirs = NON_DOC_DIRS | {".zcode", "companies"}
    hits = []
    if not names:
        return hits
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for fn in files:
            if not fn.lower().endswith(code_exts):
                continue
            fp = os.path.join(dirpath, fn)
            try:
                fh = open(fp, encoding="utf-8")
            except OSError:
                continue
            rel = os.path.relpath(fp, root)
            try:
                for i, line in enumerate(fh, 1):
                    for name in names:
                        if name in line:
                            hits.append((rel, i, name))
            except UnicodeDecodeError:
                continue
            except OSError:
                continue
            finally:
                fh.close()
    return hits


def heal_entity_refs(root=None, dry_run=False, cid=None, forced_map=None):
    """改名后一键自愈（手动改名或 --rename-entity 之后跑，幂等）：
    ① OS 级链接（稳定锚 + 技能披露）重建；② 散文旧名改写（多公司按上下文归司，
    历史区只报不改）；③ roster「路径」列同步（各公司各管各的）；④ 看板数据重生成
    （全部公司）。返回 (actions, skipped, issues)。"""
    root = root or _find_root()
    actions, skipped = [], []
    okl, errl = ensure_links(root)
    actions += [f"链接: {m}" for m in okl if "无需改动" not in m]
    actions += [f"链接（异常）: {m}" for m in errl]
    done, skip2, issues = rewrite_stale_entity_names(root, dry_run=dry_run, forced_map=forced_map)
    actions += [f"散文: {o} -> {n} @ {rel}" for rel, o, n in done]
    skipped += [f"{o} @ {rel}（{why}）" for rel, o, why in skip2]
    # 代码命中清单（改名时机化检测，2026-08-31）：文档面已改写，代码面的旧名
    # 字符串不做静态门禁也不自动改写（示例/依赖不可静态区分），但必须点名——
    # 漏掉就是「散文全改了、脚本悄悄还依赖旧路径」的盲区
    old_names = {o for _, o, _ in done} | set(forced_map or {})
    if old_names and not dry_run:
        skipped += [f"{o} @ {rel}:{ln}（代码命中，未改写——若是真实路径依赖请人工修改，"
                    f"正道：改走 opc_resolver --resolve 运行时解析，改名即免疫）"
                    for rel, ln, o in _code_name_hits(root, old_names)]
    actions += _sync_roster_paths(root, cid=cid, dry_run=dry_run)
    if not dry_run and root and os.path.abspath(root) == os.path.abspath(_find_root() or ""):
        py = sys.executable or "python"
        base = os.path.dirname(os.path.abspath(__file__))
        cids = [cid] if cid else all_company_ids(root)
        for mod, extra in (("opc_tickets.py", None), ("opc_dashboards.py", None),
                           ("opc_model.py", "--sync-index")):
            targets = cids if extra is None else [None]
            for c in targets:
                args = [py, os.path.join(base, mod)]
                if extra:
                    args.append(extra)
                elif c:
                    args += ["--company", c]
                r = subprocess.run(args, cwd=base, capture_output=True, text=True, check=False)
                actions.append(f"重生成 {mod}" + (f"({c})" if c else "") + f": {'ok' if r.returncode == 0 else 'FAILED'}")
    return actions, skipped, issues


def rename_entity(root, eid, new_label, dry_run=False, cid=None):
    """实体改名一条龙（决策 #17 的「零改动」交付面）：用户/总管只跑这一条。
    git mv 改物理目录名 → heal_entity_refs 消化其余全部机械动作（含显式旧名→新名
    映射，多公司同 ID 时绝不误改别家）。多公司同 ID 需用 cid（CLI --company）消歧。
    opc:// 引用层不在此列——ID 逻辑锚使其本来就无需任何改动。"""
    root = root or _find_root()
    reg = entity_types(root)
    m = re.match(rf"^({'|'.join(reg.values())})(\d{{3,}})$", eid)
    if not m:
        raise ValueError(f"{eid} 不是合法实体 ID（应为 {'/'.join(reg.values())}+数字，如 E0001）")
    if not new_label or re.search(r'[\\/:*?"<>|]', new_label):
        raise ValueError(f"新说明非法：{new_label!r}（不含 \\/:*?\"<>|）")
    hits = []
    for c in ([cid] if cid else all_company_ids(root)):
        try:
            home = load_company(c, root).home_abs
        except Exception:
            continue
        found = [e for e in sorted(os.listdir(home))
                 if (e == eid or e.startswith(eid + "-")) and os.path.isdir(os.path.join(home, e))]
        if len(found) > 1:
            raise ValueError(f"{c} 内 {eid} 目录歧义：{found}")
        if found:
            hits.append((c, found[0]))
    if not hits:
        raise FileNotFoundError(f"未找到实体 {eid}（扫描各公司根无 {eid}-* 目录）")
    if len(hits) > 1:
        raise ValueError(f"{eid} 在多家公司并存：{' / '.join(c for c, _ in hits)}"
                         f"——请加 --company <cid> 指定要改哪一家")
    cid, dir_name = hits[0]
    new_name = eid + "-" + new_label
    if new_name == dir_name:
        return [f"{eid} 已是 {new_name}，无需改名"], [], []
    # git mv / os.rename 必须走真实物理目录（companies/<cid> 锚路径 git 不当目录跟踪）
    home_real = _discover_company_home(cid, root) or load_company(cid, root).home_abs
    old_abs = os.path.join(home_real, dir_name)
    new_abs = os.path.join(home_real, new_name)
    if os.path.exists(new_abs):
        raise FileExistsError(f"目标目录已存在：{new_abs}")
    actions = [f"{cid}: {dir_name} -> {new_name}"]
    if dry_run:
        actions.append("(dry-run：未执行，重跑去掉 --dry-run 生效)")
        return actions, [], []
    if os.path.isdir(os.path.join(root, ".git")):
        r = subprocess.run(["git", "mv", old_abs, new_abs], cwd=root,
                           capture_output=True, text=True, check=False)
        if r.returncode != 0:
            raise OSError(f"git mv 失败（目录被占用或未入库？）：{r.stderr.strip() or r.stdout.strip()}"
                          f"——若是权限占用，关闭占用该目录的会话/程序后重试")
    else:
        os.rename(old_abs, new_abs)
    actions.append(f"git mv 完成：{dir_name} -> {new_name}")
    healed, skipped, issues = heal_entity_refs(root, cid=cid, forced_map={dir_name: new_name})
    actions += healed
    return actions, skipped, issues


# ---------------------------------------------------------------------------
# 会话门禁钩子（2026-08-31）：agent 开工前自动跑 doctor，不靠「记得跑」。
# 用户拍板原则：凡需 agent 触发的机制本质仍依赖自觉——开工门禁的强制力只能来自
# 平台会话钩子这个无需触发的执行面。平台支持矩阵见 AGENT_ECOSYSTEM.md；
# 未核实 schema 的平台不盲写，兜底走 git 门禁 + 服务巡检 + AGENTS 铁律。
# ---------------------------------------------------------------------------

def _read_json_or(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def _agent_chain_docs(workspace, root=None):
    """从 workspace/AGENTS.md 的直属声明沿链向上解析，返回 [(uri,path,text)]（根→直属上级）。
    当前层 AGENTS 由平台原生加载，故不返回；seen 防环/防重复。"""
    root = root or _find_root()
    cur = os.path.join(os.path.abspath(workspace or root or ""), "AGENTS.md")
    seen, docs = set(), []
    while os.path.isfile(cur):
        decls = _read_chain_decls(cur)
        if len(decls) != 1:
            break
        uri = decls[0]
        if uri in seen:
            raise ValueError(f"规范链循环：{uri}")
        seen.add(uri)
        p = resolve(uri)
        text = opc_model.read_text_warn(p)
        docs.append((uri, p, text))
        cur = p
    docs.reverse()
    return docs


def session_gate(root=None, workspace=None, native_files=(), session_id=""):
    """会话启动门禁（永远 exit 0）：doctor 自愈 + 上级规范链内容注入。
    当前层 AGENTS 由平台原生加载；这里只注入根→直属上级，每个 URI 一次（seen 防重复/环）。
    这把「请 agent 沿链补读」升级为平台钩子自动注入；无钩子平台由原生层级 AGENTS
    （Codex）或 AGENT_ECOSYSTEM 兜底适配。输出用纯文本（跨平台 strict JSON 安全集）。"""
    import contextlib
    import io as _io
    root = root or _find_root()
    workspace = workspace or root
    buf = _io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            errs, warns = doctor(root, auto_fix=True)
    except Exception as e:
        print(f"[OPC 开工门禁] 自检异常：{e}——确认当前目录是否属于 OPC 根")
        return 0
    if errs:
        print(f"[OPC 开工门禁] {len(errs)} 项未过 ✗ 先修复再开工：{errs[0]}；"
              f"全量：python opc_resolver.py --check")
    else:
        svc = next((w for w in warns if "OPC 服务" in w), "")
        print(f"[OPC 开工门禁] 全绿 ✓ 可开工（OPC 根：{root}）。{svc}")
    svc_down = any("OPC 服务未运行" in w for w in warns)
    try:
        refresh_workspace(root, workspace)       # 能力包/权限的增删改，在工位下次开会话时生效
    except Exception as e:
        print(f"[OPC 工位配置] 刷新失败（不影响开工）：{e}")
    try:
        docs = _agent_chain_docs(workspace, root)
        ws_real = os.path.realpath(workspace)
        native = [d for d in docs if native_files and any(
            os.path.isfile(os.path.join(os.path.dirname(os.path.realpath(d[1])), f)) for f in native_files)
            and (ws_real + os.sep).startswith(os.path.dirname(os.path.realpath(d[1])) + os.sep)]
        docs = [d for d in docs if d not in native]
        if docs:
            print(f"[OPC 规范链自动注入] 上级 {len(docs)} 层"
                  f"{f'（另 {len(native)} 层由平台原生加载）' if native else ''}；当前层 AGENTS 由平台原生加载。")
            for uri, path, text in docs:
                print(f"\n===== 上级规范 {uri}（{path}）=====\n{text.rstrip()}")
    except Exception as e:
        print(f"[OPC 规范链异常] {e}（本轮只加载当前层；跑 --ensure-links 修复）")
    _print_progress(workspace)
    try:                                         # 开工仪式（工位卡/漏接认领/知识库/看板）由机器做，LLM 只读简报
        import opc_session
        brief = opc_session.start(root, workspace, session_id, service_down=svc_down)
        if brief:
            print("\n" + "\n".join(brief))
    except Exception as e:
        print(f"[OPC 开工简报] 生成失败（不影响开工，按 AGENTS 手动做开工动作）：{e}")
    return 0


def _print_progress(workspace):
    """员工工位：注入各项目最近进展（派活与单聊共用一本账：.opc-runtime/progress.json）。"""
    data = _read_json_or(os.path.join(workspace, ".opc-runtime", "progress.json"), {})
    if not isinstance(data, dict) or not data:
        return
    print("\n[OPC 项目进展] 你在各项目最近一次的结论（派活与单聊共用；收工有进展用 opc_report 记一笔）：")
    for pid, rec in sorted(data.items(), key=lambda kv: str((kv[1] or {}).get("at") or ""), reverse=True)[:8]:
        if not isinstance(rec, dict):
            continue
        line = f"- {pid}｜{rec.get('at') or ''}｜{rec.get('status') or ''}｜{rec.get('summary') or ''}"
        if rec.get("questions"):
            line += "｜待用户回答：" + "；".join(rec["questions"][:3])
        print(line[:400])

def install_session_gates(root=None):
    """把开工门禁装进各平台 SessionStart（幂等刷新本机制条目、不动其他配置）。
    执行脚本写本次 bootstrap 的根绝对路径（员工目录没有 opc_resolver.py）；当前工作区由
    ${*_PROJECT_DIR} 作为 --workspace 传入，gate 据此注入正确规范链。目录搬家重跑 bootstrap 刷新。"""
    root = root or _find_root()
    report = []
    # ZCode：工作区 .zcode/config.json，process 型免 shell（官方 schema 2026-08-31 核实）
    zc_path = os.path.join(root, ".zcode", "config.json")
    cfg = _read_json_or(zc_path, {})
    hooks = cfg.setdefault("hooks", {})
    hooks["enabled"] = True
    entries = hooks.setdefault("events", {}).setdefault("SessionStart", [])
    entries[:] = [e for e in entries if "--session-gate" not in json.dumps(e)]
    entries.append({"hooks": [{"type": "process", "command": "python",
                               "args": [os.path.join(root, "opc_resolver.py"), "--session-gate",
                                        "--workspace", "${ZCODE_PROJECT_DIR}"],
                               "timeoutMs": 60000,
                               "statusMessage": "OPC 开工门禁+规范链加载"}]})
    _write_json(zc_path, cfg)
    report.append(("ZCode", "已刷新（SessionStart/process，根脚本+workspace）"))
    # Claude Code：.claude/settings.json，command 型（官方稳定 schema）
    cc_path = os.path.join(root, ".claude", "settings.json")
    cfgc = _read_json_or(cc_path, {})
    entries_c = cfgc.setdefault("hooks", {}).setdefault("SessionStart", [])
    entries_c[:] = [e for e in entries_c if "--session-gate" not in json.dumps(e)]
    script = os.path.join(root, "opc_resolver.py")
    entries_c.append({"matcher": "", "hooks": [
        {"type": "command",
         "command": f'python "{script}" --session-gate --workspace "${{CLAUDE_PROJECT_DIR}}"'}]})
    _write_json(cc_path, cfgc)
    report.append(("Claude Code", "已刷新（SessionStart/command，根脚本+workspace）"))
    report.append(("WorkBuddy/Codex", "会话钩子规范待核实（不盲写）→ 兜底：git 门禁+服务巡检+AGENTS 铁律"))
    return report


MCP_SERVER_NAME = "opc"
# 项目级 MCP 配置（schema 均为 {"mcpServers": {name: {command,args,env}}}，官方文档核实）。
# WorkBuddy / Codex / ZCode 的登记位置是用户级或未核实 → 不盲写，见 AGENT_ECOSYSTEM「MCP 接入」。
MCP_PROJECT_CONFIGS = (("Claude Code", ".mcp.json"), ("Cursor", os.path.join(".cursor", "mcp.json")))


def _workspace_targets(root):
    """用户可能开会话的全部工位：OPC 根 + 各公司目录（找总管）+ 每位在职员工（单聊）+ 每个团队（找团队）。"""
    out = [{"dir": os.path.realpath(root), "kind": "root", "env": {}}]
    for cid in all_company_ids(root):
        try:
            import opc_ask                    # 惰性：员工/团队清单与能力包在运行时层
            out += opc_ask.workspace_targets(cid, root)
        except Exception:
            try:
                out.append({"dir": os.path.realpath(load_company(cid, root).home_abs), "kind": "company",
                            "cid": cid, "env": {"OPC_COMPANY": cid}})
            except Exception:
                continue
    return [t for t in out if os.path.isdir(t["dir"])]


def _mcp_entry(root, env=None):
    entry = {"command": sys.executable, "args": [os.path.join(root, "opc_mcp.py")]}
    if env:
        entry["env"] = dict(env)
    return entry


def _mcp_entry_ok(have, want):
    """已登记条目仍有效：脚本/身份一致，且解释器还在（不同解释器跑 doctor 不来回改写）。"""
    return (isinstance(have, dict) and have.get("args") == want["args"] and have.get("env") == want.get("env")
            and isinstance(have.get("command"), str) and os.path.isfile(have["command"]))


def _workspace_gate_hook(root):
    """子目录工位的开工钩子（Claude 项目设置只认启动目录，根目录的钩子在工位会话里不会跑）。
    --native-files：Claude 会原生加载祖先目录的 CLAUDE.md，门禁不再重复注入那几层。"""
    return {"matcher": "", "hooks": [{"type": "command", "command":
            f'"{sys.executable}" "{os.path.join(root, "opc_resolver.py")}" --session-gate '
            f'--workspace "${{CLAUDE_PROJECT_DIR}}" --native-files CLAUDE.md'}]}


def _workspace_finish_hook(root):
    """员工工位的收工钩子：按平台会话号翻本会话工位卡（SessionEnd 输出不进上下文，只做记账）。"""
    return {"matcher": "", "hooks": [{"type": "command", "command":
            f'"{sys.executable}" "{os.path.join(root, "opc_session.py")}" finish --workspace "${{CLAUDE_PROJECT_DIR}}"'}]}


def apply_workspace(root, target):
    """把一个工位的本机配置写到位（幂等，内容不变不落盘），返回写入的文件数。
    写：.mcp.json / .cursor/mcp.json（opc + 能力包工具服务）；非根工位另写 .claude/settings.json
    （开工钩子 + 员工的放行/禁止工具 + 权限模式 + MCP 预先放行）。
    回收：上次由 OPC 写入、这次不再需要的服务和权限会被删掉（记账在 .opc-runtime/managed.json）；
    用户自己加的条目原样保留。"""
    want = {"servers": {}, "allow": [], "deny": [], "mode": None}
    if target["kind"] != "root":
        import opc_ask
        want = opc_ask.workspace_config(target, root)
    servers = {MCP_SERVER_NAME: _mcp_entry(root, target.get("env")), **want["servers"]}
    side = os.path.join(target["dir"], ".opc-runtime", "managed.json")
    prev = _read_json_or(side, {})
    prev = prev if isinstance(prev, dict) else {}
    written = 0

    def _save(path, cfg, before):
        nonlocal written
        if json.dumps(cfg, sort_keys=True, ensure_ascii=False) != before:
            _write_json(path, cfg)
            written += 1

    for _plat, rel in MCP_PROJECT_CONFIGS:
        path = os.path.join(target["dir"], rel)
        cfg = _read_json_or(path, {})
        if not isinstance(cfg, dict) or not isinstance(cfg.get("mcpServers", {}), dict):
            continue                          # 用户手写坏了的文件不覆盖
        before = json.dumps(cfg, sort_keys=True, ensure_ascii=False)
        ms = cfg.setdefault("mcpServers", {})
        for name in prev.get("servers") or []:
            if name not in servers:
                ms.pop(name, None)            # 能力包撤销/弃用 → 工具服务一并回收
        for name, entry in servers.items():
            if not (name == MCP_SERVER_NAME and _mcp_entry_ok(ms.get(name), entry)):
                ms[name] = entry
        _save(path, cfg, before)
    if target["kind"] != "root":
        path = os.path.join(target["dir"], ".claude", "settings.json")
        cfg = _read_json_or(path, {})
        if isinstance(cfg, dict):
            before = json.dumps(cfg, sort_keys=True, ensure_ascii=False)
            ss = cfg.setdefault("hooks", {}).setdefault("SessionStart", [])
            ss[:] = [e for e in ss if "--session-gate" not in json.dumps(e)] + [_workspace_gate_hook(root)]
            if target["kind"] == "employee":
                se = cfg["hooks"].setdefault("SessionEnd", [])
                se[:] = [e for e in se if "opc_session.py" not in json.dumps(e)] + [_workspace_finish_hook(root)]
            perms = cfg.setdefault("permissions", {})
            for key in ("allow", "deny"):
                new = want[key]
                cur = [x for x in perms.get(key) or [] if x not in (prev.get(key) or []) or x in new]
                cur += [x for x in new if x not in cur]
                if cur:
                    perms[key] = cur
                else:
                    perms.pop(key, None)
            if want["mode"]:
                perms["defaultMode"] = want["mode"]
            elif prev.get("mode") and perms.get("defaultMode") == prev["mode"]:
                perms.pop("defaultMode", None)
            if not perms:
                cfg.pop("permissions")
            en = [x for x in cfg.get("enabledMcpjsonServers") or [] if x not in (prev.get("servers") or []) or x in servers]
            cfg["enabledMcpjsonServers"] = en + [x for x in servers if x not in en]
            _save(path, cfg, before)
    side_new = {"servers": sorted(servers), "allow": want["allow"], "deny": want["deny"], "mode": want["mode"]}
    if prev != side_new:
        _write_json(side, side_new)
    return written


def install_mcp_servers(root=None):
    """登记聊天派活入口 + 各工位本机配置：在根、公司、总管、员工、团队任一目录开会话，
    都有 opc 工具和开工门禁；员工单聊时的工具权限与派活时同源（employee.toml + 能力包）。
    配置含本机绝对路径 → gitignore，clone 后由 bootstrap/doctor 重建。"""
    root = root or _find_root()
    targets = _workspace_targets(root)
    written = sum(apply_workspace(root, t) for t in targets)
    # 根目录的 Claude 项目设置入库：预先放行仓库自带的 opc 服务
    cc_path = os.path.join(root, ".claude", "settings.json")
    cfgc = _read_json_or(cc_path, {})
    if isinstance(cfgc, dict) and MCP_SERVER_NAME not in cfgc.get("enabledMcpjsonServers", []):
        cfgc.setdefault("enabledMcpjsonServers", []).append(MCP_SERVER_NAME)
        _write_json(cc_path, cfgc)
        written += 1
    kinds = {}
    for t in targets:
        kinds[t["kind"]] = kinds.get(t["kind"], 0) + 1
    desc = "、".join(f"{ {'root': 'OPC 根', 'company': '公司', 'employee': '员工', 'team': '团队'}[k]} {n}"
                    for k, n in kinds.items())
    return [("Claude Code/Cursor", f"{'已登记' if written else '已是最新'}（{len(targets)} 个工位：{desc}；写入 {written} 个文件）"),
            ("WorkBuddy/Codex/ZCode", "登记位置为用户级或待核实（不盲写）→ 按 AGENT_ECOSYSTEM「MCP 接入」手动登记一次")]


def mcp_coverage(root=None):
    """doctor 只读检查：缺 opc 登记或开工钩子的工位配置（相对 OPC 根的路径列表）。"""
    root = root or _find_root()
    missing = []
    for t in _workspace_targets(root):
        files = [rel for _p, rel in MCP_PROJECT_CONFIGS]
        for rel in files:
            cfg = _read_json_or(os.path.join(t["dir"], rel), {})
            have = (cfg.get("mcpServers") or {}).get(MCP_SERVER_NAME) if isinstance(cfg, dict) else None
            if not _mcp_entry_ok(have, _mcp_entry(root, t.get("env"))):
                missing.append(os.path.relpath(os.path.join(t["dir"], rel), os.path.realpath(root)))
        if t["kind"] != "root":
            cfg = _read_json_or(os.path.join(t["dir"], ".claude", "settings.json"), {})
            if not isinstance(cfg, dict) or "--session-gate" not in json.dumps(cfg.get("hooks") or {}):
                missing.append(os.path.relpath(os.path.join(t["dir"], ".claude", "settings.json"), os.path.realpath(root)))
    return missing


def refresh_workspace(root, workspace):
    """会话门禁调用：只刷新当前工位（一个员工的能力包，开销小），能力包增删改下次开会话即生效。"""
    want = os.path.realpath(workspace)
    for t in _workspace_targets(root):
        if t["dir"] == want:
            return apply_workspace(root, t)
    return 0


def session_gate_coverage(root=None):
    """doctor 只读检查：会话门禁在哪些平台已装（按配置文件是否含 --session-gate）。"""
    root = root or _find_root()
    out = []
    for name, p in {"ZCode": os.path.join(root, ".zcode", "config.json"),
                    "Claude Code": os.path.join(root, ".claude", "settings.json")}.items():
        body = ""
        if os.path.isfile(p):
            try:
                body = open(p, encoding="utf-8").read()
            except OSError:
                pass
        out.append((name, "--session-gate" in body))
    return out


# ---------------------------------------------------------------------------
# 四级规范链（2026-08-31 用户拍板）：根 AGENTS ← 公司 AGENTS ← 团队 AGENTS ← 员工 AGENTS。
# 引用链是组织结构的**派生投影**（唯一真相 = roster「团队」列，一人一团队），禁止手写——
# 组织变动后跑 --ensure-links 即重建；防重复铁律 = 每个文件恰好一条声明、只指直接上级。
# ---------------------------------------------------------------------------

_CHAIN_SECTION = "## 规范链"
_CHAIN_RE = re.compile(r"^[-*>]\s*上级规范[：:]\s*(opc://\S+)\s*$")
_CHAIN_NOTE = ("> 本层已含全部上层规范内容（沿链补读一次即可，按需渐进加载）；"
               "禁止在本文件内再直接引用上层规范——防重复（规范链铁律）。\n")


def _read_chain_decls(path):
    """读 AGENTS.md 的全部「上级规范」声明（围栏内是示例不计；文件缺失返回 []）。"""
    if not os.path.isfile(path):
        return []
    return [m.group(1) for _, ln in _iter_prose_lines(path)
            for m in [_CHAIN_RE.match(ln)] if m]


def _roster_team_map(cfg, root=None):
    """roster「团队」列 → {员工ID: 团队ID 或 None}（一人一团队唯一权威；缺 roster 返回 {}）。"""
    try:
        path = cfg.roster_abs
    except Exception:
        path = os.path.join(cfg.home_abs, "roster.md")
    try:
        lines = opc_model.read_text_warn(path).splitlines()
    except Exception:
        return {}
    hdr_i, cols = -1, []
    for i, ln in enumerate(lines):
        s = ln.strip()
        if s.startswith("|") and "员工" in s and "ID" in s:
            cols = [c.strip() for c in s.strip("|").split("|")]
            hdr_i = i
            break
    if hdr_i < 0:
        return {}
    def col(*names):
        for i, c in enumerate(cols):
            if any(n in c for n in names):
                return i
        return -1
    eid_i, team_i = col("员工", "ID"), col("团队")
    if eid_i < 0 or team_i < 0:
        return {}
    emp_prefix = entity_types(root).get("employee", "E")
    out = {}
    for ln in lines[hdr_i + 2:]:          # 跳过表头与分隔行
        s = ln.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) <= max(eid_i, team_i) or set(cells[0]) <= set("-: "):
            continue
        eid = opc_model.strip_inline_comment(cells[eid_i])
        if not re.match(rf"^{emp_prefix}\d+$", eid):
            continue
        team = opc_model.strip_inline_comment(cells[team_i])
        if not team or team in ("-", "—"):
            out[eid] = []
            continue
        # roster 允许逗号、顿号或空白分隔多个团队；保留声明顺序供主团队策略使用。
        teams = [t for t in re.split(r"[,，、\\s]+", team) if t and t not in ("-", "—")]
        out[eid] = teams
    return out


def _write_chain_section(path, uri):
    """写入/替换 AGENTS.md 的「规范链」声明节（幂等；位置=首个一级标题之后，无则文末）。
    全程持锁 + 原子写。返回 True 表示内容有变更。"""
    new_section = [_CHAIN_SECTION + "\n", _CHAIN_NOTE, f"- 上级规范：{uri}\n", "\n"]
    with opc_model.file_lock(path):
        try:
            text = open(path, encoding="utf-8").read()
        except FileNotFoundError:
            text = _CHAIN_SECTION + "\n" + _CHAIN_NOTE + f"- 上级规范：{uri}\n"
            opc_model.atomic_write(path, text)
            return True
        lines = text.splitlines(keepends=True)
        sec_start = sec_end = None
        for i, ln in enumerate(lines):
            if ln.strip() == _CHAIN_SECTION:
                sec_start = i
                j = i + 1
                while j < len(lines) and not lines[j].startswith(("## ", "<!--")):   # 生成注释不属于规范链节
                    j += 1
                sec_end = j
                break
        if sec_start is not None:
            if lines[sec_start:sec_end] == new_section:
                return False
            lines[sec_start:sec_end] = new_section
        else:
            ins = len(lines)
            for i, ln in enumerate(lines[:6]):
                if ln.startswith("# "):
                    ins = i + 1
                    break
            lines[ins:ins] = ["\n"] + new_section
        opc_model.atomic_write(path, "".join(lines))
        return True


def _write_team_agents_skeleton(tdir, tid):
    """团队缺 AGENTS.md 时创建骨架（引用 team.md；成员清单不在此维护——roster 唯一权威）。"""
    p = os.path.join(tdir, "AGENTS.md")
    sk = (f"# {tid} | 团队规范\n\n"
          "> 本文件是团队级规范入口（四级规范链的团队层）：协作口径、团队级技能披露（skills/）。\n"
          "> 成员归属唯一权威在 roster「团队」列，本文件不维护成员清单。\n"
          "> 平台适配：CLAUDE.md 用一行 `@AGENTS.md` 导入。\n")
    changed = False
    with opc_model.file_lock(p):
        if not os.path.isfile(p):
            opc_model.atomic_write(p, sk)
            changed = True
    cp = os.path.join(tdir, "CLAUDE.md")
    if not os.path.isfile(cp):
        with opc_model.file_lock(cp):
            if not os.path.isfile(cp):
                opc_model.atomic_write(cp, "@AGENTS.md\n")
                changed = True
    return changed


def sync_agent_chains(root=None, dry_run=False, cid=None):
    """按 roster 派生重建四级规范链。返回 (actions, issues)。
    规则：公司→opc://org/agents；团队→opc://company:<cid>/agents；
    员工→(团队存在? opc://company:<cid>/team/<TID>/agents : 公司直挂)。
    roster 登记的团队不存在/缺 team.md 时降级公司直挂并记 issue（绝不写悬空声明）。
    cid 可限定单租户，供 OPC 服务避免多公司并发时交叉重写。"""
    root = root or _find_root()
    actions, issues = [], []
    reg = entity_types(root)
    emp_prefix, team_prefix = reg.get("employee", "E"), reg.get("team", "T")
    for company_id in all_company_ids(root):
        if cid is not None and company_id.upper() != str(cid).upper():
            continue
        current_cid = company_id
        try:
            cfg = load_company(current_cid, root)
        except Exception as e:
            issues.append(f"{current_cid}: 加载失败 {e}")
            continue
        home = cfg.home_abs
        teams = {}
        if os.path.isdir(home):
            for e in sorted(os.listdir(home)):
                m = re.match(rf"^{team_prefix}(\d+)(?:-.+)?$", e)
                if m and os.path.isdir(os.path.join(home, e)) \
                        and os.path.isfile(os.path.join(home, e, "team.md")):
                    teams[team_prefix + m.group(1)] = os.path.join(home, e)
        # 公司层
        comp_agents = os.path.join(home, "AGENTS.md")
        if os.path.isfile(comp_agents):
            if not dry_run and _write_chain_section(comp_agents, "opc://org/agents"):
                actions.append(f"{current_cid}: 公司规范链 → opc://org/agents")
        else:
            issues.append(f"{current_cid}: 公司根缺 AGENTS.md，规范链未建")
        # 团队层（缺骨架先补）
        for tid, tdir in sorted(teams.items()):
            ta = os.path.join(tdir, "AGENTS.md")
            if not os.path.isfile(ta):
                if dry_run:
                    actions.append(f"{current_cid}/{tid}: 将创建团队 AGENTS.md 骨架")
                elif _write_team_agents_skeleton(tdir, tid):
                    actions.append(f"{current_cid}/{tid}: 已创建团队 AGENTS.md 骨架")
            if not dry_run and not os.path.isfile(os.path.join(tdir, "CLAUDE.md")):
                with opc_model.file_lock(os.path.join(tdir, "CLAUDE.md")):
                    if not os.path.isfile(os.path.join(tdir, "CLAUDE.md")):
                        opc_model.atomic_write(os.path.join(tdir, "CLAUDE.md"), "@AGENTS.md\n")
                        actions.append(f"{current_cid}/{tid}: 已补 Claude 规范入口")
            if not dry_run and _write_chain_section(ta, f"opc://company:{current_cid}/agents"):
                actions.append(f"{current_cid}/{tid}: 团队规范链 → opc://company:{current_cid}/agents")
        # 员工层
        tmap = _roster_team_map(cfg, root)
        if os.path.isdir(home):
            for e in sorted(os.listdir(home)):
                m = re.match(rf"^{emp_prefix}(\d+)(?:-.+)?$", e)
                edir = os.path.join(home, e)
                if not m or not os.path.isdir(edir):
                    continue
                ea = os.path.join(edir, "AGENTS.md")
                if not os.path.isfile(ea):
                    continue
                eid = emp_prefix + m.group(1)
                declared = tmap.get(eid)
                team_ids = declared if isinstance(declared, list) else ([declared] if declared else [])
                valid_teams = [tid for tid in team_ids if tid in teams]
                invalid_teams = [tid for tid in team_ids if tid not in teams]
                if invalid_teams:
                    issues.append(f"{current_cid}/{eid}: roster 团队 {', '.join(invalid_teams)} 不存在或缺 team.md")
                if eid not in tmap:
                    issues.append(f"{current_cid}/{eid}: roster 未登记，规范链按公司直挂")
                # 规范链当前保持单直属声明；多团队取 roster 第一项作为主团队，其余由审计提示。
                tid = valid_teams[0] if valid_teams else None
                if len(valid_teams) > 1:
                    issues.append(f"{current_cid}/{eid}: 多团队 {', '.join(valid_teams)} 暂以首项 {tid} 作为直属规范链")
                uri = (f"opc://company:{current_cid}/team/{tid}/agents" if tid
                       else f"opc://company:{current_cid}/agents")
                if not dry_run and _write_chain_section(ea, uri):
                    actions.append(f"{current_cid}/{eid}: 规范链 → {uri}")
    return actions, issues


def audit_agent_chains(root=None):
    """check_links 第⑥项：规范链完整性——缺失/重复/漂移/悬空全部报错（跑 --ensure-links 修复）。"""
    root = root or _find_root()
    issues = []
    if root is None:
        return issues
    reg = entity_types(root)
    emp_prefix, team_prefix = reg.get("employee", "E"), reg.get("team", "T")
    org_agents = "opc://org/agents"

    def check_one(path, expected, label):
        decls = _read_chain_decls(path)
        if not os.path.isfile(path):
            issues.append(f"规范链缺失：{label} 无 AGENTS.md（跑 python opc_resolver.py --ensure-links 重建）")
        elif len(decls) == 0:
            issues.append(f"规范链缺失：{label} 无「上级规范」声明（跑 --ensure-links 重建）")
        elif len(decls) > 1:
            issues.append(f"规范链重复：{label} 有 {len(decls)} 条声明，防重复铁律只允许一条（跑 --ensure-links 修复）")
        elif decls[0] != expected:
            issues.append(f"规范链漂移：{label} 应指向 {expected}，实为 {decls[0]}（跑 --ensure-links 修复）")

    for cid in all_company_ids(root):
        try:
            cfg = load_company(cid, root)
        except Exception as e:
            issues.append(f"规范链：加载 {cid} 失败 {e}")
            continue
        home = cfg.home_abs
        check_one(os.path.join(home, "AGENTS.md"), org_agents, f"{cid}/AGENTS.md")
        tmap = _roster_team_map(cfg, root)
        if os.path.isdir(home):
            for e in sorted(os.listdir(home)):
                edir = os.path.join(home, e)
                if not os.path.isdir(edir):
                    continue
                tm = re.match(rf"^{team_prefix}(\d+)(?:-.+)?$", e)
                em = re.match(rf"^{emp_prefix}(\d+)(?:-.+)?$", e)
                if tm and os.path.isfile(os.path.join(edir, "team.md")):
                    tid = team_prefix + tm.group(1)
                    check_one(os.path.join(edir, "AGENTS.md"),
                              f"opc://company:{cid}/agents", f"{cid}/{tid}/AGENTS.md")
                elif em:
                    eid = emp_prefix + em.group(1)
                    declared = tmap.get(eid)
                    team_ids = declared if isinstance(declared, list) else ([declared] if declared else [])
                    valid = [tid for tid in team_ids if any(d.startswith(tid + "-") and os.path.isfile(os.path.join(home, d, "team.md")) for d in os.listdir(home))]
                    tid = valid[0] if valid else None
                    if team_ids and not valid:
                        issues.append(f"规范链悬空：{cid}/{eid} roster 团队 {', '.join(team_ids)} 无对应目录")
                    expected = (f"opc://company:{cid}/team/{tid}/agents" if tid
                                else f"opc://company:{cid}/agents")
                    check_one(os.path.join(edir, "AGENTS.md"), expected, f"{cid}/{eid}/AGENTS.md")
    return issues


def check_links(cid=None, root=None):
    """链接器自检：① manifest 定义的 key 必须物理存在（遍历全部公司，不单查一家）；
    ② 全文 opc:// 引用必须可解析；③ 结构审计（锚点）；④ 裸路径散文扫描；
    ⑤ SKILL.md 正文相对链接（L2 路由层断链此前静默通过）。"""
    root = root or _find_root()
    issues = []

    # ① manifest 自身定义的 key 物理存在性（全部公司；即便暂时无人引用）
    for c in ([cid] if cid else all_company_ids(root)) or []:
        try:
            cfg = load_company(c)
            for key in ["workbench", "tasks_data", "roster",
                        "affairs", "page_templates", "skills"]:
                try:
                    # roster 走自愈版解析（总管目录改名后按 ID 前缀扫描兜底）
                    p = cfg.roster_abs if key == "roster" else cfg._abs(key)
                except KeyError:
                    issues.append(f"未定义符号：opc://company:{c}/{key}")
                    continue
                if not os.path.exists(p):
                    # tasks_data 是生成产物：源目录在而产物未生成（clone 后首跑前）不算失效
                    if key == "tasks_data" and os.path.isdir(cfg.workbench_abs):
                        continue
                    issues.append(f"失效引用：opc://company:{c}/{key} -> {p}（不存在）")
        except Exception as e:
            issues.append(f"加载公司 {c} 失败：{e}")

    # ② 全文扫描所有 opc:// 引用，逐个解析
    refs = scan_refs(root)
    for uri in sorted(refs):
        if uri.startswith("opc://company:C00x/"):
            continue    # 模板建司占位符（create-company 问卷回填），不算失效（P31 打样约定）
        try:
            resolve(uri)
        except PrivateEntityUnavailable:
            continue  # Explicit optional-private declaration; ordinary missing files still fail.
        except Exception as e:
            # 生成产物例外（与 ① 同口径）：tasks_data 是 run_boards 产物，
            # clone 后首跑前不存在属正常，不算失效引用（源目录在即可）
            if uri.startswith("opc://company:"):
                cid, _, key = uri[len("opc://company:"):].partition("/")
                if key == "tasks_data" and "/" not in key:
                    try:
                        if os.path.isdir(load_company(cid).workbench_abs):
                            continue
                    except Exception:
                        pass
            fp, ln = refs[uri][0]
            rel = os.path.relpath(fp, root)
            issues.append(f"失效引用 {uri} @ {rel}:{ln} -> {e}")

    # ③ 结构审计：company.md 锚点缺失/无效 → 改名后无法被发现（维护职责下沉到门禁）
    issues += audit_structure(root)

    # ④ 裸路径散文扫描（决策 #17，2026-08-29）：正文裸写的实体/公司目录名
    #    必须与现存目录全名一致——治「opc:// 门禁全绿、散文里旧目录名漂移」盲区
    issues += scan_stale_dir_refs(root)

    # ⑤ SKILL.md 相对链接（2026-08-29）：L2 路由层的 Markdown 相对链接此前不在
    #    扫描范围，断链静默通过——L3 附属文件里的链接不递归（控制范围，只管路由层）
    issues += scan_skill_links(root)

    # ⑥ 规范链完整性（2026-08-31）：四级 AGENTS 引用链是 roster 派生物——
    #    缺失/重复/漂移/悬空都报（组织变动后跑 --ensure-links 重建）
    issues += audit_agent_chains(root)

    return issues


# Markdown 链接目标：[text](target)，target 不含空白/右括号/尖括号（含空格须写 %20）
_MD_LINK_RE = re.compile(r'\[[^\]]*\]\(\s*<?([^)\s<>]+)')


def scan_skill_links(root=None):
    """SKILL.md 正文（frontmatter 之后）相对链接校验。
    遍历口径与 doctor 第 7 项一致：company-template + 各公司 home_abs，
    跳过 .git/.workbuddy/node_modules/memory/workspace/archive，realpath 去重
    （实例锚/披露链接会致同文件多路到达）。只管相对路径目标（http/https/opc/
    mailto/#锚点/仓库绝对路径跳过）；目标带 #锚点/?查询串时去掉后按 SKILL.md
    所在目录解析。存在即过，不存在记 error（与失效 opc:// 同语义）。"""
    root = root or _find_root()
    issues = []
    if root is None or not os.path.isdir(root):
        return issues
    bases = [os.path.join(root, "company-template")]
    try:
        for cid in all_company_ids(root):
            try:
                bases.append(load_company(cid).home_abs)
            except Exception:
                continue    # 锚断链时 ① 段会报，这里不重复
    except Exception:
        pass                # 无 manifest（selftest 临时根等）只扫模板基目录
    skip = NON_DOC_DIRS | {"memory", "workspace", "archive"}
    seen = set()
    for base in bases:
        for dirpath, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in skip]
            if "SKILL.md" not in files:
                continue
            fp = os.path.join(dirpath, "SKILL.md")
            rp = os.path.realpath(fp)
            if rp in seen:
                continue
            seen.add(rp)
            lines = _read_file(fp).splitlines()
            start = 0       # 正文起点：frontmatter（--- ... ---）之后
            if lines and lines[0].strip() == "---":
                for j in range(1, len(lines)):
                    if lines[j].strip() == "---":
                        start = j + 1
                        break
            in_fence = False    # 文档面口径（2026-08-31）：围栏内是示例不是链接
            for i in range(start, len(lines)):
                if _MD_FENCE_RE.match(lines[i]):
                    in_fence = not in_fence
                    continue
                if in_fence:
                    continue
                for m in _MD_LINK_RE.finditer(lines[i]):
                    target = m.group(1)
                    if target.startswith("#") or target.startswith(("/", "\\")):
                        continue    # 纯锚点 / 仓库绝对路径：不在相对链接口径内
                    low = target.lower()
                    if low.startswith("mailto:") or "://" in low:
                        continue    # 外链 / opc://（② 段已管）
                    path_part = re.split(r"[#?]", target, maxsplit=1)[0]
                    if not path_part:
                        continue    # 去掉锚点/查询串后为空（纯锚点写法变体）
                    abs_p = os.path.normpath(os.path.join(dirpath, path_part))
                    if not os.path.exists(abs_p):
                        issues.append(f"技能断链：{path_part} -> {abs_p}（不存在）"
                                      f" @ {os.path.relpath(fp, root)}:{i + 1}")
    return issues


# ---------------------------------------------------------------------------
# 稳定锚同步（sync_links）：把 companies/<cid> 重指向真实目录
# —— 零参数、零手动输入：靠 company.md 的「公司 ID」扫描发现真实位置。
# 手动改公司目录名后跑一次即可；未来 watcher 也只调本函数。
# ---------------------------------------------------------------------------

def _create_link(link, target):
    """创建 OS 级稳定锚 link -> target。
    Windows 用 junction 联接（普通用户可建、跨盘符无碍）；*nix 用 symlink。
    目标已存在时抛出可读错误（不裸栈）。"""
    if os.path.lexists(link):
        raise FileExistsError(
            f"锚位已存在且无法安全重建：{link}（companies/ 是受管锚命名空间，"
            f"请人工确认该条目后删除再跑 --sync-links）")
    if sys.platform.startswith("win"):
        # mklink 是 cmd 内建命令，必须经 cmd /c；路径加引号以兼容空格/中文
        r = subprocess.run(f'mklink /J "{link}" "{target}"', shell=True, check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode != 0 or not os.path.lexists(link):
            raise OSError(f"mklink /J 失败（exit {r.returncode}）：{link} -> {target}")
    else:
        os.symlink(target, link, target_is_directory=True)


def _remove_link(link):
    """安全删除链接本身（不碰目标）。兼容 symlink / junction（含断链）。
    companies/ 是受管锚命名空间，内部链接由本函数独占重建，安全。
    返回是否删除成功。"""
    for fn in (
        lambda: os.unlink(link),
        lambda: os.rmdir(link),
        lambda: subprocess.run(
            ["cmd", "/c", "rmdir", link], shell=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False),
    ):
        try:
            fn()
            return not os.path.lexists(link)
        except OSError:
            continue
        except Exception:
            continue
    return not os.path.lexists(link)


def _link_resolves_to(link, target):
    """link 是否已指向 target（断链/不存在返回 False）。"""
    try:
        return os.path.realpath(link) == os.path.realpath(target)
    except OSError:
        return False


def sync_links(root=None):
    """重新同步所有公司的稳定锚 companies/<cid> -> 真实目录。

    发现逻辑（不依赖手动输入）：
      - home 缺失/失效（如真实目录被改名）→ 按 company.md 的「公司 ID」扫描发现真实位置；
      - home 指向稳定锚自身（标准配置 companies/<cid>）时直接用扫描发现定位真实目录。
    返回 (ok_list, err_list)。companies/ 是受管锚命名空间，内部链接可安全重建。
    """
    root = root or _find_root()
    if root is None:
        return [], ["未找到 opc.toml（OPC 根）"]
    g = _load_toml(os.path.join(root, "opc.toml"))
    companies = g.get("company", {})
    cids = [k for k in companies if k != "DEFAULT"]
    ok, err = [], []
    link_root = os.path.join(root, "companies")
    os.makedirs(link_root, exist_ok=True)

    for cid in cids:
        link = os.path.join(link_root, cid)
        # 标准配置下 home 即锚本身，直接扫描发现真实目录；home 是真实目录（非锚）则优先用
        home_rel = companies[cid].get("home")
        target = None
        if home_rel and os.path.normpath(home_rel).lower() != os.path.normpath(f"companies/{cid}").lower():
            cand = os.path.join(root, home_rel)
            if os.path.isdir(cand) and not _link_resolves_to(cand, link):
                target = cand
        if target is None:
            target = _discover_company_home(cid, root)
        if target is None:
            err.append(f"{cid}: 未发现真实目录（home 失效且无 company.md ID 匹配）")
            continue

        if _link_resolves_to(link, target):
            ok.append(f"{cid}: 已指向 {target}（无需改动）")
            continue
        if os.path.lexists(link) and not _remove_link(link):
            err.append(f"{cid}: 旧锚无法删除：{link}（请人工处理）")
            continue
        try:
            _create_link(link, target)
            ok.append(f"{cid}: 重指向 -> {target}")
        except Exception as e:
            err.append(f"{cid}: 建锚失败：{e}")
    return ok, err


# ---------------------------------------------------------------------------
# ensure_links：OS 级链接统一托管（2026-08-28 Q3 拍板）
# 稳定锚 companies/<cid> 与「各层技能披露链接」同属一类问题——不入库、
# clone 后必重建、断了会让 agent 行为退化——却曾有两套标准（锚有脚本+门禁，
# 披露链接三不管，doctor 门禁假绿）。现在统一：发现/创建/校验全在本模块。
# ---------------------------------------------------------------------------

def _platform_skill_links(root=None):
    """从 manifest [platform.*] 读披露配置，返回全部 (link_path, target_dir)。

    层自动发现：对公司 home（含 company-template 母版）扫「含 skills/ 的目录」
    ——公司根本身 + 一级子目录（E*/T*/templates 下含 skills/ 的实体层）。
    新员工/新团队建好 skills/ 即自动纳入，无需登记（呼应 P7）。
    """
    root = root or _find_root()
    if root is None:
        return []
    g = _load_toml(os.path.join(root, "opc.toml"))
    platforms = [(name, cfg.get("skill_link"))
                 for name, cfg in g.get("platform", {}).items() if cfg.get("skill_link")]
    if not platforms:
        return []
    company_dirs = []
    for cid in all_company_ids(root):
        try:
            company_dirs.append(load_company(cid).home_abs)
        except Exception:
            continue          # 锚断链时 doctor 的锚检查项会报，这里不重复
    tpl = os.path.join(root, "company-template")
    if os.path.isdir(tpl):
        company_dirs.append(tpl)   # 建司母版同样有披露层
    out = []
    for cdir in company_dirs:
        for layer in _skill_layers(cdir):
            for _name, rel in platforms:
                out.append((os.path.join(layer, rel), os.path.join(layer, "skills")))
    return out


def _skill_layers(company_dir):
    """一个公司内所有「技能层」目录（含 skills/ 的）：公司根 + 一级实体子目录。"""
    layers = []
    if not os.path.isdir(company_dir):
        return layers
    if os.path.isdir(os.path.join(company_dir, "skills")):
        layers.append(company_dir)
    for entry in sorted(os.listdir(company_dir)):
        d = os.path.join(company_dir, entry)
        if entry.startswith(".") or not os.path.isdir(d):
            continue
        if os.path.isdir(os.path.join(d, "skills")):
            layers.append(d)
    return layers


def ensure_links(root=None):
    """同步全部 OS 级链接 + 规范链（幂等，可反复跑）：
    ① 稳定锚 companies/<cid> -> 真实公司目录（复用 sync_links）；
    ② 各层技能披露 {层}/.workbuddy/skills -> {层}/skills（按 manifest [platform.*] 配置）；
    ③ 四级规范链 AGENTS.md 声明（按 roster 派生，2026-08-31）——组织变动后跑本命令即重建。
    返回 (ok_list, err_list)。scripts/link-company 与未来 watcher 都只调本函数。"""
    root = root or _find_root()
    if root is None:
        return [], ["未找到 opc.toml（OPC 根）"]
    ok, err = sync_links(root)
    for link, target in _platform_skill_links(root):
        if _link_resolves_to(link, target):
            continue
        if os.path.lexists(link) and not _remove_link(link):
            err.append(f"{link}: 旧链接无法删除（请人工处理）")
            continue
        os.makedirs(os.path.dirname(link), exist_ok=True)
        try:
            _create_link(link, target)
            ok.append(f"技能披露 {os.path.relpath(link, root)} -> skills/")
        except Exception as e:
            err.append(f"{link}: 建链失败：{e}")
    try:
        acts, issues = sync_agent_chains(root)
        ok += [f"规范链: {a}" for a in acts]
        err += [f"规范链（异常）: {i}" for i in issues]
    except Exception as e:
        err.append(f"规范链同步失败：{e}")
    return ok, err


def check_disclosure_links(root=None):
    """技能披露链接完整性（doctor 第 5 项，error 级）：根治「门禁假绿」——
    披露链接缺失/断链时平台不披露技能，agent 行为退化，此前 doctor 却报全绿。"""
    root = root or _find_root()
    issues = []
    for link, target in _platform_skill_links(root):
        rel = os.path.relpath(link, root) if root else link
        if not os.path.lexists(link):
            issues.append(f"技能披露链接缺失：{rel} → 跑 `--ensure-links` 重建")
        elif not _link_resolves_to(link, target):
            issues.append(f"技能披露链接失效/指错：{rel} → 跑 `--ensure-links` 重建")
    return issues


def diff_template(root=None, cid=None):
    """C001 ↔ company-template 双向 diff（2026-08-28 Q5 拍板：机制改动波及面
    「C001/总管/template/根文档」四处同步，靠人记必漂移——机器发现、人工决策）。

    归一化后比较（消除假差异）：
      - 换行符（CRLF/LF）；
      - 公司 ID 占位符：实例侧 `C001` ↔ 模板侧 `<本司ID>` 统一映射为 `<CID>`；
    排除实例专属内容（两边都不比）：实体数据目录 E*/T*/P*、workbench/tasks|archive、
    memory/、workspace/、.workbuddy、看板产物 *-data.js / tasks-data.json、台账/花名册。

    返回 dict：{same: n, diff: [(rel, plus, minus)], only_company: [...], only_template: [...]}。
    """
    root = root or _find_root()
    g = _load_toml(os.path.join(root, "opc.toml"))
    cids = [k for k in g.get("company", {}) if k != "DEFAULT"]
    cid = cid or (cids[0] if cids else None)
    if not cid:
        raise ValueError("manifest 无公司，无可比对实例")
    company_dir = load_company(cid).home_abs
    template_dir = os.path.join(root, "company-template")

    import difflib

    def _norm(text):
        t = text.replace("\r\n", "\n")
        t = (t.replace(f"companies/{cid}", "companies/<CID>")
              .replace(f"opc://company:{cid}", "opc://company:<CID>")
              .replace(cid, "<CID>").replace("<本司ID>", "<CID>")
              .replace("C00x", "<CID>"))   # 模板建司占位符（create-company 问卷用）
        return t

    _EXCL_DIRS = NON_DOC_DIRS | {"memory", "workspace"}
    _EXCL_FILE = re.compile(r"(-data\.js|tasks-data\.json|task-index\.\w+|roster\.md|patrol-log\.md|"
                            r"patrol-state\.json|patrol-pending\.md|INDEX\.md)$")
    _pfx = "|".join(re.escape(p) for p in set(entity_types().values()))
    _ENTITY = re.compile(rf"^((?:{_pfx})\d{{3,}})(?:-.+)?$")   # 前缀唯一真相在 [entity_types]（P25）；(?:) 防 \d 只绑定最后一个备选

    def _walk(base):
        """收集 {rel_path: abs_path}；workbench 只比 README/KANBAN_ARCHITECTURE 等机制文档，
        tasks/affairs/archive 等数据区排除；实体目录（实例专属）排除，templates/ 骨架保留。"""
        out = {}
        if not os.path.isdir(base):
            return out
        for dirpath, dirs, files in os.walk(base):
            rel_dir = os.path.relpath(dirpath, base)
            parts = [] if rel_dir == "." else rel_dir.split(os.sep)
            if any(p in _EXCL_DIRS or (p and _ENTITY.match(p)) for p in parts):
                dirs[:] = []
                continue
            if "workbench" in parts and parts[-1] != "workbench":
                dirs[:] = []      # workbench 数据子区（tasks/affairs/archive…）不比
                if "archive" in parts:
                    files = []    # 归档区=实例专属历史过程文档，整体不比
            dirs[:] = [d for d in dirs if d not in _EXCL_DIRS and not _ENTITY.match(d)]
            if os.path.basename(dirpath) == "workbench":
                dirs[:] = [d for d in dirs if not _ENTITY.match(d)]
            for fn in files:
                if (_EXCL_FILE.search(fn) or fn.endswith(".tmp")
                        or (fn.startswith(".opc-") and fn.endswith(".lock"))):
                    continue
                fp = os.path.join(dirpath, fn)
                rel = os.path.relpath(fp, base).replace(os.sep, "/")
                if rel == "dashboard.html":
                    continue      # 公司根 dashboard.html 是生成产物（模板真身在 page-templates/）
                if rel in (".mcp.json", ".cursor/mcp.json", ".claude/settings.json") or fn == ".DS_Store":
                    continue      # 工位机器配置是本机生成物（install_mcp_servers）；.DS_Store 是系统垃圾——都不属模板
                out[rel] = fp
        return out

    a, b = _walk(company_dir), _walk(template_dir)
    diff, same = [], 0
    for rel in sorted(set(a) & set(b)):
        try:
            ta = _norm(_read_file(a[rel]))
            tb = _norm(_read_file(b[rel]))
        except OSError:
            continue
        if ta == tb:
            same += 1
            continue
        plus = sum(1 for l in difflib.ndiff(ta.splitlines(), tb.splitlines()) if l.startswith("+"))
        minus = sum(1 for l in difflib.ndiff(ta.splitlines(), tb.splitlines()) if l.startswith("-"))
        diff.append((rel, plus, minus))
    # 已知差异登记（机器发现 + 人工决策的闭环）：实例专属差异登记在根
    # template-diff-allowlist.md（一行一个相对路径，# 注释）；未登记的差异会被
    # 本函数标出并在 doctor 出 warning——不是禁止，但不许无人知情地漂移。
    allow = set()
    for ln in _read_file(os.path.join(root, "template-diff-allowlist.md")).splitlines():
        ln = ln.split("#", 1)[0].strip()    # 行内 # 起为注释（清单是给人读的，允许行尾说明）
        if ln:
            allow.add(ln.rstrip("/"))
    diffs = [rel for rel, _p, _m in diff]
    _allowed = lambda rel: rel in allow or any(rel.startswith(a + "/") for a in allow)   # 目录条目前缀匹配
    unregistered = [rel for rel in diffs + sorted(set(a) - set(b)) + sorted(set(b) - set(a))
                    if not _allowed(rel)]
    return {"cid": cid, "same": same, "diff": diff,
            "only_company": sorted(set(a) - set(b)),
            "only_template": sorted(set(b) - set(a)),
            "unregistered": unregistered}


# ---------------------------------------------------------------------------
# 双份技能收口（方案 C，2026-08-30 拍板）：纪律类技能「实例先行」（P31 判例），
# 真相源在实例（C001），--sync-skills 单向刷进 company-template（开司快照源）。
# 实例↔模板允许的差异仍走 diff-template/allowlist；C002 开司换轨根层 junction
# 见 create-company SKILL.md 三·七节（方案 B）。
# ---------------------------------------------------------------------------

# 相对实例根的技能目录；E0000* 按总管 ID 前缀匹配（决策 #17），模板侧固定 E0000-AI员工-总管
_SYNC_SKILLS = (
    "skills/ticket-system", "skills/worklog-discipline",
    "skills/concurrent-work", "skills/patrol", "skills/privacy-publish",
    "E0000*/skills/dispatch-sop", "E0000*/skills/mechanism-sop", "E0000*/skills/ticket-split",
)


def _to_template_text(text):
    """实例文本 → 模板占位符文本（C001→C00x，create-company 问卷回填约定，与 diff_template 归一口径一致）。"""
    return text.replace("C001", "C00x")


def sync_tree(src_dir, dst_dir, transform=None, dry_run=False, log=None):
    """镜像同步 src → dst：递归复制、逐文件 transform 后写入、删除 dst 独有的文件/目录。
    返回动作数。文本按 UTF-8 读写（保换行符）；不可解码文件原样字节复制。"""
    log = log or (lambda m: print(m))
    n = 0
    for dirpath, _dirs, files in os.walk(src_dir):
        rel = os.path.relpath(dirpath, src_dir)
        target = dst_dir if rel == "." else os.path.join(dst_dir, rel)
        if not dry_run:
            os.makedirs(target, exist_ok=True)
        for fn in sorted(files):
            src_f, dst_f = os.path.join(dirpath, fn), os.path.join(target, fn)
            rel_name = os.path.relpath(dst_f, dst_dir).replace(os.sep, "/")
            try:
                with open(src_f, "r", encoding="utf-8", newline="") as fh:
                    content = fh.read()
                if transform:
                    content = transform(content)
                if not dry_run:
                    with open(dst_f, "w", encoding="utf-8", newline="") as fh:
                        fh.write(content)
            except UnicodeDecodeError:      # 非文本文件原样复制
                if not dry_run:
                    shutil.copyfile(src_f, dst_f)
            log(f"  [sync·{'dry' if dry_run else '写'}] {rel_name}")
            n += 1
    for dirpath, dirs, files in os.walk(dst_dir, topdown=False):
        rel = os.path.relpath(dirpath, dst_dir)
        for fn in sorted(files):
            dst_f = os.path.join(dirpath, fn)
            src_f = os.path.join(src_dir, rel, fn)
            if not os.path.isfile(src_f):
                if not dry_run:
                    os.remove(dst_f)
                log(f"  [sync·删] {os.path.relpath(dst_f, dst_dir).replace(os.sep, '/')}"
                    + ("（dry）" if dry_run else ""))
                n += 1
        for d in sorted(dirs):
            dst_d = os.path.join(dirpath, d)
            if not os.path.isdir(os.path.join(src_dir, rel, d)):
                if not dry_run:
                    shutil.rmtree(dst_d)
                log(f"  [sync·删目录] {os.path.relpath(dst_d, dst_dir).replace(os.sep, '/')}"
                    + ("（dry）" if dry_run else ""))
                n += 1
    return n


def sync_skills(root=None, dry_run=False):
    """执行单向同步（见上方方案 C 说明）。返回动作数。"""
    root = root or _find_root()
    g = _load_toml(os.path.join(root, "opc.toml"))
    cids = [k for k in g.get("company", {}) if k != "DEFAULT"]
    if not cids:
        raise ValueError("manifest 无公司，无实例真相源可同步")
    company = load_company(cids[0]).home_abs
    template = os.path.join(root, "company-template")
    total = 0
    for rel in _SYNC_SKILLS:
        pairs = []
        if "*" in rel:
            prefix, tail = rel.split("/", 1)
            matches = sorted(n for n in os.listdir(company) if n.startswith(prefix.rstrip("*"))
                             and os.path.isdir(os.path.join(company, n)))
            if matches:
                pairs.append((os.path.join(company, matches[0], tail),
                              os.path.join(template, "E0000-AI员工-总管", tail)))
        else:
            pairs.append((os.path.join(company, rel), os.path.join(template, rel)))
        for src, dst in pairs:
            if not os.path.isdir(src):
                print(f"  [sync·跳过] {os.path.relpath(src, root)}（实例侧不存在）")
                continue
            print(f"  [sync] {os.path.relpath(dst, root)} ← {os.path.relpath(src, root)}")
            total += sync_tree(src, dst, transform=_to_template_text, dry_run=dry_run)
    print(f"[sync-skills] {'dry-run 预览：' if dry_run else '完成：'}共 {total} 个动作"
          + ("" if dry_run else "（建议跑 --diff-template 复核归一）"))
    return total


def _read_file(p):
    """读取文本文件，失败返回空串（用于钩子/配置探测）。"""
    try:
        with open(p, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


# 公开别名：跨模块读取文本统一走 read_text（原 _read_file 是私有命名，
# 却被 tickets/dashboards 当公共契约依赖——抽象泄漏，转正为公开 API）。
read_text = _read_file


def _hook_installed(root):
    """pre-commit 是否已装：认 .git/hooks/pre-commit 或 core.hooksPath=scripts 两种方式。"""
    hook = os.path.join(root, ".git", "hooks", "pre-commit")
    if os.path.isfile(hook) and "opc_resolver" in _read_file(hook):
        return True
    try:
        r = subprocess.run(["git", "config", "--get", "core.hooksPath"],
                           cwd=root, capture_output=True, text=True, check=False)
        hooks_path = r.stdout.strip()
    except OSError:
        hooks_path = ""
    if hooks_path:
        candidate = os.path.join(root, hooks_path, "pre-commit")
        if os.path.isfile(candidate) and "opc_resolver" in _read_file(candidate):
            return True
    return False


def _git_local(root, *args):
    return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=10)

def _hooks_dir(root):
    result = _git_local(root, "rev-parse", "--git-path", "hooks")
    if result.returncode:
        return None
    value = result.stdout.strip()
    return value if os.path.isabs(value) else os.path.join(root, value)

def install_hook(root=None):
    """Install OPC commit/push/split-sync hooks, preserving unrelated custom hooks."""
    root = root or _find_root()
    directory = _hooks_dir(root)
    if not directory:
        return False, "非 Git 检出：跳过机器级 hooks"
    os.makedirs(directory, exist_ok=True)
    for name in ("pre-commit", "pre-push", "post-commit"):
        src, dst = os.path.join(root, "scripts", name), os.path.join(directory, name)
        data = open(src, "rb").read()
        old = open(dst, "rb").read() if os.path.isfile(dst) else b""
        if old and old != data and b"OPC" not in old:
            return False, f"保留自定义 {name}；需要合并 OPC 门禁"
        if old != data:
            with open(dst, "wb") as f:
                f.write(data)
        if not sys.platform.startswith("win"):
            os.chmod(dst, 0o755)
    if _git_local(root, "config", "--get", "opc.publicRemote").returncode:
        if _git_local(root, "config", "opc.publicRemote", "origin").returncode:
            return False, "公开远程配置失败"
    return True, directory

def push_guard_issues(root):
    directory = _hooks_dir(root)
    if directory is None:
        return []
    for name in ("pre-commit", "pre-push", "post-commit"):
        path = os.path.join(directory, name)
        expected = open(os.path.join(root, "scripts", name), "rb").read()
        if not os.path.isfile(path) or open(path, "rb").read() != expected:
            return [f"{name} 未安装或版本陈旧；运行 --bootstrap"]
        if not sys.platform.startswith("win") and not os.access(path, os.X_OK):
            return [f"{name} 缺少执行权限"]
    return []


def _repair(root):
    """doctor 自愈段（2026-08-29 拍板「系统自己完成初始化」）：凡是「安全 + 幂等 +
    可自动补」的前置条件，检查前先修——agent 按门禁跑 doctor 的那一刻，
    缺锚建锚、缺披露链接建链接、缺钩子装钩子、缺看板数据重生成。
    返回修复动作列表（供 doctor 打印 [fix] 行）。"""
    fixed = []
    ok, err = ensure_links(root)
    fixed += [f"OS 级链接：{m}" for m in ok if "无需改动" not in m]
    fixed += [f"OS 级链接（异常）：{m}" for m in err]
    if not _hook_installed(root) or push_guard_issues(root):
        hok, hmsg = install_hook(root)
        if hok:
            fixed.append(f"pre-commit 门禁已装：{hmsg}")
        else:
            fixed.append(f"pre-commit 门禁安装失败：{hmsg}")
    # 看板数据缺失 → 重生成（仅缺产物时，避免每次 doctor 都重算）
    py = sys.executable or "python"
    for cid in all_company_ids(root):
        try:
            cfg = load_company(cid)
        except Exception:
            continue
        if not os.path.isfile(cfg.tasks_data_abs) and os.path.isdir(cfg.workbench_abs):
            for mod in ("opc_tickets.py", "opc_dashboards.py"):
                r = subprocess.run([py, os.path.join(root, mod), "--company", cid],
                                   cwd=root, capture_output=True, text=True, encoding="utf-8", check=False)
                if r.returncode == 0:
                    fixed.append(f"看板数据已重建（{cid} ← {mod}）")
                else:
                    fixed.append(f"看板数据重建失败（{mod}）：{(r.stderr or r.stdout).strip().splitlines()[-1:]}")
    # 员工 AGENTS.md 是生成物：persona / 花名册 / 能力包 rules 变了 → 重建（只重建过期的；手改过的不碰，doctor 另报）
    try:
        import opc_build
        built, _ = opc_build.audit(root, auto_fix=True)
        if built:
            fixed.append(f"员工 AGENTS.md 已按 persona.md + 能力包重建：{'、'.join(built[:6])}")
    except Exception as e:
        fixed.append(f"员工 AGENTS.md 重建异常：{e!r}")
    return fixed


def doctor(root=None, auto_fix=True, machine_state=True):
    """系统初始化自检（init gate）：检查「系统正常跑」的前置条件。

    返回 (errors, warnings)。用于 agent 开工前门禁——全绿才进入业务。
    自愈（2026-08-29 拍板「系统自己完成初始化」）：auto_fix=True（默认）时，
    检查前先自动补齐安全幂等项（锚 / 技能披露链接 / pre-commit 钩子 / 缺失的
    看板数据），修复动作以 [fix] 行打印——新 clone 后 agent 跑一次 doctor
    即完成自举，不再依赖用户手补。
    退出码：有 error 则 1（阻断），仅 warning 则 0（放行）。
    """
    root = root or _find_root()
    if root is None:
        return ["未找到 opc.toml（OPC 根）——先在 OPC 仓库根目录运行"], []
    errors, warns = [], []
    if auto_fix:
        for m in _repair(root):
            print("[fix]", m)

    # 1. Python 版本 ≥ 3.11（tomllib 依赖）
    if sys.version_info < (3, 11):
        errors.append(f"Python 版本过低 {sys.version.split()[0]}，需 ≥3.11（opc_resolver 依赖 tomllib）")
    else:
        warns.append(f"Python {sys.version.split()[0]} ≥3.11 ✓")

    # 2. 稳定锚 companies/<cid> 存在且指向真实目录（运行时层物理入口）
    g = _load_toml(os.path.join(root, "opc.toml"))
    cids = [k for k in g.get("company", {}) if k != "DEFAULT"]
    if not cids:
        warns.append("opc.toml 无 [company.<cid>] 段（无公司需建锚）")
    for cid in cids:
        link = os.path.join(root, "companies", cid)
        if not os.path.lexists(link):
            errors.append(f"稳定锚缺失：companies/{cid} 不存在 → 跑 `python opc_resolver.py --bootstrap`")
        else:
            real = os.path.realpath(link)
            if not os.path.isdir(real):
                errors.append(f"稳定锚失效：companies/{cid} 未指向有效目录 → 跑 `python opc_resolver.py --bootstrap`")
            else:
                warns.append(f"稳定锚 companies/{cid} -> {real} ✓")

    # 3. pre-commit 门禁（自愈段已尝试安装；仍缺则提示手动）
    if _hook_installed(root):
        warns.append("pre-commit 门禁已装 ✓")
    else:
        warns.append("pre-commit 门禁未装（提交前不拦截失效引用）→ 跑 `python opc_resolver.py --bootstrap`")

    errors.extend(push_guard_issues(root))

    # 3a. 会话门禁钩子覆盖面（2026-08-31）：开工门禁的强制力来自平台会话钩子，
    #     不靠 agent「记得跑 doctor」；未覆盖仅提示（安装是显式动作，不自动改平台配置）
    try:
        missing = [n for n, ok in session_gate_coverage(root) if not ok]
        if missing:
            warns.append(f"会话门禁钩子未覆盖：{'、'.join(missing)}"
                         f" → 跑 `python opc_resolver.py --install-hooks`（会话启动自动跑 doctor）")
        else:
            warns.append("会话门禁钩子已覆盖 ✓（会话启动自动跑 doctor）")
    except Exception:
        pass

    # 3a''. 能力包依赖：技能 frontmatter requires 声明的本机命令没装 → 拥有它的员工用不了对应工具（只提示）
    try:
        lacks = []
        for cid in all_company_ids(root):
            home = load_company(cid, root).home_abs
            for layer, _is_co in opc_model._skill_layers_with_scope(home):
                for sk in opc_model.list_skills(layer):
                    lacks += [f"{cid}/{os.path.basename(layer) if not _is_co else '公司'}/{sk['name']} 需要 `{r}`"
                              for r in sk["requires"] if not shutil.which(r)]
        if lacks:
            warns.append("能力包依赖未安装（拥有它的员工用不了相关工具）：" + "；".join(lacks[:5])
                         + (f" 等 {len(lacks)} 项" if len(lacks) > 5 else ""))
    except Exception:
        pass

    # 3a-conflict. 技能冲突（纪律从上、手艺从近）：同名覆盖被拦下 / 覆盖没声明来源——机器发现，人裁决
    try:
        confs = []
        for cid in all_company_ids(root):
            confs += [f"{c['eid']}：{c['msg']}" for c in opc_model.skill_conflicts(load_company(cid, root).home_abs, cid)]
        if confs:
            warns.append(f"技能冲突 {len(confs)} 处（明细：python opc_model.py --skill-conflicts）：" + "；".join(confs[:3]))
    except Exception:
        pass

    # 3a-build. 员工 AGENTS.md 被手改（生成物签名对不上）：改动该进 persona.md，否则下次重建会丢
    try:
        import opc_build
        warns += opc_build.audit(root, auto_fix=False)[1]
    except Exception:
        pass

    # 3a'. 聊天派活入口（MCP）：配置含本机绝对路径、不入库 → clone/搬家/换解释器后自愈重写（幂等，不变不落盘）
    try:
        miss = mcp_coverage(root)
        if miss and auto_fix:
            install_mcp_servers(root)
            print(f"[fix] 聊天派活入口（MCP）已登记：{len(miss)} 处（新会话生效）")
            miss = mcp_coverage(root)
        warns.append("聊天派活入口（MCP opc）已登记 ✓" if not miss else
                     f"聊天派活入口（MCP）缺 {len(miss)} 处 → 跑 `python opc_resolver.py --install-hooks`")
    except Exception:
        pass

    # 3b. OPC 服务探活 + 根身份校验（决策 #18：巡检/通知/看板实时化全部由常驻服务承载；
    #     机器级状态不自动拉起——CI/临时环境没有服务属正常，缺失仅提示。
    #     2026-08-30 排查收口：多 clone/目录搬家后，端口上可能是伺服**别的根**的服务——
    #     只探活不验身份会假绿（看板开着但永远不更新），故必须对 ping 的 root 字段。
    #     自愈：自启项指向旧目录时就地重写（幂等）；运行中的旧进程由用户/agent 按提示处置）
    try:
        import opc_service
        port, body = opc_service.service_probe()   # 不传 port：感知启动时的端口顺延
        if port is not None:
            svc_root = (body or {}).get("root") or ""
            if not svc_root:
                warns.append(f"OPC 服务在跑 ✓（http://127.0.0.1:{port}）"
                             f"——但为旧版本（ping 无 root 字段），建议 taskkill /PID "
                             f"{(body or {}).get('pid') or '?'} /F 后重启以启用根身份校验/静态缓存防护")
            elif os.path.normcase(os.path.realpath(svc_root)) == os.path.normcase(os.path.realpath(root)):
                warns.append(f"OPC 服务在跑 ✓（http://127.0.0.1:{port}，根一致，看板实时化+巡检+通知）")
            else:
                pid = (body or {}).get("pid") or "?"
                warns.append(f"⚠️ 端口 {port} 上是**别的 OPC 根**的服务（serves {svc_root}）"
                             f"——本根的看板/巡检不会更新！"
                             f"处置：taskkill /PID {pid} /F（Windows）杀掉旧进程后重跑 bootstrap/服务；"
                             f"若是目录搬家/多 clone 导致，确认要留哪一份")
        else:
            warns.append(f"OPC 服务未运行（巡检/通知/看板「同步」直算不会工作）"
                         f"→ 启动文件夹自启项，或 `python opc_service.py`；首次部署跑 --bootstrap")
        # 自启项陈旧检查独立于运行中的服务：VBS/crontab 决定「下次开机起谁」——
        # 目录搬家/多 clone 后指向旧目录，重启后就会悄悄伺服别的根（幂等重写自愈）
        if machine_state and not os.environ.get("CI"):
            stale, detail = opc_service.startup_script_stale()
            owner = opc_service.startup_owner() if stale else ""
            other_live = bool(owner) and os.path.isfile(owner) and \
                os.path.realpath(owner) != os.path.realpath(opc_service.__file__)
            if stale and other_live:
                # 另一份 OPC（第二个 clone / 测试副本）仍在用自启项：不抢——抢了会让那份重启后失去服务
                warns.append(f"自启项属于另一份 OPC（{os.path.dirname(owner)}）；要让本目录接管，跑 `python opc.py bootstrap`")
            elif stale and auto_fix:
                opc_service.register_startup(opc_service._service_cfg()["port"])
                warns.append(f"[fix] 自启项已重指向本根（原：{detail}；重启后生效）")
            elif stale:
                warns.append(f"自启项陈旧（{detail}）；只读检查未修改机器状态")
        else:
            warns.append("CI/离线检查：跳过机器级自启项修改")
    except Exception as exc:
        warns.append(f"OPC 服务状态检查失败：{exc}")

    # 4. 命名空间全文扫描（核心，失效即阻断）
    iss = check_links()
    if iss:
        errors.append(f"命名空间存在 {len(iss)} 处失效引用 → 跑 `python opc_resolver.py --check` 查看并修")
    else:
        warns.append("命名空间全文扫描自洽 ✓")

    for key, declaration in private_entities(root).items():
        try:
            cid, etype, eid = key.split("/")
            resolve_entity(cid, etype, eid)
        except PrivateEntityUnavailable:
            warns.append(f"私有实体 {key} 未挂载（显式声明；资料未恢复，不能访问其交付物）")
        except Exception as exc:
            errors.append(f"私有实体声明异常 {key}：{exc}")

    # 5. OS 级链接完整性（稳定锚已在第 2 项；这里查各层技能披露，缺失即阻断——防门禁假绿）
    disc = check_disclosure_links(root)
    if disc:
        errors.extend(disc)
    else:
        warns.append("技能披露链接完整 ✓")

    # 6. 实例 ↔ 模板一致性（四处同步铁律的机器化）：未登记差异仅 warning 不阻断
    #    （差异可能是实例专属内容——人工决策：登记 allowlist 或回改模板）
    try:
        dt = diff_template(root)
        if dt.get("unregistered"):
            warns.append(f"实例 ↔ company-template 有 {len(dt['unregistered'])} 份未登记差异"
                         f"（{'、'.join(dt['unregistered'][:3])}…）"
                         f"→ `python opc_resolver.py --diff-template` 查看，登记 template-diff-allowlist.md 或回改")
        else:
            warns.append("实例 ↔ 模板 diff 无未登记差异 ✓")
    except Exception as e:
        warns.append(f"模板 diff 检查未跑成（{e}）——不影响门禁，可手动 `--diff-template` 排查")

    # 7. 技能体量门禁（P31）：SKILL.md 正文是路由器不是百科，超限出 warning——
    #    细节拆 Level 3 附属文件按需读（渐进式披露），机器发现、人工决策
    heavy, seen = [], set()
    bases = [os.path.join(root, "company-template")]
    for cid in cids:
        try:
            bases.append(load_company(cid).home_abs)
        except Exception:
            pass
    for base_dir in bases:
        for dirpath, dirs, files in os.walk(base_dir):
            dirs[:] = [d for d in dirs if d not in NON_DOC_DIRS | {"memory", "workspace", "archive"}]
            if "SKILL.md" not in files:
                continue
            fp = os.path.join(dirpath, "SKILL.md")
            rp = os.path.realpath(fp)          # 实例锚/披露链接会造成同文件多路到达，按 realpath 去重
            if rp in seen:
                continue
            seen.add(rp)
            body, in_fm, saw_fm = 0, False, False
            for ln in _read_file(fp).splitlines():
                if not in_fm:
                    if ln.strip() == "---":    # frontmatter 开始
                        in_fm, saw_fm = True, True
                    else:
                        body += 1              # 无 frontmatter 的文件：全文按正文计
                    continue
                if ln.strip() == "---":        # frontmatter 结束，其后为正文
                    in_fm = False
            if body > 120:
                heavy.append(f"{os.path.relpath(fp, root)}（正文 {body} 行）")
    if heavy:
        warns.append(f"{len(heavy)} 份 SKILL.md 正文超 P31 上限（120 行）：{'、'.join(heavy[:3])}"
                     f"{'…' if len(heavy) > 3 else ''}——细节拆 Level 3 附属文件，正文只留规则主干")
    else:
        warns.append("SKILL.md 正文体量全部达标 ✓")

    return errors, warns


def bootstrap(root=None, heartbeat=True, heartbeat_every=30):
    """一键自举（2026-08-29 拍板「系统自己完成初始化，不依赖用户操作」）：
    新 clone / 新电脑上把全部「事先准备」自动做完——
      ① OS 级链接（稳定锚 + 各层技能披露，ensure_links）
      ② pre-commit 门禁钩子（install_hook）
      ③ 看板数据重建（opc_tickets / opc_dashboards，产物不入库 clone 后必缺）
      ④ 技能索引（opc_model --sync-index，INDEX.md 生成物）
      ⑤ OPC 服务自启项（决策 #18：启动文件夹 vbs，headless 常驻，承载巡检/通知/
         看板实时化——唯一的机器级副作用，故可 heartbeat=False 关闭；
         heartbeat/heartbeat_every 参数保留占位兼容旧调用，已无心跳语义）
    最后跑 doctor 终检（其自愈段兜底）。返回 (errors, warnings)。
    """
    root = root or _find_root()
    if root is None:
        print("[ERR] 未找到 opc.toml（OPC 根）——请在 OPC 仓库根运行")
        return ["未找到 opc.toml"], []
    print("[init] OPC 自举开始……")
    py = sys.executable or "python"
    cids = all_company_ids(root)
    init_errors = []

    # ① ② doctor 自愈段统一做（幂等，结果随终检打印）；这里先补数据与索引：
    for cid in cids:
        for mod in ("opc_tickets.py", "opc_dashboards.py"):
            r = subprocess.run([py, os.path.join(root, mod), "--company", cid],
                               cwd=root, capture_output=True, text=True, encoding="utf-8", check=False, timeout=120)
            if r.returncode:
                init_errors.append(f"{mod} --company {cid} 失败（退出码 {r.returncode}）")
            tail = (r.stdout or r.stderr or "").strip().splitlines()
            print(f"[init] {mod} --company {cid} ->", "ok" if r.returncode == 0
                  else f"FAILED（{tail[-1] if tail else r.returncode}）")
    r = subprocess.run([py, os.path.join(root, "opc_model.py"), "--sync-index"],
                       cwd=root, capture_output=True, text=True, encoding="utf-8", check=False, timeout=120)
    if r.returncode:
        init_errors.append(f"opc_model --sync-index 失败（退出码 {r.returncode}）")
    print("[init] opc_model --sync-index ->", "ok" if r.returncode == 0 else "FAILED")

    # ⑤ OPC 服务自启项 + 当场拉起（决策 #18：唯一机器级副作用；新 clone 零感知——
    #    用户不需要知道这个进程存在，bootstrap 后看板/巡检/通知即全部生效。
    #    heartbeat 参数名保留兼容旧口径；CI 环境不注册、不拉起）
    if heartbeat and cids and not os.environ.get("CI"):
        import opc_service   # 运行时惰性导入（服务依赖本模块，避免环）
        try:
            p = opc_service.register_startup(opc_service._service_cfg()["port"])
            print(f"[init] OPC 服务自启已挂：{p}")
        except Exception as e:
            init_errors.append(f"自启注册失败：{e}")
            print(f"[init] 自启注册失败（当场启动仍将独立尝试）：{e}")
        try:
            started = opc_service.ensure_started()
            print("[init] OPC 服务已拉起并通过身份探活" if started else "[init] OPC 服务已在跑或 CI 环境")
        except Exception as e:
            init_errors.append(f"OPC 服务启动失败：{e}")
            print(f"[init] OPC 服务启动失败：{e}")
    elif not cids:
        print("[init] 无公司，跳过服务自启与看板重建")
    elif os.environ.get("CI"):
        print("[init] CI 环境：跳过机器级服务注册与启动")

    # 会话门禁钩子（2026-08-31）：开工门禁不靠 agent「记得跑 doctor」，
    # 装进各平台 SessionStart（幂等，未核实 schema 的平台明确标注兜底）
    try:
        for plat, st in install_session_gates(root):
            print(f"[init] 会话门禁钩子 {plat}: {st}")
    except Exception as e:
        print(f"[init] 会话门禁钩子安装失败（不影响其他机制，可手动 --install-hooks）：{e}")
    try:
        for plat, st in install_mcp_servers(root):
            print(f"[init] 聊天派活入口（MCP）{plat}: {st}")
    except Exception as e:
        print(f"[init] MCP 登记失败（不影响其他机制，可手动 --install-hooks）：{e}")

    errs, ws = doctor(root, auto_fix=True, machine_state=heartbeat)
    errs = init_errors + errs
    print(f"[init] 自举完成：{'全绿 ✓' if not errs else f'{len(errs)} 项未过（见上）'}"
          + ("" if heartbeat and cids else "（未挂服务自启：--no-heartbeat）"))
    return errs, ws


# ---------------------------------------------------------------------------
# selftest：核心解析行为的内置回归测试（临时目录，不碰真实数据）
# ---------------------------------------------------------------------------

def selftest():
    import tempfile
    ok = True

    def check(name, cond):
        nonlocal ok
        print(("  ✓ " if cond else "  ✗ ") + name)
        if not cond:
            ok = False

    print("运行内置自测…")
    # 0) 实体类型注册表：内置默认 + manifest 覆盖通道
    reg = entity_types()
    check("实体注册表默认三件套", reg == {"employee": "E", "team": "T", "project": "P"})
    # 1) URI 解析：未知公司必须报错（绝不静默返回假路径）
    try:
        resolve("opc:" + "//company:C999_NOPE/workbench")
        check("未知公司报错", False)
    except FileNotFoundError:
        check("未知公司报错", True)
    # 2) skill 不存在必须报错（原版静默拼接漏网）
    try:
        resolve_entity("C001", "skill", "不存在的技能" + "XYZ")
        check("不存在 skill 报错", False)
    except FileNotFoundError:
        check("不存在 skill 报错", True)
    # 3) 真实 skill 存在 → 解析成功
    try:
        p = resolve("opc:" + "//company:C001/skill/ticket-system")
        check("存在 skill 解析", os.path.isdir(p))
    except Exception:
        check("存在 skill 解析", False)
    # 4) 子路径不再被截断（原版 opc://.../skill/x/SKILL.md 静默丢 SKILL.md）
    try:
        p = resolve("opc:" + "//company:C001/skill/ticket-system/SKILL.md")
        check("实体子路径保留", os.path.isfile(p) and p.endswith("SKILL.md"))
    except Exception:
        check("实体子路径保留", False)
    # 5) 不存在的子路径报错
    try:
        resolve("opc:" + "//company:C001/skill/ticket-system/不存在.md")
        check("不存在子路径报错", False)
    except FileNotFoundError:
        check("不存在子路径报错", True)
    # 6) 实体类型前缀校验（team 配 E 编号必须拒绝）
    try:
        resolve("opc:" + "//company:C001/team/E0000")
        check("类型前缀校验", False)
    except ValueError:
        check("类型前缀校验", True)
    # 7) 真实实体解析（employee E0000）
    try:
        p = resolve("opc:" + "//company:C001/employee/E0000")
        check("实体解析 employee/E0000", os.path.isdir(p))
    except Exception:
        check("实体解析 employee/E0000", False)
    # 8) 不支持 scheme 报错（文档别名 opc:/@ 未实现，不得静默）
    try:
        resolve("opc:" + ":skill/ticket-system")
        check("别名 scheme 报错", False)
    except ValueError:
        check("别名 scheme 报错", True)
    # 9) 扫描器：中文标点不吸入 URI
    m = _REF_RE.search("见 opc:" + "//company:C001/roster。后续")
    check("中文句号不吸入", m is None or not m.group(0).endswith("。"))
    # 10) 扫描器：GBK 文件中的引用仍可发现（latin-1 兜底）
    with tempfile.TemporaryDirectory() as tmp:
        gb = os.path.join(tmp, "gb.md")
        with open(gb, "w", encoding="gbk") as fh:
            fh.write("引用 opc://company:C001/workbench 测试\n")
        found = scan_refs(tmp)
        check("GBK 文件引用可发现", "opc://company:C001/workbench" in found)
        # 中文标点场景再验一次文件级
        cn = os.path.join(tmp, "cn.md")
        with open(cn, "w", encoding="utf-8") as fh:
            fh.write("见 opc://company:C001/roster。完\n")
        found2 = scan_refs(tmp)
        uris = [u for u in found2 if u.startswith("opc://company:C001/roster")]
        check("正文句号后缀不吸入", all(not u.endswith("。") for u in uris))
        # 10c) 文档面口径（2026-08-31 收口）：示例不是引用——md 围栏/行内 span、
        #      代码文件里的路径串都不进门禁；正文真引用仍必须报（防矫枉过正）
        with open(os.path.join(tmp, "示例文档.md"), "w", encoding="utf-8") as fh:
            fh.write("正文真引用 opc://company:C001/knowledge/不存在.md 见上\n"
                     "```\n代码块里的示例 opc://company:C001/x/块内.md 不算\n"
                     "E9999-假目录名 也是示例\n```\n"
                     "行内 `E8888-反引号示例` 与真引用二 opc://company:C001/tasks_data 落同一行\n")
        with open(os.path.join(tmp, "脚本示例.py"), "w", encoding="utf-8") as fh:
            fh.write('# 示例：OPC_ROOT = "E0001-只是示例"\n'
                     '# ref = "opc://company:C001/x/脚本内.md"\n')
        found3 = scan_refs(tmp)
        check("md 围栏内示例引用不报", not any("块内" in u for u in found3))
        check("md 正文真引用仍报（防漏）",
              any(u == "opc://company:C001/knowledge/不存在.md" for u in found3))
        check("py 脚本内示例引用不报", not any("脚本内" in u for u in found3))
        # manifest + 活目录：散文扫描需要「现存目录名」作合法性判据
        with open(os.path.join(tmp, "opc.toml"), "w", encoding="utf-8") as fh:
            fh.write('[company.C001]\nhome = "C001-甲公司"\n\n[entity_types]\n'
                     'employee = "E"\nteam = "T"\nproject = "P"\n')
        os.makedirs(os.path.join(tmp, "C001-甲公司", "E0001-真实岗位"))
        stale = scan_stale_dir_refs(tmp)
        check("md 围栏/行内示例目录名不报", not any("E9999" in i or "E8888" in i for i in stale))
        # 假目录名真出现于正文（围栏外）才应报——上面夹具正文未写假目录名，补一条
        with open(os.path.join(tmp, "正文假名.md"), "w", encoding="utf-8") as fh:
            fh.write("提到 E0001-不存在岗位 的现状\n")
        stale2 = scan_stale_dir_refs(tmp)
        check("md 正文假目录名仍报（防漏）", any("E0001-不存在岗位" in i for i in stale2))
        # ID 范围写法不是目录名（实测误报：工位卡「批量入职 E0003-E0010」被当 E0003-E0010）
        with open(os.path.join(tmp, "范围写法.md"), "w", encoding="utf-8") as fh:
            fh.write("批量入职 E0003-E0010 共 8 名员工\n")
        stale3 = scan_stale_dir_refs(tmp)
        check("ID 范围写法（E0003-E0010）不报", not any("E0003-E0010" in i for i in stale3))
    # 10b) SKILL.md 相对链接校验：断链被抓、有效链接与外链/锚点不误报
    #      （夹具按真实口径放 company-template 层——scan_skill_links 只扫模板+公司层）
    with tempfile.TemporaryDirectory() as tmp:
        sdir = os.path.join(tmp, "company-template", "skills", "t")
        os.makedirs(sdir)
        sk = os.path.join(sdir, "SKILL.md")
        with open(sk, "w", encoding="utf-8") as fh:
            fh.write("---\nname: t\n---\n"
                     "# 路由\n"
                     "[有效](exists.md) [断链](templates-不存在.md)\n"
                     "[外链](https://example.com/a.md) [锚点](#sec) [锚变体](exists.md#x?q=1)\n")
        with open(os.path.join(sdir, "exists.md"), "w", encoding="utf-8") as fh:
            fh.write("x")
        iss = scan_skill_links(tmp)
        rel = os.path.relpath(sk, tmp)
        check("SKILL.md 断链被抓", len(iss) == 1 and "templates-不存在.md" in iss[0]
              and f"{rel}:5" in iss[0])
        check("SKILL.md 有效链接/外链/锚点不误报", all("exists.md" not in i for i in iss))
        # frontmatter 里的链接不算正文（不复读机式误报防护）
        with open(sk, "w", encoding="utf-8") as fh:
            fh.write("---\nname: t\nlink: [断的](fm-不存在.md)\n---\n[有效](exists.md)\n")
        check("frontmatter 内链接不扫", scan_skill_links(tmp) == [])
        # 围栏内的链接是示例不是路由（文档面口径同构，2026-08-31 自审补）
        with open(sk, "w", encoding="utf-8") as fh:
            fh.write("---\nname: t\n---\n"
                     "用法示例：\n```\n[示例写法](围栏内-不存在.md)\n```\n"
                     "[有效](exists.md)\n")
        check("围栏内链接不扫", all("围栏内-不存在" not in i for i in scan_skill_links(tmp)))
    # 11) 多公司同 ID：旧名改写按上下文归司，绝不跨公司误改（决策 #17 多公司兼容）
    with tempfile.TemporaryDirectory() as tmp:
        def w(rel, text):
            fp = os.path.join(tmp, rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            with open(fp, "w", encoding="utf-8") as fh:
                fh.write(text)
        w("opc.toml", '[company.C001]\nhome = "C001-甲公司"\n\n[company.C002]\nhome = "C002-乙公司"\n\n[entity_types]\nemployee = "E"\nteam = "T"\nproject = "P"\n')
        w("C001-甲公司/E0001-新岗位甲/.keep", "")
        w("C002-乙公司/E0001-乙岗位/.keep", "")
        w("C001-甲公司/notes.md", "本岗位由 E0001-旧岗位 演变而来\n")
        w("双公司.md", "见 companies/C001/E0001-旧岗位 的说明\n参考 companies/C002/E0001-乙岗位 的现状与 companies/C002/E0001-旧岗位 的存档\n另处无上下文提到 E0001-旧岗位 的历史\n")
        def rd(rel):
            try:
                with open(os.path.join(tmp, rel.replace("/", os.sep)), encoding="utf-8") as fh:
                    return fh.read()
            except OSError:
                return None
        done, skipped, issues = rewrite_stale_entity_names(tmp)
        txt = rd("C001-甲公司/notes.md")
        check("多公司：文件所在公司归司", txt is not None and "E0001-新岗位甲" in txt)
        txt2 = rd("双公司.md")
        check("多公司：行内锚 C001 归司", txt2 is not None and "companies/C001/E0001-新岗位甲" in txt2)
        check("多公司：行内锚 C002 不误改别家活名", txt2 is not None and "companies/C002/E0001-乙岗位 的现状" in txt2)
        check("多公司：行内锚 C002 存档名归司", txt2 is not None and "companies/C002/E0001-乙岗位 的存档" in txt2)
        check("多公司：无上下文拒绝猜测并报候选", txt2 is not None and "E0001-旧岗位" in txt2
              and any("多公司同 ID" in i for i in issues))
        check("多公司：拒绝猜测不动原文", txt2 is not None and "另处无上下文提到 E0001-旧岗位 的历史" in txt2)
    # sync_tree / 占位符转换（双份收口方案 C）
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = os.path.join(tmp, "src"), os.path.join(tmp, "dst")
        os.makedirs(os.path.join(src, "sub"))
        wr = lambda p, t: open(p, "w", encoding="utf-8", newline="").write(t)
        rd = lambda p: open(p, encoding="utf-8").read()
        wr(os.path.join(src, "a.md"), "opc:" + "//company:C001/x\n")   # 动态拼接：避免被 --check 全文扫描当真引用（沿用 1548 行先例）
        wr(os.path.join(src, "sub", "b.md"), "C001")
        os.makedirs(dst)
        wr(os.path.join(dst, "stale.md"), "旧文件")
        sync_tree(src, dst, transform=_to_template_text, log=lambda m: None)
        check("sync_tree 复制 + C001→C00x 占位符转换", rd(os.path.join(dst, "a.md")) == "opc://company:C00x/x\n")
        check("sync_tree 子目录递归", os.path.isfile(os.path.join(dst, "sub", "b.md")))
        check("sync_tree 删除 dst 独有文件", not os.path.isfile(os.path.join(dst, "stale.md")))
        sync_tree(src, dst, transform=_to_template_text, dry_run=True, log=lambda m: None)
        check("sync_tree dry_run 不落盘", rd(os.path.join(dst, "a.md")) == "opc://company:C00x/x\n")
    # 12) 会话门禁与改名时机化检测（2026-08-31，用户拍板两原则落地）
    with tempfile.TemporaryDirectory() as tmp:
        wr(os.path.join(tmp, "工具脚本.py"), 'ROOT = "C001-AI旧公司名"   # 示例或依赖，扫描器不判\n')
        wr(os.path.join(tmp, "文档.md"), "正文 C001-AI旧公司名 的引用\n")
        hits = _code_name_hits(tmp, {"C001-AI旧公司名"})
        check("改名时机化：代码命中被点名", any("工具脚本.py" in h[0] for h in hits))
        check("改名时机化：md 不在代码清单（已由散文面改写）",
              not any(h[0].endswith(".md") for h in hits))
        check("改名时机化：空名清单零扫描", _code_name_hits(tmp, set()) == [])
    with tempfile.TemporaryDirectory() as tmp:
        import io as _io
        _stdout = sys.stdout
        sys.stdout = _io.StringIO()
        try:
            rc = session_gate(tmp)
            out = sys.stdout.getvalue()
        finally:
            sys.stdout = _stdout
        check("session_gate：永远 exit 0（知情不阻断）", rc == 0)
        check("session_gate：纯文本状态行（strict schema 安全）",
              out.startswith("[OPC 开工门禁]") and "{" not in out)
        rep = dict(install_session_gates(tmp))
        check("钩子安装：ZCode/Claude 两平台落地",
              "已刷新" in rep.get("ZCode", "") and "已刷新" in rep.get("Claude Code", ""))
        check("钩子安装：未核实平台明示兜底不盲写", "待核实" in rep.get("WorkBuddy/Codex", ""))
        zc = json.load(open(os.path.join(tmp, ".zcode", "config.json"), encoding="utf-8"))
        check("钩子安装：ZCode enabled+process 型+模板变量",
              zc["hooks"]["enabled"] is True
              and zc["hooks"]["events"]["SessionStart"][0]["hooks"][0]["type"] == "process"
              and any("${ZCODE_PROJECT_DIR}" in a
                      for a in zc["hooks"]["events"]["SessionStart"][0]["hooks"][0]["args"]))
        rep2 = dict(install_session_gates(tmp))
        zc2 = json.load(open(os.path.join(tmp, ".zcode", "config.json"), encoding="utf-8"))
        cc2_pre = json.load(open(os.path.join(tmp, ".claude", "settings.json"), encoding="utf-8"))
        check("钩子安装：幂等刷新不重复注入",
              "已刷新" in rep2.get("ZCode", "") and "已刷新" in rep2.get("Claude Code", "")
              and len(zc2["hooks"]["events"]["SessionStart"]) == 1
              and len(cc2_pre["hooks"]["SessionStart"]) == 1)
        cc = json.load(open(os.path.join(tmp, ".claude", "settings.json"), encoding="utf-8"))
        cc["model"] = "keep-me"
        _write_json(os.path.join(tmp, ".claude", "settings.json"), cc)
        install_session_gates(tmp)
        cc2 = json.load(open(os.path.join(tmp, ".claude", "settings.json"), encoding="utf-8"))
        check("钩子安装：不动平台配置其他键", cc2.get("model") == "keep-me")
    # 12b) 聊天派活入口（MCP）登记：根 + 公司目录、幂等不落盘、保留他人服务、坏文件不覆盖
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "C001-甲"))
        with open(os.path.join(tmp, "opc.toml"), "w", encoding="utf-8") as fh:
            fh.write('[company.C001]\nhome = "C001-甲"\nroster = "E0000/roster.md"\n')
        _write_json(os.path.join(tmp, ".mcp.json"), {"mcpServers": {"other": {"command": "x"}}, "keep": 1})
        os.makedirs(os.path.join(tmp, "C001-甲", ".cursor"))
        with open(os.path.join(tmp, "C001-甲", ".cursor", "mcp.json"), "w") as fh:
            fh.write("[1]")                                   # 非对象：用户手写坏文件
        check("MCP 登记：安装前 doctor 能发现缺口（根 2 + 公司 2 + 公司工位钩子 1）", len(mcp_coverage(tmp)) == 5)
        os.makedirs(os.path.join(tmp, "C001-甲", ".opc-runtime"))
        _write_json(os.path.join(tmp, "C001-甲", ".opc-runtime", "managed.json"), {"servers": ["opc", "old-pack"]})
        _write_json(os.path.join(tmp, "C001-甲", ".mcp.json"),
                    {"mcpServers": {"old-pack": {"command": "x"}, "mine": {"command": "y"}}})
        install_mcp_servers(tmp)
        root_cfg = json.load(open(os.path.join(tmp, ".mcp.json"), encoding="utf-8"))
        co_cfg = json.load(open(os.path.join(tmp, "C001-甲", ".mcp.json"), encoding="utf-8"))
        check("MCP 登记：保留已有服务与其他键",
              root_cfg["mcpServers"]["other"] == {"command": "x"} and root_cfg["keep"] == 1)
        check("MCP 登记：根不绑公司、公司目录绑本公司",
              "env" not in root_cfg["mcpServers"]["opc"] and co_cfg["mcpServers"]["opc"]["env"] == {"OPC_COMPANY": "C001"}
              and root_cfg["mcpServers"]["opc"]["args"] == [os.path.join(tmp, "opc_mcp.py")])
        check("MCP 登记：上次由 OPC 写入、这次不需要的服务被回收，用户自己加的保留",
              "old-pack" not in co_cfg["mcpServers"] and co_cfg["mcpServers"]["mine"] == {"command": "y"})
        ws_cfg = json.load(open(os.path.join(tmp, "C001-甲", ".claude", "settings.json"), encoding="utf-8"))
        check("工位配置：子目录会话也有开工钩子（原生加载的祖先层不重复注入）",
              "--native-files CLAUDE.md" in json.dumps(ws_cfg["hooks"]) and "opc" in ws_cfg["enabledMcpjsonServers"])
        check("MCP 登记：坏文件不覆盖（仅报缺）",
              open(os.path.join(tmp, "C001-甲", ".cursor", "mcp.json")).read() == "[1]"
              and mcp_coverage(tmp) == [os.path.join("C001-甲", ".cursor", "mcp.json")])
        cc = json.load(open(os.path.join(tmp, ".claude", "settings.json"), encoding="utf-8"))
        check("MCP 登记：Claude 项目设置预先放行 opc", cc.get("enabledMcpjsonServers") == ["opc"])
        mt = os.path.getmtime(os.path.join(tmp, ".mcp.json"))
        rep = dict(install_mcp_servers(tmp))
        check("MCP 登记：幂等（内容不变不落盘、不重复放行）",
              "已是最新" in rep["Claude Code/Cursor"] and os.path.getmtime(os.path.join(tmp, ".mcp.json")) == mt
              and json.load(open(os.path.join(tmp, ".claude", "settings.json"), encoding="utf-8"))
              ["enabledMcpjsonServers"] == ["opc"])
    # 13) 四级规范链（2026-08-31 用户拍板）：roster 派生 / 防重复 / 组织变动自愈
    with tempfile.TemporaryDirectory() as tmp:
        def w(rel, text):
            fp = os.path.join(tmp, rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            with open(fp, "w", encoding="utf-8") as fh:
                fh.write(text)
        w("opc.toml", '[company.C001]\nhome = "C001-甲公司"\nroster = "E0000-AI员工-总管/roster.md"\n\n[entity_types]\nemployee = "E"\nteam = "T"\nproject = "P"\n')
        w("AGENTS.md", "# 组织根规范\n\n宪法内容\n")
        w("C001-甲公司/AGENTS.md", "# C001-甲公司\n\n公司规范\n")
        w("C001-甲公司/T001-开发团队/team.md", "# T001\n\n> 成员以 roster 为准\n")
        w("C001-甲公司/E0000-AI员工-总管/AGENTS.md", "# E0000 | 总管\n\n人设\n")
        w("C001-甲公司/E0001-甲员工/AGENTS.md", "# E0001 | 甲员工\n\n人设\n")
        w("C001-甲公司/E0002-乙员工/AGENTS.md", "# E0002 | 乙员工\n\n人设\n")
        w("C001-甲公司/E0000-AI员工-总管/roster.md",
          "| 员工 ID | 路径 | 岗位 | 状态 | 团队 |\n|---|---|---|---|---|\n"
          "| E0000 | E0000-AI员工-总管/ | 总管 | 在职 | - |\n"
          "| E0001 | E0001-甲员工/ | 甲 | 在职 | T001 |\n"
          "| E0002 | E0002-乙员工/ | 乙 | 在职 | - |\n")
        acts, iss = sync_agent_chains(tmp)
        check("规范链：无团队员工公司直挂", any("E0002" in a and a.endswith("opc://company:C001/agents") for a in acts))
        check("规范链：团队员工挂团队层", any("E0001" in a and "/team/T001/agents" in a for a in acts))
        check("规范链：团队缺骨架自动补建", any("T001" in a and "骨架" in a for a in acts))
        check("规范链：公司层指向根", any(a.startswith("C001: 公司规范链") for a in acts))
        check("规范链：同步后审计零问题", audit_agent_chains(tmp) == [])
        # 真实加载语义：员工当前层由平台加载，gate 只注入根→公司→团队，且每层一次
        old_root = _find_root
        try:
            globals()["_find_root"] = lambda: tmp
            chain = _agent_chain_docs(os.path.join(tmp, "C001-甲公司", "E0001-甲员工"), tmp)
            direct = _agent_chain_docs(os.path.join(tmp, "C001-甲公司", "E0002-乙员工"), tmp)
        finally:
            globals()["_find_root"] = old_root
        check("规范链：团队员工自动注入根/公司/团队三层且无重复",
              [u for u, _, _ in chain] == ["opc://org/agents", "opc://company:C001/agents",
                                            "opc://company:C001/team/T001/agents"])
        check("规范链：直属员工只注入根/公司两层（不跨级重复）",
              [u for u, _, _ in direct] == ["opc://org/agents", "opc://company:C001/agents"])
        # 组织变动：E0001 调出团队 → 审计报漂移 → 再同步自愈
        w("C001-甲公司/E0000-AI员工-总管/roster.md",
          "| 员工 ID | 路径 | 岗位 | 状态 | 团队 |\n|---|---|---|---|---|\n"
          "| E0001 | E0001-甲员工/ | 甲 | 在职 | - |\n")
        drift = audit_agent_chains(tmp)
        check("规范链：调出团队后审计报漂移", any("E0001" in i and "漂移" in i for i in drift))
        sync_agent_chains(tmp)
        check("规范链：再同步自愈归零", audit_agent_chains(tmp) == [])
        # 防重复：手工塞第二条声明 → 审计必报
        with open(os.path.join(tmp, "C001-甲公司", "E0002-乙员工", "AGENTS.md"), "a", encoding="utf-8") as fh:
            fh.write("- 上级规范：opc://company:C001/agents\n")
        dup = audit_agent_chains(tmp)
        check("规范链：重复声明必报（防重复铁律）", any("E0002" in i and "重复" in i for i in dup))
    print("自测" + ("全部通过 ✓" if ok else "存在失败 ✗"))
    return 0 if ok else 1


if __name__ == "__main__":
    configure_output()
    import argparse
    ap = argparse.ArgumentParser(description="OPC 命名空间解析 / 链接器自检")
    ap.add_argument("--check", action="store_true", help="校验命名空间路径自洽（含全文扫描）")
    ap.add_argument("--ensure-links", action="store_true",
                    help="同步稳定锚、各层技能披露与四级 AGENTS 规范链（幂等；clone/改名/组织变动后可兜底）")
    ap.add_argument("--sync-links", action="store_true",
                    help="--ensure-links 的别名（兼容 scripts/link-company 与既有文档）")
    ap.add_argument("--company", default=None, help="公司 id（--check 默认遍历全部公司）")
    ap.add_argument("--resolve", help="解析单个 opc:// URI 并打印绝对路径")
    ap.add_argument("--doctor", action="store_true",
                    help="系统初始化自检（init gate，带自愈）：自动补齐锚/披露链接/钩子/缺失看板数据后检查五项，全绿才开工")
    ap.add_argument("--bootstrap", action="store_true",
                    help="一键自举（新 clone/新电脑跑一次）：链接+钩子+看板数据+技能索引+OPC 服务自启并拉起，最后 doctor 终检")
    ap.add_argument("--no-heartbeat", action="store_true",
                    help="--bootstrap 跳过 OPC 服务自启注册（参数名保留兼容旧调用，语义=不挂服务自启）")
    ap.add_argument("--heartbeat-every", default="30",
                    help="（兼容占位，已无心跳语义）巡检/通知节奏由 opc.toml [service] 配置")
    ap.add_argument("--diff-template", action="store_true",
                    help="实例公司 ↔ company-template 双向 diff（忽略换行符与公司 ID 占位符；机器发现、人工决策）")
    ap.add_argument("--sync-skills", action="store_true",
                    help="纪律类技能 实例→company-template 单向同步（方案 C：实例为真相源；文本 C001→C00x 占位符化；配 --dry-run 预览）")
    ap.add_argument("--rename-entity", nargs=2, metavar=("E0001", "新说明"),
                    help="实体改名一条龙：git mv 物理目录 → 重建链接 → 同步 roster → 重跑看板 → 全文旧名改写 → 门禁验证（决策 #17）")
    ap.add_argument("--heal-entity-refs", action="store_true",
                    help="改名后自愈（手动改目录名后跑）：重建链接 + 全文旧名按 ID 映射改写（历史留痕区只报不改）+ roster 同步 + 看板重生成")
    ap.add_argument("--dry-run", action="store_true",
                    help="配合 --rename-entity/--heal-entity-refs：只演示将做什么，不落盘")
    ap.add_argument("--session-gate", action="store_true",
                    help="会话启动门禁（SessionStart 调用）：doctor 自愈 + 按当前 workspace 自动注入根到直属上级规范，纯文本状态行，永远 exit 0")
    ap.add_argument("--workspace", default=None, help="--session-gate 当前工作区（平台钩子传入）")
    ap.add_argument("--native-files", nargs="*", default=None,
                    help="--session-gate 平台原生加载的祖先指令文件名（如 CLAUDE.md）：含它的祖先层不再重复注入")
    ap.add_argument("--install-hooks", action="store_true",
                    help="把会话门禁装进各平台 SessionStart 钩子（幂等；支持矩阵见 AGENT_ECOSYSTEM.md）")
    ap.add_argument("--selftest", action="store_true", help="内置自测（临时目录，不碰真实数据）")
    a = ap.parse_args()

    if a.resolve:
        print(resolve(a.resolve))
    elif a.diff_template:
        r = diff_template()
        print(f"[diff-template] 实例 {r['cid']} ↔ company-template（忽略换行符与 <CID> 占位符）")
        print(f"  一致：{r['same']} 份")
        if r["diff"]:
            print(f"  实质差异 {len(r['diff'])} 份（+ = 模板多此行 / - = 实例多此行）：")
            for rel, plus, minus in r["diff"]:
                print(f"    - {rel}（实例多 {minus} 行 / 模板多 {plus} 行）")
        if r["only_company"]:
            print(f"  仅实例有：{len(r['only_company'])} 份")
            for rel in r["only_company"]:
                print(f"    - {rel}")
        if r["only_template"]:
            print(f"  仅模板有：{len(r['only_template'])} 份")
            for rel in r["only_template"]:
                print(f"    - {rel}")
        if r.get("unregistered"):
            print("  [未登记] 以下差异不在 template-diff-allowlist.md 登记清单内——"
                  "确认属实例专属后登记，或回改模板（四处同步铁律）：")
            for rel in r["unregistered"]:
                print(f"    - {rel}")
        if not (r["diff"] or r["only_company"] or r["only_template"]):
            print("  [ok] 双向零实质差异")
    elif a.sync_skills:
        sync_skills(dry_run=a.dry_run)
    elif a.rename_entity:
        try:
            acts, skipped, issues = rename_entity(None, a.rename_entity[0], a.rename_entity[1], dry_run=a.dry_run, cid=a.company)
        except Exception as e:
            print(f"[ERR] {e}")
            sys.exit(1)
        print("[改名一条龙]")
        for m in acts:
            print("  -", m)
        for m in skipped:
            print("  [未改·原因见括注]", m)
        for i in issues:
            print("  [!]", i)
        print("[ok] 改名完成" + ("（含全文旧名改写与看板重生成）" if not issues else f"（遗留 {len(issues)} 项见上）"))
    elif a.heal_entity_refs:
        acts, skipped, issues = heal_entity_refs(dry_run=a.dry_run, cid=a.company)
        print("[改名后自愈]" + ("（dry-run）" if a.dry_run else ""))
        for m in acts:
            print("  -", m)
        for m in skipped:
            print("  [未改·原因见括注]", m)
        if issues:
            print(f"[!] 门禁遗留 {len(issues)} 项：")
            for i in issues:
                print("  -", i)
            sys.exit(1)
        print("[ok] 自愈完成：链接/散文旧名/roster/看板全部同步")
    elif a.session_gate:
        import opc_session
        sys.exit(session_gate(workspace=a.workspace, native_files=tuple(a.native_files or ()),
                              session_id=str(opc_session.hook_input().get("session_id") or "")))
    elif a.install_hooks:
        for plat, st in install_session_gates():
            print(f"[hooks] {plat}: {st}")
        for plat, st in install_mcp_servers():
            print(f"[mcp] {plat}: {st}")
        sys.exit(0)
    elif a.selftest:
        sys.exit(selftest())
    elif a.bootstrap:
        errs, ws = bootstrap(heartbeat=not a.no_heartbeat, heartbeat_every=int(a.heartbeat_every))
        for w in ws:
            print("[i]", w)
        for e in errs:
            print("[✗]", e)
        sys.exit(1 if errs else 0)
    elif a.sync_links or getattr(a, "ensure_links", False):
        ok, err = ensure_links()
        for line in ok:
            print("[ok]", line)
        for line in err:
            print("[ERR]", line)
        if err:
            sys.exit(1)
        print("[done] OS 级链接同步完成（稳定锚 + 技能披露）")
    elif a.doctor:
        errs, ws = doctor()
        for w in ws:
            print("[i]", w)
        for e in errs:
            print("[✗]", e)
        if errs:
            print(f"[FAIL] 初始化自检未通过（{len(errs)} 项）：先按 README「系统初始化」章节补齐再开工")
            sys.exit(1)
        print("[ok] 初始化自检通过：可正常开工")
    elif a.check:
        iss = check_links(a.company)
        if iss:
            print("链接器报错：")
            for i in iss:
                print("  -", i)
            sys.exit(1)
        print("[ok] 命名空间自洽：opc:// 引用 + 结构审计 + 裸路径散文扫描均无失效")
