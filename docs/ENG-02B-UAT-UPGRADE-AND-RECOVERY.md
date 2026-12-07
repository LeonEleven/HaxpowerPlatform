# ENG-02B 长期 Local UAT 版本更新与恢复

2026-12-07（Asia/Shanghai），负责人批准 ENG-02B 工程实施。基线 `a63caf6d452429fbe8e686d7ade7ceb2d9318b7b`，分支 `codex/eng-02b-uat-upgrade`，App 0.23.0，风险 L3。实际首次转换须在 PR 合并、main 后置完整 CI 成功、架构审查及负责人专项授权后执行。 [E02 和 E02B 架构决策](ARCHITECTURE-DECISION-RECORD.md#eng-02b-长期-local-uat-受控版本更新)

## 转换契约

首次来源为 V1-17D 精确部署 `c0e9fe5d67542d2d00d16fc99001f0418e800b1e`。后续转换绑定[协议声明](../dev/v1/uat-protocol.json)及新旧实际 Git 对象。转换限向前祖先路径，相同 Compose 模型、上游锁、工具链及 App 安装契约。首期支持 Python、经验证的 DocType 和 Patch。新增 App 资产输入须先登记可恢复的构建与验证路径，V1-18A 资产接入独立验收。

目标须在真实 GitHub main 第一父历史，具有唯一已合并 PR。控制器核对 PR 候选双亲及 Tree、合并结果、`v1-required-gate`、`v1-baseline-result`、Workflow、Event、Run、Attempt、来源和绑定。L1 逐个验证连续普通文档范围及有效前序 L3 工程收据。收据不可取得或不匹配时拒绝计划和执行。恢复使用已经核实的本地记录及 Git 恢复 refs。

锁顺序为转换锁、工作区登记锁、宿主 DEMO 操作锁、容器 DEMO 操作锁。首次切换使用旧版可识别的宿主待处理记录和站点停止阶段。旧工具及同一宿主账号仍拥有 Docker 管理权限，转换期间按指定入口操作。Docker 无法访问时保留待处理状态，连接恢复后确认实际服务状态。转换先停止 Web、Socket.IO、Scheduler 和 Worker，检查 Redis 任务与数据库会话。旧版生成一致 SNAPSHOT，再切换精确目标、重新绑定 Bench 和无状态服务的源文件、迁移并比较业务事实。沿用原库、卷、网络、路径、账号和 generation。私有事实、账户校验材料及配置仅保存在本机。

Frappe 的 `Installed Applications.update_versions` 根据现有 Company 和非管理员系统用户重算原生初始化标记，并刷新 `System Settings.modified`。V1-17D 在初次迁移之后加载合成用户和公司。转换单独核查公司、用户、原生 App 初始化标记及其对应单例字段一致，迁移后必须完成初始化标记。比较保留其他配置、原生权限和数据字段的精确值，记录原始标记与时间。数据库定点列由 MariaDB 返回精确十进制表示。 [锁定 Frappe 的初始化标记实现](https://github.com/frappe/frappe/blob/90c8b61afd60ee49f982ca1a9751008e4ae1e24c/frappe/core/doctype/installed_applications/installed_applications.py)

## 中文日常管理手册

首次安装及转换均须专项批准。先从原路径 fetch 共享 refs，再从已验收管理器提交的独立检出运行安装入口。安装程序重新核对在线证据，校验打包的每个 Git blob。按 SHA 保存的安装包独立于原 DEMO 和任务 worktree。管理器更新时重复该过程并保留已安装版本。

```bash
git -C /home/h-goal/projects/HaxpowerPlatform fetch origin
read -r -p '已批准的管理器 Commit SHA: ' manager_sha
python3 dev/v1/install_uat.py --commit "$manager_sha" --confirm "$manager_sha"
uat="$HOME/.local/state/haxpower-platform/uat-$manager_sha.pyz"
python3 -I "$uat" --version
python3 -I "$uat" status
read -r -p '已专项批准的目标 Commit SHA: ' target_sha
python3 -I "$uat" plan --target "$target_sha"
read -r -p '计划 ID: ' plan_id
read -r -p '计划提供的完整确认串: ' confirmation
python3 -I "$uat" apply --plan "$plan_id" --confirm "$confirmation"
python3 -I "$uat" status
```

首次计划核对原路径、项目 `haxpower-v1-demo`、站点 `haxpower-v1-demo.localhost`、库 `hpv1_demo`、App 0.23.0、旧 SHA、目标 SHA、合并及 CI 收据、generation、原始 BASELINE 及计划执行前服务状态。计划只写私有元数据。转换成功显示 COMPLETED。原先在线时使用原地址及原账号验证。 [本地登录](http://haxpower-v1-demo.localhost:8102/login) · [安全查看原账号 JSON](../dev/v1/README.md#选择账号并在本机查看密码)

从原 checkout 执行以下日常命令。恢复替换当前业务数据及文件，须提前取得专项授权并确认影响。

```bash
cd /home/h-goal/projects/HaxpowerPlatform
python3 dev/v1/v1.py demo status
python3 dev/v1/v1.py demo start
python3 dev/v1/v1.py demo stop
python3 dev/v1/v1.py demo backup
python3 dev/v1/v1.py demo restore --backup-id "$snapshot_id" --confirm haxpower-v1-demo.localhost
python3 dev/v1/v1.py demo restore-checkpoint --confirm haxpower-v1-demo.localhost
```

| 材料 | 含义及使用 |
| --- | --- |
| 原始 BASELINE | 原代次初始化及冻结证据。当前版本兼容时可专项批准后 reset。 |
| 升级前 SNAPSHOT | 转换前的原数据库结构、数据和文件恢复点。版本不兼容时通过转换回退使用。 |
| VERSION_CHECKPOINT | 当前版本兼容恢复点，关联原始 BASELINE、generation、转换、前置 SNAPSHOT 和业务事实。 |

当前版本普通 SNAPSHOT 可同版本恢复。不兼容 BASELINE 的 reset 会被拒绝。工作区管理器处理任务检出的创建、核对及退休，更新控制器处理原检出的版本转换和恢复。原路径禁止直接 pull、手工切换源码、直接迁移、清空队列和故障注入。

## BLOCKED 与回退

先运行已安装的控制器查看实际 SHA 和失败阶段。若 Docker Desktop 或 WSL 连接异常，先恢复默认 context 的本地 Unix endpoint，再核对 `docker context inspect default` 和 `docker version`。保留私有 UAT 目录、旧归档、原始 BASELINE、检查点及 Git 恢复 refs。对外仅报告脱敏状态。实际回退须另行明确批准。

```bash
python3 -I "$uat" status
read -r -p '转换 ID: ' transition_id
python3 -I "$uat" recover-plan --transition "$transition_id"
read -r -p '回退计划给出的完整确认串: ' confirmation
python3 -I "$uat" recover --transition "$transition_id" --rollback --confirm "$confirmation"
```

主动回退最近一次成功更新时，追加 `--save-current` 确认先备份新版状态。旧恢复点之后的新业务将退出当前运行库，保存在新版一致 SNAPSHOT 中。回退成功后继续保留新版恢复材料和源对象。回退中断时用同一 ID 重新生成恢复计划。数据库或卷损坏到无法原地恢复时保留阻断，申请专项灾难处置。

## U01–U15 验收矩阵

| 编号 | 验收条件 | 状态 |
| --- | --- | --- |
| U01 | 已合并版本、精确 PR 和 POST-main 收据、L1 继承，以及错误 Run、Attempt、候选拒绝 | PENDING |
| U02 | 未合并、脏源码、身份漂移、非法工程证据和不兼容版本拒绝 | PENDING |
| U03 | 真实旧版一致备份、成员及恢复依据，备份失败阻断迁移 | PENDING |
| U04 | 转换记录绑定新旧版本、阶段、generation、授权和恢复材料 | PENDING |
| U05 | 锁竞争、停写、未完队列和数据库会话 | PENDING |
| U06 | 路径、数据库、卷、网络、账号、generation 和历史保留 | PENDING |
| U07 | 实际 App、DocType、Patch 迁移及适用资产 | PENDING |
| U08 | 主数据、库存、权限、文件、期初与幂等复验 | PENDING |
| U09 | 阶段故障关闭和业务阻断 | PENDING |
| U10 | 进程、登记、连接和回退中断及持久恢复 | PENDING |
| U11 | 完整恢复旧源码、数据库、配置、文件、登记及权限 | PENDING |
| U12 | 原始 BASELINE、历史 SNAPSHOT、检查点及原件摘要 | PENDING |
| U13 | 反向验证路径、项目、资源、锁、档案、版本和测试入口 | PENDING |
| U14 | 三项既有完整回归、T01–T04 与完整候选、Run、Attempt、binding 及门禁 | PENDING |
| U15 | 安装、转换及回退手册，测试记录与磁盘、停写、转换、回退及 CI 耗时 | PENDING |

T01 从精确 V1-17D 建立真实旧站后接管。T02 使用隔离候选真实改变 App、DocType 和 Patch。T03 验证故障后持久阻断及完整恢复。T04 验证连续转换、历史备份、当前恢复和主动回退。实际候选绑定的验收结果及脱敏证据随 Draft PR 记录。首次正式在线准入闭环及真实 Local UAT 更新为 **PENDING-DEPLOYMENT**。生产验收、B01–B12、A01–A19、G01–G12 按各自条件执行。

### 首轮隔离诊断（2026-12-07）

运行 47743079193 的旧站接管完成原生迁移，随后在业务事实阶段阻断。运行 47745475186 将差异缩小到单例配置，期初规模与恢复作业通过。运行 47748339214 进一步确认仅 `System Settings.setup_complete` 和 `System Settings.modified` 的值变化，行数及其他事实摘要相同。转换原样阻断，未对真实长期 Local UAT 执行任何该步骤。按锁定 Frappe 源码为这两项登记明确比较规则，结果由最新候选重新实测。 [首轮运行](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/47743079193) · [逐键诊断](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/47748339214)
