# 验证记录与边界

本文件记录可公开的验证范围。测试不能替代真实供应商和用户机器的验收。私人原始记录、截图和安装数据保留在本机，不进入 Git 或发布包。

## Electron 45.7.0 修复候选 — 2026-12-12

在 Linux x86_64、Python 3.12.16、Node 24.24.0 上执行：91 项 Python 测试、27 项 Node 测试通过，无跳过。新增 33 项 Python 用例覆盖版本/校验清单漂移、归档校验与下载失败清理、打包前阻断和已安装版本；新增 7 项 Node 用例执行真实 main/preload 代码、模拟 Electron host，覆盖异步复制及既有安全边界。

首次全量 Python 运行在一项既有 Responses 适配器测试中因环境 SOCKS 代理且缺少 socksio 失败。该用例已模拟 HTTP send；仅在测试进程设置 `NO_PROXY='*' no_proxy='*'` 后重跑全部用例通过。没有修改应用代理行为或锁定依赖来掩盖问题。

`npm ci --ignore-scripts`、离线 pin 检查、已安装 npm 版本检查、官方在线 checksum 复核、公开文件扫描、JavaScript/Python 语法检查、源码 ZIP 构建均通过。官方 darwin-arm64 ZIP 实际下载后通过生产代码的 SHA256 验证；包内 Framework 版本为 45.7.0、可执行文件为 arm64。npm tarball SHA512 也与 registry integrity 匹配。

**未执行** Mac `.app`/DMG 构建、codesign、hdiutil、真实 Electron GUI、launchd 安装/恢复、干净 Mac/Gatekeeper 验收；未触发远端 CI、真实模型请求、合并、tag 或发布。Linux 测试不能补足这些验收。命令及预期结果见 [Electron 升级与 Mac 验收](ELECTRON_UPGRADE.md)。

## v0.3.2 开源预览

新增公开文件检查、跨 Linux/macOS CI、许可证随包分发、公共服务默认值和早期无地址配置的安全处理。最终自动化状态以 [GitHub Actions](https://github.com/leenlbma/modelbridge/actions/workflows/ci.yml) 对应提交为准。

2026-10-17 本地 Python 3.12.13 / Node 24.19.0：58 项 Python 测试与 20 项 Node 测试全部通过；公开文件检查、JavaScript 与 zsh 入口语法检查通过。测试同时修正了测试用解释器位于含空格路径时的启动方式，覆盖原有 shell 引用与 PID 保持断言。

回归覆盖：

- 三种协议的文字、流式工具参数与结果回传，实际 LiteLLM 转换器配合模拟 HTTP。
- 管理/推理认证隔离、Host/Origin、请求大小、错误脱敏、无效响应与不完整 SSE。
- 取消、超时、推理期间拒绝切换，验证失败保留配置。
- 旧安装目录发现、schema-2 显式连接保留、无地址旧配置拒绝推断且不覆盖。
- 停服确认、安装失败回滚、离线环境检查、Python 复用、停服恢复与重复准备幂等性。
- Electron API allowlist、先检查服务身份再发送管理凭据、旧服务只读。
- 公开文件检查、版本一致性、源码包白名单及项目许可证随包分发。

本次未进行新的真实供应商请求、Claude Code 文件任务或全新 Mac 验收。

## v0.3.1 本机历史验收

54 项 Python 与 20 项 Node 测试通过。真实 Electron 窗口使用客户端 0.3.1 / 后台 0.3.0，直接进入连接页并显示无需下载或重新安装。

隔离 launchd 服务恢复只运行 start，未运行 uv/pip/install；第二次准备执行零命令，安装记录与 release 数量不变。验收结束后停用隔离服务，日常后台文件保持不变。DMG 完整性、ad-hoc 签名及源码包内容校验通过。

## 尚需验证

- 公共供应商真实账号及当前版本 Claude Code 文件任务。
- 没有既有开发环境的全新 Mac、重新登录后自启动。
- Gatekeeper、Developer ID 签名和公证。
- VPN/代理断线、公司设备管控与跨芯片环境。
- Claude Code CLI、Design、Cowork、图片、附件、长上下文。

模拟测试使用临时目录与合成凭据，不消耗模型额度。Linux 的安装器测试模拟 macOS 系统调用，不表示支持 Linux 客户端安装。
