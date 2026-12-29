"""Offline Bitbucket intake. Print fields, issue a review copy, or compare it to a fresh read.
No repository execution, external requests or permission changes. Python 3.10+.
"""
import argparse
import base64
from datetime import datetime, timezone
import hashlib
import html
import json
from pathlib import Path
from urllib.parse import quote
import re
import secrets
import sys

sys.dont_write_bytecode = True
import intake_parts as parts

TEMPLATE = Path(__file__).resolve().parents[1] / 'assets' / 'intake.html.in'
FLOW = TEMPLATE.with_name('release-flow.png')
POSITION = '第 1 步 · 核对需求'
ROUTES = {
    'ci': '确认后只配置并验证 CI 检查，不接入部署，也不发布。',
    'draft': '确认后只在隔离目录生成并验证草稿，不改目标系统。',
    'configure': '确认后按授权配置和验证部署流程，交接后停止，本次不发布。',
    'release': '确认后复核已有入口、目标版本和发布授权，通过检查后按所选模式发布并验收。',
    parts.DUAL: '确认后先配置和验证，再单独核对发布权限与版本。满足条件后按授权发布一次并验收。',
}
FLOW_STOP = '本轮只核对资料，交付清单和整体流程图后暂停。'
ISSUE_STOP = '在首轮最终回复中给出清单链接，说明当前位置及本次适用路径，内嵌整体流程图并附原图链接，然后结束本轮。'
INTENTS = {'ci': '流水线检查', 'draft': '隔离草稿', 'configure': '部署配置', 'release': '指定环境发布', parts.DUAL: '配置并发布一次'}
KINDS = {'ci': '纯 CI', 'unknown': '部署方式待查', 'new': '新建部署', 'migrate': '接管已有部署'}
MODES = {'user': '用户手操', 'step': 'Agent 逐项代办', 'agent': 'Agent 全包'}
CHOICES = {'手操':'user', '用户手操':'user', '我来操作':'user', '用户操作':'user',
           '代办':'step', '逐项代办':'step', '逐步代办':'step', '每步确认':'step', '逐项确认':'step',
           '全包':'agent', '全包办':'agent', 'agent全包':'agent', 'agent全包办':'agent',
           'agent代办':'step', 'agent逐项代办':'step', 'agent逐步代办':'step'}


def branch_answer(value, actual):
    """Normalize only a complete, unambiguous reply agreeing with the observed branch."""
    if value == actual:
        return value
    found = re.fullmatch(r'(?:就是|使用|选用|选择|就用|用|分支是|分支为)?\s*(?:`([^`\s]+)`|([^\s`，。！？,?!]+?))\s*[。！!]?', value)
    return actual if found and (found[1] or found[2]) == actual else value


def mode(value):
    return CHOICES.get(value.replace(' ', '').lower(), value)


