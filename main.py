import asyncio
import os
import json
import time
from datetime import datetime, timedelta
from playwright.async_api import async_playwright

from decode_livefeed import decode_livefeed  # 你已有的解码器

SAVE_DIR = "livefeed_dump"
JSON_DIR = "livefeed_json"
LOG_DIR = "logs"

os.makedirs(SAVE_DIR, exist_ok=True)
os.makedirs(JSON_DIR, exist_ok=True)
os.makedirs(LOG_DIR, exist_ok=True)


async def run_capture(duration=3600, context_lifetime=3600):
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=50)

        start_time = time.time()

        async def new_context():
            """新建 context + page 并绑定响应处理"""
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
                        ts_str = (datetime.utcnow() + timedelta(hours=8)).strftime("%Y%m%d_%H%M%S")

                        # 保存 bin 文件
                        filename = os.path.join(SAVE_DIR, f"livefeed_{ts_str}.bin")
                        with open(filename, "wb") as f:
                            f.write(body)
                        print(f"[+] Saved LiveFeed response: {filename} ({len(body)} bytes)")

                        # 解码
                        try:
                            flights = decode_livefeed(body)
                            if flights:
                                json_file = os.path.join(JSON_DIR, f"flights_{ts_str}.json")
                                with open(json_file, "w", encoding="utf-8") as f:
                                    json.dump(flights, f, indent=2, ensure_ascii=False)
                                print(f"[✈] Decoded {len(flights)} flights -> {json_file}")
                        except Exception as e:
                            print("[-] Error in decode_livefeed:", e)

                    except Exception as e:
                        print("[-] Error handling LiveFeed:", e)

            page.on("response", handle_response)
            return context, page

        # 初始 context
        context, page = await new_context()
        context_start = time.time()

        while time.time() - start_time < duration:
            try:
                # 定期重启 context 避免内存泄露
                if time.time() - context_start > context_lifetime:
                    print("[*] Restarting context to prevent memory leaks...")
                    try:
                        await context.close()
                    except Exception as e:
                        print("[-] Error closing context:", e)
                    context, page = await new_context()
                    context_start = time.time()

                # 访问页面
                await page.goto(
                    # "https://www.flightradar24.com/32.82,119.09/7",
                    "https://www.flightradar24.com/35.21,113.85/6",
                    wait_until="domcontentloaded",
                    timeout=0
                )
                print("[*] Page loaded. Listening for LiveFeed...")

                # 保持 29 分钟再刷新
                await asyncio.sleep(29 * 60)

            except Exception as e:
                # 记录错误并重建 context
                ts_str = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
                log_file = os.path.join(LOG_DIR, f"error_{ts_str}.log")
                with open(log_file, "w", encoding="utf-8") as f:
                    f.write(str(e))
                print(f"[-] Exception occurred, written to {log_file}: {e}")

                try:
                    await context.close()
                except:
                    pass
                context, page = await new_context()
                context_start = time.time()
                await asyncio.sleep(5)

        await browser.close()


if __name__ == "__main__":
    # 运行 24 小时，每小时重启 context
    asyncio.run(run_capture(duration=5* 24 * 3600, context_lifetime=7200))
