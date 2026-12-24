# 取消排队作业与核验残留任务

## UI Kill

标准 ecFlow + Orvix 定义按[当前任务的调度器](carriers.md)选择取消命令。
先从本次 `.info.yaml` 确认调度器和实际作业号。请求受理时作业可能仍在清理，连续点击不能补发丢失的回调。

### Slurm 和 Donau

对[通过 Orvix 提交到队列的串行与并行作业](carriers.md)，ecFlow 服务进程默认从生成目录运行
`utils/orvix_ecflow_kill.sh`，提交仍使用原有的 `orvix submit`。
更新后请重新构建并加载定义。保留原提交用户的私有运行目录和对应的
`%ECF_JOB%.info.yaml`，使用标准的 `/suite/.../task.jobN.info.yaml` 路径。

服务端需要 Linux、Bash、flock、stat、timeout、sleep、ecflow_client 和支持
`orvix status --format tsv` 的 Orvix。Orvix 需能使用目标调度器客户端并读取原作业历史。
服务用户需有权在对应任务上执行 force。
取消脚本无需安装 TakFlow、Python 或 jq，无需打开 job 文件，也不读取回调密码。
发布前可在服务用户环境中核对脚本参数并检查一个已知作业的状态。

```bash
bash "$OUTPUT_REPO_BASE/utils/orvix_ecflow_kill.sh" --help
orvix status --format tsv "$INFO"
```

TSV 依次为作业号、调度器、状态、是否终止、是否启动过。脚本在提交记录上取非阻塞锁，
持锁后调用一次 `orvix kill`。取消失败立即退出。成功后最多用约 12 秒重查状态，不会再次取消。
返回的调度器必须与定义传入的值一致，作业号和提交记录不得在查询中改变。

| 状态证据 | 对 ecFlow 的操作 |
| --- | --- |
| `CANCELLED / true / false` | 继续核对同一次提交 |
| `started=true`，或已完成、失败、超时 | 由作业脚本负责回调，Kill 不改状态 |
| 取消后启动记录仍为 `null`、信息不一致或查询失败 | 保留原状态并核查 Kill 输出 |

Donau 只有在提交身份一致、作业从初始等待直接转为用户取消、未执行且仅有一个失败任务时，
才能确认作业从未启动。
若 SC5 在取消后短暂显示节点计数为 1、执行节点列表为空，Orvix 会额外核对该任务的历史。
仅有任务零的记录、发生过调度下发或重试、存在多笔失败任务时，无法证明从未启动。
Slurm 对重排后再次等待的历史作业也要核对是否曾运行过。`started=false` 与
`PENDING` 同时出现只说明查询当时尚未启动，不能据此补报。

脚本用一次 `--query trigger` 共同核对尝试序号和 `submitted` 状态。命中时只对该任务调用一次
`--force=aborted`。两次请求之间仍可能发生人为重排，处理期间不要手动重置或替换同一路径的任务。
UI 请求返回只表示服务器已接收请求。可以在 UI 读取 Kill 输出，或在对应服务器上执行
`ecflow_client --file=/suite/family/task kill`。记录中的 `phase=cancelling` 表示正在取消，
`phase=waiting` 表示等待记账。`decision=applied` 表示 force 命令成功，`skip` 表示无需改状态或另一个请求正在处理。
`review` 或 `failed` 时检查服务日志、调度记录和最新任务状态。Slurm 作业丢失回调时可用下方的独立工具。

