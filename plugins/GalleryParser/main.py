import json
import sys

from graphql import GraphQLUtils


def main():
    info = json.load(sys.stdin)
    mode = info.get("args", {}).get("mode")
    tasks = {
        "parse_galleries_metadata": GraphQLUtils.parse_galleries_metadata,
        "add_jvid_metadata": GraphQLUtils.add_jvid_metadata,
        "format_cosplay_tags": GraphQLUtils.format_cosplay_tags,
    }
    if not isinstance(mode, str) or mode not in tasks:
        raise ValueError(f"未知任务：{mode}")
    utils = GraphQLUtils(info["server_connection"])
    result = tasks[mode](utils)
    print(json.dumps({"output": result}, ensure_ascii=False))
    return 1 if result.get("error") or result.get("update_error") else 0


if __name__ == "__main__":
    sys.exit(main())
