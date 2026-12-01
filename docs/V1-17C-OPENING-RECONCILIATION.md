# V1-17C 公司级独立期初对账

开发基线为 PR #37 合并提交 `525e3e951533aaf234c69d2d15464533bb645d36`（App 0.21.0），V1-17B 最终架构复审提交为 `178caaa35a135f227def3b728d26807583febfc0`。V1-17C 第二轮架构复审通过，最终复审提交为 `8771bc095af902d31517ec1eaba0b6e283038466`，完整 CI `46567542243` 的两项作业均通过。项目负责人于 2026-12-01 14:43:37（06:43:37 UTC）手动合并 PR #38，状态为 Closed / Merged。合并提交为 `82b0d5f0e9b20dfad62f75393d45724ce83e4bb2`，App 0.22.0。 [PR #37](https://github.com/LeonEleven/HaxpowerPlatform/pull/37) · [PR #38](https://github.com/LeonEleven/HaxpowerPlatform/pull/38) · [最终 CI 46567542243](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46567542243)

## 对账证据

可信后端入口为 `opening_inventory.reconciliation.reconcile(company, identity, checksum, request_id)`。提交绑定原计划版本、完整摘要、冻结清单、T0 批准事件、配置和准备人证据。服务重读原冻结版本、私有文件、审核与准备链，重建分组和有效实物处分。依赖核查仅接受本计划成功组可重建的 Batch Mapping 和首次 Item 批次启用。空库位与当前全部有效物理叶库位单独核对。

应有量逐条汇总原签核盘点行。实际量由锁内的 ERPNext SLE 和 Batch Bundle 分配得出，并经库存版本、Bin、领域单据和业务原生关联核实。比较键为 Company、SKU、叶库位及映射后的批次身份。实批次使用映射 ID，明确 NO_BATCH 使用独立身份。报告覆盖应有和实际桶的并集，按 Decimal 精确比较，合法桶合计可超过 100,000。明确实盘零允许无原生记录。实际事实无法可靠读取时报告未知数量。原基线与本次期初之外的历史即使净量为零，也会阻断。

在途按原计划的专项移库行交接证据与当前领域及原生所有权逐行匹配，实物对账排除系统在途叶仓。报告保留原发出、已收、已退及剩余数量，源和目标库位及原操作引用。原始在途经核实继续留在原移库路径。

V1 合法原始收货为专项交接中的原在途提供库存。每条 Material Receipt 明细须恰有一条入库 SLE，明细与 SLE 须引用同一个 Bundle。Bundle 须反向关联原凭证类型、编号和明细，唯一批次分配的批次、数量和入库方向须与 SLE、原生明细和已核实业务行一致。合法多批次使用分别选定批次的明细。对账也查找同一原凭证或明细下未被引用的 Bundle。额外正负流水即使保持桶、Bin、Batch 和业务行净量，也会阻断。原在途 Material Transfer 按源库位出库、系统在途库位入库两腿核查，明细锚定出库 Bundle。Material Issue 使用单出库腿，不属于允许的原始期初基线业务。 [原生收货校验](../apps/haxpower_v1/haxpower_v1/adapters/erpnext/stock_entry.py)

对账重验成功组的原始行、执行顺序、第一组身份、历史签核及例外、原生单据、请求、实际执行人、执行时间、签核时间和回执摘要。公司级审计从执行及恢复记录的完整集合查找孤立或错误关联记录，核查成功组、请求绑定、持久尝试及结果的对应关系。恢复明细保留确认事件 ID、实际确认人、时间和结果，也保留旧式 COMMIT 不明事件及其已核实的解决记录。旧式未解决事件持续阻断当前对账。相关执行人按现有恢复契约处理仍未确定的尝试。

