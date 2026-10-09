import mimetypes
import os
import time

import requests

# 导入 config 的同时就会加载配置目录里的 .env（见 config.py）；
# 基地址必须在调用时解析，模块级常量会在 import 时被冻结。
from config import api_base_url, api_timeout

# 云端只在 file 部分的 Content-Type 以 image/ 开头时才做图像校验（50MB 上限、checksum），
# 并按 Content-Type/后缀推导落库的 data_format，因此必须由客户端显式给出。
EXTRA_MIME_TYPES = {
    ".mkv": "video/x-matroska",
    ".heic": "image/heic",
}
CONTENT_TYPE_FALLBACK = "application/octet-stream"

# 503 = 对象存储不可用/写入失败，属可重试的服务端故障（云端约定）。
RETRYABLE_STATUS = {503}
MAX_ATTEMPTS = 3


def _guess_content_type(file_path: str) -> str:
    ext = os.path.splitext(file_path)[1].lower()
    if ext in EXTRA_MIME_TYPES:
        return EXTRA_MIME_TYPES[ext]
    ctype, _ = mimetypes.guess_type(file_path)
    return ctype or CONTENT_TYPE_FALLBACK


def _error_detail(response) -> str:
    """取服务端响应体里的 detail，便于把真实原因显示给用户。"""
    try:
        body = response.json()
    except Exception:
        body = None
    if isinstance(body, dict) and body.get("detail"):
        return str(body["detail"])
    text = (getattr(response, "text", "") or "").strip()
    if text:
        return text
    return str(body) if body else ""


def upload_file_data(
    file_path: str,
    session_id: str,
    data_subtype: str,
    description: str | None = None,
    location_geom: str | None = None,
    altitude_m: float | None = None,
    heading: float | None = None,
    *,
    timeout: float | None = None,
) -> dict:
    """
    上传文件类型数据（图像、视频等）

    Args:
        file_path: 文件路径
        session_id: 采集会话ID
        data_subtype: 数据子类型 (rgb/nir/red_edge/thermal/multispectral/video)
        api_key: API密钥，默认从环境变量读取
        description: 文件描述（可选）
        location_geom: 位置几何信息，WKT格式（可选）
        altitude_m: 采集高度（米）（可选）
        heading: 朝向（度）（可选）
        timeout: 单次请求超时（秒）；None 时读取 API_TIMEOUT（可选）

    Returns:
        上传结果
    """
    api_key = os.getenv("SECRET_KEY")

    # 检查文件是否存在
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"文件不存在: {file_path}")

    url = f"{api_base_url()}/api/raw-data/upload-file"
    headers = {
        "x-api-key": api_key,
        "accept": "application/json"
    }

    with open(file_path, "rb") as f:
        file_content = f.read()

    files = {
        "file": (
            os.path.basename(file_path),
            file_content,
            _guess_content_type(file_path),
        )
    }
    data = {
        "session_id": session_id,
        "data_subtype": data_subtype
    }
    if description is not None:
        data["description"] = description
    if location_geom is not None:
        data["location_geom"] = location_geom
    if altitude_m is not None:
        data["altitude_m"] = altitude_m
    if heading is not None:
        data["heading"] = heading

    request_timeout = timeout if timeout is not None else api_timeout()
    last_status = 0
    last_detail = ""
    for attempt in range(MAX_ATTEMPTS):
        response = requests.post(
            url,
            headers=headers,
            files=files,
            data=data,
            timeout=request_timeout,
        )
        last_status = response.status_code
        if last_status in RETRYABLE_STATUS and attempt < MAX_ATTEMPTS - 1:
            time.sleep(attempt + 1)
            continue
        if last_status >= 400:
            last_detail = _error_detail(response)
            break
        return response.json()

    raise RuntimeError(f"HTTP {last_status}: {last_detail}")


if __name__ == "__main__":
    api_key = os.getenv("SECRET_KEY")
    # 示例
    result = upload_file_data("abc.jpg", "422ebffa-77e7-4004-bc5c-e7d83da92e6d", "rgb", "a.jpg for test")
    # print("Usage: upload_file_data(file_path, session_id, data_subtype, api_key)")
    print(result)
