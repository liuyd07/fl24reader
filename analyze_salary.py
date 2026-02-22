import pdfplumber
import pandas as pd
import re
import os

# --- 配置区 ---
pdf_file = "salary.pdf"
output_excel = "十四所收入终极核对表.xlsx"
# 只要包含这些词，就标记为目标单位
target_orgs = ["究所", "财务有限公司", "财务公司"]
BONUS_THRESHOLD = 20000

def parse_salary_v5():
    all_records = []
    
    if not os.path.exists(pdf_file):
        print(f"错误：找不到文件 {pdf_file}")
        return

    # 正则：日期 + CNY + 交易金额 + 余额 (增加容错，有些行中间空格不固定)
    line_pattern = re.compile(r'(\d{4}-\d{2}-\d{2})\s+CNY\s+([\d,]+\.\d{2})')

    print("开始全量坐标扫描...")

    with pdfplumber.open(pdf_file) as pdf:
        for page in pdf.pages:
            words = page.extract_words(x_tolerance=3, y_tolerance=3)
            lines_dict = {}
            for w in words:
                y_pos = round(w['top'])
                found = False
                for k in lines_dict.keys():
                    if abs(y_pos - k) <= 4: # 适中的行间距容差
                        lines_dict[k].append(w)
                        found = True
                        break
                if not found: lines_dict[y_pos] = [w]

            sorted_y = sorted(lines_dict.keys())
            current_item = None

            for y in sorted_y:
                row_words = sorted(lines_dict[y], key=lambda x: x['x0'])
                row_text = " ".join([w['text'] for w in row_words])
                
                match = line_pattern.search(row_text)
                if match:
                    if current_item:
                        all_records.append(current_item)
                    current_item = {
                        'date': match.group(1),
                        'amount': float(match.group(2).replace(',', '')),
                        'text_accumulator': row_text
                    }
                else:
                    if current_item:
                        current_item['text_accumulator'] += " " + row_text

            if current_item:
                all_records.append(current_item)

    if not all_records:
        print("❌ 未抓取到任何交易行，请确认 PDF 是否为电子版。")
        return

    # --- 转换为 DataFrame ---
    df = pd.DataFrame(all_records)
    # 数据预处理
    df['日期'] = pd.to_datetime(df['date'])
    df['金额'] = df['amount']
    df['年份'] = df['日期'].dt.year
    df['月份'] = df['日期'].dt.month
    df['全文内容'] = df['text_accumulator'].str.replace(" ", "")

    # 分类函数：不删除行，只是打标签
    def classify_all(row):
        txt = row['全文内容']
        # 判定是否属于目标发放单位
        is_from_work = any(org in txt for org in target_orgs)
        
        if "代发奖金" in txt and is_from_work:
            if row['金额'] >= BONUS_THRESHOLD and row['月份'] in [1, 12]:
                return "年终奖"
            return "代发奖金"
        if "报销款" in txt and is_from_work:
            return "报销款"
        if "代发款项" in txt and is_from_work:
            return "代发款项"
        if "CRS存款" in txt:
            return "现金存入"
        if "结售汇" in txt or "刘佑达" in txt:
            return "个人/结汇(待剔除)"
        
        return "其他/待核对"

    df['分类'] = df.apply(classify_all, axis=1)

    # --- 统计过滤 ---
    # 只统计目标单位相关的和现金存入的，排除掉结售汇
    final_targets = ["年终奖", "代发奖金", "报销款", "代发款项", "现金存入"]
    summary_df = df[df['分类'].isin(final_targets)].copy()

    if summary_df.empty:
        print("⚠️ 警告：明细已抓取，但没有符合 '十四所/财务公司' 关键词的分类，请检查关键字。")
        # 即使分类为空，我们也导出明细表以便你核对
        df.to_excel(output_excel, index=False)
        return

    # 生成统计
    annual_pivot = summary_df.pivot_table(
        index='年份', 
        columns='分类', 
        values='金额', 
        aggfunc='sum', 
        fill_value=0, 
        margins=True, 
        margins_name='年度总计'
    )

    with pd.ExcelWriter(output_excel) as writer:
        df.sort_values('日期').to_excel(writer, sheet_name='全部交易明细', index=False)
        summary_df.sort_values('日期').to_excel(writer, sheet_name='目标收入核对', index=False)
        annual_pivot.to_excel(writer, sheet_name='年度汇总统计')

    print(f"✅ 处理成功！")
    print(f"1. 请查看 '全部交易明细' 确认 07-25 等行是否存在。")
    print(f"2. 符合关键词的统计结果已保存至：{output_excel}")

if __name__ == "__main__":
    parse_salary_v5()