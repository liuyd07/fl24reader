import asyncio
import os
import json
import time
import struct
import sys
from datetime import datetime, timedelta, timezone
from playwright.async_api import async_playwright
from decode_playback import export_flights_to_json, decode_livefeed

# --- 目录设置 ---

# 统一使用 Playback 目录
SAVE_DIR = "playback_dump"
JSON_DIR = "playback_json"
LOG_DIR = "logs"

os.makedirs(SAVE_DIR, exist_ok=True)
os.makedirs(JSON_DIR, exist_ok=True)
os.makedirs(LOG_DIR, exist_ok=True)

# ===================================================================
# Protobuf 解码辅助函数
# ⚠️ 注意：所有函数都已内置，不再需要 from decode_playback import *
# ===================================================================

# ===== 基础工具 =====

def read_varint(buf, pos):
    """解码 protobuf varint"""
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            return None, pos
        b = buf[pos]
        pos += 1
        result |= ((b & 0x7F) << shift)
        if not (b & 0x80):
            break
        shift += 7
    return result, pos

def read_fixed32(buf, pos):
    """解码 protobuf fixed32"""
    if pos + 4 > len(buf):
        raise IndexError("fixed32 超出范围")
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
    if length is None or pos + length > len(buf):
        return None, pos # 长度越界或无法读取
    data = buf[pos:pos + length]
    pos += length
    return data, pos

def build_playback_url(dt_utc, lat=35.21, lon=105.85, zoom=6, speed="2x"):
    """
    构造 FlightRadar24 Playback URL
    dt_utc: datetime (UTC)
    """
    date_str = dt_utc.strftime("%Y-%m-%d")
    time_str = dt_utc.strftime("%H:%M")
    return (
        f"https://www.flightradar24.com/"
        f"{date_str}/{time_str}/{speed}/{lat},{lon}/{zoom}"
    )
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
    14: ("history",      "history"),        # 特殊解码
    15: ("timestamp_ms", "varint_ts"),
}


def ts_to_str(ts):
    """秒/毫秒转UTC时间"""
    if ts is None:
        return None
    try:
        if ts > 1e12:  # 毫秒
            return datetime.utcfromtimestamp(ts / 1000).isoformat() + "Z"
        elif ts > 1e9:  # 秒
            return datetime.utcfromtimestamp(ts).isoformat() + "Z"
    except Exception:
        pass
    return None

