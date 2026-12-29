# 按项目判断变更与配置缓存

## 先推断，再确认例外

1. 按任务分别确定触发约定。每次推送必跑的 lint、测试、合规和审批不受发布过滤影响。手动预检、回滚、首次发布、要求重建的任务单独处理。新建或调整名称时按 [中文步骤名与服务端校验](step-names.md) 检查引用方。仅改名称也要与实际验收基准比较，不能假定本次一定跳过。
2. 读取构建命令及其间接调用、工作区依赖、资源复制、Docker 上下文、环境文件、代码生成、产物清单、现有变更过滤和项目约定。核对已跟踪文件能否逐类归入构建、工具或无关项。若使用 Git 版本、全目录 COPY 或外部配置，先确定只按路径是否可靠。按应用、环境、任务分别生成规则，覆盖共享模块、父配置和跨目录导入。
3. 以用户明确选择为准。证据充分就直接落地。若存在实质分歧，集中询问具体例外，说明推荐项与后果。例如“帮助文档会复制到站点，单改它时也发布吗？”“仅锁文件变化时，逐项分析、保守构建还是停下待确认？”“公共组件修改要触发哪些应用？”无需让用户列出全部路径。影响上线或强制检查的选择未定时保留现有门禁，先做独立工作，不静默跳过或发布。将选择保存为项目内可审查的规则和正反例，不把单个项目的例外推广到其他仓库。
4. 只对确认不影响该任务的变化跳过。普通说明文档、工具、钩子多半无关，但被打包的 Markdown、静态目录、新增入口、插件、部署脚本和配置要逐项判断。发布脚本变更也可仅触发独立校验。无法可靠列全输入时，用项目自定义的保守策略（仅跳过已证明无关的差异）或保持全量执行。不要为满足跳过率漏掉新输入。

## 选择范围

