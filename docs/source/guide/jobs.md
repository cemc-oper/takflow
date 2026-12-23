# 作业脚本生成

本章（3. 运行脚本）说明业务脚本、包装模板和 include 如何渲染为可执行作业。
模板与脚本的来源、覆盖顺序和组件筛选见[资源层、组件与 machine](resource-layers.md)，
作业资源指令见[4. 作业调度](jobspec.md)，job 阶段在完整构建中的位置见[标准构建](build.md)。

## 输入与产物

| 项 | 内容 |
|---|---|
| 输入 | 资源层中的包装模板（`jobs/**/*.sh.j2`）、业务脚本（`scripts/`）、include 片段、有效上下文 |
| 产物 | 输出根的 `jobs/` 目录，权限 0755 |
| 渲染环境 | 与配置产物相同：UTF-8/LF、StrictUndefined、`lstrip_blocks`、`trim_blocks`、`keep_trailing_newline` |
| 来源追踪 | shebang 后写 `# JOB <来源>`，ecFlow 作业另写 `# BUILD OUTPUT <输出根相对路径>` |

标准 Environment 只渲染最终有效模板，禁用组件不读模板正文。已启用的 ecFlow task 指向本地
jobs 目录时，完整 `build` 要求本轮已渲染相应 job；分步 `workflow generate` 可以消费已准备的输出。

## Bash 执行约定

ecFlow、Takler 和直接 Shell 模式的作业包装与 Shell 入口统一使用 Bash。模板可以写
`#!/usr/bin/env bash` 或 `#!/bin/bash`。未声明解释器时，生成器补上 Bash 入口。
`include_raw()`、内嵌脚本和当前作用域加载的配置必须兼容 Bash，片段可省略 shebang。
构建遇到其他解释器声明时，用 `GEN_BASH_REQUIRED` 指明出错文件。
依赖其他解释器的业务应设为 `external`，并为独立脚本设置执行权限，也可直接调用编译好的程序。

声明检查不会执行脚本。没有 shebang 的片段、应用自己写的 `source` 和部署端的外部 machine
文件仍需随应用验证。原生引擎展开之后对实际作业运行 `bash -n`，并在测试环境核对变量作用域和退出码。

## 业务脚本的两种调用方式

`script_invoke_mode` 决定业务正文如何进入作业：

- **external**：作业从输出目录执行脚本，由脚本的 shebang 选择解释器及其选项，父作业只保留调用行。
- **inline**：业务正文嵌入作业。ecFlow 中正文放在 `%nopp` 与 `%end` 之间，由父作业的解释器在子 Shell 中执行。

模板通过 helper 调用业务脚本：

```jinja
{{ invoke_script('scripts/check.sh', 'literal-argument') }}
{{ include_raw('scripts/lib/env.sh') }}
```

空字符串、空格、引号、`$(...)` 和 `%NAME%` 在原生 job 中保留原值和参数边界；参数写在 helper 调用内。
需要在父作业中设置环境或定义函数的片段用 `include_raw()` 或 `source` 导入。

### ecFlow 执行边界

普通 ecFlow 作业通过导出的环境变量向脚本提供业务输入。需要 ecFlow 展开的变量和 include
放在 `%nopp` 保护区外。两种模式生成的子 Shell 都以 `:` 开头，因此只有注释的占位任务也能正常返回。

两种模式都隔离业务的 `exit`、`cd`、变量、位置参数、Shell 选项和 trap。公共 head／tail 负责
init、complete 和 abort：业务返回 0 后继续执行下一步，业务返回 7 时父作业上报 abort 并以 7 退出。
业务脚本自行处理可恢复的错误，也需要自行等待和检查后台任务。

无需开展本次业务时，在业务脚本中执行 `exit 0`。external 结束外部脚本，inline 结束
`( … )` 子 Shell。两者都把控制权交还给父作业。后续业务调用依然会执行，需要一起跳过的
步骤应放在同一个业务脚本或条件中。模板只写一次公共 tail，不在父作业中用 `exit 0` 提前退出。

