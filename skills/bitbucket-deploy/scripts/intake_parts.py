"""Small independent answers for the offline intake. No I/O or inference of authority."""
import re

DUAL = 'configure-release'
PERMISSION = {'allow':'允许', 'deny':'不允许'}
ACTIONS = {
    'local': ('修改本地仓库', '只修改本次目标的文件并做本地验证。'),
    'commit': ('提交到本地', '仅提交已审阅文件。提交和推送分开决定。'),
    'push': ('推送目标分支', '推送可能触发现有 CI 或发布。先核对触发规则。'),
    'platform': ('更改 Bitbucket 设置', '只涉及选定仓库及目标环境。不能扩大到账户或工作区。'),
    'inspect': ('只读检查目标主机', '核对站点、目录、写入者和回退条件。不会修改服务器。'),
    'server': ('更改目标主机配置', '仅在只读核对和影响复核后安装或调整目标发布程序。'),
    'checks': ('运行云端检查或预检', '独立启动检查有可能消耗构建额度。'),
    'build': ('单独运行云端构建', '仅构建的独立运行。发布自带的构建无需在此重复授权。'),
    'publish': ('手动发布一次', '只对本次选定目标生效。必须通过所有门禁，禁止自动重试。'),
    'rollback': ('发布失败时回退', '仅限本次发布的已验证前一版本，不能借此重发。'),
}
CONFIG = ('local', 'commit', 'push', 'platform', 'inspect', 'server', 'checks', 'build')
SCOPES = {
    'ci': ('local','commit','push','platform','checks'), 'draft': (),
    'configure': CONFIG, 'release': ('inspect','publish','rollback'),
    DUAL: CONFIG + ('publish','rollback')
}
# The UI and CLI both consume these definitions. Visible controls never infer permission.
GROUPS = {
    'scope': '本次范围与分工', 'repo': '仓库与版本', 'access': '账号与平台能力',
    'project': '项目与检查', 'environment': '部署环境与构建', 'host': '页面与部署位置',
    'connection': '管理连接与流水线身份', 'legacy': '既有部署交接',
    'policy': '发布规则与验收'
}
CATEGORY = {
    'operator':'scope','boundary':'scope','repo':'repo','branch':'repo','sha':'repo',
    'project':'project','existing':'project','tasks':'project','environment':'environment',
    'build':'environment','kind':'legacy','policy':'policy','recovery':'policy'
}
DEFER = '请 Agent 只读核实'
SSH = ('connection.method','ssh')
MIGRATION = ('kind','migrate')
PARTS = {}


def add(key, title, help, *, options=None, optional=False, when=None, lookup=False, hint=''):
    PARTS[key] = dict(title=title, help=help, choices=options or {}, optional=optional,
                      when=when, lookup=lookup, placeholder=hint)


for action, (title, tip) in ACTIONS.items():
    add('boundary.'+action, title, tip, options=PERMISSION, optional=action=='build')
add('boundary.limit', '次数、费用与排除项', '补充本次不可触及的目标或费用限制。限制不能授予上面未选的操作。', optional=True, hint='例如不付费扩容，不修改其他环境')
add('boundary.draft', '草稿交付范围', '说明允许生成的隔离目录和预期文件。只给草稿不能推送或上线。')
add('access.identity','当前登录主体','由 Agent 从已授权集成核对，填账号别名或脱敏标识。')
add('access.role','仓库角色','填本人对这个仓库的权限。工作区管理员和仓库管理员分开看。',
    options={'admin':'仓库管理员','write':'可写入','read':'只读','custom':'自定义角色'})
