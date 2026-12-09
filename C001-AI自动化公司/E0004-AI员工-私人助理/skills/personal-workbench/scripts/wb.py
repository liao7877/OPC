#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""个人工作台（资料库智能页面）数据操作封装。

设计原则
--------
页面自身在写库前会走 prepareItemProps() 做规整：日期转 ISO、备注尾部
workbench 标记合并、状态流转自动补时间、里程碑两端归一、日期先后校验。
直接调资料库 API 会绕过这一层，写脏了页面就读不出来。本脚本把这些规则
在 Python 侧等价复刻，让每次写入都等价于「在页面上手动点一遍」。

用法见 SKILL.md；每个子命令 --help 有说明。
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

# ---------------------------------------------------------------- 常量

# 连接信息一律来自 config.json（与本脚本同级目录的上一级），代码里不留任何硬编码 ID，
# 这样同一份 skill 可以被不同的人装到自己的空间里用。
CONFIG_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           'config.json')

PAGE_NODE_ID = ''   # 页面节点
MAIN_DB = ''        # 工作台条目
NOTE_DB = ''        # 关键信息
LOG_DB = ''         # 每日流水
DOC_DB = ''         # 知识库文章

REQUIRED_KEYS = ('page_node_id', 'main_db', 'note_db', 'log_db')
KEY_LABEL = {
    'page_node_id': '页面节点 ID（编辑态链接 /space/d/ 后面那串）',
    'main_db': '主表「工作台条目」databaseId',
    'note_db': '「关键信息」databaseId',
    'log_db': '「每日流水」databaseId',
    'doc_db': '「知识库文章」databaseId（可选）',
}

# 逻辑时间线键 -> 表中实际承载列（2026-11-02 实查 schema）
LOGICAL_COL = {
    'planStart': '计划开始',
    'planEnd': '截止日',
    'actualStart': '实际开始',
    'actualEnd': '完成时间',
}
COL_LOGICAL = {v: k for k, v in LOGICAL_COL.items()}

DATE_COLS = ['计划开始', '截止日', '实际开始', '完成时间', '最后更新']
SELECT_COLS = ['类型', '状态', '领域', '子类目', '优先级']
NUMBER_COLS = ['进度', '排序']
TEXT_COLS = ['标题', '所属项目', '下一步动作', '备注', '子任务', '父卡片']
ALL_COLS = TEXT_COLS + SELECT_COLS + NUMBER_COLS + ['计划开始', '截止日', '实际开始', '完成时间', '最后更新']

# 状态流转时自动补的时间点（仅非「信息」卡片，且仅当该时间点原本为空）
STATUS_AUTO = {'待办': 'planStart', '进行中': 'actualStart', '已完成': 'actualEnd'}

# 备注尾部标记：页面 splitTimelineNote 的正则等价物
NOTE_RE = re.compile(r'\n?<!-- workbench:(timeline|project):v1:(\{[^\n]*\}) -->$')


def load_config():
    if not os.path.isfile(CONFIG_FILE):
        sys.exit('还没有配置。先跑一次初始化：\n'
                 '  python3 scripts/wb.py init --page-node-id <页面节点ID> '
                 '--main-db <主表ID> --note-db <关键信息ID> --log-db <每日流水ID> '
                 '[--doc-db <知识库ID>]\n'
                 '（如果是从别人的分享包里拿到的，直接跑随包的 deploy.py，它会自动写好 config.json）')
    with open(CONFIG_FILE, encoding='utf-8') as f:
        cfg = json.load(f)
    missing = [k for k in REQUIRED_KEYS if not str(cfg.get(k) or '').strip()]
    if missing:
        sys.exit('config.json 缺少：%s\n请用 init 子命令补齐：%s'
                 % ('、'.join(KEY_LABEL[k] for k in missing), CONFIG_FILE))
    return cfg


def apply_config(cfg):
    global PAGE_NODE_ID, MAIN_DB, NOTE_DB, LOG_DB, DOC_DB
    PAGE_NODE_ID = cfg.get('page_node_id', '')
    MAIN_DB = cfg.get('main_db', '')
    NOTE_DB = cfg.get('note_db', '')
    LOG_DB = cfg.get('log_db', '')
    DOC_DB = cfg.get('doc_db', '')


def save_config(cfg):
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write('\n')


# ---------------------------------------------------------------- 基础工具

