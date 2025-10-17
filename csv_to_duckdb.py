import duckdb
import pandas as pd
import glob
import os
from tqdm import tqdm

def infer_duckdb_type(series: pd.Series):
    """根据 pandas Series 推断 DuckDB 字段类型"""
    # 全是空值 → VARCHAR
    if series.dropna().empty:
        return "VARCHAR"

    try:
        # 尝试转成整数
        vals = pd.to_numeric(series.dropna(), errors="raise")
        if (vals % 1 == 0).all():  # 全是整数
            vmin, vmax = vals.min(), vals.max()
            if -128 <= vmin and vmax <= 127:
                return "TINYINT"
            elif -32768 <= vmin and vmax <= 32767:
                return "SMALLINT"
            elif -2147483648 <= vmin and vmax <= 2147483647:
                return "INT"
            else:
                return "BIGINT"
        else:
            return "REAL"  # 有小数，选 REAL（4字节）
    except Exception:
        return "VARCHAR"  # 有非数字

def build_duckdb_schema(csv_file, sample_rows=10000):
    """扫描 CSV 文件前 sample_rows 行，推断 schema"""
    df = pd.read_csv(csv_file, nrows=sample_rows)
    schema = {}
    for col in df.columns:
        schema[col] = infer_duckdb_type(df[col])
    return schema

def csvs_to_duckdb(folder, db_file, table_name="flights", sample_rows=10000):
    con = duckdb.connect(db_file)
    csv_files = glob.glob(os.path.join(folder, "flights_*.csv"))
    print(f"找到 {len(csv_files)} 个 CSV 文件")

    if not csv_files:
        print("❌ 没有找到 CSV 文件")
        return

    # 先从第一份文件推断 schema
    schema = build_duckdb_schema(csv_files[0], sample_rows=sample_rows)
    print("推断的字段类型：")
    for k, v in schema.items():
        print(f"  {k}: {v}")

    # 转成 DuckDB 的 {col: type} 格式
    schema_str = ", ".join([f"'{k}': '{v}'" for k, v in schema.items()])
    schema_sql = "{" + schema_str + "}"

    # 建表（如果不存在）
    con.execute(f"""
        CREATE TABLE IF NOT EXISTS {table_name} AS
        SELECT * FROM read_csv('{csv_files[0]}', columns={schema_sql})
    """)

    # 逐个导入剩余 CSV
    for idx, csv_file in enumerate(csv_files[1:], 2):
        print(f"[{idx}/{len(csv_files)}] 导入 {csv_file} ...")
        con.execute(f"""
            INSERT INTO {table_name}
            SELECT * FROM read_csv('{csv_file}', columns={schema_sql})
        """)

    con.close()
    print(f"✅ 已完成导入 {len(csv_files)} 个 CSV 到 {db_file} 的表 {table_name}")


if __name__ == "__main__":
    folder = "."                # 当前文件夹
    db_file = "flights.duckdb"  # DuckDB 数据库文件
    csvs_to_duckdb(folder, db_file)
