# 边缘推理断网验证

## 本地验收

- 日期为 2026-12-07 至 2026-12-08。环境使用 Windows、Python 3.12.16、ONNX Runtime 1.17.3、CPUExecutionProvider，默认 4 个推理线程。
- 测试模型是用于核对客户端行为的三类 ONNX 模型。输入生成一张纯红 RGB 图像，模拟设备返回 `LocalFileRecord`。网络服务使用本机回环地址，按 C1、C2、C4 提供测试响应。

| 阶段 | 验证动作 | 观察结果 |
|---|---|---|
| 可连接 | 刷新含三个精度条目的清单，安装 FP32 | 模型面板显示三条版本，只发出一次包下载。`list_models` 将已匹配的安装标记为 `verified=true` |
| 首次启动 | 模拟平台把默认部署指定为 INT8 | 客户端在后台仅下载并加载 INT8。随后可经指令临时加载已安装的 BF16 条目，云端部署标记仍显示 INT8。测试包使用 FP32 输入，仅验证版本管理 |
| 撤销部署 | 服务保留本地已有的版本条目，返回 `deployed_model: null` | 启动跳过自动加载，面板显示「云端未部署任何边缘版本」 |
| 离线启动 | 关闭服务前已经缓存清单并校验安装默认版本 | 客户端用缓存清单加载对应本地版本 |
| 停止服务 | 关闭回环 HTTP 监听，再触发采集和一次批量上传 | CPU 推理仍成功。`test-session/inference/capture.json` 记录类别、置信度、分段耗时和告警。相同图像再次进入流水线时复用结果。批量上传连接失败后结果仍在本地 |
| 恢复服务 | 恢复监听，允许原图上传，首次推理上报返回 HTTP 503 | 原图已标记成功。本地保存返回的 `raw_data_id` 和 `report_error`，推理结果进入待上报列表 |
| 再次批量上传 | 放行推理上报 | 使用同一 `raw_data_id` 补传，原图上传共 1 次。服务确认 `ai_status=completed` 后本地写 `reported_at` 并清理错误。再次执行批量上传时没有重复请求 |

验证命令在客户端仓库根目录执行。

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
& .\.cache\edge-venv\Scripts\python.exe -m pytest tests/test_inference_edge.py
```

客户端边缘推理的 11 项测试均通过。Windows 全量测试为 450 通过、27 跳过、8 失败。相同的 8 项已在改造前提交 `3ba4b89` 复现，涉及 Windows 路径断言和远程终端退出码。

## 平台联调

本次断网通过停止本机回环服务模拟。真实平台的数据库落库、MQTT 云端回执、真实边缘模型精度与硬件采集仍待联调。模型包上架并取得测试设备权限后，按以下步骤核验。

1. 为客户端设置测试平台的 `GT_EDGE_ALGORITHM_ID`，启动后核对模型面板的云端部署标记和活动模型。分别验证 FP32、FP16、INT8，并对设备下发 `list_commands`、`list_models`、`load_model`、`get_inference_stats`、`unload_model`，核对回执和负载字段。由平台人员切换云端部署版本后重启，核对新默认版本。需要临时测试时可直接下发 `load_model`。
2. 加载模型后阻断到平台的网络，采集至少一张图，记录图片名、本地结果与告警。恢复网络后批量上传。若推理上报失败，再次执行批量上传，核对是否使用相同 `raw_data_id` 重试。
3. 在平台确认 `raw_data.file_meta.inference`、`ai_status=completed` 和 `source="ai"` 的标签。核对同一原图只对应一条原始记录，重试后的标签符合平台幂等约定。

## 实验测量接口

成员 D 可直接调用 `inference.engine.get_engine()` 的 `load`、`predict`、`stats`。`predict` 分别返回 `preprocess_ms` 和 `inference_ms`。`inference.metrics.measure_latency` 默认预热 10 次、正式测 100 次。测量结束后，`measure_memory` 返回模型加载前 RSS 和正式推理期间按 20 ms 采样的峰值 RSS。`measure_power()` 当前返回 `None`。

客户端当前按任务 C 使用双线性缩放、包内 `input.dtype` 和分类 logits 的 Softmax。测试模型的标签和数据仅用于验证接口流程。正式实验需与 B、D 确认缩放或中心裁剪、ONNX 输出语义和 FP16 输入类型。
