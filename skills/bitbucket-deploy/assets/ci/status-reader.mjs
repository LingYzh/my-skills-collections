// Read one file from a server-owned, read-only SFTP status directory. No upload or API credentials.
import { execFileSync } from 'node:child_process'
import { mkdtempSync, writeFileSync, readFileSync, rmSync, statSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

export function readStatus(file = 'accepted.json') {
    const { STATUS_HOST: host, STATUS_PORT: port = '22', STATUS_USER: user,
        STATUS_KEY_B64: key, STATUS_KNOWN_HOSTS: hosts } = process.env
    if (!['accepted.json', 'checks.json'].includes(file) || !/^[A-Za-z0-9][A-Za-z0-9.-]*$/.test(host ?? '') ||
        !/^[a-z_][a-z0-9_-]*$/.test(user ?? '') || !/^[1-9]\d{0,4}$/.test(port) || Number(port) > 65535 ||
        !key || !hosts?.trim()) throw Error('STATUS_UNAVAILABLE 缺少只读状态账号或可信主机配置，停止判断。')
    const cwd = mkdtempSync(join(tmpdir(), 'bb-status-'))
    try {
        writeFileSync(join(cwd, 'key'), Buffer.from(key, 'base64'), { mode: 0o600 })
        writeFileSync(join(cwd, 'hosts'), hosts.trim() + '\n', { mode: 0o600 })
        execFileSync('sftp', ['-q', '-F', '/dev/null', '-i', 'key', '-b', '-', '-P', port,
            '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=12',
            '-o', 'StrictHostKeyChecking=yes', '-o', 'GlobalKnownHostsFile=/dev/null',
            '-o', 'UserKnownHostsFile=hosts', user + '@' + host],
        { cwd, input: 'get /status/' + file + ' record\n', timeout: 30000, stdio: ['pipe', 'ignore', 'pipe'] })
        const dest = join(cwd, 'record')
        if (statSync(dest).size > 65536) throw Error('oversized record')
        return JSON.parse(readFileSync(dest, 'utf8'))
    } catch {
        throw Error('STATUS_UNAVAILABLE 读取只读状态失败。检查状态导出、专用账号和主机指纹，禁止改用旧标签猜测。')
    } finally {
        rmSync(cwd, { recursive: true, force: true })
    }
}
