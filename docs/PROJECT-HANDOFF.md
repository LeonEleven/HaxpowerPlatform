# HaxpowerPlatform 项目交接

## 当前状态

**2026-11-29（Asia/Shanghai）核对。** V1-01 至 V1-15 及 V1-16A/B/C 已完成工程阶段验收、架构评审并合入 main。项目负责人 LeonEleven 于 15:46:35 手动合并 PR #33，对应提交为 `9f4efa80bf5d0e54fadfc41ad3e27955e5e648bc`，App 0.19.0。V1-16A/B/C 从旧系统主数据到实盘冻结的业务规模合成演练通过，冻结 1,000 桶，其中 44 桶为明确实盘零。准备阶段全程无库存数量变动，正式员工库存数量 HTTP 写入保持关闭。 [合并 PR #33](https://github.com/LeonEleven/HaxpowerPlatform/pull/33) · [最终 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46234564390) · [第三个架构会话工程证据](PROJECT-HANDOFF-HISTORY.md#第三个架构会话交付与工程证据)

PR #34 于 17:13:22（UTC+8）合入 main，交接基线为 `1e88c24b75474facaa938fa9b5e335f4f4e3e2e5`，隔离工程 CI 通过。 [PR #34](https://github.com/LeonEleven/HaxpowerPlatform/pull/34) · [CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46240117748)

**2026-11-30（Asia/Shanghai）核对。** 项目负责人于 10:52:07 合并 PR #36，`main` 基线为 `c5266597807eca269d3f732c3a03366ddaad076b`，App 0.20.0。V1-17A 已交付正式配置核查、公司期初准备、不可变执行计划及专项签核。 [PR #36](https://github.com/LeonEleven/HaxpowerPlatform/pull/36) · [最终评审提交 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46335158275) · [专项签核契约](V1-17A-OPENING-SIGNOFF.md)

2026-12-01（Asia/Shanghai）核对，V1-17B 已完成第二轮 ChatGPT 架构复审并由项目负责人合并 PR #37。最终复审提交为 `178caaa35a135f227def3b728d26807583febfc0`，完整 CI 为 `46417013805`，合并提交为 `525e3e951533aaf234c69d2d15464533bb645d36`，App 为 0.21.0。 [PR #37](https://github.com/LeonEleven/HaxpowerPlatform/pull/37) · [完整 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46417013805)

V1-17C App 0.22.0 第一轮审查基线 `92feaae4be34e22db6dec7376d49471a071ad786` 已通过两项完整工程 CI。第一轮审查要求补充原始收货 Detail、Bundle 与 SLE 精确关联及恢复报告审计。补充范围和验收证据见 Draft PR #38，下一步是 ChatGPT 第二轮架构审查。生产放行与 A01–A19、G01–G12 按发布计划继续验收。V1-17D 须独立授权。 [独立对账契约](V1-17C-OPENING-RECONCILIATION.md) · [Draft PR #38](https://github.com/LeonEleven/HaxpowerPlatform/pull/38) · [第一轮基线 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46550674328)

## 项目与开发环境

