import requests
import time
import os
import pandas as pd

# -----------------------------
# Overpass API
# -----------------------------
OVERPASS_URL = "https://overpass-api.de/api/interpreter"

# -----------------------------
# 输出路径
# -----------------------------
OUT_DIR = "wind_province_csv"
MERGED_FILE = "wind_china_all.csv"
MERGED_UNIQUE_FILE = "wind_china_unique.csv"

os.makedirs(OUT_DIR, exist_ok=True)

# -----------------------------
# 中国省级行政区 ISO3166-2
# -----------------------------
PROVINCE_ISO = {
    "北京市": "CN-BJ",
    "天津市": "CN-TJ",
    "河北省": "CN-HE",
    "山西省": "CN-SX",
    "内蒙古自治区": "CN-NM",
    "辽宁省": "CN-LN",
    "吉林省": "CN-JL",
    "黑龙江省": "CN-HL",
    "上海市": "CN-SH",
    "江苏省": "CN-JS",
    "浙江省": "CN-ZJ",
    "安徽省": "CN-AH",
    "福建省": "CN-FJ",
    "江西省": "CN-JX",
    "山东省": "CN-SD",
    "河南省": "CN-HA",
    "湖北省": "CN-HB",
    "湖南省": "CN-HN",
    "广东省": "CN-GD",
    "广西壮族自治区": "CN-GX",
    "海南省": "CN-HI",
    "重庆市": "CN-CQ",
    "四川省": "CN-SC",
    "贵州省": "CN-GZ",
    "云南省": "CN-YN",
    "西藏自治区": "CN-XZ",
    "陕西省": "CN-SN",
    "甘肃省": "CN-GS",
    "青海省": "CN-QH",
    "宁夏回族自治区": "CN-NX",
    "新疆维吾尔自治区": "CN-XJ",
}

PROVINCE_ISO = {
}


# -----------------------------
# Overpass 查询模板（稳定版）
# -----------------------------
QUERY_TEMPLATE = """
[out:csv(::id,::type,::timestamp,::lat,::lon;"|")][timeout:300];
area["ISO3166-2"="{iso}"]->.a;
(
  node["man_made"="wind_turbine"](area.a);
  node["power"="generator"]["generator:source"="wind"](area.a);
);
out meta;
"""

# -----------------------------
# 主流程
# -----------------------------
all_rows = []
header = None

for province, iso in PROVINCE_ISO.items():
    print(f"▶ 正在抓取：{province} ({iso})")

    query = QUERY_TEMPLATE.format(iso=iso)

    try:
        r = requests.post(
            OVERPASS_URL,
            data=query.encode("utf-8"),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=600
        )
    except Exception as e:
        print(f"❌ {province} 请求异常：{e}")
        continue

    if r.status_code != 200:
        print(f"❌ {province} HTTP {r.status_code}")
        continue

    text = r.text.strip()
    if not text:
        print(f"⚠ {province} 无数据")
        continue

    lines = text.splitlines()
    if len(lines) <= 1:
        print(f"⚠ {province} 返回为空表")
        continue

    # 保存单省 CSV（便于排查）
    province_file = os.path.join(OUT_DIR, f"wind_{province}.csv")
    with open(province_file, "w", encoding="utf-8") as f:
        f.write(text)

    # 处理拼接
    if header is None:
        header = lines[0]
    rows = lines[1:]

    for row in rows:
        if row.strip():
            all_rows.append(row)

    print(f"  ✔ {province} 风机数：{len(rows)}")

    time.sleep(10)  # ★ 必须限速，防止封 IP

# -----------------------------
# 写全国合并文件
# -----------------------------
csv_files = sorted(
    f for f in os.listdir(OUT_DIR)
    if f.lower().endswith(".csv")
)

if not csv_files:
    print("❌ 目录中没有 CSV 文件")
else:
    header = None
    merged_rows = []

    for fname in csv_files:
        path = os.path.join(OUT_DIR, fname)
        print(f"▶ 读取 {fname}")

        try:
            with open(path, "r", encoding="utf-8") as f:
                lines = [line.rstrip("\n") for line in f if line.strip()]
        except Exception as e:
            print(f"  ❌ 读取失败：{e}")
            continue

        if len(lines) <= 1:
            print("  ⚠ 文件为空或仅表头，跳过")
            continue

        if header is None:
            header = lines[0]
        elif lines[0] != header:
            print("  ⚠ 表头不一致，仍继续拼接")

        merged_rows.extend(lines[1:])
        print(f"  ✔ 行数：{len(lines) - 1}")

    if header and merged_rows:
        with open(MERGED_FILE, "w", encoding="utf-8") as f:
            f.write(header + "\n")
            f.write("\n".join(merged_rows))

        print(f"\n✅ 全国风机 CSV 已生成：{MERGED_FILE}")
        print(f"   总行数：{len(merged_rows)}")
    else:
        print("❌ 未生成全国数据")

# -----------------------------
# 去重（lat/lon）
# -----------------------------
print("▶ 开始去重 …")

df = pd.read_csv(MERGED_FILE, sep="\t")

print("实际列名：", df.columns.tolist())

# ---------- 统一 lat / lon ----------
lat_candidates = ["lat", "@lat", "::lat"]
lon_candidates = ["lon", "@lon", "::lon"]

for c in lat_candidates:
    if c in df.columns:
        df = df.rename(columns={c: "lat"})
        break

for c in lon_candidates:
    if c in df.columns:
        df = df.rename(columns={c: "lon"})
        break

# ---------- 查找 timestamp ----------
timestamp_col = None
for c in df.columns:
    if "timestamp" in c.lower():
        timestamp_col = c
        break

if timestamp_col:
    df = df.rename(columns={timestamp_col: "timestamp"})
    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
    print("✔ 使用时间列：", timestamp_col)
else:
    df["timestamp"] = pd.NaT
    print("⚠ CSV 中不存在 timestamp，已填充为 NaT")

# ---------- 去重 ----------
df_unique = df.drop_duplicates(subset=["lat", "lon"])
df_unique.to_csv(MERGED_UNIQUE_FILE, index=False)

print(f"✅ 去重完成：{MERGED_UNIQUE_FILE}")
print(f"   原始数量：{len(df)}")
print(f"   去重后：{len(df_unique)}")

if df_unique["timestamp"].notna().any():
    print(f"   最新编辑时间：{df_unique['timestamp'].max()}")
else:
    print("   ⚠ 无可用 timestamp（本次 Overpass 未返回 meta）")
