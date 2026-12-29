// Pure CI uses --base. Only live hand-triggered deployment planning can repair an authenticated missing tag.
import { execFileSync } from 'node:child_process'
import { appendFileSync, readFileSync } from 'node:fs'
import { parseArgs } from 'node:util'

function check(ok, message) {
    if (!ok) throw new Error(message)
}

async function main() {
    const { values: args } = parseArgs({ options: {
        config: { type: 'string' }, base: { type: 'string' }, tags: { type: 'string' },
        prefix: { type: 'string', default: 'BUILD' }, 'check-base': { type: 'string' },
        deploy: { type: 'string' }, 'check-marker': { type: 'string' }, 'check-tree': { type: 'string' },
        snapshot: { type: 'string' }, preview: { type: 'boolean', default: false }
    } })
    check(args.snapshot === undefined || (args.preview && args.snapshot.trim() && !process.env.BITBUCKET_PIPELINE_UUID),
        'INVALID_MODE 快照只用于本地预演。')
    const git = (...params) => execFileSync('git', params, {
        encoding: 'utf8', maxBuffer: 32 * 1024 * 1024, stdio: ['ignore', 'pipe', 'pipe'],
        env: { ...process.env, GIT_NO_LAZY_FETCH: '1', GIT_OPTIONAL_LOCKS: '0' }
    })
    const sha = value => /^[a-f0-9]{40}$/.test(value)
    const checkout = git('rev-parse', 'HEAD').trim()
    const target = args.snapshot ? checkout : process.env.BITBUCKET_COMMIT
    check(sha(target) && checkout === target, 'STALE_COMMIT 检出提交与目标不同。')
    check(/^[A-Z][A-Z0-9_]*$/.test(args.prefix), 'Invalid output prefix')
    const deployment = args.tags !== undefined
    check(deployment !== (args.base !== undefined), 'Supply one of --base or --tags')
    const settings = JSON.parse(readFileSync(args.config, 'utf8'))
    let state, base = args.base
    const recheck = ['check-base','check-marker','check-tree'].some(key => args[key] !== undefined)
    if (deployment) {
        check(['manual', 'smart'].includes(args.deploy) && !args.base && (!args.snapshot || args.preview) &&
            !(args.preview && recheck), 'INVALID_MODE 发布模式、预演或版本复检参数不正确。')
        check(settings.scope === args.tags && /^[a-z][a-z0-9-]*$/.test(args.tags) && settings.repository &&
            settings.branch && (args.snapshot || (settings.repository === process.env.BITBUCKET_REPO_FULL_NAME &&
                settings.branch === process.env.BITBUCKET_BRANCH)), 'WRONG_TARGET 仓库、分支或发布范围不符。')
        git('check-ref-format', 'refs/heads/' + settings.branch)
        const { reconcile } = await import('./release-state.mjs')
        state = reconcile(settings, args, target, git)
        base = state.base
        console.log((args.preview ? (args.snapshot ? '离线预演' : '只读预演') : '发布核对') + ' | ' +
            settings.repository + ' | ' + settings.branch + ' | ' + settings.environment + ' | ' +
            settings.scope + ' | 基准 ' + state.marker + ' / ' + base + ' | 目标 ' + target)
        if (recheck) {
            check(args['check-base'] === base && args['check-marker'] === state.marker &&
                args['check-tree'] === state.tree && (args.deploy === 'manual' || (!state.first && base !== target)),
            'BASELINE_MISMATCH 构建期间验收基准变化，禁止继续。')
            state.confirm()
            console.log('已复核站点、前序版本和分支。')
            return
        }
    } else {
        check(!args.preview && !args.snapshot && !recheck && !args.deploy && sha(base), 'Invalid CI base')
    }
    if (!state?.first) {
        try { git('cat-file', '-e', base + '^{commit}') }
        catch {
            check(!args.preview, 'PREVIEW_INCOMPLETE 只读预演缺少基准对象，请在完整检出中重试。')
            git('fetch', '--no-tags', '--depth=1', 'origin', base)
        }
        check(git('cat-file', '-t', base).trim() === 'commit', 'Expected a commit or a lightweight tag')
    }
    function emit(action, reason) {
        state?.confirm()
        const plan = state?.first ? 'manual' : args.deploy
        console.log(args.prefix + ' decision: ' + action + ' (' + base + ' -> ' + target + ') ' + reason)
        if (args.preview) {
            console.log('预演结束 | 预计' + (action === 'run' ? '构建并发布' : '跳过') +
                ' | 本次未上传、未写标签、未切换、未登记部署。')
            return
        }
        appendFileSync(process.env.BITBUCKET_PIPELINES_VARIABLES_PATH,
            args.prefix + '_ACTION=' + action + '\n' + args.prefix + '_BASE=' + base + '\n' +
            (state ? args.prefix + '_MARKER=' + state.marker + '\n' + args.prefix + '_PLAN=' + plan +
                '\n' + args.prefix + '_TREE=' + state.tree + '\n' : ''))
    }
    if (state?.first) return emit('run', 'FIRST_FULL 已核实首次接入，计划全量，回退点为接管时的旧版。保留所有发布前置检查。')
    if (args.deploy === 'manual' && !args.preview) return emit('run', 'FULL 已选择强制全量。')
    const config = deployment ? settings.changes : settings
    check(Object.keys(config).every(k => ['inputs', 'skip', 'always', 'pnpm9', 'dependencyFiles'].includes(k)), 'Unknown configuration key')
    const all = config.inputs === 'all'
    check(all || (Array.isArray(config.inputs) && config.inputs.length > 0), 'Define build inputs')
    for (const paths of [all ? undefined : config.inputs, config.skip, config.always, config.dependencyFiles]) {
        if (paths === undefined) continue
        check(Array.isArray(paths) && paths.every(path =>
            typeof path === 'string' && path.trim() === path && path && !path.startsWith('/') &&
            !/[\\*?[\]]/.test(path) && !/(^|\/)\.{1,2}(\/|$)|\/\//.test(path)
        ), 'Use literal repository paths, with trailing / for directories')
    }
    if (config.dependencyFiles !== undefined) {
        check(config.dependencyFiles.length > 0 && config.pnpm9 === undefined, 'Choose one dependency adapter')
    }
    if (config.pnpm9 !== undefined) {
        check(Array.isArray(config.pnpm9) && config.pnpm9.every(name => typeof name === 'string' && name),
            'pnpm9 must list audited lint-only development tools')
    }
    const files = git('diff', '--no-ext-diff', '--ignore-submodules=none', '--no-renames', '--name-only', '-z', base, target, '--')
        .split('\0').filter(Boolean)
    // Git reports a submodule pointer as "shared" even when the input is "shared/".
    // Do not extend a directory exclusion to a same-named replacement file.
    const matches = (file, paths = [], includeRoot = true) => paths.some(path => path.endsWith('/')
        ? file.startsWith(path) || (includeRoot && file === path.slice(0, -1))
        : file === path)
    const matched = files.filter(file => matches(file, config.always) ||
        ((all || matches(file, config.inputs)) && !matches(file, config.skip, false)))
    let changed = matched.length > 0
    const dependencies = config.pnpm9 ? ['package.json', 'pnpm-lock.yaml'] : config.dependencyFiles
    if (!changed && dependencies && files.some(file => matches(file, dependencies))) {
        const { affectsBuild } = config.pnpm9 ? await import('./pnpm-inputs.mjs') : await import('./dependency-inputs.mjs')
        changed = await affectsBuild((ref, path) => git('show', ref + ':' + path), base, target, files, config.pnpm9)
        check(typeof changed === 'boolean', 'Dependency adapter must explicitly return true or false')
    }

    if (args.preview) {
        console.log('回退点为已核实验收版本 ' + state.marker + ' / ' + base)
        console.log('净变化 ' + files.length + ' 个路径，直接命中 ' + matched.length + ' 个。')
        // Quote path data to keep it separate from log commands.
        for (const path of matched.slice(0, 12)) console.log('  文件 ' + JSON.stringify(path))
    }
    if (args.deploy === 'manual') return emit('run', 'FULL 已选择强制全量。')
    emit(changed ? 'run' : 'skip', changed ? (matched.length ? '检测到构建输入变化' : '构建依赖变化') : '构建输入无净变化')
}

main().catch(error => {
    const message = error.message || ''
    const safe = /^[A-Z_]+ /.test(message) ? message.split('\n')[0] :
        'PLAN_FAILED 核对 Git 引用、构建输入配置和锁文件解析器。未确认结果前不得发布。'
    console.error(safe)
    process.exitCode = 1
})
