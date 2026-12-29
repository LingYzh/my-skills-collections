# Bitbucket Deployments 接入与验收

**实际发布默认接入 Bitbucket Cloud 原生 Deployments。** 先复用匹配的已有环境。仅做 CI 时不接触部署凭据。尚未具备发布条件时，先做隔离验证、预检或仅构建。暂存另需上传授权。不要提前向平台登记发布。旧项目迁移时保留真实传输协议、服务端校验、回滚和审批。

## 先确认部署到哪里

1. 从宿主的 Atlassian 插件或 MCP 发现当前可用的仓库、环境、部署和运行查询。先实读目标仓库和分支，再到 **Repository settings → Pipelines → Deployments** 对照环境列表、类型、名称、UUID、当前限制和最近一次成功部署。可用时按仓库调用 `listBitbucketRepoEnvironments`、`getBitbucketRepoEnvironment` 和 `listBitbucketRepoDeployments`，翻页核对所需时间范围。也可使用已授权的[官方部署 API](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-deployments/)或管理界面。查不到记录时先核对权限、分页和老发布渠道。
2. 对照现有主机、站点或服务、端口、部署目录、环境变量名和实际在线版本。若 `Test` 已对应目标，在 YAML 中原样写 `deployment: "Test"`，用 `stage.name` 标明应用、用途和必要的端口。无需为了显示中文改环境名或新建同义环境。类型相同不代表目标相同。多个独立应用共用环境会共享历史、变量和部署锁，先确认是否应按应用隔离。找不到唯一目标时补问，获授权后再创建或调整环境，不能自动改用其他环境或静默取消跟踪。
3. 一次部署固定四个值。平台名称与 UUID 标识部署记录，`--id` 标识上传协议中的目标，`--release-scope` 隔离应用的授权、并发组和版本基准，`--branch` 固定受信发布分支。环境名按原文填写，不能用端口、平台生成的 slug 或短 ID 猜测。一个流程跨环境时按 Test、Staging、Production 的类型顺序配置，各自验收、各自授权。
4. 在目标环境清点变量名、是否受保护和来源。环境变量会覆盖同名仓库和工作区变量。分开检查运行时传入值以及可能覆盖门禁输出或目标的同名值。只迁移已获授权且有恢复方式的配置，禁止回显密钥。按当前套餐实查分支与人员限制，Premium 权限不足时由受控服务或受保护的部署仓库隔离凭据。不要因为页面有锁图标就认定只有指定分支能发布。参阅[环境配置与监控](https://support.atlassian.com/bitbucket-cloud/docs/set-up-and-monitor-deployments/)和[变量作用域](https://support.atlassian.com/bitbucket-cloud/docs/variables-and-secrets/)。

## 让一轮发布对应一条记录

| 路径 | 环境绑定 | 预期结果 |
| --- | --- | --- |
| 普通任务选择、lint、测试、构建、隔离演练 | 无 | 不依赖部署环境配置，不产生部署记录 |
| 版本判断、只读预演、启用复用的发布选择步骤 | `environment` | 读 `STATUS_*`，不登记部署。环境内其他变量也可能可见，严格隔离时另用只读环境或代理 |
| 独立预检、仅暂存候选包 | 只有需要访问目标的步骤用 `environment` | 取目标变量，不切换版本，不新增部署 |
| 普通推送、智能判断无变化或手动未选发布 | 不进入部署阶段 | 无上传、发布请求和新部署记录，保留原基准 |
| 所选目标的手动全量或手动智能发布 | 该目标独立的 `deployment` 阶段 | 同一环境内上传与发布属于同一轮部署，状态由整个阶段决定 |

在阶段外完成必跑检查和任务选择。判断步输出 `RELEASE_ACTION`。让发布构建和整个 `stage` 共用 `state: RELEASE_ACTION == "run"`。阶段内依次复检并上传、请求发布、核对验收回执并写基准。上传成功后还要等待真实验收。**不要进入阶段后才用 `exit 0` 模拟跳过**，否则平台可能记下一次没有切换版本的成功部署。

以下为手动入口的结构摘录。`*build`、脚本、工件、前置判断和模式输出见完整草稿。每个环境独立绑定，推送入口不引用部署阶段。

```yaml
- step: &release-build
    <<: *build
    condition: &release-enabled
      state: RELEASE_ACTION == "run"
- stage: &deploy
    name: "部署测试环境前端"
    deployment: "Test"
    condition: *release-enabled
    steps:
      - step:
          name: 复检环境并上传发布包
          script:
            - sh ci/upload-artifact.sh qa-east web
      - step:
          name: 发布并验收，核对回执和基准
          script:
            - sh ci/release-site-qa.sh "$RELEASE_PLAN"
```

按[阶段限制](https://support.atlassian.com/bitbucket-cloud/docs/stage-options/)，内部步骤串行运行，不加独立条件、手动触发或重复的环境绑定。合并旧配置时把必要条件提到阶段，保留必跑检查和外部批准。保留已有的上传命令、并发组和服务端锁。同一环境有运行中的部署时，平台可能暂停后来者。恢复前重新确认分支头、最新部署、基准编号、工件和授权有效期。不能把平台重试或 Redeploy 当成已批准的全量发布或回滚。

## 在分支页选择入口

进入 **Branches → 目标分支 → Run pipeline**。新建 `custom` 手动入口默认使用中文，优先写动作、对象、环境，再用括号区分应用、区域或端口。仅在有明确依据时加入“官方”等业务限定。旧项目保持已生效的键，调整名称时按下面的步骤迁移。

以已有 `Test` 环境、前端应用和 `site-qa` 发布范围为例，在部署技能目录或独立模板包根目录执行以下命令。输出目录必须不存在。

```sh
python scripts/render.py web Test draft --id qa-east --repo team/app --branch dev --release-scope site-qa
```

| 分支页选项 | 怎么用 | 发布影响 |
| --- | --- | --- |
| `branches: dev` | 仅运行已确认的 lint 与单元测试，手动点选也只检查 | 无部署步骤 |
| `custom: 选择检查任务（site-qa）` | 按次选择 lint 等检查 | 不发版 |
| `custom: 仅构建前端（site-qa）` | 测试并生成产物，便于下载核对 | 不发版 |
| `custom: 检查测试环境（site-qa）` | 读取预检状态 | 不上传、不发版 |
| `custom: 构建并暂存测试环境前端（site-qa）` | 构建后等待确认，再上传候选包 | 不切换版本 |
| `custom: 预演测试环境前端发布（site-qa）` | 读取已验收记录、提交和差异 | 不补标签、不登记部署 |
| `custom: 验证发布程序与异常恢复（site-qa）` | 在临时目录演练故障 | 不读取目标环境变量、不接管真实站点 |
| `custom: 发布测试环境前端（site-qa）` | 选目标与参数，按照当前策略执行 | 默认智能判断，可选强制全量重发 |

[自定义入口](https://support.atlassian.com/bitbucket-cloud/docs/pipeline-start-conditions/)的名称来自 `pipelines.custom` 下的键。[非自定义入口尚无独立显示名](https://jira.atlassian.com/browse/BCLOUD-21912)。平台保留 `branches:` 和 `custom:` 前缀。只改 `step.name` 或 `stage.name` 不会改变下拉列表。不要翻译分支匹配键。

### 新建与迁移时怎样选名称

**分支与入口名分开填写**。`--branch feature/ui` 限定自动推送路由，不自动隐藏其他携带这份 YAML 的分支上的 `custom` 入口。若要求限定手动任务，另核对分支前置检查和平台权限。发布服务始终复核真实受信分支。此套生成器的 `--select-name` 与 `--manual-name` 接受 1–100 个字符，以中文、字母、数字或下划线开头，其余可加空格、点、短横线及中英文圆括号，结尾不能有空格。不要把 `acme/console` 或 `feature/ui` 原样塞进入口名，可用“选择控制台检查”。这是生成器的输入约定。

- 新建时，生成器把 Test、Staging、Production 分别显示为测试环境、预发布环境、生产环境，保留实际平台绑定值。其他环境尽量保留原名。过长或包含特殊符号时用“目标环境”及范围区分，交付前核实是否清晰。Java、PHP 分别显示为 Java 服务、PHP 应用。未启用发布时仅生成检查、构建和暂存，后缀使用规范化的环境短 ID。
- 定制发布入口可追加 `--manual-name "发布测试环境前端（东区）"`。部署生成器同时写入带引号的 YAML 键和 `server/upload-policy.json` 的 `manual_selector`。服务端按 Bitbucket 返回的 `target.selector.pattern` 精确校验，引号、`custom:` 前缀均不属于键值。空格、全角括号和数字必须逐字一致。仍需把受审策略安装到受控服务端，生成草稿不会更新线上服务。
- 仅调整执行详情标题用 `--stage-name "部署测试环境前端"`。两个生成器均支持 `--select-name "选择本次代码检查"`。无发布权限的纯 CI 也使用中文默认入口，保持命令、任务 ID、变量与权限不变。
- 升级既有配置时，单目标 `render.py` 的 `--legacy-names` 保留上一版 `build-only`、`check-<id>`、`prepare-<id>`、`select-<scope>` 和 `release-<scope>` 等默认键。显式指定的 `--manual-name`、`--select-name` 优先。仅迁移发布入口时可组合 `--legacy-names --manual-name "发布测试环境前端（东区）"`。多目标 `render_project.py` 用各目标的 `manual_name` 保留发布键，不能传 `--legacy-names`。构建、预检、暂存和检查入口要逐一与现网对照合并。旧授权策略缺少 `manual_selector` 时只认旧默认发布键，显式配置新键后只认新键，不做双重放行。

### 改名与验收

给已有入口改名时，先从授权范围内的配置清点 API 调用、调度、Webhook、外部按钮、说明和服务端硬编码。可先用无副作用配置验证键值，模拟新旧键、错误分支、受限模式下未获批、批准过期和正常推送。等待旧运行结束，备份旧策略和 YAML，协调切换服务端精确匹配策略、YAML 及调用方。切换后打开目标分支的 Run pipeline，核对完整中文显示、用途和标点，确认旧入口消失。获批后对照 API 确认选择器原样返回。验证推送不发布、同一提交手动全量、审批与回执，收回本次批准，确认旧键和重放均被拒绝。静态校验不能代替此项。回退时成套恢复。改策略后按新策略重新核准，不复用原授权。

## 验收记录与实际版本

1. **运行前** 记录环境 UUID、最近成功部署、分支头、在线版本和基准编号。用目标分支的 Bitbucket 编辑器检查合并后的 YAML。可先用 `python scripts/check_yaml.py draft/bitbucket-pipelines.yml` 查看各路径的 `deployments` 和阶段子步骤，需要 PyYAML。检查器随两个 Skill 与独立模板包提供，只做静态检查。
2. **验证普通推送** 即使是业务代码变更也只检查。核对步骤、环境历史没有关联此次运行的新记录、最近成功版本未变、目标无新请求或回执且基准不动。手动跳过和智能判断另测。
3. **同一 SHA 手动全量** 获授权后选受信分支的指定 `custom`，保持 `RUN_DEPLOY=run`，明确选“强制全量”，核对该环境的发布策略及本次运行。到仓库 **Deployments → 目标环境** 追踪该次部署。结束后按环境 UUID、部署 UUID、运行链接、构建号和完整 SHA 核对恰好一条新成功记录。读取可用的 `latest_successful_deployment` 或环境历史，核实指向本次部署。再核对 V1 摘要、只读回执、基准标签和在线入口。相同 SHA 重发时必须区分运行编号。前端比对入口和实际静态资源，服务比对版本及只读健康接口。
4. **失败或不一致** 上传、授权校验、回执或基准写入异常必须使阶段失败。查询环境历史、服务端日志、回执和在线版本后再决定恢复方式。已切换但标签失败时禁止自动重发。保留旧基准与回滚点，按项目预案处理。记录不可见或延迟时重查并标明待核实，不把流水线绿色当作部署验证完成。
5. **交接** 分开交付跳过与全量的运行链接、环境链接、基准前后值、版本证据和恢复方法。只完成本地生成、模拟或一次跳过时，明示尚未经过的真实路径。
