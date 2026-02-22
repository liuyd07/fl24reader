import asyncio
import os
import json
from datetime import datetime
from playwright.async_api import async_playwright


SAVE_DIR = "playback_dump"
JSON_DIR = "playback_json"
os.makedirs(SAVE_DIR, exist_ok=True)
os.makedirs(JSON_DIR, exist_ok=True)


async def run_capture():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=50)

        # ★★★ 使用“正常模式”的 browser.new_context，不要乱改 UA，否则 Playback 按钮不出现 ★★★
        context = await browser.new_context(
            locale="zh-CN",
            viewport={"width": 1400, "height": 900},
        )
        page = await context.new_page()

        # 创建 CDP Client
        client = await context.new_cdp_session(page)

        # 启动网络监听
        await client.send("Network.enable")

        # ---- 正确的 callback 注册方式 ----
        async def on_response_received(params):
            try:
                request_id = params["requestId"]
                response = params["response"]
                url = response["url"]

                if "/fr24.feed.api.v1.Feed/Playback" not in url:
                    return

                print("[*] Playback response detected:", url)

                # 读取 body
                body_data = await client.send(
                    "Network.getResponseBody",
                    {"requestId": request_id}
                )

                body = body_data.get("body", "")
                is_base64 = body_data.get("base64Encoded", False)

                from base64 import b64decode
                raw = b64decode(body) if is_base64 else body.encode()

                # 保存
                ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
                fn = os.path.join(SAVE_DIR, f"playback_{ts}.bin")
                with open(fn, "wb") as f:
                    f.write(raw)
                print(f"[+] Saved {fn}, {len(raw)} bytes")

            except Exception as e:
                print("[-] error reading playback:", e)

        # ★★★ 注册事件（不要使用装饰器）
        client.on("Network.responseReceived", on_response_received)

        # 打开带 Playback 按钮的 URL
        # ❗千万不要写 35.21,113.85/6 这种，这不是 playback 模式
        # 必须用官方 “历史回放” URL 才会触发 Playback 请求
        await page.goto(
            "https://www.flightradar24.com/2025-12-01/03:34/20x/35.21,113.85/6",
            wait_until="networkidle"
        )

        print("[*] Page opened. Waiting for Playback…")

        # 等你点击界面上的 ▶ 播放按钮
        while True:
            await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(run_capture())
