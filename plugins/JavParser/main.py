import json
import sys

from PythonDepManager import ensure_import


def main() -> int:
    info = json.load(sys.stdin)
    mode = info.get("args", {}).get("mode")
    if mode != "parse_jav_metadata":
        raise ValueError(f"未知任务：{mode}")

    ensure_import("stashapi:stashapp-tools")
    from graphql import GraphQLUtils

    utils = GraphQLUtils(info["server_connection"])
    result = utils.parse_jav_metadata()
    print(json.dumps({"output": result}, ensure_ascii=False))
    return int(result["error"] > 0)


if __name__ == "__main__":
    sys.exit(main())
