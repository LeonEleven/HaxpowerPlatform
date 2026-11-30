# V1-17A 正式配置与公司期初专项签核

App 0.20.0 的后端契约基于 PR #35 合并提交 `4f3aaee62c66312f6e19324c1b8dc5efef60d91f` 和锁定的 Frappe/ERPNext v16.55.0。业务依据为 B12、B10-07 补充规则以及 B01、B03、B06、B08 和 B10。生产配置、岗位、T0 与放行继续由正式验收和 V1-22 签定。 [项目决策](DECISIONS.md) · [版本锁](../dev/v1/versions.lock.json)

## 权限与配置

可信后端使用 `haxpower_v1.opening_inventory.signoff`。所有 Company 操作校验真实有效账户、当前角色及明确 Company ALL。拥有全部仓库的 SELECTED 仍被拒绝。角色由安装和迁移创建且零分配，原生权限保持各自约束。

| 能力 | 后端职责 |
| --- | --- |
| System Maintain + Company ALL | `approve_configuration(company, request_id, reason, expected_previous=...)`、`diagnose_configuration` |
| System Maintain + 站点单独授权 | 以 `company=None` 确认站点配置。可信站点配置 `hp_v1_opening_site_config_approvers` 显式列出获准账户 |
| Opening T0 Approve + Company ALL | `approve_t0`，由项目负责人授予受托批准机制。封存批准凭证、切换停动时间及实际参与人确认 |
| Opening Signoff + Company ALL | `readiness`、`create_plan`、`inspect_plan`、`review_plan`、`sign`、`reject`、`revoke`、`invalidate`。投影仅返回必要身份、引用、摘要及状态 |
| Opening Exception Authorize + Company ALL | `grant_exception`、`revoke_exception`。须有独立明确授予 |
| Opening Execute + Company ALL | `execution_readiness` 只读验证，以及未来调用方的事务内验证 |

业务策略、受权基线、数据库现状、实际核查结果和生产验收状态各有独立记录。基线封存前后值、确认人、服务器时间、原因、版本及摘要。发现漂移返回稳定代码。基线服务只读原生配置。站点基线确认覆盖全站设置，Company ALL 的授权范围只包含指定 Company。

| 证据 | 锁定字段和判定 |
| --- | --- |
| 公司与财务 | 有效叶级 Company、基础币种、启用的科目体系、`enable_perpetual_inventory` 和 `enable_provisional_accounting_for_non_stock_items` 关闭 |
| 数量 | System Settings 中显式 `float_precision=3`，以及数据库全局精度默认值。PC/SET 启用且整件，应用映射精度 0，原生 Item 的 UOM 换算率 1。Stock Settings 和 Item 禁止负库存 |
| 批次 | `enable_serial_and_batch_no_for_item` 启用，关闭 `auto_create_serial_and_batch_bundle_for_outward` 和 `auto_reserve_serial_and_batch`。已映射 Item 的批次标志、原生归属与领域映射一致。首次创建映射的 Item 核查原生启用前提，计划保留未映射候选。禁用序列号、自动生成批次及批次编号配置 |
| 估值 | 对照原生 `get_valuation_method` 的 Item 覆盖、传 Company 时的 Company 默认、无 Company 时的 Stock Settings 或 FIFO 回退。要求有效 FIFO，核查受管正式 Item 和期初所用 Item。零入账估值为策略，V1-17B 负责验证原生单据估值及财务副作用 |
| 时区及期间 | System Settings 的时区按 UTC+8 核查。Fiscal Year 按启用、公司限制与记账日期检查。原生库存冻结使用 `stock_frozen_upto` 及 inclusive 日期边界，`stock_frozen_upto_days` 关闭。核查公司财务冻结和 Accounting Period 的 `Closed Document`，任何配置的角色例外均不放宽本服务的判定 |

