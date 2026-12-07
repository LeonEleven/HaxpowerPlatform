# ENG-01 CI 风险分层与合并治理

2026-12-02（Asia/Shanghai）。ENG-01 和 ENG-01A 已通过架构审查，PR #41、#42 已由负责人手动合并。main 经典分支保护已启用，唯一必需检查为 `v1-required-gate`。当前 App：`0.23.0`。 [最终运行证据](PROJECT-HANDOFF-HISTORY.md#eng-01-最终运行证据)

开发基线：`7d1ced37b2882df529ae125cae59159baa06f1bf`，与任务书审查基线及当时最新 origin/main 一致。PR #36–#40 已合并，开始时无开放 PR、工作区干净。分支为 `codex/eng-01-ci-governance`。不修改正式业务实现、App 版本、B01–B12、生产数据、普通员工数量 HTTP 写入或 RELEASED；A01–A19、G01–G12 保持原验收状态。

## 分类契约

[分类器](../.github/ci/classify_changes.py) 只使用 Python 标准库。L1 使用 [逐文件白名单](../.github/ci/doc_paths.json)，初始登记现存 docs 普通 Markdown、根 README 和 dev/v1 README。新增 Markdown 默认 L3，登记新路径仍受 docs/ 或两个指定 README 的硬性位置约束，不能把 App 或 .github 下的 Markdown 加入白名单降级；须单独审查其用途并修改治理配置，该配置修改本身是 L3。`AGENTS.md`、本文件、架构决策记录、项目决策及任何 `.github/` 配置或源码均不属于 L1。治理要求应放在这些受保护路径；不得将新机器配置或工程规则登记为普通说明。

| 等级 | 可进入范围 | 必需验证 |
| --- | --- | --- |
| L1 Documentation | 登记路径中普通、非可执行 `100644` Markdown；删除需旧类型也安全；重命名/复制需两端路径均登记 | 分类器、门禁、文档及 Shell 反向测试（普通与 -O）、全仓 Markdown、版本字段、compileall、diff 空白检查 |
| L2 Standard Engineering | 当前禁用，白名单为空 | 门禁无有效 L2 成功矩阵，任何 L2 均拒绝 |
| L3 Full Engineering | App、测试、dev/v1（指定 README 除外）、工作流、治理、manifest、Git 配置、未知路径或文件类型 | L1 全部检查加两项完整工程作业 |

路径混合取最高等级。符号链接、子模块、可执行 Markdown、未知状态或类型变化不能降级。NUL 分隔 raw Git diff 保留完整文件名和旧/新模式，识别新增、修改、删除、重命名、复制；重命名/复制检查源与目标。Git 无法检出重命名时作为删除加新增，仍保守分类。无效 UTF-8 文件名明确失败。

PR 标题、标签、正文、commit message 和 dispatch inputs 不参与降级。L2 启用须先经架构审查：有限路径登记、真实非空测试能力、独立候选凭据、正反门禁测试和明确必需结果矩阵；不得以空 Job 或固定成功结果占位，也不开放宽泛前端白名单。

## 完整差异和候选证据

PR 使用事件 Base SHA、Head SHA 与 `github.sha`，checkout 精确 SHA，完整历史。校验 HEAD、事件仓库、PR 号码、main 目标、merge ref、两位父提交严格依次等于 Base/Head。计算唯一 merge base，合并以下两个集合后分类：完整 PR 的 merge-base → Head；实际候选的 Base → candidate tree。不会只检查最后一个 commit，也不会依赖可移动 origin/main。事件快照中的 `pull_request.merge_commit_sha` 由 GitHub 异步计算，可能为 null 或旧值，作为 advisory 审计字段保存，不代替 `github.sha` 或候选双亲核验。空 PR/候选差异、浅历史、缺失对象或 SHA 不匹配直接失败。