让 `invoke_script()` 独占一行。把它放在 `if` 条件或 `&&`、`||` 的条件位置
可能抑制脚本所依赖的 `set -e`。

#### Slurm 作业的信号处理

在 Linux 上通过 Orvix 提交到 Slurm 的串行和并行 ecFlow 作业，使用公共资源头、公共 head 和 tail
及 `invoke_script()` 时，TakFlow 默认启用独立进程组。无需在每个应用中重复声明。

```jinja
{{ render_orvix_resource_block(job_type="serial", time="05:00", requeue=false) }}
%include <common/head.h>
{{ invoke_script("scripts/prepare.sh") }}
%include <common/tail.h>
```

将整个 `ecflow/include` 目录加入 `ECF_INCLUDE`。ecFlow 按任务继承的
`ORVIX_SCHEDULER` 选择执行方式。Slurm 后台启动业务，登记子进程后用
`wait "$ecf_child" || exit "$?"` 取得这次调用的退出码。Local 和 Donau 在前台执行。
同一份作业的所有调用共用一套定义。移除旧模板中 `invoke_script()` 的 `process_group` 参数。

构建清单 `generation_manifest.json` 的 `job_lifecycles` 以生成的作业路径为键。
`mode`、`calls`、`carrier`、`scheduler` 和 `job_type` 描述实际渲染的调用和资源。
`header_layers` 记录头尾来源。`condition` 给出启用进程组管理的条件，未启用时查阅 `reason`。
覆盖公共头尾会产生告警和 `application-resources` 记录。动态选择头尾、使用其他 include 或
未调用脚本的模板由应用负责生命周期。公共头尾重复或顺序错误时，构建报告 `GEN_LIFECYCLE_CONFLICT`。

进程组管理需要 Bash、Linux procfs、支持小数秒的 `sleep` 和 GNU `timeout`。
父 Shell 仍等待业务结果。收到终止信号后，它向本次创建的本地进程组转发 TERM。
约 4 秒后仍有进程存活时发送 KILL，再观察约 2 秒。确认业务组退出并回收子进程后，
父 Shell 才上报 abort。清理和回调共用约 16 秒的预算，部署时需核对调度器的宽限期。
组身份无法确认、清理超时或回调失败时，应核对调度器终态和 ecFlow 的当前尝试。

脱离进程组的后台服务需要自行管理。Shell 和 Takler 工作流保留原有的调用方式。

#### MPI 作业的退出条件

资源头指定 `job_type="parallel"` 时，框架会额外核验 Slurm 作业内的 MPI 进程是否已经退出。
适用范围是单个 Slurm 作业运行一次由 Slurm 管理的 MPI 程序。收到 TERM 后，父 Shell 核对
作业号、重启次数和提交脚本路径。作业仍在 RUNNING 时，按整个作业号补发一次
`scancel --signal=TERM "$SLURM_JOB_ID"`。命令不指定 step，也不对整个作业补发 KILL。
整作业的强制清理由 Slurm 负责。原有资源布局和 MPI 启动命令不变。

本地启动器退出后，`squeue` 必须仍能看到 batch 且看不到运行中的业务。
失败时先用 `scontrol show config` 核对 `ProctrackType=proctrack/cgroup`，再用 `sacct`
确认本次 MPI 运行记录已有终态和结束时间，才允许上报 abort。仅跟踪进程组的
`proctrack/pgid` 可能在嵌套启动的 rank 仍在写文件时就报告结束。
跟踪方式不符、启动 MPI 前失败、记账过慢或查询失败时，脚本会暂缓回调。
应独立确认各节点上的业务进程全部退出，再核对调度器记录和当前尝试。成功分支允许直接跳过 MPI。
通过 SSH 自行启动的远程进程不受此判断保护。