- 普通分支推送的 [changesets](https://support.atlassian.com/bitbucket-cloud/docs/step-options/) 只考虑最后一个提交。多提交时不要把它放在判断、构建或发布链上。要求“本次推送”时用可信事件的推送前 SHA，要求“上次检查以来”用同任务上次成功 SHA。无可信起点时普通 CI 执行完整检查。PR 按需求使用全 PR 变更条件或明确的比较范围。纯 CI 不引入部署权限或部署标签。
- 手动选择智能判断时，比较该应用和目标环境最近一次验收成功的提交与当前 `BITBUCKET_COMMIT`，按两个文件树的净差异处理删除、改名和撤销。失败、取消或跳过后基准不变。若用户要求“中间任何一次触碰即检查”，另按完整事件提交集检查，净差异不足以满足该要求。
- 优先沿用已核实的发布记录。可选择受控的轻量标签 `deploy/<应用和环境短名>/<递增构建号>`。确认仓库、分支、命名空间、权限、标签触发规则和当前运行版本。迁移时用已核实的版本初始化，禁止把当前 HEAD 或 HEAD~1 当成默认基准。新环境仅在可信登记为零历史且现场一致时，首次手动发布自动全量。标签模式要求持续保护该命名空间，禁止删除或覆盖。人工切换、历史重写或编号重置后重新校准。读取失败、找不到基准或浅克隆补取失败均阻断发布。

## 可复用脚本

把 [change-gate.mjs](../assets/ci/change-gate.mjs) 复制到仓库 `ci/`，用带 Git 的 Node 22 镜像从仓库根目录执行。纯 CI 模式 `--base` 不写标签。部署模式需要同目录的 `release-state.mjs`、`status-reader.mjs` 和配对的协议 2 配置。只读预演必须显式传 `--preview`。正式判断有可能补登记已验收的直接后继。详见 [版本核对](release-v2.md)。其他栈也能单独运行这一步，后续保留原构建镜像。普通 CI 单独配置判断步骤，先校验事件来源，下面的 CI_BASE 由可信事件提供，不是 Bitbucket 默认变量。没有可信起点时全量执行，只消费 TEST_ACTION，若声明 TEST_BASE 则兜底路径也需显式赋值。不要将该兜底用于发布。

```sh
set -eu
if [ -n "${CI_BASE:-}" ]; then
    node ci/change-gate.mjs --config ci/test.json --base "$CI_BASE" --prefix TEST
else
    printf 'TEST_ACTION=run\n' >> "$BITBUCKET_PIPELINES_VARIABLES_PATH"
fi
```

以下 JSON 是普通 CI 的配置对象。使用发布模板时，将它放入 `ci/site-qa.json` 的 `changes` 字段，保留外层仓库、分支与范围绑定。路径相对仓库根目录，目录以斜杠结尾，区分大小写，不支持 glob。目录输入也匹配同名 Git 子模块指针，目录排除只作用于目录内文件。涉及子模块时把 .gitmodules 和真实依赖的指针列入输入，核对构建检出的版本。若无法列全输入，选用 `"inputs": "all"`，仅把确认无关的路径写进 `skip`，新文件默认运行。以下演示另一种做法，适用于已列全输入、确认不打包示例和测试目录的项目。

```json
{
    "inputs": ["src/", "public/", "index.html", "vite.config.ts", "vite/", ".env", ".env.qa", ".npmrc", "pnpm-workspace.yaml", "patches/"],
    "skip": ["src/examples/", "src/__tests__/"],
    "always": ["src/examples/runtime.json", "packages/shared/"],
    "pnpm9": ["eslint", "eslint-plugin-vue", "lint-staged"]
}
```

每个路径按 `always` 优先、`skip` 排除、`inputs` 命中的顺序决定。任一有效输入改变就运行，文档无法抵消代码变化。依赖适配器对清单和锁文件额外检查，即使被列入 skip。若被 inputs 命中且未排除，会直接运行。采用 all 时若希望分析依赖，需要在 skip 中列明适配器接管的清单和锁。要求按扩展名、组合条件、分支或自定义依赖语义判断时，按项目扩展脚本并增加测试，不把模式当作字面路径。多模块使用不同配置、输出前缀、并发组和基准。变量前缀避免与已有变量重名。

- 单根 pnpm 锁格式 9.0 可选用 [pnpm-inputs.mjs](../assets/ci/pnpm-inputs.mjs)，与主脚本同目录。先确认 lint、lint:*、test:lint 和所列开发工具不参与构建，也没有被构建脚本间接调用。清单其余字段、构建可达的依赖快照、可选依赖、peer 和完整性有变化就运行。仅工具图变化可跳过。保守保留间接变化，即使只是重新解析。如果其他输入已决定运行，判断器不再分析锁文件，必须由后续冻结安装拦截错误。需要解析时，解析失败或不支持的布局应阻断并提供诊断。在手动智能判断步运行 Node 前，用同一段 Shell 依次执行 `tools=$(mktemp -d)`、`npm install --prefix "$tools" --ignore-scripts --no-audit --no-fund --no-save yaml@2.9.1` 和 `export NODE_PATH="$tools/node_modules"`。按项目固定审核过的版本，无需安装业务依赖。
- 其他项目去掉 `pnpm9` 和 yaml 安装行，将所有真实清单、锁和构建配置纳入 inputs。若要细分依赖，基于同一对提交实现相应解析器。npm 检查 lockfile 依赖图及生命周期脚本，Java 覆盖父 POM、插件、profile、Wrapper、Gradle catalog 与模块，PHP 核查 Composer 的 require、autoload、plugins、scripts 和锁文件。不能一律排除 devDependencies、require-dev 或测试插件。仅确认不参与该任务的部分可忽略。
- 已有项目判断器时，优先保留已验证规则。用 `"dependencyFiles": ["package.json", "pnpm-lock.yaml"]` 等替换 `pnpm9`，按仓库实际路径调整。让 Agent 在同目录生成 `dependency-inputs.mjs`，导出 `affectsBuild(read, base, target, files)`。用 `read(完整提交, 仓库相对路径)` 读取文本，`files` 是整个范围的净变化列表。确认影响时返回 true，确认无关时返回 false，无法解析时抛错。按项目准备比较器依赖，只在无发布凭据的受信判断步骤加载。不要用未识别的结果推断 skip。
- 工具和依赖不在同一次提交变化时也要比较相同范围。建议先用真实基准和候选提交跑脚本，再合并。脚本不读取未提交文件。

### 手动发布模式

按 [手动发布和授权](release-controls.md) 核对入口。`--deploy smart` 读取配置中的 `changes`，`--deploy manual` 直接全量。两者都由手动入口调用，均须复查最新分支头、现场、服务端验收记录和相应标签。普通推送不读取发布基准。普通 CI 的 `--base` 模式不接受部署开关，使用顶层输入配置。

## 缓存

合并到已有 definitions。使用 pnpm 时，构建脚本应先启用项目固定的 pnpm 11，再运行 `pnpm install --frozen-lockfile --prefer-offline --store-dir .pnpm-store` 和真实构建命令。仅保留存在的键文件。

```yaml
definitions:
    caches:
        pnpm-node22-v11:
            key:
                files: [pnpm-lock.yaml, pnpm-workspace.yaml]
            path: .pnpm-store
```

| 工具 | 下载缓存与键 |
| --- | --- |
| npm | 默认 `~/.npm/_cacache`，键为 package-lock.json，执行 npm ci --prefer-offline |
| pnpm | 缓存与 --store-dir 一致，键含锁、工作区配置和实际补丁 |
| Maven | `~/.m2/repository`，键含父子 POM、Wrapper 及依赖配置 |
| Gradle | `~/.gradle/caches` 和 `~/.gradle/wrapper` 分开，键含构建脚本、锁、版本目录及 Wrapper |
| Composer | 显式指定 COMPOSER_CACHE_DIR，仅缓存其 files 子目录，键含 composer.json 与 composer.lock |

只挂载到安装依赖的步骤。按工具链主版本、平台、信任边界区分名字。不缓存凭证、用户主目录、环境文件或发布包，不在不受信 PR 和发布任务间共享可写缓存。缓存未命中仍能完整安装，命中也继续执行安装、测试和构建。交付物使用 artifacts 或制品库。[Bitbucket 缓存](https://support.atlassian.com/bitbucket-cloud/docs/cache-dependencies/) 可能过期或因大小未保存，不能当作发布基准。

## 验收

- 多提交代码在前文档收尾应执行一次。新增无关文档、仅工具变更、完全撤销应按约定跳过。测试删除、目录改名、共享模块、例外路径、构建与 lint 同改、锁损坏、缺失基准、浅克隆、并发推送及失败后重试。逐项确认强制检查不受影响。
- 先验证冷启动，再用相同键检查保存与恢复日志，改锁确认新键。远端按提交核实判断日志、各步骤状态、回执和标记。跳过路径不能证明发布或缓存已验收。