每份分类证据包含事件、仓库、PR、Base/Head/merge-base、候选 commit/tree、run ID/attempt、完整变更状态及路径、理由和 SHA-256 binding。binding 覆盖整个证据主体。同一运行的轻量、两项完整作业及最终门禁均重新核算。失败后请 Re-run all jobs；只重跑失败作业会因沿用旧 attempt 的成功凭据而被保守拒绝。凭据在测试、资源清理和证据上传全部成功后才作为 job outputs 产生。门禁不读取旧 check、其他 PR 或手动结果。

## 工作流和结果矩阵

[PR 工作流](../.github/workflows/v1-engineering.yml) 处理所有目标 main 的普通 PR，包含 Draft，无 paths-ignore。`classify` → `lightweight` / 条件式 `full` → `result`；最终唯一名称 **`v1-required-gate`**，`if: always()`，依赖所有验证。完整 [可复用工作流](../.github/workflows/v1-full-suite.yml) 中两项作业分别为 `isolated-install-and-migrate` 与 `opening-scale-and-restore`。

| 分类 | classify | lightweight | full | 独立完整凭据 | 门禁 |
| --- | --- | --- | --- | --- | --- |
| L1 | success | success | skipped | 不要求 | 其余身份及绑定全部一致才成功 |
| L3 | success | success | success | install / scale / demo 各自 candidate + binding 均匹配 | 全部满足才成功 |
| L2 / 未知 / 缺失 | 任意 | 任意 | 任意 | 任意 | 拒绝 |
| 必需作业失败、跳过、取消、超时、缺失或凭据不符 | 任意 | 任意 | 任意 | 任意 | 拒绝 |

[门禁代码](../.github/ci/check_gate.py) 独立核验当前事件与当前 needs 输出。完整可复用工作流的聚合结果须成功，且三个完整工程作业必须分别提供与当前运行绑定的完成凭据。L1 可跳过完整作业。

同一 PR 使用 `v1-pr-号码` 并取消过时运行；取消不是成功证据。不同 PR 独立。人工完整验证由 [独立入口](../.github/workflows/v1-baseline.yml) 的 workflow_dispatch 触发，始终 L3，无低风险参数，结果名 `v1-manual-result`，不能满足 PR 门禁。

同一文件处理 push main 后置验证：事件 before → after 覆盖一次 push 多个 commit，after 必须等于 checkout。纯登记文档轻量，高风险完整；before 全零强制 L3，缺失/非法/不可达对象或非祖先范围明确失败。空差异失败。后置结果名 `v1-baseline-result`，不能代替合并前检查。main 每次运行保留独立 run ID 分组且不取消旧运行，连续合并仍各自形成证据。未完成/取消的运行不会产生成功凭据。无自动回退、修复提交或合并。

## 测试继承、隔离和安全边界

保留以下入口及原业务语义：

```bash
python3 dev/v1/v1.py integration-regression
python3 dev/v1/v1.py opening-scale
python3 dev/v1/v1.py integration
```

完整两作业保持 ubuntu-24.04 一次性托管 Runner、90 分钟超时、contents: read、原固定 SHA 的 checkout/upload、persist-credentials: false、完整历史、run ID/attempt/作业编号派生项目名与回环端口。原有 dev/v1 资源归属、凭据、脱敏、清理逻辑不变。每项测试失败仍执行归属清理及日志上传，清理/上传失败也不颁发成功凭据。

[完整编排](../.github/ci/full_suite.sh) 保留 compileall、普通与 -O 单测、Compose preflight、空站安装、重复迁移、真实 DB 回归、主数据迁移、库存/批次/权限/审批/纠错、HTTP 冒烟、旧版本升级、故障恢复、完整期初规模、持久执行尝试/安全续跑/独立逐桶对账、独立备份恢复。原 integration 组合入口不变。PR #40 的确定性排序、签核计划及明确零预期修复由开发基线完整继承，未减少断言或数据规模。

[日志包装](../.github/ci/run_logged.sh) 与被调用脚本各自 `set -euo pipefail`。包装调用 [标准库日志进程](../.github/ci/log_command.py) 将输出同时写入终端及日志，直接传播子命令退出状态，避免 tee 管道吞失败和花括号内中间失败后继续运行。命令在本次专属进程组内执行，INT/TERM 传递到整组，最多 5 秒后只对该组升级 KILL，等待终止后才进入归属清理。反向测试覆盖打印后失败、后续命令不执行、取消释放真实文件锁及忽略 TERM 的子进程。

