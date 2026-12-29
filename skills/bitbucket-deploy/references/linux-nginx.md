# Linux + Nginx 接入手册

先判断已有站点怎么运行。已经有可靠发布服务、制品库或容器编排时，优先沿用它的版本、健康检查、审批和回滚接口。只为缺少对应能力的环境新增组件。以下命令面向有授权的运维人员，按每一步给用户实际值和结果，禁止整页粘贴执行。示例使用 `team/app`、`QA East`、`qa-east`、`site-qa`，不同项目和环境必须隔离。标有“写入”的每个独立动作都适用已选操作方式。

## A. 接管已有站点，先保留原发布方式

### A1. 在本机确认连接身份

先从资产清单确认域名、环境、原站 IP、堡垒机、SSH 别名和主机指纹。新主机的公钥指纹由运维通过独立可信渠道核对。使用已有配置做只读连接，例如 `ssh -o BatchMode=yes -o StrictHostKeyChecking=yes qa-origin 'id'`。成功标准是身份和目标相符。指纹变化、仅有 SFTP、无运维权限或无法确认主机时，改走运维协作，不放松校验。不要让用户发送私钥。开发机、Runner、服务器到 Bitbucket API 的连接分别验收。

### A2. 在目标机查实际入口，只读

逐项检查。下面以系统服务为例，先比对 master 进程实际使用的二进制、`-c`、`-p`、运行命名空间和配置路径。面板、OpenResty、容器或多实例须在对应实例和配置源检查，修改面板生成文件前确认它是否会被覆盖。

```sh
systemctl show nginx -p ActiveState -p MainPID -p FragmentPath
ps -C nginx -o pid,ppid,user,comm
ss -lnt
sudo nginx -t
```

