# 事件与检查

查阅 [Bitbucket 启动条件](https://support.atlassian.com/bitbucket-cloud/docs/pipeline-start-conditions/) 与 [步骤配置](https://support.atlassian.com/bitbucket-cloud/docs/step-options/)，遇到新字段或规则变化，按官方当前语义验证。

| 用户意图 | 选择与陷阱 |
| --- | --- |
| 每次分支推送 | `default` 只接住没有匹配专属 `branches` 的分支。把同一检查并入所有匹配的专属流程，必要时新建 default。不要用新建广泛的 branches 规则遮住旧 default。标签另算。 |
| 指定分支推送 | 使用 `branches`。由 default 转为专属规则时保留原本应跑的步骤。模式交叠按实际优先级验证，带斜线的分支注意 `*` 与 `**` 区别。 |
| PR 创建或更新 | `pull-requests` 模式匹配源分支，目标分支另按官方条件或 `BITBUCKET_PR_DESTINATION_BRANCH` 过滤。PR 和推送流程可能同时运行。不要向未受信代码开放发布凭据。 |
| 仅标签 | 选择 `tags` 并限定版本规则，模式只是初筛。确认发布前再校验版本和目标提交，禁止重发相同版本。 |
| 手动或定时 | 用 `custom` 定义入口，新键默认用中文写清动作和对象，保留已接入调度的旧键，手动变量设置允许值。定时还需在平台设置分支、时区和计划并核实下一次运行。独立手动流程用 custom，不把第一步设为手动步骤。 |
| 构建矩阵 | 独立测试并行，汇总或打包串行，隔离同名产物。缓存键跟随锁文件和运行时，缓存丢失仍能冷启动。 |

[Bitbucket 启动条件](https://support.atlassian.com/bitbucket-cloud/docs/pipeline-start-conditions/) 允许提交消息中的 `[skip ci]` 和 `[ci skip]` 跳过整条推送流水线。不要借此跳过发版，否则必跑的 lint 也会消失。要求强制通过时核实分支限制、合并检查和本次提交的实际检查状态。

## 推送 lint 的合并示例

假设仓库使用 npm 锁文件，`npm run lint:check` 已核对为只读，原 default 与 main 都有测试。下例复用 lint 并保留测试。现有测试和发布步骤按原样保留，不用示例覆盖。项目原来没有 main 特例时不必新增。

```yaml
definitions:
    caches:
        npm-node22:
            key:
                files: [package-lock.json]
            path: ~/.npm/_cacache
    steps:
        - step: &lint
              name: 代码规范检查
              image: node:22-bookworm
              caches: [npm-node22]
              script:
                  - npm ci --prefer-offline
                  - npm run lint:check
        - step: &test
              name: 运行测试
              image: node:22-bookworm
              caches: [npm-node22]
              script:
                  - npm ci --prefer-offline
                  - npm test
pipelines:
    default:
        - step: *lint
        - step: *test
    branches:
        main:
            - step: *lint
            - step: *test
```

- 若已有分支首步自动检查且镜像、依赖与范围一致，可直接插入命令，避免重复安装。检查并行组、手动步骤、条件和 after-script，确保失败能阻止依赖它的动作。注重“每次推送”时不增加可能漏检的路径过滤。
- pnpm 项目按 packageManager 固定版本并用 frozen-lockfile，Yarn 区分 Classic 和现代版本。Java 查已绑定的 Maven/Gradle check、Checkstyle 或 Spotless 只读任务。PHP 查 Composer scripts、PHPCS、PHPStan 或项目约定。不能以一次语法检查冒充项目 lint。
- 检查器若含 `--fix`、`--write`、`spotlessApply`、`phpcbf` 或自动更新基线，改为项目等价只读命令。不要直接使用 `--if-present`、忽略失败标志或无条件成功退出。若用户要求阻止合并，另核实分支限制与 merge checks 的实际强制状态。

## 本地辅助验证

改名时同步更新按名称匹配的检查器与调用参数。按 [中文步骤名与服务端校验](step-names.md) 分别验证名称、执行结果和外部引用。纯 CI 不需要访问部署服务器。

有 PyYAML 时用 `python <技能目录>/scripts/check_yaml.py bitbucket-pipelines.yml` 检查重复键、部分命令类型和触发入口。若约定每次分支推送运行名为“代码规范检查” 的独立顶层步骤，追加 `--push-step 代码规范检查` 检查 default 和已有 branches 各出现一次。只要求某个字面分支时，用 `--branch feature/ui --push-step 代码规范检查`，不要求给其他分支补 `default`。该参数还会拒绝显式条件、手动、空命令或忽略失败的同名顶层步骤。嵌入式命令、继承配置、stage、并行组、导入及动态配置需按真实执行图复核。脚本不替代平台校验。无 PyYAML 时优先用仓库自带的严格 YAML 解析器，不为此改项目依赖。

## 发布事件

默认仅启用已核实的 lint 与单测。额外事件按需求单独设计，默认不从推送、标签、PR、计划或标题启动发布。按 [分支与参数](project-parameters.md) 和 [手动发布与服务端授权](release-controls.md) 为每个已批准目标配置独立的 custom 入口，强制检查和审批保持不变。纯 CI 不接入部署标签、主机或审批凭据。
