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
  `orvix submit --scheduler "%ORVIX_SCHEDULER%" "%ECF_JOB%"`。Slurm 使用下述排队取消脚本。
  Local 和 Donau 直接使用 `orvix kill "%ECF_JOB%.info.yaml"`。takler 在每次 attempt 展开 `TAKLER_JOB`、
  继承的 scheduler 和该 job 对应的 `.info.yaml`。当前 takler 提供取消命令变量，
  引擎发起作业取消仍待上游入口。
- **ecFlow 历史 Slurm 载体**通过 `slsubmit6` 提交，使用 `slcancel4` 和本次作业的 `ECF_RID` 取消。
- **本地任务**省略载体或选择 `direct` 时直接执行 job，选择 `orvix` 时通过 ORVIX 的 local 后端提交。

目标调度器由 workload 的 `scheduler` 字段选择（`slurm` / `donau`），orvix 在提交时把
`#ORVIX` 指令改写为对应的 `#SBATCH` / `#DSUB`。生成阶段不执行提交，也不验证目标调度器可用性。

下级任务可继承提交和取消命令。队列、时限、内存和并行规模可以声明在 suite、
family 或 task 上。ecFlow 向 Slurm 提交时固定关闭自动重排，重试由 ecFlow 控制。
其他字段与回退规则见[作业资源描述](jobspec.md)。

## 串行和并行任务的排队取消

`set_runtime` 在 ecFlow + Orvix + Slurm 下默认配置 `ECF_KILL_CMD`，与节点数和脚本类型无关。
在加载新定义前，先按[部署说明](reconcile.md)检查 ecFlow 服务进程的执行环境。
标准构建根据任务最终继承的命令，将 `utils/orvix_ecflow_kill.sh` 写入输出目录。
ecFlow 通过 Bash 读取 Orvix TSV。确认原提交在排队期间被取消且仍为同一次 submitted 时才强制设为 aborted。
切换为 Local 时用 `set_runtime` 同时切换调度器和命令。自定义 `ECF_KILL_CMD` 仍可覆盖继承值。
仅通过底层 `WorkflowEngine` 保存定义时，TakFlow 不发布运行文件，默认沿用直接取消命令。
此时若显式调用 `set_reconciled_kill`，需自行发布该脚本并设置 `OUTPUT_REPO_BASE`。

排队取消与运行中的信号处理可以分别核对。先查看任务实际继承的 `ECF_JOB_CMD`、
`ORVIX_SCHEDULER` 和 `ECF_KILL_CMD`。标准的 Slurm 定义应直接调用 `orvix submit`，
取消命令则通过 Bash 读取当前尝试的 `.info.yaml`。再查看任务生成的 `.ecf` 和展开后的作业。
对照 `generation_manifest.json` 中该模板的 `job_lifecycles` 项，检查头尾来源、调用次数和调度器条件。
每次 Slurm 业务调用都应等待自己的子进程。并行作业需额外确认 MPI 退出。自定义头尾或未调用
`invoke_script()` 的作业可以继承排队取消命令，仍需自行处理运行中的信号。
详见[作业调用与信号处理](jobs.md)和[残留任务核验](reconcile.md)。