在服务器本地查看与该虚拟主机相关的配置。需要展开 include 时，在受控终端运行 `sudo nginx -T 2>&1 | less`，只记录脱敏后的目标文件、监听、域名、location、根目录或上游。不要把完整输出贴进聊天、CI 日志或工单。`-T` 展示磁盘配置，可能含密钥或尚未加载的修改。对照最近成功重载、软链接、现网请求和实际服务。若存在未生效的无关修改，暂停重载，先找维护人确认。[Nginx 参数说明](https://nginx.org/en/docs/switches.html)

| 现场特征 | 核对和保留 | 接管策略 |
| --- | --- | --- |
| `root` / `alias`，静态站或 SPA | 逐个 location 查路径替换、入口、子路径、try_files、缓存头、资源前缀、反代 API 和软链真实目标 | 优先复用现有版本机制。实体目录按下文验证原路径交换或另建受控入口，确认影响后再切换 |
| `proxy_pass` / upstream，Java、Node 或容器 | 服务单元、JAR/镜像摘要、外置配置、监听端口、WebSocket、健康检查、负载均衡节点 | 保留反代。用已有滚动发布或在空闲端口启新实例，就绪后逐节点切流，保留旧实例供回切。避免新旧消费者重复处理队列 |
| `fastcgi_pass`，PHP-FPM | 实际套接字、pool 身份、PHP 版本、`SCRIPT_FILENAME`、public、共享上传、会话、日志和队列 | 只替换不可变代码，保留共享目录和机密配置。核对软链、OPcache、FPM 和常驻任务是否需要受控平滑更新 |
| 面板、Ingress、CDN、多个源站 | 配置真正的维护位置、证书续签、WAF、回源 Host、健康摘流和缓存策略 | 按管理平台改源配置。先单节点验证，再逐个放量，最后验证真实域名。禁止直接覆盖面板或编排生成的文件 |

### 从构建命令判断页面和接口

1. 记录用户原样 URL，包括协议、端口、路径和尾斜杠。追踪目标提交的实际构建脚本、工作目录、构建模式、加载的环境文件、CI 覆盖、前端资源 base、路由基址、请求客户端及产物输出目录。`inspect_repo.py` 的 `vite_builds` 只提供候选文件与变量名，不能证明配置一定生效。不要执行仓库脚本来做首轮发现。旧注释、历史配置与页面标题只能当线索。
2. 获准进入现场后，分别列出页面入口、资源目录、接口前缀和后端目标。按实际 Host、SNI、端口、location 优先级、`root` / `alias`、`try_files`、重写规则和 `proxy_pass` 的路径映射核对。必要时对照现用产物中的公开配置，避免把 API URL 当成页面入口。
3. 先请求用户原地址。出现 404 或跳转，单独测试带斜杠、明确的入口文件和实际引用的 JS、CSS，保留各自结果。不要给资源手工补前缀来冒充页面可用。站点返回同一 HTML 也可能是 SPA 兜底。检查响应类型、实际字节和目标产物。只对已批准的安全、只读接口另做业务核对。未登录时的预期响应仅说明路由可达。
4. 共享路径意味着可见内容会一起变化。记录哪些别名可直接读取文件，哪些是业务入口，是否存在别的写入者。用户已确认接管且只有遗留别名时说明这一副作用，保留相关配置，不强制拆站。若影响另一业务站、独立维护者或未知写入者，停在切换前，只确认差异。不能从一个 404 推断该路径已废弃。

**静态站字节核对**　从已审核的 Web 草稿根目录运行。多环境时将下面的 `server/linux` 改成 `server/<scope>/linux`。用访问者原地址和可信版本目录替换示例。部署目录中的 `index.html` 须对应页面内容。

```sh
python3 -I -B server/linux/verify_site.py https://site.example.org/index /srv/approved/dist --require js --require css
python3 -I -B server/linux/verify_site.py https://site.example.org/app/ /srv/approved/dist --public-base /app/ --origin-ip 192.0.2.10 --require js
```

同一入口分别按正常 DNS 和 `--origin-ip` 指定源站比对，后者保留原 Host 与 TLS 校验。既有明文站点只有明确指定 `--allow-http` 才允许，不能传凭据。只给项目确实要求的类型加 `--require`。工具从入口解析同源外部脚本、模块预加载与样式表，逐个检查 HTTP 200、类型及 SHA-256 对应的原始字节。响应受限于每件 16 MiB、最多 64 个入口资源。跨域、动态参数、重定向、特殊编码、按需路由和服务端渲染需要另配探针。地址中的 `#` 片段只由前端解析，不会发送给服务器。工具不执行 JS，不代表路由交互、登录或业务功能已通过，也不能验证 Java、PHP 服务已就绪。

### A3. 找到当前版本、数据和所有发布入口

从上一步得到真实路径。以下只对已确认的目标执行，`site` 用现场值。检查执行身份逐级可遍历、空间和 inode 够用。SELinux、ACL、挂载读写、容器绑定和 Nginx 的 `disable_symlinks` 也会影响结果，不用全局放权解决。

```sh
site=/srv/www/site/current
readlink -f -- "$site"
namei -l -- "$site"
df -Pk -- "$site"
df -Pi -- "$site"
```

找出原来谁在什么条件写入。检查有关仓库的 Pipelines、Jenkins、面板任务、Webhook、定时器、部署脚本、人工 rsync、SFTP 监听目录和待重试任务。确认哪些目录是持久数据，哪些脚本会迁移数据库。记录旧入口停用和恢复的准确动作，选择能控制旧任务的人和回滚负责人。

先取得线上版本指纹。示例通过 HTTPS 的真实 Host 和 SNI 定向核对单个源站。换成已确认的域名和地址，在 Bash 开启管道错误传播。再去掉 `--resolve` 从正常访问路径复测，验证关键资源或只读版本接口。静态引用文件不能返回 HTML。动态渲染、CDN 压缩或注入时按项目选择稳定版本标识。

```bash
set -o pipefail
curl -fsS --max-time 10 --resolve site.example.org:443:192.0.2.10 https://site.example.org/ | sha256sum
sha256sum -- "$site/index.html"
```

线上版本须能由可信构建记录、摘要、服务版本或镜像关联到准确 SHA。未知时先保留可回退的旧版本，不用当前分支头伪造已验收标签。已排查全部旧渠道并证实无受管历史时，由管理员显式登记初始目录、指纹和回退点。首次获准的手动发布默认智能转全量，验收后才写标签。曾有验收历史但记录丢失时先恢复，不能按新站登记。

### 接管前先检查安装和恢复

以下是正式接管前按适用项执行的检查。先固定已审核的程序和策略，在隔离区核对；不要直接执行上传区、未审查仓库或目标站点内的代码。

| 检查 | 必须取得的证据 | 失败时的动作 |
| --- | --- | --- |
| 旧站保全 | 冻结旧写入并排空队列后，记录原目录的目标、内容树摘要、所有权和属性。独立备份不可变文件，逐文件核对，还原演练通过 | 继续由原渠道提供旧版本，停止新发布。共享数据、上传物、会话和数据库另行保护 |
| 安装完整性 | 上传策略、来源核对、授权、收件、状态和实际适配器均已安装在受控目录。以真实服务账号检查读取权限和导入路径，验证目标范围及拒绝场景 | 缺少上传规则或运行身份读取失败时先补正并重验，不等到 Runner 构建后才发现 |
| 服务启动顺序 | 使用目标机相同版本的 `systemd-analyze verify` 检查整组候选单元及引用。比对 `After`、`Before`、`Requires`、挂载点、事件监听、开机恢复和异常退出路径。另验真实依赖顺序及中断恢复 | 有排序环、依赖缺失或旧系统不支持的指令时先修复。在临时区复演，不能重启线上服务试错 |
| SSH 隔离 | 配置前后用相同连接条件对比管理账号、已有传输账号和新账号的有效策略。保留已登录会话与带外恢复通道 | 其他账号策略变化时先查 Match 范围和顺序，禁止直接重载 |
| 旧版等价与新版本验收 | 新通道先提供完全相同的旧版。原始 URL 与必需资源在切换前后均一致，再做真实 Runner 连接预检。仅在实际发版获准后切换新产物，复验回执、站点和部署记录 | 失败按原版本和实际服务状态恢复并复验，回执不明先对账，同一请求不盲重发 |

**核对已安装组件**　从已审核的完整发布草稿运行，只读比较单目标安装目录下的核心文件与策略字节。多目标替换为实际的 `server/<scope>/linux`。项目已改造目录结构或策略时使用逐项审核过的部署清单，另核对项目适配器、环境文件和单元文件。不能为了匹配示例覆盖现有策略。

```sh
python3 -I -B server/linux/check_takeover.py --installed /etc/bitbucket-deploy/qa-east
```

**可选的 Linux 原子交换演练**　只有原入口是实体目录、计划保留原路径且原发布服务没有现成操作时才需要。取得隔离写入权限后，在与入口同一挂载点、由当前执行账号拥有、权限 0700 的独立演练区运行。不得传入线上根目录、真实版本目录或共享写入区。检查返回的设备号与预定位置，并核对挂载点与安全策略。

```sh
python3 -I -B server/linux/check_takeover.py --exercise-at /srv/approved/scratch
```

工具只在临时子目录创建样本，用 `renameat2(RENAME_EXCHANGE)` 演练目录与链接交换再原路复原。它不会接管真实目录。运行库或文件系统不支持时换用现有经验证的发布服务，或在获准后配置独立版本入口。不能先移走线上目录再补链接。实际切换须验证锁、同挂载点、独立备份、既有写入停止、原子替换、中断恢复和旧版等价。旧版可读才继续，保留回退点。Nginx 配置无变化时无需为更换文件强行重载。

### A4. 并行验证，单方发布

协议 2 的静态站可按 `server/static_site.py` 使用 `current → releases/<版本>`，先在临时副本检查入口、API 环境和资源，再接项目实际 Host、TLS 和资源比对。受控收件程序仅在请求原子改名后调用 `receive_once.receive`。发布程序的私有目录、状态导出、只读回执、上传区、请求区、站点目录互不包含。为状态读取另配只读账号。`preflight.sh` 只写连通性报告，验收快照还要在 300 秒内由 `ReleaseState.refresh()` 独立更新。核对长构建和手动等待后的时效。

1. **保全现场（写入）**。在不被 Nginx include 的受控备份目录保存涉及的真实配置文件、链接目标、权限、当前不可变版本及旧任务设置，验证可恢复。共享数据及数据库由原维护流程备份。不可逆迁移要单独安排，先验证旧版兼容。
2. **隔离试跑（写入）**。新流程先在临时副本演练失败和恢复。只配置不发布时，在获准的只读预演或仅构建后停止。另获上传授权才把制品传到旧任务绝不会监听的候选区。不得直传站点目录。用只绑定本机的独立入口或上游节点检查首页、入口资源、深层路由、关键 API、错误日志、权限和回退。旧发布仍是唯一写入线上版本的入口。
3. **交接窗口（写入）**。取得对应授权后冻结旧触发器，排空运行中和重试队列。再次核对当前版本、分支头、配置摘要和备份，取得环境锁。若旧版已变化，重新比较和验收。保留旧配置但不同时启用两个写入者。
4. **切换（写入）**。已有原子发布脚本时优先复用。保留原入口时按前述验证过的原子切换方案接管。若另建入口，先在新位置让 `current` 指向已验证的原版副本，验证等价后才改站点路径。修改 Nginx 后先用对应实例执行 `nginx -t`，成功再独立授权执行 `systemctl reload nginx` 或平台等价动作。单纯替换静态链接且配置未变时先实测，按缓存策略决定是否需要重载。
5. **验收与恢复**。逐个源站和真实域名比对版本、资源、接口、错误率和日志。通过才写回执及基准，随后保留按环境手动发布。失败先阻止新任务和重试，持锁回切旧链接、恢复原 root 或路由到旧上游。恢复配置后再次检查语法并按需重载，核对旧版服务后再按授权恢复旧触发器。未知结果先对账。禁止把回退代码当作已恢复数据库。观察期结束后另行决定旧凭据撤销和版本清理。

## B. 新站初始化或补齐旧站缺失的组件

### B1. 在本机生成候选，先不触发部署

用 `python scripts/render.py web "QA East" draft --id qa-east` 生成。`draft/server/linux/` 有预检设置、systemd 服务和定时器、SFTP 规则。Web 另有本机预览虚拟主机与静态 HTTPS 探针。上面的简例只含暂存。配置完整发布能力时，即使本次不发布也要追加 `--repo team/app --branch dev --release-scope site-qa --tasks my-tasks.json` 生成完整草稿。替换已验证的任务文件，接入受信发布端且获准后才启用。默认草稿中的 `REPLACE_REPO` 和所有占位项都要替换。短 ID 要同时满足主机账号和平台限制，多应用不能共用 qa-east 这个示例 ID。

### B2. 在服务器准备账号与目录（写入）

确认操作系统、包管理器和服务管理方式。若没有 Nginx，先查端口占用及安装包是否会自动启动默认站点，按发行版安装并核对版本。已有 Nginx 不重装。先查 `getent passwd bb-upload-qa-east` 和 `getent passwd bb-release-qa-east`，并确认路径空闲。已有同名账号或目录不直接接管。以下为使用 GNU 工具和 systemd 的新机示范。每次只执行获准的一项。账号使用本机有效的 nologin 程序，确认 SSH/PAM 策略允许目标公钥的受限 SFTP。

```sh
sudo useradd --system --user-group --no-create-home --home-dir /incoming --shell /usr/sbin/nologin bb-upload-qa-east
sudo useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin bb-release-qa-east
base=/srv/bitbucket/qa-east
sudo install -d -o root -g root -m 0755 "$base" "$base/sftp"
sudo install -d -o bb-upload-qa-east -g bb-release-qa-east -m 2750 "$base/sftp/incoming"
sudo install -d -o bb-release-qa-east -g bb-upload-qa-east -m 0750 "$base/sftp/status"
sudo install -d -o bb-release-qa-east -g bb-release-qa-east -m 0750 "$base/site" "$base/site/releases"
sudo install -d -o root -g bb-release-qa-east -m 0750 /etc/bitbucket-deploy/qa-east
```

用 `namei -l` 检查整个 chroot 路径均由 root 拥有且组和其他人不可写。只给站点进程对公开版本的必要读取和逐级遍历权限，用真实运行账号检查。仅暂存时上传身份只能写 incoming，不能写 status、线上目录、脚本或策略。发布身份须能读取上传者创建的目录和文件，实测 setgid、umask 和客户端保存模式。若需清理/搬出，使用独立受控接收服务，先复制到私有目录再校验。启用发布时另建与 incoming 同隔离方式的 requests 和与 status 同隔离方式的 results，防重放记录及可选批准文件另放 chroot 外的私有目录。

**完整发布额外目录**。只暂存的项目跳过本段。下面延用上面的 `base`、新建账号和环境名。先核实无同名账号或目录，再逐项按授权操作。现有站点按现场映射，不能直接用这些命令改变原文件权限。

```sh
sudo useradd --system --user-group --no-create-home --home-dir /status --shell /usr/sbin/nologin bb-status-qa-east
sudo install -d -o root -g root -m 0755 "$base/readonly"
sudo install -d -o bb-release-qa-east -g bb-status-qa-east -m 0750 "$base/readonly/status"
sudo install -d -o bb-upload-qa-east -g bb-release-qa-east -m 2750 "$base/sftp/requests"
sudo install -d -o bb-release-qa-east -g bb-upload-qa-east -m 0750 "$base/sftp/results"
sudo install -d -o bb-release-qa-east -g bb-release-qa-east -m 0700 "$base/private"
```

| 发布服务路径 | 角色与验收 |
| --- | --- |
| `$base/sftp/status/preflight` | 传输预检。上传身份只能读，发布账号按需更新 |
| `$base/readonly/status` | `status_dir`。独立只读账号看到的 `/status`，仅含 `accepted.json` 和可选 `checks.json` |
| `$base/sftp/incoming` 与 `$base/sftp/requests` | `incoming_dir` 和 `requests_dir`。上传账号可写，发布账号读取 |
| `$base/sftp/results` | `results_dir`。只读回执。发布服务创建，上传账号读取 |
| `$base/private` | `private_dir`。私有状态、版本证据和消费记录。启用单次批准时 `--state` 必须是同一个目录 |
| `$base/site` | 仅用于示例布局。静态站的 `site_root`，由发布服务账号控制 `releases/` 和 `current`。使用具体服务账号的只读 ACL 验证 Nginx 能逐层遍历、读取资源且不能写入，禁止将 Web 服务加入可读私有文件的发布组 |

### B3. 配置传输身份（写入）

先核对已有仓库托管公钥、受限身份、主机信任和实际使用的脚本。已有通道满足隔离和来源校验要求时可保留，不自动重置密钥。以下按模板的独立上传与只读状态身份举例，只补缺失项。管理私钥不进入 Runner。

1. 在可信工作站为本环境使用独立部署密钥。优先使用已有密钥管理服务。新建时可运行 `ssh-keygen -t ed25519 -f ~/.ssh/bb-qa-east -C bb-qa-east`，先确认路径不存在。只把 `.pub` 公钥交管理员。模板非交互使用密钥，带口令的密钥须接入支持解锁的受控代理并相应调整实现。
2. 管理员按 `server/linux/sshd-match.conf` 把公钥装到 `/etc/ssh/bitbucket-keys/bb-upload-qa-east`，由 root 管理且目标用户可读。核对 Match 顺序、Include 位置、密钥源和现有账号限制，先备份再合并到有效配置末尾。不要在全局设置之前插入 Match 块。[OpenSSH 配置说明](https://man.openbsd.org/sshd_config)
3. 正式配置使用第二把独立密钥，公钥示例路径 `/etc/ssh/bitbucket-keys/bb-status-qa-east`。合并 `server/linux/sshd-status.conf` 中的独立账号规则。它使用单独的根目录和 [OpenSSH 只读选项](https://man.openbsd.org/sftp-server.8) `internal-sftp -R -d /status`。目录中禁止放任何私有配置。若宿主不支持该选项，先做等效隔离再接入。
4. 保持原管理会话和带外恢复通道。先 `sudo sshd -t`，再用 `sudo sshd -T -C user=bb-upload-qa-east,host=runner.example.org,addr=192.0.2.20` 代入真实来源检查生效规则。对 `bb-status-qa-east` 重复核对，确认只读目录、强制命令和禁止转发均生效。核对管理员不受影响。检查失败恢复备份，不重载。确认后单独平滑重载本机实际的 ssh 或 sshd 服务，另开管理会话验证，原会话先不关。
5. 在部署环境的安全变量中配置 `ALLOWED_BRANCH`、`SFTP_USER`、`SFTP_HOST`、`SFTP_PORT`、核对过的 `SFTP_KNOWN_HOSTS` 和 Secured 的 `SFTP_KEY_B64`。Base64 仅是编码，私钥及其编码都不进对话、仓库和日志。确认目标环境的权限限制实际生效。协议 2 另设 `STATUS_HOST`、`STATUS_PORT`、`STATUS_USER`、`STATUS_KEY_B64`（Secured）和 `STATUS_KNOWN_HOSTS`，绑定专用只读身份。用严格主机校验的 SFTP 验证登录与目录映射，只读账号必须读得到新鲜快照，无法访问 incoming、requests、站点或私有状态。只在获准的独立测试目录实测写入拒绝、上传、重命名和清理。

### B4. 准备新站入口（写入）

没有线上版本时先按人工初始化流程将已审核的候选安全解包至独立、不可变的版本目录，创建 `current` 链接。不要把上传者可写目录当作 Web 根。核对 Nginx 用户能读首页与静态资源。新静态 SPA 可参考 `server/linux/nginx-shadow.conf`，先检查回环端口 18080 空闲且 include 位于 http 上下文。已有站点用独立候选链接或测试实例，不修改线上 current。该模板不包含真实域名、TLS、API 或 PHP 处理规则。

先检查语法，按授权加载后从同机执行 `curl -fsS -H 'Host: qa-east.example.invalid' http://127.0.0.1:18080/`，比对页面、静态文件、深层链接和不存在资源的 404。失败恢复配置并复测。真实入口需另按项目配置证书、域名、回源与 API。未准备好正式 HTTPS 时使用适配的隔离探针，不得伪造 PASS。新站没有旧版时提前准备撤流或维护页。

### B5. 定时生成预检报告（写入）

在服务器受控草稿的 `server/` 目录中，检查 `linux/preflight.env`，填好仓库、容量下限、目录、运行时探针参数。预检用生成的 `preflight.sh`，里面的环境 ID 已绑定。默认 `web-runtime.sh` 探针仅适用于 443 端口、可直连的 HTTPS 静态站，要求首页和一个稳定资源均不超过 16 MiB 且内容与本地一致。`ASSET_PATH` 填相对路径，例如 `favicon.ico`，不含开头斜线。补验 API 和路由。其他端口的静态站可按前述 `verify_site.py` 做独立核对。接入 `runtime-check.sh` 时须符合预检时间与身份限制。Java、PHP、动态站、容器请实现相应 `runtime-check.sh`，失败返回非零。按服务身份测试，不能依赖登录环境。

```sh
cfg=/etc/bitbucket-deploy/qa-east
sudo install -o root -g bb-release-qa-east -m 0750 preflight.sh "$cfg/preflight.sh"
sudo install -o root -g bb-release-qa-east -m 0750 linux/web-runtime.sh "$cfg/runtime-check.sh"
sudo install -o root -g bb-release-qa-east -m 0640 linux/preflight.env "$cfg/preflight.env"
sudo systemd-analyze verify linux/bb-preflight-qa-east.service linux/bb-preflight-qa-east.timer
sudo install -m 0644 linux/bb-preflight-qa-east.service /etc/systemd/system/
sudo install -m 0644 linux/bb-preflight-qa-east.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start bb-preflight-qa-east.service
```

查看 `systemctl status bb-preflight-qa-east.service` 和 `/srv/bitbucket/qa-east/sftp/status/preflight`。期望退出码 0，报告只有 `PASS team/app qa-east web <Unix秒>` 一行。失败检查服务身份、路径和探针日志。优先按需预检。定时器会周期运行探针、消耗主机资源并产生服务日志，无法自动刷新协议 2 验收快照。确认频率、负载、日志保留及停用方式并获得对应授权后，才执行 `sudo systemctl enable --now bb-preflight-qa-east.timer`。用 `systemctl list-timers bb-preflight-qa-east.timer` 和前后两次报告确认时间戳更新。回退时停用新增定时器、恢复旧单元与配置、重载单元定义并让过期报告失效。不要留旧 PASS 继续被采信。

### B6. 从真实 Runner 收尾

在授权范围内运行“选择检查任务”“仅构建”“检查环境”和“预演…发布”。按实际应用与环境后缀核对分支、环境和结果。“构建并暂存”包含真实上传，单独获准后才执行并确认原站未变化。`server/authorize_release.py` 和 `verify_upload.py` 只负责校验。启用真实发版前还需接入受控发布服务，验证独占锁、请求消费、防重放、安全解包、原子切换、健康检查、回退和回执。未完成时保留发布草稿和阻塞清单，不激活正式入口。禁止让上传账号直接切站。
