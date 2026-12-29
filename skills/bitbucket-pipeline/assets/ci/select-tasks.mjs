// Only emit a decision for each static step. No project commands or credentials here.
import { execFileSync } from 'node:child_process'
import { appendFileSync, readFileSync } from 'node:fs'

function check(value, message) {
    if (!value) throw new Error(message)
}
const [file, route] = process.argv.slice(2)
check(['push', 'select', 'release', 'prepare'].includes(route), '任务入口无效')
const plan = JSON.parse(readFileSync(file, 'utf8'))
const tasks = new Map()
const decisions = new Map()
let checks
async function reusable(id) {
    const r = plan.reuse
    check(route === 'release' && r?.rules?.[id] && ['lint', 'unit'].includes(id) &&
        tasks.get(id).mode !== 'required' && (tasks.get(id).push ?? (tasks.get(id).mode === 'on')),
    '本任务不允许复用，请重新执行')
    if (process.env.RUN_DEPLOY !== 'run') return false
    if (!checks) {
        try {
            const { readStatus } = await import('./status-reader.mjs')
            checks = readStatus('checks.json')
        } catch { checks = {} }
    }
    const now = Math.floor(Date.now() / 1000)
    return ['scope','repository','branch','environment','contract'].every(k => checks?.[k] && checks[k] === r[k]) &&
        r.repository === process.env.BITBUCKET_REPO_FULL_NAME && r.branch === process.env.BITBUCKET_BRANCH &&
        /^[a-f0-9]{40}$/.test(checks.commit) && checks.commit === process.env.BITBUCKET_COMMIT &&
        Number.isSafeInteger(checks.checked_at) && checks.checked_at <= now && now - checks.checked_at <= 300 &&
        checks.event === 'PUSH' && checks.result === 'SUCCESSFUL' && checks.rules?.[id] === r.rules[id]
}
const variable = id => id.toUpperCase().replaceAll('-', '_')
for (const { id, mode, needs, push } of plan.tasks) {
    check(typeof id === 'string' && /^[a-z][a-z0-9-]{0,29}$/.test(id) &&
        !['ci', 'deploy', 'all'].includes(id) && !tasks.has(id), '任务 ID 重复或不合法')
    check(['on', 'off', 'required'].includes(mode) && Array.isArray(needs) &&
        needs.every(key => tasks.has(key)), '任务依赖无效，请核对前置任务')
    check(push === undefined || (typeof push === 'boolean' && ['lint', 'unit'].includes(id) &&
        (mode !== 'required' || push)), '推送设置无效，必跑任务不能关闭')
    tasks.set(id, { mode, needs, push })
}
check((tasks.size || route === 'release') && typeof plan.deploy === 'boolean' && (route !== 'release' || plan.deploy), '任务清单与运行入口不匹配')
if (plan.deploy && route === 'release') tasks.set('deploy', { mode: 'on', needs: [] })
for (const [id, { mode, push }] of tasks) decisions.set(id, route === 'push' ? push ?? (mode !== 'off') : mode !== 'off')

if (route === 'push') {
    const git = (...args) => execFileSync('git', args, { encoding: 'utf8' })
    const sha = process.env.BITBUCKET_COMMIT
    check(/^[0-9a-f]{40}$/.test(sha) && git('rev-parse', 'HEAD').trim() === sha, '提交已变化，请核对运行版本')
    const title = git('log', '-1', '--format=%B', sha, '--').split(/\r?\n/, 1)[0]
    const pattern = /\[(only|skip|run) ([a-z][a-z0-9-]*(?:,[a-z][a-z0-9-]*)*)\]/g
    const directives = Array.from(title.matchAll(pattern))
    check(!/\[\s*(?:only|run|skip)\b/i.test(title.replace(pattern, '')), '任务选择格式不正确')
    const seen = new Set()
    for (const [, verb, names] of directives) {
        if (verb === 'only') {
            check(directives.length === 1, '只允许单独使用一个 [only ...] 指令')
            for (const [id, task] of tasks) decisions.set(id, task.mode === 'required')
        }
        for (const id of names.split(',')) {
            check(tasks.has(id) && !seen.has(id), '任务不存在或重复')
            check(verb !== 'skip' || tasks.get(id).mode !== 'required', '禁止跳过必跑任务')
            seen.add(id)
            decisions.set(id, verb !== 'skip')
        }
    }
} else {
    for (const [id, task] of tasks) {
        if (task.mode === 'required') continue
        const input = process.env['RUN_' + variable(id)]
        if (input === 'reuse') {
            const reuse = await reusable(id)
            console.log(id + (reuse ? ' 已核对同一提交与检查规则，复用成功记录。' : ' 未确认可复用记录，重新执行。'))
            decisions.set(id, !reuse)
            continue
        }
        check(['run', 'skip'].includes(input), '选项缺少或不合法，请检查任务 ' + id)
        decisions.set(id, input === 'run')
    }
}
for (const [id, task] of tasks) {
    if (decisions.get(id)) {
        for (const need of task.needs) check(decisions.get(need), id + ' 需要先启用 ' + need)
    }
}
const output = []
for (const [id, enabled] of decisions) {
    const result = enabled ? 'run' : 'skip'
    console.log(id + ' -> ' + result + ' (' + route + ')')
    if (tasks.get(id).mode !== 'required') output.push('BB_DO_' + variable(id) + '=' + result)
}
if (output.length) appendFileSync(process.env.BITBUCKET_PIPELINES_VARIABLES_PATH, output.join('\n') + '\n')
