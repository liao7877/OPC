#!/usr/bin/env python3
"""opc init / opc members —— 新建公司向导与成员角色（P4 仓内准备）。

    python opc.py init --name 名称 [--biz 一句话业务域] [--id C002] [--dry-run]
        把 company-template 实例化成新公司（create-company 技能的手工流程一条命令做完）：
        复制母版 → 填编号与名称 → opc.toml 登记 → 稳定锚与披露链接 → 生成 AGENTS → 索引 → 看板 → 钩子 → 引用校验
        终端里不带 --name 会逐项问；在聊天里由总管带参数调用。

    python opc.py members                                     列出成员与隐私词
    python opc.py members add <代号> --call 称呼 [--name 姓名] [--role approver] [--companies C001,C002] [--notify system]
    python opc.py members set <代号> [--role ...] [--call ...] [--companies ...] [--notify ...]
    python opc.py members remove <代号>
    python opc.py members terms add|remove <词>              员工包隐私扫描一律拦截的专有名词

成员表 members.toml 在 OPC 根，含真实称呼与公司名，是私有文件（登记在 .opc-private-paths.txt，发布时剥离）。
角色：owner 拥有者（全部权限、默认验收人）/ approver 验收审批人（P28 验收）/ member 成员（只收通知）。
"""
from __future__ import annotations

import opc_runtime

opc_runtime.ensure_supported()

import contextlib  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tomllib  # noqa: E402
from pathlib import Path  # noqa: E402

import opc_model  # noqa: E402
import opc_resolver  # noqa: E402

MEMBERS = "members.toml"
ROLES = ("owner", "approver", "member")
TEMPLATE = "company-template"
TEXT_EXT = {".md", ".toml", ".json", ".html", ".js", ".txt", ".sh", ".bat", ".ps1", ".css", ".csv", ".yml", ".yaml"}
_BAD_NAME = re.compile(r"[\\/:*?\"<>|\s]")
_HEADER = ("# OPC 成员与角色（私有：含真实姓名称呼与公司名，已登记 .opc-private-paths.txt，发布时剥离）\n"
           "# 改这里用 `python opc.py members`（或直接编辑）。角色：owner 拥有者 / approver 验收审批人 / member 成员。\n"
           "# notify：巡检告警、待审批发给谁（system = 本机系统通知；接了飞书/钉钉等集成后可填对应渠道）。\n")


# ---------------------------------------------------------------- 成员
def load_members(root: str) -> dict:
    p = Path(root) / MEMBERS
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"{MEMBERS} 格式错误：{e}") from e
    data.setdefault("members", {})
    data.setdefault("privacy", {}).setdefault("terms", [])
    return data


def save_members(root: str, data: dict) -> None:
    out = [_HEADER]
    for key, m in data.get("members", {}).items():
        out.append(f"[members.{key}]")
        for k in ("name", "call", "role", "companies", "notify"):
            if m.get(k) not in (None, "", []):
                out.append(f"{k} = {json.dumps(m[k], ensure_ascii=False)}")
        out.append("")
    out += ["[privacy]", "# 员工包打包时一律拦截的专有名词（公司名、客户名、项目代号……），拿不准就加",
            f"terms = {json.dumps(sorted(set(data.get('privacy', {}).get('terms') or [])), ensure_ascii=False)}", ""]
    opc_model.atomic_write(Path(root) / MEMBERS, "\n".join(out))


def _covers(m: dict, cid: str | None) -> bool:
    cs = m.get("companies") or ["*"]
    return cid is None or "*" in cs or cid in cs


def with_role(root: str, roles: tuple[str, ...], cid: str | None = None) -> list[dict]:
    return [{"key": k, **m} for k, m in load_members(root)["members"].items()
            if m.get("role", "member") in roles and _covers(m, cid)]


def approvers(root: str, cid: str | None = None) -> list[dict]:
    """P28 验收人：该公司的 approver，没有就回落到 owner。"""
    return with_role(root, ("approver",), cid) or with_role(root, ("owner",), cid)


def notify_targets(root: str, cid: str | None = None) -> dict[str, list[str]]:
    """通知渠道 -> 称呼列表（巡检告警、待审批提醒按此投递）。"""
    out: dict[str, list[str]] = {}
    for m in with_role(root, ROLES, cid):
        for ch in m.get("notify") or ["system"]:
            out.setdefault(ch, []).append(m.get("call") or m.get("name") or m["key"])
    return out


