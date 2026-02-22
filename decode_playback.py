import os
import json
import struct
import datetime
from datetime import datetime, timedelta
from decode_livefeed import *

# --- 导入/重定义 Protobuf 解码函数 ---
# ⚠️ 注意: 请确保您的 decode_livefeed.py 中包含了所有 Protobuf 辅助函数
# 如果您没有 decode_livefeed.py 文件，请将所有 Protobuf 函数（A-Z）复制到这里

# 假设所有解码工具函数（read_varint, parse_message, etc.）都在同一文件中或已导入

# ===================================================================
# 复制您之前提供的 Protobuf 解码函数部分到此处
# 包括：read_varint, read_fixed32, to_signed_from_twos_complement, 
# zigzag_decode, read_length_delimited, FIELD_MAP, ts_to_str, ms_to_str,
# parse_message, read_signed_varint_guess, parse_history_point, 
# parse_history_block, reconstruct_history, is_valid_flight, decode_livefeed
#
# 为了避免冗余，我不会重复列出这些函数，但它们是必需的。
# ===================================================================

# --- 新增：Protobuf 字段分析函数 ---

SAVE_DIR = "playback_dump"
JSON_DIR = "playback_json"
LOG_DIR = "logs"

def analyze_protobuf_fields(data, field_map):
    """
    遍历整个 Protobuf 消息，分析每个字段的编号、Wire Type 和出现次数。
    
    Args:
        data (bytes): Protobuf 原始数据。
        field_map (dict): 字段映射表 (FIELD_MAP)。
        
    Returns:
        dict: 字段分析结果。
    """
    pos = 0
    end = len(data)
    analysis = {}
    
    # Protobuf Wire Types 映射
    WIRE_TYPES = {
        0: "Varint",
        1: "Fixed64",
        2: "Length-delimited",
        3: "Start Group (Deprecated)",
        4: "End Group (Deprecated)",
        5: "Fixed32",
        6: "Unknown/Invalid" # Type 6 在标准中未使用
    }
    
    # 尝试读取足够多的字段，直到遇到错误或结束
    while pos < end:
        try:
            key, pos_next = read_varint(data, pos)
            if key is None:
                break
        except Exception:
            pos += 1 # 跳过一个字节
            continue
            
        field_no = key >> 3
        wire_type = key & 0x07
        
        # 获取字段名称
        name, kind = field_map.get(field_no, (f"field_{field_no}", "unknown"))
        wire_name = WIRE_TYPES.get(wire_type, f"Unknown_{wire_type}")

        key_str = f"{field_no} ({wire_type}: {wire_name})"
        
        if key_str not in analysis:
            analysis[key_str] = {
                "name": name,
                "count": 0,
                "kind": kind,
                "sizes": []
            }
        analysis[key_str]["count"] += 1
        
        # 尝试跳过字段内容以继续解析
        try:
            if wire_type == 0:  # Varint
                _, pos = read_varint(data, pos_next)
                analysis[key_str]["sizes"].append(pos - pos_next)
            elif wire_type == 1:  # Fixed64
                pos = pos_next + 8
                analysis[key_str]["sizes"].append(8)
            elif wire_type == 2:  # Length-delimited
                length, pos_len = read_varint(data, pos_next)
                if length is None or pos_len + length > end:
                    pos = end # 长度不合法，直接结束
                    continue
                pos = pos_len + length
                analysis[key_str]["sizes"].append(length)
            elif wire_type == 5:  # Fixed32
                pos = pos_next + 4
                analysis[key_str]["sizes"].append(4)
            else:
                # 遇到您遇到的 Wire Type 7 等非标准类型
                pos = pos_next + 1 # 简单跳过 1 字节
                # print(f"Skipping unknown wire type {wire_type} for field {field_no} at pos {pos}")
        except Exception:
            pos = pos_next + 1 # 跳过一个字节
    
    # 格式化输出
    for key, data in analysis.items():
        data["size_info"] = f"Min={min(data['sizes'])} / Max={max(data['sizes'])}" if data["sizes"] else "N/A"
        del data["sizes"]

    return analysis

# -------------------------------------------------------------------
# 主程序
# -------------------------------------------------------------------

def run_test(bin_file_path):
    """加载文件，进行解码和字段分析"""
    if not os.path.exists(bin_file_path):
        print(f"❌ 错误: 文件未找到 - {bin_file_path}")
        return

    print(f"--- 载入文件: {bin_file_path} ---")
    with open(bin_file_path, "rb") as f:
        raw_data = f.read()
    
    print(f"文件大小: {len(raw_data)} bytes")
    print("-" * 30)

    ## 1. 字段结构分析
    print("## 🔍 Protobuf 字段结构分析")
    try:
        # FIELD_MAP 是您在爬虫代码中定义的字段映射表
        field_analysis = analyze_protobuf_fields(raw_data, FIELD_MAP)
        
        # 按字段编号排序
        sorted_analysis = dict(sorted(field_analysis.items(), key=lambda item: int(item[0].split(' ')[0])))
        
        print(json.dumps(sorted_analysis, indent=2, ensure_ascii=False))
        print("-" * 30)
        
    except Exception as e:
        print(f"❌ 字段结构分析失败: {e}")
        print("-" * 30)

    ## 2. 航班解码测试
    print("## ✈️ 航班数据解码测试")
    try:
        flights = decode_livefeed(raw_data)
        
        print(f"✅ 成功解码出 {len(flights)} 航班记录。")
        
        if flights:
            print("\n--- 首个航班记录摘要 ---")
            first_flight = flights[0]
            
            summary = {
                "fr24_id": first_flight.get("fr24_id"),
                "callsign": first_flight.get("callsign"),
                "lat": first_flight.get("lat"),
                "lon": first_flight.get("lon"),
                "alt": first_flight.get("alt"),
                "gspeed": first_flight.get("gspeed"),
                "timestamp_ms": first_flight.get("timestamp_ms"),
                "history_points_count": len(first_flight.get("history_points", [])),
            }
            print(json.dumps(summary, indent=2, ensure_ascii=False))
            
            if first_flight.get("history_points"):
                print("\n- 历史轨迹点 (前 3 个):")
                print(json.dumps(first_flight["history_points"][:3], indent=2, ensure_ascii=False))

        
    except Exception as e:
        print(f"❌ 航班数据解码失败: {e}")
        import traceback
        traceback.print_exc()