FIELDS = {
    'repo': ('仓库', '在 Bitbucket 打开仓库，查看地址中的 workspace/repo。只填这两段，去掉 .git 和凭据。'),
    'branch': ('目标分支', '只需确认候选或填写实际分支全名。保留 feature/ 等前缀，不拿默认分支代替目标分支。'),
    'sha': ('核对版本', 'Agent 复读已选分支的完整提交号并与本地及原单比较。用户只需说明分支，不用查找或抄写 SHA。'),
    'project': ('模块与技术栈', '看根目录和子模块清单、锁文件或 Wrapper，注明模块路径、语言、版本及包管理工具。多模块只选本次目标。'),
    'access': ('账号与仓库权限', '核对当前集成、登录账号别名和可读范围。请仓库管理员确认本次所需的写入、管理和运行权限。访问被拒先核对账号，勿发令牌。'),
    'existing': ('现有流程及影响', '查看该提交下的 YAML、导入项和最近的 Pipelines。列出现有入口、推送是否发版、必跑检查和 Runner 限制。看不到请仓库管理员给脱敏摘要。'),
    'tasks': ('本次任务与参数', '查看项目脚本和实际测试匹配规则。说明事件、检查、默认开关、跳过条件、缓存与验收标准。没有单测可如实写明，勿运行项目脚本。'),
    'boundary': ('做到哪一步', '按需求列出要交付的文件、平台和主机操作、费用风险及禁止项。例如只改本地配置，禁止推送或运行云端任务。'),
    'operator': ('操作方式', '选用户手操、Agent 逐项代办或 Agent 全包。指派执行者不代表全包。不同端由不同人操作时，请在范围里分列。'),
    'environment': ('环境与实际目标', '到 Repository settings → Deployments 核对名称、类型、标识、变量作用域及对应站点。只给变量名和设置状态，不发值。'),
    'build': ('构建与产物', '查项目文档和脚本，列出构建方式、环境参数名、产物位置与服务运行要求，例如 Maven profile 和 JAR。'),
    'host': ('站点与目录', '填写用户实际访问的完整入口（含路径与尾斜杠）、主机别名和部署目录。接口前缀与页面地址分开写。获准后 Agent 可复核 Nginx。'),
    'connection': ('访问与密钥准备', 'Agent 先查仓库 Pipelines 公钥、Known hosts 和目标环境变量名的可读状态。请运维补管理通道、受限上传身份、主机指纹来源及网络缺口，只填状态和负责人，不贴密钥。'),
    'policy': ('发布与审批', '核对运行人、触发方式、平台限制和服务端授权。旧程序请维护者确认实际策略。仅凭 Test 环境名无法判断。'),
    'recovery': ('验收与回退', '请站点负责人给出健康检查路径、成功标准、退回上一版的方式和负责人。新站说明首次失败的撤流办法。'),
    'legacy': ('原流程与接管', '向发布负责人核实旧入口、最近验收版本、共享数据、独占切换窗口和恢复旧渠道的办法。查不到历史不能当成首发。'),
    'kind': ('是否已有部署', '查发布记录和运维台账，请负责人核实该应用在该目标是否已有站点或发布程序。核实后按新建或接管重新出单。'),
}
BASE = ('repo', 'branch', 'sha', 'project', 'access', 'existing', 'tasks', 'boundary', 'operator')
DEPLOY = ('environment', 'build', 'host', 'connection', 'policy', 'recovery')
UNKNOWN = re.compile(r'^(?:[-_?？…./ ]+|tbd|todo|n/?a|null|none|unknown|不适用|无|默认|同上|略|待定|(?:我|我们)?(?:接受风险|承担风险|先继续|继续吧?|没问题|以后再补|先不填|暂不补|先跳过|风险自负|风险我担)[。！! ]*|待补.*|待查.*|待确认.*|待核实.*|未确认.*|未核实.*|未知.*|不知道.*|不确定.*|请指导.*|不会填.*|不清楚.*|待核对.*|未提供.*|未选择.*|暂无信息.*)$', re.I)
UNRESOLVED = re.compile(r'待核实|待确认|待查|待核对|需先核实|存在矛盾|不匹配|信息冲突|内容不一致')
SENSITIVE = re.compile(
    r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY|(?:https?|ssh)://[^\s/]+@|(?:\bBearer\s+|(?:token|password|secret|private_key|密码|令牌|私钥)\s*[:=：]\s*)\S+'
    r'|\b(?:ATATT|ATCTT|gh[pousr]_|github_pat_|xox[baprs]-)[A-Za-z0-9_-]{10,}|[A-Za-z0-9+/]{96,}={0,2}', re.I)
VERSION = 2
LAYOUT = 'split'


def split(data):
    return data.get('layout') == LAYOUT


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def keys(intent, kind, detailed=False):
    require(isinstance(intent, str) and intent in INTENTS and isinstance(kind, str) and kind in KINDS, '未知任务或场景')
    require(intent == 'draft' or (intent == 'ci') == (kind == 'ci'), '任务与场景不匹配')
    if detailed:
        return tuple(parts.expand(keys(intent,kind), intent, kind))
    if kind == 'ci':
        return BASE
    if intent == 'draft':
        return BASE + ('environment', 'build', 'policy') + (('kind',) if kind == 'unknown' else ())
    return BASE + DEPLOY + {'migrate': ('legacy',), 'unknown': ('kind',), 'new': ()}[kind]


def checked(text, length=600):
    require(isinstance(text, str) and len(text) <= length and all(c.isprintable() or c in '\u00a0\u3000' for c in text),
            '只收集简短的单行脱敏文本')
    require(not SENSITIVE.search(text), '疑似敏感值。请移除凭据、授权头、私钥或带账号的网址，仅留别名和配置状态。')
    return text.strip()


