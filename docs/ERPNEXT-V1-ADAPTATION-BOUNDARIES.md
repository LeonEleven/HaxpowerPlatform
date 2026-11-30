# ERPNext V1 适配边界

适用于项目方已原则批准的 ERPNext v16 + 独立 HaxpowerPlatform Frappe App。网页、小程序或 AI 调用版本化业务 API，员工库存操作经 Haxpower 界面。正式实施仍须满足审批约束及架构验收门槛。
[架构决策记录](ARCHITECTURE-DECISION-RECORD.md)

## 原生能力与 App 职责

| 能力 | ERPNext / Frappe 原生 | Haxpower App |
| --- | --- | --- |
| 物料、库位与单位 | Item、UOM、Warehouse 及受支持的主数据接口 | 产品分类、规格、品牌 SKU、属性模板和审计，领域仓库/库位至原生叶仓映射。 |
| 批次和数量 | Batch、Serial and Batch Bundle、Stock Entry、Stock Reconciliation、有效 SLE、Bin | 明确批次选择、规范化、保留 ID 隔离，精确批次及十进制精度校验。尽早拒绝不足或错误映射。 |
| 移库 | Material Transfer、在途仓、原生发出与 End Transit 关联、累计接收 | 源/目标仓授权，固化目标、SKU 与批次，隔离普通在途出库，管理退回及关闭。已完成后下游消耗的补偿须人工审核。 |
| 盘点 | 原生 Stock Reconciliation 或经审查的正式调整单据 | 独立非冻结盘点任务，按 B05 校验 LOCATION、SKU、BUCKET 范围版本，拒绝过期任务并保留旧快照。V1-12 在受保护事务中校验往返变化，升级回填使用新版本代次。正式补录及记账截止按已批准 B12 验收。 |
| 纠错与操作记录 | 保留原单据、原行及库存分配，追加新受支持单据 | 操作者、业务时点、原因、原单/新单关联、请求唯一性及权限。受控普通操作使用新调整，关闭原生取消入口。 |
| 身份、审批与附件 | Frappe 用户、角色、会话、私有 File | 角色与仓库范围的治理、全局审批策略、提交记录、附件验证、访问与导出边界，自定义界面和日志。 |
| 查询、报表与期初 | 标准批次数量或受支持的库存接口可提供服务端数据 | 逐桶读取及可见性过滤，领域 DTO、列表、详情、报表、导出、期初导入与清洗。所有入口须执行服务端权限检查。 |
| 估值 | 引擎保留内部估值、重估和未来标准财务能力 | V1 界面只开放数量，验收内部估值不会阻断数量流程或产生不需的财务影响。正式库存价值、采购、销售另行评审。 |

[原生能力验证](STAGE1D-TRANSFER-VALIDATION-REPORT.md) · [权限验证](STAGE1C-PERMISSION-BOUNDARY-REPORT.md) · [轻量审计证据](STAGE2B-LIGHTWEIGHT-AUDIT-REPORT.md)

## 入口限制

- **员工入口。** 普通业务身份使用最少专用角色。限制 Desk 原生库存入口和 Stock User、Stock Manager、Item Manager 等权限叠加。相同规则应用于 REST v1/v2、`frappe.client`、Desk 提交审批、库位报表、Prepared Report、打印、导入/导出、附件和系统 Batch 详情。拒绝不依赖菜单或路由是否可见。
- **库存写入。** 受管 SKU 正式库存路径由业务服务发放权限并验证源仓、目标仓、在途归属、幂等和锁顺序。限制原生 Stock Entry、Stock Reconciliation、交付、采购和其它能触发 SLE 的业务 DocType、Batch、Bundle、Bin 及 SLE CRUD，以及批量取消、批量改名和导入。
- **维护入口。** 禁止日常账号触发原生取消/修订、账簿重建、公司交易清理及工单外直接库存 SQL。后台只开放经过审查的范围与方式。受控维护需独立授权、记录、备份和前后对账，覆盖已排队的 Job 与管理员/DBA。标准文档守卫无法约束任意服务器代码或恢复操作。
- **失败和上线。** 意外取消、原单/Bundle 丢失或对账不符应阻断受影响的业务范围，保留证据，人工修复后重验。生产隔离和恢复演练仍待执行。
[权限模型](PERMISSIONS.md) · [原生入口实测](STAGE1C-PERMISSION-BOUNDARY-REPORT.md) · [后台风险](STAGE1F-AUDIT-COUNT-REPORT.md)

