# HaxpowerPlatform 项目交接

## 当前状态

**2026-12-07（Asia/Shanghai）ENG-02B 工程授权。** 项目负责人批准 E02B-01 至 E02B-10 和 WP01–WP09，正式实施基线为 `a63caf6d452429fbe8e686d7ade7ceb2d9318b7b`，任务分支 `codex/eng-02b-uat-upgrade`。App 为 0.23.0。首次真实 Local UAT 转换在合并、main 后置完整 CI 和架构审查后另行批准。 [升级与恢复](ENG-02B-UAT-UPGRADE-AND-RECOVERY.md)

**2026-12-07（Asia/Shanghai）ENG-02A 最终验收。** 工程实施及最终架构审查已经完成，E02-01 至 E02-10 继续有效，W01–W14 全部通过。W12 由负责人使用原普通合成账号在浏览器确认登录身份、仓库及库存查询。PR #45 于 2026-12-03 10:29:39（UTC+8）由负责人手动 Squash Merge，正式工程基线为 `ba0318f69fa12cac15ec27c74c8c12021d840399`，App 为 0.23.0。PR CI `47008256975` 与 main 后置 CI `47020140280` 均为 attempt 1、L3，六个作业各自通过，`v1-required-gate` 与 `v1-baseline-result` 均成功。 [合并 PR #45](https://github.com/LeonEleven/HaxpowerPlatform/pull/45) · [PR CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/47008256975) · [main 后置 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/47020140280) · [最终工程归档](PROJECT-HANDOFF-HISTORY.md#eng-02a-最终工程验收与收尾)

