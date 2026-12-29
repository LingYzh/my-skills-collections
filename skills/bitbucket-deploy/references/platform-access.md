# 无浏览器核对 Bitbucket Cloud

首轮只读项目和平台，不登录服务器，不运行仓库代码，也不以试写判断权限。按当前任务选择需要的行。有证据就预填，没有证据就说哪一步会因此受阻。普通 CI 不需要部署主机、公钥或恢复资料。

| 目的 | 先用什么 | 缺少能力时怎么办 |
| --- | --- | --- |
| 核实身份和目标 | 发现当前宿主实际提供的 Atlassian 操作，实读 workspace、仓库、分支头和已有流程 | 用已授权 Git CLI 核对同一仓库的分支头，或选下方 `--branch`。Git 能读代码仍不能证明能管理流水线 |
| 核对原生部署 | 读环境名称、类型、UUID、上次部署、限制和历史入口 | 通过受信平台 API 查询。若只有本地 YAML，清单中写明未核实的目标绑定和可能选错的环境 |
| 核对公钥与主机 | 只在目标用 SSH 时找 Pipelines SSH Keys、Known hosts 读取能力 | 选 `--ssh`。没有读取权限时请管理员核对仓库公钥指纹与已登记主机，提供可信交接路径。不要重置原密钥 |
| 核对变量作用域 | 按目标查变量名及受保护标志。对照脚本在哪里使用 | 用已确认的环境 UUID 选 `--environment`，仅需仓库变量时选 `--repo-variables`。不输出值。读失败、查到了空列表、脚本确实无需变量分开记录 |
| 变更、推送与运行 | 分开核实所需角色、API 授权范围、本次用户许可与项目保护规则 | 按当前授权能力选择 API、CLI 或管理员代为配置。写入能力未知就明确卡在什么设置，不能通过尝试写入来探测 |

依次用已有 MCP 或插件、经授权的 Git 或 REST 客户端、管理员提供的脱敏记录。不要把浏览器控制、已登录桌面会话或特定供应商插件作为前提。账号不同或仓库不一致时先澄清。用户选择全包也只在已授权的身份与范围内继续。

## 一次只查需要的项目

在技能或独立模板根目录，从受信终端运行 Python 3.10+。不加 `--fetch` 只输出所选 GET 路径和所需范围，不读凭据、不联网。用真实工作区和仓库 slug 替换示例。部署时从目标仓库的 Deployments 记录核对 UUID，不根据名称猜测。

```sh
python -I -B scripts/bitbucket_read.py team/app --branch main
python -I -B scripts/bitbucket_read.py team/app --ssh --environment 11111111-2222-3333-4444-555555555555
```

1. 已有授权连接器能回答时，直接采用其结果。需要 REST 时，由凭据管理器仅向这次受信工具进程注入 `BB_READ_BEARER`，或 `BB_READ_EMAIL` 与 `BB_READ_API_TOKEN` 一组。不要把令牌写进命令、项目文件、聊天、清单或构建日志。不要从另一站点的发布程序复制凭据，也不要通过尚未验证的主机获取它自己的可信指纹。
2. 给相应命令加 `--fetch`。分支读取使用 `read:repository:bitbucket`。公钥、Known hosts 和部署变量读取使用 `read:pipeline:bitbucket`。其他认证类型按实际范围核实。变量管理所需的 `admin:pipeline:bitbucket` 不属于本工具的读取动作。管理员身份也不能让一个缺少范围的令牌自动取得能力。
3. 查看 `state` 和每个 `results.*.status`。`plan_only` 只给计划。`read` 仅确认所选读取。`incomplete` 或非零退出时保留已核实部分，缺口仍须解决。401 查认证主体，403 查角色和令牌范围，404 复核仓库、分支、UUID 与可见性，429 遵守限流。重定向、未知格式、分页不完整都按未核实处理。禁止将失败当作无变量、无密钥或从未部署。
4. 首轮只留脱敏标识、是否可读、指纹、缺失能力和证据来源。按需说明“当前能读仓库，尚不能确认上传身份。若直接构建，可能在连接时被拒。请管理员授权只读清点公钥与主机，或由管理员直接核对并登记仓库公钥，回复配置状态即可”。只为缺失的能力求助。

## 公钥交接和写入

