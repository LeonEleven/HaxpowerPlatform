# ENG-02 工作区隔离和本地试用环境

2026-12-03（Asia/Shanghai）。项目负责人在 ENG-02A 任务书批准 [E02-01 至 E02-10](ARCHITECTURE-DECISION-RECORD.md#eng-02-本地-uat-与任务工作区)。本次交付为 ENG-02A 工程实现及 Draft PR 架构审查。App 为 0.23.0。 [Draft PR #45](https://github.com/LeonEleven/HaxpowerPlatform/pull/45)

## 两类工作区

| 用途 | 位置 | 使用方式 |
| --- | --- | --- |
| 长期 Local UAT（原 DEMO） | `/home/h-goal/projects/HaxpowerPlatform` | 固定已验收 SHA，使用已有合成数据、账号、服务和备份，供负责人试用和验收。 |
| Codex 开发任务 | `/home/h-goal/projects/HaxpowerPlatform-worktrees/<task>` | 每个任务独立 worktree、分支、VS Code 窗口、Codex 会话和 Draft PR。需要 ERPNext 时按需启动独立临时项目。 |

Git worktree 共享对象库及部分 Git 元数据，属于版本和工作区隔离。宿主账号、Docker daemon 和用户权限仍由操作系统与 Docker 管理。

## 稳定入口安装及更新

管理器是标准库脚本，源码位于 [dev/v1/workspace.py](../dev/v1/workspace.py)。领取已核验的管理脚本 Commit SHA 后，从本机共享对象库提取精确文件。正常长期使用选用已合并并验证的管理脚本版本。架构审查期间可按负责人授权安装已审阅的任务提交以验收管理器。安装只写当前用户管理目录。当前本机已安装并验证版本 1，文件为 `~/.local/state/haxpower-platform/workspace-1bc296a0eec5b53a959f99769a3f5af5bdc991c6.py`。

先核验授权 Commit 的全长 SHA 和文件差异。下面命令独立于任务 worktree，在 Bash 中执行。每个版本用提交 SHA 命名，安装在当前用户私有目录。更新时再次执行并选择新文件，保留需要的旧版本。已有同名文件会拒绝覆盖，可用 `git hash-object "$workspace_manager"` 与 Git blob 对照。

```bash
read -r -p '输入已核验的管理脚本 Commit SHA: ' manager_sha
(
  set -euo pipefail
  umask 077
  demo=/home/h-goal/projects/HaxpowerPlatform
  state="$HOME/.local/state/haxpower-platform"
  [[ "$manager_sha" =~ ^[0-9a-f]{40}$ ]]
  test "$(git -C "$demo" rev-parse --verify "$manager_sha^{commit}")" = "$manager_sha"
  test "$(realpath -m -- "$state")" = "$state"
  mkdir -p -m 700 -- "$state"
  test "$(stat -c '%u:%a' -- "$state")" = "$(id -u):700"
  dest="$state/workspace-$manager_sha.py"
  blob=$(git -C "$demo" rev-parse "$manager_sha:dev/v1/workspace.py")
  temp=$(mktemp -- "$state/.workspace-install.XXXXXXXX")
  trap 'rm -- "$temp"' EXIT
  git -C "$demo" show "$manager_sha:dev/v1/workspace.py" > "$temp"
  test "$(git hash-object "$temp")" = "$blob"
  chmod 700 -- "$temp"
  python3 -I "$temp" --version
  ln -T -- "$temp" "$dest"
)
```

选定已安装版本后，在每个新终端设置入口。按任务需要打开独立窗口。

```bash
read -r -p '输入已安装管理脚本的 Commit SHA: ' manager_sha
workspace_manager="$HOME/.local/state/haxpower-platform/workspace-$manager_sha.py"
python3 -I "$workspace_manager" --version
python3 -I "$workspace_manager" status
```

宿主登记默认是 `~/.local/state/haxpower-platform/workspaces.json`，目录 `0700`、登记及锁 `0600`，归当前用户所有。文件通过同目录原子替换保存，所有管理操作用互斥锁串行化。原 DEMO journal 继续负责运行状态。登记只保存仓库、common Git directory、批准路径、SHA、兼容指纹、资源所有者、任务分支与基线。

新机器或首次登记须先取得真实宿主及站点身份、源码、合并验收和只读 facts 核验，固定原检出当前同一 SHA。将经核验的值传给 `init`。当前机器登记可用以下已有证据重验。相同身份重试是幂等的，已有未知或损坏登记须保留并报告。

```bash
python3 -I "$workspace_manager" init \
  --demo-sha c0e9fe5d67542d2d00d16fc99001f0418e800b1e \
  --demo-source 04940cde7810606800b462d1504c87e54a80df48b3359eba61bd6d6eddf3c7ec
```

## 创建和核对任务

在项目负责人授权新任务后运行。示例任务名和分支用于演示参数，请换成任务书批准的值。先核对任务书基线和远端 `main`。远端发生变化时，管理器提示重新核对，不改用其他 SHA。

```bash
demo=/home/h-goal/projects/HaxpowerPlatform
git -C "$demo" fetch origin
git -C "$demo" log -1 --oneline origin/main
read -r -p '输入任务书批准的 main SHA: ' task_base
python3 -I "$workspace_manager" create eng-next --branch codex/eng-next --base "$task_base"
cd /home/h-goal/projects/HaxpowerPlatform-worktrees/eng-next
python3 -I "$workspace_manager" check eng-next
git status -sb
code -n "$PWD"
```

在新 WSL VS Code 窗口打开 Codex 面板，新建独立会话，提交任务书及其路径、分支和基线。在终端运行 `pwd -P` 和上面的 `check` 验证实际路径、分支、基线和 HEAD。同一任务的审查或补充修复回到原窗口、worktree、分支、会话和 Draft PR。普通文档和源码任务可以直接编辑及运行轻量检查。

`list` 列出实际 Git worktree 及登记。若创建中断，先检查实际记录、分支、目标内容和登记。仅当同一个目标确为相同仓库、同名任务分支、HEAD 为已验证基线且目录完全干净时，可用原命令加 `--adopt` 补齐登记。只有分支残留、存在未知内容或身份有异时，保留现场并报告。

```bash
python3 -I "$workspace_manager" list
git -C "$demo" worktree list --porcelain
```

## 结束任务

仅在负责人批准后从目标 worktree 外运行。工具核对远端 main、合并记录或放弃授权、所有本地文件、归属容器与持久化资源。普通合并可通过祖先关系证明。Squash 或 rebase 合并使用 `--merged-pr <编号>` 向 GitHub 核对同仓库同分支的精确 Head 及已进入 main 的合并提交。明确放弃时用 `--abandon`，未合并的提交必须在对应远端分支完整保留。未确认的状态、未跟踪或忽略的内容、空的额外目录、`.runtime`、未推送的提交或残留 Docker 资源均会阻断。核验失败时先保存需要的文件，再按归属处理，保留本地与远端分支。若 Git 已移除 worktree 而登记写入中断，保留分支并重新运行相同退休命令来补齐登记。

```bash
cd /home/h-goal/projects
python3 -I "$workspace_manager" retire eng-next --confirm eng-next
```

## 使用长期 Local UAT

只在原路径通过其固定版本的脚本管理运行服务。

```bash
cd /home/h-goal/projects/HaxpowerPlatform
python3 dev/v1/v1.py demo status
python3 dev/v1/v1.py demo start
# 需要暂停服务时，在同一目录执行
python3 dev/v1/v1.py demo stop
```

服务在线时打开 [本地登录](http://haxpower-v1-demo.localhost:8102/login)。按 [安全打开当前代次账号 JSON](../dev/v1/README.md#选择账号并在本机查看密码) 在本机 VS Code 打开既有凭据，勿复制到聊天、截图或日志。可使用 `demo-all@example.invalid` 登录，并在同一浏览器会话访问 [三个查询接口](../dev/v1/README.md#登录后确认查询可用)。

日常备份按 [原 DEMO 备份与恢复手册](../dev/v1/README.md#备份和专项恢复) 执行。BASELINE 是原始期初证据，`backup` 为当前状态另存 SNAPSHOT 并短时停止业务服务。 `reset` 回到 BASELINE，`restore` 装载指定 SNAPSHOT，均替换当前站点数据和文件并要求专项授权、匹配版本、完整备份及明确确认。重建和中断恢复同样属于专项处置。发现归属、端口、指纹或 pending transition 报错时，保留原现场及脱敏错误，联系项目负责人；不要换标签、复制状态目录、删除未知卷或自行重建。

原目录禁止 `git pull`、切换开发分支或其他提交、源码编辑、`git clean -fdx`、`git reset --hard`。允许只读 Git 核对和正常 `git fetch origin` 更新共享 refs。固定版本仍运行 V1-17D 的原守卫。ENG-02A 的新 CLI 从任务 worktree 拒绝所有 DEMO 命令，空 Docker 主机也适用。Hosted CI 的测试入口在专有 Runner 上验证事件候选、Run ID/Attempt 和专用项目归属，使用独立 Docker 资源，然后按归属清理。

## 一次性开发环境和预览目标

在任务 worktree 中按 [本机复现 CI](../dev/v1/README.md#本机复现-ci) 选择唯一临时项目和空闲端口。使用 `preflight` 查验本机 Docker 及路径归属后启动。一次性环境使用其新凭据、Bench、DB、Redis 与网络。清理之前先复核项目标签、工作目录和挂载，仅使用同一项目的 `ci-clean`。现有 DEV 和历史实验资源归原任务处置。

开发代理及热更新只可访问本任务 worktree 所属的真实运行实例。在浏览器工程接入时用配置入口返回的 URL 和 Host，不接受自定义 Host 或跳转到其他站点。以本任务一次性环境为例：

```bash
HP_V1_PROJECT=haxpower-v1-ci-202612030201-1 HP_V1_WEB_PORT=8187 HP_V1_SOCKET_PORT=9187 \
  python3 dev/v1/v1.py preview-target --target http://127.0.0.1:8187
```

入口要求已登记任务、匹配配置及实际运行的归属 Web 容器，拒绝长期 DEMO 的站点、固定端口及其他 URL。浏览器代理、Cookie、CSRF 和热更新验证归 V1-18A。

## ENG-02B 规划交接

长期 Local UAT 持续使用已核实版本。ENG-02B 未交付前禁止自行升级或为尝试新版切换原 checkout。后续仅选择已合并到 main、具有匹配的完整工程证据且得到明确本机部署授权的版本。合并、Local UAT 部署和生产放行分别批准。

升级设计须先锁定操作并做一致备份，记录新旧 Commit、兼容指纹、环境身份与恢复点。保存业务数据、账号、历史库存和原始期初证据。普通升级保持 generation。原 BASELINE 和历史 SNAPSHOT 原样保留，兼容恢复检查点须关联历史证据。迁移失败进入阻断，恢复单独授权并以匹配的旧源码、数据库、配置和站点文件执行。首次接管先处理 V1-17D 管理脚本参与兼容指纹的事实，在真实隔离环境演练，禁止先改原检出、旧 manifest 或 journal source。任意上游版本升级、生产部署及正式灾难恢复留待各自授权。

继续保留 U01–U15 验收编号和原要求。本任务书未附逐条原文，ENG-02B 详细设计应由项目负责人补入原矩阵，逐项绑定真实隔离转换、失败阻断、受控恢复和真实部署专项证据。当前无可执行升级命令。

## ENG-02A 本机验收

固定前、固定后及任务改动后的三次本机核查中，`demo status` 为 READY，宿主 SHA 为 `c0e9fe5d67542d2d00d16fc99001f0418e800b1e`，宿主 fingerprint 为 `04940cde7810606800b462d1504c87e54a80df48b3359eba61bd6d6eddf3c7ec`，站点 fingerprint 为 `5c7e1067e231a68ad230c291c640755fc2003652928b9af3e2f194f0b799404e`。站点实测 Frappe/ERPNext 16.55.0，App 0.23.0。八个运行服务、三个卷和三个网络的身份、归属、挂载、端口和容器启动时间一致。无 pending transition。初次核查识别出原 checkout 所属的已停机普通 DEV、已停机的 ERPNext 实验项目以及部分仍运行的旧 CI 实验项目，均保留原状。

原 generation 为 `1ac3453daa0d43a1ad83d61eac78b159`。唯一 BASELINE 为 `c8b8865ef88a4e8c8b247c8df4c27bff`，归档大小 8,683,520 字节，SHA-256 为 `d225fc4d6acbf0afeefaadb670a8cab19e46a5dc31b9445adf0bd68d883980e3`，manifest 与归档成员匹配。未发现历史 SNAPSHOT。凭据通过原实现模式核查和本机私有前后等值比较。

业务 facts 前后完全相等，当前 959 条有效流水、958 个库存桶；期初 1,000 桶（含 44 个明确零桶），11 组提交。初始化证据记载 261 个规格和 550 个 SKU。业务摘要覆盖余额、流水、单据、在途、权限和独立对账证据，用于上述事实对照。账号、凭据验证材料及原始运行对照留在本机。

| 编号 | 状态 | 证据 |
| --- | --- | --- |
| W01 | PASS | 真实路径及 Git 根未改变。 |
| W02 | PASS | 同 SHA detached HEAD，宿主和站点兼容核验通过。 |
| W03 | PASS | 真实 Docker 容器、网络、卷、标签和挂载对照一致。 |
| W04 | PASS | 凭据私有对照一致，generation、BASELINE manifest 和归档一致。 |
| W05 | PASS | ENG-02A 独立 worktree 和分支已登记，已推送并创建 [Draft PR #45](https://github.com/LeonEleven/HaxpowerPlatform/pull/45)。 |
| W06 | PASS | 已在临时真实 Git 仓库实测任务修改不影响原源码指纹。本机修改后再次核对原指纹。 |
| W07 | PASS | 普通及优化模式拒绝空环境的任务 worktree DEMO 调用；原脚本真实 READY 核验通过。 |
| W08 | PASS | 在真实一次性 Docker 项目上以另一临时 Git 检出核对资源，同名项目被既有归属守卫拒绝。任务清理反向测试覆盖所有者标签和跨路径挂载。 |
| W09 | PASS | 实机运行独立临时项目 `haxpower-v1-ci-202612030201-1`。新装 Frappe/ERPNext 16.55.0 与 App 0.23.0，核验其独立数据库和数据库用户、Bench、两套 Redis、三个卷、三个网络及独立凭据。Web、Socket.IO 和错误 Host 冒烟通过。 |
| W10 | PASS | 拒绝长期 DEMO URL、别名及保留端口，实机接受临时项目的归属 Web `http://127.0.0.1:8187`，返回该项目 Host。浏览器接入归 V1-18A。 |
| W11 | PASS | 实机只读 facts 前后相等，以集合和摘要对照业务事实。 |
| W12 | PASS HTTP / PENDING-MANUAL 浏览器 | 实机 `/login` 与认证 RPC 均为 200。普通 `demo-all` 会话三接口均为 200，仓库返回 3，库存返回 1 行。浏览器重验由负责人完成。 |
| W13 | PASS | 管理器、私有登记、中文手册、架构决策及协作规则。 |
| W14 | PASS | 本机仅保留原长期 Local UAT。一次性站的容器、卷、网络和本地凭据均按归属清理。 |

本地开发测试 40 项、治理测试 43 项在普通和 Python -O 模式均通过。完整 PR 差异和实际合并候选树本地复验均为 L3。GitHub Actions 作业和 `v1-required-gate` 结果随 Draft PR 记录。