- 项目面向船舶配件企业。V1 管理库存数量、动态产品属性、多品牌 SKU、多仓多库位、可空批次和两阶段移库。现有约 1 名主要操作员、10 名查询人员、3 个仓库，SKU 估计在 1000 种以内。员工通过互联网浏览器访问，企业已有阿里云 Linux 服务器。采购、销售、业务成本及财务留待后续。 [产品需求](PRD.md) · [项目决策](DECISIONS.md)
- 技术路线为 ERPNext v16 + 独立 `haxpower_v1` Frappe App，采用 API-first 模块化单体和受支持的接口及 Hooks。ERPNext 原生有效 SLE 和已提交 Batch Bundle 提供数量事实，Bin 用于汇总核对。Haxpower 提供领域主数据、权限、工作流、纠错、轻量审计及受控 API。外部接口使用领域标识，显式 NO_BATCH 对外为 null，适配层映射到 SKU 专用系统 Batch。 [架构决策](ARCHITECTURE-DECISION-RECORD.md) · [ERPNext 适配边界](ERPNEXT-V1-ADAPTATION-BOUNDARIES.md)
- 开发基线为 Windows 11、WSL2 Ubuntu 24.04、Docker Desktop、VSCode 和 Codex。正式 App 位于 `apps/haxpower_v1/`，`dev/v1/` 使用独立 Bench、Python 环境、站点、数据库、Redis、worker、网络、端口和卷。锁定 Frappe/ERPNext v16.55.0、MariaDB 11.8.9、Redis 7.4.12，依赖提交和镜像摘要以版本锁为准。 [App 源码](../apps/haxpower_v1) · [正式开发说明](../dev/v1/README.md) · [版本锁](../dev/v1/versions.lock.json)
- `dev/erpnext-lab/` 内的原型 `haxpower_platform` 与 Frappe-only 对照仅供查阅实验结果。正式 App 独立实现，保持上游核心源码原样。开发和 CI 使用隔离合成数据。生产环境访问、部署及真实数据操作须按发布治理另行授权。 [历史技术验证](PROJECT-HANDOFF-HISTORY.md#4-历史技术验证) · [协作规则](../AGENTS.md)

## 已交付能力

| 阶段 | 工程范围 |
| --- | --- |
| V1-01 至 V1-15 | 正式 App 和隔离环境，领域主数据、多仓权限、库存收发与两阶段移库、盘点、审批和纠错、员工查询及私有导出。 [历次交接证据](PROJECT-HANDOFF-HISTORY.md#v1-01-至-v1-15-历次交接证据) |
| V1-16A · 0.17.0 | 正式编码、独立 Item 标识、历史标识和授权搜索、规格单位、首批配置、权限拆分及正式批次策略。 [正式建档](PRODUCT-MODEL.md#16-v1-16a-正式建档) |
| V1-16B · 0.18.0 | 四张旧主数据表与标准 Excel、来源映射、字段级差异、私有证据与幂等建档。 [主数据迁移契约](V1-16B-MASTER-DATA-MIGRATION.md) |
| V1-16C · 0.19.0 | 四张旧库存表、来源映射、批次清洗、明盘与盲盘、差异、实物审核及不可变冻结。 [期初库存契约](V1-16C-OPENING-INVENTORY.md) |

## V1-17 必须继承的约束

- **专项签核** B10-07 采用方案 C。准备人与签核人默认分开，明确授权的自审例外须留存授权及原因，签核独立于全局审批开关。V1-17A 已实现例外授权、Company ALL 与签核状态。执行、暂停及同一计划续签由 V1-17B 交付。正式期初须走专用受控流程，禁止通过普通入库绕过签核。 [B10 正式规则](DECISIONS.md#b10-迁移与期初)
- **冻结验证** `verify_frozen` 的 `VALID` 仅证明调用当时的准备证据有效。V1-17 还须分别核实专项签核、公司全量位置及在途准备、目标站既有期初入账、原生执行授权，以及 B12 估值和记账前提。验证使用独立数据库连接，返回即释放锁。正式写入须在执行锁及事务边界内重验签核、冻结版本、摘要、授权、私有文件、主数据依赖及受保护配置。 [冻结契约](V1-16C-OPENING-INVENTORY.md#服务和-v1-17-契约)
- **事务与续跑** 分组原子提交。已提交组幂等重放，剩余组重新验证并沿用 T0。提交结果不明时以新连接、当前读及同一共享锁核实。按已签核的精确身份核证本次执行合法新建的 Batch Mapping，区分非预期依赖漂移，续跑继续执行依赖校验。整批逐桶对账完成后，仍须独立授权放行业务。
- **实物覆盖** 按冻结清单声明的库位核实实物排除，再单独核实在途交接和公司整体覆盖。专项在途交接须有可复核的系统移库证据，仅有旧备注的事项保持待处置。有实物审核证据缺口的早期冻结须重新审核。第 1 版盘点表仅供历史复验，填报重新导出第 2 版。 [实物审核与盘点契约](V1-16C-OPENING-INVENTORY.md#历史审核和精确数量)

## 业务决策索引

| 状态 | 已确认规则与后续事项 |
| --- | --- |
| B05 已批准 | 非冻结盘点采用 LOCATION、SKU、BUCKET 三级范围版本，过期保留原实盘并重开，经授权可发现原账面为零的新桶。 [盘点决策](DECISIONS.md#8-b05-正式盘点规则2026-11-25) |
| B06 已批准 | 全局审批默认关闭，提交时固化，具权创建者可自审。移库发出和接收分两阶段，接收及剩余退回无需重复审批。已生效纠错始终专项审批，正式期初入账始终专项签核。 [审批决策](DECISIONS.md#9-b06-正式库存审批规则2026-11-25) |
| B07、B08 已批准 | 原行可部分、多次纠错，累计不超实际生效额度。有下游动作（含无差异盘点）进入人工审核。正式业务历史长期保留，采用 ERPNext 原生数量账加 Haxpower 轻量审计。生产备份实施由 B11 完善。 [纠错与留存决策](DECISIONS.md#10-b07-库存纠错与-b08-审计留存2026-11-26) |
| B02、B09 部分已批准 | 产品与库存读取独立，字段、角色矩阵、默认仓库范围及 Excel 独立授权已批准，生成及下载均重验。库存按品牌 SKU 汇总，在途独立。无库存预留，采用动态属性，无辅助数量账，设备原则和多关键词需求已批准。当前 AND 为 V1-15 架构实现，复杂布尔搜索未获业务批准。员工分配、仓库编码、职责及浏览器兼容版本待确认。 [查询与权限决策](DECISIONS.md#11-b02-和-b09-查询权限及功能范围) |
| B01、B03、B10 已批准 | 首批产品配置及统一新编码、严格批次身份及历史审核、切换日实盘和专项签核默认双人及明确授权例外。V1-16B/C 字段及模板以现行契约为准。B10-07 补充规则已批准，正式人员分配及工程验证待完成。 [正式决策](DECISIONS.md#12-b01-b03-b10-正式业务规则) |
| B12 已批准 | 正式配置、显式零估值、统一 T0、补录、重估、关闭期间及配置治理。实际生产设置、V1-22 签定的生产 T0 和工程验收待完成。 [B12 与 B10-07 补充规则](DECISIONS.md#13-b12-与-b10-07-补充规则2026-11-29) |
| B04、B11 待确认 | 同仓跨库位与接收岗位。阿里云部署、备份、加密、RPO/RTO、监控和回退职责。 [业务确认清单](PRODUCTION-READINESS-GAPS.md#业务确认清单) |

## 旧系统迁移与下一阶段

旧系统库存及流水曾经由数据库直接修改。正式迁移以冻结并经专项签核的实盘为准，旧账只供参考，旧系统历史以只读方式保留。先准备正式主数据并全面使用新编码（规格 `P000001`，SKU `P000001-001`），旧编码长期可搜索。首次切换优先盲盘。旧状态代码和 `product_no` 的真实批次语义仍须可靠来源确认。旧资料背景及保护边界见历史交接。 [迁移规则](V1-16-PRODUCT-CONFIGURATION-AND-MIGRATION.md) · [旧系统资料背景](PROJECT-HANDOFF-HISTORY.md#旧系统资料与迁移背景)

V1-17B 受控入账已合入，当前交付 V1-17C 公司整体对账。V1-17 完成后进入 V1-17D 独立本地持久化演示站，再依原编号开展 V1-18 浏览器登录、主数据和查询，V1-19 库存操作与审批，V1-20 全链路、升级、容量和兼容性回归，V1-21 阿里云部署与恢复，V1-22 上线签核及切换。 [V1-17D 演示站规划](V1-17-REQUIREMENTS.md#v1-17d-已批准的演示站规划) · [任务边界](V1-DEVELOPMENT-BACKLOG.md#查询迁移界面与上线)

## 生产风险与发布验收

| 风险 | 后续验收 |
| --- | --- |
| 正式员工数量写入 HTTP 入口关闭。原生审批执行身份桥接仅限隔离合成环境。 | 正式身份、授权与原生入口专项验收，通过发布验收并明确授权后开放（A10、A12、A19，G06/G07）。 |
| B12 的正式配置与估值、GL、补录和关闭期间仍待工程与生产验收。已接收移库异常及复杂跨单补偿须经单独批准，当前进入人工审核且阻断自动数量变动。 | 验证正式配置及数量影响，签定异常与补偿路径（A09、A14，G04/G08/G11）。 |
| 部分数量操作全量复核历史并持共享库存锁。查询设有 200,000 条原生流水等容量保护。CI 中 192 条真实合成 SLE 是功能及性能基线。 | V1-20 使用多年生产规模的合成 SLE，验证容量保护、持锁时间、吞吐、查询和写入并发以及超时恢复（A13、A15，G05/G06/G09）。 |
| Excel 固定字段和复杂 JSON 属性列仍需改善员工可读性。私有上传、正式业务附件、代理和下载安全尚待验收。 | V1-18/19 验证 Excel 展示与员工流程，V1-20/21 结合 V1-16C 工程证据复验上传、撤权和反向代理入口（A12、A16–A18，G06/G09）。 |
| 最高权限破坏原生账时，轻量审计无法保证独立重建完整库存历史。 | B11 落实一致备份、异地存储、权限控制和恢复演练，按同一恢复点还原并逐桶对账（A13、A18–A19，G08/G12）。 |

[生产就绪差距](PRODUCTION-READINESS-GAPS.md) · [发布验收清单](V1-ACCEPTANCE-CHECKLIST.md)

## 协作流程与新会话读取顺序

ChatGPT 与项目负责人澄清业务、分析架构、编写开发任务书。项目负责人确认业务规则及实施授权。Codex 按任务书使用独立任务分支及会话开发、测试、Commit、Push 并创建 Draft PR。ChatGPT 核查实际源码、提交和 CI；补充修复继续在原任务分支及 PR 完成。项目负责人手动合并。GitHub 仓库文档是长期项目事实与业务决策的主要来源，候选方案保持待确认，交接记录保留有日期的证据。

1. 从本交接和 [AGENTS.md](../AGENTS.md) 了解进度及协作约束，获取最新 `origin/main` 并核对当前工作区、相关 PR 和 CI。
2. 阅读 [DECISIONS.md](DECISIONS.md) 和 [生产就绪差距](PRODUCTION-READINESS-GAPS.md) 核对业务批准范围及开放条件。
3. 阅读 [V1-17 需求与规划](V1-17-REQUIREMENTS.md)、[V1-16 需求及规划](V1-16-REQUIREMENTS.md)、[主数据迁移契约](V1-16B-MASTER-DATA-MIGRATION.md) 和 [期初冻结验证契约](V1-16C-OPENING-INVENTORY.md#服务和-v1-17-契约)，按需查阅 [产品模型](PRODUCT-MODEL.md)、[库存模型](INVENTORY-MODEL.md)、[权限](PERMISSIONS.md) 和 [API 契约](API-CONTRACTS.md)。
4. 规划任务时阅读 [架构决策](ARCHITECTURE-DECISION-RECORD.md)、[适配边界](ERPNEXT-V1-ADAPTATION-BOUNDARIES.md)、[实施计划](V1-IMPLEMENTATION-PLAN.md)、[开发 Backlog](V1-DEVELOPMENT-BACKLOG.md) 和 [验收清单](V1-ACCEPTANCE-CHECKLIST.md)。需要复核既往用例时查阅 [历史交接](PROJECT-HANDOFF-HISTORY.md)。

## V1-17A 实施交接

2026-11-29（Asia/Shanghai）核对 PR #35 已合入 `4f3aaee62c66312f6e19324c1b8dc5efef60d91f`，审查 CI 46261260421 通过。V1-17A App 0.20.0 已提交 Draft PR，待工程 CI 和 ChatGPT 架构审查。隔离环境已完成 50 项 App 回归、正常及例外签核、多冻结覆盖和原生在途交接，专项流程前后数量事实一致。V1-17B 在获得独立授权后接入事务内验证和受控原生入账。 [Draft PR #36](https://github.com/LeonEleven/HaxpowerPlatform/pull/36) · [专项签核契约](V1-17A-OPENING-SIGNOFF.md)

2026-11-30（Asia/Shanghai）记录第一轮架构审查。审查基线为 `c1139106d6f0c910be807148ce1bd5aefff2ea98`，完整工程 CI 46275186207 已通过。P1-01 补充缺失来源 ID 的公司级实物处置核查，P2-01 提供独立签核人的封存证据分页审阅。修复沿用 App 0.20.0 和 Draft PR #36，等待复审。后续 CI 与专项探针证据见同一 PR。 [Draft PR #36](https://github.com/LeonEleven/HaxpowerPlatform/pull/36) · [第一轮审查基线 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46275186207)
