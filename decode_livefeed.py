import struct
import json
import datetime


# ===== 基础工具 =====

def read_varint(buf, pos):
    """解码 protobuf varint"""
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise IndexError("varint 超出范围")
        b = buf[pos]
        pos += 1
        result |= ((b & 0x7F) << shift)
        if not (b & 0x80):
            break
        shift += 7
    return result, pos


def read_fixed32(buf, pos):
    """解码 protobuf fixed32"""
    val = struct.unpack_from("<I", buf, pos)[0]
    fval = struct.unpack_from("<f", buf, pos)[0]
    return (val, fval), pos + 4

def to_signed_from_twos_complement(u, bits=64):
    """把 varint（按无符号解出的 u）转为有符号整型（two's complement）。"""
    sign_bit = 1 << (bits - 1)
    mask = (1 << bits) - 1
    u &= mask
    return u - (1 << bits) if (u & sign_bit) else u

def zigzag_decode(u):
    """sint 的 zigzag 反变换（不一定用得上，兜底用）。"""
    return (u >> 1) ^ -(u & 1)


def read_length_delimited(buf, pos):
    """解码长度前缀的 string / bytes / message"""
    length, pos = read_varint(buf, pos)
    data = buf[pos:pos + length]
    pos += length
    return data, pos


# ===== 字段号映射 =====
FIELD_MAP = {
    1:  ("fr24_id",      "varint_or_hex"),  # 统一转 hex 字符串
    2:  ("lat",          "fixed32float"),
    3:  ("lon",          "fixed32float"),
    4:  ("track",        "varint"),
    5:  ("alt",          "varint"),
    6:  ("gspeed",       "varint"),
    7:  ("vspeed",       "varint"),
    8:  ("reserved",     "varint"),
    9:  ("timestamp",    "varint_ts"),
    10: ("reserved2",    "varint"),
    11: ("callsign",     "string"),
    12: ("squawk",       "varint_str"),
    14: ("history",      "history"),       # 特殊解码
    15: ("timestamp_ms", "varint_ts"),
}


def ts_to_str(ts):
    """秒/毫秒转UTC时间"""
    if ts > 1e12:  # 毫秒
        return datetime.datetime.utcfromtimestamp(ts / 1000).isoformat() + "Z"
    elif ts > 1e9:  # 秒
        return datetime.datetime.utcfromtimestamp(ts).isoformat() + "Z"
    return None