add('access.capabilities','工具实际可用操作','记录本次集成能读、能改、能运行的范围。不能用试写探测权限。',hint='例如能读仓库和运行记录，不能管理变量')
add('access.quota','构建额度与超限行为','仅在会使用云端构建时核对。看不到余额就写明已知限制，不能默认允许额外计费。', optional=True)
add('project.module','目标模块','填仓库内的模块路径，根目录可写 . 或项目根目录。',hint='例如 services/api 或 .')
add('project.toolchain','运行时与工具版本','由 Agent 依据同一提交的项目配置填写。',hint='例如 JDK 21、Maven Wrapper')
add('project.install','依赖安装与锁定','记录实际安装命令、锁文件和一致性结论。')
add('existing.entrypoints','已有运行入口','核对仓库 YAML、导入的配置和最近的运行。')
add('existing.effects','推送和运行的副作用','确认会执行哪些检查、是否自动部署或重复消耗额度。')
add('tasks.trigger','检查触发条件','按项目核对 push、PR、手动入口与分支。')
add('tasks.checks','检查任务','列出项目实际具备的检查。按真实脚本区分 lint、测试与其他任务。')
add('tasks.skip','跳过条件','按项目的构建输入、依赖和多提交情况设置。',optional=True)
add('tasks.cache','缓存策略','注明缓存内容、缓存键和失效条件。',optional=True)
add('tasks.params','运行参数','补充可选任务与默认值。禁止填入变量值或凭据。',optional=True)
add('environment.name','原生环境名称','从 Deployments 核实精确名称，含大小写和空格。')
add('environment.type','环境类型','核对环境类型和真实用途。',options={'Test':'测试','Staging':'预发布','Production':'生产'})
add('environment.id','环境标识','Agent 从所选仓库读到的环境 UUID 或脱敏标识。新建环境由 Agent 在获准创建后核对。',optional=True)
add('build.command','构建命令','从对应模块脚本核对真实命令。',hint='例如 ./mvnw package')
add('build.profile','构建环境或配置','填本项目的 mode、profile 或参数名。不要粘贴配置值。',optional=True)
add('build.artifact','产物位置','填静态目录、JAR、镜像或其他实际产物路径。',hint='例如 dist/web 或 target/app.jar')
add('host.page','服务入口','填写用户实际访问的页面或服务入口，保留路径、端口和末尾斜杠。',hint='https://app.example.org/')
add('host.login','登录或健康检查路径','按项目填写页面路径或服务的只读探针。',optional=True,hint='/login 或 /health')
add('host.api','接口地址或前缀','仅前后端分离时填写。不要将 API 地址推断成页面入口。',optional=True,hint='/api/')
add('host.root','部署目录或目标服务','不清楚时可请 Agent 在得到只读许可后核实。未核对前不能上传。',lookup=True,hint='/srv/www/app 或服务别名')
add('connection.method','管理通道','选择当前项目实际用的管理方式。',options={'ssh':'SSH / SFTP','platform':'托管平台','other':'其他运维通道'})
add('connection.address','源站地址或平台目标','运维台账中的 IP、可信 SSH 别名或平台资源标识。独立于页面域名。',hint='例如 app-origin')
add('connection.port','SSH 端口','仅填写实际 SSH 端口，不能拿网站端口代替。',when=SSH,optional=True,hint='例如 22')
add('connection.user','SSH 登录用户','确认管理密钥对应的用户名，不从上一个站点复制。',when=SSH,hint='例如 deploy-admin')
add('connection.key','本机密钥路径或身份别名','只填文件路径、SSH 代理别名或运维负责方。绝对不要粘贴密钥内容。',when=SSH,hint='例如 ~/.ssh/site-prod.pem')
add('connection.trust','管理端主机指纹来源','已有固定记录、受信控制台或其他独立来源。仅看到网络提示不能作为已核验。',when=SSH)
add('connection.runner','流水线上传身份','核对实际 Runner 连接、目标主机信任及受限权限。管理端能登录不会自动授权 Runner。',lookup=True)
add('connection.verifier','服务端只读身份','如果发布程序要回查流水线，说明目标专用身份状态或交接方式。不能填令牌值。',optional=True,lookup=True)
add('connection.variables','变量名与作用域','仅填所需名称、作用域和受保护标志，禁止填值。',optional=True)
add('policy.start','发版触发方式','新增部署建议手动启动。沿用自动部署须核实现有条件和授权。',options={'manual':'手动启动','auto':'按项目自动触发','existing':'保留已核实的现有方式'})
add('policy.approval','手动审批策略','直接发布仍要验证来源、版本和产物。既有审批不能凭环境名放开。',
    options={'direct':'启动后直接发布','keep':'保留已核实的现行审批','approval':'需要人工批准','custom':'按项目规则办理'})
add('policy.rules','已有权限和审批细则','补充实际运行人、分支限制或必须满足的批准条件。',optional=True)
add('recovery.accept','验收标准','明确怎样才算成功。前端可指定线上资源与构建产物逐一一致。')
add('recovery.fallback','失败时如何恢复','接管旧站核实可恢复副本，新站明确如何撤流。现场证据可由 Agent 先查。',lookup=True)
add('recovery.owner','回退负责人','说明恢复负责人或值班角色。',optional=True)
add('legacy.channel','旧发布渠道','从最近发布记录确认人工上传、旧任务或原生发布系统。')
add('legacy.version','旧版依据','填验收版本、现网摘要或可保全的副本，不为旧手工站点猜 Git 提交号。',optional=True,lookup=True)
add('legacy.writers','其他写入者与共享路径','确认是否共用目录，是否有自动任务或其他项目写入。',lookup=True)
add('legacy.window','手工停写与接管窗口','确认原渠道何时停写，谁负责恢复。',hint='例如值班人确认接管期间暂停人工上传')


def base(key):
    return key.partition('.')[0]


def expand(order, intent, kind):
    for key in order:
        if key == 'boundary':
            if intent == 'draft':
                yield 'boundary.draft'
            else:
                for name in SCOPES[intent]:
                    yield 'boundary.' + name
            yield 'boundary.limit'
        elif key == 'kind':
            yield key
            if intent != 'draft':
                yield from (k for k in PARTS if base(k)=='legacy')
        else:
            parts = [k for k in PARTS if base(k)==key]
            yield from parts or [key]


