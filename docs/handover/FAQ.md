# 常见问题与排错指南 (FAQ & Troubleshooting)

---

## 1. 安装与启动类

### Q1：双击安装包时 Windows 提示「Windows 已保护你的电脑」或杀毒软件报毒？
- **原因**：本软件为高校学术开源打包，未购买商业 EV 代码签名证书，Windows Defender SmartScreen 与部分国产杀毒软件会对新编译的 `.exe` 发出未知发布者警告。
- **解决**：
  1. 先核对安装包与 Releases 中 `SHA256SUMS.txt` 的哈希是否一致（PowerShell 运行 `Get-FileHash UltimateDESIGN-Setup-7.1.0-x64.exe -Algorithm SHA256`）；
  2. 点击 SmartScreen 弹窗的「更多信息 → 仍要运行」；如被 360/火绒拦截，将安装目录添加至信任区。

### Q2：启动后长时间卡在加载画面或闪退，去哪里看日志？
- **安装版日志路径**：`%APPDATA%\UltimateDESIGN\logs\`（在资源管理器地址栏直接粘贴回车即可打开）
- **源码版日志路径**：仓库根目录下的 `logs/` 文件夹
- 提 Issue 反馈 Bug 时，请一并附上最新的 `.log` / `.err.log` 文件末尾 50 行。

### Q3：提示端口被占用（如 `8765`）或软件已在运行？
- 桌面端内置单实例锁并自动寻找空闲回环端口；若异常残留后台 Python 进程，打开任务管理器结束残留的 `UltimateDESIGN.exe` 或 `python.exe` 后重新启动即可。
- 源码模式可用 `--port` 手动换端口：`.venv\Scripts\python.exe run_desktop.py --server-only --port 8799`。

---

## 2. API Key 与离线模式类

### Q4：没有 DeepSeek API Key 能不能用来做课程设计？
- **可以。** 离线演示模式下，所有 GIS 空间融合、空间句法、AHP-MPI 评估、16 城建库、3D 参数化控规体块、日照阴影、DXF 导出与 A3 矢量绘图**100% 离线本地运行，无需任何 Key**；AI 文本类阶段在长春示范工程中展示高质量预置结果，在新城市工程中展示结构化规则草稿。
- 仅当你希望让大模型针对你的自定义地块撰写个性化诊断、博弈发言、导则与报告正文时，才需要填入个人 DeepSeek Key。

### Q5：填了 DeepSeek Key 还是提示 401 / 超时 / 余额不足？
- **401 Unauthorized**：检查 Key 是否多复制了空格，或在 DeepSeek 控制台是否被误删。
- **402 / Insufficient Balance**：DeepSeek 开放平台新账号需少量充值（例如 5 元）才能调用 API。
- **超时 / 连接失败**：检查本机是否开启了失效的系统代理；若校园网不稳定，可在 `config/config.yaml` 中把 `engines.llm.timeout` 从 `120` 调大到 `240`。

### Q6：街景巡检里看不到照片？
- 为遵守地图平台版权条款，软件**不内置**百度街景照片与作者个人 AK。
- 请在右上角 **⚙️ 设置** 中填入你自己在百度地图开放平台申请的「服务端 AK」在线抓取，或在 **工作台 01 → 资产 → 街景巡检** 中直接选择你本地存放实地调研照片的文件夹。

---

## 3. 3D 地图、性能与源码开发类

### Q7：3D 地图底图加载缓慢或纯白，是卡死了吗？
- 在断网或无法访问外部瓦片服务器时，3D 地图会自动切换为**离线纯矢量底图模式**，建筑体块、路网、水系与重点地块均由本地 DuckDB MVT 瓦片直出，不受断网影响。
- 若拖动 3D 旋转感觉帧率受限，可在桌面端顶部菜单栏开启「**解除 VSync 帧率封顶**」（支持 120/144/240Hz 显示器原生高刷）。

### Q8：从源码运行 `pytest` 或启动时报错 `Failed to download extension "spatial"`？
- **原因**：DuckDB 首次加载 `spatial` 扩展需要本地已存在 `spatial.duckdb_extension`，断网环境下自动下载会失败。
- **解决**：
  1. 联网运行一次 `.\scripts\setup_dev.ps1`，脚本会自动将扩展安装到 `~/.duckdb/extensions/`；
  2. 如果完全断网，可从已安装的桌面版目录 `resources\runtime\duckdb_extensions\` 复制整个文件夹到 `~/.duckdb/extensions/`，或设置环境变量 `UD_DUCKDB_EXT_DIR` 指向该目录。

### Q9：我在新建的城市工程里看到了长春的数据怎么办？
- 请检查新建工程时是否误勾选了「复制长春示范库全量 11 万栋建筑底座」。删除该误建工程，重新新建并**取消勾选**该复选框即可彻底隔离。

### Q10：为什么仓库里没有 `docs/essays/` 里的 20 篇论文和几个 GB 的原始全国路网？
- 为遵守学术论文版权并避免仓库膨胀超过 GitHub 限制，知网 PDF 仅提供 [参考文献清单 (REFERENCES.md)](./REFERENCES.md) 供自行检索下载；原始 GB 级公开地理数据的获取方式见 [数据来源说明 (DATA_SOURCES.md)](./DATA_SOURCES.md)。
