# 快速上手指南 (Getting Started)

> 目标：在 **15 分钟内** 在一台全新 Windows 10/11 电脑上装好 UltimateDESIGN，并在**不填任何 API Key** 的情况下走通长春示范工程，再按需接入你自己的 DeepSeek Key。

---

## 1. 硬件与系统要求

| 项目 | 最低要求 | 推荐配置 |
|---|---|---|
| 操作系统 | Windows 10 / 11 (64-bit) | Windows 11 64-bit |
| 内存 | 8 GB | 16 GB+（3D 建筑体块更流畅） |
| 硬盘空间 | 2 GB 可用空间 | 5 GB+（留出导出图纸与多个工程库空间） |
| 独立显卡 | **不需要**（集成显卡即可运行全部 3D 沙盘、空间分析、AI 推演与图纸导出） | 仅当你自行在本地部署 Stable Diffusion WebUI 时才需要 NVIDIA 8GB+ 独显 |
| 网络 | **安装与演示模式完全不需要联网** | 联网使用个人 DeepSeek Key / OSM 抓取 / 百度街景 |

---

## 2. 方式 A：使用离线安装包（绝大多数课程设计 / 毕设同学选这个）

1. 前往仓库 **Releases** 页面下载 `UltimateDESIGN-Setup-7.1.0-x64.exe`（约 450 MB，已内嵌便携 Python 3.13 与 DuckDB 离线空间扩展）。
2. 双击运行安装向导，按默认路径（如 `C:\Program Files\UltimateDESIGN`）下一步完成安装。
   - 若出现 Windows SmartScreen「已保护你的电脑」提示，点击「更多信息 → 仍要运行」（个人学术安装包未购买商业代码签名证书，属正常现象；你可对照 `SHA256SUMS.txt` 校验文件完整性）。
3. 双击桌面 **UltimateDESIGN** 快捷方式启动（首次冷启动约 5–15 秒，程序会在 `%APPDATA%\UltimateDESIGN\workspace` 自动建立你的个人数据区，不会触发管理员权限报错）。

---

## 3. 方式 B：从源码运行（需要改代码 / 二次开发的同学选这个）

