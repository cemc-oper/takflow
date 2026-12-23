# 标准构建、分步生成与成功清单

本章（5. 项目包）说明产物如何被组织成一次完整构建。`takflow.build` 消费
[Application.prepare](application.md) 的同一有效上下文，不重新读取配置；完整构建和分步调用共享阶段实现。
本页聚焦阶段编排、调用结果、失败恢复与成功清单，不执行 machine、业务程序、引擎 load 或调度提交。

各阶段产物的具体规则归属对应章节：配置与凭证见[配置产物](config-output.md)，
作业脚本见[作业脚本生成](jobs.md)，输出目录布局与交付边界见[输出项目包](project-layout.md)。
公共 CLI 见[标准命令契约](cli.md)。资源层选择见[资源层、组件与 machine](resource-layers.md)；旧 Python 入口的替代位置见[公共 API 与兼容策略](public-api.md)。

## 调用和结果

```python
from takflow.build import build, run_stage, BuildError

with application.prepare("config.yaml", output_repo_base="build") as context:
    try:
        result = build(context)
    except BuildError as error:
        safe_report = error.result.as_dict()
        original_exception = error.original
        raise
```

`build(context, *, credential_file=None, before_save=None, after_save=None)` 返回 `BuildResult`。
`run_stage(context, stage, *, credential_file=None, before_save=None, after_save=None)` 返回相同类型，
只运行所选阶段，不隐式补跑前置阶段，不发布完整成功清单。必须在 prepare 的作用域内使用。
prepare 的加载/校验失败继续使用配置校验异常；这时尚未开始写出，不虚构本轮阶段产物。

阶段顺序为 `resource → config → credential → job → workflow → report`。
分步调用检查相同前置条件；例如 job 要求运行配置及所选脚本已准备。
每次调用只登记自己的写出，已有前置文件不会因为存在就变成本轮产物。
多个步骤成功也不会自动升级为完整成功，需要显式完整 build 才发布清单。

| 结果字段 | 契约 |
|---|---|
| scope / complete / build_id | full或stage、本轮是否完整成功、本轮调用身份 |
| mode / output_root / workflow_output | 有效模式、绝对输出根、definition或runner位置 |
| stages: list[StageResult] | name/status/reason/skipped_outputs；passed、failed、skipped、not_run |
| artifacts: list[BuildArtifact] | 路径、角色、负责阶段、generated/copied/reference、mode、sha256、来源、mutable/sensitive |
| job_lifecycles | 按作业相对路径记录调用次数、资源、头尾来源和进程组启用条件。未接管的原因见[作业执行边界](jobs.md) |
| diagnostics | 保留生成检查的 code/stage/object/reason/status 及配置校验的 code/path/reason/stage，无原始配置或异常正文 |
| generation | 现有低层 GenerationResult，供薄适配读取output_path/suite，不进入JSON报告 |
| manifest_path | 只有完整成功发布后存在，其他调用为None |

`BuildError` 的公开消息及 `result.as_dict()` 为受控展示；`original` 和 `__cause__` 保留捕获到的同一原异常。
默认日志/CLI 不应打印可能含敏感值的异常正文或 traceback。
标准构建作用域中的公共 Hook 错误日志不含异常正文，旧入口的默认日志行为保持。

## 默认阶段

资源阶段使用 `takflow.build.assets` 检查复制计划，按声明顺序覆盖文件，登记实际来源与覆盖层。
ResourceEntry 支持目录和单文件，组件分类在读取内容前筛选，保留选中的空目录。
显式 executable=True 的文件0755，普通文件0644，目录0755；覆盖已有文件同样设置精确权限，不受umask影响。
machine 由公共选择管理，拒绝手工ResourceEntry复制整个machine树。

所有模板使用相同资源层，最高优先层先搜索，UTF-8/LF、StrictUndefined、lstrip_blocks、trim_blocks、keep_trailing_newline。
配置输出config/config.h或config/config.sh，0644；额外TemplateOutput使用同一环境、上下文和权限规则。
可选缺模板记录skipped_outputs，模板内部渲染错误仍失败。物理别名、角色碰撞和覆盖已知输入会拒绝。

凭证由credential_enabled选择，关闭时skipped，不要求空handler；启用时未给文件、输入缺失及无注册贡献分别诊断。
凭证阶段由 `takflow.config.credentials` 组合各扩展贡献的片段，使用严格模板环境，以 `0600` 权限写入。
单独凭证步骤保留已有父目录权限。`takflow.config.credentials.render_credential` 以 `0600` 写出凭证文件。

作业复用目录 renderer、include_raw、invoke_script 和资源指令 helper，统一写入 jobs/，权限为 0755。
标准Environment只渲染最终有效模板，禁用组件不读模板正文；inline先准备脚本，external正确引用路径。
已启用的 ecFlow task 指向本地 jobs 目录时，完整 build 要求本轮已渲染相应 job。分步 workflow 可以消费已准备的输出。

