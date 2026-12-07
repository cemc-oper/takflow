# 公共 API 与兼容策略

本章（6. 应用组装与扩展）的第二篇，面向 takflow 应用维护者，约定可以依赖的 Python 入口，
以及 Python API、应用 CLI、生成产物和 jobspec 契约各自的兼容边界。后端操作的支持状态另见
[后端能力矩阵](backends.md)，jobspec 的所有权和同步流程见
[版本与兼容管理](../develop/versioning.md)。

## 1. 三套版本信息不得混用

| 信息 | 读取方式 | 含义 |
|---|---|---|
| takflow 包版本 | `takflow.__version__` | Python 包的发布版本，由 takflow 仓库 git tag 经 `setuptools_scm` 生成 |
| jobspec 契约版本 | `takflow.spec.jobspec.contract_version()`，权威来源为 vendor `VERSION` | orvix 拥有的语言无关资源契约语义化版本；当前快照见 [jobspec 契约](../reference/jobspec-schema.md) |
| orvix 来源 pin | vendor `ORVIX_VERSION` | 当前只读副本对应的 orvix git ref；与契约版本在同一快照页展示 |

`ORVIX_VERSION` 是来源标识，不是 takflow 包版本或 jobspec 语义化版本。takflow 发布、
jobspec 契约升级和 orvix pin 更新可以分别发生，不做机械同步 bump。takler definition 的
`schema_version` 也是另一种格式版本，不属于 jobspec 版本体系。

## 2. 公共 Python API

### 2.1 推荐入口

下表中的包根部 re-export、`__all__` 符号，以及 API 参考页明确列出的模块和公开类/函数，
构成当前公共 Python API。新代码优先使用表中的包根部入口；需要 hook、低层 serializer 或
可选能力时，使用相应已列出的模块入口。

| 公共命名空间 | 主要入口与用途 |
|---|---|
| `takflow` | `__version__`；只暴露包版本，不承载应用生成入口 |
| `takflow.application` | `Application`、`BuildContext`、`BuildPaths`、品牌/资源层/组件/machine/扩展声明；[应用上下文](application.md)规定准备生命周期与扩展边界，[资源层](resource-layers.md)规定静态来源、组件和 machine 选择 |
| `takflow.cli` | `create_cli`、`load_application`、`ApplicationLoadError`；标准 build 与五组分步命令，仅解析参数与展示公共结果 |
| `takflow.build` | `build`、`run_stage`、`BuildResult`、`BuildError`、`StageResult`、`BuildArtifact`；[标准构建](build.md)规定写出、失败和成功清单契约 |
| `takflow.config` | `BaseWorkflowConfig`、`load_config_from_file`、`load_validated_config`、`validate_config`、`ConfigDiagnostic`、`ConfigValidationError`、`validation_diagnostics`，workload/scheduling 配置、`FortranBool` 和变量组装 helpers |
| `takflow.config.workload/scheduling/workflow/types` | API 参考页列出的配置模型与字段 helpers；需要明确模块路径时可继续使用 |
| `takflow.config.validation` | 安全配置加载/原始映射校验、`load_config_data`/`apply_config_overrides`（同时由 config 根部导出）、结构化诊断和可选递归未知字段检查；[配置指南](config.md)列出兼容与严格依赖边界 |
| `takflow.jobspec` | `TaskResource`、`task_resource_defaults`、`ResourceSpec`、`to_orvix_directives`、`render_resource_block` |
| `takflow.jobspec.highlevel/model/render` | API 参考页列出的高层模型、扁平契约模型和指令渲染器 |
| `takflow.jobs.render` | `render_jobs_from_directory`、`render_single_job_file`、`generate_output_log_data`。[作业渲染](../reference/jobs.rst) |
| `takflow.jobs.headers` | `render_orvix_resource_block`、`render_slurm_resource_block`、`RESOURCE_TEMPLATE_HELPERS` |
| `takflow.spec.jobspec` | `contract_version`、`load_schema`、`schema_keys`、`schema_path`；只读访问 vendor 资源 |
| `takflow.flow` | `WorkflowEngine`、`Node`、`NodeType`、`WorkflowBackend`、通用 hook 基类和工厂 |
| `takflow.flow.node/backend/hook` | 公共节点、后端抽象、引擎通用设置与脚本命令变量、hook 实现 |
| `takflow.flow.scheduling` | `set_scheduling` 将重复日期或按天重复规则应用到节点 |
| `takflow.flow.generate` | `generate_workflow`、`GenerationContext`、`GenerationResult`；统一模式分发、输出路径和保存编排，builder/renderer 与应用产物回调由应用注入 |
| `takflow.checks` | 生成诊断、能力预检、文件检查与独立的 `check_artifacts`、`CheckResult`。[生成检查](generation-checks.md) |
| `takflow.flow.backends.ecflow` / `takflow.flow.backends.takler` | `EcflowBackend` / `TaklerBackend`。能力差异以矩阵为准，takler 是可选运行时依赖 |
| `takflow.flow.backends.ecflow.serializer` | 纯 Python ecFlow 低层 serializer。新应用优先使用 `EcflowBackend` |
| `takflow.jobs.submission` | `set_runtime` 为节点绑定提交命令、取消命令和资源 |
| `takflow.jobs.submission.variables/direct/orvix/slsubmit6` | 资源变量声明与编码、各载体的提交和取消命令。[资源载体与调度器对接](carriers.md) |
| `takflow.observability` | Execution 运行环境、任务映射和静态 definition manifest 导出 |
| `takflow.build.assets` | `copy_resource_entries` 按路径映射独立复制资源 |
| `takflow.config.credentials` | 凭证钩子注册与片段渲染，写出 `0600` 凭证配置 |
| `takflow.build_info` | `BuildInfo`、`get_build_info`、`get_build_info_lines`、`build_info_scope` |