## V1-05 原生入口矩阵

Frappe v16.55.0 的 `auth_hooks` 在 Cookie、API Key 和 OAuth 验证后应用专用站点
入口清单。HTTP 开放登录、受控业务读取、Desk 壳及清单内的原生主数据操作。
清单外 RPC、DocType 方法、网站视图与下载在分派之前统一拒绝。使用附加
Stock User、Stock Manager 或 Item Manager 角色的用户仍经过同一规则。

| 入口 | V1-05 规则与自动化检查 |
| --- | --- |
| REST v1/v2、`frappe.client`、Desk 表单及列表 | 受管 Item 和叶仓拒绝直接详情及写入，列表和计数排除受管记录。允许 Frappe 标准权限下未受管 Item、Warehouse、UOM、Item Group 和 Warehouse Type 的已审查操作。含受管引用的主数据详情拒绝。公司原生库存默认值、复杂查询、DocType 自定义方法、合并及动态链接查询保持关闭。 |
| Stock Entry、Stock Reconciliation、Purchase Receipt、Purchase Invoice、Delivery Note、Sales Invoice 等 | 原生库存及上下游单据的 HTTP 读写均关闭。已登记 ORM 守卫扫描单据及明细的 Item、Warehouse 和 Batch 链接，包括更新前的引用，并在提交、取消与生命周期操作时阻止受管引用。 |
| SLE、Bin、Batch、Serial No 和 Serial and Batch Bundle | HTTP 关闭。ORM 守卫识别受管 Item、库位、保留前缀、Batch 的 Item 归属和持久映射。V1-06 仅在绑定当前身份、SKU、映射和原生记录的内部范围内允许 Batch 创建。 |
| 取消、删除、改名、导入和批量动作 | 受管资源的 HTTP 生命周期操作及全部原生库存导入、批量操作关闭。Item、Warehouse 映射生命周期另有 ORM 守卫。 |
| Stock Balance、Stock Ledger、Prepared Report、打印、File、私有文件下载及导出 | HTTP 关闭。V1-15 接入按仓授权的报表与导出，V1-16C 拟接入受控上传及清洗。公共静态文件目录仅承载公开页面资产，受限材料须按业务文件流程入库。 |
| 账簿重估、公司交易清理、排队任务 | 原生重估与交易清理 HTTP 入口关闭。迁移停止已登记的原生重估、账簿改名、批量重试、补货和序列号维护计划。Worker 拒绝已登记的计划任务及队列调用，维护 DocType 在存在受管映射时拒绝 ORM 操作。生产队列和站点运维权限由 B11 逐项复核。 |

