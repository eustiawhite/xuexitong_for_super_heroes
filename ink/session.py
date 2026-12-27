"""单独的本机 Edge 会话。用户直接在学习通页面登录。"""

import asyncio
from playwright.async_api import async_playwright
from .archive import fingerprint, save
from .platform import NotAuthenticated
from .sections import Client

LOGIN = "https://passport2.chaoxing.com/login?fid=&newversion=true&refer=https%3A%2F%2Fi.chaoxing.com%2Fbase"


class Session:
    def __init__(self, db):
        self.db = db
        self.path = db.root / "session.json"
        self.driver = self.browser = self.ctx = None
        self.connected = False

    async def open(self):
        if not self.ctx:
            if not self.driver:
                self.driver = await async_playwright().start()
            self.browser = await self.driver.chromium.launch(
                channel="msedge", headless=False
            )
            self.ctx = await self.browser.new_context(
                locale="zh-CN",
                timezone_id="Asia/Shanghai",
                storage_state=str(self.path) if self.path.exists() else None,
            )
            self.browser.on("disconnected", self.disconnected)
        return self.ctx

    def disconnected(self, *args):
        self.ctx = self.browser = None
        self.connected = False

    async def owner(self):
        uid = next(
            (
                x["value"]
                for x in await self.ctx.cookies("https://i.chaoxing.com")
                if x["name"] == "_uid"
            ),
            None,
        )
        if not uid:
            return None
        key = fingerprint(uid)
        if self.db.store.get("owner", key) != key:
            raise ValueError(
                "此目录绑定了另一个账号，请用原账号登录，或使用独立项目目录"
            )
        return key

    async def client(self):
        ctx = await self.open()
        if not await self.owner():
            raise NotAuthenticated("请先登录学习通")
        return Client(ctx, 1600)

    async def refresh(self):
        cli = await self.client()
        courses = await cli.fetch_courses()
        self.db.store["owner"] = await self.owner()
        self.db.merge_courses(courses)
        save(self.path, await self.ctx.storage_state())
        self.connected = True
        return f"已读取 {len(courses)} 门课程"

    async def login(self):
        await self.open()
        await self.ctx.clear_cookies()
        self.connected = False
        page = await self.ctx.new_page()
        await page.goto(LOGIN, wait_until="domcontentloaded")
        await page.bring_to_front()
        for _ in range(240):
            await asyncio.sleep(1.25)
            if not self.ctx or page.is_closed():
                break
            if await self.owner():
                return await self.refresh()
        raise ValueError("未检测到登录成功，请重试")

    async def logout(self):
        await self.close()
        self.path.unlink(missing_ok=True)
        self.connected = False
        return "已清除本程序的本机登录会话，归档仍可离线查看"

    async def close(self):
        if self.browser:
            await self.browser.close()
        if self.driver:
            await self.driver.stop()
            self.driver = None
