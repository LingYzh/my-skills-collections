// Node 22 + Git. Run at the repository root on a trusted checkout. Never writes refs.
import { execFileSync } from 'node:child_process'
import { appendFileSync, readFileSync } from 'node:fs'
import { parseArgs } from 'node:util'

function check(ok, message) {
    if (!ok) throw new Error(message)
}
const { values: args } = parseArgs({ options: {
    config: { type: 'string' }, base: { type: 'string' }, tags: { type: 'string' },
    prefix: { type: 'string', default: 'BUILD' }, 'check-base': { type: 'string' },
    deploy: { type: 'string' }, 'check-marker': { type: 'string' }
} })
const git = (...params) => execFileSync('git', params, {
    encoding: 'utf8', maxBuffer: 32 * 1024 * 1024, stdio: ['ignore', 'pipe', 'inherit']
})
const sha = value => /^[a-f0-9]{40}$/.test(value)
const target = process.env.BITBUCKET_COMMIT
check(sha(target) && git('rev-parse', 'HEAD').trim() === target, 'Unexpected checkout')
check(Boolean(args.base) !== Boolean(args.tags), 'Supply exactly one of --base and --tags')
check(/^[A-Z][A-Z0-9_]*$/.test(args.prefix), 'Invalid output prefix')

let marker
const deployment = args.deploy !== undefined
let settings
if (deployment) {
    check(args.tags && ['manual', 'auto'].includes(args.deploy), 'Release mode requires a verified tag scope')
    settings = JSON.parse(readFileSync(args.config, 'utf8'))
    check(settings.repository && settings.repository === process.env.BITBUCKET_REPO_FULL_NAME &&
        settings.branch && settings.branch === process.env.BITBUCKET_BRANCH && settings.scope === args.tags,
        'Wrong release repository, branch or scope')
}
function latestVerified(scope) {
    const branch = process.env.BITBUCKET_BRANCH
    const build = process.env.BITBUCKET_BUILD_NUMBER
    check(/^[a-z][a-z0-9-]*$/.test(scope) && branch && /^[1-9]\d*$/.test(build), 'Bad scope, branch or build')
    const head = 'refs/heads/' + branch
    git('check-ref-format', head)
    const prefix = 'refs/tags/deploy/' + scope + '/'
    const refs = git('ls-remote', '--refs', 'origin', head, prefix + '*').trim().split('\n')
    let tip, base, latest = 0n
    for (const line of refs) {
        const [hash, ref] = line.split('\t')
        check(sha(hash) && ref, 'Missing or invalid remote ref')
        if (ref === head) {
            tip = hash
            continue
        }
        const number = ref.slice(prefix.length)
        check(ref.startsWith(prefix) && /^[1-9]\d*$/.test(number), 'Invalid deployment tag')
        if (BigInt(number) > latest) {
            latest = BigInt(number)
            base = hash
        }
    }
    check(tip === target && base && latest <= BigInt(build), 'Stale run or missing verified baseline')
    check(latest !== BigInt(build) || base === target, 'Build number already used')
    if (deployment) check(latest < BigInt(build), 'Build already released')
    marker = String(latest)
    return base
}

const base = args.tags ? latestVerified(args.tags) : args.base
check(sha(base), 'Expected full baseline commit hash')
if (args['check-base'] !== undefined) {
    check(args.tags && args['check-base'] === base && (base !== target || args.deploy === 'manual'),
        'Baseline changed or already deployed')
    if (deployment) check(args['check-marker'] === marker, 'Release marker changed')
    console.log('Deployment baseline and branch head confirmed')
    process.exit(0)
}
function emit(action, reason) {
    console.log(args.prefix + ' decision: ' + action + ' (' + base + ' -> ' + target + ') ' + reason)
    appendFileSync(process.env.BITBUCKET_PIPELINES_VARIABLES_PATH,
        args.prefix + '_ACTION=' + action + '\n' + args.prefix + '_BASE=' + base + '\n' +
        (deployment ? args.prefix + '_MARKER=' + marker + '\n' : ''))
}
if (args.deploy === 'manual') {
    emit('run', 'manual full release')
    process.exit(0)
}
if (args.deploy === 'auto' && git('log', '-1', '--format=%B', target, '--').split('\n', 1)[0].includes('[skip deploy]')) {
    emit('skip', 'explicit skip deploy')
    process.exit(0)
}
const config = deployment ? settings.changes : JSON.parse(readFileSync(args.config, 'utf8'))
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
try {
    git('cat-file', '-e', base)
} catch {
    git('fetch', '--no-tags', '--depth=1', 'origin', base)
}
check(git('cat-file', '-t', base).trim() === 'commit', 'Expected a commit or a lightweight tag')
const files = git('diff', '--no-ext-diff', '--ignore-submodules=none', '--no-renames', '--name-only', '-z', base, target, '--')
    .split('\0').filter(Boolean)
// Git reports a submodule pointer as "shared" even when the input is "shared/".
// Do not extend a directory exclusion to a same-named replacement file.
const matches = (file, paths = [], includeRoot = true) => paths.some(path => path.endsWith('/')
    ? file.startsWith(path) || (includeRoot && file === path.slice(0, -1))
    : file === path)
let changed = files.some(file => matches(file, config.always) ||
    ((all || matches(file, config.inputs)) && !matches(file, config.skip, false)))
const dependencies = config.pnpm9 ? ['package.json', 'pnpm-lock.yaml'] : config.dependencyFiles
if (!changed && dependencies && files.some(file => matches(file, dependencies))) {
    const { affectsBuild } = config.pnpm9 ? await import('./pnpm-inputs.mjs') : await import('./dependency-inputs.mjs')
    changed = await affectsBuild((ref, path) => git('show', ref + ':' + path), base, target, files, config.pnpm9)
    check(typeof changed === 'boolean', 'Dependency adapter must explicitly return true or false')
}
emit(changed ? 'run' : 'skip', 'net changes')