def clean(data):
    if isinstance(data, dict) and {'id','data','nonce','version'} <= data.keys():
        raise ValueError('这是原单 issued.json。--issued 指向原单，--current 需要单独的事实表。只取原单的 data 作为底稿，复核最新事实后再用。')
    require(isinstance(data, dict) and set(data) in ({'intent','kind','fields'}, {'intent','kind','fields','layout'})
            and ('layout' not in data or split(data)), '请用 fields 生成要素清单结构')
    require(data['intent'] != parts.DUAL or split(data), '配置并发布需要分项授权清单')
    order = keys(data['intent'], data['kind'], split(data))
    fields = data['fields']
    require(isinstance(fields, dict) and set(fields) <= set(order), '包含未知或不适用字段')
    result = {}
    for key in order:
        pair = fields.get(key, ['', ''])
        require(isinstance(pair, list) and len(pair) == 2, f'{key} 需要 [内容, 依据]')
        value = checked(pair[0])
        if split(data):
            value = parts.code(key, value)
            if parts.choices(key) and value and value != parts.DEFER:
                require(value in parts.choices(key), key + ' 的选项无效，请查 fields --guide，未知请留空')
        if key == 'operator':
            value = mode(value)
            require(value in MODES or not value or UNKNOWN.fullmatch(value),
                    'operator 仅收 user（手操）、step（逐项代办）、agent（全包）。Agent 按用户原话自行归类，说明移到依据。未选择时留空。')
            if value not in MODES:
                value = ''
        result[key] = [value, checked(pair[1], 180)]
    cleaned = {**data, 'fields': result}
    # A tentative operator must not appear preselected in the editable form.
    if gap(cleaned, 'operator'):
        result['operator'][0] = ''
    if split(cleaned):
        for key, pair in result.items():
            if parts.choices(key) == parts.PERMISSION and gap(cleaned, key):
                pair[0] = ''
            if not parts.active(cleaned, key):
                require(not any(pair), '隐藏项不能带值，先核对上级选择或留空 ' + key)
    return cleaned


def gap(data, key):
    value, source = data['fields'][key]
    if split(data):
        if not parts.active(data,key):
            return ''
        if not value and parts.PARTS.get(key,{}).get('optional') and not UNRESOLVED.search(source):
            return ''
        if value == parts.DEFER:
            return '待只读核实'
        if parts.choices(key) == parts.PERMISSION and value == 'allow' and (
            not source or re.search('建议|默认|推测|推断|仅指定|上一轮|历史授权|全包即|候选|未授权|尚未授权|不允许|禁止',source)):
            return '需本次明确授权'
        if value and (error := parts.invalid(key, value)):
            return error
    if key == 'kind' or not value or (UNKNOWN.fullmatch(value) and not parts.explicit_path(key, value)):
        return '待补'
    if UNRESOLVED.search(value) or UNRESOLVED.search(source):
        return '待核实'
    if key == 'repo' and not re.fullmatch(r'[\w.-]+/[\w.-]+', value, flags=re.ASCII):
        return '核对仓库格式'
    if key == 'branch' and (value == '@' or re.search(r'[\s~^:?*\[\\]', value) or value.startswith(('/', '-', '.'))
                            or value.endswith(('/', '.')) or '..' in value or '//' in value or '@{' in value
                            or any(part.startswith('.') or part.endswith('.lock') for part in value.split('/'))):
        return '请只填分支名'
    if key == 'operator' and value == 'agent' and (re.search('默认|推断|推测|代为选择', source) or (
            re.search(r'委派|指派|监督|子代理|指定.*执行|指定.*负责|明确.*执行者', source) and '全包' not in source)):
        return '执行者已指定，操作方式仍需用户选择'
    if key == 'sha' and not re.fullmatch('[0-9a-fA-F]{40}', value):
        return '需要完整提交号'
    if not source or UNKNOWN.fullmatch(source):
        return 'Agent 补核依据'
    if source.startswith('建议') and parts.base(key) not in ('tasks', 'boundary', 'build') and not (
            parts.base(key) == 'policy' and data['kind'] == 'new' and data['intent'] not in ('release',parts.DUAL)):
        return '待核实，不能按建议推断'
    return ''


