# 本地 Ollama 零费用大模型接入指南

> 如果你的笔记本或台式机配备 **独立显卡（推荐 ≥ 8 GB 显存）** 或 **Apple Silicon / 16 GB 以上统一内存**，可以通过 **Ollama** 在本地免费运行中文开源大模型，完全无需申请云端 API Key，且所有规划调研文本与未公开方案均保留在本机。

---

## 1. 安装 Ollama 并拉取中文推荐模型

1. 前往官网 [https://ollama.com/download](https://ollama.com/download) 下载并安装 Windows 版 Ollama。
2. 安装完成后打开 PowerShell，根据本机显存任选一个模型拉取：

| 显存 / 内存配置 | 推荐模型 | 拉取命令 | 适用场景 |
|---|---|---|---|
| **8 GB 显存**（RTX 3060/4060） | `qwen2.5:7b`（**首选**） | `ollama pull qwen2.5:7b` | 中文规划术语稳健、结构化表格遵循度高 |
| **8–12 GB 显存** | `deepseek-r1:8b` | `ollama pull deepseek-r1:8b` | 适合多主体博弈与推演思考链 |
| **16 GB+ 显存**（RTX 4070 Ti / 4080 / 4090） | `qwen2.5:14b` | `ollama pull qwen2.5:14b` | 导则起草与长篇诊断报告质量更佳 |
| **核显 / 仅 16 GB 内存（CPU 推理）** | `qwen2.5:3b` | `ollama pull qwen2.5:3b` | 轻量体验（生成速度较慢） |

3. 验证本地服务是否已启动：
   ```powershell
   ollama list
   ```
   正常情况下 Ollama 会自动在后台监听 `http://127.0.0.1:11434`。

---

## 2. 在 UltimateDESIGN 中一键切换为本地 Ollama

1. 启动 UltimateDESIGN，点击右上角 **「系统设置」**。
2. 在 **「大模型服务商」** 下拉框中选择 **`本地 Ollama 离线推理`**。
   - 系统会自动将 **API Base URL** 填充为 `http://127.0.0.1:11434/v1/chat/completions`；
   - 自动将 **模型名称 (Model ID)** 填充为 `qwen2.5:7b`（如你拉取了其他模型，如 `deepseek-r1:8b`，直接改填对应名称即可）。
3. **API Key 密钥留空即可**（本地 Ollama 无需密钥）。
4. 点击 **「测试连接」**，看到绿色连通提示后点击 **「保存配置」**。
5. 顶部「离线演示模式」横幅会自动消失，即可全流程零费用调用本地模型完成诊断、博弈、导则起草与智能助手对话。

> 源码运行用户也可直接在 `.env` 中写入：
> ```env
> LLM_API_URL=http://127.0.0.1:11434/v1/chat/completions
> UD_LLM_MODEL=qwen2.5:7b
> ```

---

## 3. 常见排错

- **测试连接提示无法连接 `127.0.0.1:11434`**：请确认右下角系统托盘中 Ollama 图标正在运行，或在终端执行 `ollama serve`。
- **接口返回 HTTP 404**：通常是填写的模型名与 `ollama list` 中的 `NAME` 不一致（注意包含标签后缀，例如 `qwen2.5:7b` 不可漏掉 `:7b`）。
- **生成时间较长触发超时**：可在 [config/config.yaml](../../config/config.yaml) 中将 `engines.llm.timeout` 由 `120` 调大至 `240`。
- **想切回云端 DeepSeek**：在系统设置中将服务商切回 `DeepSeek (OpenAI 兼容)`，填入个人 DeepSeek API Key 后保存即可（详见 [上手指南](GETTING_STARTED.md)）。
