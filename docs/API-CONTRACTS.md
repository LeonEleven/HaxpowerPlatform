# HaxpowerPlatform API 契约草案

## 1. 目标

桌面网页、未来微信小程序、OCR/AI 服务和其他系统统一通过 HaxpowerPlatform
业务 API 访问数据。公共 API 不直接暴露 ERPNext 内部
DocType、数据库字段或内部库存表。

建议基础路径：`/api/haxpower/v1`。

## 2. 通用约定

- HTTPS only，JSON 请求/响应。
- API 版本放在路径中。
- 所有写请求验证身份、角色、仓库范围和业务规则。
- 提交、发出、接收等命令支持 `Idempotency-Key` 或等价 requestId。
- 数量建议以十进制字符串传输，例如 `"12.000"`，避免 JavaScript
  浮点误差。
- 日期时间使用 ISO 8601 并明确时区。
- 分页参数统一：`page`, `pageSize`, `sort`, `filters`。
- 错误响应提供稳定错误码，不直接返回数据库异常。

## 3. 建议接口

### 产品

- `GET /products/search`
- `GET /products/{productId}`
- `GET /product-categories`
- `GET /brands`

### 仓库与库存

- `GET /warehouses`
- `GET /warehouses/{warehouseId}/locations`
- `GET /inventory/balances`
- `GET /inventory/items/{stockItemId}/distribution`
- `GET /inventory/ledger`
- `GET /inventory/batches`

### 库存单据

- `POST /stock-receipts`
- `GET /stock-receipts/{id}`
- `POST /stock-receipts/{id}/submit`
- `POST /stock-issues`
- `POST /stock-issues/{id}/submit`
- `POST /stock-transfers`
- `POST /stock-transfers/{id}/submit`
- `POST /stock-transfers/{id}/dispatch`
- `POST /stock-transfers/{id}/receive`
- `POST /stock-counts`
- `POST /stock-counts/{id}/submit`

### 审批和管理

- `POST /approvals/{documentType}/{documentId}/approve`
- `POST /approvals/{documentType}/{documentId}/reject`
- `GET /users/{id}/warehouse-scope`
- `PUT /users/{id}/warehouse-scope`
- `GET /system-settings/inventory-approval`

接口为草案，最终根据选定技术栈和页面确定。


V1-13 先交付内部领域服务。审批动作使用公司、业务单据 ID、submission ID、当前 revision、
幂等键及意见或原因。批准、驳回、撤回及发出前撤销都引用明确的某次提交。返回业务状态、
revision、submission ID 和可空的 operation ID。原键同负载重放先做当前授权，原键负载
不同返回冲突。待审时 operation ID 为空。移库提交、发出和接收各用独立动作。
配置读取与带 revision 的配置修改由系统维护授权，提交命令不提供开关参数。
历史查询只返回有仓库范围的审批快照及事件。过期盘点先撤回，再通过重盘新建快照。
正式员工数量写入及审批 HTTP 路由继续关闭。

## 4. 批次字段约定

有批次入库：

``` json
{
  "stockItemId": "SKU-6003",
  "warehouseLocationId": "LOC-SH-01",
  "quantity": "12",
  "uom": "PC",
  "batchSelection": { "mode": "BATCH", "batchNo": "STD61" }
}
```

无批次入库：

``` json
{
  "stockItemId": "SKU-6003",
  "warehouseLocationId": "LOC-SH-01",
  "quantity": "12",
  "uom": "PC",
  "batchSelection": { "mode": "NO_BATCH" }
}
```

入库、出库、移库和盘点正式提交都需显式传 `batchSelection`。缺少选择或 `mode` 时返回 `BATCH_SELECTION_REQUIRED`。未知模式和额外字段返回 `INVALID_BATCH_SELECTION`。`BATCH` 要求非空字符串，`NO_BATCH` 只接受 `mode`，库存响应中的 `batch` 为 `null`。

V1-06 的候选规则可通过内部预览返回原文、候选值、策略版本和确认状态。裁剪首尾空白时，写入要求确认同一预览。若既有记录的规范键相同且原文不同，返回 `BATCH_NORMALIZATION_COLLISION` 并保留原记录。B03 已批准，正式策略版本、兼容性及原文处理由后续工程实现。正式业务命令按对应仓库与操作权限接入，业务响应和错误只使用领域 ID、真实批次文本或 `null`。

