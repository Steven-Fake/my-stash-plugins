"""Parse GET-style gallery folder names and resolve existing Stash metadata."""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from urllib.parse import parse_qs

KEYS = {"c", "t", "p", "s", "ph", "d", "n"}
MULTI = {"p", "ph"}
CATEGORIES = {"写真", "Cosplay", "杂图"}
CANDIDATE = re.compile(r"^(?:c|t|p|s|ph|d|n)=")
GALLERY_FRAGMENT = """
id title code date photographer
folder { basename path }
studio { id }
performers { id }
tags { id }
"""


class MetadataError(ValueError):
    pass


def unique(values):
    return list(dict.fromkeys(values))


def is_untitled(gallery: dict) -> bool:
    return not (gallery.get("title") or "").strip()


def parse_folder(name: str) -> dict[str, list[str]]:
    """不支持旧格式；重复 p/ph 保留完整值，不按空格或逗号拆人名。"""
    if not CANDIDATE.match(name):
        raise MetadataError("不是正式 GET 参数命名格式")
    if re.search(r"%(?![0-9a-fA-F]{2})", name):
        raise MetadataError("百分号转义无效，应为 %XX")
    try:
        fields = parse_qs(
            name,
            keep_blank_values=True,
            strict_parsing=True,
            encoding="utf-8",
            errors="strict",
            separator="&",
            max_num_fields=100,
        )
    except (ValueError, UnicodeError) as exc:
        raise MetadataError(f"查询参数解析失败：{exc}") from exc
    unknown = fields.keys() - KEYS
    if unknown:
        raise MetadataError(f"未知字段：{', '.join(sorted(unknown))}")
    for key, values in fields.items():
        if any(not value.strip() for value in values):
            raise MetadataError(f"{key} 有空值，请省略整个参数")
        if any(any(ord(ch) < 32 or ord(ch) == 127 for ch in value) for value in values):
            raise MetadataError(f"{key} 包含控制字符")
        if key not in MULTI and len(values) != 1:
            raise MetadataError(f"单值字段 {key} 重复")
        fields[key] = unique(values)
    fields.setdefault("c", ["写真"])
    if fields["c"][0] not in CATEGORIES:
        raise MetadataError("c 只能是 写真、Cosplay 或 杂图（大小写固定）")
    if "d" in fields:
        value = fields["d"][0]
        if not re.fullmatch(r"\d{4}(?:-\d{2}(?:-\d{2})?)?", value):
            raise MetadataError("d 必须为 YYYY、YYYY-MM 或 YYYY-MM-DD")
        parts = [int(part) for part in value.split("-")]
        try:
            date(
                parts[0],
                parts[1] if len(parts) >= 2 else 1,
                parts[2] if len(parts) == 3 else 1,
            )
        except ValueError as exc:
            raise MetadataError(f"无效日期：{value}") from exc
    return fields


class NameIndex:
    """主名与别名合并检索；多条记录同名时报告歧义，不取第一条。"""

    def __init__(self, items: list[dict], alias_key="aliases"):
        self.ids: dict[str, set[str]] = defaultdict(set)
        self.names = {str(item["id"]): item.get("name") for item in items}
        for item in items:
            aliases = item.get(alias_key) or []
            if not isinstance(aliases, list):
                raise MetadataError(f"别名字段 {alias_key} 不是列表")
            for name in [item.get("name"), *aliases]:
                if name and name.strip():
                    self.ids[name.casefold()].add(str(item["id"]))

    def resolve(self, name: str, kind: str) -> str:
        ids = self.ids.get(name.casefold(), set())
        if not ids:
            raise MetadataError(f"未找到{kind}：{name}")
        if len(ids) > 1:
            raise MetadataError(f"{kind}名称／别名有歧义：{name}，ID={sorted(ids)}")
        return next(iter(ids))