**排队取消后的 user 记录**　ecFlow 5.10 和 5.12 在对 submitted 任务执行 force 时会登记一条
[用户操作产生的 zombie](https://ecflow.readthedocs.io/en/latest/tutorial/advanced_topics/introducing-zombies.html)。
若来源为 `action(force)`、没有 PID、调用数为 0，并且调度记录确认作业未启动，
这条记录只说明发生了强制状态变更。Kill 脚本不会按任务路径删除记录，以免误删其他尝试的证据。
若出现子命令调用或发现已分配节点，请重新核对作业号、尝试序号和调度记录。

### 运行中终止和残留状态

Local 直接调用 `orvix kill "%ECF_JOB%.info.yaml"`，不会自动 force。公共 Bash 包装捕获信号后，
先清理本机业务组再回调。SC5 的 Donau 在取消和墙钟超时时可收到 INT，个别超时还会收到 TERM。
Local 取消时收到 TERM。其他站点能否回调取决于实际收到的信号和可用的清理时间。

| 现象 | 核查办法 |
| --- | --- |
| Donau 原始状态为 FAILED | 用 `orvix status --format json "$INFO"` 对照 `raw_state` 与 `state`。明确的用户取消为 CANCELLED，墙钟超时为 TIMEOUT，普通失败仍为 FAILED。 |
| Donau 排队取消后仍为 submitted | 查看 Kill 记录，核对 Orvix 版本、原作业号、用户、提交时间和调度历史。旧提交缺少身份字段或历史不完整时，脚本不能确认从未启动。 |
| 作业离队，ecFlow 仍为 active | 查原始日志、回调记录、各节点的进程及文件占用。Donau 的 `ECF_RID` 是包装脚本 PID，查询调度器请用 `.info.yaml` 中的作业号。 |
| Local 进程结束后 Orvix 显示 COMPLETED | 查提交主机、原 PID、业务退出码和 ecFlow 服务端事件。报错和取消也可能显示 COMPLETED。 |

**需要人工处理时**，先阻止同一路径并发重置或再次提交。确认当前任务路径和 `ECF_TRYNO`
仍对应原作业，核对是否收到过 init、abort 或 complete。排队作业还要有从未启动的独立证据。
确认已取消或异常结束、原业务全部停止且仍须修正状态后，由值班人员按站点流程将该次任务设为 aborted，
随后检查是否有重试。尝试已变化、已到终态或证据不足时保留现状。
下方独立核验工具仅适用于 Slurm，不能用于 Donau 或 Local。

## Slurm 作业已离队，任务仍为 active 或 submitted

先对照 ecFlow 服务端的当前状态、`ECF_TRYNO`、`ECF_RID`、原作业的 Kill 输出和 Slurm 记录。
当尝试序号或作业号已经变化时，停止处理旧请求。若有多次 Kill，`attempt-locked` 表示已有请求持锁，
可查看同一尝试的后续记录。

| 现场情况 | 操作 |
| --- | --- |
| 主作业已记 TIMEOUT 或 PREEMPTED，队列仍为 COMPLETING 或 batch 未结束 | 等待清理。主作业结束时间可能早于 batch 和 MPI 退出。 |
| 作业已启动，随后被 SIGKILL，或日志出现 `ecFlow abort deferred`、`ecFlow abort failed` | 先查各节点的旧业务及文件占用。确认完全停止后，用下方命令只读核验。 |
| complete 结果不明，或服务端已是 complete、aborted | 先查服务端事件和最新状态。已收到 complete 时不要追加 abort。 |
| Kill 失败或 `started=null` | 查原作业是否仍在队列，核实提交与分配记录。证据不足时保留原状态，避免按任务路径强制修改。 |

## 独立人工核验

本节适用于 Orvix 生成的 Linux Slurm 作业。由原提交用户对一次已知提交进行核验。
人工工具需要下列额外文件和运行环境。UI Kill 路径不会调用它。

**并行作业须先确认所有节点上的业务进程已退出。** 工具只核验调度器记录和原尝试身份，
无法发现脱离 Slurm 的进程。只跟踪进程组的集群上，嵌套启动的 rank 可能在记账结束后仍持有文件。
查看 [MPI 作业退出条件](jobs.md)，必要时请站点确认各节点的进程和输出文件占用。
若无法排除仍有写入，或同一作业号正在等待重启，保留现场，暂不使用 `--apply`。

提交时保留任务绝对路径、原始 `ECF_JOB` 绝对路径、Slurm 集群名和作业号、ecFlow 主机和端口。登录环境要能访问同一台 ecFlow 服务，并能执行 `scontrol`、`squeue`、`sacct` 和 `ecflow_client`。安装 TakFlow 后可直接使用入口。在只有 Python 3.6+ 和 PyYAML 的 Linux 登录节点，也可单独部署原包内的 `takflow/jobs/reconcile.py`，以 `python3 reconcile.py` 调用。

以下命令在 Bash 中运行。将变量设为本次提交时保存的值。审计文件请放在本用户的私有目录中。

```bash
umask 077
target=(--cluster "$CLUSTER" --job-id "$JOB_ID" --job "$ORIGINAL_JOB"
        --host "$SERVER_HOST" --port "$SERVER_PORT" --task "$TASK_PATH")

# 默认只读，输出一行 JSON
takflow-reconcile "${target[@]}"
# 确认旧业务已停止、目标和原因无误后执行。此命令会重新核验调度记录及原尝试
takflow-reconcile "${target[@]}" --apply >> "$PRIVATE_DIR/reconcile.jsonl"
```

入口按次运行。值班人员或已有的作业终态处理程序可用提交时保存的六个参数只读核验。
若处理程序不能独立确认所有节点上的业务已停止，需由值班人员确认后补报。
不要放在 `ECF_KILL_CMD`、作业自身或仍处于清理过程的 epilog 中。本工具不创建后台服务，不自动扫描其他任务，不申请新的 Slurm 作业。原任务剩余的 ecFlow 重试次数仍然生效。

| decision | 退出码 | 后续处理 |
| --- | --- | --- |
| `eligible` | 0 | 只读核验通过。确认旧业务已停止且需要补报，再对同一组参数使用 `--apply` |
| `applied` | 0 | 原身份的 abort 已生效。查看 `after`，区分 aborted 和已进入新尝试 |
| `skip` | 0 | 任务已不处于本次待补报状态，停止处理 |
| `wait` | 2 | 仍在队列、记账变化、查询不可用或其他进程持锁，稍后重新只读核验 |
| `review` | 3 | 身份不符、无法证明从未启动、正常结束或证据不可信，人工复核 |
| `failed` | 4 | 回调结果无法确认，先复查服务记录和最新任务状态 |

## 补报条件

- 从 `ECF_JOB.info.yaml` 核对原用户、集群、作业号和原始及生成脚本路径。比对两个脚本中公共 head 的静态身份字段。仅解析文本，不执行任一脚本。要求 `ECF_JOB` 使用标准的任务路径加 `.jobN` 形式。
- 仅处理本用户拥有的普通文件，拒绝链接和外部可写的文件。在 ecFlow 服务启动前就应准备本用户独占的目录，例如权限为 0700 的运行根目录，并使用 `umask 077`。不要将作业脚本或原始记录附在报告中。
- 比对 `sacct -D` 的用户名、集群、作业名、提交时间和工作目录。两次查询间隔两秒，要求作业已离队、主作业异常终止、所有已登记 step 结束。对 `active` 还要求对应 batch 异常终止，RID 等于作业号。对 `submitted` 要求 RID 为空，取消时未分配节点、运行时长为零且没有任何 step。只有 `Start` 时间不能证明作业已开始。
- 应用时独占锁定原作业文件，再次检查文件、服务状态、尝试序号、RID、原路径和身份。仅在内存中比较服务端当前尝试和原作业的认证值，子命令使用原作业环境调用一次 `ecflow_client --abort=slurm-原因`。命令行和审计 JSON 不包含认证值。凭据不符时不回调。
- 新构建的 Slurm 作业已禁用自动重排。核对历史作业时，同一作业重排可能产生多条主记录。只接受先前记录为 REQUEUED 或 PREEMPTED、前后两次运行的时间顺序以及控制器记录的最新提交时间均相符、上次所有 step 在下次启动前已结束、所有已启动实例的 batch 都已终止的连续记录。最后一条必须已异常结束。若取消发生在等待重新启动时，还要确认最后一条没有获得节点。对重排和 PREEMPTED，另从控制器核对重启次数、属主、作业号、作业名、原提交脚本和终态。控制器已清除记录时停止补报。
- 锁用于防止本工具的多个实例并发补报。Slurm、ecFlow 和文件系统没有共同事务。最终由 ecFlow 校验子命令身份。通信中断时先检查状态，避免反复写入。重排中、记录不连续、已换尝试或无法核对时保留现场复核。

新版本只支持上述可核验的提交记录。缺少集群、原始文件、工作目录或访问权限的历史作业可能需要人工处理。不要通过放宽权限、执行旧脚本或强制改变任务状态来绕过核验。
