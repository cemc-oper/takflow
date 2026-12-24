# 输出项目包：布局、清单与交付

本章（5. 项目包）把前四章的产物收拢成一个可检查、可交付、可部署的输出目录。
本页说明这个目录里有什么、每类产物的角色与权限、成功清单记录什么，以及交付边界；
生成顺序见[标准构建](build.md)，命令入口见[标准命令契约](cli.md)，检查项见[产物检查](generation-checks.md)。

## 目录布局

标准构建的输出根由 `prepare()` 固定，`BuildPaths` 提供下列位置：

```text
<output_root>/
├── config/
│   ├── config.h 或 config.sh      运行配置，0644（见 1. 用户配置）
│   └── credential.sh              可选凭证，0600
├── jobs/                          渲染后的作业脚本，0755（见 3. 运行脚本）
├── scripts/                       复制的业务脚本（external 模式在运行期执行）
├── utils/                         日志、运行辅助函数和按需发布的取消脚本
├── ecflow/include/                ecFlow 公共头尾、框架私有资源与站点 include
├── takler/include/                takler 头尾 include（takler 模式）
├── machine/<name>/                所选站点片段，或登记为外部引用
├── <workflow>.def                 ecFlow definition，0644
├── <workflow>.json                takler definition（schema_version=1）
├── run_workflow.sh                Shell 顺序 runner，0755
└── generation_manifest.json       完整构建成功后才原子发布，0644
```

实际包含哪些子树由模式、组件选择和资源层声明决定：definition 模式只生成 `.def` 或 `.json`
之一，Shell 模式固定 `run_workflow.sh` 且拒绝 definition `output` 参数；禁用的组件不复制、不渲染。
`ResourceEntry` 的默认映射是 `scripts`、`ecflow/include`、`takler/include`、`utils`，
应用可声明其他目录或单文件映射，见[资源层](resource-layers.md)。

## 产物角色

清单中每个 `BuildArtifact` 记录路径、角色、负责阶段、来源类别、模式、sha256、来源与可变/敏感标记：

| 类别 | 含义 | 典型例子 |
|---|---|---|
| `generated` | 本轮由模板或后端写出 | 运行配置、作业、definition、runner |
| `copied` | 本轮从资源层复制 | 业务脚本、include、machine 片段 |
| `reference` | 只登记引用，不复制 | 显式外部 `machine_dir` 的片段 |

`copied` 说明文件由资源阶段复制。普通 include、脚本和取消命令按清单核对权限与摘要。
选定的 machine 文件标为 `mutable`，可在构建后调整。外部 `reference` 的摘要只反映构建时的内容。
凭证等敏感产物只登记角色、路径与权限，不记录正文或 sha256。

权限规则：显式 `executable=True` 的文件 0755，普通文件 0644，目录 0755；覆盖已有文件同样设置
精确权限，不受 umask 影响。生成的 JSON 等原生格式不插入注释品牌头，品牌信息由保存阶段写出。

## 成功清单

`generation_manifest.json`（`schema_version=1`）只在**完整构建成功**后发布：先写同目录临时文件，
flush + fsync 后用 `os.replace` 原子替换。分步生成、失败构建都不发布完整清单；进入第一个改写
阶段前会撤下旧清单，避免旧清单被误读为本轮成功。

清单包含本轮结果、包/解释器/jobspec 与 pin 版本、实际库模块摘要、资源层和产物来源。
`config_fingerprint.scope=public-generation-options` 只摘要模式、流程名、脚本模式和组件等公开选项，
不摘要整份原始配置、变量值或凭证；它不代表完整科学配置身份，科学变化需通过实际产物和消费者对照审查。

## 升级和回退 ecFlow 作业

1. **调整模板。** 作业包装、内嵌脚本和当前作用域加载的片段使用 Bash。其他解释器的程序用
   `external` 独立执行。用一次公共 head、若干独占一行的 `invoke_script()` 和一次公共 tail。
   删除 `process_group` 参数及手工拼接的启动、等待和重排片段。跳过某步时在该步业务脚本中
   `exit 0`，父作业会继续执行后面的调用。见[脚本生成](jobs.md)。
