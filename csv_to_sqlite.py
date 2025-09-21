import sqlite3
import csv
import glob
import os
from tqdm import tqdm  # pip install tqdm

def infer_type(values):
    """根据样本值推断 SQLite 字段类型"""
    for v in values:
        if v == "" or v is None:
            continue
        try:
            int(v)
            continue
        except ValueError:
            try:
                float(v)
                return "REAL"  # 有小数 → REAL
            except ValueError:
                return "TEXT"
    return "INTEGER"  # 全是整数

def csvs_to_sqlite(folder, db_file, table_name="flights", sample_rows=100, batch_size=10000):
    conn = sqlite3.connect(db_file)
    cursor = conn.cursor()

    csv_files = glob.glob(os.path.join(folder, "flights_*.csv"))
    print(f"找到 {len(csv_files)} 个 CSV 文件")

    insert_sql = None
    headers = None

    for idx, csv_file in enumerate(csv_files, 1):
        print(f"[{idx}/{len(csv_files)}] 导入 {csv_file} ...")

        # 先统计总行数，用于进度条
        with open(csv_file, "r", encoding="utf-8") as f:
            total_rows = sum(1 for _ in f) - 1  # 减去表头

        with open(csv_file, "r", encoding="utf-8") as f:
            reader = csv.reader(f)
            file_headers = next(reader)

            if headers is None:
                headers = file_headers

                # 采样前 sample_rows 行，推断字段类型
                samples = [[] for _ in headers]
                for i, row in enumerate(reader):
                    for j, v in enumerate(row):
                        samples[j].append(v)
                    if i + 1 >= sample_rows:
                        break

                col_types = [infer_type(vals) for vals in samples]
                columns = [f'"{h}" {t}' for h, t in zip(headers, col_types)]
                create_sql = f'CREATE TABLE IF NOT EXISTS "{table_name}" ({", ".join(columns)})'
                cursor.execute(create_sql)

                placeholders = ", ".join(["?"] * len(headers))
                headers_sql = ", ".join([f'"{h}"' for h in headers])
                insert_sql = f'INSERT INTO "{table_name}" ({headers_sql}) VALUES ({placeholders})'

                # 重置 reader 游标，重新读取文件（因为前面采样过了）
                f.seek(0)
                reader = csv.reader(f)
                next(reader)  # 跳过表头

            elif file_headers != headers:
                raise ValueError(f"文件 {csv_file} 的字段名不一致，无法合并！")

            # 用 tqdm 显示行导入进度
            batch = []
            for row in tqdm(reader, total=total_rows, desc=f"导入 {os.path.basename(csv_file)}"):
                batch.append(row)
                if len(batch) >= batch_size:
                    cursor.executemany(insert_sql, batch)
                    conn.commit()
                    batch = []
            if batch:
                cursor.executemany(insert_sql, batch)
                conn.commit()

    # ✅ 导入完成后压缩数据库
    print("正在压缩数据库 (VACUUM)...")
    cursor.execute("VACUUM")
    conn.commit()
    conn.close()

    print(f"✅ 已完成导入 {len(csv_files)} 个 CSV 到 {db_file} 的表 {table_name}")
    print(f"📦 数据库已压缩完成")


if __name__ == "__main__":
    folder = "."                # 当前文件夹
    db_file = "flights.db"      # 目标数据库
    csvs_to_sqlite(folder, db_file)
