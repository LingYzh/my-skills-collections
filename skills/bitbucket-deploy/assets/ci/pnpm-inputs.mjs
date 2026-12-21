// Optional adapter for a single pnpm v9 importer. Only opt in after auditing the build.
import { createRequire } from 'node:module'
import { isDeepStrictEqual as equal } from 'node:util'

export function affectsBuild(read, base, target, files, tools) {
    const withoutTools = (deps = {}) => Object.fromEntries(Object.entries(deps).filter(([name]) => !tools.includes(name)))
    function manifest(ref) {
        const pkg = JSON.parse(read(ref, 'package.json'))
        pkg.devDependencies = withoutTools(pkg.devDependencies)
        pkg.scripts ??= {}
        for (const name of Object.keys(pkg.scripts)) {
            if (/^(lint(:.*)?|test:lint)$/.test(name)) delete pkg.scripts[name]
        }
        return pkg
    }
    if (!equal(manifest(base), manifest(target))) return true
    if (!files.includes('pnpm-lock.yaml')) return false
    const { parse } = createRequire(import.meta.url)('yaml')
    function closure(ref) {
        const { importers, packages, snapshots, ...settings } = parse(read(ref, 'pnpm-lock.yaml'))
        if (settings.lockfileVersion !== '9.0' || !equal(Object.keys(importers), ['.']) || !packages || !snapshots) {
            throw new Error('Expected a single pnpm v9 importer with package snapshots')
        }
        const root = importers['.']
        root.devDependencies = withoutTools(root.devDependencies)
        const graph = new Map()
        function visit(name, version) {
            const id = name + '@' + version
            const key = Object.hasOwn(snapshots, id) ? id : version
            if (graph.has(key)) return
            const pkg = packages[key.split('(')[0]]
            const entry = snapshots[key]
            if (!pkg?.resolution || !entry) throw new Error('Unsupported or missing snapshot for ' + name)
            graph.set(key, [pkg, entry])
            for (const section of ['dependencies', 'optionalDependencies']) {
                for (const [dep, value] of Object.entries(entry[section] ?? {})) visit(dep, value)
            }
        }
        for (const section of ['dependencies', 'devDependencies', 'optionalDependencies']) {
            for (const [name, dep] of Object.entries(root[section] ?? {})) visit(name, dep.version)
        }
        return { settings, root, graph }
    }
    return !equal(closure(base), closure(target))
}
