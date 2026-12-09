#!/usr/bin/env python3
"""opc —— OPC 统一命令入口（给 agent 与维护者用；用户在聊天里说话，不碰命令行）。

    python opc.py <命令> [参数...]        （macOS/Linux 用 python3）

各子命令转发给原有脚本（参数原样透传），所以旧命令照常可用；这里只统一入口、补默认公司：
没写 --company 时，按当前目录所在公司推断，推不出取 opc.toml 第一家。
`python opc.py help` 看全部命令。
"""
from __future__ import annotations

import opc_runtime

opc_runtime.ensure_supported()

import os  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))

# 命令 -> (脚本, 前置参数, 是否需要公司, 说明)。「需要公司」：没写 --company/--dir 时自动补。
COMMANDS = {
    "doctor":        ("opc_resolver.py", ["--doctor"], False, "开工自检 + 自愈"),
    "check":         ("opc_resolver.py", ["--check"], False, "命名空间与引用校验（pre-commit 同款）"),
    "bootstrap":     ("opc_resolver.py", ["--bootstrap"], False, "一键自举：锚、钩子、工位配置、服务自启"),
    "hooks":         ("opc_resolver.py", ["--install-hooks"], False, "刷新各平台钩子与每个工位的本机配置"),
    "resolve":       ("opc_resolver.py", ["--resolve"], False, "opc:// 地址 → 绝对路径"),
    "rename":        ("opc_resolver.py", ["--rename-entity"], False, "实体改名（链接/花名册/全文引用一起改）"),
    "diff-template": ("opc_resolver.py", ["--diff-template"], False, "实例与 company-template 的差异"),
    "start":         ("opc_session.py", ["start"], False, "开工仪式（钩子会自动调；无钩子平台手动跑）"),
    "finish":        ("opc_session.py", ["finish"], False, "收工翻卡"),
    "ask":           ("opc_ask.py", [], True, "派活（聊天里用 opc_assign 工具，这里是排障入口）"),
    "ticket":        ("opc_tickets.py", [], True, "工单：--new TSKxxx 标题 [--owner E0001] …"),
    "patrol":        ("opc_patrol.py", [], True, "手动巡检一次（--dry-run 只看不写）"),
    "service":       ("opc_service.py", [], False, "OPC 服务（看板实时化、巡检、通知）"),
    "index":         ("opc_model.py", ["--sync-index"], False, "重建技能与知识索引"),
    "append":        ("opc_model.py", ["--append"], False, "锁内追加（worklog 门禁）：append <目标> <内容文件|->"),
    "kb-audit":      ("opc_model.py", ["--kb-audit"], False, "知识库腐烂体检"),
    "promote":       ("opc_model.py", ["--promote"], False, "知识条目上浮"),
    "skill-conflicts": ("opc_model.py", ["--skill-conflicts"], False, "技能冲突与触发词重叠明细"),
    "build":         ("opc_build.py", ["build"], False, "由 persona.md + 已启用插件生成各员工 AGENTS.md"),
    "plugin":        ("opc_build.py", ["plugin"], False, "插件：list / enable <名> / disable <名> [--at 层]"),
    "employee":      ("opc_employee.py", [], False, "员工：pack / install / upgrade / distill"),
    "init":          ("opc_init.py", [], False, "新建公司向导"),
    "members":       ("opc_init.py", ["members"], False, "成员与角色（审批人、通知对象）"),
}
BOARDS = ("opc_tickets.py", "opc_dashboards.py")
SELFTEST = ("opc_resolver.py", "opc_model.py", "opc_schema.py", "opc_tickets.py", "opc_dashboards.py",
            "opc_patrol.py", "opc_service.py", "opc_sync.py", "opc_ask.py", "opc_mcp.py", "opc_session.py",
            "opc_build.py", "opc_employee.py", "opc_init.py", "integrations/feishu.py")


def infer_company(cwd: str | None = None) -> str:
    """当前目录所在公司（在公司目录或其子目录里）；推不出取第一家。"""
    import opc_resolver
    here = os.path.realpath(cwd or os.getcwd()) + os.sep
    ids = opc_resolver.all_company_ids(ROOT)
    for cid in ids:
        try:
            home = os.path.realpath(opc_resolver.load_company(cid, ROOT).home_abs) + os.sep
        except Exception:
            continue
        if here.startswith(home):
            return cid
    return ids[0] if ids else ""


def _run(script: str, args: list[str]) -> int:
    path = os.path.join(ROOT, script)
    if not os.path.isfile(path):
        print(f"[opc] 缺少 {script}（这台机器的 OPC 版本还没有这条命令）")
        return 1
    return subprocess.call([sys.executable, path, *args])


def usage() -> int:
    print(__doc__.strip().splitlines()[0])
    print("\n命令：")
    for name, (_, _, _, desc) in COMMANDS.items():
        print(f"  {name:<16}{desc}")
    print(f"  {'boards':<16}刷新看板数据（工单 + 驾驶舱）")
    print(f"  {'selftest':<16}跑全部模块自测")
    return 0


def main(argv=None) -> int:
    opc_runtime.configure_output()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("help", "-h", "--help"):
        return usage()
    cmd, rest = argv[0], argv[1:]
    if cmd == "selftest":
        bad = [m for i, m in enumerate(SELFTEST, 1)
               if os.path.isfile(os.path.join(ROOT, m))
               and (print(f"[{i}/{len(SELFTEST)}] {m}", flush=True) or _run(m, ["--selftest"]) != 0)]
        print("[opc] 全部自测通过 ✓" if not bad else f"[opc] 自测失败：{'、'.join(bad)}")
        return 1 if bad else 0
    if cmd == "boards":
        cid = rest[rest.index("--company") + 1] if "--company" in rest else infer_company()
        import opc_resolver
        home = opc_resolver.load_company(cid, ROOT).home_abs
        return max(_run(m, ["--dir", home]) for m in BOARDS)
    if cmd not in COMMANDS:
        print(f"[opc] 没有命令「{cmd}」。`python opc.py help` 看全部命令")
        return 2
    script, pre, needs_company, _ = COMMANDS[cmd]
    args = pre + rest
    if needs_company and "--company" not in args and "--dir" not in args and "--selftest" not in args:
        cid = infer_company()
        if cid:
            args += ["--company", cid]
    return _run(script, args)


if __name__ == "__main__":
    sys.exit(main())
