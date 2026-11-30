# V1-17C 公司级独立期初对账

实施基线为合并的 App 0.21.0，`origin/main` 为 `525e3e951533aaf234c69d2d15464533bb645d36`。候选 App 版本为 0.22.0。V1-17B 的最终架构复审提交为 `178caaa35a135f227def3b728d26807583febfc0`。V1-17C 待独立 ChatGPT 架构审查。 [PR #37](https://github.com/LeonEleven/HaxpowerPlatform/pull/37) · [V1-17B 最终 CI](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46417013805)

## 对账证据

可信后端入口为 `opening_inventory.reconciliation.reconcile(company, identity, checksum, request_id)`。提交绑定原计划版本、完整摘要、冻结清单、T0 批准事件、配置和准备人证据。服务重读原冻结版本、私有文件、审核与准备链，重建分组和有效实物处分。依赖核查仅接受本计划成功组可重建的 Batch Mapping 和首次 Item 批次启用。空库位与当前全部有效物理叶库位单独核对。

应有量逐条汇总原签核盘点行。实际量由锁内的 ERPNext SLE 和 Batch Bundle 分配得出，并经库存版本、Bin、领域单据和业务原生关联核实。比较键为 Company、SKU、叶库位及映射后的批次身份。实批次使用映射 ID，明确 NO_BATCH 使用独立身份。报告覆盖应有和实际桶的并集，按 Decimal 精确比较，合法桶合计可超过 100,000。明确实盘零允许无原生记录。实际事实无法可靠读取时报告未知数量。原基线与本次期初之外的历史即使净量为零，也会阻断。

在途按原计划的专项移库行交接证据与当前领域及原生所有权逐行匹配，实物对账排除系统在途叶仓。报告保留原发出、已收、已退及剩余数量，源和目标库位及原操作引用。原始在途经核实继续留在原移库路径。

对账重验成功组的原始行、执行顺序、第一组身份、历史签核及例外、原生单据、请求、实际执行人和回执摘要。公司级审计从执行及恢复记录的完整集合查找孤立或错误关联记录，核查成功组、请求绑定、持久尝试及结果的对应关系。保留已证实的历史回滚和当前仍需恢复的尝试。旧式回执使用原有请求及签核证据核实。相关执行人按现有恢复契约处理仍未确定的尝试。

原始合法流水须严格早于原 T0，本次原生期初各腿和 Bundle 均须处于原 T0。服务核实原生 Material Receipt、Opening 标记、PC/SET、换算率 1、零估值及财务和重估事实。其他公司的独立凭证保留各自归属。 [V1-17B 执行契约](V1-17B-OPENING-EXECUTION.md) · [B12 正式规则](DECISIONS.md#b12-财务与原生库存配置)

## 权限、事务和状态

调用人须为当前真实启用的账户，具备独立 `Opening Reconcile` 能力及明确 Company ALL。安装默认无人员分配。报告只提供稳定业务引用、数量和技术核查结果，原工作簿与产品技术字段继续由既有权限控制。两个服务均为内部 Python 入口。正式生产默认没有这些入口的执行能力。合成恢复站额外核对精确站点和独立数据库身份，仅用于对账验证。

使用独立 READ COMMITTED 事务。按站点库存守卫、Company、当前权限、控制、计划和证据的顺序核查。报告封存和控制状态更新同一事务提交。公司和执行人范围内同请求键、同计划摘要复用历史持久报告。异载荷拒绝。提交回包丢失时在新连接取得同一守卫并核实报告。前次报告及其摘要保留。可通过 `read_report(company, identity, category=..., offset=..., limit=...)` 按确定顺序读取明细，支持 BUCKETS、GROUPS、ATTEMPTS、COVERAGE、HANDOFFS、DISPOSITIONS。

执行已完成时，报告按当前查验结果推进至 `RECONCILED` 或 `RECONCILIATION_BLOCKED`。未完成执行的诊断保留原签核及续跑状态。初始化身份和原签核历史保留，允许对同一个计划重新核查。历史报告成功仍需当前重验，`read_report` 明确返回 `RECHECK_REQUIRED`。V1-17C 仅提供工程对账，生产验收字段为 `PENDING`。独立发布治理负责 `RELEASED` 和员工数量写入授权。 [权限](PERMISSIONS.md) · [生产验收](V1-ACCEPTANCE-CHECKLIST.md)

## 工程验证和恢复

完整 V1 engineering 流程使用锁定的 Frappe/ERPNext v16.55.0 和 MariaDB 11.8.9。运行探针包括真实混合批次、110,001 同桶数量、明确零、仅有合法在途，以及物理 3 PC 和在途 5 PC 分别核对。规模探针使用正式生成器，验证 1,000 桶及原计划分组、安全续跑和对账。探针记录分组、事实读取、逐桶比较、持锁、报告提交耗时和报告摘要及大小。

升级流程使用合并的 0.21.0 App 建立已完成执行的公司，在 0.22.0 迁移及重复迁移后重验封存证据和库存并独立对账。恢复流程在无库存写入的合成站保存数据库、站点配置和公私文件，将同一恢复点恢复至独立数据库，复验历史报告并新建当前对账。工程验证证据记录在任务 Draft PR 及对应 V1 engineering 日志。 [隔离演练入口](../dev/v1/container/rehearsal.py) · [对账探针](../dev/v1/container/opening_reconciliation_probe.py) · [版本锁](../dev/v1/versions.lock.json)

2026-12-01 本机合成 MariaDB 11.8.9 的在途专项报告为 `26e6386c0473aca764121e66b03e695cd7aecf22564a00ac6435b43ccd2f672e`，SHA-256 为 `78811a2b31a32ad6ca29c68a4484b3cf92f432f4b2228ab4c9557eeecaac794d`。报告确认新实物 3 PC、原始合法在途 5 PC 及 `RECONCILED`。数量事务提交成功后注入 COMMIT 回包丢失，恢复和补充日志连接同时不可用。重新连接后核实唯一 COMMITTED 和七次独立 ROLLED_BACK，保留原回执。报告压缩记录 5,344 字节，持守卫至封存前约 0.785 秒。 [Draft PR #38](https://github.com/LeonEleven/HaxpowerPlatform/pull/38)

## V1-17D 继承

后续演示站沿用合成生成器、主数据迁移、实盘冻结、专项签核、有界分组执行、独立逐桶对账和 `RECONCILED`，再创建受控恢复点。V1-17D 的持久演示环境、演示授权和安全重置由独立任务批准及实现。生产容量、锁窗口、RPO/RTO、实际 T0、岗位和放行继续由对应发布阶段验收。