普通 PR 可修改工作流、分类器、门禁与测试本身，仓库内门禁不是对恶意 CI 修改的绝对安全边界。上述文件改动必须 L3 且由项目负责人及外部架构审查额外检查；最终需手动合并。没有使用 pull_request_target 执行未经信任代码，没有授予写 token。GitHub 不会在无法生成 merge ref 的冲突 PR 上运行普通 PR 工作流，这类 PR 须先解决冲突。

## 文档检查与历史基线

[文档检查器](../.github/ci/check_docs.py) 扫描当前 Git 跟踪及新增、未忽略的全部 Markdown，含历史归档，验证 UTF-8、围栏闭合、明显冲突标记/损坏内联链接/未定义显式引用、仓库相对文件及目录、中文和重复标题锚点、HTML id/name、可识别的 `#L起-L止` 和 `文件:行号`。全仓扫描能发现删除或重命名文件后留下的其他文档引用。登记版本字段以 pyproject 为事实源，见 [当前字段](../.github/ci/current_state.json)，不要求历史版本或 SHA 跟随最新 main。

解析支持 ATX/setext 标题、常规内联/引用链接、转义括号、尖括号空格路径、围栏/行内代码和 HTML 注释。不作为完整 CommonMark 渲染器；不解析代码示例中的链接，不访问外站，不把外站网络状态用作 L1 门槛。裸 prose/backtick 中任意路径、动态模板、复杂嵌套链接和任意 HTML 页面语义不做推测验证；对明确 Markdown 文件链接的片段严格查验。归档链接错误优先修正必要引用，精确例外必须包含文件、行、目标、错误与理由，例外失效也失败，禁止全局忽略。初始扫描及修复结果见下方证据。

## 本地命令与验收

```bash
python3 -m unittest discover -s .github/ci/tests -v
python3 -O -m unittest discover -s .github/ci/tests -v
python3 .github/ci/check_docs.py --baseline
python3 .github/ci/check_docs.py
python3 -m compileall -q .github/ci apps/haxpower_v1 dev/v1
python3 -m unittest discover -s dev/v1 -v
python3 -O -m unittest discover -s dev/v1 -v
# 安装 actionlint 后在仓库根运行 actionlint（包括 reusable inputs / outputs 与 DAG 检查）。
```

分类 CLI 需要真实 GitHub 事件文件和 GITHUB_* 上下文；本地单测通过一次性 Git 仓库构造事件与候选，不伪造真实 GitHub 验收记录。

| 编号 | 验收要求 | 当前证据 / 状态 |
| --- | --- | --- |
| CI-01 | 普通文档 L1 | 本地自动化；真实低风险 PR 待合并后 |
| CI-02 | 混合取最高 | 本地自动化 |
| CI-03 | 删除/重命名/链接/未知不能绕过 | 本地自动化，含复制、子模块、chmod、特殊文件名 |
| CI-04 | 完整 PR 与候选 SHA | 本地自动化，含末次仅文档、候选树额外改动、浅历史、SHA 不符 |
| CI-05 | 路径/锚点失效 | 本地自动化及全仓基线扫描 |
| CI-06 | 未启用 L2 默认 L3 | 无 L2 白名单，门禁 L2 反向测试 |
| CI-07 | 两项原完整工程成功 | 两项已在真实 PR 启动；最终成功/耗时以 PR #41 当前 Head 的 Actions 与描述验收记录为准，不以本地静态证据替代 |
| CI-08 | 分类异常拒绝 | 本地自动化；真实运行 46675049102 分类失败后门禁 failure |
| CI-09 | 必需失败/跳过/取消拒绝 | 本地自动化，含超时/缺失；真实旧运行完整作业 cancelled 后门禁 failure |
| CI-10 | L1 合法跳过 | 本地自动化；真实 PR 待验 |
| CI-11 | PR 过时运行取消 | 真实连续 push 已自动取消 46675421587 与 46675704281；两次旧门禁均 failure |
| CI-12 | 手动强制完整 | 本地反向测试及入口配置；真实 dispatch 待合并后 |
| CI-13 | 手动/后置不替代 PR | 独立事件、名称、运行绑定与本地反向测试；真实入口待合并后 |
| CI-14 | 资源/清理/脱敏 | 原归属/隔离/脱敏实现未改；本地取消/锁释放/日志失败测试通过；首轮取消清理失败及 CI 包装修复如实归档，修复后真实结果见 PR #41 |
| CI-15 | main 保护实际生效 | 待 ENG-01 合并后由项目负责人手动配置并验收 |
| CI-16 | 决策/证据/操作归档 | 本文、ADR、交接和 PR #41 当前 Head 验收记录；最终状态以架构审查及合并后负责人验收为准 |

