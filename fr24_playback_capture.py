from mitmproxy import http
import datetime
import os

SAVE_DIR = "playback_bin"
os.makedirs(SAVE_DIR, exist_ok=True)

class Fr24PlaybackAddon:

    def response(self, flow: http.HTTPFlow):

        url = flow.request.pretty_url

        if "fr24.feed.api.v1.Feed/Playback" not in url:
            return

        print("[*] Captured Playback:", url)

        # 回放时间来自 request body（protobuf 编码里面）
        # 为简单起见，这里文件名先用当前时间
        ts = datetime.datetime.utcnow().strftime("%Y%m%d_%H%M%S")

        bin_path = os.path.join(SAVE_DIR, f"playback_{ts}.bin")

        # gRPC-Web 的响应 body 是二进制 — mitmproxy 可以直接读出
        raw = flow.response.raw_content
        if raw:
            with open(bin_path, "wb") as f:
                f.write(raw)
            print(f"[+] Saved Playback body -> {bin_path} ({len(raw)} bytes)")
        else:
            print("[-] No raw_content")

addons = [
    Fr24PlaybackAddon()
]
