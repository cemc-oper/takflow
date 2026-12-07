# 工作流后端与能力矩阵

本章（2. 系统流程）的第二篇：同一棵后端无关节点树在不同引擎上的生成能力差异。
领域节点树的构造见[流程与钩子](flow-and-hooks.md)；orvix/slsubmit6 等资源载体如何把作业提交到
目标环境见[资源载体与调度器对接](carriers.md)，作业资源字段见[作业资源描述](jobspec.md)。
后端和载体是正交维度。

## 选择后端

标准应用在 `Application` 中声明 suite builder，由标准构建的 workflow 阶段通过 `takflow.flow.generate` 按 `workflow_mode` 选择后端和默认后缀。直接使用低层生成服务时，应用显式调用同一入口（toyflow 的 `src/toyflow/generate.py` 是这种旧入口的薄适配）：

```python
from takflow.flow.generate import generate_workflow

result = generate_workflow(config, suite_builder=create_suite)
output_path = result.output_path  # ecFlow: .def；takler: .json
```

需要绕过生成服务、直接使用后端的低层 API 时，仍可自行实例化 `WorkflowEngine(EcflowBackend())` 或
`WorkflowEngine(TaklerBackend())` 并调用 `save_suite()`；后端能力边界不变。

## 后端能力矩阵

当前只有 `ecflow` 和 `takler` 两个 `WorkflowBackend`。`shell` 是应用的顺序脚本生成模式，
不实例化工作流后端，也不应列为第三种后端。

下表只描述**生成期公共 API 的当前契约**，不代表已在 HPC 调度器中实跑。状态含义：

- **支持**：操作已实现，并有当前生成或 definition 契约测试覆盖；
- **显式不支持**：调用公共 API 会稳定抛出 `NotImplementedError`，不做静默忽略或模拟；
- **语义不同**：操作存在，但输入、输出或附加行为不能直接视为跨后端等价，可与“支持”并列。

“支持”的验证依据是 `tests/test_backend_capabilities.py`、
`tests/test_takler_current_contract.py` 以及现有 toyflow/ecFlow 生成测试；未覆盖的运行时能力不在此表中
外推。

| `WorkflowBackend` / `Node` 公共操作 | ecFlow | takler | 当前边界 |
|---|---|---|---|
| `create_suite/family/task`，`Node.add_family/add_task` | 支持 | 支持 | 分别映射为 Suite/Family/Task 与 Flow/NodeContainer/ShellScriptTask |
| `Node.name/parent/children/path`，后端名称、路径和子节点查询 | 支持 | 支持 | 节点路径使用 `/suite/family/task` 形式；parent/children 包装关系由公共 `Node` 层维护 |
| `add_variable` / `add_variables` | 支持；语义不同 | 支持；语义不同 | ecFlow 将值转成字符串；takler 在 definition 中保留字符串、整数和布尔值类型 |
| `add_trigger` | 支持 | 支持 | 表达式交给各自引擎；不承诺两种引擎的全部表达式语法等价 |
| `add_complete_trigger` | 支持 | 支持；语义不同 | takler 对裸节点/变量路径自动补 `== complete`；ecFlow 按输入写出 complete 表达式 |
| `add_event` | 支持 | 支持 | 当前覆盖事件名称的生成与 definition 导出 |
| `add_label` | 支持 | **显式不支持** | takler 抛出 `takler backend does not support labels (ecflow-only attribute)` |
| `add_meter` | 支持 | 支持 | 当前覆盖名称及最小值、最大值 |
| `add_limit` / `add_inlimit` | 支持 | 支持 | tokens 均保留；takler load 契约还会解析并绑定 limit 引用 |
| `add_late` | 支持 | **显式不支持** | takler 抛出 `takler backend does not support late`；不为填平能力而静默忽略 |
| `add_repeat_date` | 支持 | 支持 | 当前公共接口使用默认 step 1 |
| `add_repeat_day` | 支持 | **显式不支持** | takler 抛出 `takler backend does not support repeat_day`；因此 `set_scheduling` 的 `RepeatDay` 分支也不可用于 takler |
| `add_time` | 支持 | 支持 | 当前覆盖时间字符串的 definition 导出 |
| `set_defstatus_complete` / `set_defstatus_queued` | 支持 | 支持 | 分别生成 complete/queued 默认状态 |
| `script_cmd_var_name` / `script_cmd_value` + 任务脚本变量 | 支持；语义不同 | 支持；语义不同 | ecFlow 使用 `ECF_SCRIPT_CMD=cat <job>.ecf`；takler 使用 `TAKLER_SCRIPT=<job>.sh`，并同步 `ShellScriptTask.script_path` |
| `save_suite` | 支持；格式不同 | 支持；格式不同 | ecFlow 输出文本 `.def`；takler 输出 `takler.definition` JSON（当前 `schema_version` 为 1），后缀由应用选择 |

takler 的三个显式不支持路径在 `test_takler_current_contract.py` 中断言完整异常文本；
修改异常语义时必须同步更新该契约和本矩阵。后端的新能力只有在 definition 导出及相应消费者
验证完成后，才能从“显式不支持”改为“支持”。

同一限制通过 `WorkflowBackend.unsupported_operations` / `TaklerBackend.unsupported_operations` 的方法名集合提供给生成预检。消费者可声明 `required_operations`，在输出前拒绝已知不支持操作；它不是应用或组件注册表，也不替代原方法的异常契约。完整检查边界见[生成检查](generation-checks.md)。

## 下一步

作业如何提交到调度器、如何取消，以及提交入口的导入迁移，见[资源载体与调度器对接](carriers.md)。