# Ordered dependencies for the intake conversation. They are forecasts, never cloud run statuses.
# The agent must reconcile the order and names with the actual repository's steps.
IMPACTS = {
    'boundary': ('确定本次操作范围', '无法判断哪些改动可以生效，贸然推送可能触发额外运行或产生费用。'),
    'operator': ('分配操作权限', '无法确定谁来操作、哪些步骤要逐项确认，直接代办可能超出授权。'),
    'repo': ('定位目标仓库', '无法核对原有配置，套用其他仓库的规则可能改错项目。'),
    'branch': ('选择触发分支', '无法确定应匹配的推送，检查可能漏跑或误在其他分支运行。'),
    'sha': ('核对目标版本', '无法确认所读脚本与目标提交一致，可能基于过期配置覆盖新改动。'),
    'access': ('核实账号与权限', '可能读不全现有规则，后续更新流水线或设置变量时也可能被拒绝。'),
    'existing': ('合并现有流水线', '无法排除已有触发器和必跑检查，推送可能重复运行、漏掉门禁或意外发版。'),
    'project': ('准备依赖和运行环境', '工具版本、模块或锁文件无法核实，安装可能先失败，后面的检查和构建都跑不到。'),
    'tasks': ('配置检查与触发条件', '任务或参数尚未核实，流水线可能漏检，或因运行了错误命令而阻断正常提交。'),
    'kind': ('确认新建还是接管', '无法判断要保留哪些现有入口和审批，直接初始化可能破坏旧站的发布记录。'),
    'environment': ('绑定部署环境', '无法确定使用哪组变量和部署记录，选错环境可能把产物送到其他站点。'),
    'host': ('核对部署目标', '即使构建通过，上传前也无法确认主机和目标目录。猜测路径可能覆盖其他站点。'),
    'legacy': ('交接旧发布渠道', '无法确认旧任务何时停写，新旧流程可能互相覆盖，也无法确定可恢复的原版本。'),
    'policy': ('核对发布授权', '无法确认谁能发版及如何批准。构建后可能卡在审批，或被服务端拒绝发布。'),
    'build': ('生成并定位构建产物', '构建可能因参数不全而失败，也可能成功后找不到正确产物，后续无法上传。'),
    'connection': ('验证连接与上传权限', '构建成功后仍可能因网络、主机身份或目录权限校验失败而无法上传，已用的构建时间无法挽回。'),
    'recovery': ('切换前确认验收和回退', '缺少健康检查或可用的回退方案，无法判断新版本是否正常，失败后可能无法恢复服务。'),
}
HOLD = '目前仅核对和收集资料。补齐并复核前，不启动原任务。'
DRAFT_OPTION = '若暂时补不齐，可明确改为只做隔离草稿。复核草稿所需资料后，仅在新目录验证，不推送、不上传、不切站。'
CI_OPTION = '若只需检查代码，可明确改为独立 CI。先复核检查所需资料，不接入部署。'


def impact(data, key):
    original = key
    key = parts.base(key)
    stage, effect = IMPACTS[key]
    if key == 'project' and '锁文件' in ' '.join(data['fields'][original]):
        effect = '依赖声明与锁文件仍需比对。若两者不一致，按锁文件安装时可能失败，后续检查无法运行。'
    if key == 'branch' and data['kind'] != 'ci':
        stage, effect = '核对分支与环境对应关系', '可能选错要发布的版本，或在环境限制及服务端来源校验时被拒绝。'
    if key == 'existing' and data['kind'] == 'ci':
        effect = '未核实原有触发器与必跑项，新增检查可能重复运行、漏掉门禁，或触发仓库原有的自动任务。'
    if key == 'tasks' and data['intent'] == 'release':
        stage, effect = '选择运行入口与参数', '可能选错发布入口、遗漏必跑检查或错误跳过构建。'
    if data['intent'] == 'draft' and key in ('access','environment','build','policy','kind'):
        stage = '核对草稿所需依据'
        effect = '无法验证这部分草稿是否适用于目标。按猜测写入的配置可能在实际接入时失效。'
    if original in parts.IMPACTS:
        stage, effect = parts.IMPACTS[original]
    return dict(stage=stage, impact=effect, priority=list(IMPACTS).index(key))


def options(data):
    # An alternative is only a proposal. It never changes the active intent or the approval state.
    if data['intent'] not in ('configure',parts.DUAL):
        return {}
    if split(data):
        common = [k for k in data['fields'] if not k.startswith('boundary.')]
        return dict(draft=[k for k in common if k in keys('draft',data['kind'],True)],
                    ci=[k for k in common if k in keys('ci','ci',True)])
    return dict(draft=list(keys('draft', data['kind'])), ci=list(BASE))


def warning(data, gaps, *, changed=False):
    if not gaps:
        return None
    first = min(gaps, key=lambda item: item['priority'])
    subtitle = f"“{first['title']}”尚未核实，预计最先卡在“{first['stage']}”。"
    alternatives = options(data)
    ids = {item['id'] for item in gaps}
    choice = ''
    if not changed and alternatives and not any(key.startswith('boundary.') for key in ids):
        if not ids.intersection(alternatives['draft']):
            choice = DRAFT_OPTION
        elif not ids.intersection(alternatives['ci']):
            choice = CI_OPTION
    return dict(first=first['id'], stage=first['stage'], headline=subtitle, impact=first['impact'],
                safe_now=HOLD, alternative=choice, resume=first['help'])


def rows(data):
    output = []
    for k,(v,s) in data['fields'].items():
        parent = parts.base(k)
        title, hint = parts.field_help(k, FIELDS[parent])
        extra = parts.metadata(k, data['kind']) if split(data) else {}
        extra.update(title=title, help=hint)
        if split(data):
            extra.update(active=parts.active(data,k), confirmable=bool(k!='sha' and v and not parts.choices(k)
                         and s.startswith('待确认') and not UNKNOWN.fullmatch(v) and not UNRESOLVED.search(v)))
        output.append(dict(id=k, owner='agent' if k=='sha' else 'user', value=v, source=s,
                           gap=gap(data,k), **extra, **impact(data,k)))
    return output