def ms_to_str(ms):
    try:
        sec = ms / 1000.0
        # 使用 timezone.utc 确保正确处理毫秒时间戳
        return datetime.fromtimestamp(sec, tz=timezone.utc).isoformat().replace("+00:00", "Z")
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
            key, pos_next = read_varint(buf, pos)
            if key is None: # 无法读取 key
                break
        except (IndexError, ValueError):
            break

        field = key >> 3
        wire = key & 0x07
        
        # 语义字段名
        name, kind = FIELD_MAP.get(field, (f"field_{field}", "unknown"))

        try:
            if wire == 0:  # varint
                val, pos = read_varint(buf, pos_next)
                if val is None:
                    break
                
                if kind == "varint_or_hex":
                    msg[name] = f"{val:x}"
                elif kind == "varint_ts":
                    msg[name] = ts_to_str(val) or val
                elif kind == "varint_ms":
                    msg[name] = ms_to_str(val) or val
                elif kind == "varint_str":
                    msg[name] = str(val)
                else:
                    # 处理 repeated 字段
                    if name in msg:
                        if isinstance(msg[name], list):
                            msg[name].append(val)
                        else:
                            msg[name] = [msg[name], val]
                    else:
                        msg[name] = val

            elif wire == 1:  # fixed64
                if pos_next + 8 > end: break
                val = struct.unpack_from("<Q", buf, pos_next)[0]
                pos = pos_next + 8
                msg[name] = val

            elif wire == 2: # length-delimited
                data, pos = read_length_delimited(buf, pos_next)
                if data is None:
                    break
                
                if kind == "history":
                    msg[name] = parse_history_block(data)
                elif kind == "string" or name == "callsign":
                    try:
                        text = data.decode("utf-8").strip('\x00') # 移除可能的空字节
                        msg[name] = text
                    except UnicodeDecodeError:
                        msg[name] = data.hex() # 无法解码则保存 hex
                else:
                    # 尝试解析为子消息
                    submsg, _ = parse_message(data, 0, len(data))
                    
                    # 为了兼容 Playback 的 (dict, int) 元组结构
                    # Playback 中 submsg 经常是航班数据 dict，且它后面有一个 varint 字段（tag）
                    # 我们需要将 submsg 和 tag 组合成一个元组，这样 is_valid_flight 才能识别
                    if submsg and 'fr24_id' in submsg:
                         # 尝试读取紧随子消息后的 varint 标签（FlightRadar24 的特殊封装）
                        tag_val, _ = read_varint(buf, pos_next)
                        if tag_val is not None:
                            submsg_tuple = (submsg, tag_val)
                        else:
                            submsg_tuple = (submsg, 0)

                        if name in msg:
                            if isinstance(msg[name], list):
                                msg[name].append(submsg_tuple)
                            else:
                                msg[name] = [msg[name], submsg_tuple]
                        else:
                            msg[name] = [submsg_tuple] # 首次出现，也用列表封装
                            
                    elif submsg:
                        # 普通的子消息，不包含 fr24_id
                        if name in msg:
                            if isinstance(msg[name], list):
                                msg[name].append(submsg)
                            else:
                                msg[name] = [msg[name], submsg]
                        else:
                            msg[name] = submsg
                    else:
                        msg[name] = data.hex() # 无法解析子消息，保存 hex
                
            elif wire == 5:  # fixed32
                if pos_next + 4 > end: break
                (ival, fval), pos = read_fixed32(buf, pos_next)
                if name in ("lat", "lon") and kind == "fixed32float":
                    msg[name] = fval
                else:
                    msg[name] = ival

            else:
                # 遇到未知 wire type，跳过以继续
                pos = pos_next + 1
                # print(f"[-] Unknown wire type {wire} for field {field} at pos {pos_next-1}")
                continue
        except Exception as e:
            # print(f"[-] Parsing error at pos {pos}: {e}")
            pos = pos_next + 1 # 尝试跳过当前字节继续
            continue

    return msg, pos


# -------------------------- history 解码与重建 --------------------------

def read_signed_varint_guess(buf, pos):
    """
    先按无符号读，再尝试 two's complement（优先），失败再 zigzag。
    """
    u, pos2 = read_varint(buf, pos)
    if u is None:
        return None, pos2
    
    s_tc = to_signed_from_twos_complement(u, bits=64)
    if abs(s_tc) < 10**8: 
        return s_tc, pos2
        
    s_zig = zigzag_decode(u)
    return s_zig, pos2

def parse_history_point(data):
    """单个历史点子消息：期望 3 个 varint（dlat, dlon, dt）"""
    pos = 0
    end = len(data)
    dlat = dlon = dt = None
    while pos < end:
        tag, pos2 = read_varint(data, pos)
        if tag is None: break
        field_no = tag >> 3
        wire = tag & 0x7
        
        if wire != 0:
            if wire == 2: _, pos = read_length_delimited(data, pos2)
            elif wire in (1, 5): pos = pos2 + (8 if wire == 1 else 4)
            else: pos = pos2 + 1
            continue
            
        if field_no == 1:
            dlat, pos = read_signed_varint_guess(data, pos2)
        elif field_no == 2:
            dlon, pos = read_signed_varint_guess(data, pos2)
        elif field_no == 3:
            dt_u, pos = read_varint(data, pos2)
            dt = dt_u if dt_u is not None else None
        else:
            _, pos = read_varint(data, pos2) # 跳过其他字段
    return {"dlat": dlat, "dlon": dlon, "dt": dt}