| 对象 | 作用 | 核对位置 |
| --- | --- | --- |
| 管理员登录凭据 | 在已获授权后检查或调整主机 | 保留在运维端，绝不放进 CI |
| 仓库 Pipelines 公钥 | 服务器识别使用托管密钥的 Runner | 用户确认接管后，受限传输身份的授权文件与受信平台指纹核对。不能因此把管理权交给 Runner |
| 部署主机公钥 | Runner 与运维端核实对方身份 | 用资产记录或管理员独立核对主机、端口和算法。只看到现场扫描结果仍需可信比对 |
| 环境密钥与状态身份 | 根据项目协议分别做受限上传、只读预演 | 先读模板脚本需要的变量，核对隔离与拒绝测试。现有托管公钥不会自动满足自定义密钥变量 |

若已有管道能安全复用仓库托管身份，确认同仓库其他分支的权限风险，并在目标端用受限账号、独立目录、上传来源与范围校验隔离。缺少隔离时用按目标管理的专用凭据。**本套 SFTP 模板默认仍用独立的上传和状态密钥。** 要切换至托管身份，先配对修改客户端和服务端策略，完成拒绝测试及真实 Runner 预检，不能只删变量。

如确需本地交接公钥，核对完成并获得文件写入授权后，在 `--ssh --fetch` 命令加 `--public-key-file /approved/outside-repo/runner.pub`。只在仓库外已有目录创建新文件，不覆盖。独立核对指纹，再由已授权的管理通道安装。无工具时由管理员在 Repository settings → Pipelines → SSH keys 对照公钥和 Known hosts，在 Deployments → 目标环境 → Variables 核对变量名及保护状态。只回传脱敏结果即可，用户不需要把公钥或变量内容粘到聊天。

## 管理机、Runner 和目标站各核对一次

1. 管理机的 `known_hosts` 影响本机 SSH。Bitbucket Runner 的信任记录单独核对。没有本机条目可向用户核对独立来源的指纹，再使用本次临时信任文件严格比对。无需改全局设置，不能用关闭校验代替确认。主机换了就重新核对地址、端口、账号、密钥别名、指纹和站点归属。仅有登录权限不足以证明主机正确。
2. 用户入口、接口地址与源站分别记录。获准只读核对后，按入口域名和端口确认实际虚拟主机、目录或上游，复核首页、入口资源与路径。先分清独立站点、同机共享目录、反向代理或 CDN。域名解析和 HTTPS 响应不能单独决定管理地址。
3. 可从已授权的 Pipelines REST 查询托管 SSH 公钥，或由平台管理员核对指纹。无浏览器控制也可完成。公钥不能替代 Runner 的主机信任记录。管理密钥不上传给 Runner，不覆盖其他环境共用的托管密钥。发布服务回查身份单独按目标授权并安全交接，凭据不进入清单、聊天、CI 日志或临时明文文件。交接验收并获准后清理临时材料。

参考 [OpenSSH 主机信任文件](https://man.openbsd.org/ssh_config#UserKnownHostsFile)、[Bitbucket Runner 主机信任](https://support.atlassian.com/bitbucket-cloud/docs/set-up-pipelines-ssh-keys-on-linux/#Update-the-known-hosts) 和 [Pipelines REST](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-pipelines/)。

## Git 的 22 端口连接失败

只针对 Bitbucket Cloud 的 Git 传输连接失败，先验证网络政策允许使用备用 SSH 服务。认证失败、仓库权限不足或主机指纹冲突时先处理原因。独立核准 `[altssh.bitbucket.org]:443` 的主机密钥后，用一次性命令核对同一分支。保留原 remote 和全局 SSH 设置。

```sh
git -c core.sshCommand="ssh -o BatchMode=yes -o StrictHostKeyChecking=yes" ls-remote ssh://git@altssh.bitbucket.org:443/team/app.git refs/heads/main
```

自定义 SSH 身份、堡垒机或已有 `core.sshCommand` 时保留对应约束。若首次推送结果不明，先核对远端 SHA 和运行记录。仍需推送且已有明确授权时使用同一已核实地址和明确 refspec，推完回读。这个地址只服务 Git，不能替换部署服务器的 SFTP 地址。

参考 [Pipelines REST](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-pipelines/)、[分支 API](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-refs/)、[API 令牌](https://support.atlassian.com/bitbucket-cloud/docs/using-api-tokens/)、[SSH 备用端点](https://support.atlassian.com/bitbucket-cloud/kb/port-22-is-blocked-on-local-network/) 与 [官方主机密钥说明](https://support.atlassian.com/bitbucket-cloud/docs/configure-ssh-and-two-step-verification/)。