def missing(data):
    return [{k: row[k] for k in ('id', 'title', 'gap', 'help', 'stage', 'impact', 'priority', 'owner')} for row in rows(data) if row['gap']]


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]


def issue(facts, *, example=False):
    data = clean(facts)
    doc = dict(version=VERSION if split(data) else 1, data=data, example=example,
               created='离线示例' if example else datetime.now(timezone.utc).isoformat(timespec='seconds'),
               nonce='sample' if example else secrets.token_hex(8))
    return dict(doc, id=digest(doc))


def check_original(doc):
    require(isinstance(doc, dict) and doc.keys() == {'id','nonce','version','created','data','example'}
            and isinstance(doc['data'],dict) and doc['version'] == (VERSION if split(doc['data']) else 1)
            and doc['example'] is False and
            doc['id'] == digest({k:v for k,v in doc.items() if k != 'id'}), '请找回本次实际发出的原单，示例、改写或跨版本的清单不可确认')
    return clean(doc['data'])


def check_handoff(doc, initial, now, handoff, resolved_kind):
    """Compare a planned direct child to the authorized base. Caller verifies all evidence externally."""
    if handoff is None:
        return False
    old, new = initial['fields'], now['fields']
    base, tip = old['sha'][0], new['sha'][0]
    require(initial['intent'] == now['intent'] == parts.DUAL and (initial['kind'] == now['kind'] or resolved_kind)
            and isinstance(handoff, dict) and handoff.get('id') == doc['id'], '交接记录与本次配置并发布清单不符')
    require(all(new['boundary.'+name][0]=='allow' for name in ('local','commit','push','publish')),
            '交接前须确认本次修改、提交、推送和发布范围')
    require(not gap(now,'sha') and re.fullmatch('[0-9a-f]{40}',base) and base!=tip
            and handoff.get('parents') == [base] and handoff.get('local_sha') == handoff.get('remote_sha') == tip
            and handoff.get('repo') == new['repo'][0] and handoff.get('branch') == new['branch'][0]
            and handoff.get('environment') == new['environment.name'][0]
            and handoff.get('diff_reviewed') is True and handoff.get('checks_passed') is True,
            '交接不符。核对本次唯一配置提交、原版本、远端分支头、目标环境、差异和检查结果。不要发布。')
    return True


