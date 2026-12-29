"""解析 GET 参数格式的 JAV 文件名。"""

import re
from pathlib import PurePosixPath
from urllib.parse import parse_qs

KEYS = {"c", "n", "cen", "sub"}


def parse_basename(basename: str) -> dict[str, str] | None:
    name = PurePosixPath(basename).stem
    if "=" not in name:
        return None
    if re.search(r"%(?![0-9a-fA-F]{2})", name):
        raise ValueError("百分号转义无效，应为 %XX")

    fields = parse_qs(
        name,
        keep_blank_values=True,
        strict_parsing=True,
        encoding="utf-8",
        errors="strict",
        separator="&",
        max_num_fields=100,
    )
    unknown = fields.keys() - KEYS
    if unknown:
        raise ValueError(f"未知字段：{', '.join(sorted(unknown))}")

    parsed = {}
    for key, values in fields.items():
        if len(values) != 1:
            raise ValueError(f"单值字段 {key} 重复")
        value = values[0]
        if not value.strip():
            raise ValueError(f"{key} 有空值，请省略整个参数")
        if any(ord(character) < 32 or ord(character) == 127 for character in value):
            raise ValueError(f"{key} 包含控制字符")
        parsed[key] = value
    return parsed if parsed.get("c") == "Jav" else None
