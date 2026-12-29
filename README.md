# My Skills Collections

个人使用的 AI Agent Skills 收藏、镜像、定制与分发仓库。

根目录 `skills/` 既是 Skill 源码，也是 Codex / Claude Code 单 Skill 插件本体。每个 Skill 都可以从 marketplace 独立安装；GitHub Release 提供每个技能的通用 ZIP 和 Bitbucket Pipelines 完整离线套件。

> 本仓库不是各上游项目的官方镜像。Customized Skill 的行为可能与上游不同。

**Last status check:** 2026-09-04

## Skills

| Skill | 用途 | Local | Upstream | 同步状态 | 本地状态 |
| --- | --- | --- | --- | --- | --- |
| [`vue-best-practices`](./skills/vue-best-practices/) | Vue 3 / Composition API / uni-app Vue 开发实践 | **v18.6.0-personal.8** | **v18.0.0** | 🔵 **Customized** | ✅ **Active** |
| [`grilling`](./skills/grilling/) | 需求/方案压力测试与执行前高返工风险歧义澄清 | **v1.2.0-personal.3** | **unversioned @ 85f83d3** | 🔵 **Customized** | ✅ **Active** |
| [`powershell-windows-cli`](./skills/powershell-windows-cli/) | PowerShell / CMD 与 Windows 编码兼容、native CLI 使用规范 | **v1.2.0-personal.2** | **snapshot @ 90a5953** | 🔵 **Customized** | ✅ **Active** |
| [`bitbucket-deploy`](./skills/bitbucket-deploy/) | 单分支或多分支、多环境手动发布与 Linux 迁移 | **v1.8.1** | 自建 | Local only | Active |
| [`bitbucket-pipeline`](./skills/bitbucket-pipeline/) | 推送 lint 和单测、独立手动任务、项目参数交接 | **v1.8.1** | 自建 | Local only | Active |

[Bitbucket Pipelines 通用配置与部署 SOP](./docs/bitbucket-pipelines/Bitbucket%20Pipelines%20通用配置与部署%20SOP.md) 和[可填写要素清单](./skills/bitbucket-deploy/references/intake.md)说明先只读扫描、交单后结束首轮、缺项时说明受阻步骤和后果、资料齐全时一句话确认即可开工，以及三种操作方式、任务选择、旧站迁移、发布流程图、授权与回执约定。

## Installation

### Codex Plugin Marketplace

添加 marketplace：

```bash
codex plugin marketplace add LingYzh/my-skills-collections --ref master
```

按需安装单个 Skill 插件：

```bash
codex plugin add grilling@lingyzh-skills
codex plugin add vue-best-practices@lingyzh-skills
codex plugin add powershell-windows-cli@lingyzh-skills
codex plugin add bitbucket-deploy@lingyzh-skills
codex plugin add bitbucket-pipeline@lingyzh-skills
```

### Claude Code Plugin Marketplace

添加 marketplace：

```bash
claude plugin marketplace add LingYzh/my-skills-collections@master
```

按需安装单个 Skill 插件：

```bash
claude plugin install grilling@lingyzh-skills
claude plugin install vue-best-practices@lingyzh-skills
claude plugin install powershell-windows-cli@lingyzh-skills
claude plugin install bitbucket-deploy@lingyzh-skills
claude plugin install bitbucket-pipeline@lingyzh-skills
```

Claude Code 交互界面也可使用：

```text
/plugin marketplace add LingYzh/my-skills-collections
/plugin install grilling@lingyzh-skills
/plugin install vue-best-practices@lingyzh-skills
/plugin install powershell-windows-cli@lingyzh-skills
/plugin install bitbucket-deploy@lingyzh-skills
/plugin install bitbucket-pipeline@lingyzh-skills
```

插件内 Skill 会使用宿主的 plugin namespace；启用哪个插件，就只引入对应 Skill。

### Generic Skill ZIP Releases

