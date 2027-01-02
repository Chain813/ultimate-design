# 维护与发版

[文档中心](../README.md) · [架构](ARCHITECTURE.md) · [贡献指南](../../CONTRIBUTING.md) · [版本记录](../../CHANGELOG.md)

## 选择交付方式

| 改动 | 适合的产物 | 检查重点 |
| --- | --- | --- |
| 只更新说明或示例 | 仓库文档；如需随安装器分发则另查打包清单 | 相对链接、截图、阶段 16 解析、安装包是否含目标文件 |
| 兼容现有外壳和 Python 依赖的前端或后端修复 | 热更新 ZIP 与清单 | 基础外壳接口、依赖兼容、升级和回退 |
| Electron 主进程、预加载桥、登录协议、运行时或新依赖 | 完整 Windows x64 安装器 | 安装启动、资源路径、服务、登录与升级 |
| 分发可读源码 | 源码骨架或学生目录 | 文件清单、媒体、数据量、隐私和可运行性 |

### 版本号与热更新规则（纯三段 SemVer + 解耦最低壳版本）

- **统一纯三段 SemVer（`MAJOR.MINOR.PATCH`，永久禁用 `-hot.N` 后缀）**：普通修复与增量功能递增 `PATCH`（如 `7.4.1 → 7.4.2`），重大功能递增 `MINOR`（`7.5.0`），跨代突破递增 `MAJOR`（`8.0.0`）。热更新包版本（`bundleVersion`）必须与 `__version__` 一致（例如 `7.4.2`），不再追加 `-hot.N`。
- **解耦 `MIN_SHELL_VERSION`**：[src/__version__.py](../../src/__version__.py) 单独维护 `MIN_SHELL_VERSION`（当前 `"7.4.0"`）。仅当 Electron 主进程/预加载桥或 Python 运行时出现破坏性变更时才上调该值；常规版本递增保持 `MIN_SHELL_VERSION` 不变，确保既有客户端全部走热更新而非弹窗要求重装安装器。
- **清单同步核对**：比对 [Python 版本](../../src/__version__.py)、[项目元数据](../../pyproject.toml)、[前端包](../../desktop/frontend/package.json)、[Electron 包](../../desktop/electron/package.json)及其锁文件与 [CITATION.cff](../../CITATION.cff)。发布成功后再向用户说明可下载的附件。

### 本地构建

先完成[环境初始化](GETTING_STARTED.md)和[贡献检查](../../CONTRIBUTING.md)。下方命令从仓库根目录执行，按需要选用。在独立构建目录中操作，脚本会更新打包暂存内容和 `release/` 下的输出。

```powershell
pnpm --dir desktop/frontend build
npm --prefix desktop/electron ci
.\.venv\Scripts\python.exe tools/build_desktop_release.py --target dir
```

[完整打包脚本](../../tools/build_desktop_release.py)接受 `dir`、`nsis` 和 `all`，并支持三种运行时分发模式：
- `--runtime-mode cas`（**CI 默认 · 推荐**）：跳过 `makensis`，直接由 `win-unpacked` 经 [cas_pack.py](../../tools/cas_pack.py) 切分为 4 个内容寻址 Zstd-19 外壳层（`electron` 89.3 MB / `demo-data` 31.7 MB / `native` 0.42 MB / 日常变动层 `app` **7.4 MB**）并配合 ~416 KB 纯 Rust 原生在线安装器 `native/ud_launcher/bin/ud-installer.exe` 与永久引导器 `ud-launcher.exe`（372 KB）发布至 `releases/cas/channel-stable.json`；客户端后台通过 [casUpdater.cjs](../../desktop/electron/casUpdater.cjs) 对未变层执行 **NTFS 零拷贝硬链接**、仅拉取变动层并在重启时 **1–2 秒 A/B 原子切换**（附 2 次崩溃自动回滚与任务栏固定绑定）。CI 侧启用 `--reuse-live-layers` + 多线程 `zstandard`，对 OSS 与 GitHub 双端均已存在的未变层实现 0 秒跳过重压与 0 秒跳过上传。
- `--runtime-mode slim`（按需兼容 NSIS）：生成不含内嵌 Python 的轻量化 NSIS 安装器，由 [runtimeManager.cjs](../../desktop/electron/runtimeManager.cjs) 首次拉取运行时包。
- `--runtime-mode bundled`（本地默认 / 断网合体包）：直接将精简 Python 3.13 与 DuckDB 空间扩展完整打入单文件 NSIS 安装器，适用于纯断网实验室。

独立精简桌面运行时包由 [runtime_pack.py](../../tools/runtime_pack.py) 根据 `requirements.lock.txt` 与桌面排除列表（剔除零后端引用的旧版 Streamlit/Plotly/PyDeck/测试包，完整校验保留 `markitdown`/`fitz`/`jieba`/`sklearn` 与 15 包 / 88 工具）生成确定性 `runtimeId`（如 `py313-desktop-win64-1cbf58d18eb5`），以 Zstd-19 压至约 **320 MB**（`.tar.zst`），仅在依赖变更时由 `release.yml` 重建并同步至阿里云北京 OSS（`releases/runtime/`）与 GitHub 预发布回退标签（`runtime-<runtimeId>`）。OSS 清理严格遵循**引用计数安全 GC**（仅删除不再被现役清单引用的孤立旧层，绝不因新版本自然超过 1 GB 而丢弃现役文件）。当前文档复制范围包含根目录 `LICENSE`、`SKILLS.md`、文档索引、现状页、`handover/` 和 `practitioner/`。

[增量打包脚本](../../tools/build_hot_bundle.py)读取已有前端构建，默认直接读取 `src/__version__.py` 的 `__version__` 与 `MIN_SHELL_VERSION`（纯三段 SemVer，不再使用 `-hot.N` 后缀），以下是本地试包参数示例：