可选依赖不改变默认导入契约：没有 takler 包时可以导入 `takflow` 和
`takflow.flow.backends.takler`，但实例化 `TaklerBackend` 会明确抛出 `ImportError`。可选
observability 校验能力的依赖和启用条件见[可观测性](observability.md)。

### 2.2 迁移 0.3.0 之前的入口

- 从 `takflow.flow.scheduling` 导入 `set_scheduling`，从 `takflow.flow.backend` 导入通用设置和脚本命令函数。具体后端从 `takflow.flow.backends` 下的对应引擎包导入。[后端入口](../reference/backends.rst)
- 原先通过 `takflow.toolkit.job` 或 `takflow.toolkit` 导入的作业渲染函数改从 `takflow.jobs.render` 导入。资源头及模板 helper 改从 `takflow.jobs.headers` 导入。旧 `set_build_info_provider` 已移除，独立作业渲染通过 `takflow.build_info.build_info_scope` 指定品牌。[作业渲染入口](../reference/jobs.rst)
- 从 `takflow.flow.hook` 导入 `create_hook_decorator` 构建钩子装饰器。
- `takflow.generation` 的生成入口归入 `takflow.flow.generate`，独立产物检查通过 `takflow.checks.check_artifacts` 调用。[0.3.0 发布说明](release-0.3.0.md)是完整移除清单与替代位置的权威对照，包括凭证签名、资源复制和文件头 provider 的删除。
- `takflow.application`、`takflow.build` 和 `takflow.checks` 的内部包拆分保留既有根部导入契约，不要求应用跟随实现文件移动。
- 包根部和已列出模块之间的 re-export 都是公共入口。调整其实现位置时，应保留导入路径或按
  下文弃用流程提供 facade，不要求应用跟随内部文件移动。
- 已被应用或测试使用的非下划线历史入口，即使尚未列入 `__all__`，也不能仅凭这一点视为可
  立即删除的内部实现。先登记消费者并评审是否转为推荐 API 或兼容 facade；新代码不要据此
  扩大未文档化 API 的使用范围。

### 2.3 非公共实现

以下不属于稳定 API：以下划线开头的模块、类、函数和变量，未列出的内部实现模块，
`takflow._version` 生成文件，测试/conformance harness 内部，以及后端原始引擎对象的私有
属性。`Node.raw` 可用于明确需要的引擎特异操作，但原始对象的私有状态不在 takflow 兼容承诺内。

