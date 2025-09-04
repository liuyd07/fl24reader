import asyncio
import os
import json
import time
from playwright.async_api import async_playwright
from datetime import datetime,timedelta

from decode_livefeed import decode_livefeed  # 你之前写好的解码器

SAVE_DIR = "livefeed_dump"
JSON_DIR = "livefeed_json"


async def run_capture(duration=3600):  # 默认运行 1 小时
    os.makedirs(SAVE_DIR, exist_ok=True)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=50)

        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/138.0.0.0 Safari/537.36"
            ),
            locale="zh-CN",
            viewport={"width": 1400, "height": 900}
        )
        page = await context.new_page()

        async def handle_response(response):
            url = response.url
            if "LiveFeed" in url:
                try:
                    body = await response.body()
                    ts = int(time.time() * 1000)

                    # 生成时间戳
                    ts_str = (datetime.utcnow() + + timedelta(hours=8)).strftime("%Y%m%d_%H%M%S")

                    # 保存 bin 文件
                    filename = os.path.join(SAVE_DIR, f"livefeed_{ts_str}.bin")
                    with open(filename, "wb") as f:
                        f.write(body)
                    print(f"[+] Saved LiveFeed response: {filename} ({len(body)} bytes)")

                    # 解码
                    flights = decode_livefeed(body)

                    if flights:
                        json_file = os.path.join(JSON_DIR, f"flights_{ts_str}.json")
                        with open(json_file, "w", encoding="utf-8") as f:
                            json.dump(flights, f, indent=2, ensure_ascii=False)
                        print(f"[✈] Decoded {len(flights)} flights -> {json_file}")

                except Exception as e:
                    print("[-] Error handling LiveFeed:", e)

        page.on("response", handle_response)

        start = time.time()
        while time.time() - start < duration:
            # 打开或刷新页面
            await page.goto(
                "https://www.flightradar24.com/32.82,119.09/7",
                wait_until="domcontentloaded",
                timeout=0
            )
            print("[*] Page loaded. Listening for LiveFeed...")

            # 保持 29 分钟再刷新（FR24 30 分钟会超时）
            await asyncio.sleep(29 * 60)

        await browser.close()


if __name__ == "__main__":
    # 运行 6 小时，你可以改成任意秒数，比如 12*3600
    asyncio.run(run_capture(duration=24 * 3600))
