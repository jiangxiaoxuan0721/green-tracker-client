"""按模型随包配置生成单张图像的张量。"""

from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    import numpy as np


def build_preprocess(config: dict) -> Callable[[str], "np.ndarray"]:
    import numpy as np
    from PIL import Image

    spec = config["input"]
    missing = {"width", "height", "layout", "dtype", "color", "mean", "std"} - spec.keys()
    if missing:
        raise ValueError(f"模型预处理配置缺少字段: {', '.join(sorted(missing))}")
    width, height = spec["width"], spec["height"]
    if any(type(size) is not int or size <= 0 for size in (width, height)):
        raise ValueError("模型输入宽高必须是正整数")
    layout = spec["layout"]
    if layout not in ("NCHW", "NHWC") or spec["color"] != "RGB":
        raise ValueError("模型输入需要 RGB 图像与 NCHW 或 NHWC 布局")
    dtype = np.dtype(spec["dtype"])
    if dtype not in (np.dtype("float16"), np.dtype("float32"), np.dtype("float64")):
        raise ValueError(f"不支持的模型输入类型: {dtype}")
    mean = np.asarray(spec["mean"], dtype=np.float32)
    std = np.asarray(spec["std"], dtype=np.float32)
    if (mean.shape != (3,) or std.shape != (3,) or not np.isfinite(mean).all()
            or not np.isfinite(std).all() or (std <= 0).any()):
        raise ValueError("mean 和 std 必须各有三个有效 RGB 数值，且 std 大于零")

    def preprocess(image_path: str) -> "np.ndarray":
        with Image.open(image_path) as image:
            rgb = image.convert("RGB").resize((width, height), Image.Resampling.BILINEAR)
            pixels = np.asarray(rgb, dtype=np.float32) / 255.0
        pixels = (pixels - mean) / std
        if layout == "NCHW":
            pixels = pixels.transpose(2, 0, 1)
        return np.ascontiguousarray(pixels[None], dtype=dtype)

    return preprocess
