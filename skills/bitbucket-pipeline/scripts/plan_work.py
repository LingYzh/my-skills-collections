"""Offline intent & side-effect checklist. Never connects, edits, authorizes or executes a task."""
import argparse
import json
import sys

sys.dont_write_bytecode = True
import intake
import intake_parts as parts

# Outcomes are independent of permission. "configure" includes the real route even if it stays a draft.
OUTCOMES = {
    'diagnose': ['运行编号与提交', '第一处失败的日志', '后续步骤状态', '部署记录与线上影响', '建议操作'],
    'ci': ['实际触发与任务', '只读 lint 与真实单测', '失败阻断与跳过样例', '参数与使用方法'],
    'draft': ['配置草稿', '尚缺的条件', '本地验证', '交接与恢复办法'],
    'configure': ['中文手动发布入口', '独立只读预演', '环境与服务端协议', '切换、回滚与恢复', '隔离故障测试', '参数与验收证据'],
    'preview': ['已验收版本', '目标提交', '净变化与模式', '预计动作或阻塞原因', '未执行发布'],
    'release': ['明确的本次发布授权', '最新提交与目标', '预演及必跑检查', '部署记录、回执、基准及在线版本'],
}
BOUNDARY = {
    'diagnose': (), 'preview': (), 'draft': (),
    'ci': ('commit', 'push', 'platform', 'checks'),
    'configure': ('commit', 'push', 'platform', 'server', 'checks', 'build'),
    'release': ('publish',)
}
OUTCOMES[parts.DUAL] = OUTCOMES['configure'] + OUTCOMES['release']
LABEL = {
    'local': '修改本地仓库', 'inspect': '只读检查目标主机', 'rollback':'发布失败时回退',
    'commit': '提交', 'push': '推送', 'platform': '变更平台设置', 'server': '更新服务端配置',
    'checks': '运行云端检查', 'build': '云端仅构建', 'publish': '启动本次发布',
    'stage': '独立上传候选包', 'cleanup': '清理历史文件', 'retry': '重跑', 'approve': '代审批',
}


def plan(intent, granted=(), operator='unknown', review=None, phase=None):
    if phase is not None and (intent != parts.DUAL or phase not in ('configure','release')):
        raise ValueError('只有配置并发布的清单可以区分 configure 和 release 阶段')
    stage = phase or intent
    combined = intent == parts.DUAL
    choose_phase = combined and not phase
    scoped = review is not None and 'permissions' in review
    permitted = set() if choose_phase else set(parts.SCOPES[stage] if scoped and stage in parts.SCOPES else BOUNDARY[stage])
    granted = set(granted)
    if not granted <= LABEL.keys():
        raise ValueError('未知操作')
    if operator not in ('unknown', 'user', 'step', 'agent'):
        raise ValueError('未知操作方式')
    readonly = intent in ('diagnose', 'preview')
    gate = {'state':'read_only', 'stop':False} if readonly else review or {
        'state':'issue_and_stop', 'stop':True, 'instruction':'只读扫描项目和 Bitbucket。' + intake.ISSUE_STOP}
    waiting = not readonly and (gate.get('state') != 'ready' or gate.get('stop') is not False)
    allowed = set() if waiting else permitted & granted
    blocked = set()
    if scoped or combined:
        # The form limits what can be allowed. It never supplies --allow on its own.
        confirmed = {k for k,v in gate.get('permissions',{}).items() if v=='allow'}
        blocked = allowed - confirmed
        allowed &= confirmed
        if 'publish' not in allowed:
            allowed.discard('rollback')
    if operator in ('unknown', 'user'):
        allowed = set()
    def names(keys):
        return [v for k, v in LABEL.items() if k in keys]
    handoff = ['可填写的要素清单', '缺项收集指导或一句话核对提示']
    if gate.get('state') == 'issue_and_stop':
        handoff.insert(1, '首轮回复内嵌整体流程图，标明当前位置和适用路径，并附原图链接')
    if waiting and gate.get('warning'):
        handoff.insert(0, '在回复正文说明先卡在哪一步、每项后果、当前能做什么和补齐办法')
    state = ('waiting' if waiting else 'choose_phase' if choose_phase else 'read_only' if readonly else
             'user' if operator=='user' else 'no_actions' if not allowed else
             'confirm_each' if operator=='step' else 'eligible_after_checks')
    return {
        'intent': intent, 'phase': phase, 'operator': operator, 'action_state':state,
        'blocked_by_form': names(blocked),
        'intake': gate,
        'deliver': handoff if waiting else OUTCOMES[stage],
        'read_only': readonly or waiting or choose_phase or not (allowed - {'inspect'}),
        'in_scope': [] if waiting else names(permitted),
        'eligible_after_checks': names(allowed if operator == 'agent' else set()),
        'confirm_each': names(allowed if operator == 'step' else set()),
        'not_authorized': names(permitted - allowed),
        'forbidden': names(LABEL.keys() - permitted),
        'ignored_out_of_scope': names(granted - permitted),
        'stop': gate['instruction'] if waiting else '在同一原单上指定 --phase configure 或 --phase release。两阶段分别核对权限。' if choose_phase else {
            'diagnose': '说明根因及影响后停止。不要重跑。',
            'ci': '验证检查入口后停止。不要接入部署环境。',
            'draft': '只在新目录产出草稿，保留现状。',
            'configure': '完整配置含正式入口。到隔离验证或已授权的预检、仅构建为止，不传应用包、不切站。',
            'preview': '只读取证据。不得修复标签、登记部署或执行发布。',
            'release': '有明确本次授权且通过校验才启动一次。结果不明先对账，禁止盲重试。'
        }[stage],
        'note': '清单或参数均不授予操作权限。交单后须结束首轮，用户在后续消息中核对通过才按范围继续。'
    }


if __name__ == '__main__':
    intake.utf8_streams()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('intent', choices=OUTCOMES)
    parser.add_argument('--phase', choices=('configure','release'), help='配置并发布的一次回填，分两阶段核对')
    parser.add_argument('--operator', choices=('unknown', 'user', 'step', 'agent'), default='unknown')
    parser.add_argument('--allow', action='append', choices=LABEL, default=[], help='已获授权的单项，可重复')
    intake.add_review(parser)
    a = parser.parse_args()
    try:
        gate = None if a.intent in ('diagnose', 'preview') else intake.evaluate(a, a.intent, a.operator)
        print(json.dumps(plan(a.intent, a.allow, a.operator, gate, a.phase), ensure_ascii=False, indent=2))
    except (UnicodeError, OSError, json.JSONDecodeError, RecursionError):
        parser.error('清单读取失败，停止。请检查 UTF-8、文件和 JSON 格式。')
    except ValueError as error:
        parser.error(str(error))
