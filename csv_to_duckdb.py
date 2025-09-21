import duckdb
import glob
import os
from tqdm import tqdm

def csvs_to_duckdb(folder, db_file, table_name="flights"):
    con = duckdb.connect(db_file)
    csv_files = glob.glob(os.path.join(folder, "flights_*.csv"))
    print(f"找到 {len(csv_files)} 个 CSV 文件")

    # 建表（自动推断字段类型）
    first_file = csv_files[0]
    print(f"创建表 {table_name}，采样 {os.path.basename(first_file)} 字段类型")
    con.execute(f"""
        CREATE TABLE IF NOT EXISTS {table_name} AS
        SELECT * FROM read_csv_auto('{first_file}')
    """)

    # 逐个导入 CSV
    for idx, csv_file in enumerate(csv_files, 1):
        print(f"[{idx}/{len(csv_files)}] 导入 {csv_file} ...")
        con.execute(f"""
            INSERT INTO {table_name}
            SELECT * FROM read_csv_auto('{csv_file}')
        """)

    con.close()
    print(f"✅ 已完成导入 {len(csv_files)} 个 CSV 到 {db_file} 的表 {table_name}")

if __name__ == "__main__":
    folder = "."                # 当前文件夹
    db_file = "flights.duckdb"  # DuckDB 数据库文件
    csvs_to_duckdb(folder, db_file)
