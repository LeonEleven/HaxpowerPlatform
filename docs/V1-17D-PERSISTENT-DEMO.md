# V1-17D 独立本地持久化 DEMO

项目负责人在第五个 ChatGPT 架构与业务分析会话确认“V1-17D 全部同意，授权实施”。开发从 `01dc0bd951d995b1ea87a58143be054c4928c2f5` 开始，候选 App 为 0.23.0。交付终点为 Draft PR 架构审查。生产放行及 V1-18/19 另有授权和验收。 [项目决策](DECISIONS.md) · [Draft PR #43](https://github.com/LeonEleven/HaxpowerPlatform/pull/43)

## 环境和操作

现有持久站作为长期 Local UAT 固定在原检出和已验收 SHA。以下生命周期入口描述 V1-17D 的操作能力，真实站点初始化或破坏性操作须专项授权。开发 worktree 和独立临时验证按 [ENG-02 工作区操作](ENG-02-WORKSPACE-ISOLATION.md) 执行。

| 项目 | 固定值 |
| --- | --- |
| Compose Project | `haxpower-v1-demo` |
| Site | `haxpower-v1-demo.localhost` |
| MariaDB | `mariadb:3306/hpv1_demo` |
| Web 与 Socket.IO | `127.0.0.1:8102`、`127.0.0.1:9102` |
| 本地状态及备份 | `dev/v1/.runtime/haxpower-v1-demo/` |

使用默认本机 Docker Context 和受锁定的 Compose 镜像，需有可拉取锁定镜像及上游依赖的网络。Compose 用检出所有权标签验证容器、网络和卷。DEMO 使用自己的 Bench、数据库、Redis Cache、Redis Queue、站点、凭据和操作锁。源码和版本锁以只读方式挂载。现有 DEV/CI 命令拒绝 DEMO 身份。

```bash
python3 dev/v1/v1.py demo preflight
python3 dev/v1/v1.py demo init
python3 dev/v1/v1.py demo start
python3 dev/v1/v1.py demo status
python3 dev/v1/v1.py demo facts
python3 dev/v1/v1.py demo stop
python3 dev/v1/v1.py demo restart
python3 dev/v1/v1.py demo backup
python3 dev/v1/v1.py demo reset --confirm haxpower-v1-demo.localhost
python3 dev/v1/v1.py demo restore --confirm haxpower-v1-demo.localhost --backup-id "$snapshot_id"
python3 dev/v1/v1.py demo rebuild --confirm haxpower-v1-demo.localhost
```

初始化只接收空环境，完成后再启动。浏览器访问 `http://haxpower-v1-demo.localhost:8102/login`。在本机通过私有编辑器打开 `init` 报告的 `accounts-<generation>.json`，邮箱格式为 `demo-<角色标签>@example.invalid`。普通启动只检查已安装版本、应用源码、数据库迁移记录和历史对账证据。用 `facts` 核对原生库存、单据、在途和权限摘要。查询接口和独立导出授权沿用员工权限模型。完整业务浏览器界面安排在 V1-18/19。 [员工 API](API-CONTRACTS.md)

| 标签 | 权限概要 | 仓库范围 |
| --- | --- | --- |
| maintainer | 系统维护和 T0 审批 | ALL |
| all | 产品、仓库、库存查询和独立导出 | ALL |
| selected | 产品、仓库和库存查询 | W1 |
| none | 产品、仓库和库存查询操作权 | NONE |
| catalog | 产品查询、产品和参数维护 | ALL |
| operator | 入库、出库、移库和盘点 | ALL |
| selected-operator | 入库、出库、移库和盘点 | W1 |
| approver | 普通库存审批 | ALL |
| corrector | 专项纠错审批 | ALL |
| migration-operator | 合成主数据导入、执行和必要的建档 | ALL |
| migration-reviewer | 合成主数据审核及产品查询 | ALL |
| preparer、counter、reviewer | 期初准备、实盘、审核和冻结 | ALL |
| signer、executor、reconciler | 独立签核、入账和对账 | ALL |

业务权限依赖固定环境、本机 Bench 后端、实际连接的 MariaDB schema 和账号、持久生命周期、合成用户登记、当前角色、仓库范围和映射。库存服务在正式事务中重新核查。初始化历史、正式期初、历史提交结果恢复、对账和日常操作分别授权。普通库存数量 HTTP 写入保持关闭。

可信本地 `demo post` 接收一个 JSON 对象，字段为 `operation`、`account`、`data`。日常入口包括 `receipt`、`issue`、`transfer`、`receive-transfer`、`count`、`approval-setting`、`approve`、`request-correction` 和 `approve-correction`。例如先从正式查询取得 SKU、库位和单位，再执行入库。

```bash
python3 dev/v1/v1.py demo post <<'JSON'
{"operation":"receipt","account":"operator","data":{"key":"demo-receipt-1","reason":"Synthetic receipt","lines":[{"sku_id":"替换为查询返回的 SKU ID","location_id":"替换为真实库位 ID","batch":{"mode":"NO_BATCH"},"quantity":"2","uom":"PC"}]}}
JSON
```

## 初始化、恢复和状态

合成源按现有生成器生成，预期 261 个规格、550 个 SKU、3 个仓和 7 个实际库位。初始化导入并独立审批历史资料，通过正常入库、发出形成合法在途历史。实盘冻结、独立签核、严格 T0、原生分组入账和 V1-17C 独立逐桶对账使用正式 App。对账生成 `RECONCILED` 证据，创建和核验基线后才能进入 DEMO `READY`。预期规模和实际结果按生成内容和冻结计划核对。 [期初执行](V1-17B-OPENING-EXECUTION.md) · [逐桶对账](V1-17C-OPENING-RECONCILIATION.md)

本地数据阶段包括 `UNINITIALIZED`、`INITIALIZING`、`READY`、`BACKING_UP`、`RESTORING`、`BLOCKED` 和版本不匹配。服务运行信息独立显示。正常停机保留数据和备份，停机时可能显示 `READY_UNVERIFIED`，再次打开服务前复核实际连接。

每份备份使用单独的 ID 和受保护目录，记录项目、检出、站点、库、代次、候选源版本、类型、基线 ID、时间及归档字节数和 SHA-256。归档包含数据库、公开和私有文件、业务证据、站点配置和加密材料。普通备份追加 SNAPSHOT。恢复需目标确认，先停写、协调 Web、Worker、Scheduler 和队列，再保存当前快照。恢复使用原生站点命令、验证归档范围、清理 DEMO 专用缓存和队列，并复核数据库身份、业务事实及权限。基线恢复另做全量独立对账。重建按受支持的站点归档和新建流程执行，并用新代次保存基线。

`BLOCKED` 后查看原始失败输出及 `demo status`。当旧代次的有效基线存在时，可用明确确认的 `reset` 复验并恢复。对结果不明的期初提交，`demo recover-opening` 接收包含 `plan`、`digest`、`group`、`request_id` 的 JSON，使用独立期初恢复能力核验持久结果。兼容检查绑定同一候选版本和演示代次。长期 Local UAT 的受控版本转换见 [ENG-02B](ENG-02B-UAT-UPGRADE-AND-RECOVERY.md)，通用发布兼容验收归 V1-20。

## 工程验收

状态按当前真实运行更新。仅有实现或静态测试的项目保持待真实验证。

| 编号 | 要求 | 当前证据 |
| --- | --- | --- |
| D01 | 固定环境身份 | 本机和云端均核实真实站点、MariaDB 库及连接用户 |
| D02 | 独立运行资源 | 一次性本机和云端使用独立容器、网络及卷 |
| D03 | 独立凭据和回环监听 | 一次性本机实际监听与 Web、Socket.IO 探测通过，凭据保存在受保护目录 |
| D04 | 环境和身份拒绝 | 本地配置及云端实际身份、上下文和未知 Host 拒绝通过 |
| D05 | 独立演示授权 | 本机及云端原生操作和反向授权检查通过 |
| D06 | 合成角色和仓库范围 | 本机恢复后真实登录和 ALL/SELECTED/NONE 仓库查询通过 |
| D07 | 主数据迁移 | 本机及云端 46718047214 实际导入 261 个规格、550 个 SKU |
| D08 | 冻结和独立签核 | 云端 46718047214 通过，后续候选重验 |
| D09 | 严格 T0 和原生执行 | 云端 46718047214 实际提交全部 11 个分组 |
| D10 | 独立逐桶对账 | 云端 46718047214 实际匹配 1,000 桶，其中 44 桶明确为零 |
| D11 | 初始基线 | 本机创建完整 BASELINE，并在恢复前后核对归档摘要 |
| D12 | 停止和重启 | 本机停启后，状态 B 的流水、余额、单据、在途、权限摘要完全一致 |
| D13 | 后端操作和越权拒绝 | 本机和云端实际完成原生入库审批、出库、纠错、部分接收、移库及盘点 |
| D14 | SNAPSHOT 与独立恢复 | 本机实际恢复原 SNAPSHOT 为 B。云端独立新站暴露空站私有目录问题，修复后重验 |
| D15 | 显式重置复验 | 本机 BASELINE 恢复后独立复验成功并回到状态 A |
| D16 | 失败恢复阻断 | 本机缺少事实清单的归档被拒绝，全部运行服务停止，随后显式恢复验证通过 |
| D17 | HTTP 库存数量仍关闭 | 本机已认证操作员访问服务提交及原生 Stock Entry 均获 HTTP 403 |
| D18 | 既有 CI 及边界 | 46718047214 两项原有完整作业成功，最新候选以 PR 门禁为准 |
| D19 | 版本和迁移匹配 | 本机核对锁定 App 及已应用补丁，云端拒绝源版本失配，本地测试拒绝不匹配的备份字节和来源版本 |
| D20 | 文档及实际运行证据 | 本页及 PR 归档实际运行、边界和限制 |

2026-12-02（Asia/Shanghai），从空的一次性本机环境执行预检成功。首次镜像拉取遇到 WSL `UtilAcceptVsock` 超时及 `error getting credentials`。随后以已核对摘要的缓存镜像启动隔离环境，完成锁定版 App 安装及合成主数据导入。首个托管运行确认 App 安装后暴露裸站缺少叶级 Item Group，修复版补齐原生建档。候选的真实生命周期由独立 GitHub 托管 Runner 验收。 [CI 策略](CI-STRATEGY.md) · [首次托管运行](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46712897869)

云端运行 `46718047214` 的独立对账报告摘要为 `b4dfa47461951fe0d2d665cf27d64f4900274ed86be09b836bdf44f52a13949d`。基线创建被待执行队列检查阻断，作业已验证清理。初始化专用处理限定为当前 DEMO 的原生 Property Setter 动态链接清理和注册合成用户的联系人建立，完成后再核查空队列。 [实际对账和清理](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46718047214/job/142896120411)

一次性本机诊断实际执行了 29 项 Property Setter 动态链接清理和 17 项合成联系人建立。状态 A 有 959 条原生库存流水，状态 B 有 967 条。A 与 B 的库存、流水、单据和在途摘要不同，权限摘要一致。按顺序验证停启保持 B、完整基线恢复 A、损坏归档阻断运行、恢复原 SNAPSHOT 返回 B。归档原件及恢复前快照在恢复过程中保持完整。下表只记录脱敏摘要。

| 证据 | 本机 SHA-256 |
| --- | --- |
| 1,000 桶独立对账报告 | `690944d520e1fd1cd895f195cf356ceaa34991772d371b72ae2ee42d456c2a11` |
| BASELINE | `3ede9d08c3fbd2f21ca10773a6402a566fb3346715a57cdd6c72667cde60473c` |
| 状态 B 的 SNAPSHOT | `7e3e5dabad7e837298915c0f8c7569b98422edb39586043ca29c37b55a249aad` |
| 重置前按运行现状额外保存的 SNAPSHOT | `75f643c88100fe33d0d160c3d718aca481babff5bab743953c1c46763fa6b486` |

本机诊断使用专属临时检出，在同一次性站单独复验了队列和盘点修复。精确 PR 合并候选的全链路执行及独立恢复由候选绑定的云端作业提供。项目负责人长期使用的 DEMO 尚未创建。 [Draft PR #43 验证证据](https://github.com/LeonEleven/HaxpowerPlatform/pull/43)

云端运行 `46784248102`（attempt 1，合并候选 `c78a9c97eeddaffa76110ed6f1ac20fa6de720f7`）完成基线、后端业务、停启、HTTP 验证、重置和失败阻断。独立新站恢复在检查尚未建立的私有证据目录时阻断，作业随后清理资源。修复后在经验证的空站或中断恢复目标中按归档恢复该目录。 [云端生命周期日志](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46784248102/job/143130131041)

| 证据 | 46784248102 SHA-256 |
| --- | --- |
| 1,000 桶独立对账报告 | `4290c58b38b9364a39710e4c2c6e6e1139375bbf28e1d92ad0a17c22d259d044` |
| BASELINE | `ec13d923c0d08b0a174bb48f4449e380272921af9a12b9777877ea1c359a41db` |
| 状态 B 的 SNAPSHOT | `282c7cf84211e97ea1cd5c5557802d1e1a938227d4f156db81cd8b8f411bc97f` |
| 基线恢复前 SNAPSHOT | `312a8d9517e2cc2cd0d3d17ded3cd2712f2a470757fe20d979f4fe3cef85eefd` |

最终候选、独立恢复和门禁凭据随 [PR 检查](https://github.com/LeonEleven/HaxpowerPlatform/pull/43/checks) 核对。

## 第一轮架构审查后的重建与回退

`demo rebuild --confirm haxpower-v1-demo.localhost` 在停写后生成独立 SNAPSHOT。受保护的 `rebuilds/<transition-id>.json` 记录旧、新代次、两个基线标识、恢复前 SNAPSHOT、旧基线与快照摘要及旧账号文件摘要。宿主机持久写入 `rebuild-pending.json` 后才调用 Frappe 删除站点。容器 journal 记录同一转换及删除、安装进度。转换未完成时，`demo status` 显示 `BLOCKED` 和转换 ID。常规启动和业务 CLI 都需要完成后的宿主机状态及一致的容器状态。

恢复旧代次使用状态输出或重建日志中的转换 ID。

```bash
python3 dev/v1/v1.py demo status
python3 dev/v1/v1.py demo recover-rebuild \
  --confirm haxpower-v1-demo.localhost \
  --transition-id "$transition_id"
python3 dev/v1/v1.py demo start
```

恢复入口只接收已登记转换的旧代次 SNAPSHOT。它校验原检出的固定项目、站点、数据库、部署指纹、旧基线、SNAPSHOT 及相关凭据摘要。回退已发布的重建前，先保存当前新代次的独立 SNAPSHOT。恢复从经核对的 DEMO 资源重新建立空站，并使用旧代次的数据库、私有证据和请求协调记录复验原状态。恢复中断时保留转换记录，使用同一条明确确认命令重新建立恢复目标。普通 `restore` 继续使用当前代次约束。跨 App 版本不适用这里的重建回退入口。长期 Local UAT 的版本转换见 [ENG-02B 转换与恢复契约](ENG-02B-UAT-UPGRADE-AND-RECOVERY.md)。

重建验收覆盖明确确认后生成新代次，重跑主数据迁移、冻结、独立签核、原生入账、1,000 桶对账及基线，然后启动、登录并执行业务。一次性 Runner 的测试探针分别在原生删除后和新站安装后、宿主机登记前中断流程，核对运行阻断及旧状态恢复。测试探针位于 CI 目录。 [验收与收据](https://github.com/LeonEleven/HaxpowerPlatform/pull/43/checks)

## 组合业务调用重试

入库、出库、移库、盘点和纠错申请按代次、账号、公司、操作和调用方 key 识别。业务内容使用正式数量规范和输入默认值计算摘要。相同 key 改变规范化后的业务内容会被拒绝。草稿或盘点任务创建、实盘记录与各自的协调检查点在同一数据库事务提交。重试从已有检查点读取原业务对象，经正式提交服务重新核验授权和持久结果。该记录用于入口协调，库存事实继续来源于原生凭证及流水。

CLI 验收检查同键重放、同键不同内容、撤权、跨账号和跨代次隔离，以及已有草稿因库存不足尚未提交后续跑。恢复旧代次后，原 key 继续返回原业务结果。演示库存授权限于指定合成迁移身份映射中的 SKU。V1-18/19 后续新建 SKU 的演示授权另行设计。

## 第一轮补充本地验收

2026-12-02 在一次性独立站使用 App 0.23.0 验证。该站执行了真实站点删除、重建和数据库恢复。临时验收启动器将重建命令定向到 Bench 虚拟环境，新候选的正式 CLI 入口由完整工程 CI 复验。

| 状态 | 代次 | 有效原生流水 | 当前事实桶 | 独立期初对账 SHA-256 |
| --- | --- | ---: | ---: | --- |
| 日常操作后、重建前 | `9aa5b45c92394dd58f4eb8a3d4bf83ac` | 967 | 961 | `6e90b26f937d256d322a7092b7c0aabab64666bd4b11aa799df58bfc1d08a12a` |
| 重建后 | `62d3f1e103cf44d0a32079b9db961d6e` | 959 | 958 | `9bd959dd56afead12277e61a8a223a286341dc5077281f743cde4d13c9994621` |
| 新代次入库后 | `62d3f1e103cf44d0a32079b9db961d6e` | 960 | 959 | 同新代次期初 |
| 两处中断分别恢复及成功重建后回退 | `9aa5b45c92394dd58f4eb8a3d4bf83ac` | 967 | 961 | 同重建前 |

- 重建迁移 261 个规格和 550 个 SKU，重新冻结实盘、独立签核并按严格 T0 提交 11 个原生分组。1,000 个期初桶全部对账，包含 44 个明确零桶。新站通过真实登录、仓库权限和 HTTP 数量写入拒绝检查，随后用旧代次已经用过的 key 新增一笔入库。
- 旧 BASELINE `dfd2695e09bc4e43b0af8c3efecf7bde`、重建前 SNAPSHOT `78fe36381d9842f79f2b8b0b2bdcd976` 和新 BASELINE `7d07ad8e9f9a44ddbe0b747f56c8673d` 各自独立。此前归档及清单摘要均保持一致。成功重建后的回退额外保存了新代次入库后的 SNAPSHOT。
- 原生删除后和新站安装后、宿主机登记前分别中断。两个窗口都拒绝启动和业务 CLI。恢复后库存、流水、单据、在途、权限和期初对账摘要逐项匹配重建前，同一旧代次 key 继续返回原结果，旧账号可重新登录。另一个项目的独立验收卷在全程保持一致。
- 五类 CLI 操作均通过等值重放和撤权检查，重放前后单据、请求、审批、盘点计数与原生数量摘要一致。入库同键改量被拒，同键另一账号独立入账。出库库存不足时只增一份草稿，重试仍无新流水，补货后同一草稿续跑且仅增加一条原生库存流水。

ENG-01 main 后置完整运行 `46693647068` 的两项完整作业及 `v1-baseline-result` 均成功，实际候选和运行绑定已归档。 [ENG-01 最终记录](PROJECT-HANDOFF-HISTORY.md#eng-01-最终运行证据)