[最新 GitHub Release](https://github.com/LingYzh/my-skills-collections/releases/latest) 包含独立技能和 Bitbucket 套件。附件示例如下。

```text
grilling-1.2.0-personal.3.zip
vue-best-practices-18.6.0-personal.8.zip
powershell-windows-cli-1.2.0-personal.2.zip
bitbucket-deploy-1.8.1.zip
bitbucket-pipeline-1.8.1.zip
bitbucket-pipelines-complete-1.8.1.zip
bitbucket-pipelines-complete-1.8.1.zip.sha256
SHA256SUMS.txt
```

每个单技能 ZIP 会排除 `.codex-plugin/` 和 `.claude-plugin/`，ZIP 根目录直接是通用 Skill 内容：

```text
SKILL.md
agents/
references/
...
```

## Skill Details

### bitbucket-deploy 与 bitbucket-pipeline

[分项清单](skills/bitbucket-deploy/references/intake.md)按需展示仓库、权限、连接和验收。首轮只读核实，交付预填清单并在回复正文中同时展示[整体流程图](docs/bitbucket-pipelines/release-flow.png)。可以分批回填并在同一张清单恢复，纯 CI 不询问部署。配置并实际发布一次时，一张清单分两阶段核对，独立校验本次配置提交、目标与发布授权。

两种分支策略都默认只在推送时跑项目已确认的 lint 和单元测试。所有新环境默认从中文手动入口直接发布，可按目标选择名单、逐次批准或附加网页确认。参见 [项目参数与修改路径](skills/bitbucket-deploy/references/project-parameters.md)。用 `render_project.py` 和 `assets/project-single.json` 或 `assets/project-multi.json` 生成项目草稿，按实际项目调整后交付 `parameters.md`。

[无浏览器核对](skills/bitbucket-deploy/references/platform-access.md) 支持按需核对分支、托管公钥、主机和变量元数据。复读提交号由 Agent 完成。[Linux 接管手册](skills/bitbucket-deploy/references/linux-nginx.md) 覆盖共享路径辨别、安装核对、隔离交换及静态页面资源验收。

前者按目标环境为前端、Java、PHP 配齐手动发布、只读预演与故障恢复草稿，执行发布另需明确授权。后者面向通用 CI/CD，单独配置 lint 时不会要求部署凭据。两者共享相同的发布判断与授权规则。新目标默认手动启动、智能判断、直接发布，可信零历史首发自动全量。项目须接入真实的接收器、切换及健康检测。参阅 [范围示例](skills/bitbucket-deploy/references/decision-examples.md) 和 [协议 2 与恢复](skills/bitbucket-deploy/references/release-v2.md)。

首次使用可从 [准备与交接单](skills/bitbucket-deploy/assets/handover.md)、[Linux 站点接管](skills/bitbucket-deploy/references/linux-nginx.md) 和 [任务选择](skills/bitbucket-pipeline/references/task-selection.md) 开始。两项技能的 `scripts/task_matrix.py` 均可为自定义任务生成手动选择入口。

本地运行 `python -B scripts/test-bitbucket.py` 验证模板。需要 Python 3.10+、PyYAML、Git、Node 22 和 Bash。Windows 使用 Git Bash，服务端权限检查使用 Linux。测试仅使用临时仓库、模拟 API 和 SFTP，不访问部署环境。

### vue-best-practices

- **Local path:** [`skills/vue-best-practices/`](./skills/vue-best-practices/)
- **Upstream:** [`vuejs-ai/skills`](https://github.com/vuejs-ai/skills/tree/main/skills/vue-best-practices)
- **Local version:** `18.6.0-personal.8`
- **Based on upstream:** `18.0.0`
- **Sync state:** Customized
- **License:** MIT
- **Upstream baseline repository HEAD:** `c9d355ff23f654309dd02006be671859df0a134c`
- **Upstream baseline SKILL.md blob:** `feacd704fc48310744f8f8791e318343ea8ab1cb`
- **Upstream baseline references tree:** `d3f4b86fa1ad5a259e3a58dc6ed1fc0958ac7dd0`

主要个人化方向：JS/JSDoc/TS 按稳定度分层、4 格缩进、按任务加载 references、放松过度组件抽象、Axios/Pinia 白名单、request/API/UI 三层调用、异步 UI 锁以及 uni-app 平台兼容规则。

### grilling

- **Local path:** [`skills/grilling/`](./skills/grilling/)
- **Upstream:** [`mattpocock/skills`](https://github.com/mattpocock/skills/tree/main/skills/productivity/grilling)
- **Local version:** `1.2.0-personal.3`
- **Upstream version:** unversioned
- **Sync state:** Customized
- **License:** MIT
- **Upstream baseline commit:** `85f83d3fde1d3a90d5c9a657f6998c79a6c37308`
- **Upstream baseline SKILL.md blob:** `8ca78c6d8f901aab0c5a1f896034b70e666ff2a3`
- **Upstream baseline agents/openai.yaml blob:** `ddbdb96139c0c1dfe6bca698f39d0465674b8a39`

主要个人化方向：Ask-tool-first、完整 Grill 与执行前 preflight 双模式、只询问 material ambiguity、每题给推荐、事实自己查、决策 ledger、长会话 checkpoint，以及禁止非必要装饰 emoji。

### powershell-windows-cli

- **Local path:** [`skills/powershell-windows-cli/`](./skills/powershell-windows-cli/)
- **Upstream:** [`UncertaintyDeterminesYou4ndMe/powershell-windows-cli-agent-skill`](https://github.com/UncertaintyDeterminesYou4ndMe/powershell-windows-cli-agent-skill)
- **Local version:** `1.2.0-personal.2`
- **Upstream version:** unversioned
- **Sync state:** Customized
- **License:** MIT
- **Upstream baseline commit:** `90a59539db1d7b4406a32cd7b337e76bbe7d6a3c`
- **Upstream baseline SKILL.md blob:** `7c9d88617131f09b83502533b7a839dc0083650e`
- **Upstream baseline references tree:** `1437dca59e89040a467a3247f2b9956cc02cb240`

主要个人化方向：以 Windows 文本编码边界为核心，区分 PowerShell 5.1/7+、脚本源文件、普通文件、Console、PowerShell→native stdin 与 native stdout/stderr；重点兼容 UTF-8/BOM 与 CP932/936/949/950，默认保留 legacy 项目文件编码。进一步强化 native executable 参数传递、`$PSNativeCommandArgumentPassing`、`Start-Process -ArgumentList`、`cmd /c`/`.bat` raw-string 边界、JSON 与 nested `pwsh -Command` quoting、`--%` 限制、`$LASTEXITCODE` 和 PowerShell 7.4+ native byte-stream 行为。

使用 `python scripts/package-bitbucket.py kit-output` 在新目录生成离线套件，包含两个技能、SOP、流程图、模板包、四个技术栈示例及测试。

## Distribution Architecture

```text
skills/
├── bitbucket-deploy/
├── bitbucket-pipeline/
├── grilling/
│   ├── SKILL.md
│   ├── agents/
│   ├── .codex-plugin/plugin.json
│   └── .claude-plugin/plugin.json
├── powershell-windows-cli/
│   ├── SKILL.md
│   ├── references/
│   ├── scripts/
│   ├── evals/
│   ├── .codex-plugin/plugin.json
│   └── .claude-plugin/plugin.json
└── vue-best-practices/
    ├── SKILL.md
    ├── references/
    ├── .codex-plugin/plugin.json
    └── .claude-plugin/plugin.json

.agents/plugins/marketplace.json     # Codex marketplace -> ./skills/<name>
.claude-plugin/marketplace.json      # Claude Code marketplace -> ./skills/<name>
```

这里没有生成的 Skill mirror。`skills/<name>/` 同时承担三种角色：

1. 通用 Agent Skill 源码；
2. Codex 单 Skill plugin root；
3. Claude Code 单 Skill plugin root。

因此日常修改 Skill 时**不需要运行同步脚本**。修改 `skills/<name>/` 后可以直接提交；只有在 Skill 版本号变化时，需要同步修改该目录下两个 plugin manifest 的版本字段以及 marketplace 中 Claude 条目的版本字段。

分发检查核对 Marketplace、插件清单和 ZIP 结构。发布工作流另行运行 Bitbucket 套件测试。仓库仅提交源码及文档，ZIP 由工作流生成。

## Release

合并或推送到 `master` 时，更新以下任一项会触发 [自动发布](./.github/workflows/release-skills.yml)。

- `skills/bitbucket-deploy/**` 或 `skills/bitbucket-pipeline/**`
- `docs/bitbucket-pipelines/**` 下的 SOP、流程图及相关文档
- `scripts/package-bitbucket.py`、`scripts/test-bitbucket.py` 或 `.release-version`

其他技能的单独变更仍由维护者决定发布时机。可以推送 `v*` 标签或在 Actions 中手动运行 Release skill ZIPs。手动运行可指定未占用的版本号，留空时使用自动规则。

**合集和 Skill 各自管理版本。** `.release-version` 指定合集最低版本，高于已有正式标签时直接采用。否则在最高的 `v主.次.补丁` 标签上递增补丁号。例子为 `v0.3.0` 后自动发布 `v0.3.1`。提升次版本时更新 `.release-version`。已有相同提交的正式标签会复用，重跑不会覆盖已发布的附件。发布任务串行执行。Skill 自身版本仍按前文更新，完整套件文件名沿用部署 Skill 版本，合集标签区分不同批次。

发布前构建所有单技能 ZIP 与离线套件，校验分发结构、外层和内层 SHA-256，再从解压目录执行离线测试。验证失败停止发布。`SHA256SUMS.txt` 覆盖全部 ZIP，完整套件另附独立的 `.sha256` 文件。ZIP 内部使用固定时间戳以便重复构建，请以 Release 标签和提交判断版本。

## Status Legend

| 状态 | 含义 |
| --- | --- |
| 🟢 **Exact snapshot** | 本地 Skill 与记录的上游版本完全一致 |
| 🟢 **Snapshot** | 上游 Skill 内容保持不变，仅增加本仓库分发 metadata / host manifest |
| 🔵 **Customized** | 基于上游版本进行了有意的本地修改 |
| 🟠 **Upstream updated** | 上游已有新版本或内容，本地尚未选择性吸收 |
| ⚪ **Local only** | 自建 Skill，没有对应上游来源 |
| 🔴 **Needs review** | 来源、版本或兼容性需要重新核对 |

## Sources & Licenses

- `bitbucket-deploy`、`bitbucket-pipeline` 为本仓库自建技能。

- `vue-best-practices` — [`vuejs-ai/skills`](https://github.com/vuejs-ai/skills) — MIT
- `grilling` — [`mattpocock/skills`](https://github.com/mattpocock/skills) — MIT
- `powershell-windows-cli` — [`UncertaintyDeterminesYou4ndMe/powershell-windows-cli-agent-skill`](https://github.com/UncertaintyDeterminesYou4ndMe/powershell-windows-cli-agent-skill) — MIT

第三方 Skill 的原作者、来源和许可证归各自上游项目所有；本仓库保留来源与上游基线信息，以便后续选择性同步。
