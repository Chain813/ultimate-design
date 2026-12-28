# 安装、启动与第一次检查

[文档中心](../README.md) · [工作室手册](USER_GUIDE.md) · [故障排除](FAQ.md)

## 选择启动方式

| 方式 | 适合的场景 | 需要准备 |
| --- | --- | --- |
| Windows x64 安装器 | 日常使用桌面工作台 | 发布页中的 Setup EXE |
| 源码 + Electron | 修改程序，调试桌面菜单、文件选择或账号授权 | Python 3.13、Node.js 24、pnpm 11、npm |
| 源码 + 本机浏览器 | 运行地图、检查接口、调试前端 | 同上，可跳过 Electron 依赖安装 |

### 使用安装器

1. **国内校园网与个人网络推荐优先使用阿里云北京 OSS 直连**：直接下载 [UltimateDESIGN-Setup-7.4.0-x64.exe（国内直连）](https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.4.0/UltimateDESIGN-Setup-7.4.0-x64.exe) 与 [SHA256SUMS.txt](https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.4.0/SHA256SUMS.txt)。海外或备用通道可打开 [GitHub Releases](https://github.com/Chain813/ultimate-design/releases) 展开对应版本附件。仅含热更新 ZIP 的发布记录需要已有兼容桌面程序，首次安装请使用 `UltimateDESIGN-Setup-…-x64.exe`。
2. 如有同版 `SHA256SUMS.txt`，可在下载目录用 `Get-FileHash -Algorithm SHA256 -Path .\UltimateDESIGN-Setup-*-x64.exe` 逐个核对文件名和摘要。
3. 运行安装器（轻量化版本约 **256 MB**），首次安装可自由选择安装盘符与目录（如 `D:\` 或 `E:\`，支持中文路径），后续版本升级会自动跳过路径选择、直接解压到原目标盘并清理升级缓存，不占 C 盘临时空间。首次启动时客户端会自动从阿里云北京 OSS 国内直连源（失败自动回退 GitHub Releases，支持断点续传、SHA-256 校验与断网环境本地 `.tar.gz` 离线导入）一次性拉取 Python 3.13 + DuckDB 空间算力底座（约 **447 MB**）到所选安装盘；完成后永久离线可用，后续客户端大版本升级通过同盘零拷贝保留该运行时，无需重复下载。进入开场后可点「跳过」，也可勾选「下次跳过开场」。工具栏可重播。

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

关掉工作台后备份[工程与输出目录](DATA_SOURCES.md)。在桌面设置中找到「版本与更新」，可检查更新、切换启动时自动检查或导入发布方提供的本地 ZIP。桌面端默认优先连接**阿里云北京 OSS 国内直连源**（`https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/hot-update-manifest.json`），若主源不可达会自动回退至 GitHub Releases 备用源；此前旧版本已保存默认 GitHub 地址的用户在升级到新版外壳后会自动迁移到国内优先源。无论小补丁（热更新 ZIP）还是大版本（完整安装器），Windows 客户端均支持**直接在客户端内断点续传下载并完成 SHA-256 强校验，点击「重启并自动更新」即可静默原地升级并重新启动**，无需经由浏览器手动下载运行；如遇特殊环境限制，亦保留「浏览器下载」与「备用源」入口。遇到问题时记录外壳和补丁版本，见[排错指南](FAQ.md)。
