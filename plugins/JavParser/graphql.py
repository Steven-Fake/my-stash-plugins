from collections import defaultdict

from metadata import parse_basename
from stashapi import log
from stashapi.stashapp import StashInterface

SCENE_FRAGMENT = "id code files { id basename path } tags { id }"
CENSORSHIP_TAGS = {"U": "无码", "UC": "无码破解", "UC-LTX": "无码破解 (LTX)"}
SUBTITLE_TAGS = {"zh-CN": "中文字幕", "ja": "日语字幕"}
CENSORSHIP_NAMES = (
    *CENSORSHIP_TAGS.values(),
    "有码",
    "Censored",
    "Uncensored",
    "Uncensored Crack",
)


def _resolve_tag(
    tags: dict[str, set[str]], name: str | None, scene_id: str
) -> str | None:
    if name is None:
        return None
    matches = tags.get(name.casefold(), set())
    if len(matches) == 1:
        return next(iter(matches))
    if matches:
        log.warning(f"场景 {scene_id}：标签「{name}」有歧义，ID={sorted(matches)}")
    else:
        log.warning(f"场景 {scene_id}：未找到标签「{name}」")
    return None


def _scene_changes(
    scene: dict,
    code: str | None,
    censorship_id: str | None,
    extra_tag_ids: list[str],
    censorship_ids: set[str],
) -> dict:
    changes = {}
    if code is not None and scene.get("code") != code:
        changes["code"] = code

    if censorship_id is not None or extra_tag_ids:
        existing_ids = [str(tag["id"]) for tag in scene.get("tags") or []]
        tag_ids = existing_ids.copy()
        if censorship_id is not None:
            tag_ids = [
                tag_id
                for tag_id in tag_ids
                if tag_id == censorship_id or tag_id not in censorship_ids
            ]
            tag_ids.append(censorship_id)
        tag_ids.extend(extra_tag_ids)
        if set(tag_ids) != set(existing_ids):
            changes["tag_ids"] = list(dict.fromkeys(tag_ids))
    return changes


class GraphQLUtils:
    def __init__(self, config: dict):
        self.client = StashInterface(config)

    def parse_jav_metadata(self, quiet: bool = False) -> dict[str, int]:
        scenes = self.client.find_scenes(
            f={"path": {"value": "/Jav/", "modifier": "INCLUDES"}},
            fragment=SCENE_FRAGMENT,
        )
        counts = {"updated": 0, "unchanged": 0, "skipped": 0, "error": 0}
        if not quiet:
            log.info(f"找到 {len(scenes)} 个 /Jav/ 场景")

        tags: dict[str, set[str]] = defaultdict(set)
        if scenes:
            for tag in self.client.find_tags(fragment="id name aliases"):
                for name in [tag.get("name"), *(tag.get("aliases") or [])]:
                    if name:
                        tags[name.casefold()].add(str(tag["id"]))

        censorship_ids = set()
        for name in CENSORSHIP_NAMES:
            matches = tags.get(name.casefold(), set())
            if len(matches) == 1:
                censorship_ids.update(matches)

        for processed, scene in enumerate(scenes, start=1):
            try:
                status = self._parse_scene(scene, tags, censorship_ids)
                counts[status] += 1
            except Exception as exc:  # noqa: BLE001 - 单条场景失败后继续处理其他场景。
                counts["error"] += 1
                log.error(f"场景 {scene.get('id')}：{exc}")
            if not quiet:
                log.progress(processed / len(scenes))

        if not quiet:
            if not scenes:
                log.progress(1)
            log.info(f"Jav 元信息解析完成：{counts}")
        return counts

    def _parse_scene(
        self, scene: dict, tags: dict[str, set[str]], censorship_ids: set[str]
    ) -> str:
        scene_id = str(scene["id"])
        files = scene.get("files") or []
        if not files or not files[0].get("basename"):
            return "skipped"
        first_file = files[0]
        try:
            fields = parse_basename(first_file["basename"])
        except ValueError as exc:
            log.warning(f"场景 {scene_id}：文件名格式错误：{exc}")
            return "skipped"
        if fields is None:
            return "skipped"

        category_id = _resolve_tag(tags, fields["c"], scene_id)
        censorship_name = CENSORSHIP_TAGS.get(fields.get("cen", ""))
        if "cen" in fields and censorship_name is None:
            log.warning(f"场景 {scene_id}：不支持的审查状态 {fields['cen']}")
        censorship_id = _resolve_tag(tags, censorship_name, scene_id)
        subtitle_id = _resolve_tag(
            tags, SUBTITLE_TAGS.get(fields.get("sub", "")), scene_id
        )
        extra_tag_ids = [
            tag_id for tag_id in (category_id, subtitle_id) if tag_id is not None
        ]
        code = fields.get("n")
        if not _scene_changes(
            scene, code, censorship_id, extra_tag_ids, censorship_ids
        ):
            return "unchanged"

        fresh = self.client.find_scene(int(scene_id), fragment=SCENE_FRAGMENT)
        fresh_files = (fresh.get("files") or []) if fresh else []
        if not fresh_files or fresh_files[0] != first_file:
            log.warning(f"场景 {scene_id}：场景已删除或首个文件已变化，跳过")
            return "skipped"

        changes = _scene_changes(
            fresh, code, censorship_id, extra_tag_ids, censorship_ids
        )
        if not changes:
            return "unchanged"
        updated_id = self.client.update_scene({"id": scene_id, **changes})
        if str(updated_id) != scene_id:
            raise RuntimeError("服务返回的场景 ID 不符")
        return "updated"
