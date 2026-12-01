# V1-17B 受控原生期初执行

2026-11-30（Asia/Shanghai）核对。实施基线为合并后的 `origin/main`，提交 `c5266597807eca269d3f732c3a03366ddaad076b`。PR #36 的最终评审提交为 `750e2b6d39a7ca28f090d46d514882b2b4a7dd49`，V1 engineering 运行 `46335158275` 通过。原始探针在 App 0.20.0 复现同秒阻断。经 2026-11-30 架构裁决，在 PR #37 实施 V1-17B。 [PR #36](https://github.com/LeonEleven/HaxpowerPlatform/pull/36) · [基线 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46335158275) · [版本锁](../dev/v1/versions.lock.json)

## 锁定版原生行为

在独立合成 MariaDB 站使用 Frappe 和 ERPNext v16.55.0，以及 App 已有原生 ORM 守卫和 READ COMMITTED 事务，调用 Stock Entry 的 Document `insert` 和 `submit`。Material Receipt 设置 `is_opening = Yes`、`set_posting_time = 1`、`conversion_factor = 1`、手工基本费率 0 和明确 Batch。

| 场景 | 实测 |
| --- | --- |
| 同一 Item 和 Batch，两个不同叶库位，两张原生单据采用同一 T0 | 两张单据的原生过账时点一致。第一张单据同桶两行分别为 60,000 和 50,001，第二张为 3。有效 SLE、Bundle、精确桶差额、Bin 和 Batch 汇总经现有适配器核验。SLE 估值率和库存价值为零，未生成 GL Entry、Payment Ledger Entry 或重估记录。测试结束后从独立连接核对回滚。 |
| 同一 Item 和叶库位，第二张原生单据沿用同一 T0 | 原生提交进入 `repost_future_sle_and_gle → create_item_wise_repost_entries → guard_repost`，由既有守卫拒绝。 |
| 已签核的合法在途基线与新实盘共享同一 Item、叶库位和 T0 | 普通入库在 T0 前一秒提供 5 件，系统移库在 T0 从源叶库位发出 5 件并保留全部在途。源叶库位原生账面为零，实盘另发现 3 件。两份冻结覆盖 7 个库位。正式流程批准 T0 并独立签核 1 个正数桶、1 个执行组。仅具 Opening Execute 与 Company ALL 的执行人通过同一写入事务中的 V1-17A 重验。原生提交仍进入重估路径并被拒绝。分组调整无法消除这处与已经提交的在途基线的冲突。 |