def metadata(key, kind):
    result = {**PARTS.get(key, {}), 'group': CATEGORY.get(base(key),base(key))}
    if key == 'kind':
        result['choices'] = {'new':'确认没有旧部署','migrate':'接管已有部署'}
    if kind == 'unknown' and base(key)=='legacy':
        result['when'] = MIGRATION
    return result


def active(data, key):
    when = metadata(key, data['kind']).get('when')
    return not when or data['fields'].get(when[0], [''])[0] == when[1]


def choices(key):
    return metadata(key, '').get('choices', {})


def display(key, value):
    return choices(key).get(value, value)


def code(key, text):
    return {title: v for v, title in choices(key).items()}.get(text, text)


def explicit_path(key, value):
    return ((key == 'project.module' and value in ('.','./')) or
            (key in ('host.login','host.api') and value == '/'))


def invalid(key, value):
    if key == 'project.module' and value == '/':
        return '请用 . 表示项目根目录，或填仓库内的模块路径'
    if key == 'host.root' and value in ('/','.','./'):
        return '请核实具体部署目录或目标服务，不能用根路径占位'
    options = choices(key)
    if options and value not in options:
        return '请使用清单中的选项'
    if key == 'connection.port' and not (re.fullmatch('[0-9]{1,5}', value) and 1 <= int(value) <= 65535):
        return '请填 1 到 65535 之间的端口'
    if key == 'connection.address' and ('://' in value or '/' in value or '@' in value):
        return '请填写主机或平台资源标识，网址与用户名分别填写'
    if key == 'connection.user' and re.search(r'[\s@/\\]',value):
        return '仅填写 SSH 登录用户名'
    return ''


def field_help(key, fallback):
    item = PARTS.get(key)
    if not item:
        return fallback
    return (item['title'],item['help'])


def permission_fields(data):
    return {name: data['fields'].get('boundary.'+name, [''])[0] for name in SCOPES[data['intent']]}


IMPACTS = {
    'boundary.local': ('修改项目文件','不能写入仓库。可先说明拟修改的文件和范围。'),
    'boundary.commit': ('提交已审阅的变更','未获准提交，新配置不能形成可推送的版本。'),
    'boundary.push': ('推送目标分支','只能保留本地变更。推送可能触发原有检查或部署，须先查清副作用。'),
    'boundary.platform': ('配置平台设置','无法新增环境或设置变量。已有配置不满足时，运行可能因缺少变量而失败。'),
    'boundary.inspect': ('只读核对主机','不能登录核对目录、共享路径与旧版。可让运维提供脱敏结果。'),
    'boundary.server': ('更改服务器配置','无法安装或调整发布程序。旧规则不兼容时，即使上传成功也可能被拒绝。'),
    'boundary.checks': ('启动云端检查','不能单独发起预检。已授权的本地检查无法证明 Runner 实际连通。'),
    'boundary.build': ('单独启动云端构建','不能独立触发仅构建任务。发布自带的构建按本次发布范围核对。'),
    'boundary.publish': ('启动指定环境的发布','不能启动真实发布或切换流量。预检通过也不能代替发布许可。'),
    'boundary.rollback': ('处理发布失败','不能代为回退。上线前应先明确遇到异常时谁负责恢复、如何恢复。'),
    'host.page': ('核对用户入口','无法区分站点与接口地址，可能把 API 的响应当成发布验收。'),
    'host.root': ('确定上传落点','上传位置未核对，可能覆盖同机的其他站点。'),
    'connection.address': ('确认管理目标','管理连接可能抵达另一台可登录的机器。核对域名和源站后再继续。'),
    'connection.user': ('确认 SSH 身份','无法选择获授权的登录用户，不能核对目录和现有发布方式。'),
    'connection.key': ('建立管理连接','管理身份未确定，不能确认服务器与旧版。请只给本机路径或别名。'),
    'connection.trust': ('核对管理端主机身份','不能确定连到指定服务器。可用独立指纹比对，无需改全局信任库。'),
    'connection.runner': ('核对 Runner 上传通道','本机可登录仍可能发生 Runner 上传被拒，提前构建会消耗额度。'),
    'connection.verifier': ('验证发布来源','服务端可能无法读取实际运行和日志，导致上传后不能切换。'),
    'recovery.accept': ('确定上线验收方式','缺少成功标准，不能确认对外资源或业务是否正常。'),
    'recovery.fallback': ('确认可恢复版本','切换失败后可能无法恢复旧版。先核实旧版副本或撤流方式。'),
    'legacy.window': ('交接旧渠道','人工操作或旧任务可能与新发布同时写入。'),
    'access.quota': ('核对构建消耗','超限可能停跑或额外计费。需要明确本次允许的用量边界。'),
}
