# 工作流生成服务

`takflow.flow.generate` 是标准构建 workflow 阶段复用的低层生成编排入口，也可由应用直接调用。
模块位置见[架构设计](architecture.md)，标准构建见[标准构建](../guide/build.md)。

## 1. 目标与非目标

生成服务只收敛各应用重复的工作流生成编排：

- 根据 `workflow_mode` 分发 definition 或 shell 生成；
- 选择 ecFlow/takler 后端及 definition 默认后缀；
- 解析输出仓库与 definition 输出路径；
- 固定构建、保存前后回调、保存和结果返回的顺序。

应用继续拥有：

- CLI entry point、历史选项、提示文本和异常展示；
- 领域 config、`config generate` renderer 和路径特异策略；
- suite builder、领域 hooks、enable-aware 规则及组件知识；
- shell runner 模板与渲染、build-info 品牌和可执行位策略；
- resource/job/credential 生成步骤。

shell 是应用生成模式，不是 `WorkflowBackend`。orvix 与 slsubmit6 是资源载体，也不属于
本服务新增的后端类型。

## 2. 公共 API

`takflow.flow.generate` 暴露一个编排入口和两个小数据类型：

```python
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from takflow.checks import GenerationCheckReport
from takflow.config import BaseWorkflowConfig
from takflow.flow import Node, WorkflowEngine


@dataclass(frozen=True)
class GenerationContext:
    config: BaseWorkflowConfig
    engine: WorkflowEngine
    suite: Node
    output_repo_base: Path
    output_path: Path


@dataclass(frozen=True)
class GenerationResult:
    mode: str
    output_repo_base: Path
    output_path: Path | None
    suite: Node | None


def generate_workflow(
    config: BaseWorkflowConfig,
    *,
    output_repo_base: str | Path | None = None,
    output: str | Path | None = None,
    workflow_repo_base: str | Path | None = None,
    suite_builder: Callable[[BaseWorkflowConfig, WorkflowEngine], Node] | None = None,
    shell_renderer: Callable[
        [BaseWorkflowConfig, Path, str | Path | None], Path | None
    ] | None = None,
    before_save: Callable[[GenerationContext], None] | None = None,
    after_save: Callable[[GenerationContext], None] | None = None,
    required_operations: tuple[str, ...] = (),
    check_report: GenerationCheckReport | None = None,
) -> GenerationResult:
    ...
```

签名表达的是职责，不要求引入新的 config 基类字段或领域泛型。应用 facade 可用
lambda 从自己的 `create_suite()` 返回值中提取 `Node`，并保持原有公开返回类型。

### 2.1 参数约定

- `output_repo_base`：遵循 **显式参数 > `config.output_repo_base_dir` > `ValueError`**。
  转成 `Path`，并在调用 builder/renderer 前把字符串值回写 config，保持现有派生变量行为。
- `output`：仅 definition 使用，原样转换为 `Path`，不强制位于 output repo 内，也不改写
  用户提供的后缀。缺省时为 `<output_repo>/<workflow_name><mode_suffix>`。
- `workflow_repo_base`：只作为原始覆盖值传给 shell renderer。包内 resources 默认值和
  `workflow_repo_base_dir` 的完整优先级由应用解析，服务不知道应用包名。
- `suite_builder`：definition 必需，接收 config 与已选后端的 `WorkflowEngine`，返回根
  `Node`。领域 builder 的 dict 返回值由应用适配，不进入服务契约。
- `shell_renderer`：shell 必需，接收 config、已解析 output repo 和原始 resources 覆盖值；
  返回生成路径或应用既有 `None`。
- `before_save` / `after_save`：仅 definition 使用，接收完整只读上下文。用于应用产物、
  保存前校验和保存后收尾，不建立第二套全局 hook 注册表。
- `required_operations`：声明本次构图需要的后端操作，输出前按
  [后端能力矩阵](../guide/backends.md)预检。
- `check_report`：可选的 `takflow.checks` 报告收集器，Context/Result 字段不受影响。

服务不接收 `verbose`，不打印应用提示。日志、进度文本、加载/runner 用法提示留在应用 CLI。

提供 `check_report` 时，声明能力、输出条件及公共 Node 树在保存前检查，保存和 after_save
完成后核对实际定义；shell renderer 有路径返回时检查该文件，返回 None 时明确记录无法识别输出。
原 builder/save/回调异常继续传播，已写文件与失败状态由收集器记录；检查错误使用带阶段/对象的
`GenerationCheckError`（`ValueError` 子类）。该报告不管理标准构建的完整成功清单。

## 3. 分发与保存语义

### 3.1 definition

固定顺序为：

1. 校验模式并选择 `ecflow → .def/EcflowBackend`、`takler → .json/TaklerBackend`；
2. 解析并回写 output repo，确定默认或显式 `output`；
3. 创建 `WorkflowEngine`，调用 `suite_builder`；
4. 构造 `GenerationContext`，调用可选 `before_save`；
5. 调用 `engine.save_suite(suite, output_path)`；
6. 调用可选 `after_save`；
7. 返回包含 mode、两个输出路径和 suite 的 `GenerationResult`。

具体约束：

- 不支持的模式和缺失 builder 使用 `ValueError`；后端缺少可选依赖的 `ImportError` 不转换。
- builder、回调和后端异常原样传播，不包装成应用领域异常。
- `before_save` 失败时不调用 `save_suite()`，已有 definition 不被本轮写入。
- `after_save` 失败时 definition 已经保存；异常仍向上抛出，不返回成功结果，也不删除文件。
- 不额外引入临时文件、自动重试或事务化多文件写入。多产物一致性仍由应用回调顺序表达。

### 3.2 shell

shell 分支只解析 output repo 并调用 `shell_renderer`：

- **不得实例化 `WorkflowBackend` 或 `WorkflowEngine`，也不得要求 `suite_builder`**；
- 不创建节点树，不选择 definition 后缀，不执行 definition 保存前后回调；
- `output` 在 shell 下不参与路径解析；应用可在自己的 facade 增加更严格校验；
- renderer 决定实际路径和返回值。结果中的 `output_path` 因而允许为 `None`，`suite`
  始终为 `None`。

shell renderer 的模板、build-info、cycles 校验、enable-aware 和可执行位完全归应用。

## 4. build-info、可执行位与错误边界

生成服务**不向所有 definition 自动注入 build-info，也不统一 chmod**。需要"保存后头部注入 +
可执行位"的应用在自己的 `after_save` 中完成；需要在 definition 无效时阻止落盘的应用把校验放在
`before_save`。后端 `save_suite()` 负责创建 definition 父目录，服务不引入新的原子替换或权限扩大。

品牌由应用持有：标准应用使用 `ApplicationBrand`，独立作业渲染用
`with build_info_scope(lines):` 限定品牌作用域。生成服务只统一**调用时机**，不拥有应用品牌内容。

## 5. 独立生成入口

静态资源和配置可使用标准构建的分步入口。独立资源复制、作业渲染、凭证和 Sledra 导出
分别由 `takflow.build.assets`、`takflow.jobs.render`、`takflow.config.credentials` 和
`takflow.observability` 提供。

公共 CLI 与应用 CLI 的边界、命令和退出码以[标准命令契约](../guide/cli.md)为准。
