"""为一份本地作业请求暂存。没有正式提交入口。"""

import re
import sys
import time

from fetch import api

if __name__ == "__main__":
    if len(sys.argv) != 2 or not re.fullmatch("[a-f0-9]{18}", sys.argv[1]):
        sys.exit("用法：draft.bat <作业 ID>")
    ticket = api("draft", {"id": sys.argv[1], "upload": True})["job"]
    while True:
        job = api("state")["job"]
        if job.get("id") != ticket:
            sys.exit("草稿结果无法核对，请先检查学习通，不要直接重试。")
        if not job["busy"]:
            if not job.get("success"):
                sys.exit(job["message"])
            print(job["message"])
            break
        time.sleep(1)