Stock Entry 在更新 SLE 后调用 `repost_future_sle_and_gle`。该方法对受影响的 Item 和原生叶仓执行锁定读，用 `posting_datetime >= T0` 且排除当前单据的条件搜索其他 SLE。此前创建的同秒 SLE 也满足条件。更改 `item_based_reposting` 只会选择重估记录的粒度。锁定版本的逐行库存账处理另有基于 `posting_datetime` 和 `creation` 的顺序判定。 [Stock Entry 提交](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/doctype/stock_entry/stock_entry.py#L695) · [原生重估入口](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/controllers/stock_controller.py#L2173) · [同秒 SLE 查询](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/controllers/stock_controller.py#L2711) · [原生逐行顺序](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/stock_ledger.py#L2720) · [应用重估守卫](../apps/haxpower_v1/haxpower_v1/access/native.py)

## 复现

在已安装 App 0.20.0 的一次性 V1 CI Bench 容器内执行以下命令。探针使用独立合成公司，提交准备、移库及签核夹具，期初测试写入按组回滚。探针会确认 Compose 项目、站点、数据库身份及锁定的 MariaDB 版本。 [探针源码](../dev/v1/container/opening_native_t0_probe.py)

```sh
cd /bench/work/frappe-bench/sites
/bench/work/frappe-bench/env/bin/python /opt/hp-v1/opening_native_t0_probe.py
```

2026-11-30 的隔离运行顺利完成。已签核场景的 T0 为 `2026-11-30T11:11:11+08:00`。从新连接比较期初尝试前后的原生单据、SLE、Bundle、Bin、Batch、财务、重估和领域库存事实，快照一致。19 项主机测试在标准及优化 Python 模式下通过。

## 原始候选路径

- Material Receipt 的期初标记和显式零估值已在无同秒重叠历史的样本中验证。按 Item 和原生叶仓分组可以避免不同期初单据之间的同秒重叠，仍需处理第一组遇到同秒在途基线历史的情况。
- Stock Reconciliation 的 `Opening Stock` 校验会查找 `posting_datetime <= T0` 的同 Item 和叶仓历史。用相同数据调用原生校验，实测返回该 Item 和仓库已有库存交易的错误。普通 `Stock Reconciliation` 记录的是目标库存快照，提交也调用相同的重估入口。若考虑该候选，须独立论证数量语义、原生引用、零估值和事务安全。 [原生 Opening Stock 校验](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/doctype/stock_reconciliation/stock_reconciliation.py#L1156) · [Stock Reconciliation 提交](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/doctype/stock_reconciliation/stock_reconciliation.py#L145)


## 已批准架构前提

T0 使用 UTC+8 整秒，原生 SLE `posting_datetime` 按数据库微秒精度读取。原始合法基线中存在流水时，T0 必须严格晚于该基线最后时点。具备 Opening T0 Approve 和 Company ALL 的人员可用 `diagnose_t0(company, references, t0=...)` 读取经验证的时间、最早候选及原有历史摘要。诊断为只读。实际签核及写入仍需重验冻结、实物和停动证明。首组后同一 T0 流水须由成功组证据逐笔证明。

新计划采用 `native-item-warehouse-bounded-v2`。同一原生 Item 和叶 Warehouse 的所有正数实盘行，包括不同 Batch、NO_BATCH 及同桶多行，绑定一个不可拆分冲突单元。按原生身份和仓库稳定排序，打包到封存的组和单据，保留原始行以及精确桶合计。每组一张 Stock Entry，当前合成执行上限为 100 条原始正数行。安全执行边界同时适用于旧计划，超界的旧组在首组前失败。历史组、摘要和原签核保持原样。旧计划的 T0 不满足前提时，使用既有撤销、重新批准、重新生成及专项签核流程。 [架构决策](ARCHITECTURE-DECISION-RECORD.md#v1-17b-原生期初记账约束2026-11-30)

## 执行、回执与续签

可信后端调用 `opening_inventory.execution.execute_group(company, plan, digest, group, request_id)`。权限为当前 Opening Execute 及明确 Company ALL。完整原生写入仅限已识别的一次性合成 CI 站和合成公司，额外核对当前数据库、实际登录主体及无 HTTP 请求。专用许可绑定实际事务连接、公司、计划、摘要、组、原生单据分配、签核 T0 和精确提交明细。使用原生 Document insert 和 submit，复用明确批次、原生腿和精确数量核对。

组在同一 READ COMMITTED 事务和共享库存守卫内完成全部重验、原生提交、数量和零估值检查、财务与重估检查、Stock Document、Stock Request、Operation Log、Operation Native Link、库存版本、组回执及公司进度固化。组回执使用公司计划及组稳定身份，保留原始盘点行、原生单据与签核引用。首组固定公司初始化身份。首次创建批次映射及首次启用 Item 批次在同一事务留证，续跑复核归属及实际原生数量，并从前后证据重建原始依赖及 Bin 基线。

在当前权限与签核下，同键同负载返回持久回执，同键不同负载拒绝，其他请求键可读取同一已完成组。COMMIT 响应丢失后关闭原连接，使用新 READ COMMITTED 连接和同一库存守卫核实持久证据。可信恢复调用 `recover_group` 只读取或确认先前请求。未提交组失败进入 PAUSED，前序组继续保留。同一不可变计划可通过新签核及一次性新例外恢复，历史签核及已提交组继续保留。

没有正数分组时以 `ZERO` 执行完成。该组仍需全部有效签核、配置、冻结、原始在途以及当前权限证据，并固化唯一公司初始化身份。待整体对账状态为 `AWAITING_RECONCILIATION`。公司对账及放行执行后续独立验收。 [专项签核](V1-17A-OPENING-SIGNOFF.md)

## 当前验证

合成在途场景以正常专项流程拒绝等于原生发出时间的 T0。具权主体批准严格晚于既有基线的新 T0 并独立签核后，实际执行新增源库位 3 件，原始在途保持 5 件，合计为 8。Facts 和库存版本可读取该入账，原始业务历史未变。组回执通过同键及新键重放。 [原生 T0 探针](../dev/v1/container/opening_native_t0_probe.py) · [规模执行探针](../dev/v1/container/opening_execution_probe.py)

本机独立合成站另完成 29 桶场景，其中 2 桶明确实盘零。真实单据保留 60,000 与 50,001 两行并正确归入同一桶。共享同一 Item 和叶 Warehouse 的两个批次与 NO_BATCH 归入同一单据。提前 COMMIT 与永续库存配置漂移已拒绝，同 T0 的后续组、请求冲突和员工流水过滤通过。该次使用 PC 和 SET，分 3 组提交 28 条原生数量行，新建 27 个批次映射。从准备至执行用时 344.47 秒。 [混合批次及原子性探针](../dev/v1/container/opening_execution_probe.py)

隔离空站安装 0.21.0 通过。另一合成站从 0.20.0 迁移并重复执行，签核、冻结及库存快照一致，其 50 项 Frappe App 集成测试通过。旧签核计划原样审阅，0.21.0 在实际执行事务中拒绝等于原生发出时点的旧 T0。具备 Opening Execute 和 Company ALL 的真实合成员工会话对执行和恢复 RPC 均收到 HTTP 403。

规模探针输出每组的桶数、冲突单元、原生行数、重验及持锁耗时，并核对失败回滚、续签和提交回执。实际耗时及完整 CI 链接保存在 [PR #37 的验收证据](https://github.com/LeonEleven/HaxpowerPlatform/pull/37)。

V1-17C 须独立核对公司全部组回执、精确实物桶、明确零、原始在途及所有实际原生数量。生产配置、实际 T0、员工数量 HTTP、放行及 A01–A19、G01–G12 继续各自验收。 [V1-17 规划](V1-17-REQUIREMENTS.md) · [发布验收](V1-ACCEPTANCE-CHECKLIST.md)

## 第一轮审查后的执行尝试与历史恢复

每次写入申请先在独立 READ COMMITTED 事务获取同一站点库存守卫，按公司、当前权限、控制记录、计划和组锁序核查。封存请求绑定和唯一尝试 ID，记录 T0、载荷摘要、原执行人、计划摘要、组、时间及 PENDING 事实。登记事务提交后才进入数量事务，即使执行进程终止或诊断日志不可用，组的未解决尝试仍在。登记 COMMIT 结果不明返回 `OPENING_ATTEMPT_REGISTRATION_UNKNOWN`，由独立恢复当前读确认是否存在尝试。

数量事务重新获取相同库存守卫，复验当前全部写入条件，只允许精确匹配且仍未解决的原尝试。实际库存、原生关联、分组回执、请求回执和 COMMITTED 尝试结果同一事务提交。恢复获得守卫后，先核实原生及领域事实、原历史签核和持久回执。未提交的尝试追加 ROLLED_BACK 确认。若恢复先于数量事务进入，原尝试已被关闭，后续数量事务拒绝。业务失败日志单独记录。登记及恢复都适用于 ZERO 初始化。

`recover_group` 返回 `group_status`、`request_status`、`attempts`、`receipt`、`confirmation`、`recovery_status`、`execution_block` 及 `can_execute`。原请求下的实际提交、另键的已绑定重放、仅绑定但未提交、未找到请求分别显示为 COMMITTED、REPLAY_BOUND、BOUND、NOT_FOUND。已提交组向具权的其他人员提供同一原回执。恢复确认绑定原尝试和实际核实人，历史回滚不会随另一尝试成功而变为 COMMITTED。旧式不明事件仅能确认组结果，历史遗失的尝试或原请求身份按原证据范围保留。

恢复人须有当前 Opening Execute、Company ALL 和隔离站身份。恢复核对原签核、原例外及消费历史。当前签核角色撤销、签核撤销或例外失效作为独立写入阻断显示。原生、签核或尝试证据损坏返回 `OPENING_RECOVERY_UNVERIFIABLE`。V1-17B 执行完成为 `AWAITING_RECONCILIATION`，V1-17C 接续对账并保留历史恢复。V1-17C 除全部组回执、原始在途与逐桶证据外，还须独立核对所有尝试均已解决。

只读配置诊断会检查标准 Material Receipt 类型及其用途和在途标记。实际正数量执行复验此条件。 [执行服务](../apps/haxpower_v1/haxpower_v1/opening_inventory/execution.py) · [进程及事务中断探针](../dev/v1/container/opening_recovery_probe.py)

## 最终合并证据

2026-12-01（Asia/Shanghai）核对，V1-17B 已完成第二轮 ChatGPT 架构复审并由项目负责人合并 PR #37。最终复审提交为 `178caaa35a135f227def3b728d26807583febfc0`，完整 CI 为 `46417013805`，合并提交为 `525e3e951533aaf234c69d2d15464533bb645d36`，App 为 0.21.0。 [PR #37](https://github.com/LeonEleven/HaxpowerPlatform/pull/37) · [完整 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46417013805)

V1-17C 继承原回执和恢复流程。 [独立对账契约](V1-17C-OPENING-RECONCILIATION.md)
