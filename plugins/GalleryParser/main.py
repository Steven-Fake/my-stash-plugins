import json
import sys

from graphql import GraphQLUtils


def main():
    info = json.load(sys.stdin)
    mode = info.get("args", {}).get("mode")
    if mode != "parse_galleries_metadata":
        raise ValueError(f"未知任务：{mode}")
    utils = GraphQLUtils(info["server_connection"])
    result = utils.parse_galleries_metadata()
    print(json.dumps({"output": result}, ensure_ascii=False))
    return 1 if result.get("error") or result.get("update_error") else 0


if __name__ == "__main__":
    sys.exit(main())
