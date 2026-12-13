# 安全与隐私政策 (Security & Privacy Policy)

## 1. 安全架构与本地隐私设计

**UltimateDESIGN** 面向高校教学与城乡规划涉密/内部项目设计，默认采用 **「本地优先、凭据隔离、零遥测」** 原则：

1. **凭据与密钥本地隔离（BYOK）**
   - 所有第三方 API 密钥（`DEEPSEEK_API_KEY`、`GEMINI_API_KEY`、`BAIDU_MAP_AK`、自定义 LLM / 生图网关密钥）及课程图签（姓名/学号/院校）仅保存在用户本机目录 `~/.ultimatedesign/config.json` 或未纳入 Git 的本地 `.env` 文件中。
   - 前端设置界面通过后端掩码接口读取密钥状态，不将明文密钥写入工程目录、导出图册或 DuckDB 项目库。
   - 在 `05 地段生形` / 设置面板中**切换生图服务网关域名**时（例如从 Google 官方切换至 UrbanDraw 中转），系统会自动清空原网关已存密钥，防止密钥跨域名误发。
2. **本地 Sidecar 回环鉴权**
   - Electron 主进程启动本地 FastAPI 空间算力内核时，自动生成 256-bit 随机 `UD_SESSION_TOKEN` 并绑定 `127.0.0.1` 随机空闲端口，所有 API 与 SSE 流式请求均经由 `X-UD-Token` / `Authorization: Bearer` 校验，阻止局域网或本机其他网页跨站调用。
3. **增量热更新完整性与防穿越校验 (`hotUpdater.cjs`)**
   - 热更新包（`.zip`）下载后强制执行 **整包 SHA-256 校验**、**逐条目 CRC-32 校验**、**`zip-slip` 路径越界拦截** 与 **`minShellVersion` 内核兼容性核验**。
   - 若热更新包导致连续 **2 次**未能触发前端正常启动确认（`confirmHotBundleBoot`），启动器自动回退至程序内置稳定版本。
4. **纯内网与数据合规边界**
   - 核心 GIS 空间计算、空间句法、用地平衡、9 章节导则与 DXF/A3/Word 导出均可在**完全断网环境**下运行；配合本地 [Ollama](./docs/handover/OLLAMA_GUIDE.md) 可实现 AI 推演零数据出境。
   - 仅当用户主动配置并触发云端大模型或云端 AI 生图时，对应文本提示词或用户选定的参考底图才会发送至用户自行配置的 API 网关。

---

## 2. 仓库提交与发版安全门禁

任何向公开仓库提交代码、文档或打包分发的操作，必须先通过仓库内置安全扫描：

```powershell
python tools/secret_scan.py --strict-handover
python scripts/check_docs_links.py
```

扫描范围涵盖常见服务商 Key 前缀（`sk-`、`AIzaSy`、`ud_live_`、`Baidu_Map_AK`）、明文 `api_key`/`token` 赋值以及本地个人绝对路径硬编码。

---

## 3. 安全漏洞报告方式

如果你发现以下问题：
- 密钥/个人信息意外泄露或落入版本历史；
- 本地 Sidecar 鉴权绕过、热更新 ZIP 解压越界或任意文件读写风险；
- 第三方依赖存在高危已知漏洞（CVE）；

**请勿直接发布公开 Issue。** 请通过以下私密渠道联系维护者：
- 优先使用 GitHub 仓库的 [**Private Vulnerability Reporting (Security Advisories)**](https://github.com/Chain813/urban-planning-system/security/advisories/new) 提交加密报告；
- 请在报告中写明复现步骤、涉及版本（外壳版本与热更新版本）、受影响模块及可能的修复建议。我们将在确认后尽快发布轻量热更新或安全修复版本。
