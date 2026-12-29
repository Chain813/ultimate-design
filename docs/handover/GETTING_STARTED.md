# 安装、启动与第一次检查

[文档中心](../README.md) · [工作室手册](USER_GUIDE.md) · [故障排除](FAQ.md)

## 选择启动方式

| 方式 | 适合的场景 | 需要准备 |
| --- | --- | --- |
| Windows x64 安装器 | 日常使用桌面工作台 | 发布页中的 Setup EXE |
| 源码 + Electron | 修改程序，调试桌面菜单、文件选择或账号授权 | Python 3.13、Node.js 24、pnpm 11、npm |
| 源码 + 本机浏览器 | 运行地图、检查接口、调试前端 | 同上，可跳过 Electron 依赖安装 |

### 使用安装器

1. **国内校园网与个人网络推荐优先使用阿里云北京 OSS 直连**：直接下载仅 **~416 KB** 的原生在线安装器 [UltimateDESIGN-Installer.exe（国内直连）](https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/UltimateDESIGN-Installer.exe) 与 [SHA256SUMS.txt](https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.4.0/SHA256SUMS.txt)。海外或备用通道可打开 [GitHub Releases](https://github.com/Chain813/ultimate-design/releases) 展开对应版本附件。仅含热更新 ZIP 的发布记录供旧版兼容外壳增量加载，首次安装请直接运行 `UltimateDESIGN-Installer.exe`。
2. 如有同版 `SHA256SUMS.txt`，可在下载目录用 `Get-FileHash -Algorithm SHA256 -Path .\UltimateDESIGN-Installer.exe` 核对摘要。
3. 运行 `UltimateDESIGN-Installer.exe`，自由选择安装盘符与目录（默认优先推荐非系统盘如 `D:\UltimateDESIGN`，支持中文路径），点击「立即安装」即自动检查剩余空间并 5 路并发直连阿里云北京 OSS（失败自动回退 GitHub Releases，支持 HTTP Range 断点续传与同目录本地 `.tar.zst` 离线包识别），一次性拉取并 Zstd 流式解压全部外壳分层（128.8 MB）与精简 Python 3.13 + DuckDB 空间算力底座（320.2 MB，合计约 **449 MB**）。安装完成即**直达三维工作台**（无需等待片头动画或二次下载运行时），此后永久离线可用。

### 从源码启动

在仓库根目录打开 PowerShell。以下步骤按[发布工作流](../../.github/workflows/release.yml)的工具版本编写。初次安装需要下载依赖。

```powershell
py -3.13 --version
node --version
pnpm --version
.\scripts\setup_dev.ps1
npm --prefix desktop/electron ci
.\start.bat
```

[初始化脚本](../../scripts/setup_dev.ps1)优先找 `py -3.13`，也可使用仓库内的便携 Python 或 PATH 中的 3.13。它创建 `.venv`，安装锁定依赖，检查 DuckDB Spatial，在文件缺失时复制 `.env`、`config/project.yaml` 和 `config/student_info.json` 模板。已有前端 `dist/index.html` 时会跳过构建。脚本没有执行 Electron 目录下的 `npm ci`，因此桌面开发需单独执行上面的 npm 命令。

- 仅运行浏览器版时，完成初始化后执行 `.\start.bat --server-only`，打开 [http://127.0.0.1:8765/](http://127.0.0.1:8765/)。终端保持打开，结束时按 `Ctrl+C`。
- 端口被占用时执行 `.\start.bat --web --port 8877`，同步把浏览器地址改为 `http://127.0.0.1:8877/`。桌面外壳会自行分配后端端口。
- [启动器](../../run_desktop.py)在符合条件时复用 `release/win-unpacked` 下的程序，其次查找 Electron，找不到时启动本机服务。修改前端后可执行 `.\start.bat --rebuild-frontend`。
- 仅准备 Python 环境可用 `-SkipFrontend`。`-Offline` 跳过 pip 下载，前提是已有依赖。`-ForceRebuildVenv` 会删除并重建现有虚拟环境。

## 第一次打开后，做三个检查

1. **项目是否正确**　顶栏选择长春伪满皇宫周边街区更新示范工程。「项目概览」可看到融合地块和路网轴线。仓库初始样例为 5 块、1,062 段。已有工程或重新计算后的数字可能不同。
2. **地图是否可用**　打开「空间诊断 → 空间句法」。等图层加载后拖动、缩放地图，查看右侧 R400m、R800m、Rn 和 Choice。初始结果可能来自随仓库提供的缓存。
3. **能否找到输出**　进入「导则与交付 → 图册导出」，选 `DR_005`，依次尝试「渲染单图」「拼装 A3 图框」。打开返回的 PNG，核对范围和图签。浏览器版可通过预览或下载链接取文件。

上述检查不要求配置云模型。需要模型时，按 `Ctrl+,` 分别设置文本和生图服务。文本可选 UrbanDraw、DeepSeek、通义千问、OpenAI 兼容接口或[本地 Ollama](OLLAMA_GUIDE.md)。图像和视频配置见[画室指南](AIGC_STUDIO_GUIDE.md)。请先查看[数据与网络说明](DATA_SOURCES.md)。原生文件选择、系统浏览器账号授权、热更新和副屏管理依赖 Electron，浏览器中的行为会有所不同。

## 升级与保留工程

关掉工作台后备份[工程与输出目录](DATA_SOURCES.md)。在桌面设置中找到「版本与更新」，可查看当前槽位版本、检查更新或切换启动时自动检查。桌面端默认优先连接**阿里云北京 OSS 国内直连源**（A/B 分层频道 `https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/channel-stable.json` 与兼容热更清单 `https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/hot-update-manifest.json`），主源不可达时自动回退至 GitHub Releases。采用新架构安装后，无论前端、后端、Rust 网关还是 Electron 外壳更新，均会在后台静默仅拉取变动分层（日常仅 **~7.4 MB**），未变分层通过 **NTFS 硬链接 0 字节复用**进新槽位，100% SHA-256 校验就绪后只需点击「重启并自动更新」即可 **1–2 秒完成 A/B 原子切换**（连续启动异常时自动 1 毫秒回滚旧槽）；旧版 NSIS 安装用户点一次端内更新也会原地静默迁移至 A/B 架构，无需手动重选盘符。遇到问题时记录外壳和补丁版本，见[排错指南](FAQ.md)。