def review(doc, current, answers=None, confirmed=False, handoff=None):
    initial = check_original(doc)
    now = clean(current)
    result = dict(id=doc['id'], state='needs_input', missing=missing(now), changed=[], pending=[],
                  stop=True, instruction='只指导补齐缺项，更新清单并结束本轮。')
    require(split(initial) == split(now), '请保留原单字段结构，旧单沿用原格式复核')
    old, new = initial['fields'], now['fields']
    edits = {}
    if answers is not None:
        require(isinstance(answers, dict) and set(answers) == {'id','changes'} and answers['id'] == doc['id'],
                '回填与本次原单不匹配')
        edits = answers['changes']
        require(isinstance(edits, dict), '回填格式不正确')
    # A user can resolve an unknown scenario. They cannot silently switch an established one.
    resolved_kind = (initial['kind'] == 'unknown' and now['kind'] in ('new','migrate')
                     and edits.get('kind') == now['kind'] and now['intent'] == initial['intent'])
    advanced = check_handoff(doc, initial, now, handoff, resolved_kind)
    if advanced:
        result['configured_revision'] = dict(base=old['sha'][0], target=new['sha'][0])
    require(edits.keys() <= (set(old) | (set(new) if resolved_kind else set())), '回填含未知字段')
    if initial['intent'] != now['intent'] or (initial['kind'] != now['kind'] and not resolved_kind):
        result['changed'] = ['intent/kind']
    else:
        for key, (value, _) in old.items():
            if (key == 'kind' and resolved_kind) or (key == 'sha' and advanced):
                continue
            if split(initial) and (not parts.active(initial, key) or
                    (not value and parts.PARTS.get(key,{}).get('optional'))):
                continue
            # A candidate SHA is still a pin. Changing it requires a fresh review.
            pinned = key == 'sha' and re.fullmatch('[0-9a-fA-F]{40}', value)
            if (pinned or not gap(initial, key)) and new[key][0] != value:
                result['changed'].append(key)
    for k, value in edits.items():
        proposed = checked(value)
        if split(now):
            proposed = parts.code(k, proposed)
            if k in new and not parts.active(now,k):
                result['pending'].append(k)
                continue
        if k == 'operator':
            proposed = mode(proposed)
        elif k == 'branch':
            proposed = branch_answer(proposed, new['branch'][0])
        elif k == 'kind' and resolved_kind:
            continue
        if k not in new or proposed != new[k][0]:
            result['pending'].append(k)
    unanswered = {q['id'] for q in missing(initial)} - edits.keys()
    if split(now):
        # Optional permission fields start unset. A new grant must be present in the user's reply.
        unanswered.update(k for k in new if k not in edits and parts.choices(k)==parts.PERMISSION
                          and not old.get(k, [''])[0] and new[k][0]=='allow')
        # A newly visible SSH or migration question needs its own answer.
        unanswered.update(k for k in new if k not in edits and parts.active(now,k)
                          and not parts.active(initial,k) and not parts.PARTS.get(k,{}).get('optional'))
        unanswered = {k for k in unanswered if k not in new or parts.active(now,k)}
    if resolved_kind:
        unanswered.update(k for k in new.keys() - old.keys() - edits.keys()
                          if not parts.PARTS.get(k,{}).get('optional'))
    if ('branch' in edits and 'branch' not in result['pending'] and gap(initial, 'branch') and
            old['branch'][0] == new['branch'][0] and (old['sha'][0] == new['sha'][0] or advanced) and
            re.search(r'待确认.*分支|分支.*待确认', old['sha'][1]) and
            not re.search('冲突|不匹配|不一致|矛盾', old['sha'][1]) and
            not gap(now, 'branch') and not gap(now, 'sha')):
        unanswered.discard('sha')
    if result['changed']:
        result.update(state='reissue', instruction='列出变化，重新只读核对并出单，结束本轮。')
    elif result['pending']:
        result.update(instruction='回填与复核结果不一致。先厘清差异，更新清单并结束本轮。')
    elif not result['missing']:
        if confirmed is True and not unanswered:
            if split(now):
                result['permissions'] = parts.permission_fields(now)
            result.update(state='ready', stop=False, instruction='按本次已授权范围和操作方式继续，另行遵守实际权限和项目门禁。')
        else:
            result.update(state='await_confirmation', instruction='已齐全，请把补核结果交给用户后结束本轮。下条消息确认无误即可，无需回传文件。')
    # A user's request to keep going changes the explanation, never the evidence or permissions.
    unresolved = list(result['missing'])
    seen = {row['id'] for row in unresolved}
    for row in rows(now):
        k = row['id']
        if k not in seen and (k in result['pending'] or k in result['changed']):
            unresolved.append({key:row[key] for key in ('id','title','stage','impact','priority','help')})
    if unresolved:
        report = warning(now, unresolved, changed=bool(result['changed'] or result['pending']))
        result['warning'] = report
        result['impacts'] = sorted(unresolved, key=lambda item: item['priority'])
        reason = result['instruction'] if result['changed'] or result['pending'] else ''
        result['instruction'] = ('先在回复正文说明影响。' + report['headline'] + report['impact'] + reason +
                                 HOLD + report['alternative'] + '逐项给出补齐办法，更新清单并结束本轮。')
    return result


def flow_bytes():
    if not FLOW.is_file():
        raise ValueError('缺少 assets/release-flow.png。请从同版套件恢复流程图，或在回复中直接展示流程并交单。')
    image = FLOW.read_bytes()
    if not image.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('流程图不是有效的 PNG。请从同版套件恢复。')
    return image


def overview(data, chart):
    return [f'**{POSITION}**　{FLOW_STOP}', '', ROUTES[data['intent']], '',
            f'![Bitbucket Pipelines 整体流程图]({chart})', '', f'[查看高清流程图]({chart})']


def first_reply(data, directory, gaps):
    """A local Markdown fragment. The agent adapts links to attachments on remote hosts."""
    def link(name):
        return quote((directory.resolve()/name).as_posix(), safe='/:')
    lines = []
    if gaps:
        info = warning(data, gaps)
        lines += [info['headline'] + info['impact'], '']
    lines += [f"[打开可填写的要素清单]({link('checklist.html')})", '',
              *overview(data, link(FLOW.name)), '']
    if any(row['owner']=='user' for row in gaps):
        lines.append('只需补充待核对的项目。可以先回传部分答案，不确定的地方我会指导你核实。')
    elif gaps:
        lines.append('提交号由我复核，你无需抄写。版本核实后再确认。')
    else:
        lines.append('内容无误，直接回复“清单没问题”即可，无需回传文件。')
    return '\n'.join(lines)