def find_library_dir():
    """定位 builtin library skill 目录（提供 space_api.py 与 database/*.py）。"""
    cands = []
    env = os.environ.get('WORKBENCH_LIBRARY_DIR')
    if env:
        cands.append(env)
    cwd = os.environ.get('CODEBUDDY_SKILL_DIR')
    if cwd:
        cands.append(os.path.join(os.path.dirname(cwd.rstrip('/')), 'library'))
    cands.append('/Applications/WorkBuddy.app/Contents/Resources/app.asar.unpacked'
                 '/resources/plugins/workbuddy-builtin/skills/library')
    cands += sorted(glob.glob(os.path.expanduser(
        '~/.workbuddy/plugins/cache/*/library*/skills/library')))
    cands += sorted(glob.glob('/Applications/WorkBuddy.app/Contents/Resources/**/skills/library',
                              recursive=True))
    for c in cands:
        if c and os.path.isfile(os.path.join(c, 'space_api.py')):
            return c
    sys.exit('找不到 library skill 目录，请设置环境变量 WORKBENCH_LIBRARY_DIR 指向它')


def run_lib(script, **flags):
    """调用 library 脚本并解析 stdout JSON。"""
    lib = find_library_dir()
    cmd = [sys.executable, os.path.join(lib, script)]
    for k, v in flags.items():
        if v is None:
            continue
        cmd += ['--' + k.replace('_', '-'), str(v)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    out = (proc.stdout or '').strip()
    if proc.returncode != 0:
        msg = (proc.stderr or out or '').strip()
        raise SystemExit('调用失败 %s: %s' % (script, msg[:600]))
    for line in out.splitlines():
        line = line.strip()
        if line.startswith('{'):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    return {'raw': out}


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def iso(value):
    """把用户给的日期/时间转成页面同款 ISO 串；纯日期补当天 00:00Z。"""
    if value in (None, ''):
        return None
    s = str(value).strip()
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', s):
        return s + 'T00:00:00.000Z'
    try:
        d = datetime.fromisoformat(s.replace('Z', '+00:00'))
    except ValueError:
        raise SystemExit('日期格式无法识别: %r（用 2026-11-05 或 2026-11-05T14:30）' % s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return d.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def jdump(obj):
    """等价 JSON.stringify：紧凑、保留中文、尖括号转义，避免破坏 HTML 注释。"""
    s = json.dumps(obj, ensure_ascii=False, separators=(',', ':'))
    return s.replace('<', '\\u003c').replace('>', '\\u003e')


# ---------------------------------------------------------------- 备注标记

def split_note(value):
    """剥离备注尾部的 timeline / project 标记，返回 (正文, 时间线字典, 项目字典)。"""
    raw = str(value or '')
    dates, project, seen = {}, {}, set()
    while True:
        m = NOTE_RE.search(raw)
        if not m:
            break
        try:
            parsed = json.loads(m.group(2))
        except (json.JSONDecodeError, ValueError):
            break
        if not isinstance(parsed, dict):
            break
        key = m.group(1)
        if key not in seen:
            if key == 'timeline':
                dates = parsed
            else:
                project = parsed
            seen.add(key)
        raw = raw[:m.start()]
    return raw, dates, project


def compose_note(body, dates, project):
    out = body
    if dates:
        out += '\n<!-- workbench:timeline:v1:' + jdump(dates) + ' -->'
    if project:
        out += '\n<!-- workbench:project:v1:' + jdump(project) + ' -->'
    return out


def note_body(value):
    return split_note(value)[0]


# ---------------------------------------------------------------- 读取

def fetch_all(db=None, page_size=100):
    """分页拉全表，必须跟进 has_more，否则数据不全。"""
    db = db or MAIN_DB
    recs, cursor, guard = [], None, 0
    while True:
        guard += 1
        if guard > 100:
            break
        r = run_lib('database/query_database_record.py',
                    database_id=db, page_size=page_size, start_cursor=cursor)
        batch = r.get('results') or []
        recs += batch
        if not r.get('has_more') or not batch:
            break
        nxt = r.get('next_cursor')
        if not nxt or nxt == cursor:
            break
        cursor = nxt
    # 去重兜底：分页异常时宁可少报也不要重复
    seen, out = set(), []
    for r in recs:
        rid = r.get('record_id')
        if rid and rid not in seen:
            seen.add(rid)
            out.append(r)
    return out


def index_by_id(recs):
    return {r['record_id']: r for r in recs if r.get('record_id')}


def build_path(rec, by_id):
    """卡片路径：项目 › 阶段 › 任务标题。"""
    names, cur, guard = [], rec, 0
    while cur and guard < 20:
        guard += 1
        names.append(cur.get('标题') or '(无标题)')
        pid = cur.get('父卡片') or ''
        cur = by_id.get(pid)
    return ' › '.join(reversed(names))


def children_of(recs, rid):
    return [r for r in recs if (r.get('父卡片') or '') == rid]


def is_info(rec):
    return (rec.get('类型') or '').strip() == '信息'


def is_project(rec):
    return (rec.get('类型') or '').strip() == '项目'


def pm_meta(rec):
    return split_note(rec.get('备注'))[2]


def display_status(rec):
    return rec.get('状态') or '（无状态）'


# ---------------------------------------------------------------- 写入规整

def to_pv(col, val):
    """把裸值转成资料库 PropertyValue。已是对应结构的原样返回。"""
    if isinstance(val, dict) and ({'text', 'select', 'number', 'date', 'checkbox', 'multi_select'}
                                  & set(val)):
        return val
    if col in DATE_COLS:
        return {'date': iso(val)}
    if col in SELECT_COLS:
        return {'select': val} if val else {'select': None}
    if col in NUMBER_COLS:
        return {'number': val}
    return {'text': '' if val is None else str(val)}


def next_sort(recs, parent_id):
    sibs = [r for r in recs if (r.get('父卡片') or '') == (parent_id or '')]
    vals = [r.get('排序') for r in sibs if isinstance(r.get('排序'), (int, float))]
    return (max(vals) + 1024) if vals else 0


def prepare(props, rec=None, recs=None):
    """复刻页面 prepareItemProps：返回可直接提交的 properties。

    props 允许使用：
      - 真实列名（标题/状态/计划开始/截止日/下一步动作/备注…），裸值即可
      - _timeline: {planStart|planEnd|actualStart|actualEnd: ISO}
      - _pm: {kind, owner, participants, effort, location, meetingLink, agenda…}
    """
    p = dict(props)
    tl_edits = p.pop('_timeline', None) or {}
    pm_edits = p.pop('_pm', None)
    rec = rec or {}
    recs = recs if recs is not None else []

    unknown = [k for k in p if k not in ALL_COLS]
    if unknown:
        raise SystemExit('字段名不存在于主表: %s（可用：%s）' % (unknown, '、'.join(COL_COLS_HINT)))

    body, dates, project = split_note(rec.get('备注', ''))
    note_changed = '备注' in p

    if pm_edits:
        project = dict(project)
        merged = dict(pm_edits)
        project.update(merged)

    # 里程碑：两端始终同一时间点
    node_kind = (pm_edits or {}).get('kind') or project.get('kind')
    if node_kind == 'milestone' and ('planStart' in tl_edits or 'planEnd' in tl_edits):
        point = tl_edits.get('planStart') or tl_edits.get('planEnd')
        tl_edits = dict(tl_edits)
        tl_edits['planStart'] = tl_edits['planEnd'] = point

    # 状态流转自动补时间（页面行为：待办→计划开始，进行中→实际开始，已完成→实际完成）
    new_status = p.get('状态')
    old_status = rec.get('状态') or ''
    card_type = p.get('类型') or rec.get('类型') or ''
    if new_status and new_status != old_status and card_type != '信息':
        logical = STATUS_AUTO.get(new_status)
        if logical:
            col = LOGICAL_COL[logical]
            has = (p.get(col) or rec.get(col) or tl_edits.get(logical)
                   or dates.get(logical))
            if not has:
                tl_edits[logical] = now_iso()

    # 日期先后校验（里程碑跳过）
    def val_of(logical):
        return tl_edits.get(logical) or rec.get(LOGICAL_COL[logical]) or dates.get(logical) or ''

    if node_kind != 'milestone':
        ps, pe = val_of('planStart'), val_of('planEnd')
        if ps and pe and iso(pe) < iso(ps):
            raise SystemExit('计划截止不能早于计划开始（%s < %s）' % (pe, ps))
        as_, ae = val_of('actualStart'), val_of('actualEnd')
        if as_ and ae and iso(ae) < iso(as_):
            raise SystemExit('实际完成不能早于实际开始（%s < %s）' % (ae, as_))

    # 用户直接传的逻辑键 -> 真实列
    for logical in list(tl_edits):
        col = LOGICAL_COL[logical]
        p[col] = iso(tl_edits[logical])
        dates.pop(logical, None)

    # 新建时补排序：同级最大值 + 1024
    if rec == {} and '排序' not in p:
        p['排序'] = next_sort(recs, p.get('父卡片') or '')

    out = {}
    for col, raw in p.items():
        if col in ('_timeline', '_pm'):
            continue
        out[col] = to_pv(col, raw)

    # 备注：始终以「正文 + 原有标记 + 本次项目改动」重组，防止标记被冲掉
    if '备注' in p:
        new_body = note_body(p['备注'].get('text') if isinstance(p['备注'], dict) else p['备注'])
    else:
        new_body = body
    if '备注' in p or pm_edits is not None or tl_edits:
        out['备注'] = {'text': compose_note(new_body, dates, project)}

    return out


COL_COLS_HINT = ALL_COLS


# ---------------------------------------------------------------- 子命令

def cmd_snapshot(args):
    recs = fetch_all()
    by_id = index_by_id(recs)
    out = []
    for r in recs:
        body, dates, project = split_note(r.get('备注', ''))
        item = {k: v for k, v in r.items()}
        item['备注'] = body
        item['_timeline'] = dates
        item['_pm'] = project
        item['_path'] = build_path(r, by_id)
        item['_children'] = len(children_of(recs, r['record_id'])) if r.get('record_id') else 0
        out.append(item)
    print(json.dumps(out, ensure_ascii=False, indent=1))


def cmd_list(args):
    recs = fetch_all()
    by_id = index_by_id(recs)
    rows = recs
    if args.status:
        want = set(s.strip() for s in args.status.split(','))
        rows = [r for r in rows if (r.get('状态') or '') in want]
    if args.type:
        rows = [r for r in rows if (r.get('类型') or '') == args.type]
    if not args.all:
        rows = [r for r in rows if (r.get('状态') or '') != '已完成']
    if args.top:
        rows = [r for r in rows if not (r.get('父卡片') or '')]

    order = {'进行中': 0, '待办': 1, '计划中': 2, '待查待定': 3, '收集箱': 4, '已完成': 5}
    rows.sort(key=lambda r: (order.get(r.get('状态') or '', 9),
                             r.get('截止日') or '9999',
                             build_path(r, by_id)))
    print('共 %d 条' % len(rows))
    last = None
    for r in rows:
        st = display_status(r)
        if st != last:
            print('\n== %s ==' % st)
            last = st
        due = (r.get('截止日') or '')[:10]
        flag = '  截止 %s' % due if due else ''
        kind = r.get('类型') or ''
        tag = '◆' if pm_meta(r).get('kind') == 'milestone' else (
            '▦' if pm_meta(r).get('kind') == 'event' else (
                '▣' if pm_meta(r).get('kind') == 'stage' else ('○' if kind == '项目' else '·')))
        print('  %s %s%s  [%s] %s' % (tag, build_path(r, by_id), flag, kind, r['record_id']))


def cmd_find(args):
    recs = fetch_all()
    by_id = index_by_id(recs)
    kw = args.title.strip()
    hits = [r for r in recs if kw in (r.get('标题') or '') or kw == r.get('record_id')]
    if not hits:
        print('没找到包含「%s」的卡片' % kw)
        return
    for r in hits:
        print('%s  [%s/%s]  %s' % (r['record_id'], r.get('类型'), display_status(r),
                                   build_path(r, by_id)))
    if len(hits) > 1:
        print('\n注意：命中 %d 条，写入前必须用 record_id 确认目标。' % len(hits))


def _load_data(raw):
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise SystemExit('--data 不是合法 JSON: %s' % e)


def cmd_add(args):
    data = _load_data(args.data)
    recs = fetch_all()
    props = prepare(data, rec={}, recs=recs)
    if '标题' not in props:
        raise SystemExit('新建卡片必须有「标题」')
    r = run_lib('database/batch_add_database_records.py',
                database_id=MAIN_DB, records=json.dumps([props], ensure_ascii=False))
    res = (r.get('results') or [{}])[0]
    if not res.get('success'):
        raise SystemExit('写入失败: %s' % r)
    rid = res.get('id') or res.get('record_id')
    verify(rid, props)
    print('已新建 %s  %s' % (rid, props.get('标题', {}).get('text')))
    print('链接 https://www.workbuddy.cn/space/d/%s' % PAGE_NODE_ID)


def get_record(rid, db=None):
    """回读单条记录，统一成扁平 dict（服务端返回体在 fields 里）。"""
    db = db or MAIN_DB
    r = run_lib('database/get_database_record.py', database_id=db, record_id=rid)
    if isinstance(r.get('fields'), dict):
        out = dict(r['fields'])
        out['record_id'] = r.get('record_id', rid)
        return out
    rec = r.get('record') or r.get('data')
    if isinstance(rec, dict):
        return rec
    return r if isinstance(r, dict) else {}


def norm_dt(v):
    """日期比较归一：平台会剥掉毫秒（时刻不变），比较时忽略毫秒。"""
    if not v:
        return ''
    return re.sub(r'\.\d+Z$', 'Z', str(v))


def verify(rid, props):
    """平台会假成功，必须回读核对。"""
    if not rid:
        return
    rec = get_record(rid)
    if props.get('标题') and rec.get('标题') and rec.get('标题') != props['标题'].get('text'):
        raise SystemExit('回读不一致：标题期望 %r 实得 %r' % (props['标题'].get('text'), rec.get('标题')))


def cmd_update(args):
    data = _load_data(args.data)
    recs = fetch_all()
    by_id = index_by_id(recs)
    rec = by_id.get(args.id)
    if not rec:
        raise SystemExit('找不到 record_id=%s' % args.id)
    if rec.get('状态') == '已完成' and not args.force:
        raise SystemExit('该卡片已完成，按约定改已完成条目需先确认（确认后加 --force）')
    props = prepare(data, rec=rec, recs=recs)
    # 只提交本次要改的字段，避免把整行回写
    for col in list(props):
        pass
    payload = [{'record_id': args.id, 'properties': props}]
    r = run_lib('database/batch_update_database_records.py',
                database_id=MAIN_DB, records=json.dumps(payload, ensure_ascii=False))
    res = (r.get('results') or [{}])[0]
    if res and res.get('success') is False:
        raise SystemExit('更新失败: %s' % r)
    verify_update(args.id, props)
    print('已更新 %s  %s' % (args.id, rec.get('标题')))
    _print_changes(rec, props)


def verify_update(rid, props):
    rec = get_record(rid)
    for col, pv in props.items():
        if col == '备注':
            continue
        want = pv.get('text') if isinstance(pv, dict) and 'text' in pv else (
            pv.get('select') if isinstance(pv, dict) and 'select' in pv else (
                pv.get('date') if isinstance(pv, dict) and 'date' in pv else (
                    pv.get('number') if isinstance(pv, dict) and 'number' in pv else None)))
        if want in (None, ''):
            continue
        got = rec.get(col)
        if col in DATE_COLS:
            if norm_dt(got) != norm_dt(want):
                raise SystemExit('回读不一致：%s 期望 %r 实得 %r' % (col, want, got))
        elif got != want:
            raise SystemExit('回读不一致：%s 期望 %r 实得 %r' % (col, want, got))


def _print_changes(before, after):
    for col, pv in after.items():
        if col == '备注':
            continue
        val = pv.get('text') if 'text' in pv else pv.get('select') if 'select' in pv else \
            pv.get('date') if 'date' in pv else pv.get('number')
        old = before.get(col)
        if old != val:
            print('  %s: %s -> %s' % (col, old if old not in (None, '') else '（空）', val))


def cmd_status(args):
    recs = fetch_all()
    by_id = index_by_id(recs)
    rec = by_id.get(args.id)
    if not rec:
        raise SystemExit('找不到 record_id=%s' % args.id)
    if rec.get('状态') == '已完成' and args.to != '已完成' and not args.force:
        raise SystemExit('该卡片已完成，回退状态需先确认（确认后加 --force）')
    props = prepare({'状态': args.to}, rec=rec, recs=recs)
    payload = [{'record_id': args.id, 'properties': props}]
    r = run_lib('database/batch_update_database_records.py',
                database_id=MAIN_DB, records=json.dumps(payload, ensure_ascii=False))
    res = (r.get('results') or [{}])[0]
    if res and res.get('success') is False:
        raise SystemExit('更新失败: %s' % r)
    verify_update(args.id, props)
    print('%s  %s -> %s' % (args.id, rec.get('状态'), args.to))
    _print_changes(rec, props)


def cmd_delete(args):
    if not args.yes:
        raise SystemExit('删除不可逆，确认后加 --yes 重跑')
    recs = fetch_all()
    kids = children_of(recs, args.id)
    if kids and not args.cascade:
        raise SystemExit('该卡片下还有 %d 张子卡片，先处理子卡片或加 --cascade' % len(kids))
    r = run_lib('database/batch_delete_database_records.py',
                database_id=MAIN_DB, record_ids=json.dumps([args.id]))
    print('已删除 %s  %s' % (args.id, r))


def cmd_log(args):
    data = {'日期': {'date': iso(args.date or datetime.now().strftime('%Y-%m-%d'))},
            '内容': {'text': args.content}}
    r = run_lib('database/batch_add_database_records.py',
                database_id=LOG_DB, records=json.dumps([data], ensure_ascii=False))
    res = (r.get('results') or [{}])[0]
    if not res.get('success'):
        raise SystemExit('写入失败: %s' % r)
    print('已记流水 %s' % args.content)


def cmd_notes(args):
    recs = fetch_all(db=NOTE_DB)
    for r in recs:
        title = r.get('标题') or ''
        if title.startswith('工作台配置'):
            continue
        body = note_body(r.get('内容', ''))
        print('- %s [%s] %s' % (title, r.get('领域') or '通用', body[:80].replace('\n', ' ')))


def cmd_init(args):
    cfg = {}
    if os.path.isfile(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, encoding='utf-8') as f:
                cfg = json.load(f)
        except (json.JSONDecodeError, OSError):
            cfg = {}
    for key in REQUIRED_KEYS + ('doc_db',):
        val = getattr(args, key, None)
        if val:
            cfg[key] = val.strip()
    missing = [k for k in REQUIRED_KEYS if not str(cfg.get(k) or '').strip()]
    if missing:
        raise SystemExit('还缺这些配置：\n' + '\n'.join('  --%s  %s'
                         % (k.replace('_', '-'), KEY_LABEL[k]) for k in missing))
    save_config(cfg)
    print('已写入 %s' % CONFIG_FILE)
    for key in REQUIRED_KEYS + ('doc_db',):
        if cfg.get(key):
            print('  %-14s %s' % (key, cfg[key]))

    if args.verify:
        apply_config(cfg)
        checks = [('主表', MAIN_DB), ('关键信息', NOTE_DB), ('每日流水', LOG_DB)]
        if DOC_DB:
            checks.append(('知识库', DOC_DB))
        for label, db in checks:
            try:
                run_lib('database/query_database_record.py', database_id=db, page_size=1)
                print('  ✓ %s 可访问' % label)
            except SystemExit as e:
                print('  ✗ %s 访问失败：%s' % (label, str(e)[:120]))


def cmd_state(args):
    """实时盘点：不把现状写死在文档里，问的时候现查。"""
    recs = fetch_all()
    by_id = index_by_id(recs)
    total = len(recs)
    by_type = {}
    for r in recs:
        by_type[r.get('类型') or '（空）'] = by_type.get(r.get('类型') or '（空）', 0) + 1
    open_recs = [r for r in recs if (r.get('状态') or '') != '已完成']
    today = datetime.now().strftime('%Y-%m-%d')
    overdue = [r for r in open_recs if (r.get('截止日') or '')[:10]
               and (r.get('截止日') or '')[:10] < today]
    no_due = [r for r in open_recs if (r.get('状态') or '') in ('进行中', '待办')
              and not (r.get('截止日') or '')]
    tops = [r for r in recs if not (r.get('父卡片') or '')]
    hollow = [r for r in tops if not children_of(recs, r['record_id'])
              and not (r.get('下一步动作') or '') and not (r.get('截止日') or '')
              and (r.get('状态') or '') not in ('已完成', '收集箱')]
    no_prio = sum(1 for r in recs if not (r.get('优先级') or ''))
    no_domain = sum(1 for r in recs if not (r.get('领域') or ''))

    print('页面      %s' % PAGE_NODE_ID)
    print('卡片总数  %d（未完成 %d）' % (total, len(open_recs)))
    print('按类型    %s' % '  '.join('%s %d' % (k, v) for k, v in sorted(by_type.items())))
    print('顶层卡片  %d 张' % len(tops))
    print('已逾期    %d 条' % len(overdue))
    print('进行中/待办但无截止日  %d 条' % len(no_due))
    print('空壳顶层卡片  %d 张%s' % (len(hollow), ('：' + '、'.join(
        (r.get('标题') or '')[:10] for r in hollow[:6])) if hollow else ''))
    print('元数据   优先级空 %d 条｜领域空 %d 条' % (no_prio, no_domain))


def cmd_alert(args):
    """逾期 / 临期 / 停滞扫描。"""
    recs = fetch_all()
    by_id = index_by_id(recs)
    today = datetime.now().strftime('%Y-%m-%d')
    horizon = (datetime.now() + __import__('datetime').timedelta(days=args.days)).strftime('%Y-%m-%d')
    overdue, soon = [], []
    for r in recs:
        if (r.get('状态') or '') == '已完成':
            continue
        due = (r.get('截止日') or '')[:10]
        if not due:
            continue
        (overdue if due < today else soon if due <= horizon else []).append((due, r))
    if overdue:
        print('== 已逾期 %d ==' % len(overdue))
        for due, r in sorted(overdue, key=lambda x: x[0]):
            print('  %s  %s  [%s]' % (due, build_path(r, by_id), r.get('状态')))
    if soon:
        print('\n== %d 天内到期 %d ==' % (args.days, len(soon)))
        for due, r in sorted(soon, key=lambda x: x[0]):
            print('  %s  %s  [%s]' % (due, build_path(r, by_id), r.get('状态')))
    if not overdue and not soon:
        print('没有逾期或临期卡片')


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser(description='个人工作台数据操作')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('snapshot', help='全量快照 JSON（含路径、解析后的标记）')
    p.set_defaults(func=cmd_snapshot)

    p = sub.add_parser('list', help='列表（默认只列未完成）')
    p.add_argument('--status', help='按状态过滤，逗号分隔')
    p.add_argument('--type', help='按类型过滤：事项/项目/信息')
    p.add_argument('--top', action='store_true', help='只看顶层卡片')
    p.add_argument('--all', action='store_true', help='含已完成')
    p.set_defaults(func=cmd_list)

    p = sub.add_parser('find', help='按标题或 record_id 查找')
    p.add_argument('--title', required=True)
    p.set_defaults(func=cmd_find)

    p = sub.add_parser('add', help='新建卡片')
    p.add_argument('--data', required=True, help='JSON，键用真实列名')
    p.set_defaults(func=cmd_add)

    p = sub.add_parser('update', help='更新卡片')
    p.add_argument('--id', required=True, help='record_id')
    p.add_argument('--data', required=True, help='JSON，键用真实列名')
    p.add_argument('--force', action='store_true', help='允许改已完成条目')
    p.set_defaults(func=cmd_update)

    p = sub.add_parser('status', help='改状态（自动补时间）')
    p.add_argument('--id', required=True)
    p.add_argument('--to', required=True, help='收集箱/计划中/待办/进行中/待查待定/已完成')
    p.add_argument('--force', action='store_true')
    p.set_defaults(func=cmd_status)

    p = sub.add_parser('delete', help='删除卡片')
    p.add_argument('--id', required=True)
    p.add_argument('--yes', action='store_true')
    p.add_argument('--cascade', action='store_true', help='连同子卡片一起删')
    p.set_defaults(func=cmd_delete)

    p = sub.add_parser('log', help='写一条每日流水')
    p.add_argument('--content', required=True)
    p.add_argument('--date', help='默认今天')
    p.set_defaults(func=cmd_log)

    p = sub.add_parser('notes', help='列出关键信息')
    p.set_defaults(func=cmd_notes)

    p = sub.add_parser('alert', help='逾期/临期扫描')
    p.add_argument('--days', type=int, default=3)
    p.set_defaults(func=cmd_alert)

    p = sub.add_parser('state', help='现状盘点摘要（条目数/逾期/空壳）')
    p.set_defaults(func=cmd_state)

    p = sub.add_parser('init', help='配置页面与表 ID（首次使用，或换到别人的空间）')
    p.add_argument('--page-node-id', help='页面节点 ID')
    p.add_argument('--main-db', help='主表「工作台条目」')
    p.add_argument('--note-db', help='「关键信息」')
    p.add_argument('--log-db', help='「每日流水」')
    p.add_argument('--doc-db', help='「知识库文章」（可选）')
    p.add_argument('--verify', action='store_true', help='写入后验证能否访问')
    p.set_defaults(func=cmd_init)

    args = ap.parse_args()
    if args.cmd != 'init':
        apply_config(load_config())
    args.func(args)


if __name__ == '__main__':
    main()
