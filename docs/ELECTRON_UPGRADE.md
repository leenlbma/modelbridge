# Electron 版本管理修复与 Mac 验收

核验日期：2026-12-12。基线：`main` 的 `f4cfed94870d813dd92ad1f1b4e8888abe38e1bb`。

## 目标与依据

主分支 npm 依赖为 44.7.1；[PR #6](https://github.com/leenlbma/modelbridge/pull/6) 仅将 `package.json` 与 `package-lock.json` 更新至 45.5.0。实际打包入口 `scripts/build_desktop.py` 从 `desktop/runtime.json` 选择并校验 42.11.15。因此 npm 升级没有更新最终应用里的 Electron。

本修复统一到 **45.7.0**。这是核验当日的[最新稳定版](https://releases.electronjs.org/release/v45.7.0)，发布于 2026-12-09，包含后续上游修复。官方[发布日程](https://releases.electronjs.org/schedule)显示 42 系列已于 2026-10-20 EOL；[支持政策](https://www.electronjs.org/docs/latest/tutorial/electron-timelines)为最近三个 stable major、各自最新 minor。45.5.0 是真实版本，但不是当前升级目标。

45.7.0 随附 Chromium 156.0.8078.129、Node 24.23.0。开发工具要求 Node >=22.12.0 与项目既有要求一致。应用继续限定 **macOS 14+、Apple Silicon**；uv bootstrap 仍为 arm64，不因 Electron 有 x64 发行包而扩展支持声明。

### 官方校验值

- [Electron Release](https://github.com/electron/electron/releases/tag/v45.7.0)
- [官方 SHASUMS256.txt](https://github.com/electron/electron/releases/download/v45.7.0/SHASUMS256.txt)
- [npm registry 元数据](https://registry.npmjs.org/electron/45.7.0)

```text
electron-v45.7.0-darwin-arm64.zip
SHA256: 6ccded869a1211225ae94258a0988429fe02aedbdafd979e09fb91c9445a01b3

SHASUMS256.txt 文件本身
SHA256: a04d985a0c34bad2136546036f81829eeed663423886b7cfab46595ea42da4fd

electron-45.7.0.tgz 的 npm integrity
sha512-NLIUxheb2Q0rw7f046PrNmL/ZcS16PVq3baFNS2qBkfnvB6W2KQc6vYxaUlbmWHHlQI7zagLGajCxzaXRwCxxw==
```

核验时实际下载了官方 arm64 ZIP（121,020,017 bytes）与 npm tarball，并分别计算 SHA256/SHA512；结果与官方发布元数据一致。读取 ZIP 内 Electron Framework 的版本为 45.7.0、Mach-O 架构为 arm64。这是归档验证，不代表已经运行 Mac 客户端。

## 自动检查与失败行为

`scripts/check_electron.py` 使用标准库，默认不联网。它核对 npm 依赖、lockfile 根依赖与实际 Electron 条目、官方 tarball URL、SHA512 integrity 格式、runtime 版本/平台/架构/文件名、官方 checksum URL、仓库内官方 checksum 原文、第三方许可证版本。npm tarball 的实际 integrity 由 `npm ci` 验证。

`desktop/runtime.json` 是打包 pin；npm 和许可证信息必须与其相同。`desktop/electron-v45.7.0-SHASUMS256.txt` 是官方文件的原样快照，供离线检查使用。构建不会自行抓取一个新 hash 来替代评审过的 pin。

检查接入 `npm test` 的 pretest、`npm start` 的 prestart、Linux/macOS CI、公开源码检查和 Python 打包入口。即便直接运行 Python 构建命令，也不能跳过版本核对。未来只修改 npm 的 Dependabot PR 将失败，维护者需连同 runtime、校验清单和许可证信息一起审查更新。

构建在下载、解压、删除旧构建输出前核对版本；归档在解压前按固定 SHA256 验证。显式 ZIP 缺失不触发下载；坏 ZIP 和坏缓存失败，不回退到其他版本。下载先写临时文件，成功校验才写入最终缓存；超时、响应中断和错误内容不会留下可误用的最终文件。应用内随附 runtime pin 和官方 checksum 快照以便检查。

开发启动同时检查已安装 npm 版本和已有 `dist/version`。只有完全未下载二进制的状态允许按需下载；残缺安装和 `ELECTRON_OVERRIDE_DIST_PATH` 覆盖被拒绝。按[官方 42 迁移说明](https://github.com/electron/electron/blob/v45.7.0/docs/breaking-changes.md)，Electron 二进制在首次启动时下载，旧 `ELECTRON_SKIP_BINARY_DOWNLOAD` 已移除；CI 保留 `npm ci --ignore-scripts`，不运行 Electron。

## 必须一起修复的应用兼容性问题

Electron 44 起，[clipboard.writeText 返回 Promise](https://github.com/electron/electron/blob/v45.7.0/docs/breaking-changes.md#api-changed-clipboard-module-rearchitected-to-align-with-the-w3c-clipboard-api)。原 `bridge:copy` 会立即返回成功。本次改为等待写入完成，失败返回 `false`；原有 IPC 来源校验和 4096 字符限制保持。页面已能处理 `false`，无需放宽权限。

Electron 45 移除了 sandbox preload 的部分 Node shim。当前 preload 只 require Electron，没有依赖被移除的 shim。回归测试执行实际 main/preload 代码并模拟 Electron host，覆盖复制的等待与失败、所有受保护 IPC 拒绝不可信来源、窗口 sandbox/contextIsolation、导航/webview/权限拒绝、协议资源白名单与 CSP。它们不替代真实 Electron 验收。

## Mac 验收命令

以下在仓库根目录、Apple Silicon macOS 14+ 执行。使用 Python 3.12、Node >=22.12.0。每一步成功后继续；本节命令是待执行验收步骤，不是通过记录。

### 1. 核对配置与运行回归

```sh
python3.12 -m venv .venv
. .venv/bin/activate
.venv/bin/python -m pip install -r requirements.lock
npm ci --ignore-scripts
npm run check:electron
python3 scripts/check_electron.py --installed --verify-official
LITELLM_LOCAL_MODEL_COST_MAP=True .venv/bin/python -m unittest discover -s tests -v
npm test
python3 scripts/check_public.py
```

预期所有命令退出码为 0。若本机 SOCKS 环境变量使模拟 HTTP 测试因缺少 `socksio` 在建 client 时失败，可仅为这次模拟测试增加 `NO_PROXY='*' no_proxy='*'` 后重跑并记录原因；不修改应用的代理行为，不借此运行真实供应商请求。

### 2. 构建 ZIP、DMG 与核对实际运行时

```sh
python3 scripts/build_desktop.py --dmg
MB_APP_VERSION="$(node -p 'require("./package.json").version')"
MB_ARTIFACT="ModelBridge-${MB_APP_VERSION}-macOS-arm64"
MB_APP="$PWD/desktop-dist/$MB_ARTIFACT/ModelBridge.app"

codesign --verify --deep --strict "$MB_APP"
hdiutil verify "$PWD/desktop-dist/$MB_ARTIFACT.dmg"
(cd desktop-dist && shasum -a 256 -c SHA256SUMS.txt)

python3 - "$MB_APP" <<'PY'
import json
from pathlib import Path
import plistlib
import sys
app = Path(sys.argv[1])
pin = json.loads((app / 'Contents/Resources/app/desktop/runtime.json').read_text())
framework = app / 'Contents/Frameworks/Electron Framework.framework/Versions/A/Resources/Info.plist'
info = plistlib.loads(framework.read_bytes())
assert info['CFBundleVersion'] == pin['version'], (info['CFBundleVersion'], pin['version'])
print('Packaged Electron Framework:', info['CFBundleVersion'])
PY
file "$MB_APP/Contents/MacOS/ModelBridge"
```

预期 Framework 为 45.7.0、可执行文件包含 arm64，签名/DMG/hash 校验成功。不要用顶层应用 Info.plist 的 `CFBundleVersion` 判断 Electron 版本；该字段已被打包器改成 ModelBridge 版本。

如果已经下载官方 ZIP，可显式使用 `--electron-zip /绝对路径/electron-v45.7.0-darwin-arm64.zip`。该输入仍必须通过固定 hash，不接受绕过校验的选项。

### 3. 用独立目录和标签做 GUI / 生命周期验收

```sh
MB_ACCEPTANCE_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/modelbridge-electron45.XXXXXX")"
MB_ACCEPTANCE_LABEL="com.modelbridge.acceptance.electron45.$(date +%s).$$"
open -n "$MB_APP" --args \
  "--service-dir=$MB_ACCEPTANCE_ROOT/service" \
  "--setup-label=$MB_ACCEPTANCE_LABEL"
```

同时使用两个参数，使首次安装、停止和恢复都针对验收后台。不要把日常服务目录或标签填入这里。

验收时逐项记录结果：

1. 窗口/本地页面正常显示；菜单、菜单栏图标与 Dock 能恢复窗口。
2. 隔离目录首次准备成功；没有模型 Key 也能检查客户端与本地服务生命周期。
3. 页面“复制”后在本地文本编辑器粘贴核对内容，确认成功提示与完成时点一致。
4. 导出保存与取消均正常，导出不包含管理 token 或模型 Key。
5. 关闭窗口、退出客户端均不停止后台；再次打开仍连接同一隔离后台。
6. 从隔离窗口“状态与帮助”停用后台，再恢复时复用已有安装；日常后台不受影响。

验收后在该隔离窗口停用后台并退出；保留验收目录以便排错。没有必要关闭 Gatekeeper、取消 sandbox 或使用真实模型账号。

## 后续升级流程

1. 选择仍受官方支持的稳定版本，阅读跨 major 迁移条目，核对应用最低系统版本与 bootstrap 架构。
2. 用 `npm install --save-dev --save-exact --package-lock-only --ignore-scripts electron@目标版本` 更新 npm pin 与锁文件；核对 lock diff，避免无关依赖变化。
3. 从该官方 Release 下载 `SHASUMS256.txt` 原文到 `desktop/electron-v目标版本-SHASUMS256.txt`，更新 runtime 所有字段和第三方许可证版本/链接。精确匹配 `electron-v目标版本-darwin-arm64.zip`，不要匹配 chromedriver、symbols 或其他架构。
4. 运行 `python3 scripts/check_electron.py --verify-official`、全部回归、源码检查，再按上面的 Mac 步骤验收。更新文档版本说明，删除不再引用的旧 checksum 快照。
5. 人工审查后另行决定合并、应用版本号、tag 和预发布。这次补丁不包含发布操作；ad-hoc 签名不等于 Developer ID 签名或公证。