锁定依据见 ERPNext 的 [估值方法](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/utils.py#L525) · [财政年度](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/accounts/utils.py#L98) · [库存日期冻结](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/doctype/stock_ledger_entry/stock_ledger_entry.py#L458) · [Accounting Period](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/accounts/doctype/accounting_period/accounting_period.py#L109)。

## 公司计划与准备证据

- `approve_t0` 封存统一 T0、批准凭证引用、实际停动起点、持续货物流动管控证据及精确的任务、冻结版本和完整摘要。时点采用带偏移的 ISO 8601，按 UTC+8 规范化。实际计数及观察必须在停动起点之后且不晚于当前时间和 T0。未来时点可先签核，到达前执行资格保持阻断。实际冻结、签核按各自的服务器时间留存。
- `confirmations` 按任务和工作簿原始人员标签提供 `{user, evidence}`，由 T0 批准主体核实。逐版本验证封存祖先、序列、父子、公司和任务归属。准备人员包括实质操作人、历史映射与存档、审核及冻结人、经确认的实物参与人和实物标签身份确认人。标签按工作簿原文关联账户。下载和查看不计入准备。历史缺少可信证明时，通过新的受权 T0 批准补充可核查的身份确认。祖先链无法证明时，另建准备任务，重新核实、审核及冻结。
- 库位取目标 Company 全部当前有效的领域物理仓库和叶库位，核对原生绑定。每个库位须恰好由一份冻结清单覆盖。空库位仍需覆盖说明。跨任务检查重复旧来源、重复实物关联和重复在途引用。范围外来源需要另一任务的同一来源及适当的实物结论。缺少旧来源 ID 时仍逐条核查处置。范围外对应须匹配已复核的工作簿 SHA-256、工作表、行号及实物证据。现场不存在仍可按审核证据通过，关联实盘行和系统移库行分别执行重复引用检查。
- 通过受保护的数量版本、操作原生关联、有效 SLE、Bundle、Bin 和在途事实核对既有库存。仅接受干净物理基线，或精确核实、具有同桶筹措来源且数量全部留在系统 Transit 的专项交接。复杂收退、无法归属的原生历史和会计或估值副作用阻断，留给独立评审。
- `HP V1 Opening Control` 以作用范围和 Company 的数据库唯一约束维护一个当前计划身份，另有站点配置指针。 `HP V1 Opening Plan` 是不可变计划内容。 `HP V1 Opening Decision` 追加记录配置、T0 批准、请求回执、签核、撤销、驳回和例外。角色不获得这些 DocType 的原生权限。对外证据投影不含工作簿原件、人员清单或原生技术字段。
- 计划封存原始实盘行、Decimal 桶合计、来源版本、位置、准备人员及配置和在途证据。按 `warehouse-by-bucket-v1` 从仓库和稳定桶生成带摘要分组，确定性保存正数写入行。明确零保留对账目标。桶合计可超 100,000，逐行仍受上限约束。新分组规则须生成并签核新计划。
- `readiness` 分别投影冻结、覆盖、排除、在途、既有库存、配置、准备人、T0 和签核。状态可见后，执行仍须重验所引用的计划证据和时间阈值。

## 独立签核审阅

`review_plan(company, identity, checksum, category=..., offset=0, limit=50)` 以当前 Opening Signoff 和 Company ALL 授权读取精确摘要所指计划。各页返回计划 ID、版本、摘要、T0、分组规则、`current`、记录状态和分页信息。替代后的计划返回原终态和原冻结版本。记录状态的有效性另由 `readiness` 判断。偏移量为 0 至 2,147,483,647 的整数，每页 1 至 100 条。摘要不符返回 `OPENING_PLAN_DIGEST_CHANGED`，类别和分页参数分别使用 `OPENING_PLAN_REVIEW_CATEGORY` 和 `OPENING_PAGE`。

| 审阅类别 | 可见证据 |
| --- | --- |
| `BUCKETS` | 正式 SKU ID 和编码、库位、精确批次或 NO_BATCH、库存单位、Decimal 合计、实盘零、旧账可比性和差异摘要 |
| `COUNT_LINES` | 库存桶与有效实盘行的稳定关联、实盘时间、数量和零标志 |
| `DISPOSITIONS` | 旧来源和实盘行的审核结论、不可反查原件的来源关联及对应实物证据引用 |
| `COVERAGE` | 各覆盖库位与任务、冻结版本和摘要 |
| `HANDOFFS` | 封存的系统移库及行、SKU、起止库位、批次、计量单位及剩余量 |
| `GROUPS` | 确定分组与所属库存桶及数量 |

技术属性、旧产品标识及补充产品身份按当前 Product Read 投影，值来自对应冻结版本。审阅服务提供结构化审核结论。原始工作簿、附件、自由文本、准备人员名单和原生配置继续走各自权限边界。

## 签核、审计与事务

计划从 `PENDING_SIGNOFF` 进入 `SIGNED`、`REJECTED`、`REVOKED` 或 `INVALIDATED`。历史签核与当前资格分别保留。签核与 B06 普通审批开关独立。默认签核人必须在准备者并集外。例外授权绑定公司、精确计划摘要、被授权人、授权人、理由及期限。授权者禁止授权自己。例外消费与签核同事务，以授权 ID 派生的唯一主键防止重复消费。签核回执记录被签计划版本、摘要、服务器时间、意见及正常或例外方式。已消费例外仍重验期限、显式撤销及两方权限。

同一公司、认证人员和请求键绑定规范化载荷。相同请求和载荷在当前权限下重放原回执，变更载荷返回冲突。失败事务回滚全部状态、计划、授权和回执。遇到 COMMIT 响应不明时，在独立 READ COMMITTED 连接重新取得库存守卫，重验授权并读取持久回执。

受控锁从共享站点库存写守卫开始，再锁 Company、权限、控制行和准备任务。多任务以稳定任务 ID 顺序，依赖和分组按稳定 ID。目录、迁移映射、仓库维护、显式范围配置都先遵循同一库存守卫。现有库存内核、Batch 和未来入账共用此守卫。正式核查使用 MariaDB READ COMMITTED 执行当前读。已经持有业务记录锁的调用方应先结束旧事务再进入独立服务。具数据库、服务器、原生设置、角色分配和文件系统的高权限维护属于独立控制边界，切换须协调停写。持久摘要和当前读检测漂移。文件封存及上传大小、SHA-256、所有权和工作簿内容继续由既有工作流验证。

## V1-17B 继承边界

调用 `validate_execution_in_transaction(database, company, plan, digest, group)` 时使用原生写入将要持有的同一个 READ COMMITTED 事务与库存守卫。服务重验执行人、Company ALL、身份、首次期初资格、当前冻结、配置、全部依赖、签核、例外和 T0，返回受保护的确定分组。独立调用 `execution_readiness` 后仍须在实际写入事务里重验。

首次成功分组必须原子固化 `first_group` 初始化身份、凭证、计划摘要、幂等与合法 Batch Mapping 新增来源。续跑验证以持久分组证据证明本计划、本批次、原生单据和实际数量关系。不得接受客户端白名单或自证结果。首组成功后不得替换公司初始化计划，续跑须保留 T0，权限失效后须依 B10-07d 对原计划续签或专项处置。执行中、暂停、对账阻断、对账完成以及独立 RELEASED 由后续阶段实现。正式员工数量 HTTP 写入保持关闭。

## 工程验收

V1 engineering 演练从合并的 App 0.19.0 建立真实冻结，在 0.20.0 对比原有文件、摘要、权限和库存事实，并执行迁移重跑。合成探针使用 V1-16B/C 生成器和正式准备服务，对比专项流程前后的原生库存、会计、在途及业务事实。生产实际配置、验收 A01–A19、G01–G12 和后续写入、逐桶对账的工程证据继续单独追踪。 [验收清单](V1-ACCEPTANCE-CHECKLIST.md) · [生产就绪差距](PRODUCTION-READINESS-GAPS.md)

在现有合成站，50 项 App 测试及 19 项主机测试通过。小规模计划核对 27 桶、2 个明确实盘零、3 组。两份清单覆盖七个空库位，测试遗漏和重复覆盖拒绝。真实移库交接在签核后仍与原生数量一致，物理计划保留零写入组。规模复验用已有合成映射和冻结清单，计 261 个规格、550 个品牌 SKU、3 仓 7 库位、1,000 桶，其中 44 桶为明确实盘零。3 个稳定分组，封存计划 336,192 字节。建立计划 50.68 秒，取得共享守卫至返回 50.67 秒。第一轮审查基线的隔离 CI 实测建计划及锁窗口均约 16.13 秒。两组耗时作为 V1-17B 观察数据，原生分组容量仍待验证。 [Draft PR #36](https://github.com/LeonEleven/HaxpowerPlatform/pull/36)

第一轮架构审查补充回归使用正式 V1-16C 服务分别冻结缺 ID 的范围外来源、现场不存在、实盘关联和真实在途交接。重复在途任务的来源库位必然重叠，整计划先拒绝重复库位，专项探针另以两份真实冻结证据验证重复移库行检查。审阅探针以仅具签核权限的账户分页核对封存计划及其历史冻结，重验撤权、字段及原件权限，并比较读前读后的配置、清单、签核及库存快照。最终运行证据见 Draft PR #36。

## V1-17B 兼容

旧计划和签核按原摘要读取。实际执行须满足原始合法历史严格早于 T0，以及 Item 和叶库位的原生单据分配及容量约束。首组完成后，同一不可变计划可重新授权、续签并执行余组。 [期初执行契约](V1-17B-OPENING-EXECUTION.md)

## V1-17C 独立公司对账

0.22.0 从完整原计划、T0、准确冻结版本及签核历史取证。对账沿用公司守卫和合法映射演进契约。 [对账契约](V1-17C-OPENING-RECONCILIATION.md)