def parse_history_block(data):
    """history 外层消息：重复的 field=1 子消息，每个子消息是一个点。"""
    pos = 0
    end = len(data)
    pts = []
    while pos < end:
        tag, pos2 = read_varint(data, pos)
        if tag is None: break
        field_no = tag >> 3
        wire = tag & 0x7
        
        if field_no == 1 and wire == 2:
            sub, pos = read_length_delimited(data, pos2)
            if sub is None: break
            pt = parse_history_point(sub)
            if pt["dlat"] is not None and pt["dlon"] is not None:
                pts.append(pt)
        else:
            if wire == 2: _, pos = read_length_delimited(data, pos2)
            elif wire == 0: _, pos = read_varint(data, pos2)
            elif wire == 5: pos = pos2 + 4
            elif wire == 1: pos = pos2 + 8
            else: pos = pos2 + 1
    return {"raw": pts}

def reconstruct_history(flight):
    """把 flight["history"]["raw"] 重建成绝对经纬度和时间估计。"""
    hist = flight.get("history")
    if not isinstance(hist, dict) or "raw" not in hist: return

    base_lat = flight.get("lat")
    base_lon = flight.get("lon")
    if base_lat is None or base_lon is None: return

    SCALE_DEG = 1e-4
    DT_SCALE_SEC = 0.1  # 经验：历史时间差值单位为 0.1 秒

    pts_abs = []
    for pt in hist["raw"]:
        dlat = pt["dlat"]; dlon = pt["dlon"]; dt = pt["dt"]
        if dlat is None or dlon is None: continue
        lat = base_lat + dlat * SCALE_DEG
        lon = base_lon + dlon * SCALE_DEG
        rec = {
            "lat": lat, "lon": lon, "t_offset_raw": dt, 
            "t_offset_s_guess": (dt * DT_SCALE_SEC) if isinstance(dt, int) else None,
        }
        pts_abs.append(rec)

    flight["history_points"] = pts_abs

def is_valid_flight(obj):
    """判断是否是一个真正的航班对象 (tuple: (dict, int))"""
    if not isinstance(obj, tuple) or len(obj) != 2: return False
    flight, tag = obj
    if not isinstance(flight, dict): return False
    lat = flight.get("lat"); lon = flight.get("lon")
    if not isinstance(lat, float) or not isinstance(lon, float): return False
    if not (-90 <= lat <= 90 and -180 <= lon <= 180): return False
    if not isinstance(flight.get("fr24_id"), str): return False
    return True

# ----------------------------------------------------
# D. Playback 解码函数 (基于成功的 decode_livefeed 逻辑)
# ----------------------------------------------------

def decode_playback(data_or_path):
    """
    解码 LiveFeed/Playback 响应体的 Protobuf 数据。
    使用 Playback 成功的查找逻辑。
    """
    if isinstance(data_or_path, str):
        with open(data_or_path, "rb") as f:
            data = f.read()
    elif isinstance(data_or_path, bytes):
        data = data_or_path
    else:
        raise TypeError("decode_playback requires str path or bytes")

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

    if not messages:
        return []

    # ----------------------------------------------------
    # 核心查找逻辑：寻找包含大量航班元组 (dict, int) 的列表
    # ----------------------------------------------------
    flights_raw = []
    MIN_FLIGHTS = 100 # 设定高阈值，排除地图元数据干扰

    # Playback/LiveFeed 的航班列表通常在 field_1, fr24_id, 或 field_11
    CANDIDATE_KEYS = ["field_1", "fr24_id", "field_11"] 
    
    for msg in messages:
        for key in CANDIDATE_KEYS:
            candidate = msg.get(key)
            
            if (isinstance(candidate, list) and 
                len(candidate) >= MIN_FLIGHTS and 
                isinstance(candidate[0], tuple) and 
                len(candidate[0]) == 2):
                
                flights_raw = candidate
                # print(f"DEBUG: Found {len(flights_raw)} flights via key '{key}'.")
                break
        
        if flights_raw:
            break

    if not flights_raw:
        # print("DEBUG: Could not find flight list.")
        return []

    flights = [f for f in flights_raw if is_valid_flight(f)]
    # 展开 tuple，取 dict 部分作为最终航班对象
    flights = [f[0] for f in flights]

    for f in flights:
        reconstruct_history(f)

    return flights