def markdown(doc):
    data = doc['data']
    gaps = missing(data)
    def cell(text):
        return html.escape(text).replace('|', '&#124;').replace('[','&#91;').replace(']','&#93;').replace('`','&#96;')
    body = ['# Bitbucket Pipelines 要素清单', '',
            f"{INTENTS[data['intent']]} · {KINDS[data['kind']]} · {doc['created']} · 单号 `{doc['id']}`", '']
    if doc['example']:
        body.extend(['> 演示数据。请按实际项目重新只读扫描和出单，不可用于开工。', ''])
    if gaps:
        report = warning(data,gaps)
        body += ['## 现在继续会在哪里受阻', '',
                 '**' + report['headline'] + '**', '', HOLD, '']
        if report['alternative']:
            body += [report['alternative'], '']
        body += ['| 待核对的要素 | 受影响的步骤 | 可能的后果 |', '| --- | --- | --- |']
        for r in sorted(gaps, key=lambda item: item['priority']):
            body.append(f"| {r['title']} | {r['stage']} | {r['impact']} |")
        body += ['', '**先补这一项**　' + report['resume'], '', '## 预填清单', '']
    body += [*overview(data, FLOW.name), '']
    user_gaps = sum(r['owner'] == 'user' for r in gaps)
    body += [f'共 {len(gaps)} 项待核对，其中 {user_gaps} 项需要你补充。可直接在对话里回复。提交号由 Agent 复读，无需抄写。'
             if gaps else '**内容已齐。** 核对后直接回复“清单没问题”，无需填表或回传文件。发现差异只需指出相应行。', '',
             '只给脱敏状态和别名。不要提供密码、私钥、令牌、变量值或整段日志。清单确认只针对所列任务，不能扩大操作权限。','',
             '| 字段 | 要素 | 已知内容 | 依据或建议 | 状态 | 补充或更正 |',
             '| --- | --- | --- | --- | --- | --- |']
    last = None
    ordered = rows(data)
    if split(data):
        ordered.sort(key=lambda r:list(parts.GROUPS).index(r['group']))
        ordered = [r for r in ordered if r['active'] or not data['fields'][r['when'][0]][0]]
    for r in ordered:
        if split(data) and r['group'] != last:
            last = r['group']
            body.append('| **' + parts.GROUPS[last] + '** | | | | | |')
        value = MODES.get(r['value'], '') if r['id'] == 'operator' else parts.display(r['id'],r['value'])
        state = r['gap'] or ('建议' if r['source'].startswith('建议') else '请核对')
        hint = 'Agent 复读' if r['owner'] == 'agent' else ''
        if split(data):
            if not r.get('active',True):
                state = '仅 SSH' if r['when']==parts.SSH else '仅接管旧站'
            elif not value and not r['gap'] and r.get('optional'):
                state = '选填'
            if r['id']=='operator':
                hint=' / '.join(MODES.values())
            elif r.get('choices'):
                hint=' / '.join(r['choices'].values())
            elif r.get('lookup'):
                hint='可请 Agent 只读核实'
        body.append('| ' + ' | '.join(map(cell, (r['id'], r['title'], value, r['source'], state, hint))) + ' |')
    if gaps:
        body += ['', '## 如何补齐', '']
        body += [f"- **{r['title']}**　{r['help']}" for r in gaps]
    if split(data):
        body += ['', '每项可单独回复。选填项留空不会授权。申请代查仅表示需要核实，Agent 须有对应只读权限。', '']
    return '\n'.join(body) + '\n'


def webpage(doc, image=None):
    data = doc['data']
    model = dict(id=doc['id'], intent=INTENTS[data['intent']], kind=KINDS[data['kind']], created=doc['created'],
                 rows=rows(data), example=doc['example'], modes=MODES, options=options(data),
                 split=split(data), groups=parts.GROUPS, defer=parts.DEFER, permissions=parts.PERMISSION,
                 hold=HOLD, draftOption=DRAFT_OPTION, ciOption=CI_OPTION)
    raw = json.dumps(model, ensure_ascii=False).replace('&', r'\u0026').replace('<', r'\u003c').replace('>', r'\u003e')
    png = base64.b64encode(image if image is not None else flow_bytes()).decode('ascii')
    return (TEMPLATE.read_text(encoding='utf8').replace('@@FLOW_IMAGE@@', png)
            .replace('@@POSITION@@', html.escape(POSITION)).replace('@@ROUTE@@', html.escape(ROUTES[data['intent']]))
            .replace('@@MODEL@@', raw))


def save(doc, dest):
    image = flow_bytes()
    output = {'issued.json': json.dumps(doc, ensure_ascii=False, indent=2) + '\n',
              'checklist.md': markdown(doc), 'checklist.html': webpage(doc, image)}
    resolved = dest.resolve()
    require(not any((parent/'.git').exists() for parent in (resolved, *resolved.parents)),
            '首轮清单必须放在仓库外。请选择新的交付目录，或在回复中提供可复制的表格。')
    dest.mkdir(parents=True, exist_ok=False)
    (dest/FLOW.name).write_bytes(image)
    for name, value in output.items():
        (dest / name).write_text(value, encoding='utf8', newline='\n')