前置条件：已安装 **Python 3.13 (64-bit)**（[官方下载](https://www.python.org/downloads/release/python-31312/)，安装时勾选 *Add python.exe to PATH*）；如需修改 React 前端，还需安装 Node.js 22+。

在 PowerShell 中依次执行：

```powershell
git clone https://github.com/Chain813/urban-planning-system.git
cd urban-planning-system
.\scripts\setup_dev.ps1
.\start.bat
```

- `setup_dev.ps1` 会自动创建 `.venv`、安装锁定依赖、预装 DuckDB `spatial` 扩展并从模板生成 `.env`、`config/project.yaml`、`config/student_info.json`。
- 以后每次启动只需双击根目录的 **`start.bat`**。

---

## 4. 首次启动导览：零 API Key 离线演示模式

刚打开软件时，你不需要填任何密钥即可立即体验全部核心界面：

1. **顶部提示横幅**：顶部会出现浅黄色提示条「**离线演示模式** · 未配置 DeepSeek API Key：示范工程展示预置结果，新建其他城市地块使用本地规则草稿」（若你配备独立显卡并希望零费用本地推理，也可参阅 [本地 Ollama 零费用推理指南](./OLLAMA_GUIDE.md)）。
2. **浏览示范工程（长春伪满皇宫周边 170.2 公顷）**：
   - 点击顶部 **工作台 01（空间诊断）**：在 3D 地图上查看 110,289 栋建筑、开启/关闭空间句法与绿视率图层、点击任意高亮重点地块查看雷达图与 AHP-MPI 评分，并尝试拖动右上角**自定义建筑高度 / FAR 滑块**实时观察 3D 体块与超限高红色包络盒变化。
   - 点击顶部 **工作台 02（博弈与 AIGC）**：查看预置的三主体多轮协商记录、共识雷达图、用地平衡沙盘与重点地段更新方案。
   - 点击顶部 **工作台 03（图则与交付）**：查看 9 章节城市设计导则，点击一键导出 **AutoCAD 2000 DXF（含三维建筑厚度）**、**A3 规划图纸** 与 **Word 设计说明书**，确认导出目录正常打开。

---

## 5. 申请并配置你自己的 DeepSeek API Key（解锁实时 AI 推演）

> 本软件不内置公用付费 Key，由每位同学按需自行申请（DeepSeek 按量计费，完成一整套课程设计/毕设通常仅消耗几元人民币）。

1. 用浏览器打开 DeepSeek 开放平台：[https://platform.deepseek.com/api_keys](https://platform.deepseek.com/api_keys)
2. 注册登录后，充值少量余额（如 5–10 元即可用很久），点击「创建 API key」并复制生成的 `sk-...` 字符串（只显示一次，请妥善保存）。
3. 回到 UltimateDESIGN，点击右上角 **⚙️ 设置按钮**（或点击离线提示条右侧的「配置 API Key」）：
   - **大模型服务商**：保持 `DeepSeek (OpenAI 兼容)`
   - **API Base URL**：`https://api.deepseek.com/chat/completions`（或按界面默认值）
   - **API Key 密钥**：粘贴刚才复制的 `sk-...`
   - 同时可填写下方的**课程设计图签信息**（姓名、学号、学院、课程名，仅保存在你本机，自动注入 A3 图框与 Word 封面）。
4. 点击 **保存设置**。顶部的「离线演示模式」横幅会自动消失，此后所有 AI 诊断、博弈、导则与报告生成均由你的 Key 实时驱动。

---

## 6. 可选扩展配置

### 6.1 百度地图街景 AK（可选，BYOK）
- 本软件不预置街景照片与个人密钥。如需抓取自己基地的 4 方向街景图，前往 [百度地图开放平台控制台](https://lbsyun.baidu.com/apiconsole/key) 申请「服务端 AK」，填入设置页的「百度地图开放平台街景 AK」栏；
- 或者直接把你实地拍摄的街景照片放入本地文件夹，在 **工作台 01 → 资料资产 → 街景巡检** 中点击「挂载本地街景目录」即可离线使用。

### 6.2 AI 规划效果图生图（Google Gemini 免显卡云端 / 中转站 / 本地 SD）
- **方式一（推荐，无需独立显卡）：Google Gemini 云端生图 / 校园中转站**
  1. 自行前往 [Google AI Studio](https://aistudio.google.com/apikey) 申请 API Key，或直接使用课程中转站注册获取个人专属密钥（`ud_live_...`）与站点地址；
  2. 点击软件右上角 **⚙️ 设置** → 在「🎨 AI 规划效果图生图引擎」中粘贴密钥与接口地址，可在 **`标准主力 (Gemini Nano Banana 2.1)`** 与 **`终期精绘 (Gemini 3 Pro Image)`** 两档之间按需切换，点「测试连接」确认就绪（接入中转站时还会实时显示账户余额）后保存；
  3. 进入 **工作台 02 → 阶段 15 AI 规划效果图工坊**，按「选底图（地块三维白模 / 上传现状图 / 纯文字）→ 选风貌与中文描述 → 选画幅并一键生成」三步即可出图，并支持一键设为「阶段 10 改造前后卷帘对比图」。
- **方式二（本地独显）：Stable Diffusion WebUI**
  - 若本机配有 NVIDIA 8GB+ 独显并启动了 Automatic1111 / Forge WebUI（附加 `--api` 监听 `http://127.0.0.1:7860`），软件也可自动接入；未填密钥且未装 SD 时自动使用内置离线概念合成兜底，全程零报错。

---

## 下一步阅读

- 想做自己的城市地块？ 👉 [16 城新地块建库教程](./NEW_SITE_TUTORIAL.md)
- 想对照毕业设计任务书规划进度？ 👉 [毕业设计实战指南](./THESIS_GUIDE.md)
- 遇到报错？ 👉 [常见问题与排错 (FAQ)](./FAQ.md)
