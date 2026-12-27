"""手动下载课程资料时分块落盘，完成前不暴露半成品。"""

import httpx
from .platform import slugify, check_url, ChaoxingError, filename_from_disposition
from pathlib import Path


async def stream_resource(ctx, x, folder):
    check_url(x["url"])
    async with httpx.AsyncClient(follow_redirects=True, timeout=90) as client:
        for cookie in await ctx.cookies():
            if cookie["domain"].lstrip(".").endswith("chaoxing.com"):
                client.cookies.set(
                    cookie["name"],
                    cookie["value"],
                    domain=cookie["domain"],
                    path=cookie["path"],
                )
        async with client.stream(
            "GET", x["url"], headers={"Referer": x["ref"]}
        ) as response:
            kind = response.headers.get("content-type", "").lower()
            if (
                response.status_code != 200
                or "text/html" in kind
                or "application/json" in kind
            ):
                raise ChaoxingError("平台没有返回文件，请刷新资料或用平台原页查看")
            name = filename_from_disposition(
                response.headers.get("content-disposition", "")
            ) or slugify(x["name"], 100)
            suffix = Path(name).suffix[:14]
            stem = Path(name).stem[:64]
            target = folder / (stem + suffix)
            index = 1
            while target.exists():
                index += 1
                target = folder / f"{stem}_{index}{suffix}"
            tmp = folder / ".download.part"
            try:
                with tmp.open("wb") as f:
                    async for chunk in response.aiter_bytes(256 * 1024):
                        f.write(chunk)
                if tmp.stat().st_size == 0:
                    raise ChaoxingError("平台返回空文件")
                tmp.replace(target)
            finally:
                tmp.unlink(missing_ok=True)
            return target
