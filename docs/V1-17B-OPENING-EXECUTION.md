# V1-17B 原生期初验证与架构阻断

2026-11-30（Asia/Shanghai）核对。实施基线为合并后的 `origin/main`，提交 `c5266597807eca269d3f732c3a03366ddaad076b`。PR #36 的最终评审提交为 `750e2b6d39a7ca28f090d46d514882b2b4a7dd49`，V1 engineering 运行 `46335158275` 通过。V1-17B 原生执行路径等待架构评审，App 保持 0.20.0。 [PR #36](https://github.com/LeonEleven/HaxpowerPlatform/pull/36) · [基线 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46335158275) · [版本锁](../dev/v1/versions.lock.json)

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

## 候选路径与待评审事项

- Material Receipt 的期初标记和显式零估值已在无同秒重叠历史的样本中验证。按 Item 和原生叶仓分组可以避免不同期初单据之间的同秒重叠，仍需处理第一组遇到同秒在途基线历史的情况。
- Stock Reconciliation 的 `Opening Stock` 校验会查找 `posting_datetime <= T0` 的同 Item 和叶仓历史。用相同数据调用原生校验，实测返回该 Item 和仓库已有库存交易的错误。普通 `Stock Reconciliation` 记录的是目标库存快照，提交也调用相同的重估入口。若考虑该候选，须独立论证数量语义、原生引用、零估值和事务安全。 [原生 Opening Stock 校验](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/doctype/stock_reconciliation/stock_reconciliation.py#L1156) · [Stock Reconciliation 提交](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/doctype/stock_reconciliation/stock_reconciliation.py#L145)
- 架构评审须决定如何在保留精确签核 T0、既有在途证据和重估守卫的前提下处理同秒原生历史。后续验证须复用此场景。替换 T0、允许后台重估或改变原生单据用途均涉及独立决策。 [B12 与 B10-07](DECISIONS.md#13-b12-与-b10-07-补充规则2026-11-29)

这个探针的结论限于原生技术路径。分组容量、持久回执、批次映射演进、幂等、COMMIT 不明恢复、续签、全零完成、1,000 桶规模执行及 0.21.0 升级仍待交付。V1-17C 须在执行契约交付后独立核对签核计划、全部组回执、精确实物桶与原生事实、明确零及原始在途基线。A01–A19、G01–G12 及正式放行仍按各自条件验收。 [V1-17 需求与规划](V1-17-REQUIREMENTS.md) · [发布验收清单](V1-ACCEPTANCE-CHECKLIST.md)
