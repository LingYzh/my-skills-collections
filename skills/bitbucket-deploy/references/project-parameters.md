# 分支、目标和项目参数

## 先看代码线和真实发布需求

先读默认分支、保护规则、近几次 PR 与部署、版本维护方式和现有脚本。列出候选映射，请用户补齐会改变权限、费用或目标的缺口。不要按分支名猜环境，不要求先建分支。纯 CI 只核实检查范围。

| 现场情况 | 选择依据 | 映射示例 |
| --- | --- | --- |
| 同一份代码逐级验收，各环境差异来自构建选项或配置 | 优先单分支，多环境各有一个固定中文发布入口 | main → Test，main → Staging |
| 有独立版本线、不同合并门禁，或明确的来源限制 | 多分支，每个目标列出允许的来源，保留未涉及分支 | develop → Test，main → Staging |
| 只有一个已核实的目标 | 只接入该环境，后续增加目标再扩展 | main → Test |

两种模式下，**所有环境一律默认手动发版**。只有确认存在的 lint、单元测试默认随推送运行。已有强制检查、PR 规则和外部触发器先盘点。若与目标冲突，单列迁移影响并按授权调整。保留旧分支不等于关闭其中的旧 YAML。检查旧分支、默认回退、标签、计划任务、Webhook、外部按钮和旧发布账号，逐项验证不能绕过新规则。不要擅自删除分支、移动标签、重发或切换主机。

每个目标固定仓库、应用、分支、平台环境名及 UUID、短 ID、scope、构建命令、上传身份、目标路径、授权策略、可选审批人和回退版本。隔离凭据、状态目录、并发锁、验收基准和回执。各环境只生成一个固定的 `deployment` 阶段，**用中文入口选择环境**。不提供可任意输入的主机、目录、私钥、分支或命令。在平台限制不足时，不能仅靠可修改的仓库脚本保护部署密钥，改用受控发布服务或外部凭据代理。

## 按项目找出可配置项

先核实脚本实现与实际消费位置，特别是 pre/post 脚本、测试范围、构建时变量和上传路径。按用户需要保留会改变行为的最少参数。每项写清用途、依据、默认值、合法值、谁能调整、读取位置、影响范围、失效后果、验证与恢复。无法确认的先标为缺口，及时问清楚。不要把一个示例项目的名字、版本、端口或参数默认套到其他仓库。

| 技术栈 | 判断依据 | 可能需要的设置 |
| --- | --- | --- |
| Node、前端 | packageManager、锁文件、scripts、Vite 配置及 mode、测试框架 | 包管理器版本、实际 lint 与单测脚本、环境构建脚本、资源前缀、静态输出目录 |
| Java | JDK、Wrapper、模块依赖、Surefire 或 Gradle test、打包任务 | 模块、已审核 profile、只跑单测的命令、JAR/WAR 路径、运行时探针 |
| PHP | PHP 版本、扩展、Composer scripts、PHPUnit 配置和 public 入口 | 测试套件、生产依赖安装、打包白名单、共享目录与运行时配置 |
| 多模块或其他语言 | 工作区、CI 记录、容器定义、目标制品和实际发布方式 | 工作目录、模块白名单、缓存键、产物身份、检查与发布边界 |

用项目证据判定 `test`、`test:lint`、`verify` 是否真的是单元测试。只有排版回归、集成测试、占位命令或缺少单测时，记录未配置及补齐办法。既有必跑项不能静默删除或改名充当单测。两项都没有时先保留手动草稿。部署项目没有任何独立检查时，显式传入内容为 `[]` 的任务文件，省略自动分支和空的检查菜单。同步核对构建内置测试命令，再补齐真实检查。纯 CI 没有可执行任务时先说明缺口。不要创建空成功步骤。

## 生成单分支或多分支草稿

在部署 Skill 或独立模板包根目录使用 Python 3.10+ 和 PyYAML。按项目选择一个示例，复制项目清单与任务文件到自有目录，先替换仓库、分支、目标、检查和构建命令，再生成到新目录。通用 CI 技能独立处理检查任务，涉及真实发布时配合部署技能或完整模板包。

```sh
python scripts/render_project.py assets/project-single.json draft-single
python scripts/render_project.py assets/project-multi.json draft-multi
python scripts/check_yaml.py draft-single/bitbucket-pipelines.yml --manual-only
```

`check_yaml.py` 位于两个 Skill 和独立模板包中。完整草稿另用 `python scripts/verify_draft.py draft-single` 检查两端配对。`--manual-only` 检查非手动路由是否出现环境绑定或模板已知的发布命令。它无法识别任意脚本的副作用，仍须复查导入、脚本、调度和调用方。以上两份示例分别展示一条和两条代码线。项目清单相对路径从清单所在目录解析。测试环境里用 `build:qa` 和语言参数演示，预发布用 `build:stage`，仅在有这些命令的项目保留。固定模板使用一个技术栈和一组共用任务。异构仓库按模块分别适配构建、缓存和检查，再审查合并后的入口。不要把两份 YAML 直接串接。

