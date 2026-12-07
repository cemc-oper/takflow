# 使用指南

面向应用开发者：如何用 takflow 构建一个业务工作流生成器。本指南按 takflow 的**五项核心功能**组织主体章节，
再用一章说明应用如何把这些功能装配起来。包目录与模块职责见[架构设计](../develop/architecture.md)。

建议先阅读[设计总览与职责边界](overview.md)，理解五项功能在一次构建中的位置；底层 API 与旧应用入口示例见[toyflow 快速上手](../quickstart.md)。

## 按任务选择阅读路径

- **构建新应用**：设计总览 → [应用组装与扩展](application.md) → 用户配置 → 系统流程 → 运行脚本 → 作业调度 → 项目包；toyflow 作为底层 API 补充示例，不作为标准入口模板。
- **只关心某一项能力**：直接读对应章节，每章首页给出该能力的输入、产物与边界。
- **迁移现有应用**：设计总览中的"标准路径与历史入口" → [CLI 迁移](cli-migration.md) → [旧接口适配](legacy-adapters.md) → [应用组装](application.md) 与[标准构建](build.md)。
- **维护框架或契约**：[公共 API](public-api.md) 与[后端能力矩阵](backends.md) → [jobspec 契约](../reference/jobspec-schema.md) → [版本与兼容管理](../develop/versioning.md)。

```{toctree}
:maxdepth: 1
:caption: 总览

overview
```

```{toctree}
:maxdepth: 1
:caption: 1. 用户配置

config
config-output
```

```{toctree}
:maxdepth: 1
:caption: 2. 系统流程

flow-and-hooks
backends
```

```{toctree}
:maxdepth: 1
:caption: 3. 运行脚本

jobs
resource-layers
```

```{toctree}
:maxdepth: 1
:caption: 4. 作业调度

jobspec
carriers
```

```{toctree}
:maxdepth: 1
:caption: 5. 项目包

build
project-layout
cli
generation-checks
observability
```

```{toctree}
:maxdepth: 1
:caption: 6. 应用组装与扩展

application
public-api
```

```{toctree}
:maxdepth: 1
:caption: 兼容与迁移

legacy-adapters
cli-migration
release-0.3.0
```
