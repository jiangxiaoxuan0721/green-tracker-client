"""模型唯一标识（算法 ID + 架构 + 精度）的定义与解析。

全项目唯一的模型标识约定：
  * ModelKey = (algorithm_id, arch, precision)
  * 规范名   = "{algorithm_id}/{arch}/{precision}"

所有出现模型标识的地方 —— 引擎键、本地目录、清单缓存、MQTT/MCP 指令参数、
标注 JSON 的 model_key、UI 卡片键 —— 都必须经过本模块构造/解析，
保证「点名调用」的对象在系统内只有一种拼写，且不存在任何缺省回退。
"""

from __future__ import annotations

from storage.paths import validate_model_key

ModelKey = tuple[str, str, str]


def format_key(key: ModelKey) -> str:
    """模型唯一对象 → 规范名 "{algorithm_id}/{arch}/{precision}"。"""
    algorithm_id, arch, precision = validate_model_key(key)
    return f"{algorithm_id}/{arch}/{precision}"


def parse_key(name: object) -> ModelKey:
    """规范名 → 模型唯一对象。严格解析，任何不规范输入都直接报错：

    * 必须是恰好 3 段（以 "/" 分隔）且每段非空；
    * algorithm_id 匹配路径安全字符集（禁止 "/"、".." 等）；
    * arch / precision 在白名单内。

    不做任何缺省、猜测或回退。
    """
    if not isinstance(name, str):
        raise ValueError(f"模型标识必须是字符串: {name!r}")
    parts = name.strip().split("/")
    if len(parts) != 3 or any(not part.strip() for part in parts):
        raise ValueError(f"模型标识格式无效（应为 {{算法ID}}/{{架构}}/{{精度}}）: {name}")
    key = (parts[0].strip(), parts[1].strip(), parts[2].strip())
    try:
        validate_model_key(key)
    except ValueError as exc:
        raise ValueError(f"模型标识格式无效: {name}（{exc}）") from exc
    return key


__all__ = ["ModelKey", "format_key", "parse_key"]