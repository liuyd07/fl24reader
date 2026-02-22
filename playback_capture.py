import requests
import brotli
import struct
import time
import os

SAVE_DIR = "playback_dump"
os.makedirs(SAVE_DIR, exist_ok=True)

HEADERS = {
    "content-type": "application/grpc-web+proto",
    "accept": "*/*",
    "origin": "https://www.flightradar24.com",
    "referer": "https://www.flightradar24.com/",
    "user-agent": "Mozilla/5.0",
    "fr24-platform": "web-25.338.0939",
    # 你必须把这个替换成你真实浏览器里的值，不然不会返回数据
    "fr24-device-id": "web-1jboovts8-19iIpmfINIxvmsf4duENl",
    "x-grpc-web": "1",
}

URL = "https://data-feed.flightradar24.com/fr24.feed.api.v1.Feed/Playback"


def grpc_web_extract_messages(raw_bytes: bytes):
    """
    gRPC-Web (binary) frame structure:
        1 byte: flags (0x00 = message)
        4 bytes: message length
        <message bytes>
    """
    msgs = []
    i = 0
    L = len(raw_bytes)

    while i + 5 <= L:
        flag = raw_bytes[i]
        msg_len = struct.unpack(">I", raw_bytes[i+1:i+5])[0]
        i += 5

        if i + msg_len > L:
            break

        if flag == 0x00:
            msg = raw_bytes[i:i+msg_len]
            msgs.append(msg)

        i += msg_len

    return msgs


def fetch_playback(bounds: str, timestamp: int):
    """
    bounds 示例：
        "35.8,34.1,120.1,118.9"
    timestamp 为 unix epoch（秒）
    """

    # gRPC payload = protobuf message（未压缩）
    # PlaybackRequest {
    #   int64 timestamp = 1;
    #   string bounds = 2;
    #   int32 maxage = 3;
    # }
    #
    # gRPC-Web 使用 protobuf tag:
    #   tag(1,t64)=0x08
    #   tag(2,string)=0x12
    #   tag(3,int32)=0x18
    #
    # 这里只编码所需字段
    import io

    buf = io.BytesIO()

    # timestamp (field=1, wire=varint)
    buf.write(b'\x08')
    # protobuf varint
    ts = timestamp
    while True:
        b = ts & 0x7F
        ts >>= 7
        if ts:
            buf.write(bytes([b | 0x80]))
        else:
            buf.write(bytes([b]))
            break

    # bounds (field=2, wire=string)
    b_bounds = bounds.encode()
    buf.write(b'\x12')
    buf.write(bytes([len(b_bounds)]))
    buf.write(b_bounds)

    # maxage (field=3, wire=varint)
    buf.write(b'\x18')
    buf.write(b'\x00')  # maxage=0，表示给定时间点的快照

    payload = buf.getvalue()

    # gRPC-Web 发送帧（必须加 5 字节 header）
    # 1 byte flag = 0x00
    # 4 bytes length
    grpc_frame = b'\x00' + struct.pack(">I", len(payload)) + payload

    resp = requests.post(URL, headers=HEADERS, data=grpc_frame)

    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}")

    # br 解压（服务器固定用 br）
    body = brotli.decompress(resp.content)

    # 解析 gRPC-Web frame
    msgs = grpc_web_extract_messages(body)

    if not msgs:
        print("没有解析到任何 protobuf message。")
        return None

    # 通常只有 1 条 message
    return msgs[0]


def save_bin(msg: bytes, ts: int):
    fn = os.path.join(SAVE_DIR, f"playback_{ts}.bin")
    with open(fn, "wb") as f:
        f.write(msg)
    print(f"保存: {fn}")


if __name__ == "__main__":

    # 示例：抓取 2025-12-06 10:00 到 10:10，每分钟一个
    bounds = "50.0,0.0,160.0,-20.0"  # 自己替换为 map bounds
    t0 = 1733479200                 # 起始 unix time
    t1 = t0 + 600                   # 结束
    step = 60                       # 每分钟抓一次

    for ts in range(t0, t1+1, step):
        print("抓取", ts)
        msg = fetch_playback(bounds, ts)
        if msg:
            save_bin(msg, ts)
        time.sleep(0.4)