合成验证命令及结果见 [V1 开发环境](../dev/v1/README.md#v1-05-权限验证)。校验结果覆盖
在隔离站点实测的入口，V1-06、V1-15、V1-16、V1-19 的业务入口由对应任务负责。
任意服务器代码、DBA 和恢复操作属于独立的信任边界。

## 批次输入规范

V1-06 的 `b03-candidate-1` 源于 Stage 2B。它只在明确标记的合成样本上开放写入。以下保留候选实现的历史语义。B03 已批准正式规则，后续工程评估新策略版本、历史原文及映射兼容。 [正式规则](DECISIONS.md#b03-批次身份与历史清洗)

| 输入 | 服务端处置 |
| --- | --- |
| `{"mode":"BATCH","batchNo":"STD61"}` | 真实批次。只去首尾 Unicode 空白并保留可以解释的原始文本和对照；有变化时在录入或导入预览中提示。内部空格、大小写、全半角及有内容的引号均保留。 |
| `{"mode":"NO_BATCH"}` | 明确无批次。对外返回 `batch=null`，内部只能由适配层解析成该 SKU 专用系统 Batch。禁止额外携带批次文本。 |
| 缺选择或缺 `mode` | 未选择，拒绝提交。读取和正式变动的请求不能用缺字段代表无批次。入库允许无批次，调用方显式选择。 |
| `BATCH` 内为空字符串、全空白或 JSON null | 拒绝作为真实批次。确认无批次时改传 `NO_BATCH`。 |
| 单个或多个空引号及引号之间纯空白 | 返回需确认的错误，覆盖常见 ASCII、弯引号、全角和角引号。人工确认无批次后改传 `NO_BATCH`，确有意义的历史编码进入例外复核。保存 `"STD61"` 等有内容引号的文本，拒绝自动剥除引号。 |
| 命名空间或控制字符异常 | 保留前缀区分为 `HP-NB-` 和 `HP-RB-`，同时保留其大小写和兼容字符变体。拒绝控制字符、不可打印字符和尖括号，允许 Unicode 空格分隔符。候选长度上限为 80 个 Unicode 码点，原始输入上限为 256 个码点。 |
| 确认或碰撞 | 只裁剪首尾空格分隔符，原文和候选值一起返回。有变化时须确认对应策略版本和本次预览。同一 SKU 的既有键若对应不同原文，拒绝复用或改写，进入历史冲突审核。 |

适配层为每个稳定映射 ID 创建一个原生 Batch，填入固定原生 Item，查回复用时复核正反向归属、映射状态和原生禁用标志。受管 Batch 的 ORM 改绑、禁用、删除、改名和合并均拒绝。站点管理员可在 Bench 检查孤立 Batch、命名空间冲突及状态异常。员工 API、报表、导出、业务日志和普通错误仅返回领域信息。

首次建映射前检查 ERPNext 的 `enable_serial_and_batch_no_for_item` 和受管 Item。已有原生库存、SLE 历史、已知在用单据或序列批次引用的 Item 保持关闭。安全的 Item 以原生保存操作启用 `has_batch_no`，保持 `create_new_batch=0`，后续复用保持幂等。升级只增加结构。原生记账、Bundle 绑定和库存权限由库存内核与后续收发任务验收。

旧数据导入应先生成**异常批次清洗报告**。每行至少包含文件 / 工作表 / 行号、SKU、库位、原始批次及字符展示、原数量、候选值或拟用 `NO_BATCH`、异常类型、冲突组、审核人、处理决定及时间。区分真实源 NULL、空字符串、全空白、疑似空引号、去边后变化、保留前缀冲突、不可打印与超长。同一 SKU 的多种输入归并到同一候选值时标记冲突，先核对实物和余额再决定。一次审核通过的清单再进入幂等导入并逐桶对账。实验仅用虚构输入生成异常预览，完整 E11 文件导入未执行。

## V1-07 执行边界

执行内核接收领域 ID。原生适配器在受控执行身份中解析 Item、Warehouse 和 Batch，提供原生父单及明细稳定 ID。V1-07 的唯一执行适配器使用合成父子 DocType。Stock Entry、SLE、Bin 和 Bundle 的员工写入口仍受 V1-05 守卫保护。

正式适配前按锁定源码复核 ERPNext 的即时和后台路径。v16.55.0 的 `stock_ledger.py` 中重估进度保存会显式提交并发布实时消息，`repost_item_valuation.py` 的 `repost` 及失败尾部也会提交，后台入口会入队。现有原生重估守卫继续生效。适配层数据库边界拒绝嵌套提交、开启或结束事务、DDL、自动提交和事务回调。V1-08/V1-09 须额外验证原生 ORM、缓存、通知和后台副作用、失败回滚及当前读，再注册正式适配器。[重估进度源码](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/stock_ledger.py#L508-L529) · [重估任务源码](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/doctype/repost_item_valuation/repost_item_valuation.py#L630-L725)

[事务和后续接入](TECHNICAL-DESIGN.md#v1-07-库存执行内核)
[批次模型](INVENTORY-MODEL.md) · [实验规范实现](../dev/erpnext-lab/haxpower_platform/haxpower_platform/batch_input.py)

## V1-08 入库适配

原生适配向 ERPNext v16.55.0 的 `Stock Entry.insert()` 与 `submit()` 提交 Material Receipt。每行设置原生目标叶仓、库存 UOM、单位换算率 1、受管 Item 和精确批次。锁定版本在 `make_bundle_using_old_serial_batch_fields` 生成独立的入向 Bundle，并在 SLE 的提交路径中提交它。入库的 NO_BATCH 行使用 SKU 独立的系统 Batch。用户输出保留领域批次选择。

原有守卫仅在当前收货事务和已核准的原生对象上允许对应写入。普通员工原生 REST/Desk 和正式收货 HTTP 仍关闭。禁止正式 Stock Entry 或 Bundle 被普通路径取消、删除或改量。受控连接保留提前提交与任意回调的拒绝，兼容首次 Bin 创建的保存点及 Frappe 文档缓存失效机制。B01 与 B03 已批准，正式启用仍需工程验证；B12 正式原生设置待落实和验收。

锁定版 `update_entries_after.set_precision` 在未配置原生精度时为 SLE 累计量使用两位小数。合成站设定三位前，实测两行的有效 SLE 为 1.125 和 0.125，但 Bin 被逐次舍入为 1.26。明确配置三位后，累计量、有效 SLE、Bundle、Batch 和 Bin 对齐。适配器在过账前拒绝缺少原生精度或原生精度低于 SKU 精度的站点。 [ERPNext 锁定源码](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/stock_ledger.py#L765-L769)

ERPNext 内置 Bundle 创建调用当前员工的文档权限检查。仅当 Bundle 指向该事务中的 Stock Entry 和原生明细，且 Item、叶仓、批次与数量均匹配时，允许创建、保存和提交。首次建 Bin 只兼容原生 `SAVEPOINT create_bin`。缓存失效在连接关闭后重复一次，事务中的新文档不进入共享 Redis 缓存。提交、回滚、DDL、其他回调及即时队列或实时发送保持受限。

## V1-09 出库适配

Material Issue 通过 `Stock Entry.insert()` 和 `submit()` 过账。每行业务数量为正，库存 UOM 换算率为 1，显式填写 `s_warehouse`、`use_serial_batch_fields=1` 和已验证的 `batch_no`。锁定版的 `StockController.update_bundle_details` 将指定 Batch 传为单项批次集合，`SerialBatchCreation` 使用该集合生成 Outward Bundle 和负向子行。适配器核对明细、Bundle、SLE 的批次、归属、方向、数量及稳定引用。Stock Settings、Item 或目标 Batch 启用负库存时拒绝提交。[Stock Controller 源码](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/controllers/stock_controller.py#L817-L889) · [Bundle 源码](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/serial_batch_bundle.py#L1370-L1412)

原生受控范围绑定当前员工、业务单、Stock Entry 及明细。已有的数量出处须能与已提交 Bundle、Batch 总量、Bin 和精度互相核对，才能出库。ERPNext 继续执行原生估值和关闭期间检查。允许财务候选配置的权限仅用于独立合成环境。普通员工原生 REST/Desk、取消、删除、维护和后台重估继续受原守卫约束。

出库估值使用 ERPNext 从源库存计算的原生费率。锁定版本的批次估值探针从 Detail 的估值率和 Bundle 子行的 `incoming_rate` 取费率，从 Bundle 子行及 SLE 取库存价值变动，并与凭证 GL 借贷核对。该路径的 SLE `outgoing_rate` 为零。

## V1-10 移库发出适配

锁定的 ERPNext v16.55.0 要求启用 Add to Transit 的 Stock Entry 使用单独的非标准类型。隔离站配置 `HP V1 Transfer Dispatch`，Purpose 为 `Material Transfer` 且 `add_to_transit=1`。每行的 `s_warehouse` 是物理源叶仓，`t_warehouse` 是同公司的 Transit 类型叶仓。原生草稿和提交均携带明确的 Batch。
[Stock Entry Type 验证](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/doctype/stock_entry_type/stock_entry_type.py#L45-L61) · [Transit 校验](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/doctype/stock_entry/stock_entry.py#L1184-L1222)

原生发出使用 `insert()` 和 `submit()`。ERPNext 先依据源行建立 Outward Bundle，复制该 Bundle 生成同一 Detail 的 Inward Bundle，再分别过账源和目标方向 SLE。Detail 上的 Bundle 引用对应 Outward，入向引用从 Transit SLE 获取。对账核验两条腿、同批次、精确数量、目标物理库位、Bin 和 Batch 总量。合成候选允许原生库存估值随货移动，以会计精度核对每行净值为零，若产生 GL 则整个发出回滚。跨资产账户行为及正式会计配置按已批准 B12 验收。
[原生两腿过账](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/doctype/stock_entry/stock_entry.py#L2779-L2953) · [原生 Bundle 复制](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/controllers/stock_controller.py#L2872-L2922)

原生发出作用域绑定认证员工、发出单、已验证源和在途叶仓及其原生行，保留 CRUD、取消、
后台任务和提前提交的原有守卫。

## V1-11 End Transit 及返源

ERPNext v16.55.0 的 `make_stock_in_entry` 用 `transfer_qty - transferred_qty` 选择原行，
把原物料发出 Detail 的在途仓作为接收源，普通移库的物理目标留空。
App 以固化的目标、SKU、单位、批次与实际接收量构造原生 Material Transfer。
接收单 `add_to_transit = 0`，父单 `outgoing_stock_entry` 指原发出，行内
`ste_detail` 指原发出 Detail、`against_stock_entry` 指同一原生发出单。
按原生发出单分组，各组在同个事务入账。原生 `transferred_qty` 汇总已提交的接收 Detail，
`per_transferred` 为已转数量占原单发出总量的百分比，ERPNext 按六位小数舍入并将接近
100 的结果归为 100。作用域只允许预期的原发出 Detail 累计变化及父单百分比和修改元数据，
并在提交后重验原发出记录、两腿有效 SLE 和显式 Batch Bundle。

返源使用从系统 Transit 到原源库位的独立 Material Transfer，保留 App 的原行归属引用。
返源单的原生接收引用为空，因此原生百分比只反映实际接收。含返源的领域单据关闭后，
ERPNext 的 End Transit 计算仍会把已退数量显示为未接收量。员工的原生 End Transit 入口
保持封闭，受控接收在每个原行上执行领域剩余额度，再核对原生库存和累计实收。
两种动作均核对逐行估值守恒及无 GL，B12 的正式估值策略仍待工程及生产验收。
受控原生事务按当前数据库重新读取永续库存开关，隔离 ERPNext 在同一 Bench 进程的旧值。

## V1-12 Stock Reconciliation

适配器针对锁定的 ERPNext v16.55.0 源码实现，使用受支持的 `Stock Reconciliation.insert()/submit()`、`use_serial_batch_fields=1` 和逐桶明确 Batch；NO_BATCH 仍映射为 SKU 专属系统 Batch。原生 `make_bundle_for_current_qty` 与 `get_sle_for_serialized_items` 可形成账面量的 Outward 和实盘量的 Inward。核验逐行所有有效 SLE/Bundle 净差，不能把整笔实盘量当增减；实盘零只应扣原账面量。无差异行不送原生引擎，无差异任务不伪造单据或 SLE。

内部作用域只允许绑定的认证员工、公司、任务、原生父子行、Item、叶仓、Batch、方向及数量。原生估值、GL、关闭期间、冻结和数量校验继续执行；单一事务禁止提前提交、任意回调、即时队列与实时外部副作用。所有原生结果、任务、日志、幂等请求及版本一起提交。正式员工 HTTP 写入口继续关闭。

[锁定原生源码](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/doctype/stock_reconciliation/stock_reconciliation.py) · [原生明细 schema](https://github.com/frappe/erpnext/blob/8e10a348daaa93853de8c36dc55ec789a440c219/erpnext/stock/doctype/stock_reconciliation_item/stock_reconciliation_item.json)

锁定版内部余额 helper 先做类型级 `Stock Reconciliation.write` 和 `Item.read` 检查。
通过 Frappe 支持的 Custom DocPerm 为 `HP V1 Count` 提供这些最小技术权限，不授予原生
create/submit/cancel/delete，也不授予 Stock User/Stock Manager。受管 Item 的详情/列表守卫、
Stock Reconciliation 文档权限、生命周期守卫及 HTTP 白名单继续独立拒绝直接访问。
合成 Count 身份的 REST、Desk 与 helper RPC 拒绝纳入 HTTP 矩阵。

原生控制器在内存中直接比较 qty 和数字，因此适配边界先验证十进制到原生数值的字符串往返，
再调用原生 API；领域快照、实盘、差异仍保存精确十进制文本，原生数量列为 DECIMAL，
提交后逐桶复核无损结果。锁定版实盘零可能生成一个未提交的零 Inward Bundle；
它必须关联本次明确零行、保持 docstatus=0 且无有效 SLE，不能被算成数量动作。


V1-13 的库存审批由 Haxpower 服务管理。Stock Entry 和 Stock Reconciliation 的标准 CRUD、Workflow
提交、取消、删除和后台入口沿用原生守卫。批准触发者与原生执行身份分别记录，盘点沿用 V1-12
针对原生 helper 的 Custom DocPerm，审批角色本身没有额外原生权限。普通员工的正式数量 HTTP 写入
等待发布验收。

### V1-14 反向数量适配

对原 SKU、叶仓、Batch 及 UOM 使用 Document 提交新增 Material Issue 或 Material Receipt。盘点按原生已分配净差反向，保留原 Stock Reconciliation。原生 Bundle、SLE、Batch、Bin 和 GL 随同一事务核对。隔离候选采用零估值，拒绝 GL 或价值差异，正式估值策略按已批准 B12 验收。同桶后续依赖或已接收移库由应用留证处理。

### V1-15 原生读取与下载边界

ERPNext SLE、Bundle、Batch、Bin 与轻量操作日志共同用于数量验证。读侧使用一致快照与已有规则，员工 API 仅发出业务数量和领域 ID。Stock Reconciliation 的同操作、原行、同桶的原生行归并为业务净量。受控系统维护诊断提供公司范围对账；诊断不编辑原生记录。文件通过明确白名单的 V1 RPC 交付，原生 File REST、标准下载、Prepared Report、打印和导出入口继续受限。生产代理的私有目录隔离列入 G07/G09 验收。

### V1-16A Item 标识及原生 UOM

新 SKU 的 ERPNext Item 名称由领域 SKU ID 派生为 `HP-SKU-<sku_id>`，员工使用独立业务编码。现有 SKU 继续使用原有映射。Item 创建及受控名称更新复用绑定到该 SKU 和 Item 的原生执行作用域。现有诊断、采用和引用保护继续有效，显式采用仅供隔离工程夹具。适配层通过映射读取 Item 及 Batch 来执行数量路径，员工投影继续使用领域标识。PC、SET 的原生 UOM 必须启用并限制为整件，站点数量精度仍按执行前验证。

## V1-16C 期初库存准备

期初预览、清洗和冻结读取 ERPNext 位置及批次映射证据。正式位置主数据准备走既有授权服务。V1-17 负责专项签核后的原生数量执行。原生 Material Receipt 加 Opening 标记为优先验证候选。按 B12 核对保护配置、统一 T0、显式零估值和精确数量，发现非预期财务流水须回滚。现有合成执行路径保留 `require_fixture` 边界。 [期初库存契约](V1-16C-OPENING-INVENTORY.md) · [V1-17 需求与规划](V1-17-REQUIREMENTS.md)

## V1-17B 原生期初

使用 Stock Entry 的 Material Receipt、Opening 标记、显式零估值与精确签核 T0。T0 必须晚于原始合法公司原生历史。同 Item 和原生叶仓的各批次全部归入一张单据。原生重估和事务守卫继续执行。后续正式普通业务须验证晚于期初的记账策略以及同秒并发行为。 [原生执行证据](V1-17B-OPENING-EXECUTION.md)

## V1-17C 独立公司对账

V1-17C 从 ERPNext 有效 SLE、Bundle、Bin 和关联领域证据读取数量。受控对账仅新增私有报告与对账状态。正式员工库存数量 HTTP 写入保持关闭。 [对账契约](V1-17C-OPENING-RECONCILIATION.md)