def _split(s: str) -> list[str]:
    return [x for x in re.split(r"[,，、\s]+", s or "") if x]


def members_cli(root: str, argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="opc members", description="成员与角色")
    ap.add_argument("action", nargs="?", default="list", choices=["list", "add", "set", "remove", "terms"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--name", default=None)
    ap.add_argument("--call", default=None)
    ap.add_argument("--role", default=None, choices=ROLES)
    ap.add_argument("--companies", default=None)
    ap.add_argument("--notify", default=None)
    a = ap.parse_args(argv)
    data = load_members(root)
    ms = data["members"]
    if a.action == "list":
        if not ms:
            print("[members] 还没有成员：python opc.py members add owner --call 称呼 --role owner")
        for k, m in ms.items():
            print(f"  {k:<10}{m.get('call') or m.get('name') or '-':<8} {m.get('role', 'member'):<9}"
                  f"公司 {','.join(m.get('companies') or ['*'])}  通知 {','.join(m.get('notify') or ['system'])}")
        print(f"  隐私词 {len(data['privacy']['terms'])} 个（员工包打包时拦截；内容不在这里显示）")
        return 0
    if a.action == "terms":
        if len(a.args) != 2 or a.args[0] not in ("add", "remove"):
            print("[members] 用法：members terms add|remove <词>")
            return 2
        terms = set(data["privacy"]["terms"])
        (terms.add if a.args[0] == "add" else terms.discard)(a.args[1])
        data["privacy"]["terms"] = sorted(terms)
        save_members(root, data)
        print(f"[members] 隐私词{'已加' if a.args[0] == 'add' else '已删'}，共 {len(terms)} 个")
        return 0
    if not a.args:
        print("[members] 要写成员代号（如 owner、alice）")
        return 2
    key = a.args[0]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        print("[members] 代号只用字母数字下划线横线（称呼写 --call）")
        return 2
    if a.action == "remove":
        if key not in ms:
            print(f"[members] 没有成员 {key}")
            return 1
        if ms[key].get("role") == "owner" and len(with_role(root, ("owner",))) == 1:
            print("[members] 这是唯一的 owner，不能删（先指定另一位 owner）")
            return 1
        del ms[key]
    else:
        if a.action == "add" and key in ms:
            print(f"[members] {key} 已存在，改用 set")
            return 1
        if a.action == "set" and key not in ms:
            print(f"[members] 没有成员 {key}，先 add")
            return 1
        m = ms.setdefault(key, {"role": "member", "companies": ["*"], "notify": ["system"]})
        for k in ("name", "call", "role"):
            if getattr(a, k) is not None:
                m[k] = getattr(a, k)
        if a.companies is not None:
            m["companies"] = _split(a.companies) or ["*"]
        if a.notify is not None:
            m["notify"] = _split(a.notify) or ["system"]
    save_members(root, data)
    print(f"[members] 已{({'add': '添加', 'set': '更新', 'remove': '删除'})[a.action]} {key}")
    return 0


# ---------------------------------------------------------------- 新建公司
def next_cid(root: str) -> str:
    nums = [int(c[1:]) for c in opc_resolver.all_company_ids(root) if c[1:].isdigit()]
    nums += [int(m.group(1)) for d in os.listdir(root) if (m := re.match(r"^C(\d{3})(?:-|$)", d))]
    return f"C{(max(nums) + 1 if nums else 1):03d}"


def _fill(path: Path, cid: str) -> bool:
    try:
        t = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return False
    n = t.replace("<本司ID>", cid).replace("C00x", cid)
    if n != t:
        path.write_text(n, encoding="utf-8")
        return True
    return False


def _register(root: str, cid: str) -> None:
    p = Path(root) / "opc.toml"
    t = p.read_text(encoding="utf-8")
    block = f'[company.{cid}]\nhome = "companies/{cid}"\n\n'
    mark = re.search(r"(?m)^# ---- OPC 服务", t)
    t = t[:mark.start()] + block + t[mark.start():] if mark else t.rstrip("\n") + "\n\n" + block
    opc_model.atomic_write(p, t)


def _post(root: str, cid: str) -> list[str]:
    """登记后的机械收尾；每步独立容错，结果逐条回报。"""
    import opc_build
    py = sys.executable or "python"
    done = []

    def sub(*args):
        r = subprocess.run([py, *args], cwd=root, capture_output=True, text=True, encoding="utf-8", check=False)
        if r.returncode:
            raise RuntimeError(((r.stderr or r.stdout).strip().splitlines() or ["失败"])[-1])

    steps = [("稳定锚与披露链接", lambda: opc_resolver.ensure_links(root)),
             ("生成 AGENTS.md（总管与员工模板）", lambda: opc_build.build_all(root, cid)),
             ("规范链", lambda: (opc_resolver.ensure_links(root), opc_build.build_all(root, cid))),  # 链节要等 AGENTS 生成后写，再定稿一次
             ("技能与知识索引", lambda: opc_model.sync_index(root, cid)),
             ("工单看板数据", lambda: sub("opc_tickets.py", "--company", cid)),
             ("驾驶舱数据", lambda: sub("opc_dashboards.py", "--company", cid)),
             ("会话钩子与派活配置", lambda: (opc_resolver.install_session_gates(root), opc_resolver.install_mcp_servers(root))),
             ("引用校验", lambda: sub("opc_resolver.py", "--check"))]
    for name, fn in steps:
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                fn()
            done.append(f"{name} ✓")
        except Exception as e:
            done.append(f"{name} ✗ {e}")
    return done


def create_company(root: str, name: str, biz: str = "", cid: str = "", dry: bool = False) -> dict:
    name = name.strip()
    if not name or _BAD_NAME.search(name):
        raise ValueError("公司名不能为空，也不能含空格或 \\ / : * ? \" < > |")
    cid = (cid or next_cid(root)).upper()
    if not re.fullmatch(r"C\d{3}", cid):
        raise ValueError(f"公司编号要像 C002：{cid}")
    if cid in opc_resolver.all_company_ids(root) or any(d.startswith(cid + "-") for d in os.listdir(root)):
        raise ValueError(f"{cid} 已被占用")
    tpl = Path(root) / TEMPLATE
    if not tpl.is_dir():
        raise ValueError(f"缺少母版 {TEMPLATE}/")
    dest = Path(root) / f"{cid}-{name}"
    plan = {"cid": cid, "name": name, "dir": str(dest), "dry": dry}
    if dry:
        return plan

    def _ignore(d, names):
        skip = {".DS_Store"} | ({"CHANGELOG.md"} if Path(d) == tpl else set())
        if "persona.md" in names:
            skip.add("AGENTS.md")             # 生成物：填完编号由 opc build 重新生成（复制过去指纹会对不上）
        return [n for n in names if n in skip or os.path.islink(os.path.join(d, n))]   # 母版的披露链接指向母版自己，由 ensure_links 重建

    shutil.copytree(tpl, dest, ignore=_ignore)
    try:
        filled = sum(_fill(p, cid) for p in dest.rglob("*") if p.is_file() and p.suffix.lower() in TEXT_EXT)
        cm = dest / "company.md"
        if cm.is_file():
            t = re.sub(r"(?m)^- 公司名：.*$", f"- 公司名：{name}", cm.read_text(encoding="utf-8"), count=1)
            if biz:
                t = re.sub(r"(?m)^(- 公司名：.*)$", rf"\1\n- 业务域：{biz}", t, count=1)
            t = re.sub(r"(?m)^(- 公司 ID：\S+).*$", r"\1", t, count=1)
            cm.write_text(t, encoding="utf-8")
        _register(root, cid)
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)          # 复制或登记失败：不留半个公司
        raise
    plan["filled"] = filled
    plan["post"] = _post(root, cid)
    return plan


def init_cli(root: str, argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="opc init", description="新建公司向导")
    ap.add_argument("--name", default="")
    ap.add_argument("--biz", default="")
    ap.add_argument("--id", default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if not a.name:
        if not sys.stdin or not sys.stdin.isatty():
            print("[init] 要写公司名：python opc.py init --name 名称 [--biz 业务域]")
            return 2
        a.name = input(f"公司名（目录将是 {next_cid(root)}-<公司名>）：").strip()
        a.biz = a.biz or input("一句话业务域（可空）：").strip()
    try:
        r = create_company(root, a.name, a.biz, a.id, a.dry_run)
    except ValueError as e:
        print(f"[init] {e}")
        return 1
    if a.dry_run:
        print(f"[init] 预演：将新建 {r['cid']} {r['name']} → {r['dir']}（从 {TEMPLATE}/ 复制，opc.toml 登记 companies/{r['cid']}）")
        return 0
    print(f"[init] 已新建 {r['cid']} {r['name']} → {r['dir']}（填了 {r['filled']} 个文件的编号占位）")
    for x in r["post"]:
        print(f"  - {x}")
    bad = [x for x in r["post"] if "✗" in x]
    print("[init] 下一步：在新公司的总管目录开会话，总管会按开工简报报到。" if not bad
          else "[init] 有步骤没成功，跑 `python opc.py doctor` 自愈后再看。")
    return 1 if bad else 0


# ---------------------------------------------------------------- 自测
def selftest() -> int:
    import tempfile
    ok = True

    def check(name, cond):
        nonlocal ok
        print(f"  [{'✓' if cond else '✗'}] {name}")
        ok = ok and bool(cond)

    print("[init] 自测")
    tmp = Path(tempfile.mkdtemp(prefix="opc_init_"))
    try:
        root = str(tmp)
        save_members(root, {"members": {"owner": {"call": "老板", "role": "owner", "companies": ["*"], "notify": ["system"]},
                                        "qa": {"call": "小审", "role": "approver", "companies": ["C002"], "notify": ["feishu"]}},
                            "privacy": {"terms": ["某某科技"]}})
        data = load_members(root)
        check("成员表：写入后可读回（角色/公司/通知/隐私词）", data["members"]["qa"]["role"] == "approver"
              and data["privacy"]["terms"] == ["某某科技"])
        check("验收人：本公司有 approver 用 approver，没有回落 owner",
              [m["key"] for m in approvers(root, "C002")] == ["qa"] and [m["key"] for m in approvers(root, "C001")] == ["owner"])
        check("通知对象：按渠道分组、按公司过滤", notify_targets(root, "C002") == {"system": ["老板"], "feishu": ["小审"]}
              and notify_targets(root, "C001") == {"system": ["老板"]})
        with contextlib.redirect_stdout(io.StringIO()):
            rc1 = members_cli(root, ["remove", "owner"])
            rc2 = members_cli(root, ["add", "bob", "--call", "小明", "--companies", "C001、C002"])
        check("成员命令：不能删唯一 owner；add 拆分公司列表", rc1 == 1 and rc2 == 0
              and load_members(root)["members"]["bob"]["companies"] == ["C001", "C002"])
        (tmp / "opc.toml").write_text('[company.C001]\nhome = "companies/C001"\n\n# ---- OPC 服务\n[service]\n', encoding="utf-8")
        _register(root, "C002")
        t = (tmp / "opc.toml").read_text(encoding="utf-8")
        check("登记：新公司段插在服务配置前", t.index("[company.C002]") < t.index("# ---- OPC 服务")
              and tomllib.loads(t)["company"]["C002"]["home"] == "companies/C002")
        f = tmp / "a.md"
        f.write_text("opc://company:C00x/x <本司ID> C001", encoding="utf-8")
        check("填占位：C00x 与 <本司ID> 换成新编号，别的编号不动",
              _fill(f, "C003") and f.read_text(encoding="utf-8") == "opc://company:C003/x C003 C001")
        try:
            create_company(root, "坏/名字")
            check("公司名校验", False)
        except ValueError:
            check("公司名校验：拒绝路径字符", True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("自测全部通过 ✓" if ok else "自测有失败 ✗")
    return 0 if ok else 1


def main(argv=None) -> int:
    opc_runtime.configure_output()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--selftest"]:
        return selftest()
    root = opc_resolver._find_root()
    if not root:
        print("[init] 找不到 opc.toml（在 OPC 根或其子目录里运行）")
        return 1
    if argv[:1] == ["members"]:
        try:
            return members_cli(root, argv[1:])
        except ValueError as e:
            print(f"[members] {e}")
            return 1
    return init_cli(root, argv)


if __name__ == "__main__":
    sys.exit(main())