def unique(items):
    obj = {}
    for key, value in items:
        require(key not in obj, '发现重复字段')
        obj[key] = value
    return obj


def read(path):
    require(path.is_file() and path.stat().st_size <= 256000, '需要不大于 256 KB 的 JSON 文件')
    return json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=unique)


def add_review(parser):
    parser.add_argument('--issued', type=Path, help='本次原单 issued.json')
    parser.add_argument('--current', type=Path, help='Agent 重新只读核对后的事实表')
    parser.add_argument('--answers', type=Path, help='用户补充的字段，可选')
    parser.add_argument('--handoff', type=Path, help='配置并发布时，仅用于核对本次已授权的唯一配置提交')
    parser.add_argument('--confirmed', action='store_true', help='仅记录用户在交单后新一轮明确核对通过的事实，不授予权限')


def evaluate(args, intent=None, operator=None):
    handoff = getattr(args, 'handoff', None)
    if handoff and intent:
        require(intent==parts.DUAL and args.phase=='release', '交接记录只用于配置并发布的 release 阶段')
    if not args.issued and not args.current and not args.answers and not args.confirmed and not handoff:
        return dict(state='issue_and_stop', stop=True, instruction='只读扫描项目和 Bitbucket，交付可填写要素清单，在回复中展示整体流程图后结束首轮。')
    require(args.issued and args.current, '确认前需要原单和重新核对的事实表')
    doc, current = read(args.issued), clean(read(args.current))
    result = review(doc, current, read(args.answers) if args.answers else None, args.confirmed,
                    read(handoff) if handoff else None)
    if intent and (intent != current['intent'] or operator != current['fields'].get('operator', [''])[0]):
        hint = result['instruction'] if result.get('warning') else ''
        result.update(stop=True, state='scope_mismatch', instruction=hint + '复核任务和操作方式，禁止扩大范围。')
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='action', required=True)
    fields = sub.add_parser('fields', help='打印需要的脱敏字段结构。每项为 [内容, 依据]')
    fields.add_argument('intent', choices=INTENTS)
    fields.add_argument('kind', choices=KINDS)
    fields.add_argument('--legacy', action='store_true', help='仅用于继续使用旧版整行清单')
    fields.add_argument('--guide', action='store_true', help='查看分项标签、选项、示例和条件，输出仅供阅读')
    first = sub.add_parser('issue', help='仅在仓库外新目录交单，首轮到此结束')
    first.add_argument('facts', type=Path)
    first.add_argument('directory', type=Path)
    add_review(sub.add_parser('review', help='收到用户下一条回复后核对原单和当前状态'))
    args = p.parse_args()
    if args.action == 'fields':
        print('Agent 填写 [内容, 依据]。operator 只填 user（手操）、step（逐项代办）、agent（全包）或空串。', file=sys.stderr)
        facts = dict(intent=args.intent, kind=args.kind, fields={})
        if not args.legacy:
            facts['layout'] = LAYOUT
        output = clean(facts)
        if args.guide:
            output = {r['id']:dict(title=r['title'], help=r['help'], choices=MODES if r['id']=='operator' else r.get('choices',{}),
                                  optional=r.get('optional', False), when=r.get('when')) for r in rows(output)}
    elif args.action == 'issue':
        doc = issue(read(args.facts))
        save(doc, args.directory)
        gaps = missing(doc['data'])
        output = dict(state='needs_input' if gaps else 'await_confirmation', stop=True, id=doc['id'],
                      missing=gaps, instruction=ISSUE_STOP,
                      reply_markdown=first_reply(doc['data'], args.directory, gaps))
        if split(doc['data']):
            output['counts'] = dict(visible=sum(r['active'] for r in rows(doc['data'])),
                                    user=sum(r['owner']=='user' for r in gaps), agent=sum(r['owner']=='agent' for r in gaps))
        if gaps:
            report = warning(doc['data'],gaps)
            output['warning'] = report
            output['instruction'] = ('先在回复正文列明影响。' + report['headline'] + report['impact'] +
                                     HOLD + report['alternative'] + ISSUE_STOP)
    else:
        output = evaluate(args)
    print(json.dumps(output, ensure_ascii=False, indent=2))
    if args.action == 'review' and output['stop']:
        sys.exit(2)


def utf8_streams():
    # Piped stderr can still use a legacy Windows code page when stdout is UTF-8.
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,'reconfigure'):
            stream.reconfigure(encoding='utf-8')


if __name__ == '__main__':
    utf8_streams()
    try:
        main()
    except (UnicodeError, OSError, json.JSONDecodeError, RecursionError):
        sys.exit('无法读取或保存清单。检查新目录、UTF-8 和 JSON 格式，不输出原始内容。')
    except ValueError as error:
        sys.exit(str(error))
