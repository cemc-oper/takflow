# 核验并补报 ecFlow 作业终态

当 ecFlow 仍显示 `active` 或 `submitted`，但 Slurm 作业可能已经结束时，由原提交用户在可信登录节点对**一次已知的提交**运行 `takflow-reconcile`。适用于 Orvix 生成的 Linux 串行 Slurm 作业。典型场景包括排队取消、init 后直接 SIGKILL、墙钟到期时来不及回调。UI Kill 继续只调用 `orvix kill`。

## 运行方式

提交时保留任务绝对路径、原始 `ECF_JOB` 绝对路径、Slurm 集群名和作业号、ecFlow 主机和端口。登录环境要能访问同一台 ecFlow 服务，并能执行 `scontrol`、`squeue`、`sacct` 和 `ecflow_client`。安装 TakFlow 后可直接使用入口。在只有 Python 3.6+ 和 PyYAML 的 Linux 登录节点，也可单独部署原包内的 `takflow/jobs/reconcile.py`，以 `python3 reconcile.py` 调用。

以下命令在 Bash 中运行。将变量设为本次提交时保存的值。审计文件请放在本用户的私有目录中。

```bash
umask 077
target=(--cluster "$CLUSTER" --job-id "$JOB_ID" --job "$ORIGINAL_JOB"
        --host "$SERVER_HOST" --port "$SERVER_PORT" --task "$TASK_PATH")

# 默认只读，输出一行 JSON
takflow-reconcile "${target[@]}"
# 确认目标和原因后执行。此命令会重新核验全部条件
takflow-reconcile "${target[@]}" --apply >> "$PRIVATE_DIR/reconcile.jsonl"
```

入口按次运行。可由值班人员调用，也可由已有的作业终态处理程序用提交时保存的六个参数调用。不要放在 `ECF_KILL_CMD`、作业自身或仍处于清理过程的 epilog 中。本工具不创建后台服务，不自动扫描其他任务，不申请新的 Slurm 作业。原任务剩余的 ecFlow 重试次数仍然生效。

| decision | 退出码 | 后续处理 |
| --- | --- | --- |
| `eligible` | 0 | 只读核验通过。需要补报时对同一组参数使用 `--apply` |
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
- 同一作业重排会产生多条主记录。只接受先前记录为 REQUEUED 或 PREEMPTED、前后两次运行的时间顺序以及控制器记录的最新提交时间均相符、上次所有 step 在下次启动前已结束、所有已启动实例的 batch 都已终止的连续记录。最后一条必须已异常结束。若取消发生在等待重新启动时，还要确认最后一条没有获得节点。对重排和 PREEMPTED，另从控制器核对重启次数、属主、作业号、作业名、原提交脚本和终态。控制器已清除记录时停止补报。
- 锁用于防止本工具的多个实例并发补报。Slurm、ecFlow 和文件系统没有共同事务。最终由 ecFlow 校验子命令身份。通信中断时先检查状态，避免反复写入。重排中、记录不连续、已换尝试或无法核对时保留现场复核。

新版本只支持上述可核验的提交记录。缺少集群、原始文件、工作目录或访问权限的历史作业可能需要人工处理。不要通过放宽权限、执行旧脚本或强制改变任务状态来绕过核验。