class TitleTagMatcher:
    """按已有标签名和别名匹配，同位置优先较长名称。默认匹配完整词／短语。"""

    def __init__(self, index: NameIndex, mode="words"):
        self.index = index
        alternatives = []
        for name in sorted(index.ids, key=lambda s: (-len(s), s)):
            # 默认汉字也视为词的一部分，避免“黑太子”误匹配颜色“黑”。
            # substring 模式允许中文子串，英文仍不匹配单词内部。
            word_chars = r"[a-z0-9_]" if mode == "substring" else r"\w"
            left = f"(?<!{word_chars})" if re.match(word_chars, name[0]) else ""
            right = f"(?!{word_chars})" if re.match(word_chars, name[-1]) else ""
            alternatives.append(left + re.escape(name) + right)
        self.pattern = re.compile("|".join(alternatives)) if alternatives else None

    def match(self, title: str) -> tuple[list[str], list[str]]:
        ids, warnings = [], []
        for match in self.pattern.finditer(title.casefold()) if self.pattern else []:
            name = match.group()
            # 分类由 c 明确决定，不通过标题另外推断。
            if name in {c.casefold() for c in CATEGORIES}:
                continue
            candidates = self.index.ids[name]
            if len(candidates) == 1:
                ids.extend(candidates)
            else:
                warnings.append(
                    f"标题标签有歧义，未添加：{name}，ID={sorted(candidates)}"
                )
        return unique(ids), unique(warnings)


def link_ids(gallery: dict, field: str) -> list[str]:
    return unique(str(item["id"]) for item in gallery.get(field) or [])


def build_update(
    gallery: dict,
    fields: dict[str, list[str]],
    *,
    performers: NameIndex,
    studios: NameIndex,
    tags: NameIndex,
    matcher: TitleTagMatcher,
    replace_links=False,
    title_tags=True,
) -> tuple[dict, dict, list[str]]:
    """返回变更、旧值及警告；尽量解析各实体，有未解析项时不返回标题。"""
    desired, warnings = {}, []

    def resolve(index: NameIndex, name: str, kind: str) -> str | None:
        try:
            return index.resolve(name, kind)
        except MetadataError as exc:
            warnings.append(str(exc))
            return None

    for key, field in [("n", "code"), ("d", "date")]:
        if key in fields:
            desired[field] = fields[key][0]
    if "ph" in fields:
        desired["photographer"] = " / ".join(fields["ph"])
    if "s" in fields:
        studio_id = resolve(studios, fields["s"][0], "工作室")
        if studio_id is not None:
            desired["studio_id"] = studio_id
    if "p" in fields:
        resolved = unique(
            identity
            for name in fields["p"]
            if (identity := resolve(performers, name, "人物")) is not None
        )
        if resolved:
            desired["performer_ids"] = (
                resolved
                if replace_links
                else unique(link_ids(gallery, "performers") + resolved)
            )

    category_id = resolve(tags, fields["c"][0], "分类标签")
    tag_ids = [category_id] if category_id is not None else []
    if title_tags and "t" in fields:
        inferred, title_warnings = matcher.match(fields["t"][0])
        tag_ids.extend(inferred)
        warnings.extend(title_warnings)
    if tag_ids:
        desired["tag_ids"] = unique(
            tag_ids if replace_links else link_ids(gallery, "tags") + tag_ids
        )
    if "t" in fields and not warnings:
        desired["title"] = fields["t"][0]
    current = {
        "title": gallery.get("title"),
        "code": gallery.get("code"),
        "date": gallery.get("date"),
        "photographer": gallery.get("photographer"),
        "studio_id": str(gallery["studio"]["id"]) if gallery.get("studio") else None,
        "performer_ids": link_ids(gallery, "performers"),
        "tag_ids": link_ids(gallery, "tags"),
    }
    payload = {"id": str(gallery["id"])}
    before = {}
    for field, value in desired.items():
        equal = (
            set(value) == set(current[field])
            if field.endswith("_ids")
            else value == current[field]
        )
        if not equal:
            payload[field] = value
            before[field] = current[field]
    return payload, before, warnings