1. `strategy` 选 `single` 或 `multi`。`repository` 填 workspace/repo，`stack` 选 web、java 或 php。`tasks` 是经审核的任务清单。可覆盖 `image`、`caches` 和 Web 的 `pnpm_version`。项目清单的 `pnpm_version` 只用于选择默认缓存。检查和构建命令要自行写明包管理器的实际版本、安装命令、锁文件校验和 store 路径。缓存名须与任务及安装路径一致。
2. `targets` 每行定义一个目标。`environment` 填平台原名，`branch` 填精确分支，`id` 与 `scope` 分别使用唯一短名。`manual_name` 和 `stage_name` 可定制显示。`build` 使用受版本管理的固定命令，生成器会创建 payload 并在最后打包。Web 复制入口到 `payload/index.html`，Java 生成 `payload/app.jar`，PHP 保留 `payload/public/index.php` 和 `payload/vendor/autoload.php`。其他制品先适配打包脚本。
3. `changes` 按真实输入定义智能判断。`parameters` 可省略。每个非敏感下拉参数用唯一 `BUILD_*` 名，附 `description`、字符串 `default` 和 `allowed-values`。在 `build` 固定命令里以双引号读取，例如 `npm run build:qa -- --locale "$BUILD_LOCALE"`。生成器将选项接到仅构建、暂存、发布三条关联路径，并在构建前校验。含此类参数的环境固定全量，防止同一提交仅参数不同却被误跳过。其余环境默认智能判断。外部配置发生变化或不确定时也选全量。
4. 按需在目标上设置 `retention`（默认 20，2–1000）和 `reuse_checks`（默认不开放，例如 `["lint","unit"]`）。核对独立只读状态账号、验收状态刷新及回执。变更手动入口要同步服务端与调用方。修改清单后重新生成到空目录并逐项复核。
5. 生成后逐个比较 `bitbucket-pipelines.yml`、`ci/` 和 `server/<scope>/`。多环境服务端按 scope 分发各自目录，单目标简版直接使用 `server/`。发布服务从受保护配置读策略，拒绝跨目标的入口、身份、摘要与回执。不在 Bitbucket 的上传包里包含服务端目录。多分支时把已审阅的配置合入每个对应分支，不能假设改默认分支就会同步。下拉菜单可能显示其他入口，运行时仍须拒绝错误来源。

## 每次交接都说明如何添加和修改

| 想更改什么 | 在哪里操作 | 添加、修改与验证 |
| --- | --- | --- |
| 这一次的选项 | Branches → 目标分支 → Run pipeline → 对应中文 custom | 选择已列出的值，核对提交与目标后再运行。只影响本次，核对日志和实际产物 |
| 长期的默认值、选项或说明 | 项目清单 `targets[].parameters` 或仓库 `bitbucket-pipelines.yml → pipelines.custom → 入口 → variables` | 新增字段同时写允许值、默认值、说明、拒绝非法值的校验和消费代码。修改默认值须仍在允许列表内。重新生成并检查差异、提交后从对应分支核对 |
| 推送检查或可选任务 | 项目任务 JSON 和实际脚本 | 复制同类条目，更换唯一 id、固定命令、依赖和 mode，确认实际测试范围。重新生成到新目录，比较自动与手动入口，测试失败能阻断 |
| 调整发布授权 | 受控清单的 `targets[].authorization`、`allowed_creators`、`confirm_deployment` 及目标端策略 | 新目标默认直接发布、关闭附加确认。按环境重新生成并复核差异，授权策略由受控端加载，网页确认随 YAML 生效。不得开放给运行表单 |
| 新增环境或更改允许分支 | Repository settings → Pipelines → Deployments 及相应目标清单 | 先按授权新建或复用环境，记录 UUID。复制目标，修改分支、ID、scope、构建、凭据和策略。核对 `ALLOWED_BRANCH`、授权、基准及其他环境不变 |
| 某环境的部署值或密钥 | Deployments → 目标环境 → Variables | 添加名称和值，敏感值勾选保护。编辑已有项时从保管处重新注入值，做只读预检后再轮换旧凭据。不要回显或把私钥填进运行表单 |
| 共用非敏感配置 | Repository settings → Pipelines → Repository variables，跨仓库共用才考虑 Workspace settings → Pipelines → Workspace variables | 核实影响范围及同名覆盖，再新增或编辑。平台变量单独生效，不能靠 Git 回滚。构建阶段不假设可读取部署环境变量 |
| 服务端校验、连接与回退 | 受控主机上的实际策略、预检配置、密钥服务和发布服务 | 记录真实路径与操作人，先备份再获准生效。重命名入口同步 selector、调用方和回退方案。核验新旧键、越权目标、回执、站点和基准 |

生成器会提供 `parameters.md` 草稿。交接时补齐项目源文件位置、**实际可复用的生成命令**、每个参数的作用域和可复制的增改示例。举例，新增法语选项需要先确认项目支持，再把 `fr-FR` 添加到 `BUILD_LOCALE.allowed-values`，可按需求修改 `default`，重新生成并验证合法与非法输入。没有相应设置时明确写未配置或不适用。敏感项只列名称、用途、保管方和更新路径。

参考 [Bitbucket 变量与优先级](https://support.atlassian.com/bitbucket-cloud/docs/variables-and-secrets/)、[自定义输入](https://support.atlassian.com/bitbucket-cloud/docs/pipeline-start-conditions/)、[手动与计划运行](https://support.atlassian.com/bitbucket-cloud/docs/pipeline-triggers/) 和 [原生部署环境](https://support.atlassian.com/bitbucket-cloud/docs/set-up-and-monitor-deployments/)。可运行的 custom 也可能被安排定时执行，要核对计划任务和外部调用，发布端继续核验真实触发来源和目标授权策略。
