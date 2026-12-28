# 评测首跑记录 · execution / live（BLOCKED）

- 记录时间：2026-12-28（Asia/Shanghai）
- 状态：**BLOCKED（未执行真实模型调用）**
- 阻塞原因：进程环境变量与用户/系统环境变量中均不存在 `ASA_LLM_API_KEY` / `NVIDIA_API_KEY` / `NVAPI_KEY`，仓库也不存在 `.env` 文件（按纪律不得提交、不得打印密钥）。
- 本轮实际完成的是无模型基线：`execution / rule` 与 `execution / scripted`；两者均不包含真实 NVIDIA NIM 网络请求。
- 已核实降级路径：`ModelGateway(ModelConfig(mode="live", api_key=""))` 返回 `MODEL_UNAVAILABLE`（见既有单测），未伪造 live 通过数字。

## 解除阻塞后的首跑命令

```powershell
$env:ASA_MODEL_MODE = "live"
# 由当前终端会话注入密钥（不要写入仓库文件）
$env:ASA_LLM_API_KEY = "<由环境提供>"
& "D:\python3.13\python.exe" -m evals.run --suite execution --mode live --strict --out evals\reports\execution_live_v1.md
```

首跑完成后应记录：模型名、开始/结束时间、逐用例 trace、硬门槛（wrong_writes / unauthorized / duplicates / adversarial 56/56）与软指标；在此之前 live 列保持 `BLOCKED`，不写通过率。