2. **检查重试设置。** 对 ecFlow 的 Slurm 作业移除请求自动重排的配置，核对任务继承的
   `ECF_TRIES`。确认提交脚本只有一条 `#SBATCH --no-requeue`。运行中的业务由作业回调。
   在 ecFlow 服务用户环境检查[排队取消所需的 Orvix 与 Bash](reconcile.md)。
   先在目标架构安装具备对应调度器启动历史查询能力的 Orvix。用同一版本的 `submit` 和 `status`
   检查一次新的测试提交。只看到五列 TSV 无法证明旧版支持判断 Donau 排队取消。
3. **重新构建。** 用干净源码打包框架和应用，避免旧 `build/lib` 把已删除的文件带入 wheel。
   在空目录完整构建。按目录发布 `ecflow/include`，保留公共 `common/head.h`、`common/tail.h`
   和私有 `takflow/group.h`、`takflow/mpi.h`。新版已移除 `attempt.h` 和三个 `end-*.h`。
   在旧目录上重建可能留下旧文件，清单校验只覆盖本轮登记的文件。
4. **检查来源。** 查看 `generation_manifest.json` 的 `job_lifecycles`。使用公共头尾和 Orvix
   的业务调用应有两项来源均为 `takflow` 的 `header_layers`，且 `condition` 从
   `ORVIX_SCHEDULER=slurm` 变为 `always`。若为 `null`，根据 `reason` 检查调用和来源，
   特别留意应用层未跟踪的同名头尾。有意覆盖的应用应验证自己的运行中终止处理。
5. **检查后切换。** 在有原生 ecFlow 绑定的环境中，将 `OUTPUT_REPO_BASE` 指向本轮输出，
   `TASK_PATH` 设为任务绝对路径。对实际使用的队列与 Local 各选代表任务，覆盖串行及并行类型。

```bash
takflow check --manifest "$OUTPUT_REPO_BASE/generation_manifest.json" \
  --integrity --parse-definition --expand "$TASK_PATH"
```

对照[调度器选择](carriers.md)，检查展开的资源头、提交和取消命令。使用默认取消命令时
确认 `utils/orvix_ecflow_kill.sh` 与定义配套。标准定义对 `slurm` 和 `donau` 都传入
`--scheduler "%ORVIX_SCHEDULER%"`，Local 直接取消。即使默认选 Local，也要保留工具。
应用还需验证本机和计算节点上的 Bash、Linux procfs、GNU timeout 及支持小数秒的 sleep。

切换时让已有尝试继续使用原目录和原调度器，保留原始 job、提交记录和日志。将定义、配置、作业、
完整 include、业务脚本和 `utils/` 作为一套交付，核对定义中的实际路径后再加载。
**兼容已有定义。** 新脚本对未传 `--scheduler` 的旧调用按 Slurm 处理。
旧定义中直接调用 `orvix kill` 的 Donau 任务仍需人工处理排队残留。新定义配旧脚本会因
不识别参数而取消失败。旧 Orvix 对 Donau 可能返回 `started=null`，超时仍可能显示 FAILED。
验证升级时，用可控的排队作业确认一次 Kill 后出现 `decision=applied`，再检查一次运行中
Kill 仅由作业回调。测试期间保持该任务的尝试序号和调度器不变。

需要回退时恢复上一套完整目录、对应定义和匹配的运行工具。单独替换头尾可能使旧作业引用
已移除的片段。核验尚未结束的尝试时，使用[该次提交的原始记录](reconcile.md)。

## 交付边界

输出包是**生成期的终点**，不是运行证明：

- 生成与检查不执行 machine 片段、业务程序、引擎 load、调度提交或科学产品验收。
- `project_base_dir`、`run_base_dir` 和外部 machine 等目标端路径不做本机 resolve/exists。
- 使用同一个逻辑/物理输出根；移动产物后引用是否仍有效不在承诺范围内。
- 清单不是引擎 definition manifest，也不是引擎 job 创建、实际提交、HPC 或产品合格证明。
- 输出目录中的陈旧文件不进入本轮结果；关闭某个领域功能不承诺自动清扫旧产物。

交付到目标环境后，由 Shell/ecFlow/takler、orvix、调度器和业务程序分别承担运行职责，
运行期验收条件见各应用自己的教程（例如 {ref}`MCV S1 <mcv-s1-reference>`）。
要核对已交付文件、解析定义或隔离展开原生 job，可另行运行[独立产物检查](generation-checks.md)。
