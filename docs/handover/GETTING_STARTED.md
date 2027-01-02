# 安装、启动与第一次检查

[文档中心](../README.md) · [工作室手册](USER_GUIDE.md) · [故障排除](FAQ.md)

## 选择启动方式

| 方式 | 适合的场景 | 需要准备 |
| --- | --- | --- |
| Windows x64 安装器 | 日常使用桌面工作台 | 在线安装器或对应版本完整分发包 |
| 源码 + Electron | 修改程序，调试桌面菜单、文件选择或账号授权 | Python 3.13、Node.js 24、pnpm 11、npm |
| 源码 + 本机浏览器 | 运行地图、检查接口、调试前端 | 同上，可跳过 Electron 依赖安装 |

### 使用安装器

1. 下载 [Windows 在线安装器](https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/UltimateDESIGN-Installer.exe)，或打开 [GitHub Releases](https://github.com/Chain813/ultimate-design/releases) 选择含安装器的版本。只有热更新 ZIP 时需已有兼容外壳。
2. 如有同版 `SHA256SUMS.txt`，可在下载目录用 `Get-FileHash -Algorithm SHA256 -Path .\UltimateDESIGN-Installer.exe` 核对摘要。
3. 选择安装目录，预留外壳、运行时、下载缓存和工程所需空间。安装用时由网络和磁盘决定。离线环境需提前备好与安装器匹配的完整分层文件，云模型和在线取数另需联网。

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

## 第一次交给 Agent 做什么

按 `Ctrl+K` 搜索「打开规划智能体编排工作站」。在「自主规划 Agent」选择「只读勘察」，请它列出当前工程、红线来源、道路条数和缺失图层，和刚才的人工检查比对。需要配置文本模型，云端调用可能收费。接着做[选址比较](AGENT_GUIDE.md)。

## 升级与保留工程

关掉工作台后备份[工程与输出目录](DATA_SOURCES.md)。在「设置 → 版本与更新」核对外壳与已加载更新。重启后检查实际版本和原工程。遇到异常时记录版本、安装方式与报错，见[排错指南](FAQ.md)。
