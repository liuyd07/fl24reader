import os
import json
import csv
import re
import math
from datetime import datetime
from tqdm import tqdm  # pip install tqdm

# 固定最多写入的历史点数量
MAX_HISTORY_POINTS = 10
# 拆分文件大小上限（单位：字节），这里设为 500MB
MAX_FILE_SIZE = 500 * 1024 * 1024


def build_headers():
    """构造固定的 CSV 表头"""
    headers = ["年", "月", "日", "时", "分", "秒",
               "时分秒文本",
               "高度", "高度_m",
               "纬度", "经度", "航向", "航速", "VN", "VE",
               "垂直速度", "批号"]
    # 固定10个历史点
    for i in range(1, MAX_HISTORY_POINTS + 1):
        headers.extend([
            f"历史点{i}_纬度",
            f"历史点{i}_经度",
            f"历史点{i}_t_offset_raw",
            f"历史点{i}_t_offset_s_guess"
        ])
    return headers


def extract_row(item):
    """提取一条 JSON 记录为扁平化字典"""
    ts = datetime.fromisoformat(item["timestamp"].replace("Z", "+00:00"))

    alt_ft = item.get("alt", "")
    alt_m = ""
    if isinstance(alt_ft, (int, float)):
        alt_m = round(alt_ft * 0.3048, 2)  # 英尺转米，保留2位小数

    track = item.get("track", "")
    gspeed = item.get("gspeed", "")
    vn, ve = "", ""
    if isinstance(track, (int, float)) and isinstance(gspeed, (int, float)):
        rad = math.radians(track)
        vn = round(gspeed * math.cos(rad), 2)
        ve = round(gspeed * math.sin(rad), 2)

    row = {
        "年": ts.year,
        "月": ts.month,
        "日": ts.day,
        "时": ts.hour,
        "分": ts.minute,
        "秒": ts.second,
        "时分秒文本": f"{ts.hour:02d}:{ts.minute:02d}:{ts.second:02d}",
        "高度": alt_ft,
        "高度_m": alt_m,
        "纬度": item.get("lat", ""),
        "经度": item.get("lon", ""),
        "航向": track,
        "航速": gspeed,
        "VN": vn,
        "VE": ve,
        "垂直速度": item.get("vspeed", ""),
        "批号": item.get("callsign", "")
    }

    history_points = item.get("history_points", [])[:MAX_HISTORY_POINTS]
    for i in range(MAX_HISTORY_POINTS):
        if i < len(history_points):
            hp = history_points[i]
            row[f"历史点{i + 1}_纬度"] = hp.get("lat", "")
            row[f"历史点{i + 1}_经度"] = hp.get("lon", "")
            row[f"历史点{i + 1}_t_offset_raw"] = hp.get("t_offset_raw", "")
            row[f"历史点{i + 1}_t_offset_s_guess"] = hp.get("t_offset_s_guess", "")
        else:
            row[f"历史点{i + 1}_纬度"] = ""
            row[f"历史点{i + 1}_经度"] = ""
            row[f"历史点{i + 1}_t_offset_raw"] = ""
            row[f"历史点{i + 1}_t_offset_s_guess"] = ""

    return row


def process_json_file(filepath, headers, writers, file_sizes):
    """处理单个 JSON 文件，并写入 CSV"""
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)
    
    if len(data) < 10:
        data = data["flights"]

    for item in data:
        row = extract_row(item)

        # 按日期拆分文件
        day_key = f"{row['年']}-{row['月']:02d}-{row['日']:02d}"
        if day_key not in writers:
            writers[day_key] = []
            file_sizes[day_key] = []

        # 检查是否需要新建分卷
        if not writers[day_key] or file_sizes[day_key][-1] > MAX_FILE_SIZE:
            part = len(writers[day_key]) + 1
            out_filename = f"flights_{day_key}_part{part}.csv"
            f_out = open(out_filename, "w", newline="", encoding="utf-8-sig")
            writer = csv.DictWriter(f_out, fieldnames=headers)
            writer.writeheader()
            writers[day_key].append((f_out, writer))
            file_sizes[day_key].append(0)

        f_out, writer = writers[day_key][-1]

        writer.writerow(row)
        file_sizes[day_key][-1] += sum(len(str(v)) for v in row.values())


def get_exported_days(output_folder="."):
    """扫描目录，获取已存在的日期集合"""
    exported_days = set()
    for f in os.listdir(output_folder):
        if f.startswith("flights_") and f.endswith(".csv"):
            # 文件名格式：flights_YYYY-MM-DD_partX.csv
            parts = f.split("_")
            if len(parts) >= 3:
                day_key = parts[1]  # YYYY-MM-DD
                exported_days.add(day_key)
    return exported_days


# 用正则快速匹配 timestamp
ts_pattern = re.compile(r'"timestamp"\s*:\s*"([^"]+)"')


def fast_get_day_key(filepath):
    """快速获取 JSON 文件的日期，不完整解析 JSON"""
    with open(filepath, "r", encoding="utf-8") as f:
        head = f.read(500)  # 只读前 500 字节
    match = ts_pattern.search(head)
    if match:
        ts_str = match.group(1).replace("Z", "+00:00")
        ts = datetime.fromisoformat(ts_str)
        return f"{ts.year}-{ts.month:02d}-{ts.day:02d}"
    return None

def get_day_key_from_filename(filepath):
    """
    从完整路径提取文件名并解析日期。
    支持格式: flights_YYYYMMDD_HHMMSS.json 或 playback_flights_YYYYMMDD_HHMMSS.json
    返回格式 YYYY-MM-DD
    """
    filename = os.path.basename(filepath)  # 去掉路径
    parts = filename.split("_")
    
    datestr = None
    
    # 1. 检查是否为新格式: playback_flights_YYYYMMDD_HHMMSS.json (包含 'playback_flights')
    if filename.startswith("playback_flights_") and len(parts) >= 3:
        # 日期部分是 parts[2]
        datestr = parts[2]  # 例如: "20251201"
    
    # 2. 检查是否为旧格式: flights_YYYYMMDD_HHMMSS.json (或任何以 flights_ 开头的)
    elif filename.startswith("flights_") and len(parts) >= 2:
        # 日期部分是 parts[1]
        datestr = parts[1]  # 例如: "20250824"
    
    else:
        # 不支持的格式
        return None
    
    # 3. 解析日期字符串
    if datestr and len(datestr) >= 8:
        # 提取 YYYYMMDD
        datestr = datestr[:8]
        if datestr.isdigit():
            return f"{datestr[:4]}-{datestr[4:6]}-{datestr[6:]}"
        
    return None

def main():
    input_folder = "playback_json"
    output_folder = "."
    headers = build_headers()
    writers = {}
    file_sizes = {}

    exported_days = get_exported_days(output_folder)
    print("已导出的日期:", exported_days)

    # 直接从文件名筛选需要处理的文件
    all_files = [os.path.join(input_folder, f) for f in os.listdir(input_folder) if f.endswith(".json")]
    print(len(all_files))
    json_files = []
    for filepath in all_files:
        day_key = get_day_key_from_filename(filepath)
        if day_key and day_key not in exported_days:
            json_files.append(filepath)

    print(f"待处理 JSON 文件数: {len(json_files)}")

    for filepath in tqdm(json_files, desc="Processing JSON files"):
        process_json_file(filepath, headers, writers, file_sizes)

    # 关闭所有文件
    for day_files in writers.values():
        for f_out, _ in day_files:
            f_out.close()


if __name__ == "__main__":
    main()