原始合法流水须严格早于原 T0，本次原生期初各腿和 Bundle 均须处于原 T0。服务核实原生 Material Receipt、Opening 标记、PC/SET、换算率 1、零估值及财务和重估事实。其他公司的独立凭证保留各自归属。 [V1-17B 执行契约](V1-17B-OPENING-EXECUTION.md) · [B12 正式规则](DECISIONS.md#b12-财务与原生库存配置)

## 权限、事务和状态

调用人须为当前真实启用的账户，具备独立 `Opening Reconcile` 能力及明确 Company ALL。安装默认无人员分配。报告只提供稳定业务引用、数量和技术核查结果，原工作簿与产品技术字段继续由既有权限控制。两个服务均为内部 Python 入口。正式生产默认没有这些入口的执行能力。合成恢复站额外核对精确站点和独立数据库身份，仅用于对账验证。

使用独立 READ COMMITTED 事务。按站点库存守卫、Company、当前权限、控制、计划和证据的顺序核查。报告封存和控制状态更新同一事务提交。公司和执行人范围内同请求键、同计划摘要复用历史持久报告。异载荷拒绝。提交回包丢失时在新连接取得同一守卫并核实报告。前次报告及其摘要保留。可通过 `read_report(company, identity, category=..., offset=..., limit=...)` 按确定顺序读取明细，支持 BUCKETS、GROUPS、ATTEMPTS、RECOVERIES、COVERAGE、HANDOFFS、DISPOSITIONS。RECOVERIES 按事件时间及 ID 分页。历史封存报告缺少该分类时返回空页。

执行已完成时，报告按当前查验结果推进至 `RECONCILED` 或 `RECONCILIATION_BLOCKED`。未完成执行的诊断保留原签核及续跑状态。初始化身份和原签核历史保留，允许对同一个计划重新核查。历史报告成功仍需当前重验，`read_report` 明确返回 `RECHECK_REQUIRED`。V1-17C 仅提供工程对账，生产验收字段为 `PENDING`。独立发布治理负责 `RELEASED` 和员工数量写入授权。 [权限](PERMISSIONS.md) · [生产验收](V1-ACCEPTANCE-CHECKLIST.md)

## 工程验证和恢复

完整 V1 engineering 流程使用锁定的 Frappe/ERPNext v16.55.0 和 MariaDB 11.8.9。运行探针包括真实混合批次、110,001 同桶数量、明确零、仅有合法在途，以及物理 3 PC 和在途 5 PC 分别核对。规模探针使用正式生成器，验证 1,000 桶及原计划分组、安全续跑和对账。探针记录分组、事实读取、逐桶比较、持锁、报告提交耗时和报告摘要及大小。

升级流程覆盖 0.21.0 已完成和部分执行的计划。0.22.0 升级及重复迁移后重验封存证据和库存，已完成计划独立对账，部分执行计划保留原首组回执并安全续跑余组。恢复流程在无库存写入的合成站保存数据库、站点配置和公私文件，将同一恢复点恢复至独立数据库，复验历史报告并新建当前对账。工程验证证据记录在已合并的 PR #38 及对应 V1 engineering 日志。 [隔离演练入口](../dev/v1/container/rehearsal.py) · [对账探针](../dev/v1/container/opening_reconciliation_probe.py) · [版本锁](../dev/v1/versions.lock.json)

补充探针在隔离 MariaDB 嵌入真实原始收货之后运行。探针提交同一明细下补偿的 +1 与 −1 原生事实，逐项确认库存桶、Bin、Batch、业务行净量和在途所有权相同。完整报告会发现库存版本的历史摘要漂移，探针另行调用公司基线读取器核实结构层也会独立阻断。另验证同一 Bundle 多出子项、重复 Bundle 引用、Detail/Bundle 与 SLE/Bundle 不一致、方向错误及未引用 Bundle。清理故障后重新对账。恢复探针从旧式 UNKNOWN 事件出发，核对恢复前后分页、确认人、签核和执行时间，以及先前报告的不可变性。 [原始收货与恢复探针](../dev/v1/container/opening_reconciliation_probe.py) · [原在途探针](../dev/v1/container/opening_native_t0_probe.py)

2026-12-01 本机合成 MariaDB 11.8.9 的在途专项报告为 `26e6386c0473aca764121e66b03e695cd7aecf22564a00ac6435b43ccd2f672e`，SHA-256 为 `78811a2b31a32ad6ca29c68a4484b3cf92f432f4b2228ab4c9557eeecaac794d`。报告确认新实物 3 PC、原始合法在途 5 PC 及 `RECONCILED`。数量事务提交成功后注入 COMMIT 回包丢失，恢复和补充日志连接同时不可用。重新连接后核实唯一 COMMITTED 和七次独立 ROLLED_BACK，保留原回执。报告压缩记录 5,344 字节，持守卫至封存前约 0.785 秒。 [PR #38](https://github.com/LeonEleven/HaxpowerPlatform/pull/38)

### 最终工程 CI

- `isolated-install-and-migrate` 通过。29 桶混合用例包含 110,001 同桶合计，19 项持久数据库或文件故障注入均阻断。原始合法在途 5 PC 和新实物 3 PC 分别通过核查。覆盖 0.21.0 已完成及部分执行计划升级、数量及报告 COMMIT 回包丢失与恢复。正式员工数量 HTTP 写入保持关闭。 [安装迁移作业](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46567542243/job/142370187119)
- 第二轮新增的隔离 MariaDB 故障验证通过。+1 与 −1 补偿历史维持库存桶、Bin、Batch、业务行净量及在途事实，完整报告以 `INVENTORY_QUANTITY_HISTORY_CHANGED` 阻断，独立原始基线读取以 `OPENING_BASELINE_RECEIPT_NATIVE_LINK` 拒绝。原生历史结构须单独验证。恢复审计实测分页读取 14 条 `RECOVERIES` 记录，确认事件 ID、确认人、时间及结果均保留，并核实历史报告和摘要不可变。 [安装迁移作业](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46567542243/job/142370187119)
- `opening-scale-and-restore` 通过。261 个规格、550 个品牌 SKU、3 个仓库、7 个叶库位，1,000 桶全部匹配，含 44 个明确实盘零和 956 个正数桶。11 个执行组成功，共 12 个持久执行尝试、5 个恢复确认事件。云端合成工程环境的对账事务约 28.20 秒，报告约 233,436 字节。正式生产容量和锁窗口仍待验收。 [规模与恢复作业](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46567542243/job/142370186722)
- 独立恢复站重新核对全部 1,000 桶，原生库存事实摘要在恢复前后均为 `70dc020852a295d655442ddc1461d1941d6ef9486216fc1888dc47cce06665c5`。原报告 SHA-256 为 `2dd8a959724d7c3c6d2796eb825e3072cad4676f4419972035ac5acbd2eccfb3`，复验报告 SHA-256 为 `e5f4bc536e7b35912f4de87762e83b436d54c8533f513962a29166baa12d9b8a`。 [规模与恢复作业](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46567542243/job/142370186722)

## V1-17D 继承

后续演示站沿用合成生成器、主数据迁移、实盘冻结、专项签核、有界分组执行、独立逐桶对账和 `RECONCILED`，再创建受控恢复点。V1-17D 的持久演示环境、演示授权和安全重置由独立任务批准及实现。生产容量、锁窗口、RPO/RTO、实际 T0、岗位和放行继续由对应发布阶段验收。