实际性能：尚未测量真实 L1 PR；1–2 分钟（不含排队）仅为目标。本地测试时间不作 GitHub 性能证据。实际 run ID、候选 SHA、两作业状态及耗时在运行完成后追加，不提前记录成功。

## 合并后由项目负责人启用 main 保护

1. 架构审查 ENG-01 Draft PR，确认实际完整两作业及 `v1-required-gate` 成功，再由负责人手动合并。新门禁未进入 main 前不得提前设为必需导致本 PR 卡住。
2. GitHub Settings → Branches → main 分支保护规则（或等效 Ruleset），要求通过 PR 合并。
3. 启用 Require status checks to pass，选择唯一 `v1-required-gate`；启用 Require branches to be up to date before merging。不要把手动或后置结果登记为替代门禁。
4. 禁止 force push 和删除 main，对管理员同样执行规则，不把管理员绕过作为日常流程。不启用自动合并。当前不强制额外审批人数，以适应单负责人和 ChatGPT 外部架构审查。
5. 核对设置实际生效，建立真实文档 L1 PR 测量耗时；验证故意失败不能合并、过时提交需重跑、连续 push 取消旧运行。
6. 运行手动完整入口，观察 main 文档/工程后置验证及连续合并独立证据，登记实际结果；若失败，按独立授权修复，不自动回退 main。

Codex 本任务不修改分支保护、Rulesets、权限或任何仓库管理设置。CI-15 只能在负责人完成配置并核验后关闭。PR #41、#42 已合并，V1-17D 已取得独立实施授权。

GitHub 语义参考：[PR 事件与 merge SHA](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request)、[复用工作流及输出](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows)。

## 本地验证记录（2026-12-01）

- 首次全仓文档扫描为 48 份，0 问题；无历史引用修复需求，精确例外表为空。当前字段仅核对明确登记项，历史 SHA 和版本保持不变。
- 新治理自动化 41 项在普通及 `python3 -O` 下通过；既有 dev/v1 22 项在普通及 -O 下通过。compileall、Shell 语法、diff 空白检查通过。
- 官方 actionlint 1.7.12 检查三份工作流语法、表达式及 reusable 依赖通过。下载归档 SHA-256 为 `8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8`，已与官方 release checksum 核对；工具仅放在 /tmp，未进入仓库。
- 本地专用项目 `haxpower-v1-ci-202612010901-1` 的 Compose preflight 成功，Docker 29.9.3 / Compose 5.7.0。随后拉取公共镜像时，Docker Desktop 凭据助手报 WSL `UtilAcceptVsock ... accept4 failed 110` / `error getting credentials`，完整集成未执行。退出 trap 已完成归属核验和该项目资源清理。未修改 Docker/系统认证设置；不把此失败记为完整测试成功。真实完整测试以本 Draft PR 的 Actions 证据为准。

## Draft PR 与首轮真实验证

