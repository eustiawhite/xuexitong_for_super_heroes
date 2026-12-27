"""本地模型按资料索引中的 ID 下载一份资料。"""

import json, sys, time, re
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError


def api(path, data=None):
    req = Request(
        "http://127.0.0.1:8768/api/" + path,
        json.dumps(data).encode() if data else None,
        {"Content-Type": "application/json", "X-Homework-Desk": "1"},
    )
    try:
        with urlopen(req, timeout=30) as f:
            return json.load(f)
    except HTTPError as e:
        sys.exit(json.load(e)["error"])
    except URLError:
        sys.exit("请先启动本程序并完成登录。")


if __name__ == "__main__":
    if len(sys.argv) != 2 or not re.fullmatch("[a-f0-9]{18}", sys.argv[1]):
        sys.exit("用法：fetch.bat <resources.json 中的 id>")
    uid = sys.argv[1]
    job = api("download", {"id": uid})["job"]
    while True:
        state = api("state")
        item = next((x for x in state["resources"] if x["id"] == uid), None)
        if item and item["local"]:
            from pathlib import Path

            print(Path(__file__).resolve().parent / "data" / item["local"])
            break
        if state["job"]["id"] != job or not state["job"]["busy"]:
            sys.exit(state["job"]["message"])
        time.sleep(1)
