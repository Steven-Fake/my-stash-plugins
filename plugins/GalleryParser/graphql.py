from collections import Counter

from metadata import (
    CANDIDATE,
    GALLERY_FRAGMENT,
    NameIndex,
    TitleTagMatcher,
    build_update,
    is_untitled,
    parse_folder,
)
from stashapi import log
from stashapi.stashapp import StashInterface


class GraphQLUtils:
    def __init__(self, config: dict):
        self.client = StashInterface(config)

    def _read_galleries(self, page_size: int = 200) -> list[dict]:
        galleries, seen = [], set()
        page = 1
        while True:
            count, batch = self.client.find_galleries(
                f={
                    "folders_filter": {
                        "basename": {"value": "=", "modifier": "INCLUDES"}
                    }
                },
                filter={
                    "per_page": page_size,
                    "page": page,
                    "sort": "id",
                    "direction": "ASC",
                },
                fragment=GALLERY_FRAGMENT,
                get_count=True,
            )
            for gallery in batch:
                identity = str(gallery["id"])
                if identity in seen:
                    raise RuntimeError(
                        "分页返回重复图集 ID，可能有并行扫描，请稍后重试"
                    )
                seen.add(identity)
                galleries.append(gallery)
            if len(galleries) >= count:
                return galleries
            if not batch:
                raise RuntimeError("分页提前结束，可能有并行扫描，请稍后重试")
            page += 1

    def parse_galleries_metadata(
        self,
        *,
        title_tags: bool = True,
        title_tag_mode: str = "words",
    ) -> dict:
        """解析无标题图集，合并已有关联；未完全解析的图集保留空标题。"""
        if title_tag_mode not in {"words", "substring"}:
            raise ValueError("title_tag_mode 必须是 words 或 substring")
        indexes = {}
        for key, method, alias_key in [
            ("tags", self.client.find_tags, "aliases"),
            ("performers", self.client.find_performers, "alias_list"),
            ("studios", self.client.find_studios, "aliases"),
        ]:
            items = method(filter={"per_page": -1}, fragment=f"id name {alias_key}")
            indexes[key] = NameIndex(items, alias_key)
        matcher = TitleTagMatcher(indexes["tags"], title_tag_mode)
        galleries = [
            gallery
            for gallery in self._read_galleries()
            if is_untitled(gallery)
            and CANDIDATE.match((gallery.get("folder") or {}).get("basename") or "")
        ]
        log.info(f"解析 {len(galleries)} 个无标题图集")
        counts = Counter()
        for i, gallery in enumerate(galleries):
            gallery_id = str(gallery["id"])
            attempted = False
            try:
                fields = parse_folder(gallery["folder"]["basename"])
                fresh = self.client.find_gallery(
                    int(gallery_id), fragment=GALLERY_FRAGMENT
                )
                if not fresh or fresh.get("folder") != gallery.get("folder"):
                    counts["ignored"] += 1
                    log.warning(f"图集 {gallery_id} 已删除或目录已变化，跳过")
                    continue
                if not is_untitled(fresh):
                    counts["ignored"] += 1
                    continue
                gallery = fresh
                payload, _, warnings = build_update(
                    gallery,
                    fields,
                    performers=indexes["performers"],
                    studios=indexes["studios"],
                    tags=indexes["tags"],
                    matcher=matcher,
                    title_tags=title_tags,
                )
                if warnings:
                    counts["incomplete"] += 1
                    for warning in warnings:
                        log.warning(f"图集 {gallery_id}：{warning}；保留空标题")
                if len(payload) == 1:
                    counts["unchanged"] += 1
                else:
                    attempted = True
                    updated_id = self.client.update_gallery(payload)
                    if str(updated_id) != gallery_id:
                        raise RuntimeError("服务返回的图集 ID 不符")
                    counts["updated"] += 1
            except Exception as exc:  # noqa: BLE001 - 单条图集失败不终止整个任务。
                status = "update_error" if attempted else "error"
                counts[status] += 1
                log.error(f"图集 {gallery_id}：{exc}")
            finally:
                log.progress((i + 1) / len(galleries))
        log.progress(1)
        result = dict(counts)
        log.info(f"处理完成：{result}")
        return result

    def add_jvid_metadata(self, quiet: bool = False) -> dict:
        jvid_base_url = "https://www.jvid.com"
        galleries = self.client.find_galleries(
            f={
                "path": {"value": "s=JVID", "modifier": "MATCHES_REGEX"},
                "AND": {
                    "path": {"value": "n=Archive", "modifier": "NOT_MATCHES_REGEX"},
                },
                "url": {"value": jvid_base_url, "modifier": "EXCLUDES"},
            },
            fragment="id code",
        )
        total = len(galleries)
        counts = {"updated": 0, "skipped": 0}
        if not quiet:
            log.info(f"找到 {total} 个匹配的 JVID 图集")

        for processed, gallery in enumerate(galleries, start=1):
            code = gallery.get("code")
            if code and code.strip():
                self.client.update_galleries(
                    {
                        "ids": [gallery["id"]],
                        "urls": {
                            "values": [f"{jvid_base_url}/v/{code}"],
                            "mode": "ADD",
                        },
                    }
                )
                counts["updated"] += 1
            else:
                counts["skipped"] += 1
            if not quiet:
                log.progress(processed / total)

        if not quiet:
            if not total:
                log.progress(1)
            log.info(f"JVID 链接处理完成：{counts}")
        return counts

    def format_cosplay_tags(self, quiet: bool = False) -> dict:
        if not quiet:
            log.info("开始整理 Cosplay 标签")
        roots = self.client.find_tags(
            f={"name": {"value": "(Category) ACGN", "modifier": "EQUALS"}},
            fragment="id name children { id name }",
        )
        categories = (roots[0].get("children") or []) if roots else []
        updated = 0
        for processed, category in enumerate(categories, start=1):
            category_id = category.get("id")
            category_name = category.get("name")
            if category_id and category_name:
                category_tag = self.client.find_tag(
                    tag_in=int(category_id), fragment="children { id name }"
                )
                for child in category_tag.get("children") or []:
                    updated += self._format_cosplay_tag(child, category_name, [])
            if not quiet:
                log.progress(processed / len(categories))

        result = {"updated": updated}
        if not quiet:
            if not categories:
                log.progress(1)
            log.info(f"Cosplay 标签整理完成：{result}")
        return result

    def _format_cosplay_tag(
        self, tag: dict, category_name: str, parents: list[str]
    ) -> int:
        tag_id = int(tag["id"])
        name = tag["name"]
        path = [*parents, name]
        sort_name = " ".join([category_name, *path])
        path_aliases = [" ".join(path[-length:]) for length in range(2, len(path) + 1)]

        current = self.client.find_tag(
            tag_in=tag_id, fragment="id aliases children { id name }"
        )
        existing_aliases = current.get("aliases") or []
        aliases = dict.fromkeys([*existing_aliases, *path_aliases, sort_name])
        aliases.pop(name, None)
        self.client.update_tag(
            {
                "id": tag_id,
                "name": name,
                "sort_name": sort_name,
                "aliases": list(aliases),
            }
        )

        updated = 1
        for child in current.get("children") or []:
            updated += self._format_cosplay_tag(child, category_name, path)
        return updated