[ENG-01 Draft PR #41](https://github.com/LeonEleven/HaxpowerPlatform/pull/41)，目标 main，保持 Draft，等待架构审查。首轮 [Actions 46675049102](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46675049102) 在提交 `8a908da541e1d21329b3b4135c6d96ddf215fd85`、实际候选 `d18394089f04cf0d8606ec25e38eaba002cb2301` 上因事件快照 merge metadata 与候选不一致而失败。classify 和 `v1-required-gate` 均为 failure，lightweight/full 均 skipped，未错误放行；它是 CI-08 的真实失败关闭证据，不是完整工程通过证据。

同分支修复以当前运行 `github.sha == HEAD` 和精确 Base/Head 双亲为权威，异步 merge metadata 只审计，新增 null/旧值与实际候选不匹配的正反回归。[GitHub 异步 mergeability 说明](https://docs.github.com/en/rest/pulls/pulls#get-a-pull-request)。最终候选、run ID、作业结果与耗时以 PR #41 描述及当前 HEAD 的 Actions 制品为持续验收记录；本文件不把旧提交结果转用为新提交成功证据。尚待完成的实际完整作业以该记录为准。

### 连续 push 取消验证与清理修复

真实 [运行 46675421587](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46675421587) 在 Head `80fa49d4f8011165db3a19b8e76bd11d7107676d`、候选 `c71b2589861d0051ee88c376966375a688e41f4d` 上分类 L3、轻量成功、两项完整作业已启动。随后 push 新 Head 自动取消旧完整作业，未颁发成功凭据。原 Shell 管道取消后有孤儿子进程继续占用 operation.lock，两项清理返回 `Resource temporarily unavailable`，已如实记录，不能作为 CI-14 成功证据。GitHub 托管 Runner 的生命周期隔离仍在。

本任务在 CI 范围内用独立进程组日志包装修复信号传播，保持原 v1.py 非阻塞锁和全部归属校验不变。新增真实文件锁与抗 TERM 子进程测试。修复后取消清理及最终完整作业仍须观察实际 Actions，不以本地测试代替。

### 修复后候选与验收归档入口

取消包装修复提交 `0fba4b6d714c22a30e9f6e9f4fc4cfd4cba30c53` 对应 [运行 46676233868](https://github.com/LeonEleven/HaxpowerPlatform/actions/runs/46676233868)。本次补充文档把 CI-08/09/11 已观察的失败关闭及自动取消证据写入矩阵，并作为同 PR 新提交，验证修复后的旧运行取消清理及新 Head 重新执行。所有成功仅归属其实际候选；该运行启动不等于完整工程通过。最终实际 Head、候选、run/作业 ID、结论、耗时和取消清理结果统一记录在 [PR #41](https://github.com/LeonEleven/HaxpowerPlatform/pull/41) 描述及对应 Actions 制品中，避免文档自引用 SHA 导致错误转用旧结果。

实际取消 46676233868 继续暴露 Actions 最外层临时 Shell 未将信号传入包装，清理仍失败且门禁 failure；不能把仅本地的进程组测试写成云端修复完成。完整工作流的日志命令改为 `exec` 替换 Actions 外层 Shell，取消测试同步模拟该外层 Shell 后再验证文件锁释放。保留失败记录，并在后续真实取消运行复验。白名单另加硬性目录边界测试，即使误登记 App/.github/dev 下其他 Markdown 也不能进入 L1。

## V1-17D L3 验收扩展

完整套件继续运行 `isolated-install-and-migrate` 和 `opening-scale-and-restore`，新增并行的 `persistent-demo-lifecycle`。该作业在独占的 GitHub 托管 Runner 上使用固定 DEMO 身份。门禁要求三个重型作业各自的候选和 run/attempt 绑定凭据。L1 继续合法跳过完整套件。DEMO 仅上传脱敏事实摘要和候选凭据。 [DEMO 工程验收](V1-17D-PERSISTENT-DEMO.md#工程验收)

## ENG-02B L3 受控更新验收

版本转换纳入原 persistent-demo-lifecycle，继续以当前事件、实际合并候选、Run ID 和 Attempt 绑定三项完整作业。隔离执行使用固定旧 Git 对象建立一次性站点，测试驱动与正式在线准入入口独立。真实 Local UAT 首次在线准入、转换和复验为 PENDING-DEPLOYMENT。 [验收矩阵及范围](ENG-02B-UAT-UPGRADE-AND-RECOVERY.md)
