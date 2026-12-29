import { readFileSync } from 'node:fs'
import { isDeepStrictEqual } from 'node:util'
import { readStatus } from './status-reader.mjs'

const sha = x => typeof x === 'string' && /^[0-9a-f]{40}$/.test(x)
const digest = x => typeof x === 'string' && /^[0-9a-f]{64}$/.test(x)
const number = x => typeof x === 'string' && /^[1-9]\d{0,15}$/.test(x)
const guard = (ok, error) => { if (!ok) throw Error(error) }
const conflict = 'BASELINE_MISMATCH 服务器与 Git 验收记录冲突。先核对回执和站点，禁止重发。'
const evidence = 'STATUS_INVALID 缺少完整的可信验收记录，无法推断首发。'

export function validateStatus(row, cfg, now = Math.floor(Date.now() / 1000)) {
    guard(row?.protocol === 2 && cfg.protocol === 2 && digest(cfg.contract) &&
        ['repository','branch','scope','environment','contract'].every(k => cfg[k] && row[k] === cfg[k]),
    'PROTOCOL_MISMATCH 核对目标、协议版本和两端策略摘要，先完成升级。')
    guard(Number.isSafeInteger(row.checked_at) && row.checked_at <= now && now - row.checked_at <= 300,
        'STATUS_STALE 验收状态已过期或时间异常，请刷新服务端只读核对结果。')
    guard(row.state !== 'pending', 'RECOVERY_PENDING 上次事务尚未恢复，禁止并发发布。')
    guard(row.state !== 'drift', 'LIVE_DRIFT 线上内容偏离验收记录，请核对站点。')
    guard(!Object.hasOwn(row, 'pending') && !Object.hasOwn(row, 'drift') &&
        digest(row.tree) && Number.isSafeInteger(row.history), evidence)
    if (row.state === 'bootstrap') {
        guard(row.initialized === true && row.history === 0 && row.build === '0' && row.commit === 'bootstrap' &&
            ['marker','base','run','digest','success'].every(k => !Object.hasOwn(row, k)), evidence)
    } else {
        guard(row.state === 'accepted' && !Object.hasOwn(row, 'initialized') && number(row.build) && sha(row.commit) &&
            row.success === true && digest(row.digest) && typeof row.run === 'string' &&
            /^\{[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}\}$/i.test(row.run) &&
            ((row.history === 1 && row.marker === '0' && row.base === 'bootstrap') ||
             (row.history > 1 && number(row.marker) && BigInt(row.marker) < BigInt(row.build) && sha(row.base))), evidence)
    }
    const { checked_at, ...fixed } = row
    return fixed
}

// A preview can consume a local copy, never a publishing run. All live reads use a fixed endpoint.
export function reconcile(cfg, args, target, git) {
    const preview = Boolean(args.preview)
    const local = Boolean(args.snapshot)
    guard(!local || preview, '离线快照只能用于预演')
    const ref = 'refs/heads/' + cfg.branch
    const prefix = 'refs/tags/deploy/' + cfg.scope + '/'
    const build = process.env.BITBUCKET_BUILD_NUMBER
    guard(preview || number(build), '无效构建号')
    const read = () => validateStatus(local ? JSON.parse(readFileSync(args.snapshot, 'utf8')) : readStatus(), cfg)
    const refs = () => {
        const text = local ? git('for-each-ref', '--format=%(objectname)%09%(refname)', ref, prefix) :
            git('ls-remote', '--refs', 'origin', ref, prefix + '*')
        let head, base = 'bootstrap', marker = '0'
        for (const line of text.trim().split('\n')) {
            const [hash, name, extra] = line.trim().split('\t')
            guard(sha(hash) && name && !extra, conflict)
            if (name === ref) { head = hash; continue }
            const n = name.slice(prefix.length)
            guard(name.startsWith(prefix) && number(n), conflict)
            if (BigInt(n) > BigInt(marker)) { marker = n; base = hash }
        }
        guard(head === target, 'STALE_COMMIT 分支已变化。请在最新提交重新预演。')
        return { marker, base }
    }
    const before = read()
    const previous = refs()
    const { build: marker, commit: base } = before
    const current = { marker, base }
    guard(preview || BigInt(marker) < BigInt(build), 'STALE_BUILD 该运行已过期或已验收。')
    const first = before.state === 'bootstrap'
    const missing = !isDeepStrictEqual(previous, current)
    if (missing) {
        guard(!first && previous.marker === before.marker && previous.base === before.base, conflict)
        guard(args['check-base'] === undefined, conflict)
        console.log('TAG_MISSING 仅缺少已验收的直接后继标签 ' + prefix + marker +
            (preview ? '，预演只报告，不补写。' : '，将在核实后补登记。'))
    }
    function stable(expected) {
        guard(isDeepStrictEqual(read(), before) && isDeepStrictEqual(refs(), expected), conflict)
    }
    function confirm() {
        stable(previous)
        if (missing && !preview) {
            // No force refspec. A concurrent, conflicting creation must fail or match the same SHA.
            try {
                git('push', '--no-follow-tags', 'origin', base + ':' + prefix + marker)
            } catch {
                throw Error('TAG_WRITE_FAILED 补登记失败。先核对远端标签权限与回执。')
            }
            stable(current)
            console.log('TAG_REPAIRED 仅补登记已验收版本，未重复切换。')
        }
    }
    return { ...current, first, missing, tree: before.tree, confirm }
}
