# Repository Guidelines

## TakFlow 公共生成框架

TakFlow 把应用声明、配置和资源转换为作业脚本与流程定义。模式参数、产品命名和上传逻辑由下游应用提供。新增公共能力时，先对照[应用声明](docs/source/guide/application.md)和 `examples/toyflow/`，检查已有扩展点能否表达需求。

## 构建约定

- `src/takflow/application/` 负责声明、准备上下文和选择输入。CLI 与 Python API 应使用相同的有效配置。区分配置文件相对路径和调用方传入的相对路径，避免修改调用方对象。
- `src/takflow/build/pipeline.py` 协调完整构建和分步执行。只有完整构建成功才发布 `generation_manifest.json`。检查同目录重建、阶段失败、缺失输入和重试，避免旧文件冒充本轮产物。
- `flow/backends/` 负责后端差异，`jobs/` 和 `resources/` 负责作业渲染与公共资源。保持基础包在未安装原生 ecFlow 和 Takler 时仍可导入。扩展结束或异常退出后要恢复 Hook 注册状态。
- Orvix 维护 JobSpec 原件。本仓库的 `src/takflow/spec/jobspec/` 通过 `scripts/sync_jobspec.py` 同步。核对固定版本用 `python scripts/sync_jobspec.py --check`，需要本地 Orvix 仓库。

## 验证公共接口

在仓库根目录使用独立环境。以下命令准备开发依赖并运行应用与构建测试。

```bash
uv sync --locked --group dev
uv run --no-sync pytest tests/test_application.py tests/test_build.py
```

改动影响公共构建时，在未安装两个引擎的环境运行 `uv run --no-sync python scripts/run_contract_tests.py base`。涉及后端时，按 [CI 配套条件](.github/workflows/ci.yml)选择同一脚本的 `orvix`、`takler` 或 `native` 检查。

修改公共接口、模板变量或资源布局后，在配套的 `takflow-test-suite` 中选择受影响的基础版和业务版用例。说明兼容性变化及下游迁移办法。