# ----------------------------------------------------
# F. Playwright 爬虫部分 (修改响应处理)
# ----------------------------------------------------
async def click_playback_start(page):
    """
    点击 FR24 Playback 的 ▶️ / ⏸ 按钮
    """
    try:
        # 等待按钮出现（最长 20 秒，Playback UI 初始化较慢）
        btn = await page.wait_for_selector(
            'button[data-testid="playback__start-stop-btn"]',
            timeout=20_000
        )

        # 确保按钮可见、可点
        await btn.scroll_into_view_if_needed()
        await asyncio.sleep(0.5)

        await btn.click()
        print("▶️ Playback start button clicked")

    except Exception as e:
        print("❌ Failed to click playback start button:", e)
        
async def start_playback_with_retry(page, max_wait=30):
    """
    等待并点击 Playback ▶️（慢加载 / React 兜底版）
    """
    print("⏳ Waiting for Playback controls...")
    deadline = time.time() + max_wait

    while time.time() < deadline:
        try:
            btn = await page.query_selector(
                'button[data-testid="playback__start-stop-btn"]'
            )
            if btn:
                await btn.scroll_into_view_if_needed()
                await asyncio.sleep(0.3)
                await btn.click(force=True)
                print("▶️ Playback started")
                return True
        except:
            pass

        await asyncio.sleep(1)

    print("❌ Playback start button not found")
    return False

async def accept_gdpr_if_present(page):
    """
    点击 FR24 / Didomi GDPR 同意按钮（若存在）
    """
    try:
        btn = await page.wait_for_selector(
            '#didomi-notice-agree-button',
            timeout=5_000
        )
        await btn.scroll_into_view_if_needed()
        await asyncio.sleep(0.3)
        await btn.click()
        print("✅ GDPR consent accepted")
        await asyncio.sleep(1)  # 等遮罩层完全消失
    except:
        # 没出现说明已经同意过，直接忽略
        pass

async def accept_gdpr_with_retry(page, max_wait=25):
    """
    等待并点击 Didomi GDPR 同意按钮（慢加载兜底版）
    """
    print("⏳ Waiting for GDPR consent dialog...")
    deadline = time.time() + max_wait

    while time.time() < deadline:
        try:
            btn = await page.query_selector('#didomi-notice-agree-button')
            if btn:
                await btn.scroll_into_view_if_needed()
                await asyncio.sleep(0.3)
                await btn.click(force=True)
                print("✅ GDPR consent clicked")
                # 等遮罩彻底消失
                await page.wait_for_selector(
                    '#didomi-notice-agree-button',
                    state='detached',
                    timeout=10_000
                )
                return True
        except:
            pass

        await asyncio.sleep(1)

    print("ℹ️ GDPR dialog not found (maybe already accepted)")
    return False

