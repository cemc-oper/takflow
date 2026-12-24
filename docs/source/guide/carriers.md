# 资源载体与调度器对接

本章（4. 作业调度）的第二篇：作业资源编译成指令之后，由谁把作业提交到调度器、如何取消。
资源字段本身见[作业资源描述](jobspec.md)，节点树与 definition 见[工作流后端](backends.md)。

**工作流后端与资源载体是正交维度。** `orvix` 和 `slsubmit6` 只负责作业资源、提交和终止命令，
不创建 suite/节点树，也不是 `WorkflowBackend`。

## 选择载体

在 slurm workload 下，任务资源通过 `submit_carrier` 决定如何抵达调度器。suite 构建时调用一次
`set_runtime` 即可（对应 toyflow `flow.py` 的 `setup()`）：

```python
from takflow.jobs.submission import set_runtime
from takflow.jobs.submission.variables import set_resource_variables

set_runtime(suite, config.workload, engine=engine)
set_resource_variables(task, tr)
```

| Carrier | 生成内容 | 适用场景 |
|---------|----------|----------|
| `orvix` | `#ORVIX key=value` 指令 + `orvix submit` | MCV、GFS 及其两个 oper 扩展、TYM ecFlow 和 Shell 的 Slurm 调度默认值 |
| `slsubmit6` | `%QUEUE%` / `%NODES%` / `%WCKEY%` 变量 + `slsubmit6` | GFS 和 TYM 的显式历史 ecFlow 配置，`meso-post` 默认 |

ecFlow 的两种载体使用相同的 `TaskResource` 输入。takler 的调度任务使用 `orvix`，
配置 `slsubmit6` 会在构建定义前报错。

## 提交与取消命令

- **ORVIX** 从节点继承 `ORVIX_SCHEDULER`。ecFlow 提交命令为
  `orvix submit --scheduler "%ORVIX_SCHEDULER%" "%ECF_JOB%"`。Slurm 和 Donau 共用排队取消脚本。
  Local 直接使用 `orvix kill "%ECF_JOB%.info.yaml"`。takler 在每次 attempt 展开 `TAKLER_JOB`、
  继承的 scheduler 和该 job 对应的 `.info.yaml`。当前 takler 提供取消命令变量，
  引擎发起作业取消仍待上游入口。
- **ecFlow 历史 Slurm 载体**通过 `slsubmit6` 提交，使用 `slcancel4` 和本次作业的 `ECF_RID` 取消。
- **本地任务**省略载体或选择 `direct` 时直接执行 job，选择 `orvix` 时通过 ORVIX 的 local 后端提交。

## 同一个 ecFlow 定义混用队列与 Local

标准构建用 `set_runtime` 设置 suite 的提交命令、取消命令和默认调度器。
队列的默认值来自 `workload.scheduler`，可选 `slurm` 或 `donau`。使用 Orvix 的
Shell workload 默认选 `local`。只切换调度器时，在 family 或 task 上设置
`ORVIX_SCHEDULER` 即可。下面的两个任务可以共用同一个 `shared.ecf`。

```python
set_runtime(suite, config.workload, engine)
suite.add_family("batch").add_task("shared")
host = suite.add_family("host")
host.add_variable("ORVIX_SCHEDULER", "local")
host.add_task("shared")
```

将两个任务的 `ECF_FILES` 指向能找到该文件的目录，或用相同的 `ECF_SCRIPT_CMD` 读取它。
ecFlow 创建 job 时展开当前继承值。以 Slurm 为模板默认值的 `.ecf` 中会看到
`#ORVIX scheduler=%ORVIX_SCHEDULER:slurm%`。核对实际 job 时，资源头、提交命令的
`--scheduler` 和公共脚本中的 `ecf_backend` 应一致。

| 当前任务的值 | 提交结果 | 标准构建的 UI Kill 路径 |
| --- | --- | --- |
| `slurm` | Orvix 生成 `#SBATCH` 指令，关闭自动重排 | Bash 脚本核验排队取消 |
| `donau` | Orvix 生成 `#DSUB` 指令 | Bash 脚本核验排队取消 |
| `local` | Orvix 在本机运行 | 直接执行 `orvix kill` |

`QUEUE` 只选队列。项目、账户、应用名、资源布局和业务启动命令仍需适配站点。
框架不会将调用 Slurm 命令的业务脚本转换成 Donau 或 Local 程序。
切换调度器前等原尝试结束。Kill 时 ecFlow 会再次展开节点变量，Orvix 用原
`.info.yaml` 定位实际作业。若在 submitted 或 active 期间改动变量，可能选错补报路径。
资源继承与模板回退见[作业资源描述](jobspec.md)。

## 串行和并行任务的排队取消

标准构建的 `ECF_KILL_CMD` 用一条 Shell `case` 按上表分流。遇到未知值返回 2。
只要有任务继承这条命令，就会发布 `utils/orvix_ecflow_kill.sh`，即使当前默认选 Local 或 Donau。
Slurm 和 Donau 都通过 `--scheduler` 传入当前任务的调度器。脚本调用一次 `orvix kill`，
核对返回的作业状态和调度器。只有能证明原作业已取消、从未启动，且 ecFlow 仍为原尝试的
`submitted` 时才设为 `aborted`。Donau 的未启动证明目前限于有完整记录的单任务作业。
[排队取消与残留核验](reconcile.md)说明服务端环境要求、判断依据和需要人工处理的情况。

自定义 `ECF_KILL_CMD` 仍可覆盖继承值。
仅通过底层 `WorkflowEngine` 保存定义时，TakFlow 不发布运行文件，默认沿用直接取消命令。
此时若显式调用 `set_reconciled_kill`，需自行发布该脚本并设置 `OUTPUT_REPO_BASE`。

排队取消与运行中的信号处理可以分别核对。先检查任务继承的三个变量，再检查
`generation_manifest.json` 中该模板的 `job_lifecycles`。公共头尾托管的每次业务调用
都单独等待子进程。Slurm 并行作业额外确认 MPI 退出。自有头尾或未调用
`invoke_script()` 的作业可以继承取消命令，运行中的收尾仍由应用负责。
详见[作业调用与信号处理](jobs.md)和[残留任务核验](reconcile.md)。
