"""C4 推理结果上传。"""

from urllib.parse import quote

import requests

from config import api_base_url, api_timeout

from .device_commands import _headers, _unwrap


def upload_inference(raw_data_id: str, payload: dict) -> dict:
    if not raw_data_id:
        raise ValueError("缺少图片 raw_data_id")
    resource = quote(raw_data_id, safe="")
    response = requests.post(
        f"{api_base_url()}/api/raw-data/{resource}/inference", headers=_headers(),
        json=payload, timeout=api_timeout(),
    )
    response.raise_for_status()
    envelope = response.json()
    if not isinstance(envelope, dict) or envelope.get("code") != 200:
        message = envelope.get("message") if isinstance(envelope, dict) else None
        raise ValueError(message or "推理结果上报响应信封无效")
    data = _unwrap(envelope)
    if "data" not in envelope or not isinstance(data, dict):
        raise ValueError("推理结果上报响应缺少 data 对象")
    if data.get("raw_data_id") != raw_data_id or data.get("ai_status") != "completed":
        raise ValueError("推理结果上报响应未确认对应图片已完成分析")
    return data