[候选规则](ERPNEXT-V1-ADAPTATION-BOUNDARIES.md#批次输入规范) · [内部服务](TECHNICAL-DESIGN.md#v1-06-批次映射和事务)

## 5. 库存查询响应示例

``` json
{
  "items": [
    {
      "stockItemId": "SKU-6003",
      "itemCode": "6003",
      "itemName": "喷油嘴",
      "brand": "平和",
      "warehouse": "上海办",
      "location": "正式库区",
      "batch": "STD61",
      "quantity": "12",
      "uom": "PC"
    },
    {
      "stockItemId": "SKU-6003",
      "itemCode": "6003",
      "itemName": "喷油嘴",
      "brand": "平和",
      "warehouse": "上海办",
      "location": "正式库区",
      "batch": null,
      "batchDisplay": "无批次",
      "quantity": "15",
      "uom": "PC"
    }
  ],
  "page": 1,
  "pageSize": 50,
  "total": 2
}
```

响应数据必须已经应用当前用户仓库权限。

## 6. 幂等与并发

- 同一个 Idempotency-Key 重试不能重复产生库存流水。
- 库存扣减在服务端事务内校验并锁定或使用并发控制。
- 并发导致库存不足时返回 `INSUFFICIENT_STOCK`。

V1-07 的内部执行契约按站点、Company、当前认证主体、命令及幂等键确定请求身份。键大小写敏感，使用 1–100 位 ASCII 字母、数字、点、下划线或连字符，第一位须为字母或数字。规范 JSON 使用 SHA-256，覆盖公司、主体、命令、目标单据、期望版本、稳定行 ID 和行序、SKU、源和目标库位、批次种类及映射身份、UOM、等值数量、原操作引用、原因与行备注。JSON 键顺序和已提供行的排列顺序可以改变。行序号和行身份参与摘要。数量须为十进制字符串，`1`、`1.0` 和 `1.000` 摘要相同。

- 同键重试按当前操作权限及原单据两侧仓库数据范围授权，重放原单据 ID、操作 ID 和结果版本。
- 同键异负载返回内部错误 `STOCK_IDEMPOTENCY_CONFLICT`。不同键提交同一已生效单据会被状态和动作唯一性约束拒绝。
- `STOCK_RETRY_REQUIRED` 时使用同一个键和负载重新执行完整校验。提交回包中断先在独立连接取锁核对已提交请求。核对仍无法确认时返回 `STOCK_COMMIT_UNKNOWN`。
- V1-07 合成入口只供隔离站点 Bench 内执行。后续员工命令的 DTO、授权及错误映射随各业务动作接入。B08 已批准正式业务及审计历史长期留存，V1 不自动清理正式请求与操作记录。

## 7. 错误码建议

`UNAUTHENTICATED`, `FORBIDDEN`, `WAREHOUSE_ACCESS_DENIED`,
`PRODUCT_NOT_FOUND`, `BATCH_SELECTION_REQUIRED`, `BATCH_NOT_FOUND`,
`INSUFFICIENT_STOCK`, `QUANTITY_PRECISION_EXCEEDED`,
`INVALID_DOCUMENT_STATE`, `IDEMPOTENCY_CONFLICT`,
`TRANSFER_RECEIPT_EXCEEDS_REMAINING`。

## 8. 未来 AI 接口

- `POST /documents/recognition-jobs`
- `GET /documents/recognition-jobs/{id}`
- `POST /documents/recognition-jobs/{id}/confirm`

识别任务异步执行，结果先生成草稿。只有有权限的员工人工确认后，才创建正式业务单据。AI
服务不直接写库存余额或库存流水。

## 9. 身份认证

具体认证方案随技术栈确定： - 浏览器使用安全会话或受保护 Token。 -
小程序使用服务端登录/授权交换机制。 - 不在小程序前端存放管理员 API
Key/Secret。 - 外部集成使用独立服务账号和最小权限。 - 支持 Token
撤销、轮换和审计。

## 10. V1-08 内部入库 DTO

Bench 中的内部接口为 `haxpower_v1.inventory.receipt.service.create_draft` 和 `submit`。草稿行要求 SKU ID、目标库位 ID、库存 UOM、Decimal 字符串，以及 `{"mode":"BATCH","batchNo":"STD61"}` 或 `{"mode":"NO_BATCH"}`。草稿响应生成稳定单据 ID、版本和行 ID。提交携带草稿及幂等键，返回单据 ID、操作 ID、最终状态、版本和领域行。员工 HTTP 入口关闭。业务响应使用领域批次选择和 ID。

同一认证主体对同一操作的同键等效负载取得原结果。更改同键负载返回冲突。单据一旦生效，其他键也无法使其再次入库。授权在重放前重新检查。

## 11. V1-09 内部出库 DTO

`haxpower_v1.inventory.issue.service.create_draft` 接收 `IssueDraftInput`。每行提供 `sku_id`、`source_location_id`、`batch`、Decimal 字符串 `quantity`、库存 `uom`，以及业务原因和备注字段。批次选择为 `{"mode":"BATCH","batchNo":"STD61"}` 或 `{"mode":"NO_BATCH"}`，均要求已有映射。草稿返回稳定单据 ID、版本和行 ID。

`submit(SubmitIssue)` 需要草稿及幂等键。响应包含单据 ID、操作 ID、状态、版本及原行的领域信息。同键同负载在重新授权后返回原结果。并发竞争中，无法满足任一源桶需求的请求返回 `INSUFFICIENT_STOCK` 并回滚。未知或漂移的批次映射返回 `BATCH_MAPPING_UNAVAILABLE`。原生数量事实存在差异时返回 `ISSUE_NATIVE_RECONCILIATION_FAILED`。

`get_availability(company, sku_id, source_location_id, batch)` 检查 ISSUE 操作权限及源仓范围，返回指定桶的 Decimal 数量字符串、库存 UOM 和领域标识。无批次返回 `batch=null`。合同中的三个接口目前仅由明确启用的独立合成 Bench 使用。正式员工数量 HTTP 写入口保持关闭，须通过发布验收并取得明确授权。

## 12. V1-10 内部移库 DTO

`haxpower_v1.inventory.transfer.service.create_draft(TransferDraftInput)` 接收 Company、原因、备注和多行。每行提供 `sku_id`、`source_location_id`、`target_location_id`、显式 `batch`、库存 `uom`、Decimal 字符串 `quantity` 和可选原因与备注。批次传 `{"mode":"BATCH","batchNo":"STD61"}` 或 `{"mode":"NO_BATCH"}`，两种均要求已有映射。返回 `transfer_id`、`transfer_line_id` 和草稿版本。

`dispatch(DispatchTransfer)` 接收原草稿和幂等键，返回 `transfer_id`、`operation_id`、`revision` 和 `In Transit` 状态。重复发出按原请求身份处理。发出前按授权重新读取草稿，核对两侧库位及每个合计后的源桶。过量返回 `INSUFFICIENT_STOCK`，原生在途与归属不一致返回 `TRANSFER_TRANSIT_OWNERSHIP_INCONSISTENT`，无法唯一解析有效系统位置时返回 `TRANSFER_TRANSIT_UNAVAILABLE`。

`get_dispatch(company, transfer_id)` 是供 V1-11 使用的内部读取契约。它逐行返回稳定行 ID、源和目标、SKU、领域 Batch 选择和 ID、库存 UOM、已发数量、Transit 位置、归属 ID、原生发出单与明细及入向 SLE 引用。头部包含发出操作、版本、状态、操作者和时间。读取重验 Transfer 权限及两侧仓库范围。系统 Batch ID 保留在适配层，NO_BATCH 的 `batch_id` 为 `null`。原生引用仅供服务间关联。后续数量命令可在自己的事务中调用 `lock_original_dispatch` 重验同一快照。
原发出操作、原行和原生关联固定，读取同时投影当前状态、revision、逐行实收、已退和剩余量。
已关闭的历史也可按当前授权读取。这些方法只在明确启用的独立合成 Bench 可用。

## 13. V1-11 内部接收与退回 DTO

`receive(ReceiveTransfer)` 与 `return_remaining(ReturnTransfer)` 各接收 `company`、
`transfer_id`、`expected_revision`、`idempotency_key`、本次 `lines`、原因及备注。
每行只接收 `transfer_line_id` 和正数 Decimal 字符串 `quantity`。退回要求非空白原因。
SKU、单位、批次、库位和原生记录由原发出证据确定。输入行 ID 必须唯一并属于该移库单。
单行超出剩余在途返回 `TRANSFER_LINE_REMAINING_INSUFFICIENT`，旧版本的新操作返回
`STOCK_REVISION_CONFLICT`，已关闭单据当前版本的新数量操作返回 `TRANSFER_ALREADY_CLOSED`。

结果返回 `transfer_id`、本次 `operation_id`、本次结果 `status` 和 `revision`。
摘要涵盖动作、认证人、公司、单据、期望版本、按 ID 排序的逐行规范数量、原因和备注。
当前双侧权限通过后，同键同负载返回本次历史结果，后续版本推进或移库关闭时依然可重放。
同键异负载返回 `STOCK_IDEMPOTENCY_CONFLICT`。正式员工 HTTP 数量入口仍关闭。

## V1-12 内部盘点契约

`inventory.stock_count.service` 提供 `create(CreateCount)`、`get(company, task_id)`、`record(company, task_id, revision, tuple[Actual])`、`discover(company, task_id, revision, sku_id, batch)`、`recount(company, task_id, revision, reason)` 与 `complete(CompleteCount)`。均重验 COUNT 和单个物理库位仓库范围。尚无员工 HTTP 写入口。

create 只接收范围选择与备注；快照数量、时间、代次和版本由服务器生成。LOCATION 不接受 SKU/批次，SKU 不接受批次，BUCKET 要求明确选择。record 只接受稳定行 ID、十进制实盘字符串及备注；NULL 不代表零。discover 不扩大范围，不创建 SKU；复用 V1-06 受控批次服务。recount 追加任务并保留旧数据，不复制实盘。

complete 携带任务投影（含期望 revision、原快照身份和稳定行）、幂等键及必要原因。规范摘要涵盖当前主体、公司、范围、快照、代次、逐行确认/发现身份与规范数量。返回稳定单据 ID、完成操作、状态 Completed 和新 revision。范围、桶、代次改变分别报 COUNT_SCOPE_CHANGED / COUNT_BUCKET_CHANGED / COUNT_GENERATION_CHANGED；实盘遗漏报 COUNT_ACTUAL_INCOMPLETE。失败无数量或版本残留；历史成功重放先重新授权。

### V1-14 服务契约

`inventory.corrections.service` 提供 `eligibility`、`save_draft`、`submit`、`approve`、`reject`、`withdraw`、`record_review`、`reject_review`、`close_review`、`link_replacement` 和 `history`。申请行只接收原行 ID、数量字符串、原因和备注，服务端确定库存维度和反向方向。变更状态需要 revision，提交、审批及审核使用幂等键。人工审核记录危险依赖并阻断数量执行。获批后同键重放返回原结果。

`inventory.operations.trace.by_document` 和 `detail` 提供面向 V1-15 的受控读取。原行详情可查询原生关系令牌、按域维度的数量变动、部分纠错关联和剩余额度。DTO 保持领域 ID 及无批次语义。生产数量写入与完整查询分页、报表和导出遵循各自验收计划。

## V1-15 员工目录、库存和报表 RPC

使用已认证会话访问 `/api/method/haxpower_v1.<module>.<method>`。读取为 GET，Frappe 响应的 `message` 包含 DTO。分页使用 `page`（从 1 起）和 `pageSize`（1–100，默认 20），兼容原 `limit` 和零基 `offset`，每次请求选择一种。响应给出 `rows`、授权后的 `total` 和快照时点 `as_of`。排序随报表固定并包含稳定 ID。JSON 对象 `criteria` 可作为 GET 查询参数编码；POST 使用 JSON 请求体。

| 模块 | 方法 | 筛选及权限 |
| --- | --- | --- |
| access.api | search_products、product_filters、get_sku、get_specification | PRODUCT_READ。列表可传 `query`、`category`、`brand`、`sku_code`、`attributes`（属性 ID 到精确标量或选项 ID）。详情使用 `sku_id` 或 `specification_id`。 |
| inventory.read.api | stock、distribution、batches、transit | INVENTORY_READ 和授权公司/仓库。可传库存适用的目录筛选及 `company`、`sku_id`、`warehouse_id`、`location_id`、`batch`、`include_zero`。 |
| inventory.read.api | ledger、period、documents、corrections | 同库存权限。流水可增加 `start`、`end`、`action`、`document_number`、`direction`（INCREASE/DECREASE）。期间必需起止日期。单据筛选用建立日期及单据类型。 |
| inventory.read.api | document、history、audit | `document_id` 和可选 `company`。详情完整仓库范围，audit 同时要求普通或专项审批。 |
| reporting.api | generate、status、download | 同相应报告权限并要求 EXPORT。generate POST，JSON `report` 和 `criteria`；status GET 及 download POST 使用 `export_id`。download 返回附件。 |
| access.api | csrf_token | 已认证用户取得当前会话的 CSRF 值，POST 放入 `X-Frappe-CSRF-Token`。 |

只有 INVENTORY_READ 时，库存接口的 `query` 按 SKU 编码、名称、品牌编码及名称和库存单位做 AND 匹配，排序只使用可读字段。库存摘要省略 `specification`。传入 `category` 或 `attributes` 返回 403。兼有 PRODUCT_READ 时可使用完整产品关键词和精确筛选，库存摘要提供规格及技术属性。目录读取保持独立。

Excel 列与相应查询的授权字段一致。状态及下载依文件生成时记录的列、技术字段类别和筛选依赖重验权限。即使工作簿只有库存列，使用完整产品查询生成的结果也要求仍持有 PRODUCT_READ。旧文件缺少字段分类记录时，状态和下载统一返回 403，申请人应重新生成。

省略 `batch` 时遍历现有桶。显式 JSON null 是无批次。字符串按业务批次身份精确匹配。响应同时可提供领域 `batch_id`。数量使用十进制字符串。日期为站点业务时区下的 inclusive YYYY-MM-DD，实际比较采用开始当天零时至结束次日零时的半开区间。流水用原生 `posting_datetime`，以操作、行及桶标识打破同时间顺序。期间行包含期初、增加、减少、期末和动作分类。物理和双侧授权在途各有独立的桶类型。在途详情使用领域移库行，发出、实收、退回和剩余可核对。

普通查询与导出不通过浏览器或共享代理缓存。未知或不可读资源统一权限拒绝，原生事实不一致时员工使用 `INVENTORY_READ_UNAVAILABLE`。正式员工数量写 API 的放行由后续验收控制。

## V1-16 与 V1-17 拟议契约边界

- 后续目录创建由服务端分配正式规格及 SKU 编码，旧编码通过授权的历史标识查询解析。主数据迁移使用来源映射和稳定领域 ID。继续执行产品技术字段、筛选、导出和撤权约束。
- 期初预览、文件访问与审核重验权限及仓库范围。返回业务标识、清洗和版本信息，原生 ID 和文件物理路径保留于服务端。未知批次、未盘点与实盘零须明确区分。冻结后的内容变更生成新版本并重新审核及签核。
- V1-17 入账服务校验签核版本与摘要，按分组幂等及原生事务入账并支持续跑及对账。具体文件字段、路由、DTO 和状态机由正式任务评审。正式员工库存数量 HTTP 写入保持关闭。

## V1-16A 目录服务契约

可信后端调用 `catalog.service.create_specification`，传分类、名称、库存单位和按属性 ID 提交的值集合。可传 `HistoricalIdentifier(source, value)`。编辑提交当前编码及单位和 `expected_revision`。可信后端调用 `catalog.sku.create_sku`，传规格、品牌、名称及可选标识或备注。库存单位及精度可省略或提交与规格一致的值。创建服务要求省略编码，事务成功提交后方可将返回编码视为已签发。工程夹具使用独立的隔离入口。

`access.api.get_specification` 及规格投影返回 `historical_identifiers`，元素含 `source` 和 `value`。产品详情已有的 `identifiers` 继续包含获得授权的 LEGACY SKU 标识。已授权的规格字段随既有 Excel 列导出，现有文件按其生成时记录的列和筛选依赖继续检查。普通 DTO 不含内部匹配文本、Item 或系统 Batch 标识。新增维护服务仅供受控后端调用，员工 HTTP 数量写入继续关闭。

## V1-16B 主数据导入

App 0.18.0 提供授权同步后端服务。上传、预览、复核、批准、分组执行和受控文件读取见专门契约。 [主数据迁移契约](V1-16B-MASTER-DATA-MIGRATION.md)

V1-16B PR #32 架构复审补充了逐字段差异决定、`complete_snapshot` 来源范围、显式历史状态和审批证据重验。待执行的新组遇到文件或源行完整性异常时失效，已提交的历史回执仍可查。 [迁移契约](V1-16B-MASTER-DATA-MIGRATION.md)

## V1-16C 期初库存准备

0.19.0 提供 `opening_inventory.service` 后端工作流及 `verify_frozen(task, version)`。验证成功返回摘要和可引用清单，其余状态显式区分历史替代、证据损坏和依赖变化。期初数量写入仍由 V1-17 专项实施。 [期初库存契约](V1-16C-OPENING-INVENTORY.md)

期初模板第 2 版核对工作簿版本、任务版本与稳定盘点行键。来源排除另经 `review_exclusions` 记录实物结论。`verify_frozen` 的 `VALID` 表示调用时、明确库位范围内的准备证据有效，返回专项交接数及公司就绪未评估状态。V1-17 须在正式执行事务和锁内重验签核、版本、摘要、授权及依赖，分组续跑时还须核对本期合法新建的批次映射。

## V1-17A 公司期初专项签核

可信后端使用 `opening_inventory.signoff` 创建计划、查询分维度准备结果及处理签核、例外和撤销。执行资格使用调用方的同一 READ COMMITTED 事务与共享库存守卫。服务未注册为 HTTP 方法。 [专项签核契约](V1-17A-OPENING-SIGNOFF.md)

`review_plan(company, identity, checksum, category=..., offset=0, limit=50)` 按精确计划摘要提供公司级只读审阅。支持 `BUCKETS`、`COUNT_LINES`、`DISPOSITIONS`、`COVERAGE`、`HANDOFFS`、`GROUPS`。返回稳定分页、封存证据及当前或历史计划状态。证据来源和字段权限见 [独立签核审阅](V1-17A-OPENING-SIGNOFF.md#独立签核审阅)。

## V1-17B 受控期初执行

`diagnose_t0` 与 `execute_group`、`recover_group` 使用可信后端调用。分组、原生映射与原始盘点明细从封存计划解析。执行请求绑定公司、计划及摘要、稳定分组和请求键，执行回执返回业务身份和持久状态。期初流水可按 `Opening Inventory` 查询。 [执行契约](V1-17B-OPENING-EXECUTION.md)

V1-17B 第一轮审查后，`execute_group` 的成功组回执格式保持兼容。`recover_group` 返回 `group_status` 和 `request_status` 的独立投影，以及原 `receipt`、每个 `attempts` 的终态、恢复 `confirmation`、`execution_block` 和 `can_execute`。请求不存在时仍可确认已提交组。响应不明的登记或数量事务必须通过受控恢复核实后再发起新尝试。 [恢复契约](V1-17B-OPENING-EXECUTION.md#第一轮审查后的执行尝试与历史恢复)

## V1-17C 独立公司对账

新增 V1-17C 可信 Python 对账和证据分页入口。两者都须当前 Opening Reconcile 和 Company ALL，未注册公共 RPC。 [对账契约](V1-17C-OPENING-RECONCILIATION.md)

## V1-17D DEMO 本机调用

DEMO 本机 CLI 调用内部标准库存服务并使用原生库存事实。员工 HTTP 白名单沿用现有读和导出契约，正式库存数量操作维持关闭。 [DEMO 操作](V1-17D-PERSISTENT-DEMO.md#环境和操作)
