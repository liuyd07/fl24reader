import json
import base64
from pathlib import Path

NETWORK_FILE = "network_data_playback.json"
OUTPUT_FILE = "playback_data.json"

def is_playback_request(entry):
    """判断是否是 Playback 请求"""
    url = entry.get("url", "")
    resource_type = entry.get("resource_type", "")
    return "playback" in url and resource_type in ("xhr", "fetch")

def decode_post_data(entry):
    """尝试解码 POST 数据"""
    post_data = entry.get("post_data")
    if not post_data:
        return None
    try:
        # 有些 POST 数据是 base64 编码
        return base64.b64decode(post_data).decode("utf-8")
    except Exception:
        # 不是 base64 或 utf-8 可解码，直接返回原始字符串
        return post_data

def main():
    network_path = Path(NETWORK_FILE)
    if not network_path.exists():
        print(f"{NETWORK_FILE} 不存在")
        return

    with open(network_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    playback_entries = [entry for entry in data if is_playback_request(entry)]
    print(f"找到 {len(playback_entries)} 条 Playback 请求")

    parsed_results = []
    for entry in playback_entries:
        post_data_decoded = decode_post_data(entry)
        result = {
            "url": entry.get("url"),
            "method": entry.get("method"),
            "headers": entry.get("headers"),
            "post_data": post_data_decoded,
            "resource_type": entry.get("resource_type"),
        }

        # 尝试解析 JSON 数据（如果是 JSON）
        if post_data_decoded:
            try:
                json_data = json.loads(post_data_decoded)
                result["json_data"] = json_data
            except Exception:
                result["json_data"] = None

        parsed_results.append(result)

    # 保存解析后的 Playback 数据
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(parsed_results, f, ensure_ascii=False, indent=2)

    print(f"已保存解析后的 Playback 数据到 {OUTPUT_FILE}")

if __name__ == "__main__":
    main()