```powershell
.\.venv\Scripts\python.exe tools/build_hot_bundle.py --bundle-version 7.4.2 --min-shell-version 7.4.0 --out-dir output/hot-check
```

检查 `UltimateDESIGN-HotUpdate-*.zip`、`hot-update-manifest.json`、包内元数据、下载地址与 SHA-256。清单默认将阿里云北京 OSS（`https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/<tag>/...`）写入主字段 `hotBundleUrl` / `installerUrl`，同时将 GitHub Releases 写入 `hotBundleMirrors` / `installerMirrors` 作为自动回退备用源（如需临时改为仅 GitHub 主源，可传 `--download-base-url github`）。默认排除片头媒体，确需更新时加 `--include-intro`。补丁包含前端资源和部分工作区文件，不能更换 Electron 主进程或嵌入 Python 环境。最低外壳版本由 `src/__version__.py` 中的 `MIN_SHELL_VERSION` 统一控制（发布工作流默认读取该常量，亦可通过 `min_shell_version` 输入显式覆盖），发布前核对生成值。

### 同步发布产物到阿里云北京 OSS（国内直连源）

[同步脚本](../../tools/sync_release_to_oss.py)采用标准库 HMAC-SHA1 + `requests` 实现零 SDK 上传，对超过 16 MB 的完整安装包自动启用 8 MB 并发分片上传，并遵循「先传版本化二进制 → `HEAD` 校验字节数 → 最后更新版本化与根目录 `hot-update-manifest.json`」的原子顺序，避免用户读到尚未就绪的清单。密钥仅通过环境变量读取，严禁写入仓库文件。

```powershell
# 1) 从本地目录或已有 GitHub Release 同步到阿里云北京 OSS（校验新版本 HTTP 200 后自动清理旧版本安装包，仅保留最新 1 个大版本）
$env:OSS_ACCESS_KEY_ID = "<your-ak-id>"
$env:OSS_ACCESS_KEY_SECRET = "<your-ak-secret>"
.\.venv\Scripts\python.exe tools/sync_release_to_oss.py --tag v7.4.0 --from-gh-release v7.4.0 --prune-old-versions --keep-versions 1

# 2) 免密钥巡检线上国内直连清单与下载链接（HTTP 200 与字节长度）
.\.venv\Scripts\python.exe tools/sync_release_to_oss.py --check-only --tag v7.4.0
```

在仓库 `Settings → Secrets and variables → Actions` 配置 `OSS_ACCESS_KEY_ID` 与 `OSS_ACCESS_KEY_SECRET` 后，[Release 工作流](../../.github/workflows/release.yml)中的 `sync-oss` 作业会在每次构建完成后自动把安装器、热更新包和清单同步至阿里云北京 OSS，并在新版本 `HEAD` 核验通过后自动删除旧版 `releases/<old-tag>/` 及当前版本已被取代的旧热更新 ZIP（GitHub Releases 仍永久保留历史版本归档）；另支持手动选择 `release_mode=sync-oss-only` 快速同步已有 GitHub Release。未配置密钥时该作业会自动跳过而不阻断构建。

## GitHub Actions 触发关系

[CI](../../.github/workflows/ci.yml)对主分支推送及拉取请求运行代码检查、测试和基础诊断。[Release](../../.github/workflows/release.yml)使用标签或手动触发。普通主分支提交不生成安装器。

| 触发 | 源码骨架 | 热更新 | Windows 分发产物 | 运行时包 (`runtime-pack`) |
| --- | --- | --- | --- | --- |
| 手动 `all`（默认 `cas`） | 是 | 是 | 5 层 Zstd-19 CAS + ~416 KB `UltimateDESIGN-Installer.exe` | 按 `requirements.lock.txt` 哈希自动探测，线上已存在则跳过 |
| 手动 `hot-only` | 否 | 是 | 否 | 跳过 |
| 手动 `full-only` | 否 | 否 | 按 `runtime_mode`（`cas`/`slim`/`bundled`）构建 | 仅在 `cas`/`slim` 且线上缺失时构建 |
| 手动 `runtime-only` | 否 | 否 | 否 | 强制重建并发布 Zstd-19 运行时包到 OSS + GitHub |
| 手动 `sync-oss-only` | 否 | 否 | 否 | 跳过 |

手动构建可将 `tag`、`bundle_version`、`min_shell_version` 留空（自动对齐 `v<__version__>`、纯三段 `<__version__>` 与 `MIN_SHELL_VERSION`），默认开启 `publish_to_release=true` 由 GitHub Actions 节点在 OSS 同步与 `cas_pack.py --check-only` 核验通过后直接推送至对应 GitHub Release（自动跳过 GitHub 已存在的未变 `.tar.zst` 层），无需本地二次上传。

## 发布前后核对

1. 用干净环境运行安装器，确认开场、长春工程、地图、导出和重启后项目状态。另用空白工程验证红线和缺层提示。
2. 检查 [hotUpdater.cjs](../../desktop/electron/hotUpdater.cjs) 的默认国内直连源、GitHub 自动回退、最低壳版本、摘要和版本比较。测试兼容补丁、主源失效自动回退、旧版本拒绝、启动确认和回退。保留上一个可用安装器。
3. 核对发布附件、下载清单和更新源实际指向。记录已验证的系统、版本、失败项和未覆盖的服务，避免将本地构建视为已发布。
4. 仅分发已检查的文件。`scripts/package_skeleton.py` 的默认 ZIP 和 `--student` 白名单不同，大文件可能被替代或排除。交付目标需单独执行[隐私检查](../../SECURITY.md)。
