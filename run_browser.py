import asyncio
from playwright.async_api import async_playwright

async def main():
    async with async_playwright() as p:

        browser = await p.chromium.launch(
            headless=False,
            args=[
                "--proxy-server=127.0.0.1:8080",  # 使用 mitmproxy
            ]
        )

        context = await browser.new_context(
            ignore_https_errors=True,               # <<< 关键修复行
            viewport={"width": 1400, "height": 900}
        )

        # 必须设置正确 localStorage 才会出现 Playback 按钮
        await context.add_init_script("""
            localStorage.setItem("fr24-device-id", "web-playback-12345");
            localStorage.setItem("fr24-platform", "web-25.338.0939");
        """)

        page = await context.new_page()

        print("[*] Opening FR24...")
        await page.goto(
            "https://www.flightradar24.com/2025-12-01/03:34/20x/35.21,113.85/6",
            timeout=0
        )

        print(">>> 页面打开成功后，等待左下角 Playback 控件出现，点击播放即可。")
        print(">>> mitmproxy 会自动捕获并保存 Playback 二进制数据！")

        while True:
            await asyncio.sleep(1)

asyncio.run(main())