流程继续调用takflow.flow.generate.generate_workflow。
definition回调仍为builder → before_save → save → after_save，异常保留原异常与已写文件。
标准definition为0644、shell runner为run_workflow.sh/0755，原生JSON不插注释品牌头。
before_save/after_save为已有保存扩展点，不用整套handler替换默认阶段。

## 失败和清单

配置在 `prepare` 期间失败时，此前的输出和成功清单仍代表上次构建。完整或分步生成在进入第一个改写阶段前撤下旧清单。若撤下失败，`BUILD_MANIFEST_INVALIDATE` 指出清单路径，生成随即停止。

资源复制、模板渲染或写出失败时，本阶段为 `failed`，后续阶段为 `not_run`。Python 调用者可从 `BuildError.original` 取得原异常，从 `BuildError.result` 取得受控原因与已确认的部分产物。目录保留失败时的文件。修正输入后可在同一目录重新构建。

完整构建写完产物后，report 阶段将清单写到同目录临时文件，经 flush 和 fsync 后用 `os.replace` 原子发布为 0644。发布失败时，`BUILD_MANIFEST_PUBLISH` 指出目标和可用的系统错误原因，CLI 退出 1，`complete` 为 false。独立产物检查单独返回自己的结果。

清单schema_version=1包含本轮结果、包/解释器/jobspec与pin版本、实际库模块摘要、资源层和产物来源。
config_fingerprint.scope=public-generation-options只摘要模式、流程名、脚本模式和组件等公开选项，
不摘要整份原始配置、变量值或凭证。它不代表完整科学配置身份，科学变化通过实际产物和消费者对照审查。
凭证及mode0600额外产物只登记角色/路径/mode，不记录正文或sha256。
reference摘要仅为构建时观察，不冻结运行时内容；陈旧文件不进入本轮结果。

此清单不是Sledra definition manifest，也不是引擎job创建、实际提交、HPC或产品合格证明。
要核对已交付文件、解析定义或隔离展开原生 job，可另行运行[独立产物检查](generation-checks.md)。


## 阶段产物规则的归属

构建编排不重复各章的产物契约，细节按下表查阅：

| 主题 | 归属页 |
|---|---|
| 主配置与额外模板的来源注释、变量通道标记、凭证标注条件 | [配置产物](config-output.md) |
| `OUTPUT_REPO_BASE`、`BuildContext.variables`、`MACHINE_NAME`/`MACHINE_DIR` 的导出编码 | [配置产物](config-output.md) |
| ecFlow machine 引用的路径边界（含空格路径、外部目录读取时点） | [配置产物](config-output.md) |
| takler/Shell 写 Shell 字面值、ecFlow 保留 suite 变量引用 | [配置产物](config-output.md) |
| 静态文件与任意 include 的追踪边界 | [资源层](resource-layers.md)、[作业 API](../reference/jobs.rst) |
| 输出目录布局、产物角色与交付边界 | [输出项目包](project-layout.md) |

机器可读的模板、资源层与产物来源以成功清单为准。

## 额外配置产物与后续阶段

额外模板输出和必需来源由 Application.prepare 固定，声明与选择规则见[资源层](resource-layers.md)，
权限与来源注释见[配置产物](config-output.md)。resource 阶段在复制前验证选定层的 required_inputs，
该要求不能由其他层或磁盘旧产物满足。

job/workflow 除主配置外，还要求本轮声明中 required=True 的额外配置产物已经存在且可读。
因此删除必需设置文件后，单步会在 job.input/workflow.input 报错并使旧成功清单失效，
不会仅因主配置还在就继续。optional 输出仍按自身声明处理，单步不发布完整成功清单。

## 同目录启停与失败结果

选用公共资源的应用可在同一输出根重复完整构建。应用只覆盖 head 时，tail 取公共文件。
撤下 head 的源覆盖后，下一次 resource 阶段会把公共 head 写到同一目标，job 阶段将读取
本次输出。若组件使用独立 include 目录，应将公共文件和组件覆盖映射到同一目标，或让
生成的 include 明确引用本次选中的文件。旧目录中其他文件可能仍在，单看清单无法判断
引擎按搜索顺序实际读到的文件。单独运行 job 阶段仍可使用已准备的输出。

完整`build`按本次有效配置登记产物，不将输出目录残留自动纳入成功清单，也不承诺自动清扫关闭项。关闭某个领域功能不一定移除资源层或过滤所有模板；组件分类与任务图仍由应用提供。重新启用时验证当前源输入，旧job/include不能填补缺源。

prepare阶段尚未开始写出，校验、选择器或初始化中断会恢复作用域并保留此前清单。进入修改阶段后，失败清除旧成功清单，BuildError.result只包含本轮已确认部分结果；磁盘仍存在的旧definition不代表本轮成功。修复来源后可复用声明重试，正常完成才原子发布清单。Python保留原异常/BuildError.original，CLI使用受控诊断和既有0/1/2/130退出码；registry恢复不会撤销已写文件。