## 3. 应用 CLI 的兼容边界

[TC-12 新决策](../develop/standard-cli-decision.md)替代 TF-09 的公共 CLI 限制。`takflow.cli`、console script `takflow` 与 `python -m takflow` 执行同一[标准命令契约](cli.md)，应用可绑定同一命令工厂。框架不发现插件、不合并历史选项超集。

既有应用入口的版本、默认值与旧选项迁移仍由所属仓库发布；标准入口使用统一配置、路径、阶段与受控结果。不得静默切换旧生产布局。逐仓库弃用/移除版本和最低依赖见[迁移公告](cli-migration.md)。

## 4. 生成产物的兼容边界

生成产物包括 ecFlow `.def`、takler definition JSON、shell runner、作业脚本、配置文件和
credential 文件。其兼容面是文件布局、节点路径、变量/指令、触发和提交命令语义，而不是承诺
不同 takflow 版本之间永远逐字节相同。

- 有意的生成变化必须附 golden diff，并声明全部差异；不能用更新 golden 掩盖未解释变化。
- 修复、格式化或新增内容是否兼容，按现有消费者能否继续加载和运行判断，并在发布记录中说明。
- 节点路径、变量语义、definition 结构或提交命令的不兼容变化需要迁移说明和相应消费者验证。
- Python API 保持不变不代表生成产物必然不变；反过来，生成产物变化也不要求 jobspec 契约
  bump，除非语言无关 jobspec 本身发生变化。

## 5. jobspec 契约的兼容边界

jobspec 的 schema、19 个指令键、语义化版本和 conformance golden 由 orvix 唯一拥有，takflow
只保存 pin 对应的只读 vendor 副本。契约 MAJOR/MINOR/PATCH 规则和同步流程见
[版本与兼容管理](../develop/versioning.md)。

`TaskResource`/`ResourceSpec` 同时处于 Python API 和 jobspec 消费边界：修改字段、类型或编译
语义时必须分别评审两类影响。需要新增或修改契约键时先从 orvix 发起，不能在 takflow 本地
通过修改 vendor 文件完成升级。

## 6. deprecate、facade 与破坏性变更

### 6.1 变更规则

- **takflow 1.x 起**：向后兼容的功能进入 MINOR，修复进入 PATCH；删除公共入口或其他不兼容
  变化进入 MAJOR。0.x 阶段如必须发生破坏性变化，也必须在发布记录中醒目标注并提供迁移说明，
  不能因为版本号小于 1 而静默删除。
- **deprecate**：在变更记录中写明旧入口、替代入口、弃用版本和计划移除版本。Python API 在
  可行时发出 `DeprecationWarning`；仅文档弃用必须说明原因。默认先弃用再移除，不在同一变更中
  无记录地删除。
- **兼容 facade**：旧入口委托新实现，保持参数、返回值和副作用语义；增加覆盖旧入口和新入口
  的测试。facade 需要移除时同样走弃用流程。
- **破坏性变更**：说明消费者影响、迁移步骤、计划发布版本和需要的 golden/消费者验证。无法
  预先弃用的正确性或安全修复，必须明确说明例外原因。

弃用周期以变更记录中公布的移除版本为准，不隐式承诺固定时长；维护者应根据实际消费者和
发布节奏评审，而不是让兼容入口无记录地消失。

### 6.2 必须同步的记录

每次公共 API 弃用、facade 调整或破坏性变更必须同时更新：

1. 本文的公共入口或兼容说明，并在变更记录中列出旧入口、替代入口和版本；
2. 发布说明/迁移说明及相应测试；
3. 涉及生成产物时的 golden diff，涉及 jobspec 时的 orvix 契约版本和 pin 同步记录。

0.3.0 的模块重组包含不兼容的 Python 导入变更。应用按同批框架、基础应用和所需扩展一起切换。已移除入口及替代位置见 [0.3.0 发布说明](release-0.3.0.md)。
