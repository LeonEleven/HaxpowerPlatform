# HaxpowerPlatform 历史交接与工程证据

本档案保留各阶段当时记录的验收范围、故障与恢复、PR、CI 和未决事项。文中的 Draft、待确认、等待 CI、下一任务及 main 均指各记录当时的状态。当前合并状态、决策和后续任务见 [项目交接](PROJECT-HANDOFF.md)。

## 4. 历史技术验证

下表中的实测来自各阶段锁定环境的实验报告。正式开发和生产验收使用 V1 清单逐项复核。

| 阶段 | 实测或规划及边界 | 证据 |
| --- | --- | --- |
| Stage 0 | 在 WSL、Docker Desktop 上验证独立 Compose、Frappe/ERPNext 建站、网页和 API；复核静态资源。成果是技术实验环境。 | [环境检查](ENVIRONMENT-REPORT.md) · [容器基线](STAGE0-BOOTSTRAP-REPORT.md) · [建站](STAGE0-ERPNEXT-INSTALL-REPORT.md) · [静态资源](STAGE0-ASSET-REPAIR-REPORT.md) |
| Stage 1 | 实测 ERPNext 原生批次、数量链路和估值行为，数量场景的 GL 结果限于报告中的样本配置。 | [原生批次与估值](STAGE1-BATCH-VALUATION-REPORT.md) · [PR #5](https://github.com/LeonEleven/HaxpowerPlatform/pull/5) |
| Stage 1B | 实测按 SKU 的 NO_BATCH 系统映射及有批次、无批次精确收发；正式报表、导出与期初另验。 | [无批次报告](STAGE1B-NO-BATCH-ADAPTER-REPORT.md) · [PR #6](https://github.com/LeonEleven/HaxpowerPlatform/pull/6) |
| Stage 1C | 实测专用角色、叶仓授权及原生访问边界，发现额外原生库存角色会扩大可见性；动态仓库和全部正式入口待验。 | [权限报告](STAGE1C-PERMISSION-BOUNDARY-REPORT.md) · [PR #7](https://github.com/LeonEleven/HaxpowerPlatform/pull/7) |
| Stage 1D | 实测原生关联的发出、在途和多次接收，有批次及无批次均有样例；正式多行并发、权限及异常流程待验。 | [移库报告](STAGE1D-TRANSFER-VALIDATION-REPORT.md) · [PR #8](https://github.com/LeonEleven/HaxpowerPlatform/pull/8) |
| Stage 1E | 实测按批次盘点、并发扣减、部分接收、精度和回滚。发现原生取消会改写历史 SLE、解除原 Bundle 关联，缺截止版本会让旧盘点覆盖结果。 | [库存完整性报告](STAGE1E-INVENTORY-INTEGRITY-REPORT.md) · [PR #9](https://github.com/LeonEleven/HaxpowerPlatform/pull/9) |
| Stage 1F | 实测完整业务事件同事务、反向纠错及剩余在途退回；用原生流水和业务事件校验基线并拒绝旧盘点。冻结、跨范围截止及轻量版本模型待验。 | [审计与盘点报告](STAGE1F-AUDIT-COUNT-REPORT.md) · [PR #10](https://github.com/LeonEleven/HaxpowerPlatform/pull/10) |
| Stage 2A | 在独立站点实测 Frappe-only 的真实 NULL、并发、数量事务、盘点、移库及部分权限。报告的路线建议为当时技术对照，正式扩展和恢复未验。 | [Frappe-only 报告](STAGE2A-FRAPPE-ONLY-SPIKE-REPORT.md) · [PR #11](https://github.com/LeonEleven/HaxpowerPlatform/pull/11) |
| Stage 2B | 实测 ERPNext 原生有效数量账、轻量日志、反向单据、幂等及故障回滚。批次候选规范经过 HTTP 和清洗预览验证；多行、全面后台隔离、备份恢复和下游补偿仍待验。 | [轻量审计报告](STAGE2B-LIGHTWEIGHT-AUDIT-REPORT.md) · [PR #12](https://github.com/LeonEleven/HaxpowerPlatform/pull/12) |
| Stage 3A | 形成正式 V1 工程隔离、实施 Backlog、验收门槛和长期交接，属于设计规划。 | [实施计划](V1-IMPLEMENTATION-PLAN.md) · [PR #13](https://github.com/LeonEleven/HaxpowerPlatform/pull/13) |

## V1-01 至 V1-15 历次交接证据

**状态快照，2026-11-23（Asia/Shanghai）。** V1-01 PR #14、V1-02 PR #15 和 V1-03 PR #16 已合并。V1-03 交付品牌档案、独立 SKU 和 ERPNext Item/UOM 映射。V1-04 从 PR #16 的合并提交 `65e1992bed4a5ddaaf19d2096449ecf2b138055e` 开始，在 PR #17 交付仓库、库位和原生叶仓映射。LeonEleven 于 2026-11-23 09:17 合并，基线提交为 `cc5dbd3ed3e62d6990dd06ab3ef021cfa3d2d582`。

| 文档 | 当前范围 |
| --- | --- |
| [开发 Backlog](V1-DEVELOPMENT-BACKLOG.md) | V1-01 至 V1-22，共 22 项。 |
| [验收清单](V1-ACCEPTANCE-CHECKLIST.md) | A01 至 A19，共 19 项待正式验收。 |
| [生产就绪差距](PRODUCTION-READINESS-GAPS.md) | G01 至 G12 待关闭；B05 已批准，其余 B 项未决部分待业务确认。 |

- **A01 本地证据。** WSL2 的 Docker 启动正式项目并核对镜像、上游提交、导入来源及现场数据库用户 `hpv1_dev`。11 项预检测试在 Python 正常和优化模式通过，并实测占用端口、实验项目和站点覆盖被拒绝。第二个工作区独立准备同一套锁定依赖。开发站通过 Web 和 Socket.IO 回环烟测及非法 Host 拒绝检查，worker 和 scheduler 实际运行。
- **A02 本地证据。** `haxpower-v1-dev.localhost` 从空站实际安装 ERPNext 与 `haxpower_v1`，两次 `bench migrate` 和 2 项 Frappe 集成测试完成。第二工作区空站安装及重复迁移通过，按表结构、样例记录和补丁日志比较的 SHA-256 均为 `3925938fe7bf3e3791781b8928b3f7f8f217af8a5dd5d674acd1256ae4c918fb`。另一个隔离站点从合成 0.1.0 升级，实测后置补丁失败时新增列和已提交补丁仍在。恢复数据库、站点配置和公私文件后，样例与故障前摘要 `b79dd23bf89309cd0e95c0699dc412d348855c14f124938b91a8466c39998e6f` 一致。重试并复跑后，1 条既有记录和 1 条补丁日志的摘要保持 `efffda3c97d7dafb67a6b08f97e8276a54b1a60b0a398334111af84301b3b8ee`。本地临时项目经归属校验完成清理，实验容器、网络和卷与启动前快照一致。
- **V1-02 本地工程证据。** 核对 Bench 副本与 checkout 的文件内容后，Frappe/ERPNext v16.55.0、MariaDB 11.8.9 的隔离空站通过 11 项目录测试和 2 项 V1-01 回归。覆盖 105 个候选选项、精确 Decimal、停用值保留、数据库唯一键及审计故障回滚。已登录的合成员工通过 8 项原生 REST v1/v2 和 `frappe.client` 写入拒绝检查，七张目录表无副作用。Web、Socket.IO、非法 Host 拒绝、worker 和 scheduler 的回环烟测通过。
- **V1-02 迁移证据。** 空站安装和重跑迁移的数据及表结构摘要一致，SHA-256 为 `04468ba2b9783c80c50bf94dcb705c3d15a039b91c204f4e9747a8b7a5b1baee`。带既有合成记录的 0.1.0 站验证了迁移故障及同一备份点的数据库、站点配置和公私文件恢复。升级至 0.3.0 后，既有记录和补丁历史保留，包含停用选项、规格属性与审计的 9 条合成目录记录在两次重跑后摘要保持 `f93886f1c99cf6b043d02453fc6863813b76021d2769b7cbc7fde27dd1ee6fa1`。升级站用当前代码复跑 13 项 Frappe 集成测试通过。
- **V1-03 隔离验证。** Frappe/ERPNext v16.55.0 和 MariaDB 11.8.9 上通过 21 项 Frappe 测试、两组独立连接争用、17 项认证 HTTP 拒绝、两项原生读取隐藏映射标记，以及 Web、Socket.IO、worker 和 scheduler 烟测。同规格的两个品牌 SKU 各自拥有稳定领域 ID 和独立原生 Item。
- **V1-03 迁移证据。** 合成规格历史、SKU 及原生 Item 映射在本地站点两次 migrate 后快照一致，SHA-256 为 `bf17f66f3f7af89eb363ef97041e39525fe4750f7d6c6e5ad0f6ec33e38ae736`。空站安装、固定 V1-02 应用升级及旧版故障恢复的 CI 记录见 PR #16。

V1-03 沿用 `catalog.service.get_specification(specification_id)` 的稳定 ID 和维护权限。A03 的授权库存摘要与带批次的 SKU 独立扣减由后续库存、V1-15 和 V1-20 衔接。B01 的真实模板、无品牌建档、单位精度和数量上限，以及 B02 的员工字段和仓库范围继续待确认。SKU 停用保持阻断，待 V1-07/V1-09 接入完整库存引用和写入协调。

**V1-04 隔离验证。** 锁定 Frappe/ERPNext v16.55.0 和 MariaDB 11.8.9 上通过 30 项 Frappe 集成测试，含 21 项既有回归。验证 W1–W4、八个物理叶仓、同公司映射、数据库唯一键、失败回滚、真实原生草稿引用及在途保护。两个独立 MariaDB 连接竞争同一叶仓仅提交一份映射，第三个事务复核。12 项真实鉴权 HTTP 拒绝后映射和库存快照一致。

**V1-04 迁移证据。** 空站结构与重跑快照一致。锁定 V1-03 版本的合成规格、审计、品牌、SKU 和 Item 映射从同一备份集恢复后重试升级，原记录和稳定 ID 可复核。升级站增加仓库、库位和在途后，两次 migrate 的本地快照 SHA-256 均为 `b1c35d23a4f6008486e9407589178e6fc3997dd6a31b2254a8930a637569d91c`。远端实测与脱敏日志见 PR #17 的 CI 检查。

V1-04 的仓库和库位使用稳定 ID。每个库位独占同公司 ERPNext 原生叶仓，系统在途单独配置并从普通选择中排除。停用保持安全拒绝，等待库存引用及写入协调。B02 仍待确认。V1-05 从 V1-04 的合并提交开始实现仓库授权和原生入口守卫。在途发出、接收、部分接收与退回由 V1-10/V1-11 接入。

[V1-04 PR #17](https://github.com/LeonEleven/HaxpowerPlatform/pull/17) · [PR #17 CI](https://github.com/LeonEleven/HaxpowerPlatform/pull/17/checks) · [V1-04 Backlog](V1-DEVELOPMENT-BACKLOG.md#v1-04-仓库与库位映射) · [V1-04 技术设计](TECHNICAL-DESIGN.md#v1-04-仓库库位与原生叶仓)

**V1-05 权限基础。** 技术能力映射为未分配的 Frappe 角色，员工范围按所属公司和稳定领域 ID
计算。受控读取返回最小投影，Frappe 认证后的入口清单及 ORM 守卫保护受管原生资源。
本地锁定环境的空站及合成升级站各通过 39 项 Frappe 测试，含 30 项既有回归。真实 Cookie
会话矩阵通过 94 项检查，其中 57 项拒绝。验证拒绝前后的领域、原生映射、库存及审计快照，
并以独立 MariaDB 连接验证 SKU、叶仓和授权配置的并发一致性。
升级从已合并的 V1-04 开始，注入故障、恢复数据库及公私文件后保留已有规格审计、SKU、Item、
仓库、库位和在途映射。升级站两次迁移复跑快照一致。Web、Socket.IO、非法 Host、
worker 和 scheduler 烟测通过。B02、B04、B11 仍待确认。项目负责人 LeonEleven 于
2026-11-23 10:20（Asia/Shanghai）合并 PR #18，合并提交为
`36d77f9ae6b5bee17a74f23b689996632748c644`。

[V1-05 PR #18](https://github.com/LeonEleven/HaxpowerPlatform/pull/18) · [PR #18 CI](https://github.com/LeonEleven/HaxpowerPlatform/pull/18/checks) · [权限设计](PERMISSIONS.md#10-v1-05-技术机制) · [入口矩阵](ERPNEXT-V1-ADAPTATION-BOUNDARIES.md#v1-05-原生入口矩阵) · [V1-05 验证](../dev/v1/README.md#v1-05-权限验证)

**V1-06 批次映射，2026-11-23（Asia/Shanghai）。** LeonEleven 于 11:11 手动合并 PR #19，合并提交为
`ea015de74fd6c6201425c2e71a575bd04b39ac17`。从 V1-05 合并提交开始实现三态选择、逐 SKU 的
实批次和无批次映射、原子启用 Item 批次、原生 Batch 权限和管理员诊断。App 版本为
0.7.0。锁定环境空站通过 47 项 Frappe 测试，含 39 项既有回归。B03 候选版本只用于合成数据。
V1-07 在共用库存事务中接入批次、操作权限和仓库范围。
正式收发的 Batch/Bundle 记账及逐桶数量验收由 V1-08/V1-09 继续完成。

[V1-06 PR #19](https://github.com/LeonEleven/HaxpowerPlatform/pull/19) · [PR #19 CI](https://github.com/LeonEleven/HaxpowerPlatform/pull/19/checks) · [V1-06 开发验证](../dev/v1/README.md#v1-06-批次验证) · [批次服务](TECHNICAL-DESIGN.md#v1-06-批次映射和事务)

**V1-07 库存执行内核，2026-11-23（Asia/Shanghai）。** 从 PR #19 的已合并提交开始。App 0.8.0
包含稳定多行身份、精确桶合计、当前读、一次提交的事务边界、授权后重放与轻量原生关联。
真实数量仍由 ERPNext 维护。LeonEleven 于 14:37 手动合并 PR #20，提交为
`d48e97115bb80acfae8b29cbef17ff18d5eaba7a`。B01、B03、B08 待确认。

本地隔离 MariaDB 11.8.9 验证四组双连接争用、旧读视图、真实锁等待超时、提交前断连和提交后
回包丢失。新连接核对 11 个已提交请求及 82 条原生替身关联。114 项真实 Cookie 会话检查通过，
其中新增 6 项库存单据、请求、日志或内部执行入口拒绝。连续两次迁移、故障恢复及恢复后迁移的
合成操作快照一致，SHA-256 为 `1af3cdaed67bb4262fb27c7b4b0ee6b1437c86fe5438ceefff964584381f9d07`。
通过同一备份点恢复数据库、站点配置和公私文件。空站、升级站和恢复站均通过 47 项 Frappe 回归。
恢复后再次执行并发及故障探针，核对累计 22 个已提交请求和 164 条原生替身关联。Web、Socket.IO、
非法 Host 拒绝、worker 和 scheduler 烟测通过。专属隔离项目资源已验证归属并清理。

[V1-07 PR #20](https://github.com/LeonEleven/HaxpowerPlatform/pull/20) · [PR #20 CI](https://github.com/LeonEleven/HaxpowerPlatform/pull/20/checks) · [V1-07 执行内核](TECHNICAL-DESIGN.md#v1-07-库存执行内核) · [隔离验收路径](../dev/v1/README.md#v1-07-库存事务验证)

**V1-08 多行入库，2026-11-23（Asia/Shanghai）。** App 0.9.0 从已合并的 PR #20 开始，
实现显式批次与无批次的收货草稿、一次提交边界、原生 Material Receipt 与逐行业务关联。
在锁定的隔离环境跟踪每条 Detail、Bundle 和有效 SLE，按域 SKU、物理库位和批次对账并复核 Bin。
在第一条原生流水前检查 ERPNext 的显式精度，避免原生累计余额按两位失配。
已核对六行、五桶及零估值样本的零 GL 结果。独立永续库存候选以 2 单位、4.25 单价生成
借贷各 8.50 的两条 GL。双连接同键和异键竞争、原生故障回滚、断连恢复和 47 项既有
Frappe 测试通过。空站含原生库存的重复迁移快照一致，完整升级与恢复证据查看 PR 的检查。
真实员工入库等待 B01、B03、B12 放行。V1-09 从 V1-08 审查和手动合并后的提交复用
事务、权限和行关联，并接入原生 Material Issue、精确扣减及可用量校验。

[V1-08 PR #21](https://github.com/LeonEleven/HaxpowerPlatform/pull/21) · [PR #21 CI](https://github.com/LeonEleven/HaxpowerPlatform/pull/21/checks) · [入库技术设计](TECHNICAL-DESIGN.md#v1-08-多行-material-receipt) · [入库验收路径](../dev/v1/README.md#v1-08-多行入库验证)

**V1-09 多行出库，2026-11-24 核对（Asia/Shanghai）。** LeonEleven 于 2026-11-23 16:42 手动合并
V1-08 PR #21，合并提交为 `841e3df4f046a44f63eb4787a1b8cee3c1a3d491`。App 0.10.0 从该
基线接入多行 Material Issue、精确可用量、两种明确批次选择、共用库存锁及原生逐行核对。
空站锁定环境通过 47 项 Frappe 回归、V1-08 原生入库和 V1-09 实际出库。独立连接核对
同 SKU 的 STD61、STD62、NO_BATCH，以及不同品牌和库位的数量隔离。两个写连接各读到
10 件后争用扣 7 与 6，READ COMMITTED 和保留旧读视图的 REPEATABLE READ 试验均只有
一笔生效。验证了 `1.125 − 0.125 = 1.000`、原生及日志故障回滚、COMMIT 前断连和
响应丢失重放。隔离永续库存样例扣 1 单位、估值减少 4.25，GL 借贷各 4.25。关闭期间、
库存冻结和 GL 拒绝后状态一致，估值重放保持数量。

本地从已合并的 V1-08 构造带真实入库的升级站，升级前后的快照 SHA-256 同为
`48b1ef5f41615d0cb86ec2130c1d29527b8ed17378d40a85c8fa48a2f605629e`。
新出库后两次 migrate 的快照 SHA-256 同为
`59468fa5858e3a6f22750b918083f6aca6451501051140df3439fe1f00157a40`。
从同一备份点恢复数据库、站点配置及公私文件后，重新逐桶核对并完成出库。空站、升级站和
恢复站各通过 47 项 Frappe 回归。121 项真实 Cookie 会话检查覆盖原生出库 REST/Desk
拒绝和内部出库 HTTP 入口。Web、Socket.IO、非法 Host、worker 和 scheduler 烟测通过。

真实员工写入等待 B01、B03、B12 及业务授权。B08 和 B09 待业务决定。LeonEleven 于
2026-11-24 09:38（Asia/Shanghai）手动合并 PR #22，合并提交为
`b6a56e39c40bdd550d505c8cdf6507f45bc6142e`。V1-10 从该提交开始。

[V1-09 PR #22](https://github.com/LeonEleven/HaxpowerPlatform/pull/22) · [PR #22 CI](https://github.com/LeonEleven/HaxpowerPlatform/pull/22/checks) · [V1-09 技术设计](TECHNICAL-DESIGN.md#v1-09-多行-material-issue) · [出库验收路径](../dev/v1/README.md#v1-09-多行出库验证)

**V1-10 移库发出，2026-11-24 核对（Asia/Shanghai）。** App 0.11.0 接入多行草稿、
源和目标仓库双侧授权、原生 Material Transfer 和逐原行在途归属。发出 Detail 关联源
Outward 与 Transit Inward 两条有效流水，原目标库位固化供接收使用。空站 47 项 Frappe
回归、精确两腿及跨单归属对账、双侧授权、独立连接争用和断连恢复已实测通过。独立永续库存
候选生成 4.25 的双向库存账户 GL 后触发完整回滚。B04 同仓策略及接收岗位、
B01、B03、B08 和 B12 保持待确认，发出仅在隔离合成环境启用。下一项为 V1-11。由项目负责人
审查后，LeonEleven 于 10:46 手动合并 PR #23，合并提交为
`a6d2bc4da1011922c78ff9ac06e88849e71695c0`。V1-11 从该提交开始。

[V1-10 PR #23](https://github.com/LeonEleven/HaxpowerPlatform/pull/23) · [PR #23 CI](https://github.com/LeonEleven/HaxpowerPlatform/pull/23/checks) · [V1-10 技术设计](TECHNICAL-DESIGN.md#v1-10-两阶段移库发出) · [隔离验收](../dev/v1/README.md#v1-10-两阶段移库发出验证)

**V1-11 部分接收与返源，2026-11-25 核对（Asia/Shanghai）。** App 0.12.0 从已合并的
V1-10 开始。支持逐原行部分、多次及多行接收、剩余多次退回，以及累计量和含退回的关闭结果。
接收使用原生 End Transit，返源追加独立 Material Transfer。原发出仍是单据的生效操作。
后续动作各自推进 revision，已提交请求按当时结果及当前双侧授权重放。

锁定合成站验证发 10、接 6、退 4，分三次接收 3、2、5，实批次与 NO_BATCH 混合，
同桶跨单归属、精确小数和同一业务动作跨两个原生接收单的原子性。三组双写争用、固定旧读
视图、接收/退回重放、权限撤销和断连恢复通过独立连接核对。接收、返源遇关闭期间、库存
冻结或 4.25 借贷原生 GL 均回滚。正式员工数量写入继续关闭，B01、B03、B04、B06、B07、
B08 和 B12 保持待确认。含原生库存的合成站连续两次 migrate，完整快照 SHA-256 均为
`fc0603c77fa796a9dd1e9e6d1206ad526180093ad631dbe38519ff1d9857bbfe`。

升级站在已合并的 V1-10 App 上生成两笔真实发出，升级时核对原单、归属、原生流水及请求。
V1-11 对历史移库部分接收和返源，保留已关闭与仍有在途各一笔。重复迁移及迁移故障后的
同备份集恢复通过，数据库、站点配置和公私文件均已核对。升级站的完整快照 SHA-256 为
`538816a3591007d985a254dc2edd3483b88e9e6714b98d57f0ac5dd517291a1d`。
恢复后原单剩余 4 件返源并关闭，历史发出请求仍返回原 revision 2。升级和恢复均通过 47 项
Frappe 回归，真实 Cookie 会话矩阵通过 128 项检查。
V1-11 经审查及手动合并后进入 V1-12 盘点版本集成。

[V1-11 任务分支](https://github.com/LeonEleven/HaxpowerPlatform/tree/feat/v1-11-transfer-receipt-return) · [V1-11 PR](https://github.com/LeonEleven/HaxpowerPlatform/pulls?q=is%3Apr+head%3Afeat%2Fv1-11-transfer-receipt-return) · [验证入口](../dev/v1/README.md#v1-11-部分接收及返源验证)

[V1-03](V1-DEVELOPMENT-BACKLOG.md#v1-03-品牌-sku-与原生-item-映射) · [V1-03 PR #16](https://github.com/LeonEleven/HaxpowerPlatform/pull/16) · [PR #16 CI](https://github.com/LeonEleven/HaxpowerPlatform/pull/16/checks) · [V1-02 PR #15](https://github.com/LeonEleven/HaxpowerPlatform/pull/15) · [PR #15 CI](https://github.com/LeonEleven/HaxpowerPlatform/pull/15/checks) · [V1-01 PR #14](https://github.com/LeonEleven/HaxpowerPlatform/pull/14) · [PR #14 CI](https://github.com/LeonEleven/HaxpowerPlatform/pull/14/checks)

**V1-12 PR #25 已合并，2026-11-25（Asia/Shanghai）。** 本次核对 V1-11 PR #24 已由
LeonEleven 于 09:54 手动合并，main 为 `2c8f42970112176b61e198081b82e084688c7649`。
V1-12 专属分支 `feat/v1-12-stock-count-versioning` 的 App 0.13.0 实现 LOCATION / SKU / BUCKET、
服务端快照、实盘显式确认与零、新发现桶、差异与无差异完成、版本陈旧拒绝及追加重盘。
B05-01–04 的正式批准日期和来源已写入 DECISIONS 第 8 节，其他 B 项不因此获批。

统一执行内核从实际有效 SLE / Bundle 与轻量关联提取数量动作，同事务推进库位、SKU 和桶版本，
包含移库源、Transit、目标两腿。安装/迁移在共享守卫及原生对账后初始化 generation，重复迁移不重置；
不连续的旧任务必须重盘。原生盘点使用锁定版 Stock Reconciliation，逐桶核验全部有效流水的净差。
无差异完成明确记录无数量动作，原生引用检查只对这条受控路径按真实差异集合执行。

本地隔离合成站已通过既有真实入库、并发、故障和估值回归；盘点主矩阵通过三种范围、混合批次/品牌、
实盘零、账面零盘盈、发现桶、无差异、无关范围变化、数量往返过期、重盘、双连接竞争、幂等/撤权、
日志/版本/状态/请求故障回滚及提交断连恢复。扩展写入竞争、原生期间/GL、回填中断零残留已通过。升级、一致恢复、Frappe 和 HTTP 全套验证通过，见 [V1-12 验证报告](V1-12-STOCK-COUNT-REPORT.md) 和 [PR #25 完整 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/45561795379/job/139026998758)。A06 保留发布验收条件。

正式员工数量写入继续关闭；B01/B02/B03/B04/B07/B08/B11/B12 的未决部分保留。B06 见下方 V1-13 记录。
原生 helper 所需类型权限由支持的 Custom DocPerm 提供，受管详情、HTTP 与原生生命周期守卫继续执行。
当前使用共享锁及全量受管历史核对，生产放行前须评估大历史量时的锁耗时。
项目负责人手动合并后的 main 为 `66220768e4bfed72cf455a862acb74b0ff44b9c9`。V1-13 从该提交开始。

[V1-12 任务分支](https://github.com/LeonEleven/HaxpowerPlatform/tree/feat/v1-12-stock-count-versioning) ·
[V1-11 PR #24](https://github.com/LeonEleven/HaxpowerPlatform/pull/24) ·
[盘点验证入口](../dev/v1/README.md#v1-12-非冻结盘点和库存版本验证)


**V1-13 Draft PR #26，2026-11-25（Asia/Shanghai）。** App 0.14.0 接入站点级审批开关、不可变提交快照、
修订重提、批准/驳回/撤回、移库发出前撤销，以及原生记账与审批成功的原子事务。B06-01–08
由项目负责人在 V1-13 任务书第二节批准，见项目决策第 9 节。待审批盘点遵循 B05 代次和版本，
过期后通过撤回及重盘衔接。移库接收及带原因余量退回无需重复审批。项目的审批人和库存操作者
独立授权，原生执行身份及触发者分别入账。

已核对空站安装、47 项 Frappe 回归、空站重复迁移及原生收发回归。隔离审批探针通过开关与跨公司、
身份桥接、盘点版本、移库双侧、独立连接竞争、原生及审批写入故障、断连和失败竞争。
升级恢复与最新工程状态见 Draft PR 的 Actions。A06、A10、G06 保留发布、
附件和浏览器验收条件。员工正式数量 HTTP 写入继续关闭。B02/B04/B07/B08/B10/B12 保持待确认。
经本任务架构审查及负责人手动合并后，下一任务为 V1-14 纠错。V1-20 增加多年合成库存流水规模的持锁、
并发和性能验证。

[V1-13 任务分支](https://github.com/LeonEleven/HaxpowerPlatform/tree/feat/v1-13-approval-workflow) ·
[Draft PR #26](https://github.com/LeonEleven/HaxpowerPlatform/pull/26) ·
[Actions 检查](https://github.com/LeonEleven/HaxpowerPlatform/pull/26/checks) ·
[验收入口](../dev/v1/README.md#v1-13-库存审批验证)

**V1-14 PR #27 已合并，2026-11-27（Asia/Shanghai）。** V1-13 PR #26 已于 14:47 合并，
V1-14 从 `3358612b41c51c7294bdc8e3069dde8ae0408794` 开始。项目负责人在任务书第二节批准
B07-01–06 和 B08-01–03，见 [项目决策第 10 节](DECISIONS.md#10-b07-库存纠错与-b08-审计留存2026-11-26)。
App 0.15.0 在隔离候选中加入反向纠错、独立审批、下游人工审核、原行额度及轻量追溯。保留 V1-11 余量返源。
B02 岗位、B11 生产备份和 B12 正式估值待审。G04/G07/G08 保留生产验收条件。V1-20 须复核多年历史量、
共享锁耗时和正式审批权限。工程验收证据见任务 PR 的检查；合并后下一任务为 V1-15 查询和报表。

[Draft PR #27](https://github.com/LeonEleven/HaxpowerPlatform/pull/27) ·
[V1-14 工程检查](https://github.com/LeonEleven/HaxpowerPlatform/pull/27/checks) ·
[合成验证入口](../dev/v1/README.md#v1-14-专项纠错与轻量审计验证)

**V1-15 Draft PR #28，2026-11-27（Asia/Shanghai）。** PR #27 已由项目负责人合并。本任务以重新核对的
`5409db95919f8c86b7d003802a2cee1126a21ad8` 为分支基线，App 0.16.0 提供受控员工目录、
库存与报表、分级审计、私有 Excel 和下载重验。B02/B09 已批准部分及来源见
[项目决策第 11 节](DECISIONS.md#11-b02-和-b09-查询权限及功能范围)。任务分支包含
[隔离验证及恢复入口](../dev/v1/README.md#v1-15-目录库存读取与导出验证)。
隔离站的 48 项 Frappe 测试、员工 Cookie HTTP、原生一致读取和 Excel 撤权已通过。升级及发布
证据随 [Draft PR #28](https://github.com/LeonEleven/HaxpowerPlatform/pull/28) 的
[工程检查](https://github.com/LeonEleven/HaxpowerPlatform/pull/28/checks) 核对。审查及负责人
合并后，下一任务为 V1-16 期初文件预览和清洗。

## V1-15 最终架构评审

ChatGPT 对 PR #28 进行了两轮架构评审，依据 GitHub 实际源码与 CI 日志，未独立运行本地环境测试。初次完整 CI 通过后，首轮审查发现 P1 权限问题：仅有 `INVENTORY_READ` 的员工可能通过库存摘要、动态技术属性搜索或 Excel 导出取得受 `PRODUCT_READ` 限制的字段。Codex 在原分支和原 PR 修复，最终复审提交为 [`3a9f6ec1b0f902d6a87cfbedcfcb77de2e74bd87`](https://github.com/LeonEleven/HaxpowerPlatform/commit/3a9f6ec1b0f902d6a87cfbedcfcb77de2e74bd87)。

- 产品与库存读取独立授权。仅有库存读取权时，摘要与搜索限于基础 SKU 字段和授权库存。完整技术属性及技术筛选要求 `PRODUCT_READ`，双权限用户保留完整 AND 搜索。
- Excel 记录实际字段及查询对技术字段的依赖。撤销 `PRODUCT_READ` 后，含技术字段或依赖技术筛选的旧文件拒绝状态查询与下载。合法且仅依赖库存授权的文件仍按其现有权限检查。无法证明字段授权的旧记录须重新生成。
- 最终完整 CI 通过。真实 Cookie HTTP 验证字段隔离、AND 搜索、Excel 字段来源、撤权与完整性，空站、升级站、恢复站各通过 48 项 Frappe 测试。ChatGPT 建议项目负责人手动合并，工程证据限于隔离环境，生产放行仍按验收清单签核。 [最终完整 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/45931880342) · [隔离验证入口](../dev/v1/README.md#v1-15-目录库存读取与导出验证)

## PR #29–#33 阶段快照原文

**2026-11-29（Asia/Shanghai）V1-16C PR #33 架构审查补充。** 基线为 `37a29a0d34fa0c77cfa2a93c3397e3a7383b0a9e`，App 保持 0.19.0。隔离站复现普通明盘旧编码泄漏及无运输证据的排除。补充实际字段分类和撤权重验、排除行实物证据、带版本的盘点工作簿、确定与疑似重复处理、明盘差异及封存历史投影。复验证据随原 Draft PR 更新。 [Draft PR #33](https://github.com/LeonEleven/HaxpowerPlatform/pull/33) · [审查基线 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46223446388) · [期初库存契约](V1-16C-OPENING-INVENTORY.md)

**2026-11-29（Asia/Shanghai）V1-16C 实施基线。** PR #32 于 2026-11-28 23:52:19 手动合并，`origin/main` 为 `342dc09fcaaddad8116ba2a8cd106ed2210a469f`，App 0.18.0。最终复审提交 `4223604edfb7c7325b2e95abd2fb6e36cb9907f2` 修复六项问题，包括人工字段变更保护、跨任务目标竞争、执行期源证据重验、历史状态审核、旧式编码兼容及完整来源缺失范围。最终 CI 46153192714 通过。规模演练含首次 260 规格／548 SKU，重放身份一致，第二版 261 规格／550 SKU。三轮审核后阻断均为零，既有库存和业务历史一致。 [已合并 PR #32](https://github.com/LeonEleven/HaxpowerPlatform/pull/32) · [V1-16B 最终 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46153192714)

**2026-11-29（Asia/Shanghai）V1-16C 工程交付。** App 0.19.0 提供期初旧库存适配、来源映射、明盘与盲盘、差异及不可变冻结。工程数据仅使用合成记录。下一阶段 V1-17 须独立授权并确认 B12。正式员工库存数量 HTTP 写入保持关闭。 [Draft PR #33](https://github.com/LeonEleven/HaxpowerPlatform/pull/33) · [期初库存契约](V1-16C-OPENING-INVENTORY.md)

**2026-11-28（Asia/Shanghai）V1-16B PR #32 架构复审补充。** 基线为 `dad47fa405a35428f2d12b33a000f89ea647a86d`，App 保持 0.18.0。隔离站复现字段基线吸收、跨任务 SKU 冲突、源文件完整性和空状态问题。补充字段级审核锚点、执行期目标键和证据复查、旧代码结构、显式状态及完整范围缺失报告。业务规模合成导入和完整工程证据见同一 Draft PR。 [Draft PR #32](https://github.com/LeonEleven/HaxpowerPlatform/pull/32) · [审查基线 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46135401454) · [迁移契约](V1-16B-MASTER-DATA-MIGRATION.md)

**2026-11-28（Asia/Shanghai）V1-16B 实施基线。** V1-16A PR #31 于 17:23:42 由项目负责人合并，`origin/main` 为 `f3b43cf522b86fe22dfd4b0012c39005396d36ff`。最终复审提交为 `c059b31dbae5e41df5e10324760e1ba13e89d93b`，App 0.17.0。P1-01 修复 SKU LEGACY 原文被默认清理的问题，采用可逆存储并兼容既有记录。P2-01 修正产品模型章节编号及引用。最终工程 CI 46107165107 已通过。V1-16B App 0.18.0 的工作簿、主数据审核与受控导入见迁移契约，工程证据见任务 Draft PR。V1-16C 后续须另行授权。 [PR #31](https://github.com/LeonEleven/HaxpowerPlatform/pull/31) · [V1-16A 最终 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46107165107) · [V1-16B Draft PR #32](https://github.com/LeonEleven/HaxpowerPlatform/pull/32) · [V1-16B 契约](V1-16B-MASTER-DATA-MIGRATION.md)

**2026-11-28（Asia/Shanghai）V1-16A。** PR #30 于 09:54 手动合并，实施基线为 `2794a4556bd45bada286d25d2cb9e7e365eb8f57`。V1-16A 在 `feature/v1-16a-formal-master-data` 交付 App 0.17.0，工程运行结果以任务 PR 为准。架构评审与手动合并完成后，后续工程任务为 V1-16B 主数据迁移与审核，须单独授权。正式员工库存数量 HTTP 写入保持关闭。 [PR #30](https://github.com/LeonEleven/HaxpowerPlatform/pull/30) · [V1-16A Draft PR #31](https://github.com/LeonEleven/HaxpowerPlatform/pull/31)

**2026-11-27（Asia/Shanghai）核对。** V1-01 至 V1-15 已完成工程阶段验收及 ChatGPT 架构评审，PR #14–#28 均已合入 main。LeonEleven 于 15:44 手动合并 [V1-15 PR #28](https://github.com/LeonEleven/HaxpowerPlatform/pull/28)。核对时的 `origin/main` 为 [`b3cf05a06372be9e5e47653d243d250033d00f58`](https://github.com/LeonEleven/HaxpowerPlatform/commit/b3cf05a06372be9e5e47653d243d250033d00f58)，已合入的 App 版本为 0.16.0。正式员工库存数量写入 HTTP 入口继续关闭，开放须完成发布验收并取得明确授权。

**2026-11-28（Asia/Shanghai）核对。** [PR #29](https://github.com/LeonEleven/HaxpowerPlatform/pull/29) 已于 2026-11-27 16:29 手动合并，远端 main 为 [`1ed9e04a96a8ead29e6a17bc71e7affb97235306`](https://github.com/LeonEleven/HaxpowerPlatform/commit/1ed9e04a96a8ead29e6a17bc71e7affb97235306)。项目负责人已批准 B01、B03 和 B10 共 33 项业务规则。下一步为架构评审本次文档 PR，由项目负责人手动合并。拆分提案经合并成为规划基线后，从 V1-16A 正式主数据规则完善开始编写任务书并取得实施授权。V1-16A/B/C 全程不改变库存数量，V1-17 专项签核后执行正式原生入账与逐桶核对。 [项目决策](DECISIONS.md#12-b01-b03-b10-正式业务规则) · [V1-16 需求及规划](V1-16-REQUIREMENTS.md) · [开发 Backlog](V1-DEVELOPMENT-BACKLOG.md#v1-16-拆分规划)

**2026-11-28（Asia/Shanghai）PR #31 复审补充。** SKU LEGACY 采用版本化转义存储并保留旧记录事实，修复产品模型章节编号。复现、升级与授权检索证据见原 PR。 [PR #31 验收证据](https://github.com/LeonEleven/HaxpowerPlatform/pull/31) · [正式建档](PRODUCT-MODEL.md#16-v1-16a-正式建档)

## 第三个架构会话交付与工程证据

**2026-11-29（Asia/Shanghai）归档。** 项目负责人 LeonEleven 手动合并 PR #30–#33。以下最终 CI 均已完成并通过，运行的 head SHA 与最终审查提交一致。审查结论来自第三个 ChatGPT 架构会话，工程结果来自 PR 和 Actions。该阶段完成了从旧系统主数据到实盘冻结的业务规模合成演练。正式生产迁移与上线仍按发布清单独立验收。 [发布验收清单](V1-ACCEPTANCE-CHECKLIST.md)

| PR | 最终审查提交 | 最终 CI | 合并时间（Asia/Shanghai） | 合并提交 |
| --- | --- | --- | --- | --- |
| [#30 业务决策与拆分](https://github.com/LeonEleven/HaxpowerPlatform/pull/30) | `403dbb0bf1bad8d429bc26ad285a41d4c95f425c` | [46034497510](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46034497510) | 2026-11-28 09:54:28 | `2794a4556bd45bada286d25d2cb9e7e365eb8f57` |
| [#31 V1-16A](https://github.com/LeonEleven/HaxpowerPlatform/pull/31) | `c059b31dbae5e41df5e10324760e1ba13e89d93b` | [46107165107](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46107165107) | 2026-11-28 17:23:42 | `f3b43cf522b86fe22dfd4b0012c39005396d36ff` |
| [#32 V1-16B](https://github.com/LeonEleven/HaxpowerPlatform/pull/32) | `4223604edfb7c7325b2e95abd2fb6e36cb9907f2` | [46153192714](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46153192714) | 2026-11-28 23:52:19 | `342dc09fcaaddad8116ba2a8cd106ed2210a469f` |
| [#33 V1-16C](https://github.com/LeonEleven/HaxpowerPlatform/pull/33) | `56bc1e3ad5c8596cb097497129b26626ed57acd7` | [46234564390](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46234564390) | 2026-11-29 15:46:35 | `9f4efa80bf5d0e54fadfc41ad3e27955e5e648bc` |

### PR #30 业务决策持久化

审查通过，无补充修复要求。持久化 B01 产品主数据 15 项、B03 历史及正式批次 8 项和 B10 期初迁移与演示数据 10 项，共 33 项批准规则。V1-16 正式拆分为 V1-16A/B/C，保留 V1-17 至 V1-22 原编号。A/B/C 不产生库存数量事实，V1-17 负责专项签核、原生期初入账及逐桶对账。 [正式业务规则](DECISIONS.md#12-b01-b03-b10-正式业务规则) · [首批配置与迁移](V1-16-PRODUCT-CONFIGURATION-AND-MIGRATION.md)

### PR #31 V1-16A 正式主数据

App 0.17.0 交付并发安全的规格和 SKU 自动编号、稳定的独立原生 Item 标识、规格级库存单位约束、产品与参数维护分权、历史标识无损保存与授权搜索。首批配置含 13 类、23 属性、90 条模板关联及无品牌和未知品牌两个业务身份。PC/SET 使用整数精度，单行上限 100,000。`b03-formal-1` 兼容候选策略的历史批次映射。

- P1-01 修复 Frappe HTML 清理改变 SKU LEGACY 原文的问题，复验可逆存储、既有记录读取和授权搜索。
- P2-01 修复产品模型重复章节编号和对应引用。

最终 CI 空站、带原生库存升级站及恢复站各通过 50 项 Frappe 回归，核对原生库存及历史证据。旧维护角色需人工重新授权。已有非正式编码工程规格及单位冲突依正式升级规则处置，历史库存身份保留。 [正式建档与升级边界](PRODUCT-MODEL.md#16-v1-16a-正式建档)

### PR #32 V1-16B 主数据迁移与审核

App 0.18.0 交付旧系统四表适配和标准 Excel、私有文件和类型化原始证据、持久来源身份、字段与属性值集合比较基线、受控审核建档及幂等执行，区分完整来源快照和部分增量。

- P1-01 修复连续增量的比较基线吸收人工修改。
- P1-02 在目录事务锁内重验跨任务 SKU 与目录业务身份冲突。
- P1-03 在批准及分组执行时重验原始文件和封存证据。
- P1-04 历史状态须显式审核，避免未经审核采用启用默认值。
- P2-01 适配实际旧式连续编码，歧义进入审核。
- P2-02 对完整来源快照的缺失记录生成审核提示。

首次合成导入为 260 规格、548 SKU、2,080 条技术属性记录。原样重放不重复建档。第二版增量达到 261 规格、550 SKU、2,086 条技术属性记录及 550 个独立原生 Item，库存数量事实不变。最终 CI 在空站、升级站、恢复站各通过 50 项 Frappe 回归，并复验恢复后续跑。 [主数据迁移契约](V1-16B-MASTER-DATA-MIGRATION.md)

### PR #33 V1-16C 期初库存准备

App 0.19.0 交付剩余四张旧库存表适配、仓库库位及 SKU 映射、B03 清洗和归并审核、明盲盘分权投影、`haxpower-opening-count-2` 模板、稳定盘点行键与发现键、独立实物排除处置、精确 Decimal 和差异核对、追加版本、不可变冻结及只读 `verify_frozen`。私有原件和冻结证据可在恢复站复验。

- P1-01 修复普通明盘暴露历史标识及文件撤权问题。
- P1-02 分离旧参考排除与实际实物覆盖的处置证据。
- P2-01 增加重复实盘识别及过期模板保护。
- P2-02 补充带旧参考明盘专项，验证已审和冻结历史报告使用封存投影。

ChatGPT 于 2026-11-29 完成复审。四项问题全部解决，未发现新增合并阻断，建议项目负责人手动合并。最终 CI 空站、升级站及恢复站各通过 50 项 Frappe 回归，恢复站重新验证 4 份冻结清单及其私有附件。

最终规模复验使用 261 规格、550 SKU、3 仓、7 库位及 1,000 条合成来源记录。249 条来源异常提示全部处置，实物排除和最终阻断均为 0。冻结 1,000 桶，含 44 个明确实盘零桶，端到端 101.59 秒。原生库存及既有业务事实逐项一致。 [期初库存契约](V1-16C-OPENING-INVENTORY.md)

### 旧系统资料与迁移背景

项目负责人曾提供旧系统 Excel、数据库导出表、README 和编辑界面截图作为架构分析输入。旧库存与流水曾被直接修改数据库。正式迁移保留只读旧系统和历史流水，无需修复全部旧流水。已批准的全新编码、历史标识、提前建档、旧账参考、实盘切换、明盲盘和演示数据边界见正式迁移文档。旧数据结构及字段以 V1-16B/C 契约为准。未确认的旧状态代码和 `product_no` 批次语义仍须用可靠来源核实。

原始旧系统资料不得加入 Git、CI 或测试夹具。开发与演示使用合成或经明确批准的非敏感派生数据，本地演示站与自动化测试站隔离。本阶段文档归档依据仓库及 GitHub 证据。 [配置和迁移](V1-16-PRODUCT-CONFIGURATION-AND-MIGRATION.md) · [主数据字段](V1-16B-MASTER-DATA-MIGRATION.md) · [库存字段](V1-16C-OPENING-INVENTORY.md)

## V1-17A 实施交接快照

2026-11-29（Asia/Shanghai）核对 PR #35 已合入 `4f3aaee62c66312f6e19324c1b8dc5efef60d91f`，审查 CI 46261260421 通过。V1-17A App 0.20.0 已提交 Draft PR，待工程 CI 和 ChatGPT 架构审查。隔离环境已完成 50 项 App 回归、正常及例外签核、多冻结覆盖和原生在途交接，专项流程前后数量事实一致。V1-17B 在获得独立授权后接入事务内验证和受控原生入账。 [Draft PR #36](https://github.com/LeonEleven/HaxpowerPlatform/pull/36) · [专项签核契约](V1-17A-OPENING-SIGNOFF.md)

2026-11-30（Asia/Shanghai）记录第一轮架构审查。审查基线为 `c1139106d6f0c910be807148ce1bd5aefff2ea98`，完整工程 CI 46275186207 已通过。P1-01 补充缺失来源 ID 的公司级实物处置核查，P2-01 提供独立签核人的封存证据分页审阅。修复沿用 App 0.20.0 和 Draft PR #36，等待复审。后续 CI 与专项探针证据见同一 PR。 [Draft PR #36](https://github.com/LeonEleven/HaxpowerPlatform/pull/36) · [第一轮审查基线 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46275186207)

## V1-17B 合并和 V1-17C 交接

2026-12-01（Asia/Shanghai）核对，V1-17B 已完成第二轮 ChatGPT 架构复审并由项目负责人合并 PR #37。最终复审提交为 `178caaa35a135f227def3b728d26807583febfc0`，完整 CI 为 `46417013805`，合并提交为 `525e3e951533aaf234c69d2d15464533bb645d36`，App 为 0.21.0。 [PR #37](https://github.com/LeonEleven/HaxpowerPlatform/pull/37) · [完整 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46417013805)

已授权 V1-17C 实施独立逐桶对账。 [对账契约](V1-17C-OPENING-RECONCILIATION.md)

## V1-17C 最终交付归档

- **第一轮架构审查。** 开发基线为 PR #37 合并提交 `525e3e951533aaf234c69d2d15464533bb645d36`（App 0.21.0）。第一轮审查基线 `92feaae4be34e22db6dec7376d49471a071ad786` 的两项 CI 通过。审查要求补充原始收货 Detail、Bundle 与 SLE 的精确关联，以及恢复确认及历史报告审计。 [第一轮完整 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46550674328) · [PR #38 交付记录](https://github.com/LeonEleven/HaxpowerPlatform/pull/38)
- **第二轮补充与验证。** 每条原始 Material Receipt 明细恰有一条入库 SLE。Detail 与 SLE 引用同一个 Bundle，Bundle 反向关联原凭证类型、编号及明细，批次分配的数量和方向一致。对账查找同一原凭证或明细下未被引用的 Bundle。隔离 MariaDB 向同一明细加入补偿的 +1 与 −1 SLE 及 Bundle，库存桶、Bin、Batch、业务净数量和在途事实均保持一致，对账报告与公司原始基线读取器仍分别阻断。净数量一致时仍须核查原生历史结构。恢复审计实际分页读取 14 条 `RECOVERIES` 记录，核实确认事件 ID、实际确认人、时间与结果。旧式 UNKNOWN 事件在解决前阻断。历史报告及其摘要保持不可变。 [安装迁移作业](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46567542243/job/142370187119)
- **最终复审、CI 与合并。** 项目负责人确认 ChatGPT 第二轮架构复审通过，最终提交为 `8771bc095af902d31517ec1eaba0b6e283038466`。GitHub 上的完整 CI `46567542243` 在同一提交通过 `isolated-install-and-migrate` 和 `opening-scale-and-restore`。项目负责人 LeonEleven 于 2026-12-01 14:43:37（06:43:37 UTC）手动合并，PR #38 状态为 Closed / Merged，合并提交为 `82b0d5f0e9b20dfad62f75393d45724ce83e4bb2`，App 为 0.22.0。 [PR #38](https://github.com/LeonEleven/HaxpowerPlatform/pull/38) · [最终 CI 46567542243](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46567542243)
- **公司级完整规模。** 261 个规格、550 个品牌 SKU、3 个仓库、7 个叶库位、1,000 个库存桶，其中 44 个明确实盘零、956 个正数桶。11 个执行组成功，共 12 个持久执行尝试、5 个恢复确认事件。全部 1,000 桶匹配。云端合成工程环境的对账事务约 28.20 秒，封存报告约 233,436 字节。正式生产容量和锁窗口仍须验收。 [规模与恢复作业](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46567542243/job/142370186722)
- **恢复复验。** 将同一恢复点的数据库、站点配置及公私文件恢复到独立站，重读不可变历史报告并生成新报告，全部 1,000 桶重新匹配。原生库存事实摘要在恢复前后均为 `70dc020852a295d655442ddc1461d1941d6ef9486216fc1888dc47cce06665c5`。 [规模与恢复作业](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46567542243/job/142370186722)
- **其他工程证据。** 29 桶混合用例包含 110,001 同桶合计，19 项持久数据库或文件故障注入均阻断。合法原始在途 5 PC 与新实物 3 PC 分别核对。已完成和部分执行的 0.21.0 计划均通过升级兼容验证，部分执行保留首组回执并安全续跑。数量及报告 COMMIT 回包丢失均验证恢复。正式员工数量 HTTP 写入保持关闭。 [安装迁移作业](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46567542243/job/142370187119)
- **后续交接。** V1-17D 是下一项工程任务，演示站规划已获业务批准，须独立取得实施授权。生产 `RELEASED` 尚未授权，A01–A19 和 G01–G12 继续验收。 [对账契约](V1-17C-OPENING-RECONCILIATION.md) · [当前交接](PROJECT-HANDOFF.md)

## ENG-01 开发基线与授权归档

2026-12-01（Asia/Shanghai），任务书基线与实际 origin/main 均为 `7d1ced37b2882df529ae125cae59159baa06f1bf`，PR #39/#40 已合并，App 0.22.0。开始时工作区干净、无开放 PR；从该 main 创建 `codex/eng-01-ci-governance`。负责人明确授权 ENG-01 优先于 V1-17D。当前实施中，终点为 Draft PR 架构审查，未正式交付。此前 V1-17C 归档中“下一项 V1-17D”保留当时语境，最新顺序以本记录和当前交接为准。 [CI 策略与验收](CI-STRATEGY.md) · [当前交接](PROJECT-HANDOFF.md)

ENG-01 已创建 [Draft PR #41](https://github.com/LeonEleven/HaxpowerPlatform/pull/41)，首次提交 `8a908da541e1d21329b3b4135c6d96ddf215fd85`。首轮 [Actions 46675049102](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46675049102) 因 GitHub 异步 merge metadata 与权威候选不一致而分类失败，统一门禁相应失败关闭。修复、真实后续 CI、候选及耗时记录以 [CI 策略](CI-STRATEGY.md#draft-pr-与首轮真实验证) 和 PR 当前 HEAD 验收记录为准。未合并、未启用保护、未放行生产。

ENG-01 真实连续 push 已自动取消旧运行 `46675421587` 和 `46675704281`，两次完整作业均 cancelled，最终门禁均 failure；没有把旧轻量成功转为完整成功。取消期间发现原日志管道子进程仍持 operation.lock，CI 包装已改为独立进程组传播信号，新增真实文件锁/忽略 TERM 的回归，40 项治理测试普通及 -O 均通过。修复提交为 `0fba4b6d714c22a30e9f6e9f4fc4cfd4cba30c53`，[真实运行 46676233868](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46676233868) 已启动。最终完整工程、取消清理及统一门禁结果以 PR #41 当前 Head 验收记录为准。

## ENG-01A 合并后运行验收

2026-12-02（Asia/Shanghai）。本专项由项目负责人授权，仅修改既有 L1 白名单内的交接文档，分支为 `codex/eng-01-acceptance`，开发基线为 `54be498e47ea27b0b034efc120da21c99f9138ae`。不修改 CI 实现、白名单、治理规则、正式 App 或版本；不修改仓库管理设置，不测试向 main 直推、强推、删除、合并或绕过保护。 [ENG-01A Draft PR #42](https://github.com/LeonEleven/HaxpowerPlatform/pull/42)

### ENG-01 架构审查与合并

项目负责人在 ENG-01A 任务书确认 PR #41 已通过 ChatGPT 架构审查，并于 2026-12-02 00:38:30（UTC+8）手动合并。GitHub 已核实状态 Merged、合并时间 `2026-12-01T16:38:30Z` 和合并提交 `54be498e47ea27b0b034efc120da21c99f9138ae`。合并前最终 Head 为 `500e7c1abb57dc01d8c76e585f1f396e568a4e38`，测试合并候选为 `64b4201b9698007b69eb9411a1b9fe41cfc888b8`，最终 PR 完整 CI `46677076736` attempt 2 全部通过。main 的 tree `6ca126405f57d93d2360ebe56ac7e300803a6abd` 与该候选相同，但不同事件与 run 的结果仍独立核验，不互相替代。App 保持 0.22.0。 [PR #41](https://github.com/LeonEleven/HaxpowerPlatform/pull/41) · [合并前最终 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46677076736/attempts/2)

### 真实 L1 反向运行

临时版本在本文件加入明确标识、故意指向不存在仓库文件的 Markdown 链接。该版本仅用于反向验收，保持 Draft，未尝试实际合并。错误链接已在本次正向候选中移除；目标名仅作为历史文字保留为 `ENG-01A-INTENTIONALLY-MISSING-ACCEPTANCE-TARGET.md`。

| 身份或结果 | 实际证据 |
| --- | --- |
| Head | `dc0fcfa6918b26cca651137e5144a994d6ad2d04` |
| Base / merge-base | `54be498e47ea27b0b034efc120da21c99f9138ae` |
| 实际候选 | `ad0f1a7cfe752a3b67466abef89aadeb1f47830f` |
| Run / Attempt / Event | `46698334958` / `1` / `pull_request` |
| classify | success，L1；完整 PR 与候选树均只有登记文档变更 |
| lightweight | failure；41 项治理测试普通及 -O 均通过后，文档检查在历史文档第 339 行报告唯一 `missing relative path`，退出码 1 |
| full | skipped；两项完整工程作业未创建、未安装 ERPNext、未启动规模恢复 |
| v1-required-gate | failure；没有签发轻量成功凭据，没有用 full 的合法跳过掩盖轻量失败 |
| 整体结果 | completed / failure，符合反向验收预期 |

[反向运行](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46698334958) · [失败的轻量检查](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46698334958/job/142824720658) · [失败门禁](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46698334958/job/142825158106)。分类制品已下载核对，binding 为 `70c9c72633ae8a56effb692af02b751506e4778d8766c02067b3f4a9200d0611`。这是真实 Actions 反向证据，不把本地模拟计为云端验收。

### 正向验收与性能口径

正向候选删除唯一故意错误链接，补充合并、保护和已发生的运行证据。[真实正向运行 46699224000](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46699224000) attempt 1 已整体成功；Head 为 `4f894538c2fc05c5f538c5967c428ef77a1be9bc`，Base/merge-base 为 `54be498e47ea27b0b034efc120da21c99f9138ae`，实际候选为 `8f2b77113c4379cdc17463299bd010443454a064`。classify success/L1、lightweight success、full skipped、v1-required-gate success。仅创建这四项结果，两项完整工程作业没有创建；没有安装 ERPNext 或启动重型集成/规模恢复。

三份制品已下载核对，context、candidate、PR 42、run/attempt 与 binding `699b235c34d7c3abaa36c928602426ffad40112f7fac3c8a25b87a3a945d3fcd` 全部一致。gate 明确要求两个轻量必需作业成功，并接纳 full 的合法 skipped，没有复用反向失败候选、其他 PR、手动或旧运行结果。

| 实测项 | UTC 起止 | 耗时 |
| --- | --- | --- |
| classify | 2026-12-01 17:06:35 → 17:06:47 | 12 秒 |
| lightweight | 17:06:50 → 17:07:17 | 27 秒 |
| v1-required-gate | 17:07:21 → 17:07:35 | 14 秒 |
| 首次作业启动 → 门禁结束 | 17:06:35 → 17:07:35 | 60 秒 |
| workflow createdAt → updatedAt | 17:06:32 → 17:07:35 | 63 秒 |
| createdAt → 首次作业启动 | 17:06:32 → 17:06:35 | 3 秒，包含排队/调度，非纯 Runner 排队独立量测 |
| 依赖作业之间的可观察间隙 | classify 结束到 lightweight 开始 3 秒；lightweight 结束到 gate 开始 4 秒 | 合计 7 秒，包含调度/可能排队 |

以上 UTC 日期对应 Asia/Shanghai 的 2026-12-02 01:06:32–01:07:35。按任务指定 43 分 06 秒（2,586 秒）基线对比 60 秒，耗时减少 `(2586-60)/2586 = 97.68%`，速度比 `2586/60 = 43.10`；两种指标起止口径差异明确保留。相同 createdAt → updatedAt 口径比较 63 秒则减少 97.56%、约 41.05 倍；相同首次作业 → 最后作业结束口径比较基线 2,581 秒与本轮 60 秒，则减少 97.68%、约 43.02 倍。不是相同测试范围的受控硬件比较，优化来自文档 L1 按批准规则跳过完整工程，而未删减 L3 断言或数据规模。本真实样本达到约 1–2 分钟目标，不作为后续所有 PR 的耗时承诺；纯 Runner 排队时间未能从这些字段独立分离。

本次归档形成新 Head，仍只改两份登记的 L1 文档。最终 Head 自身的实际正向运行身份、结果及耗时追加至 PR #42 描述；上面成功只属于已明确标识的正向候选，不转用为新 Head 成功证据，也不为自引用 SHA 反复创建提交。

比较基线为 PR #39 的 [完整 CI 46638197596](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46638197596)，Head `815e465f07d537db5d797da8e2580df0148e47af`，整体成功。GitHub `createdAt=2026-12-01T11:37:18Z` 至 `updatedAt=2026-12-01T12:20:24Z` 为指定基线 43 分 06 秒（2,586 秒）。首个作业 `11:37:22Z` 至最后作业 `12:20:23Z` 为 43 分 01 秒（2,581 秒）；分别记录以避免混淆排队/调度及收尾与作业执行口径。L1 将记录 classify、lightweight、gate 各自起止及首次作业启动至门禁结束总耗时，再计算减少比例与速度比。API 可观察的初始等待和依赖间隙包含调度与可能排队，不能冒称独立测得的纯 Runner 排队时间。

### main 后置与手动完整验证

两种运行都只验证合成工程，不替代 PR `v1-required-gate`。以下是 2026-12-02（Asia/Shanghai）本次归档时的实际制品与作业状态快照，未完成的最终结果保持待验；最新状态以 PR #42 的最终只读核查及对应 Actions 为准。

| 运行 | main 后置 | 独立手动完整 |
| --- | --- | --- |
| Run / Attempt | `46693647068` / `1` | `46698109777` / `1` |
| Event | push | workflow_dispatch |
| Head / candidate | 两者均为 `54be498e47ea27b0b034efc120da21c99f9138ae` | 两者均为 `54be498e47ea27b0b034efc120da21c99f9138ae` |
| 分类 | 实际 L3 | 实际强制 L3，无低风险输入 |
| full 作业 | 两项真实执行；规模恢复成功，安装迁移仍运行 | 两项已真实启动，最终结果待验 |
| 最终检查契约 | v1-baseline-result；最终结果尚未产生 | v1-manual-result；最终结果尚未产生 |

[main 后置运行](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46693647068) · [手动完整运行](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46698109777)。开始前查询既有 workflow_dispatch 运行为空，随后仅通过现有 `gh workflow run v1-baseline.yml --ref main` 触发一次，未修改认证、权限或管理设置。

已下载两份分类制品，event、run ID/attempt、candidate 和 context 均独立核对。后置 binding 为 `0e913ef04ef705d08544acb97deb95eddb443df4051fef2678385c0336498169`，手动 binding 为 `239beee01f28f46559fd8cc54e00b0b2d0cc2005bf8c28ede08621f8c4000333`。后置项目名从 `466936470681/2-1` 派生，手动从 `466981097771/2-1` 派生（均带 `haxpower-v1-ci-` 前缀）；并发组含不同 event 和 run ID，制品名也不同。即使 main SHA 相同，不能复用另一运行的凭据。最终状态待观察，未自动回退 main。

### 分支保护配置与行为证据分层

负责人已确认手动配置完成。2026-12-02 的现有认证 CLI 只读 API 查询进一步独立核实如下配置；没有修改任何设置，也没有发起测试性写入或合并。

| 项目 | 只读配置证据 |
| --- | --- |
| main protected | true |
| 必需状态检查 | 仅 v1-required-gate |
| 来源及适用范围 | app_id 15368（GitHub Actions），enforcement_level everyone；实际 PR 检查也来自该 App |
| 严格更新 | required_status_checks.strict = true |
| PR 规则 | required_pull_request_reviews 对象存在；required_approving_review_count = 0 |
| 额外评审限制 | require_code_owner_reviews = false，require_last_push_approval = false |
| 管理员适用 | enforce_admins.enabled = true |
| 强推 / 删除 main | allow_force_pushes.enabled = false；allow_deletions.enabled = false |
| 自动合并 | 仓库 allow_auto_merge = false |

真实反向运行证明门禁失败关闭，不能证明已实际阻止合并。PR 的 draft / blocked 状态混合了草稿与其他限制，未作为保护成功拦截的独立证据。严格更新的过期分支行为、非 Draft 失败 PR 的实际合并阻断、管理员与其他边界绕过行为均未执行，继续待验；不为验证这些边界向 main 直推、强推、删除或尝试绕过。CLI 已读到本次要求的详细配置，没有因连接器管理员 API 限制而将负责人确认冒称独立行为测试。

### CI-01 至 CI-16 验收快照

| 编号 | 当前状态与证据 |
| --- | --- |
| CI-01 | 已通过：真实反向与正向 classify success/L1；正向运行 46699224000 整体成功 |
| CI-02 | ENG-01 原自动化及实际 L3 混合变更证据保留；本次不改变分类规则 |
| CI-03 | 原删除、重命名、复制、模式、链接、未知路径自动化证据保留；未另造真实破坏性 PR |
| CI-04 | 原自动化保留；本次反向 Head/Base/候选及真实完整 PR 文档路径已核对 |
| CI-05 | 已通过本次路径验收：真实缺失链接使 lightweight failure；移除后真实正向通过；原锚点/行号自动化保留 |
| CI-06 | L2 仍未启用，原保守路径和拒绝测试保留 |
| CI-07 | PR #41 最终完整两作业已成功；main 后置与本次手动完整最终状态待补 |
| CI-08 | ENG-01 分类异常导致真实门禁失败的证据保留 |
| CI-09 | 本次真实 lightweight failure → gate failure；原取消/跳过/超时等测试证据保留 |
| CI-10 | 已通过：反向 full skipped 且 gate failure；正向 lightweight/gate success + full skipped，未创建两项重型作业 |
| CI-11 | ENG-01 既有真实过时 PR 自动取消及失败门禁证据保留，本次不额外取消完整运行 |
| CI-12 | 真实 workflow_dispatch 已强制 L3、双完整作业启动；v1-manual-result 最终结果待验 |
| CI-13 | 实际 push/manual/PR 事件、检查名称契约、run/binding 与资源/制品身份分开；长运行最终检查待产生 |
| CI-14 | 原隔离/清理/脱敏与取消恢复证据保留；本次 main 规模恢复及清理成功，其他完整作业待验 |
| CI-15 | 负责人配置确认及 CLI 只读详细配置已核实；实际合并阻断、严格更新和其他边界行为仍待验，不能提前整体关闭 |
| CI-16 | 本交接已归档真实 L1 正反、性能、合并及保护配置证据；最终 Head 自身结果追加 PR #42；长运行与边界待验事项明确登记；本次未发现需修改 CI 实现的缺陷 |

### 待完成与下一阶段

待完成：最终归档 Head 自身的 L1 验证（追加 PR 描述）、两种完整长运行的最终结果及身份/清理凭据、main 纯文档后置验证与连续合并的证据、严格更新及实际合并限制等边界验收。未经授权不测试危险管理动作。治理文档 `AGENTS.md`、`docs/CI-STRATEGY.md`、ADR、决策文件等仍含开发期历史状态，本次按严格 L1 范围不改，登记在后续正常 L3 PR（可结合 V1-17D）同步；不能把文档待同步解释为 ENG-01 未合并。

V1-17D 的架构规划仍已批准、实施仍须独立授权。本次未开始 DEMO、未改变 B01–B12、正式 App 0.22.0、HTTP 库存数量写入、RELEASED 或 A01–A19/G01–G12 生产验收状态。本专项保持 Draft，等待 ChatGPT 架构复核和负责人手动合并。

## ENG-01 最终运行证据

2026-12-02（Asia/Shanghai）重新核对 GitHub Actions。五条指定运行均完成并成功。完整运行的两项重型作业均在执行、资源清理及脱敏上传后签发收据。L1 两项运行均跳过重型作业，并在轻量检查后通过对应门禁。

| 运行 | 事件 / attempt | 门禁实际候选 | 最终检查 |
| --- | --- | --- | --- |
| [46677076736](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46677076736) | pull_request / 2 | `64b4201b9698007b69eb9411a1b9fe41cfc888b8` | `v1-required-gate` 成功 |
| [46700056328](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46700056328) | pull_request / 1 | `f832821ca114c558843f64020ae6adf9afe0df5e` | `v1-required-gate` 成功 |
| [46705496917](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46705496917) | push / 1 | `01dc0bd951d995b1ea87a58143be054c4928c2f5` | `v1-baseline-result` 成功 |
| [46698109777](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46698109777) | workflow_dispatch / 1 | `54be498e47ea27b0b034efc120da21c99f9138ae` | `v1-manual-result` 成功 |
| [46693647068](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46693647068) | push / 1 | `54be498e47ea27b0b034efc120da21c99f9138ae` | `v1-baseline-result` 成功 |

`46693647068` 的 `full / isolated-install-and-migrate` 为 37 分 32 秒，`full / opening-scale-and-restore` 为 18 分 27 秒。下载的后置门禁制品确认两项凭据的候选均为 `54be498e47ea27b0b034efc120da21c99f9138ae`，运行绑定均为 `0e913ef04ef705d08544acb97deb95eddb443df4051fef2678385c0336498169`。严格更新以及失败非 Draft PR 的实际合并阻断仍待行为验证。 [CI 策略](CI-STRATEGY.md)


### ENG-01A 最终 L1 与交付状态

ENG-01 和 ENG-01A 工程交付已完成，PR #41、#42 由负责人手动合并。PR #42 的最终真实 L1 运行 `46700056328` 依白名单通过 classify、lightweight 和 `v1-required-gate`，完整作业按策略跳过。工作流创建至更新为 69 秒，首次作业启动至门禁结束为 65 秒。按创建至更新的同一口径，比 PR #39 的 43 分 06 秒减少约 97.33%。此前 63 秒工作流及 60 秒作业跨度对应较早的正向候选。手动完整与 main 后置证据见上表。 [PR #42](https://github.com/LeonEleven/HaxpowerPlatform/pull/42) · [最终 L1](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46700056328) · [PR #39 基线](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46638197596)

L1 仅适用明确登记的文档，L2 暂不启用，未知和核心代码走 L3。当前完整套件并行验证 `isolated-install-and-migrate`、`opening-scale-and-restore` 和 `persistent-demo-lifecycle`。main 分支保护已启用，唯一必需检查为 `v1-required-gate`，由负责人手动合并。分支过期时的严格更新、非 Draft 失败 PR 的实际合并阻断及管理员等边界行为仍待验。 [CI 策略](CI-STRATEGY.md) · [保护配置与行为证据](#分支保护配置与行为证据分层)

## V1-17D 最终交付归档

### 架构审查及 GitHub 云端验收

据第五个架构会话最终结论，R01–R03 补充修复全部通过架构复审。PR #43 于 2026-12-02 15:57:08（UTC+8）由项目负责人手动合并。GitHub 核实最终 Head 为 `25e921b861559f6ec6bcc5b572ce87083a50fa14`，合并提交为 `c0e9fe5d67542d2d00d16fc99001f0418e800b1e`。最终 PR CI 使用实际候选 `5ad141a0d82f6743f478e96601a9dc4dabd21e26`。 [PR #43](https://github.com/LeonEleven/HaxpowerPlatform/pull/43) · [V1-17D 工程验收](V1-17D-PERSISTENT-DEMO.md#工程验收)

| 运行 | 事件及 attempt | 结果 |
| --- | --- | --- |
| [46824305619](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46824305619) | pull_request / 1 | classify、lightweight、三个完整作业及 `v1-required-gate` 全部成功 |
| [46836932011](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46836932011) | main push / 1 | 三个完整作业及 `v1-baseline-result` 全部成功 |

D01–D19 按验收表逐项记录，以一次性本机环境、云端运行和相应检查的实际结果为依据。D01–D06 覆盖固定环境身份、独立资源、凭据、回环监听、权限拒绝及角色与仓库范围。D07–D10 覆盖主数据迁移、冻结与独立签核、严格 T0 入账及独立逐桶对账。D11–D17 涵盖基线、停启、后端操作、快照恢复、重置、失败阻断及 HTTP 写入拒绝。D18 的两项既有完整工程作业已在最终候选成功，D19 在本机核对了锁定版本和已应用补丁，在云端验证源版本失配拒绝，并通过本地测试验证备份字节或来源版本不匹配时拒绝。D20 归档文档和实际运行证据，包括执行环境、证据链接、限制与未执行事项。 [D01–D20 证据表](V1-17D-PERSISTENT-DEMO.md#工程验收)

一次性隔离环境已验证生命周期、备份及破坏性恢复，包括基线重置、指定快照恢复、重建和登记转换回退。D14 的云端独立恢复曾因空站私有目录缺失受阻，修复后由最终候选的生命周期作业复验通过。长期 DEMO 的 Excel 实际文件下载、创建新 SNAPSHOT 及破坏性恢复均未执行。

### 长期 DEMO 本机运行记录

本机已创建长期 DEMO，固定项目 `haxpower-v1-demo`、站点 `haxpower-v1-demo.localhost`、数据库 `hpv1_demo`。Web 为 `127.0.0.1:8102`，Socket.IO 为 `127.0.0.1:9102`。以下为本机实际运行及合成期初对账证据。 [日常使用手册](../dev/v1/README.md#本地-demo-日常使用手册)

| 项目 | 实际结果 |
| --- | --- |
| 版本及进程 | App 0.23.0，Frappe / ERPNext 16.55.0，8 个运行服务 |
| 合成账号及主数据 | 17 个演示账号，261 个产品规格，550 个品牌 SKU，3 个业务仓库，7 个叶级库位 |
| 期初获批 T0 及状态 | 2026-12-02 16:25:22（UTC+8），报告 `VERIFIED`，期初 `RECONCILED`，DEMO `READY` |
| 原生期初执行 | 11 个分组，初始有效原生流水 959 条，当前原生余额桶 958 个 |
| 对账 | 1,000 个期初桶全部匹配，其中 44 个明确实盘零库存桶。差异、范围外库存桶及未解决执行尝试均为 0 |
| 正常停启 | 从 `READY` 到停机 `READY_UNVERIFIED`，再回到 `READY`。停启前后 facts JSON 逐字节一致 |

本地脱敏摘要记录独立对账报告 SHA-256 为 `c99c243bd80e547c1f37c2ca8ab2d0a947d9c201cfa7afb0bf57615170eca7a4`，facts JSON SHA-256 为 `fbcae82a62647ee497f2ce01d24be4c5d5891ef9481d24a463f8085df6e0c3a3`。BASELINE ID 为 `c8b8865ef88a4e8c8b247c8df4c27bff`，归档大小 8,683,520 字节，SHA-256 为 `d225fc4d6acbf0afeefaadb670a8cab19e46a5dc31b9445adf0bd68d883980e3`，与本机清单一致。

### 项目负责人浏览器确认

负责人亲自在原生 Frappe 页面登录，页面跳转后显示 `Haxpower access is denied.`。同一浏览器会话中的 `/api/method/frappe.auth.get_logged_user`、`/api/method/haxpower_v1.access.api.list_warehouses` 和 `/api/method/haxpower_v1.inventory.read.api.stock?limit=1` 均返回预期结果。实际验收确认登录会话、仓库授权及库存读取有效。原生后台具体被拒绝的请求仍待定位，疑似触发现有 HTTP 白名单。V1-18 负责专属登录后的跳转、员工首页及查询界面。 [登录与查询操作](../dev/v1/README.md#登录后确认查询可用)

生产 `RELEASED` 尚未授权，正式员工库存数量 HTTP 写入保持关闭，A01–A19 及 G01–G12 继续追踪。第六个架构会话先设计长期 DEMO 与开发工作区隔离，V1-18 待独立实施授权。 [第六个架构会话待办](PROJECT-HANDOFF.md#第六个架构会话待办)

## ENG-02A 工作区与长期 Local UAT 隔离

2026-12-03（Asia/Shanghai），负责人批准 E02-01 至 E02-10 和 ENG-02A 实施。开发基线为合并 PR #44 的 `5142985467588afc344285643690e938c50c4659`。原 checkout 在既有 PR #43 合并提交 `c0e9fe5d67542d2d00d16fc99001f0418e800b1e` 固定为 detached HEAD。已取得真实宿主及站点兼容性、服务、资源归属、备份及 facts 对照。工作区管理器登记原部署和 ENG-02A worktree，普通任务通过独立 worktree 开展，临时 Docker 环境按需创建。 [批准决定](ARCHITECTURE-DECISION-RECORD.md#eng-02-本地-uat-与任务工作区) · [验收与日常操作](ENG-02-WORKSPACE-ISOLATION.md)

下一步为 ENG-02A L3 Draft PR 架构审查及负责人的手动合并。ENG-02B 需独立设计和授权，长期 Local UAT 继续运行其已核实部署。V1-18 仍待独立授权。 [Draft PR #45](https://github.com/LeonEleven/HaxpowerPlatform/pull/45)

## ENG-02A 最终工程验收与收尾

2026-12-07（Asia/Shanghai）复核。ENG-02A 已完成工程实施与最终架构审查，E02-01 至 E02-10 继续有效，W01–W14 均完成验收。负责人亲自在原 Local UAT 浏览器使用 `demo-all@example.invalid`，确认登录身份、仓库及库存查询正常，补齐 W12 人工证据。Codex 的 HTTP 复验见原工程记录。Frappe Desk 的权限提示仍为已知历史现象。 [批准决定](ARCHITECTURE-DECISION-RECORD.md#eng-02-本地-uat-与任务工作区) · [原本机验收](ENG-02-WORKSPACE-ISOLATION.md#eng-02a-本机验收)

| 证据 | 复核结果 |
| --- | --- |
| PR #45 与最终 Head | `bfc9ebffe8dc895fae728280a1cde3fa1eac8627`。负责人于 2026-12-03 10:29:39（UTC+8）手动 Squash Merge。 [PR #45](https://github.com/LeonEleven/HaxpowerPlatform/pull/45) |
| PR 候选与 Git Tree | 实际验收候选 `4680bb383f200c8d869506fe53ab78139b438e38`；合并前最后报告候选 `5a492bccc6c72d71316a0cee1309d8283df6548f`。复核两者父提交完全一致，Tree 均为 `f69804d71609001ebd578b97cc59bb34eb087f19`。 |
| PR CI | `47008256975` attempt 1，L3。六个作业均通过，最终 `v1-required-gate` 成功。分类制品、门禁和三个完整工程凭据均绑定实际验收候选。 [CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/47008256975) |
| 合并后 main | `ba0318f69fa12cac15ec27c74c8c12021d840399` 的 Tree 与已验收 Tree 一致。 |
| main 后置 CI | `47020140280` attempt 1，`push`、L3，2026-12-03 10:29:43 至 11:44:16（UTC+8）。六个作业均成功，最终 `v1-baseline-result` 成功。候选均绑定该 main 提交及摘要 `a5a7fdb160574dee41955befd753313dd29657dff1269d796c817b6c1222aaa7`。 [CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/47020140280) |

**正式管理器。** 由经后置 CI 验证的 main 提取 `dev/v1/workspace.py`，正式入口为 `~/.local/state/haxpower-platform/workspace-ba0318f69fa12cac15ec27c74c8c12021d840399.py`。Git blob `c984d8e46ad6f5f284d1e1c7518ebec934694ab9` 与 PR Head 源码、原验收脚本及实际安装文件均一致。两个脚本归当前用户所有，权限均为 `0700`，原验收入口保留。隔离模式验证 `--version`（`workspace 1`）、`status`、`list` 及两个任务的 `check`。私有状态目录 `0700`，登记与锁 `0600`。原部署路径、SHA、source、owner 和 common Git directory 核对一致，原登记沿用，新收尾任务登记由正式管理器建立。

**Local UAT 宿主复核。** 原目录 `/home/h-goal/projects/HaxpowerPlatform` 仍是唯一长期 Local UAT，detached HEAD 为 `c0e9fe5d67542d2d00d16fc99001f0418e800b1e`。核实宿主指纹 `04940cde7810606800b462d1504c87e54a80df48b3359eba61bd6d6eddf3c7ec`、journal 的 `READY` 阶段和无待处理转换、generation `1ac3453daa0d43a1ad83d61eac78b159`。BASELINE `c8b8865ef88a4e8c8b247c8df4c27bff` 为 8,683,520 字节，SHA-256 为 `d225fc4d6acbf0afeefaadb670a8cab19e46a5dc31b9445adf0bd68d883980e3`，manifest 和归档成员验证通过。App 0.23.0、Frappe/ERPNext 16.55.0、站点指纹 `5c7e1067e231a68ad230c291c640755fc2003652928b9af3e2f194f0b799404e` 及 Docker 资源归属为原实机验收记录。此次 Docker 默认 context 指向 Windows named pipe，WSL 的 `/var/run/docker.sock` 缺失，原有只读 `demo status` 无法完成。运行态、站点指纹、实时 facts 和资源归属留待受支持的 Docker context 可用后复核。本次未改变原源码、业务数据、凭据或备份，未新增常驻 DEV Preview。

**退休准备。** 正式管理器的宿主文件检查通过。原 worktree 无 tracked 改动、未跟踪或忽略的待保留文件及未完成的 Git 操作，精确 Head 已有 GitHub Squash Merge 证据。Docker 归属及跨路径挂载检查在默认 context 校验处阻断。历史证据保留在原验收文档和 CI 制品，本次宿主与退休检查摘要、官方分类及门禁制品另存当前用户私有证据目录。原 `eng-02a` 和收尾 `eng-02a-final` 均尚未退休。待收尾 Draft PR 由负责人合并并核实 main 后置 CI，关闭原工作区会话，再从独立 WSL 终端使用正式管理器退休，并保留本地及远端分支。收尾 worktree 同样在其 PR 合并、CI 验证及证据保存后退休。 [收尾文档 PR](https://github.com/LeonEleven/HaxpowerPlatform/pulls?q=is%3Apr+head%3Acodex%2Feng-02a-final)

ENG-02B 和 V1-18 未实施，长期 Local UAT 保持原部署。ENG-02B 需独立详细设计及授权，补齐 U01–U15 完整原验收矩阵。B01–B12 及生产放行状态不变。

### ENG-02A 负责人最终本机操作（2026-12-07）

负责人恢复 Docker Desktop 和 WSL 连接，默认 Docker endpoint 为 `unix:///var/run/docker.sock`。使用原部署源码的 `demo status` 和 `demo start` 将原 Local UAT 从 READY_UNVERIFIED 恢复到 READY。八个服务正常，Web、Socket.IO、错误 Host 拒绝检查通过，`demo facts` 可用。以原 `demo-all@example.invalid` 登录，核实身份、仓库及库存查询。负责人通过已安装的工作区管理器退休 `eng-02a`（PR #45）和 `eng-02a-final`（PR #46）。退休后登记任务为空，Git 仅列出原长期 Local UAT。随后创建 ENG-02B 独立 worktree 及登记。 [收尾 PR #46](https://github.com/LeonEleven/HaxpowerPlatform/pull/46) · [main 后置 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/47732793869)
