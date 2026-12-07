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
  `orvix submit --scheduler "%ORVIX_SCHEDULER%" "%ECF_JOB%"`，取消命令为
  `orvix kill "%ECF_JOB%.info.yaml"`。takler 在每次 attempt 展开 `TAKLER_JOB`、
  继承的 scheduler 和该 job 对应的 `.info.yaml`。当前 takler 提供取消命令变量，
  引擎发起作业取消仍待上游入口。
- **ecFlow 历史 Slurm 载体**通过 `slsubmit6` 提交，使用 `slcancel4` 和本次作业的 `ECF_RID` 取消。
- **本地任务**省略载体或选择 `direct` 时直接执行 job，选择 `orvix` 时通过 ORVIX 的 local 后端提交。

目标调度器由 workload 的 `scheduler` 字段选择（`slurm` / `donau`），orvix 在提交时把
`#ORVIX` 指令改写为对应的 `#SBATCH` / `#DSUB`。生成阶段不执行提交，也不验证目标调度器可用性。

下级任务可继承提交和取消命令。队列、时限、内存、并行规模及 requeue 可以声明在 suite、
family 或 task 上，字段与回退规则见[作业资源描述](jobspec.md)。

## 迁移提交入口

模块重组后，应用和框架需要配套更新以下导入。

| 原入口 | 新入口 |
|---|---|
| `takflow.backends.runtime.set_runtime` | `takflow.jobs.submission.set_runtime`，按 workload 选择载体 |
| 各载体模块的 `set_runtime`、`set_orvix_runtime`、`set_slsubmit_runtime` | 已删除，没有迁入 `.orvix` 或 `.slsubmit6`；统一调用提交包根部的 `set_runtime` |
| `takflow.backends.runtime` 的 `common_setting`、`script_cmd_value`、`script_cmd_var_name` | `takflow.flow.backend` |
| `takflow.backends.runtime.set_scheduling` | `takflow.flow.scheduling.set_scheduling` |
| `takflow.backends.runtime` 的 `set_resource_variables`、`ecflow_resource_variables` | `takflow.jobs.submission.variables` |
| `takflow.backends.runtime`、`takflow.toolkit.util` 和 `takflow.toolkit` 的 `shell_job` | `takflow.jobs.submission.direct.shell_job` |
| `takflow.backends.runtime.orvix.orvix_job` | `takflow.jobs.submission.orvix.orvix_job` |
| `takflow.backends.runtime.slsubmit` 的 `slsubmit6_serial_job`、`slsubmit6_parallel_job` | `takflow.jobs.submission.slsubmit6` |
| `takflow.backends.runtime.orvix` 的 `to_orvix_directives`、`render_resource_block`、`MARKER` | `takflow.jobspec` |