**正式管理器和原 Local UAT。** 正式管理器 `workspace 1` 从上述 main 提交核验安装，原验收版保留。私有登记与 Git worktree 一致。原 DEMO 是唯一长期 Local UAT，仍在原路径以 detached HEAD 固定于 `c0e9fe5d67542d2d00d16fc99001f0418e800b1e`，已验收版本为 App 0.23.0、Frappe/ERPNext 16.55.0。本次只读核对通过宿主指纹、generation 和 BASELINE 完整性。负责人于 2026-12-07 恢复 Docker 与 WSL 连接并完成 READY、八服务与原账号查询复验。 [本机证据与限制](PROJECT-HANDOFF-HISTORY.md#eng-02a-最终工程验收与收尾)

**文档收尾与退休。** 负责人已手动合并 PR #46，main 后置 CI 47732793869 attempt 1 为 L1，`v1-baseline-result` 成功。两个 ENG-02A worktree 已使用正式管理器退休。 [收尾文档 PR](https://github.com/LeonEleven/HaxpowerPlatform/pulls?q=is%3Apr+head%3Acodex%2Feng-02a-final)

**2026-12-02（Asia/Shanghai）第五个架构会话最终交接。** V1-17D R01–R03 全部通过最终架构复审。D01–D19 的验收结果按实际执行环境和对应证据记录。D20 为文档及实际运行证据归档。项目负责人于 15:57:08（UTC+8）手动合并 PR #43。main 为 `c0e9fe5d67542d2d00d16fc99001f0418e800b1e`，App 为 0.23.0。最终 Head `25e921b861559f6ec6bcc5b572ce87083a50fa14`，实际候选 `5ad141a0d82f6743f478e96601a9dc4dabd21e26`。最终 PR CI `46824305619` attempt 1 整体成功，main 后置 CI `46836932011` attempt 1 的三个完整作业及 `v1-baseline-result` 全部成功。 [PR #43](https://github.com/LeonEleven/HaxpowerPlatform/pull/43) · [PR CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46824305619) · [main 后置 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46836932011) · [逐项验收证据](V1-17D-PERSISTENT-DEMO.md#工程验收)

**长期 DEMO 本机验收。** 负责人已亲自在浏览器登录并确认登录会话、授权仓库和库存查询三个只读接口符合预期。原生后台的权限提示仍待定位。运行记录显示 8 个服务、17 个合成账号，Frappe 和 ERPNext 均为 16.55.0。DEMO 获批 T0 为 2026-12-02 16:25:22（UTC+8），期初 `RECONCILED`，独立报告 `VERIFIED`，DEMO `READY`。正常停启前后的 facts JSON 逐字节一致。Excel 实际文件下载、长期 DEMO 新建 SNAPSHOT 及破坏性恢复未执行，恢复能力已通过一次性隔离环境验收。正式生产 `RELEASED` 尚未授权。 [数据与验收归档](PROJECT-HANDOFF-HISTORY.md#v1-17d-最终交付归档) · [本地 DEMO 日常使用手册](../dev/v1/README.md#本地-demo-日常使用手册)

**ENG-01 与 ENG-01A 完成。** PR #41、#42 已由负责人手动合并，main 分支保护启用，唯一必需检查为 `v1-required-gate`。L1 采用明确文档白名单，L2 暂不启用，未知路径与核心代码走 L3。完整验证包含三个并行作业。真实 L1 最终工作流耗时 69 秒，作业跨度 65 秒，按工作流同口径比 PR #39 的 43 分 06 秒减少约 97.33%。手动完整运行及 main 后置运行均已有成功证据。严格更新及实际合并阻断等边界行为仍待验。 [CI 策略](CI-STRATEGY.md) · [ENG-01 最终运行证据](PROJECT-HANDOFF-HISTORY.md#eng-01-最终运行证据)

### 此前阶段快照

**2026-12-02 V1-17D 第一轮架构审查。** [Draft PR #43](https://github.com/LeonEleven/HaxpowerPlatform/pull/43) 的运行 `46789695655` 通过三项完整作业和统一门禁，主要设计获得认可。补充修复已在一次性本地站验证完整重建、两个中断窗口及旧代次恢复，并实测五类组合业务请求协调。旧代次两次中断恢复及成功重建后回退均恢复 967 条有效原生流水，新代次初始化 959 条并继续入库至 960 条。新候选收据随原 Draft PR 核对，下一步为架构复审。ENG-01 main 后置运行 `46693647068` 已整体成功，核实两项重型收据与 `v1-baseline-result`。 [DEMO 契约及实测](V1-17D-PERSISTENT-DEMO.md#第一轮补充本地验收) · [ENG-01 证明](PROJECT-HANDOFF-HISTORY.md#eng-01-最终运行证据)

**2026-12-02 V1-17D 实施快照。** 项目负责人已授权 V1-17D，开发基线为 PR #42 的合并提交 `01dc0bd951d995b1ea87a58143be054c4928c2f5`。当前 App：`0.23.0`。工程真实验收及未完成项见 [DEMO 文档](V1-17D-PERSISTENT-DEMO.md)。ENG-01 两项长运行及 PR #42 的 L1 验收已核实。 [ENG-01 最终证据](PROJECT-HANDOFF-HISTORY.md#eng-01-最终运行证据)

**2026-12-02 ENG-01A 验收快照。** 项目负责人确认 ENG-01 已通过 ChatGPT 架构审查并于 00:38:30（UTC+8）手动合并 PR #41，main 为 `54be498e47ea27b0b034efc120da21c99f9138ae`，App 0.22.0。负责人已配置 main 经典分支保护，现有 CLI 只读查询已核实详细配置；实际合并阻断等边界行为仍待验。ENG-01A [Draft PR #42](https://github.com/LeonEleven/HaxpowerPlatform/pull/42) 已在同一 PR 完成真实 L1 反向失败关闭及正向成功验证，错误链接已移除；正向首次作业至门禁耗时 60 秒，对比指定 43 分 06 秒基线减少约 97.68%。最终归档 Head 的运行结果追加 PR 描述；main 后置和独立手动完整运行尚未全部结束，不提前记录成功。完整身份、状态、限制及 CI-01–CI-16 见 [合并后验收归档](PROJECT-HANDOFF-HISTORY.md#eng-01a-合并后运行验收)。此前快照保留历史语境，受限的治理文档更新另行登记。

**2026-12-01 ENG-01 开发快照。** 已核对 main 基线 `7d1ced37b2882df529ae125cae59159baa06f1bf`，PR #39/#40 已合并，当时 App：`0.22.0`。ENG-01 已获独立实施授权，优先于 V1-17D；当前为 [Draft PR #41](https://github.com/LeonEleven/HaxpowerPlatform/pull/41) 架构审查准备及实际 CI 验证阶段，尚未正式交付。验收、实际 CI 和合并后待办见 [CI 策略](CI-STRATEGY.md)。此前快照与历史 SHA 保留原意。

**2026-12-01（Asia/Shanghai）核对。** V1-17A/B/C 均已完成工程交付并分别合入 PR #36、#37、#38。当前 main 为 `82b0d5f0e9b20dfad62f75393d45724ce83e4bb2`，App 0.22.0。V1-17C 最终架构复审提交为 `8771bc095af902d31517ec1eaba0b6e283038466`，完整 CI 的 `isolated-install-and-migrate` 和 `opening-scale-and-restore` 均通过。项目负责人 LeonEleven 于 14:43:37（06:43:37 UTC）手动合并 PR #38，状态为 Closed / Merged。独立恢复前后均匹配全部 1,000 桶。 [PR #38](https://github.com/LeonEleven/HaxpowerPlatform/pull/38) · [最终 CI 46567542243](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46567542243) · [V1-17C 最终交付归档](PROJECT-HANDOFF-HISTORY.md#v1-17c-最终交付归档)

**2026-11-29（Asia/Shanghai）核对。** V1-01 至 V1-15 及 V1-16A/B/C 已完成工程阶段验收、架构评审并合入 main。项目负责人 LeonEleven 于 15:46:35 手动合并 PR #33，对应提交为 `9f4efa80bf5d0e54fadfc41ad3e27955e5e648bc`，App 0.19.0。V1-16A/B/C 从旧系统主数据到实盘冻结的业务规模合成演练通过，冻结 1,000 桶，其中 44 桶为明确实盘零。准备阶段全程无库存数量变动，正式员工库存数量 HTTP 写入保持关闭。 [合并 PR #33](https://github.com/LeonEleven/HaxpowerPlatform/pull/33) · [最终 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46234564390) · [第三个架构会话工程证据](PROJECT-HANDOFF-HISTORY.md#第三个架构会话交付与工程证据)

PR #34 于 17:13:22（UTC+8）合入 main，交接基线为 `1e88c24b75474facaa938fa9b5e335f4f4e3e2e5`，隔离工程 CI 通过。 [PR #34](https://github.com/LeonEleven/HaxpowerPlatform/pull/34) · [CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46240117748)

**2026-11-30（Asia/Shanghai）核对。** 项目负责人于 10:52:07 合并 PR #36，`main` 基线为 `c5266597807eca269d3f732c3a03366ddaad076b`，App 0.20.0。V1-17A 已交付正式配置核查、公司期初准备、不可变执行计划及专项签核。 [PR #36](https://github.com/LeonEleven/HaxpowerPlatform/pull/36) · [最终评审提交 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46335158275) · [专项签核契约](V1-17A-OPENING-SIGNOFF.md)

2026-12-01（Asia/Shanghai）核对，V1-17B 已完成第二轮 ChatGPT 架构复审并由项目负责人合并 PR #37。最终复审提交为 `178caaa35a135f227def3b728d26807583febfc0`，完整 CI 为 `46417013805`，合并提交为 `525e3e951533aaf234c69d2d15464533bb645d36`，App 为 0.21.0。 [PR #37](https://github.com/LeonEleven/HaxpowerPlatform/pull/37) · [完整 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46417013805)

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
| V1-17A · 0.20.0 | 公司配置及准备核查、不可变计划、专项签核和自审例外。 [专项签核契约](V1-17A-OPENING-SIGNOFF.md) |
| V1-17B · 0.21.0 | 严格 T0、原生分组执行、持久尝试及安全恢复和续跑。 [执行契约](V1-17B-OPENING-EXECUTION.md) |
| V1-17C · 0.22.0 | 公司级逐桶对账、原生历史完整性、不可变报告和独立备份恢复复验。 [对账契约](V1-17C-OPENING-RECONCILIATION.md) |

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
| B01、B03、B10 已批准 | 首批产品配置及统一新编码、严格批次身份及历史审核、切换日实盘和专项签核默认双人及明确授权例外。V1-16B/C 字段及模板以现行契约为准。B10-07 补充规则已批准并完成期初工程验证，正式人员分配及生产验收待完成。 [正式决策](DECISIONS.md#12-b01-b03-b10-正式业务规则) |
| B12 已批准 | 正式配置、显式零估值、统一 T0、补录、重估、关闭期间及配置治理。实际生产设置、V1-22 签定的生产 T0 和发布验收待完成。 [B12 与 B10-07 补充规则](DECISIONS.md#13-b12-与-b10-07-补充规则2026-11-29) |
| B04、B11 待确认 | 同仓跨库位与接收岗位。阿里云部署、备份、加密、RPO/RTO、监控和回退职责。 [业务确认清单](PRODUCTION-READINESS-GAPS.md#业务确认清单) |

## 旧系统迁移

旧系统库存及流水曾经由数据库直接修改。正式迁移以冻结并经专项签核的实盘为准，旧账只供参考，旧系统历史以只读方式保留。先准备正式主数据并全面使用新编码（规格 `P000001`，SKU `P000001-001`），旧编码长期可搜索。首次切换优先盲盘。旧状态代码和 `product_no` 的真实批次语义仍须可靠来源确认。旧资料背景及保护边界见历史交接。 [迁移规则](V1-16-PRODUCT-CONFIGURATION-AND-MIGRATION.md) · [旧系统资料背景](PROJECT-HANDOFF-HISTORY.md#旧系统资料与迁移背景)

## 第六个架构会话待办

### ENG-02 后续受控更新

ENG-02A 已完成工程实施、验收及合并。ENG-02B 需独立设计与授权，补齐 U01–U15 原验收矩阵，设计版本转换前备份与锁定、失败阻断、受控恢复、兼容检查点及原始证据保存。长期 Local UAT 保持原部署，V1-18 仍待独立授权。B01–B12 继续适用，生产 `RELEASED` 尚未授权。 [批准决策](ARCHITECTURE-DECISION-RECORD.md#eng-02-本地-uat-与任务工作区) · [ENG-02B 规划交接](ENG-02-WORKSPACE-ISOLATION.md#eng-02b-规划交接)

### V1-18 浏览器登录及查询

V1-18 待架构设计和独立实施授权。规划包括专属登录页、登录后跳转、员工首页、导航和应用布局。业务界面覆盖产品档案及技术参数、库存查询及仓库/库位/批次展开、库存流水和相关报表、独立导出权限及 Excel 体验。明确权限拒绝、空数据、会话失效和加载失败的呈现，并确定前端架构、构建、测试和浏览器兼容性。

进入设计时核查已批准的 B09 动态属性、多关键词、桌面 Chrome/Edge 优先和手机辅助等要求，确认待定的最低浏览器版本。前端遵循现有正式 HTTP 白名单和权限守卫，接口变更须经架构评审。 [B09 已批准范围](DECISIONS.md#11-b02-和-b09-查询权限及功能范围) · [员工 API](API-CONTRACTS.md)

### 后续阶段

- V1-19 包含浏览器库存业务写入、审批及纠错。新建合法演示 SKU 的库存授权在 V1-18/19 衔接设计。
- V1-20 验证全链路、升级、容量、兼容性及跨版本恢复。当前 DEMO 的旧代次恢复只支持已登记重建转换。
- V1-21 负责阿里云部署、运行及恢复。V1-22 负责正式上线签核和切换。
- 真实员工、正式仓库配置、待确认业务规则和生产验收项继续依照现有文档追踪。 [开发 Backlog](V1-DEVELOPMENT-BACKLOG.md#查询迁移界面与上线) · [生产就绪差距](PRODUCTION-READINESS-GAPS.md)

## 生产风险与发布验收

生产放行 `RELEASED` 尚未授权，正式员工库存数量 HTTP 写入保持关闭。实际生产配置、T0、岗位分配、容量与锁窗口、备份恢复及放行分别验收。A01–A19 和 G01–G12 继续追踪。

| 风险 | 后续验收 |
| --- | --- |
| 正式员工数量写入 HTTP 入口关闭。原生审批执行身份桥接仅限隔离合成环境。 | 正式身份、授权与原生入口专项验收，通过发布验收并明确授权后开放（A10、A12、A19，G06/G07）。 |
| B12 的正式配置与估值、GL、补录和关闭期间仍待工程与生产验收。已接收移库异常及复杂跨单补偿须经单独批准，当前进入人工审核且阻断自动数量变动。 | 验证正式配置及数量影响，签定异常与补偿路径（A09、A14，G04/G08/G11）。 |
| 部分数量操作全量复核历史并持共享库存锁。查询设有 200,000 条原生流水等容量保护。V1-15 CI 中 192 条真实合成 SLE 是查询功能及性能基线。 | V1-20 使用多年生产规模的合成 SLE，验证容量保护、持锁时间、吞吐、查询和写入并发以及超时恢复（A13、A15，G05/G06/G09）。 |
| Excel 固定字段和复杂 JSON 属性列仍需改善员工可读性。私有上传、正式业务附件、代理和下载安全尚待验收。 | V1-18/19 验证 Excel 展示与员工流程，V1-20/21 结合 V1-16C 工程证据复验上传、撤权和反向代理入口（A12、A16–A18，G06/G09）。 |
| 最高权限破坏原生账时，轻量审计无法保证独立重建完整库存历史。 | B11 落实一致备份、异地存储、权限控制和恢复演练，按同一恢复点还原并逐桶对账（A13、A18–A19，G08/G12）。 |

[生产就绪差距](PRODUCTION-READINESS-GAPS.md) · [发布验收清单](V1-ACCEPTANCE-CHECKLIST.md)

## 协作流程与第六个架构会话读取顺序

ChatGPT 与项目负责人澄清业务、分析架构、编写开发任务书。项目负责人确认业务规则及实施授权。Codex 按任务书使用独立任务分支及会话开发、测试、Commit、Push 并创建 Draft PR。ChatGPT 核查实际源码、提交和 CI；补充修复继续在原任务分支及 PR 完成。项目负责人手动合并。GitHub 仓库文档是长期项目事实与业务决策的主要来源，候选方案保持待确认，交接记录保留有日期的证据。

1. 从本交接和 [AGENTS.md](../AGENTS.md) 了解进度及协作约束，获取最新 `origin/main` 并核对当前工作区、相关 PR 和 CI。
2. 阅读 [项目决策](DECISIONS.md) 核对 B01、B03、B10（含 B10-07a 至 d）、B12 和 V1-17D 的批准范围，再查阅 [发布验收清单](V1-ACCEPTANCE-CHECKLIST.md) 及 [生产就绪差距](PRODUCTION-READINESS-GAPS.md)。
3. 阅读 [专项签核契约](V1-17A-OPENING-SIGNOFF.md)、[执行与恢复契约](V1-17B-OPENING-EXECUTION.md)、[公司对账契约](V1-17C-OPENING-RECONCILIATION.md) 及 [V1-17C 最终归档](PROJECT-HANDOFF-HISTORY.md#v1-17c-最终交付归档)，继承完整期初证据链。
4. 阅读 [V1-17 需求与规划](V1-17-REQUIREMENTS.md)、[V1-16 需求及规划](V1-16-REQUIREMENTS.md)、[主数据迁移契约](V1-16B-MASTER-DATA-MIGRATION.md) 和 [期初冻结验证契约](V1-16C-OPENING-INVENTORY.md#服务和-v1-17-契约)，按需查阅 [产品模型](PRODUCT-MODEL.md)、[库存模型](INVENTORY-MODEL.md)、[权限](PERMISSIONS.md) 和 [API 契约](API-CONTRACTS.md)。
5. 规划任务时阅读 [架构决策](ARCHITECTURE-DECISION-RECORD.md)、[适配边界](ERPNEXT-V1-ADAPTATION-BOUNDARIES.md)、[实施计划](V1-IMPLEMENTATION-PLAN.md)、[开发 Backlog](V1-DEVELOPMENT-BACKLOG.md) 和 [验收清单](V1-ACCEPTANCE-CHECKLIST.md)。需要复核既往用例时查阅 [历史交接](PROJECT-HANDOFF-HISTORY.md)。
6. 阅读 [V1-17D 最终交付归档](PROJECT-HANDOFF-HISTORY.md#v1-17d-最终交付归档) 和 [本地 DEMO 日常使用手册](../dev/v1/README.md#本地-demo-日常使用手册)，先完成长期 DEMO 与开发工作区的隔离设计。
