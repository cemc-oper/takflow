takflow 文档
============

`takflow`（`tak` 取自 takler + `flow`）是面向 CEMC 数值天气预报模式系统的统一工作流生成框架。

它把业务工作流生成器中反复出现的通用部分收敛为**五项核心功能**，让应用专注于领域逻辑，
而无需重复实现配置加载、ecFlow 定义生成、作业脚本渲染、资源载体切换和输出包组织。

五项核心功能
------------

.. list-table::
   :header-rows: 1
   :widths: 18 34 30 18

   * - 功能
     - 回答的问题
     - 主要产物
     - 指南章节
   * - **处理用户配置**
     - 用户 YAML 如何加载、校验、覆盖，并固定为一次构建唯一的有效上下文
     - 领域配置对象、``config/config.h`` 或 ``config/config.sh``、凭证文件
     - :doc:`guide/config`
   * - **构建系统流程**
     - 应用声明的节点、依赖和时次如何变成后端无关的流程树
     - ecFlow ``.def``、takler definition JSON 或 Shell runner 的流程描述
     - :doc:`guide/flow-and-hooks`
   * - **生成运行脚本**
     - 业务脚本、包装模板和 include 如何渲染为可执行的作业
     - ``jobs/`` 下的作业脚本、业务脚本与 include 片段
     - :doc:`guide/jobs`
   * - **对接作业调度系统**
     - 节点数、队列、墙钟等资源申请如何抵达 Slurm/Donau/local
     - ``#ORVIX`` 指令或 ``%QUEUE%`` 等载体变量、提交与取消命令
     - :doc:`guide/jobspec`
   * - **构建工作流项目包**
     - 上述产物如何组织成一个可检查、可交付、可部署的输出目录
     - 完整输出包、``generation_manifest.json``、产物检查报告
     - :doc:`guide/build`

应用通过 :doc:`guide/application` 中的 ``Application`` 声明把这五项功能装配成自己的生成器，
再由公共 CLI 或 Python API 驱动一次完整构建。

.. toctree::
   :maxdepth: 2
   :hidden:

   quickstart
   guide/index
   reference/index
   develop/index
