# 维护与发版

[文档中心](../README.md) · [架构](ARCHITECTURE.md) · [贡献指南](../../CONTRIBUTING.md) · [版本记录](../../CHANGELOG.md)

## 选择交付方式

| 改动 | 适合的产物 | 检查重点 |
| --- | --- | --- |
| 只更新说明或示例 | 仓库文档；如需随安装器分发则另查打包清单 | 相对链接、截图、阶段 16 解析、安装包是否含目标文件 |
| 兼容现有外壳和 Python 依赖的前端或后端修复 | 热更新 ZIP 与清单 | 基础外壳接口、依赖兼容、升级和回退 |
| Electron 主进程、预加载桥、登录协议、运行时或新依赖 | 完整 Windows x64 安装器 | 安装启动、资源路径、服务、登录与升级 |
| 分发可读源码 | 源码骨架或学生目录 | 文件清单、媒体、数据量、隐私和可运行性 |

### 版本核对

比对 [Python 版本](../../src/__version__.py)、[项目元数据](../../pyproject.toml)、[前端包](../../desktop/frontend/package.json)和 [Electron 包](../../desktop/electron/package.json)。检查相应锁文件。区分应用版本、外壳版本、补丁版本和发布标签。发布成功后再向用户说明可下载的附件。

### 本地构建

先完成[环境初始化](GETTING_STARTED.md)和[贡献检查](../../CONTRIBUTING.md)。下方命令从仓库根目录执行，按需要选用。在独立构建目录中操作，脚本会更新打包暂存内容和 `release/` 下的输出。

```powershell
pnpm --dir desktop/frontend build
npm --prefix desktop/electron ci
.\.venv\Scripts\python.exe tools/build_desktop_release.py --target dir
```

[完整打包脚本](../../tools/build_desktop_release.py)接受 `dir`、`nsis` 和 `all`，并支持两种运行时封装模式：
- `--runtime-mode slim`（CI 默认）：仅内置 `runtime-manifest.json`，生成约 **256 MB** 的轻量化安装器（~690 个文件，跳过运行时重建时常规全量构建仅数分钟完成）；客户端首次启动时由 [runtimeManager.cjs](../../desktop/electron/runtimeManager.cjs) 自动从阿里云北京 OSS（失败回退 GitHub Releases）断点续传拉取并强校验一次独立的 Python 3.13 + DuckDB 空间算力运行时包（约 **447 MB** `.tar.gz`），通过 Unicode 安全的 Windows 原生 `tar.exe` 管道直接解压到用户所选安装盘（`resources/runtime-packs/<runtimeId>`），后续永久离线运行；在后续大版本原地升级时由 [installer.nsh](../../desktop/electron/build/installer.nsh) 通过同盘 NTFS 零拷贝重命名保留该运行时并自动清理 C 盘升级缓存。
- `--runtime-mode bundled`（本地默认 / 离线合体包）：直接将便携 Python 3.13 与 DuckDB 空间扩展完整打入安装器，适用于纯断网实验室分发。

独立运行时包由 [runtime_pack.py](../../tools/runtime_pack.py) 根据 `requirements.lock.txt` 生成确定性 `runtimeId`，仅在 Python 依赖锁文件变更时由 `release.yml` 的 `runtime-pack` 作业重建并同步至阿里云北京 OSS（`releases/runtime/`，自动保留最新运行时包）与 GitHub 预发布回退标签（`runtime-<runtimeId>`）。可在本地用 `.\.venv\Scripts\python.exe tools/runtime_pack.py --print-id` 与 `--check-live` 核对线上运行时包状态。当前文档复制范围包含根目录 `LICENSE`、`SKILLS.md`、文档索引、现状页、`handover/` 和 `practitioner/`。仓库链接与附加手册可能只在源码中存在。

[增量打包脚本](../../tools/build_hot_bundle.py)读取已有前端构建，以下是本地试包参数示例，版本号仅示意。

```powershell
.\.venv\Scripts\python.exe tools/build_hot_bundle.py --bundle-version 7.3.0-hot.1 --min-shell-version 7.3.0 --out-dir output/hot-check
```

检查 `UltimateDESIGN-HotUpdate-*.zip`、`hot-update-manifest.json`、包内元数据、下载地址与 SHA-256。清单默认将阿里云北京 OSS（`https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/<tag>/...`）写入主字段 `hotBundleUrl` / `installerUrl`，同时将 GitHub Releases 写入 `hotBundleMirrors` / `installerMirrors` 作为自动回退备用源（如需临时改为仅 GitHub 主源，可传 `--download-base-url github`）。默认排除片头媒体，确需更新时加 `--include-intro`。补丁包含前端资源和部分工作区文件，不能更换 Electron 主进程或嵌入 Python 环境。最低外壳版本应按实际依赖确定。工作流调用构建脚本时已自动对齐当前壳版本，发布前核对生成值。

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

| 触发 | 源码骨架 | 热更新 | Windows 安装器 | 运行时包 (`runtime-pack`) |
| --- | --- | --- | --- | --- |
| 手动 `all`（默认 `slim`） | 是 | 是 | 是（~256 MB 轻量化） | 按 `requirements.lock.txt` 哈希自动探测，线上已存在则跳过 |
| 手动 `hot-only` | 否 | 是 | 否 | 跳过 |
| 手动 `full-only` | 否 | 否 | 是 | 仅在 `slim` 且线上缺失时构建 |
| 手动 `runtime-only` | 否 | 否 | 否 | 强制重建并发布到 OSS + GitHub |
| 手动 `sync-oss-only` | 否 | 否 | 否 | 跳过 |

手动构建可将 `tag` 留空（自动对齐当前壳版本），重打完整安装器时建议使用 `release_mode=all` 以便自动将最新 `installerSha256` 同步回填进 `hot-update-manifest.json`；默认开启 `publish_to_release=true` 由 GitHub Actions 节点在 OSS 同步核验通过后直接推送至对应 GitHub Release，无需本地二次上传。手动设置 `bundle_version` 可避免将标签文本误用为补丁版本。

## 发布前后核对

1. 用干净环境运行安装器，确认开场、长春工程、地图、导出和重启后项目状态。另用空白工程验证红线和缺层提示。
2. 检查 [hotUpdater.cjs](../../desktop/electron/hotUpdater.cjs) 的默认国内直连源、GitHub 自动回退、最低壳版本、摘要和版本比较。测试兼容补丁、主源失效自动回退、旧版本拒绝、启动确认和回退。保留上一个可用安装器。
3. 核对发布附件、下载清单和更新源实际指向。记录已验证的系统、版本、失败项和未覆盖的服务，避免将本地构建视为已发布。
4. 仅分发已检查的文件。`scripts/package_skeleton.py` 的默认 ZIP 和 `--student` 白名单不同，大文件可能被替代或排除。交付目标需单独执行[隐私检查](../../SECURITY.md)。
