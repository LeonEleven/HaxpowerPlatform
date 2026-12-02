# V1-17D 独立本地持久化 DEMO

项目负责人在第五个 ChatGPT 架构与业务分析会话确认“V1-17D 全部同意，授权实施”。开发从 `01dc0bd951d995b1ea87a58143be054c4928c2f5` 开始，候选 App 为 0.23.0。交付终点为 Draft PR 架构审查。生产放行及 V1-18/19 另有授权和验收。 [项目决策](DECISIONS.md) · [Draft PR #43](https://github.com/LeonEleven/HaxpowerPlatform/pull/43)

## 环境和操作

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

`BLOCKED` 后查看原始失败输出及 `demo status`。当旧代次的有效基线存在时，可用明确确认的 `reset` 复验并恢复。对结果不明的期初提交，`demo recover-opening` 接收包含 `plan`、`digest`、`group`、`request_id` 的 JSON，使用独立期初恢复能力核验持久结果。兼容检查绑定同一候选版本和演示代次。跨版本升级与恢复属于 V1-20。

## 工程验收

状态按当前真实运行更新。仅有实现或静态测试的项目保持待真实验证。

| 编号 | 要求 | 当前证据 |
| --- | --- | --- |
| D01 | 固定环境身份 | 本机 Compose 配置和 Docker 预检已通过 |
| D02 | 独立运行资源 | Compose 配置已通过，待真实启动 |
| D03 | 独立凭据和回环监听 | 端口空闲及回环 Compose 绑定已核验，待实机监听 |
| D04 | 环境和身份拒绝 | 本地负向配置测试，待连接身份实测 |
| D05 | 独立演示授权 | 待真实事务链路验证 |
| D06 | 合成角色和仓库范围 | 待真实登录和查询 |
| D07 | 主数据迁移 | 本机及云端 46718047214 实际导入 261 个规格、550 个 SKU |
| D08 | 冻结和独立签核 | 云端 46718047214 通过，后续候选重验 |
| D09 | 严格 T0 和原生执行 | 云端 46718047214 实际提交全部 11 个分组 |
| D10 | 独立逐桶对账 | 云端 46718047214 实际匹配 1,000 桶，其中 44 桶明确为零 |
| D11 | 初始基线 | 待实际备份 |
| D12 | 停止和重启 | 待 A/B 实测 |
| D13 | 后端操作和越权拒绝 | 待实际业务服务和负向验证 |
| D14 | SNAPSHOT 与独立恢复 | 待实际备份和重建资源复验 |
| D15 | 显式重置复验 | 待全桶复验 |
| D16 | 失败恢复阻断 | 待隔离 Runner 注入 |
| D17 | HTTP 库存数量仍关闭 | 待真实 HTTP 负向验证 |
| D18 | 既有 CI 及边界 | 待当前 L3 候选 |
| D19 | 版本和迁移匹配 | 待连接核对及版本负向验证 |
| D20 | 文档及实际运行证据 | 当前记录本机预检与镜像拉取失败 |

2026-12-02（Asia/Shanghai），从空的一次性本机环境执行预检成功。首次镜像拉取遇到 WSL `UtilAcceptVsock` 超时及 `error getting credentials`。随后以已核对摘要的缓存镜像启动隔离环境，完成锁定版 App 安装及合成主数据导入。首个托管运行确认 App 安装后暴露裸站缺少叶级 Item Group，修复版补齐原生建档。候选的真实生命周期由独立 GitHub 托管 Runner 验收。 [CI 策略](CI-STRATEGY.md) · [首次托管运行](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46712897869)

云端运行 `46718047214` 的独立对账报告摘要为 `b4dfa47461951fe0d2d665cf27d64f4900274ed86be09b836bdf44f52a13949d`。基线创建被待执行队列检查阻断，作业已验证清理。初始化专用处理限定为当前 DEMO 的原生 Property Setter 动态链接清理和注册合成用户的联系人建立，完成后再核查空队列。 [实际对账和清理](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46718047214/job/142896120411)