def ms_to_str(ms):
    try:
        sec = ms / 1000.0
        return datetime.fromtimestamp(sec, tz=datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    except Exception:
        return None

# ===== 递归解码 =====

def parse_message(buf, pos=0, end=None):
    """递归解析 protobuf 消息"""
    msg = {}
    if end is None:
        end = len(buf)

    while pos < end:
        try:
            key, pos = read_varint(buf, pos)
        except (IndexError, ValueError):
            break

        field = key >> 3
        wire = key & 0x07

        # 语义字段名
        name, kind = FIELD_MAP.get(field, (f"field_{field}", "unknown"))

        if wire == 0:  # varint
            val, pos = read_varint(buf, pos)
            # if name == "fr24_id":
            #     # 尝试转成 hex 字符串
            #     msg[name] = f"{val:x}"
            # elif name in ("timestamp", "timestamp_ms"):
            #     msg[name] = ts_to_str(val) or val
            # else:
            #     msg[name] = val

            if kind == "varint_or_hex":
                msg[name] = f"{val:x}"
            elif kind == "varint_ts":
                msg[name] = ts_to_str(val) or val
            elif kind == "varint_ms":
                msg[name] = ms_to_str(val) or val
            elif kind == "varint_str":
                msg[name] = str(val)
            else:
                msg[name] = val

        elif wire == 1:  # fixed64
            val = struct.unpack_from("<Q", buf, pos)[0]
            pos += 8
            msg[name] = val

        elif wire == 2:
            data, pos = read_length_delimited(buf, pos)
            if data is None:
                return msg if msg else None, pos
            elif kind == "history":
                msg[name] = parse_history_block(data)
            else:
                try:
                    text = data.decode("utf-8")
                    msg[name] = text
                except UnicodeDecodeError:
                    submsg = parse_message(data, 0, len(data))
                    if name in msg:
                        if isinstance(msg[name], list):
                            msg[name].append(submsg)
                        else:
                            msg[name] = [msg[name], submsg]
                    else:
                        msg[name] = submsg

            # data, pos = read_length_delimited(buf, pos)
            # if data is None:
            #     return msg if msg else None, pos
            # if kind == "string":
            #     try:
            #         msg[name] = data.decode("utf-8")
            #     except UnicodeDecodeError:
            #         msg[name] = data.hex()
            # elif kind == "history":
            #     msg[name] = parse_history_block(data)
            # else:
            #     # 可能是嵌套 message（例如最外层 repeated Aircraft）
            #     # 尝试解析为子消息；若空则原样 bytes
            #     sub = parse_message(data, 0, len(data))
            #     msg[name] = sub if sub else data.hex()

        elif wire == 5:  # fixed32
            (ival, fval), pos = read_fixed32(buf, pos)
            if name in ("lat", "lon"):
                msg[name] = fval
            else:
                msg[name] = ival

        else:
            # 遇到未知 wire type，直接返回（说明这个message到此为止）
            return msg, pos

    return msg, pos


# -------------------------- history 解码与重建 --------------------------

def read_signed_varint_guess(buf, pos):
    """
    先按无符号读，再尝试 two's complement（优先），失败再 zigzag。
    返回 (int值, 新pos)
    """
    u, pos2 = read_varint(buf, pos)
    if u is None:
        return None, pos2
    # two's complement（更符合你样例里的巨数）
    s_tc = to_signed_from_twos_complement(u, bits=64)
    # 若 s_tc 非常巨大（绝不合理），再试 zigzag
    if abs(s_tc) > 10**12:
        s_zig = zigzag_decode(u)
        return s_zig, pos2
    return s_tc, pos2

def parse_history_point(data):
    """
    单个历史点子消息：期望 3 个 varint（dlat, dlon, dt）
    """
    pos = 0
    end = len(data)
    dlat = dlon = dt = None
    while pos < end:
        tag, pos2 = read_varint(data, pos)
        if tag is None:
            break
        field_no = tag >> 3
        wire = tag & 0x7
        if wire != 0:
            # 历史点内部通常全是 varint，遇到异常直接跳过
            data_piece, pos = read_length_delimited(data, pos2) if wire == 2 else (None, pos2 + 1)
            continue
        if field_no == 1:
            dlat, pos = read_signed_varint_guess(data, pos2)
        elif field_no == 2:
            dlon, pos = read_signed_varint_guess(data, pos2)
        elif field_no == 3:
            dt_u, pos = read_varint(data, pos2)
            dt = dt_u if dt_u is not None else None
        else:
            # 其他字段忽略
            val, pos = read_varint(data, pos2)
    return {"dlat": dlat, "dlon": dlon, "dt": dt}

def parse_history_block(data):
    """
    history 外层消息：重复的 field=1 子消息，每个子消息是一个点。
    返回 {"raw": [points...]}，后续再做重建。
    """
    pos = 0
    end = len(data)
    pts = []
    while pos < end:
        tag, pos2 = read_varint(data, pos)
        if tag is None:
            break
        field_no = tag >> 3
        wire = tag & 0x7
        if field_no == 1 and wire == 2:
            sub, pos = read_length_delimited(data, pos2)
            if sub is None:
                break
            pt = parse_history_point(sub)
            if pt["dlat"] is not None and pt["dlon"] is not None:
                pts.append(pt)
        else:
            # 跳过未知
            if wire == 2:
                _, pos = read_length_delimited(data, pos2)
            elif wire == 0:
                _, pos = read_varint(data, pos2)
            elif wire == 5:
                pos = pos2 + 4
            elif wire == 1:
                pos = pos2 + 8
            else:
                pos = pos2 + 1
    return {"raw": pts}

def reconstruct_history(flight):
    """
    把 flight["history"]["raw"] 重建成绝对经纬度和时间估计。
    经验尺度：
      - 经纬度单位：1e-4 度
      - 时间单位：0.1 秒
    """
    hist = flight.get("history")
    if not isinstance(hist, dict) or "raw" not in hist:
        return

    base_lat = flight.get("lat")
    base_lon = flight.get("lon")
    if base_lat is None or base_lon is None:
        return

    # 时间基准（优先毫秒）
    t_base = None
    if isinstance(flight.get("timestamp_ms"), str):
        # 已转 ISO，保留偏移为秒时只做字符串；我们在输出中保留 offset 估计
        pass
    # 如果能拿到秒 Epoch（尚未统一成 ISO 的），可在这里补做绝对时间推算

    SCALE_DEG = 1e-4
    DT_SCALE_SEC = 0.1  # 经验：1140 ≈ 114s

    pts_abs = []
    # 注意：这些历史点一般是**更早**的点，方向可能是从“远到近”或反之，需根据实际观测决定；
    # 这里默认：dt 为“回溯偏移”，越大越早。
    for pt in hist["raw"]:
        dlat = pt["dlat"]
        dlon = pt["dlon"]
        dt   = pt["dt"]
        if dlat is None or dlon is None:
            continue
        lat = base_lat + dlat * SCALE_DEG
        lon = base_lon + dlon * SCALE_DEG
        rec = {
            "lat": lat,
            "lon": lon,
            "t_offset_raw": dt,
            "t_offset_s_guess": (dt * DT_SCALE_SEC) if isinstance(dt, int) else None,
        }
        pts_abs.append(rec)

    # 写回
    flight["history_points"] = pts_abs

# ===== 扫描整个文件，提取多个 message =====

def is_valid_flight(obj):
    """
    判断是否是一个真正的航班对象（tuple: (dict, int)）
    """
    if not isinstance(obj, tuple):
        return False
    if len(obj) != 2:
        return False
    flight, tag = obj
    if not isinstance(flight, dict):
        return False
    if not isinstance(tag, int):
        return False

    # 必须有经纬度
    if "lat" not in flight or "lon" not in flight:
        return False
    lat, lon = flight["lat"], flight["lon"]

    # 经纬度必须合理
    if not isinstance(lat, float) or not isinstance(lon, float):
        return False
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return False

    # fr24_id 必须是字符串
    if not isinstance(flight.get("fr24_id"), str):
        return False

    return True



def decode_livefeed(data_or_path):
    if isinstance(data_or_path, (str, bytes)):
        if isinstance(data_or_path, str):
            with open(data_or_path, "rb") as f:
                data = f.read()
        else:
            data = data_or_path
    else:
        raise TypeError("decode_livefeed requires str path or bytes")

    pos = 0
    messages = []
    while pos < len(data):
        try:
            msg, new_pos = parse_message(data, pos, len(data))
            if msg:
                messages.append(msg)
                pos = new_pos
            else:
                pos += 1
        except Exception:
            pos += 1

    if not messages or len(messages) < 2:
        print("⚠️ 未找到航班数据")
        return []

    if isinstance(messages, list):
        for msg in messages:
            if isinstance(msg, dict) and "fr24_id" in msg:
                candidate = msg["fr24_id"]
                if isinstance(candidate, list) and len(candidate) > 10:
                    flights_raw = candidate
                    break  # 找到就不再继续

    # 只保留真正的航班 tuple
    flights = [f for f in flights_raw if is_valid_flight(f)]

    # 展开 tuple，取 dict 部分作为最终航班对象
    flights = [f[0] for f in flights]

    for f in flights:
        reconstruct_history(f)

    print(f"==== 共解码出 {len(flights)} 架飞机 ====")
    # for i, f in enumerate(flights[:5], 1):
    #     print(f"\n--- 航班 {i} ---")
    #     print(json.dumps({
    #         "fr24_id": f.get("fr24_id"),
    #         "callsign": f.get("callsign"),
    #         "lat": f.get("lat"),
    #         "lon": f.get("lon"),
    #         "alt": f.get("alt"),
    #         "gspeed": f.get("gspeed"),
    #         "timestamp": f.get("timestamp"),
    #         "history_points": f.get("history_points", [])[:3],
    #     }, ensure_ascii=False, indent=2))

    return flights


if __name__ == "__main__":
    BIN_FILE = "livefeed_dump\livefeed_20250814_121330.bin"
    flights = decode_livefeed(BIN_FILE)
