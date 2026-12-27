import asyncio

from playwright.async_api import async_playwright

from ink.submit import SubmissionService


def test_confirm_modal_handles_stacked_time_check_popup():
    service = SubmissionService()

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch(channel="msedge", headless=True)
            page = await browser.new_page()
            await page.set_content(
                """
                <div class="maskDiv" id="workpop">
                  <a id="popok" role="button">提交</a>
                  <a id="popno" role="button">取消</a>
                </div>
                <div class="maskDiv" id="worktoast" style="display:none">
                  <a id="toastok" role="button">确定</a>
                </div>
                <script>
                  window.steps = [];
                  document.getElementById("popok").onclick = () => {
                    window.steps.push("submit");
                    document.getElementById("workpop").style.display = "none";
                    setTimeout(() => {
                      document.getElementById("worktoast").style.display = "block";
                    }, 400);
                  };
                  document.getElementById("toastok").onclick = () => {
                    window.steps.push("time-check");
                    document.getElementById("worktoast").style.display = "none";
                  };
                </script>
                """
            )
            await service._confirm_modal(page)
            assert await page.evaluate("window.steps") == ["submit", "time-check"]
            await browser.close()

    asyncio.run(run())


def test_confirm_modal_waits_for_delayed_popup_and_clicks_submit():
    service = SubmissionService()  # only _confirm_modal is used

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch(channel="msedge", headless=True)
            page = await browser.new_page()
            await page.set_content(
                """
                <div class="maskDiv" id="workpop" style="display:none">
                  <div class="popDiv">
                    <a id="popok" role="button"></a>
                    <a id="popno" role="button"></a>
                  </div>
                </div>
                <script>
                  window.clicked = "";
                  document.getElementById("popok").onclick = () => {
                    window.clicked = "submit";
                    document.getElementById("workpop").style.display = "none";
                  };
                  document.getElementById("popno").onclick = () => {
                    window.clicked = "cancel";
                    document.getElementById("workpop").style.display = "none";
                  };
                  setTimeout(() => {
                    document.getElementById("popok").textContent = "\\u63d0\\u4ea4";
                    document.getElementById("popno").textContent = "\\u53d6\\u6d88";
                    document.getElementById("workpop").style.display = "block";
                  }, 1200);
                </script>
                """
            )
            await service._confirm_modal(page)
            assert await page.evaluate("window.clicked") == "submit"
            await browser.close()

    asyncio.run(run())