# -------------------------------------------------------------------
# 运行测试
# -------------------------------------------------------------------

def export_flights_to_json(bin_file_path, json_output_dir):
    """
    加载二进制文件，解码航班数据，并导出为 JSON 文件，文件名使用数据中的时间戳。
    """
    if not os.path.exists(bin_file_path):
        print(f"❌ 错误: 文件未找到 - {bin_file_path}")
        return

    print(f"--- 载入并解码文件: {bin_file_path} ---")
    
    try:
        # 使用你验证成功的 decode_livefeed 函数
        flights = decode_livefeed(bin_file_path)
        
        if not flights:
            print("❌ 解码失败：未找到任何航班数据。")
            return
            
        # ----------------------------------------------------
        # 提取时间戳用于命名文件
        # ----------------------------------------------------
        first_flight_ts = None
        
        # 尝试从第一条记录中获取毫秒时间戳 (timestamp_ms)
        if flights[0].get("timestamp_ms"):
            # 格式为 YYYY-MM-DDTHH:MM:SSZ
            ts_iso = flights[0]["timestamp_ms"] 
            
            # 将 ISO 格式转为文件名友好格式 YYYYMMDD_HHMMSS
            # 兼容时间戳是秒/毫秒的旧逻辑，这里确保它已经是字符串
            try:
                dt_obj = datetime.datetime.fromisoformat(ts_iso.replace('Z', '+00:00'))
                first_flight_ts = dt_obj.strftime("%Y%m%d_%H%M%S")
            except Exception:
                 # 如果转换失败，使用文件的创建时间作为备份
                 file_ts = os.path.getctime(bin_file_path)
                 first_flight_ts = datetime.datetime.fromtimestamp(file_ts).strftime("%Y%m%d_%H%M%S")


        if not first_flight_ts:
             # 如果航班数据中没有时间戳，则使用文件创建时间
             file_ts = os.path.getctime(bin_file_path)
             first_flight_ts = datetime.datetime.fromtimestamp(file_ts).strftime("%Y%m%d_%H%M%S")
        
        # 构造 JSON 文件名
        json_filename = f"playback_flights_{first_flight_ts}.json"
        json_output_path = os.path.join(json_output_dir, json_filename)
        # ----------------------------------------------------

        # 封装数据
        export_data = {
            "data_timestamp_utc": flights[0].get("timestamp_ms"), # 使用第一个航班的时间戳作为数据时间戳
            "source_file": os.path.basename(bin_file_path),
            "flight_count": len(flights),
            "flights": flights
        }

        # 导出为 JSON 文件
        # 确保 JSON_DIR 存在
        os.makedirs(json_output_dir, exist_ok=True)
        
        with open(json_output_path, "w", encoding="utf-8") as f:
            json.dump(export_data, f, indent=2, ensure_ascii=False)
        
        print(f"✅ 成功解码 {len(flights)} 架航班数据。")
        print(f"💾 数据已保存到 JSON 文件: {json_output_path}")

    except Exception as e:
        print(f"❌ 导出过程中发生错误: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    print("\n" + "="*50)
    print(f"✈️ 开始批量解码 {SAVE_DIR} 目录下的所有 .bin 文件...")
    print("="*50)
    
    # 确保输出目录存在
    os.makedirs(JSON_DIR, exist_ok=True)
    
    decoded_count = 0
    total_files = 0

    # 遍历 SAVE_DIR 目录
    for filename in os.listdir(SAVE_DIR):
        if filename.endswith(".bin"):
            
            file_path = os.path.join(SAVE_DIR, filename)
            total_files += 1
            
            print(f"\n--- 正在处理文件: {filename} ---")
            
            try:
                # 1. 读取并解码文件
                # 注意：decode_playback 需要处理文件路径
                #flights = decode_livefeed(file_path)
                
                #if flights:
                # 2. 导出为 JSON
                # 注意：我们使用新的 export_flights_to_json 函数，它接收 flights 列表
                export_flights_to_json(file_path, JSON_DIR)
                decoded_count += 1
                #else:
                   # print(f"❌ 文件 {filename} 解码成功，但未发现有效的航班记录。")
                
            except Exception as e:
                print(f"❌ 文件 {filename} 解码失败: {e}")
                # 推荐此处添加 traceback 打印，以便调试
                # import traceback; traceback.print_exc() 
                
    print("\n" + "="*50)
    print(f"✅ 批量解码完成：共发现 {total_files} 个 .bin 文件，成功解码 {decoded_count} 个文件。")
    print(f"JSON 文件已保存到 {JSON_DIR} 目录。")
    print("="*50)