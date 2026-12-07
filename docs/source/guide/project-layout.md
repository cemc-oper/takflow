# 输出项目包：布局、清单与交付

本章（5. 项目包）把前四章的产物收拢成一个可检查、可交付、可部署的输出目录。
本页说明这个目录里有什么、每类产物的角色与权限、成功清单记录什么，以及交付边界；
生成顺序见[标准构建](build.md)，命令入口见[标准命令契约](cli.md)，检查项见[产物检查](generation-checks.md)。

## 目录布局

标准构建的输出根由 `prepare()` 固定，`BuildPaths` 提供下列位置：

```text
<output_root>/
├── config/
│   ├── config.h 或 config.sh      运行配置，0644（见 1. 用户配置）
│   └── credential.sh              可选凭证，0600
├── jobs/                          渲染后的作业脚本，0755（见 3. 运行脚本）
├── scripts/                       复制的业务脚本（external 模式在运行期执行）
├── utils/                         日志、运行与提交辅助函数
├── ecflow/include/                ecFlow 头尾与站点 include（ecFlow 模式）
├── takler/include/                takler 头尾 include（takler 模式）
├── machine/<name>/                所选站点片段，或登记为外部引用
├── <workflow>.def                 ecFlow definition，0644
├── <workflow>.json                takler definition（schema_version=1）
├── run_workflow.sh                Shell 顺序 runner，0755
└── generation_manifest.json       完整构建成功后才原子发布，0644
```

实际包含哪些子树由模式、组件选择和资源层声明决定：definition 模式只生成 `.def` 或 `.json`
之一，Shell 模式固定 `run_workflow.sh` 且拒绝 definition `output` 参数；禁用的组件不复制、不渲染。
`ResourceEntry` 的默认映射是 `scripts`、`ecflow/include`、`takler/include`、`utils`，
应用可声明其他目录或单文件映射，见[资源层](resource-layers.md)。

## 产物角色

清单中每个 `BuildArtifact` 记录路径、角色、负责阶段、来源类别、模式、sha256、来源与可变/敏感标记：

| 类别 | 含义 | 典型例子 |
|---|---|---|
| `generated` | 本轮由模板或后端写出 | 运行配置、作业、definition、runner |
| `copied` | 本轮从资源层复制 | 业务脚本、include、machine 片段 |
| `reference` | 只登记引用，不复制 | 显式外部 `machine_dir` 的片段 |

`copied` 与 `reference` 均标记 `mutable`，允许构建后更新；`reference` 的摘要只是构建时观察，
不冻结运行时内容。凭证及 `mode=0o600` 的产物只登记角色、路径与权限，不记录正文或 sha256。

权限规则：显式 `executable=True` 的文件 0755，普通文件 0644，目录 0755；覆盖已有文件同样设置
精确权限，不受 umask 影响。生成的 JSON 等原生格式不插入注释品牌头，品牌信息由保存阶段写出。

## 成功清单

`generation_manifest.json`（`schema_version=1`）只在**完整构建成功**后发布：先写同目录临时文件，
flush + fsync 后用 `os.replace` 原子替换。分步生成、失败构建都不发布完整清单；进入第一个改写
阶段前会撤下旧清单，避免旧清单被误读为本轮成功。

清单包含本轮结果、包/解释器/jobspec 与 pin 版本、实际库模块摘要、资源层和产物来源。
`config_fingerprint.scope=public-generation-options` 只摘要模式、流程名、脚本模式和组件等公开选项，
不摘要整份原始配置、变量值或凭证；它不代表完整科学配置身份，科学变化需通过实际产物和消费者对照审查。

## 交付边界

输出包是**生成期的终点**，不是运行证明：

- 生成与检查不执行 machine 片段、业务程序、引擎 load、调度提交或科学产品验收。
- `project_base_dir`、`run_base_dir` 和外部 machine 等目标端路径不做本机 resolve/exists。
- 首版使用同一个逻辑/物理输出根；移动产物后引用是否仍有效不在承诺范围内。
- 清单不是引擎 definition manifest，也不是引擎 job 创建、实际提交、HPC 或产品合格证明。
- 输出目录中的陈旧文件不进入本轮结果；关闭某个领域功能不承诺自动清扫旧产物。

交付到目标环境后，由 Shell/ecFlow/takler、orvix、调度器和业务程序分别承担运行职责，
运行期验收条件见各应用自己的教程（例如 {ref}`MCV S1 <mcv-s1-reference>`）。
要核对已交付文件、解析定义或隔离展开原生 job，可另行运行[独立产物检查](generation-checks.md)。
