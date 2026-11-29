# V1-16C 期初库存预览、盘点与冻结

App 0.19.0 在 `haxpower_v1.opening_inventory.service` 提供内部后端服务。业务范围遵循 B01、B03、B10。冻结清单以经审核的实物盘点为依据。原生 Item、仓库和批次仅供验证。期初专项签核、正式数量执行和逐桶对账由 V1-17 负责，记账日期、估值与 GL 等待 B12。

## 工作簿和来源身份

`legacy-opening-1` 接受一个合并工作簿或最多四个私有工作簿，共含以下四个工作表。标题按字段名校验，可调整列顺序。

| 工作表 | 字段 |
| --- | --- |
| `t_platform_warehouse` | `id, company_id, warehouse_name, warehouse_code, warehouse_en_name, company_name, simple_company_name, company_en_name, contact_name, contact_en_name, contact_phone, contact_en_phone, contact_email, country_name, country_en_name, province, province_en, city, city_en, address, address_en, postcode, status, version, create_date, modify_date` |
| `t_platform_wh_area_type` | `id, company_id, area_type_name, comments, version, status, create_date, modify_date` |
| `t_platform_wh_area` | `id, company_id, warehouse_name, area_name, area_code, area_type_id, enable_flag, default_flag, version, create_date, modify_date, warehouse_id` |
| `t_platform_wh_product` | `id, company_id, warehouse_id, warehouse_name, material_id, wh_area_id, product_no, product_name, factory_brand, quantity, unit, comments, version, create_date, modify_date` |

每个任务绑定一个目标 Company。旧表任务声明源数据集和源公司，含其他已识别公司记录的工作簿在入库前拒绝。仓库和库位映射使用旧系统、数据集、公司、实体及来源 ID。审核绑定使用源表唯一行，并验证同公司有效物理仓库、原生父子仓关系、有效叶仓及库位归属。纠正映射时传当前绑定摘要作为 `expected`，旧证据保留。V1-04 正式仓库服务负责受权的仓库主数据准备，迁移操作权与位置维护权独立。旧库位类型仅作为分类证据。缺失的位置按源行明确核实，原 `default_flag` 保留为证据。

`material_id` 使用相同 V1-16B 旧系统数据集及公司命名空间的 `SKUs` 持久映射。旧编码只供核对。核验 SKU、品牌和规格可用性、规格库存单位、原生 Item、目标 UOM 及精度。缺档记录进入专门处置，经正式目录或 V1-16B 维护后可重新预览。

## 历史审核和精确数量

源文件只保存在站点私有存储。证据记录文件 ID、工作表、行号、单元格类型及原值。联系方式、地址和其余冗余展示值留在受保护的源证据中。每个旧库存行有自己的处置、理由、审核身份及时间。可在同一请求批量确认同类行。重复的源公司及记录 ID 只保留一个计量来源，重复处置须指出保留的源行。位置冲突、未知状态、旧账负数、来源缺失和单位异常各自提示，处理结果随版本保存。完成范围排除和未完成运输交接须明确留证。

`product_no` 作为批次候选字段。真实资料使用前由具权人员确认字段含义和适配版本。 Excel 空单元格、来源不明的空字符串、纯空白、纯引号和特殊占位符须明确审核。真实数据库 NULL 或空字符串的来源证据应写入无批次审核理由。批次原文保留至工作簿允许的单元格边界。清洗候选复用 `b03-formal-1`，读取已有映射时兼容候选策略的历史身份。保留前导零、大小写、宽度和内部合法空白。非法字符、保留前缀和超长先报异常。正式选择使用精确 `BATCH` 或 `NO_BATCH` 及规范键。历史相似值可提示，实际数量按精确键分桶。尚无原生映射的合法选择作为后续候选保存。

库存桶以 Company、领域 SKU、领域库位、精确批次键确定。相同桶中多个来源行须审核归并，保留每行旧数量及关联。相同桶多个实盘行须审核来源独立性，系统拒绝同一盘点人、时间和数量的重复计数证据。实盘使用精确 Decimal，PC、SET 精度为零，合法单行上限为 100,000。桶汇总保留原行，可超过单行业务上限。单位按正式配置核实，审核异常原文可确认同一单位，跨单位的旧参考记为不可比。旧账负数是历史异常，可经明确审核作为参考。服务端按桶计算实盘总量和差异，区分可比、不可比及没有旧参考三种情形。

## 明盘、盲盘及覆盖

`haxpower-opening-count-1` 工作簿含 `Instructions` 的 version、mode、task 及 `Count`。字段为 `row_key, sku_code, legacy_sku_code, product, brand, attributes, warehouse, location_id, location, batch_type, batch_no, unit, actual, counter, counted_at, note`。明盘另含 `old_reference`。技术属性需独立产品读取授权。明盘旧 SKU 编码来自一致的来源映射。目标身份以 SKU 正式编码、领域库位 ID、精确批次及单位核对，展示名称和文件中的参考数据不参与数量或身份判定。盘点人和带时区的 ISO 8601 盘点时间随每个已填行留存。空白数量保留待盘点，明确 0 成为确认零库存。