作业保留本地启动器返回给 `wait` 的退出码。多个 rank 同时失败时，MPI 启动器可能汇总为不同的
非零值。排查时分别核对 rank 日志、`job failed: phase=running status=...` 和 Slurm 的
`ExitCode`。例如 SC1 的 Intel MPI 曾在另一个 rank 被终止后返回 255，该站点的记账显示 127:0。

#### ecFlow 重试

通过 ecFlow 提交到 Slurm 时，资源头固定关闭调度器重排。删除已有的 `requeue: true` 和
`REQUEUE=true` 声明，使用 `ECF_TRIES` 控制尝试总数。正常启动只调用一次 init。
若运行环境表明这是同一个 Slurm 作业的再次启动，公共头会在 init 和业务开始前退出。
串行启动无需查询 Slurm 策略或 ecFlow 的认证变量。

异常退出时先确认上一次业务已停止，再上报 abort。还有重试次数时，ecFlow 提交一个新 Job ID。
UI Kill 确认取消并成功上报后停在 aborted。若回调丢失，请使用[终态核验入口](reconcile.md)。

### takler 与 Shell 的调用

这两种后端的 `invoke_script()` 同样把 inline 业务放进独立的前台子 Shell。脚本 `exit 0` 后
父作业继续下一步；返回非零时调用保留原状态，父作业可用自己的 `set -e` 或错误处理收尾。
external 直接执行输出目录中的脚本，使用它自己的 shebang。

takler 会再用 Jinja 展开生成的 job 模板。helper 为 inline 正文保留一对 `{% raw %}` 和
`{% endraw %}`，使 Bash 的 `${#files[@]}` 及作为数据的 `{{ RUN_TAG }}` 在最终脚本中保持原文；
显式传入的字面参数也原样交给脚本。需要 takler 处理的变量和 include 放在业务调用外：

```jinja
{% raw %}
{% include "takler/include/env.sh" %}
{% endraw %}
{{ invoke_script("scripts/model/run.sh") }}
```

普通 `include_raw()` 片段在父 Shell 生效，其中保留的引擎表达式由 takler 展开。
业务正文中含有 raw 结束标记时，可调整片段边界或采用 external。

## 资源指令

作业头部的资源指令由 `takflow.jobs.headers` 提供：ORVIX 资源块与原生 Slurm 资源块。
直接使用 Jinja 的调用方可将 `RESOURCE_TEMPLATE_HELPERS` 注册到模板环境，并提供工作流配置。
这些 helper 与 `include_raw`、`invoke_script`、`include_machine` 一样，
是构建/渲染阶段注入的保留名称，应用贡献的模板上下文不能覆写，见[应用声明](application.md)。

指令的字段来源、回退顺序与载体差异见[作业资源描述](jobspec.md)和[资源载体](carriers.md)。

## 来源注释与 include 阶段

`invoke_script` 内联的非空业务正文有一对 `BEGIN script`／`END script`，`include_raw` 展开的
非空片段使用 `BEGIN include`／`END include`。ecFlow 在生成期实际展开的内容增加 `[build]`
阶段标签，Shell/takler 嵌入块不带该标签；外部 `invoke_script` 只保留调用行，不伪造嵌入正文来源。

模板直接写原生 `%include`，由 ecFlow 在作业创建时展开。构建期的嵌套 Jinja include 可用
`mark_build_include(body)` 显式标记。

完整的来源标签、公共 head/tail 和 machine 引用规则见[资源层](resource-layers.md)。

## 独立渲染

应用也可以在标准构建之外单独渲染作业：`takflow.jobs.render` 提供目录渲染、单文件渲染和
日志路径函数。独立渲染默认使用 `takflow vunknown` 文件头，可用
`takflow.build_info.build_info_scope(lines)` 指定文件头，退出作用域后恢复外层品牌。
接口清单见[作业渲染 API](../reference/jobs.rst)。
