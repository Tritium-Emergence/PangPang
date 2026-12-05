# PangPang 文档地图

状态：**当前有效**

## 1. 产品入口

| 文档 | 用途 |
|---|---|
| [../README.md](../README.md) | 产品入口：定位、快速开始、核心能力 |
| [INSTALL.md](INSTALL.md) | 安装、首次启动与行为边界 |
| [MODEL-PROVIDERS.md](MODEL-PROVIDERS.md) | 模型接入与兼容配置 |
| [PROJECT-EXECUTION.md](PROJECT-EXECUTION.md) | 项目协作方式、用量、Knowledge MCP 接口与可选 Lean |

## 2. 运维与安全

| 文档 | 用途 |
|---|---|
| [RUNBOOK.md](RUNBOOK.md) | 部署、运行、恢复、升级 |
| [HTTPS.md](HTTPS.md) | 操作者自备的可信 HTTPS 入口 |
| [../SECURITY.md](../SECURITY.md) | 安全边界与漏洞报告规则 |

## 3. 阅读纪律

- README 描述产品定位与能力；代码与 tests 是"当前实际做什么"的最终事实源。
- 自动测试通过不等于真实模型/CLI/机器已现场验收；发布级声明以 GitHub Release 说明为准。