async def run_capture(duration=5* 24 * 3600, 
                      context_lifetime=1800,
                      playback_start_utc=datetime(2025, 12, 18, 12, 0, tzinfo=timezone.utc)):
    """
    运行 Playwright 浏览器并捕获 LiveFeed 和 Playback 数据。
    """
    print("🚀 Starting Flightradar24 Capture...")
    
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=50) 
        current_playback_time = playback_start_utc
        last_restart_time = time.time()
        start_time = time.time()

        async def new_context():
            """新建 context + page 并绑定响应处理"""
            # ... (context 设置保持不变) ...
            context = await browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
                locale="zh-CN",
                viewport={"width": 1400, "height": 900}
            )
            page = await context.new_page()

            async def handle_response(response):
                """处理 LiveFeed 或 Playback 的响应"""
                url = response.url
                
                # 修改：同时匹配 LiveFeed 和 Playback URL
                if "LiveFeed" in url or "Playback" in url:
                    try:
                        body = await response.body()
                        # 使用当前时间作为 bin 文件名时间戳 (北京时间/东八区)
                        ts_str_now = (datetime.utcnow() + timedelta(hours=8)).strftime("%Y%m%d_%H%M%S")
                        
                        feed_type = "playback" if "Playback" in url else "livefeed"
                        filename = os.path.join(SAVE_DIR, f"{feed_type}_{ts_str_now}.bin") 
                        
                        # 保存 bin 文件
                        with open(filename, "wb") as f:
                            f.write(body)
                        print(f"[{'💿' if feed_type == 'playback' else '+'}] Saved {feed_type.capitalize()} response: {filename} ({len(body)} bytes)")

                        # 解码并导出
                        try:
                            # 统一使用 decode_playback 函数（它已整合了 LiveFeed/Playback 查找逻辑）
                            # flights = decode_livefeed(body) 
                            if True:
                                # !!! 调用新的导出函数，它会处理 JSON 文件命名 !!!
                                export_flights_to_json(filename, JSON_DIR)
                            else:
                                print(f"[-] Decode success, but 0 flights found for {feed_type}.")
                                
                        except Exception as e:
                            print(f"[-] Error in decode_{feed_type}:", e)
                            log_file = os.path.join(LOG_DIR, f"decode_error_{ts_str_now}.log")
                            with open(log_file, "a", encoding="utf-8") as f:
                                f.write(f"Decode error for {feed_type} file {filename}: {e}\n")

                    except Exception as e:
                        print(f"[-] Error handling {feed_type.capitalize()} response:", e)

            # 绑定响应处理函数
            page.on("response", handle_response)
            return context, page

        # ... (Context 循环和页面导航保持不变) ...
        context, page = await new_context()
        context_start = time.time()
        
        playback_url = build_playback_url(current_playback_time)
        print(f"▶️ Loading Playback: {playback_url}")

        await page.goto(
            playback_url,
            wait_until="domcontentloaded",
            timeout=0
        )
        
        # 等 + 点 GDPR（最长 25s）
        await accept_gdpr_with_retry(page)

        # 等 + 点 Playback ▶️（最长 30s）
        await start_playback_with_retry(page)
                
#        await page.goto(
#            "https://www.flightradar24.com/35.21,113.85/6",
#            wait_until="domcontentloaded",
#            timeout=0
#        )
        print("--- 🌍 地图已加载。请在打开的浏览器窗口中**手动切换到 Playback 模式**并选择时间。 ---")
        print("--- ⏳ 脚本将保持监听状态，捕获所有 Playback 和 LiveFeed 响应。 ---")

        while time.time() - start_time < duration:
            try:
                now = time.time()

                # ===== 每 30 分钟：Playback 时间 +1h，并重启 context =====
                if now - last_restart_time >= context_lifetime:
                    last_restart_time = now
                    current_playback_time += timedelta(hours=1)

                    print(
                        f"🔁 Restart context | "
                        f"Playback -> {current_playback_time.isoformat()}"
                    )

                    try:
                        await context.close()
                    except:
                        pass

                    context, page = await new_context()
                    context_start = time.time()

                    playback_url = build_playback_url(current_playback_time)
                    print(f"▶️ Reload Playback: {playback_url}")

                    await page.goto(
                        playback_url,
                        wait_until="domcontentloaded",
                        timeout=0
                    )
                    
                    # 等 + 点 GDPR（最长 25s）
                    await accept_gdpr_with_retry(page)

                    # 等 + 点 Playback ▶️（最长 30s）
                    await start_playback_with_retry(page)

                await asyncio.sleep(5)

            except Exception as e:
                ts_str_now = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
                log_file = os.path.join(LOG_DIR, f"error_{ts_str_now}.log")
                with open(log_file, "w", encoding="utf-8") as f:
                    f.write(str(e))
                    f.write("\n" + "*"*20 + "\n")
                    f.write(f"Current page URL: {page.url if page else 'N/A'}\n")
                    f.write(f"Stack Trace:\n{sys.exc_info()[2]}\n")

                print(f"[-] FATAL Exception occurred, written to {log_file}: {e}")

                try: await context.close()
                except: pass
                
                context, page = await new_context()
                context_start = time.time()
                await asyncio.sleep(5)

        await browser.close()
        print("✅ Capture finished.")


# ----------------------------------------------------
# G. 主入口
# ----------------------------------------------------

if __name__ == "__main__":
    # 运行 5 天，每 2 小时重启 context
    asyncio.run(run_capture(duration=5 * 24 * 3600, 
                            context_lifetime=1800,
                            playback_start_utc=datetime(2026, 2, 3, 2, 0, tzinfo=timezone.utc)))
    