系统生成既有行键。新发现行留空行键，得到自己的稳定键，下次修订用该键。重新上传按行更新，省略的行继续保留。既有行的有效目标变化进入审核，旧参考的原桶仍需独立盘点或重新处置来源。无旧参考的任务也可创建，须声明每个目标库位的实物覆盖范围。每个任务使用明确的库位清单，冻结表示这些位置的准备工作已审核。公司整体切换覆盖由后续专项签核核实。

盲盘 DTO 和工作簿从实盘投影生成，无旧账字段、公式、隐藏表或旧账元数据。授权审核人员可在独立工作流查看旧账差异。期初权限与普通库存读取、日常盘点和主数据迁移独立。

## 授权与文件

| 操作 | 能力 |
| --- | --- |
| 建任务、上传旧表、开始盘点 | Opening Prepare |
| 来源映射、处置、差异查询、审核和重新打开 | Opening Review |
| 实盘投影、填报和提交 | Opening Count |
| 生成及下载明盘 | Opening Count、Opening Open Book、Export |
| 生成及下载盲盘 | Opening Count、Export |
| 附带技术字段的盘点工作簿 | 相应导出能力及 Product Read |
| 生成及下载审核报告 | Opening Review、Export |
| 读取旧表原件 | Opening Prepare、Opening Review 或 Opening Freeze，另须源任务的 ALL |
| 下载已上传实盘原件 | Opening Review |
| 冻结及后续清单验证 | Opening Freeze |

每项服务核查活跃员工及当前授权。SELECTED 必须覆盖任务完整仓库范围，NONE 拒绝。未解析来源、跨仓原件及旧表审核使用绑定 Company 的明确 ALL。读取含旧账面的旧表任务明盘也须 ALL。跨仓任务不会返回部分视图。已生成文件在下载时重查角色、范围、用途、归属及摘要。技术字段下载重验 Product Read。

使用 V1-16B 有界 OOXML 数据解析和站点私有存储。拒绝公式、宏、外链、路径穿越和主动内容，保留 Excel 类型及原始文本。生成的文本以单元格字符串类型输出。证据摘要校验文件大小、SHA-256 及归属，复读并核对封存的类型化行。文件写入失败后清理未提交文件。站点备份恢复须成套保留数据库及 `private/haxpower_v1`。

## 服务和 V1-17 契约

`create` 建立 DRAFT。旧系统任务经 `ingest_legacy` 进入 PARSED，再用 `bind_positions` 和 `review_sources` 核实映射、批次字段和源行。 `start_count` 确认范围并建立 COUNTING。 `upload_count` 追加实盘版本，`submit` 记录每个库位的覆盖后进入 PENDING_REVIEW。 `inspect_sources`、`source_rows`、`count_view`、`inspect_review` 提供授权查询。 `approve` 固化审核决定及依赖，`freeze` 复核证据后进入 FROZEN。 `revise` 创建新版本，允许重新盘点或回到来源审核。

每次修改携带当前版本 ID 和调用方生成的 32 位小写十六进制请求 ID。任务行锁和请求摘要保护并发。同一人员重复相同请求返回原版本回执，过期并发编辑或同键不同内容返回明确错误。失败请求回滚，前一已提交版本仍有效。每次成功状态变更追加版本，冻结历史继续可审计。

`verify_frozen(task, version)` 是具权只读服务。当前已冻结且通过证据和依赖复验时返回 `VALID`、摘要及完整清单。其他结果为 `NOT_FROZEN`、`SUPERSEDED`、`EVIDENCE_DAMAGED` 或 `DEPENDENCIES_CHANGED`。只有 `VALID` 返回可供 V1-17 校验的清单。冻结锚定审核版本、全部源文件、盘点上传、源行处置、映射、正式批次键、实盘行、逐桶合计、差异、明确零库存及参与人员。V1-17 应依专项签核校验同一任务、版本和摘要，使用审核后的逐行 Decimal 数据和明确批次选择。

## 合成演练

使用 Frappe 开发环境 Python 运行 `python -m haxpower_v1.opening_inventory.demo <输出目录>`，输出建议置于 `dev/v1/data/`。加 `--anomalies` 生成独立异常集。旧表使用 V1-16B 生成器第二版的稳定来源身份。独立生成的盘点样例使用占位任务 ID 和示例数据，用于格式演示。正式演练先在隔离站通过主数据迁移建立来源身份，再建立期初任务、绑定位置、导出当前任务的模板并上传实际盘点文件。V1 engineering 中的 `master-migration-scale` 使用 260 至 261 个规格及 548 至 550 个 SKU 的合成主数据，继续演练 3 仓、7 库位、约 1,000 条期初参考记录，输出实际审核和冻结统计。
