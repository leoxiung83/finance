import streamlit as st
import pandas as pd
import os
import json
import time
import altair as alt
import streamlit.components.v1 as components
from datetime import datetime
import zipfile
import io
import copy

# --- 1. 安全匯入機制 ---
try:
    import gspread
    HAS_GOOGLE_LIB = True
except ImportError:
    HAS_GOOGLE_LIB = False

try:
    from oauth2client.service_account import ServiceAccountCredentials
    HAS_OAUTH2_LIB = True
except ImportError:
    HAS_OAUTH2_LIB = False

try:
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, HRFlowable
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.lib.units import cm
    HAS_PDF_LIB = True
except ImportError:
    HAS_PDF_LIB = False

try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    HAS_EXCEL_LIB = True
except ImportError:
    HAS_EXCEL_LIB = False

# 設定頁面
st.set_page_config(page_title="勁翔營造 工地計帳系統", layout="wide", page_icon="🏗️")

# --- 檔案與字型設定 ---
DATA_FILE = 'finance_data.csv'
SETTINGS_FILE = 'finance_settings.json'
FONT_FILE = 'kaiu.ttf' 
FONT_NAME = 'Kaiu'

# --- 台灣例假日 (完整涵蓋 2025 ~ 2027) ---
HOLIDAYS = {
    # 2025
    "2025-01-01": "元旦", "2025-01-27": "小年夜", "2025-01-28": "除夕", "2025-01-29": "春節", "2025-01-30": "初二", "2025-01-31": "初三",
    "2025-02-28": "和平紀念日", "2025-04-03": "補假", "2025-04-04": "兒童節/清明節", "2025-05-01": "勞動節", "2025-05-30": "補假", "2025-05-31": "端午節",
    "2025-09-28": "教師節", "2025-10-06": "中秋節", "2025-10-10": "國慶日", "2025-10-25": "光復節", "2025-12-25": "行憲紀念日",
    # 2026
    "2026-01-01": "元旦", "2026-02-15": "小年夜", "2026-02-16": "除夕", "2026-02-17": "春節", "2026-02-18": "初二", "2026-02-19": "初三", "2026-02-20": "補假",
    "2026-02-27": "補假", "2026-02-28": "和平紀念日", "2026-04-03": "補假", "2026-04-04": "兒童節", "2026-04-05": "清明節", "2026-04-06": "補假",
    "2026-05-01": "勞動節", "2026-06-19": "端午節", "2026-09-25": "中秋節", "2026-09-28": "教師節", "2026-10-09": "補假", "2026-10-10": "國慶日",
    "2026-10-25": "光復節", "2026-10-26": "補假", "2026-12-25": "行憲紀念日",
    # 2027
    "2027-01-01": "元旦", "2027-02-04": "小年夜", "2027-02-05": "除夕", "2027-02-06": "春節", "2027-02-07": "初二", "2027-02-08": "初三", "2027-02-09": "補假", "2027-02-10": "補假",
    "2027-02-28": "和平紀念日", "2027-03-01": "補假", "2027-04-04": "兒童節", "2027-04-05": "清明節", "2027-04-06": "補假",
    "2027-05-01": "勞動節", "2027-06-09": "端午節", "2027-09-15": "中秋節", "2027-09-28": "教師節", "2027-10-10": "國慶日", "2027-10-11": "補假",
    "2027-10-25": "光復節", "2027-12-25": "行憲紀念日"
}

DEFAULT_CAT_CONFIG = [
    {"key": "入帳金額", "display": "01. 入帳金額 (零用金)", "type": "income"},
    {"key": "施工耗材", "display": "02. 施工耗材", "type": "expense"},
    {"key": "工具設備", "display": "03. 施工工具及設備", "type": "expense"},
    {"key": "雜貨類", "display": "04. 雜貨類", "type": "expense"},
    {"key": "交通費", "display": "05. 交通費 (含油資)", "type": "expense"},
    {"key": "維修費", "display": "06. 工具設備維修費", "type": "expense"},
    {"key": "五金雜貨", "display": "07. 五金雜貨", "type": "expense"}
]

def get_income_keys(cat_config_list):
    """動態取得該專案所有屬於收入(income)的類別 key，確保向下相容且支援新增收入大項"""
    keys = [c['key'] for c in cat_config_list if c.get('type') == 'income']
    if '入帳金額' not in keys:
        keys.append('入帳金額')
    return keys

def normalize_settings(settings):
    """確保設定檔結構完整，並將舊版格式無損升級為新版結構（不遺失任何既有設定）"""
    if not isinstance(settings, dict):
        settings = {}
    if "projects" not in settings or not settings["projects"]:
        settings["projects"] = ["預設專案"]
    
    # 檢測 cat_config 是否為舊版 List 格式，如果是，轉為新版 Dict 格式
    if isinstance(settings.get("cat_config"), list):
        old_config_list = settings["cat_config"]
        settings["cat_config"] = {}
        for p in settings["projects"]:
            settings["cat_config"][p] = copy.deepcopy(old_config_list)
            
    # 確保每個專案都有獨立的 cat_config
    if isinstance(settings.get("cat_config"), dict):
        for p in settings["projects"]:
            if p not in settings["cat_config"] or not isinstance(settings["cat_config"][p], list):
                settings["cat_config"][p] = copy.deepcopy(DEFAULT_CAT_CONFIG)
    else:
        settings["cat_config"] = {}
        for p in settings["projects"]:
            settings["cat_config"][p] = copy.deepcopy(DEFAULT_CAT_CONFIG)

    if "items" not in settings or not isinstance(settings["items"], dict):
        settings["items"] = {}
    if "locations" not in settings or not isinstance(settings["locations"], dict):
        settings["locations"] = {}
    if "item_details" not in settings or not isinstance(settings["item_details"], dict):
        settings["item_details"] = {}

    for p in settings["projects"]:
        p_cats = settings["cat_config"].get(p, DEFAULT_CAT_CONFIG)
        if p not in settings["items"] or not isinstance(settings["items"][p], dict):
            settings["items"][p] = {c["key"]: [] for c in p_cats}
        else:
            for c in p_cats:
                if c["key"] not in settings["items"][p]:
                    settings["items"][p][c["key"]] = []
                    
        if p not in settings["locations"] or not isinstance(settings["locations"][p], dict):
            settings["locations"][p] = {c["key"]: [] for c in p_cats}
        else:
            for c in p_cats:
                if c["key"] not in settings["locations"][p]:
                    settings["locations"][p][c["key"]] = []
                    
        if p not in settings["item_details"] or not isinstance(settings["item_details"][p], dict):
            settings["item_details"][p] = {}

    return settings
import ledger as L
from pathlib import Path
ss=st.session_state
home=Path(os.environ['FINANCE_HOME']) if os.getenv('FINANCE_HOME') else None
def queue():
    return sorted((home/'pending').glob('*.json')) if home else []
def book():
    if 'connection' not in ss:
        ss.connection=L.open_book(dict(st.secrets['gcp_service_account']))
    return ss.connection
def refresh():
    try:
        snap=L.fetch(book())[0]
    except Exception as e:
        ss.pop('connection',None)
        ss.online=False
        if 'snap' not in ss and home:
            try:
                cached=L.validate(L.read(home/'latest.json'))
                if cached['book']==os.environ.get('FINANCE_ID'): ss.snap=cached
            except Exception: pass
        if 'snap' not in ss:
            st.error('無法驗證雲端帳本，暫停操作。請檢查連線及帳本版本。')
            if st.button('重新連線'): st.rerun()
            st.stop()
        return
    ss.snap=snap
    ss.online=True
    ss.sync_time=L.now()
    ss.pop('history',None)
    if home:
        try:
            L.snapshot(home,snap)
            ss.local_count=len(snap['rows'])
        except Exception: ss.local_count=None

if 'snap' not in ss: refresh()
if 'write_failed' in ss: st.warning(ss.pop('write_failed'))
if 'source' not in ss: ss.source=('本機' if home else '網頁')+'-'+L.uid()[:6]
if 'notice' in ss: st.success(ss.pop('notice'))
snap=ss.snap
rev=snap['rev']
all_rows={r[13]:r for r in snap['rows']}
active=[r for r in snap['rows'] if not r[14]]
def save(changes,op,config=None):
    if not ss.online:
        st.error('離線時無法修改雲端資料。')
        st.stop()
    try:
        new=L.commit(book(),snap,changes,config,op,ss.source)
    except L.Conflict:
        ss.write_failed='資料已改變，請先核對最新內容，勿重複送出。'
        refresh()
        st.rerun()
    except Exception:
        ss.online=False
        ss.pop('connection',None)
        ss.write_failed='無法確認儲存結果。請先重新連線並核對紀錄，勿重複送出。'
        st.rerun()
    ss.snap=new
    ss.sync_time=L.now()
    ss.pop('history',None)
    if home:
        try:
            L.snapshot(home,new)
            ss.local_count=len(new['rows'])
        except Exception: ss.local_count=None
    ss.notice=op+'完成，已核對雲端資料。'
def load_settings(): return normalize_settings(copy.deepcopy(snap['settings']))
def load_data():
    df=pd.DataFrame(active,columns=L.HEADER).rename(columns={'帳目ID':'_row_id'}).drop(columns='回收時間')



    text_cols = ['發票號碼', '備註', '購買地點', '經手人', '項目內容', '專案', '類別', '單位', '憑證類型']
    for col in text_cols:
        if col in df.columns:
            df[col] = df[col].fillna("").astype(str)
            
    for num_col in ['數量', '單價', '總價']:
        if num_col in df.columns:
            df[num_col] = pd.to_numeric(df[num_col], errors='coerce').fillna(0)

    if '日期' in df.columns and not df.empty:
        parsed_dates = pd.to_datetime(df['日期'], errors='coerce')
        # 若有無法解析的日期，填入今日避免崩潰
        parsed_dates = parsed_dates.fillna(pd.Timestamp(datetime.now(L.TZ).date()))
        df['日期'] = parsed_dates.dt.date
        df['月份'] = parsed_dates.dt.strftime("%Y-%m")
        df['Year'] = parsed_dates.dt.year
    else:
        df['月份'] = pd.Series(dtype='str')
        df['Year'] = pd.Series(dtype='int64')

    return df
def save_settings(data):
    updated={}
    for r in snap['rows']:
        if r[14] and (r[1] not in data['projects'] or r[2] not in [c['key'] for c in data['cat_config'].get(r[1],[])]):
            st.error('請先復原回收筒的相關紀錄，再調整分類或專案。')
            st.stop()
    for r in active:
        if r[1] not in data['projects']:
            if 'rename_proj' in globals() and rename_proj in data['projects'] and sub_ren_proj:
                v=r.copy()
                v[1]=rename_proj
            else:
                st.error('專案仍有帳目，已阻止刪除。')
                st.stop()
        else:
            v=r.copy()
            if not df.empty:
                match=df.loc[df['_row_id']==r[13]]
                if not match.empty:
                    for col in [3,8]: v[col]=str(match.iloc[0][L.FIELDS[col]])
        if v[2] not in [c['key'] for c in data['cat_config'][v[1]]]:
            st.error('分類仍有帳目，已阻止刪除。')
            st.stop()
        if v!=r: updated[v[13]]=v
    save(updated,'設定',normalize_settings(data))


def create_zip_backup(target_project=None):
    df_latest = load_data()
    settings_latest = load_settings()
    
    cols_to_drop = ['月份', 'Year', '_row_id']
    df_clean = df_latest[L.FIELDS+['_row_id']].rename(columns={'_row_id':'帳目ID'}).copy()
    
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
        if target_project and target_project not in ["所有專案", "所有專案 (完整系統)"]:
            df_out = df_clean[df_clean['專案'] == target_project] if not df_clean.empty else df_clean
            proj_conf = settings_latest.get("cat_config", {}).get(target_project, DEFAULT_CAT_CONFIG)
            
            s_out = {
                "projects": [target_project],
                "cat_config": {target_project: proj_conf},
                "items": {target_project: settings_latest.get("items", {}).get(target_project, {})},
                "locations": {target_project: settings_latest.get("locations", {}).get(target_project, {})},
                "item_details": {target_project: settings_latest.get("item_details", {}).get(target_project, {})}
            }
        else:
            df_out = df_clean
            s_out = settings_latest
        
        csv_buffer = io.StringIO()
        df_out.to_csv(csv_buffer, index=False, encoding='utf-8-sig')
        zip_file.writestr('finance_data.csv', csv_buffer.getvalue())
        zip_file.writestr('finance_settings.json', json.dumps(s_out, ensure_ascii=False, indent=4))
    buffer.seek(0)
    return buffer

def get_date_info(date_obj):
    if isinstance(date_obj, str):
        try: date_obj = datetime.strptime(date_obj, "%Y-%m-%d").date()
        except: return "", False
    weekdays = ["(週一)", "(週二)", "(週三)", "(週四)", "(週五)", "(週六)", "(週日)"]
    w_str = weekdays[date_obj.weekday()]
    date_str = date_obj.strftime("%Y-%m-%d")
    is_weekend = date_obj.weekday() >= 5
    if date_str in HOLIDAYS: return f"🔴 {w_str} ★{HOLIDAYS[date_str]}", True 
    if is_weekend: return f"🔴 {w_str}", True 
    return f"{w_str}", False

# --- PDF 生成 (支援動態收入類別與 CID 中文字型備援) ---
def generate_pdf_report(df, project_name, year, month, prev_balance=0, cat_config=None):
    if not HAS_PDF_LIB:
        st.error("系統缺少 'reportlab' 套件。")
        return None
    if cat_config is None:
        cat_config = DEFAULT_CAT_CONFIG
    inc_keys = get_income_keys(cat_config)

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=landscape(A4), rightMargin=1.5*cm, leftMargin=1.5*cm, topMargin=1.5*cm, bottomMargin=1.5*cm)
    font_path = FONT_FILE 
    if os.path.exists(font_path):
        try:
            pdfmetrics.registerFont(TTFont(FONT_NAME, font_path))
            pdfmetrics.registerFont(TTFont(f'{FONT_NAME}-Bold', font_path)) 
            font_main = FONT_NAME; font_bold = f'{FONT_NAME}-Bold'
        except Exception:
            font_main = 'Helvetica'; font_bold = 'Helvetica-Bold'
    else:
        # 若雲端缺少 kaiu.ttf，自動啟用 ReportLab 內建繁體中文 CID 字型避免黑方塊亂碼
        try:
            pdfmetrics.registerFont(UnicodeCIDFont('MSung-Light'))
            font_main = 'MSung-Light'; font_bold = 'MSung-Light'
            st.toast("ℹ️ 未偵測到 kaiu.ttf，已自動啟用內建繁體中文字型。")
        except Exception:
            font_main = 'Helvetica'; font_bold = 'Helvetica-Bold'
            st.toast(f"⚠️ 找不到 {FONT_FILE}，使用預設英文字型。")

    accent_color = colors.HexColor('#003366'); header_bg_color = colors.HexColor('#003366')
    header_text_color = colors.white; summary_bg = colors.HexColor('#F0F4F8')
    zebra_bg_odd = colors.HexColor('#F9F9F9'); zebra_bg_even = colors.white

    styles = getSampleStyleSheet()
    style_title = ParagraphStyle(name='Title_TC', parent=styles['Heading1'], fontName=font_bold, fontSize=28, leading=36, alignment=1, textColor=accent_color, spaceAfter=6)
    style_subtitle = ParagraphStyle(name='SubTitle_TC', parent=styles['Heading2'], fontName=font_main, fontSize=16, leading=20, alignment=1, textColor=colors.black, spaceAfter=20)
    style_h2 = ParagraphStyle(name='H2_TC', parent=styles['Heading2'], fontName=font_bold, fontSize=18, leading=22, spaceBefore=15, spaceAfter=10, textColor=accent_color, keepWithNext=True)
    style_h3 = ParagraphStyle(name='H3_TC', parent=styles['Heading3'], fontName=font_bold, fontSize=14, leading=18, spaceBefore=12, spaceAfter=6, textColor=colors.black, keepWithNext=True)
    style_table_cell = ParagraphStyle(name='TableCell_TC', parent=styles['Normal'], fontName=font_main, fontSize=11, leading=13)

    elements = []
    if month == "整年度": time_display = f"{year}年年報"
    else: m_only = month.split('-')[1]; time_display = f"{year}年{m_only}月份"

    elements.append(Paragraph("勁翔營造工地支出報表", style_title))
    elements.append(Paragraph(time_display, style_subtitle))
    
    info_data = [[f"專案名稱：{project_name}", f"列印時間：{datetime.now().strftime('%Y-%m-%d %H:%M')}"]]
    t_info = Table(info_data, colWidths=[400, 300])
    t_info.setStyle(TableStyle([('FONTNAME', (0,0), (-1,-1), font_main), ('FONTSIZE', (0,0), (-1,-1), 11), ('ALIGN', (0,0), (0,0), 'LEFT'), ('ALIGN', (1,0), (1,0), 'RIGHT')]))
    elements.append(t_info)
    elements.append(HRFlowable(width="100%", thickness=2, color=accent_color, spaceBefore=5, spaceAfter=15))

    elements.append(Paragraph("一、財務總覽", style_h2))
    rpt_inc = df[df['類別'].isin(inc_keys)]['總價'].sum()
    rpt_exp = df[~df['類別'].isin(inc_keys)]['總價'].sum()
    rpt_bal = prev_balance + rpt_inc - rpt_exp 
    
    data_summary = [['項目', '前期結餘', '本期入帳', '本期支出', '本期結餘'], 
                    ['金額', f"${prev_balance:,.0f}", f"${rpt_inc:,.0f}", f"${rpt_exp:,.0f}", f"${rpt_bal:,.0f}"]]
    t_sum = Table(data_summary, colWidths=[100, 140, 140, 140, 140], hAlign='LEFT')
    t_sum.setStyle(TableStyle([
        ('FONTNAME', (0,0), (-1,-1), font_main), 
        ('FONTSIZE', (0,0), (-1,-1), 12), 
        ('LEADING', (0,0), (-1,-1), 18), 
        ('BACKGROUND', (0,0), (-1,0), accent_color), 
        ('TEXTCOLOR', (0,0), (-1,0), header_text_color), 
        ('FONTNAME', (0,0), (-1,0), font_bold), 
        ('ALIGN', (0,0), (-1,0), 'CENTER'), 
        ('ALIGN', (1,1), (-1,1), 'RIGHT'), 
        ('BACKGROUND', (0,1), (-1,1), summary_bg), 
        ('GRID', (0,0), (-1,-1), 1, colors.grey), 
        ('TEXTCOLOR', (4,1), (4,1), colors.red if rpt_bal < 0 else accent_color), 
        ('FONTNAME', (4,1), (4,1), font_bold)
    ]))
    elements.append(t_sum)
    elements.append(Spacer(1, 25))
    
    elements.append(Paragraph("二、支出結構分析", style_h2))
    exp_summary = df[~df['類別'].isin(inc_keys)].groupby('類別')['總價'].sum().reset_index().sort_values('總價', ascending=False)
    if not exp_summary.empty:
        exp_data = [['支出大項', '金額', '佔比']]
        for i, row in exp_summary.iterrows():
            pct = (row['總價'] / rpt_exp * 100) if rpt_exp > 0 else 0
            exp_data.append([row['類別'], f"${row['總價']:,.0f}", f"{pct:.1f}%"])
        t_exp = Table(exp_data, colWidths=[250, 150, 100], hAlign='LEFT')
        zebra_styles = [('BACKGROUND', (0, i), (-1, i), zebra_bg_odd if i % 2 != 0 else zebra_bg_even) for i in range(1, len(exp_data))]
        t_exp.setStyle(TableStyle([('FONTNAME', (0,0), (-1,-1), font_main), ('FONTSIZE', (0,0), (-1,-1), 11), ('LEADING', (0,0), (-1,-1), 14), ('BACKGROUND', (0,0), (-1,0), header_bg_color), ('TEXTCOLOR', (0,0), (-1,0), header_text_color), ('FONTNAME', (0,0), (-1,0), font_bold), ('ALIGN', (1,0), (-1,-1), 'RIGHT'), ('GRID', (0,0), (-1,-1), 0.5, colors.lightgrey), ('BOX', (0,0), (-1,-1), 1, accent_color)] + zebra_styles))
        elements.append(t_exp)
    elements.append(Spacer(1, 20))
    
    elements.append(Paragraph("三、各分類詳細收支表", style_h2))
    cat_order = inc_keys + [k for k in exp_summary['類別'].tolist() if k not in inc_keys]
    col_widths = [70, 40, 140, 35, 40, 60, 70, 80, 50, 40, 65, 90]
    headers = ['日期', '星期', '項目內容', '單位', '數量', '單價', '總價', '地點', '經手', '憑證', '發票', '備註']
    weekdays_list = ["(週一)", "(週二)", "(週三)", "(週四)", "(週五)", "(週六)", "(週日)"]
    for cat in cat_order:
        cat_df = df[df['類別'] == cat].sort_values('日期', ascending=True).copy()
        if cat_df.empty: continue
        subtotal = cat_df['總價'].sum()
        elements.append(Paragraph(f"{cat} (小計: ${subtotal:,.0f})", style_h3))
        table_data = [headers]
        for _, row in cat_df.iterrows():
            try: dt_obj = pd.to_datetime(row['日期']); w_simple = weekdays_list[dt_obj.weekday()]
            except: w_simple = ""
            table_data.append([str(row['日期']), w_simple, Paragraph(str(row['項目內容']), style_table_cell), str(row['單位']), f"{row['數量']}", f"{row['單價']:,.0f}", f"{row['總價']:,.0f}", Paragraph(str(row['購買地點']), style_table_cell), str(row['經手人'])[:6], str(row['憑證類型']), str(row['發票號碼']), Paragraph(str(row['備註']), style_table_cell)])
        t_detail = Table(table_data, colWidths=col_widths, repeatRows=1)
        detail_zebra = [('BACKGROUND', (0, i), (-1, i), zebra_bg_odd if i % 2 != 0 else zebra_bg_even) for i in range(1, len(table_data))]
        t_detail.setStyle(TableStyle([('FONTNAME', (0,0), (-1,-1), font_main), ('FONTSIZE', (0,0), (-1,-1), 11), ('LEADING', (0,0), (-1,-1), 14), ('BACKGROUND', (0,0), (-1,0), header_bg_color), ('TEXTCOLOR', (0,0), (-1,0), header_text_color), ('FONTNAME', (0,0), (-1,0), font_bold), ('ALIGN', (0,0), (-1,-1), 'LEFT'), ('ALIGN', (4,0), (6,-1), 'RIGHT'), ('VALIGN', (0,0), (-1,-1), 'TOP'), ('GRID', (0,0), (-1,-1), 0.5, colors.lightgrey), ('BOX', (0,0), (-1,-1), 1, accent_color)] + detail_zebra))
        elements.append(t_detail)
        elements.append(Spacer(1, 25))
    doc.build(elements)
    buffer.seek(0)
    return buffer

# --- 新增：Excel 報表生成函數 ---
def generate_excel_report(df, project_name, year, month, prev_balance=0, cat_config=None):
    if not HAS_EXCEL_LIB:
        return None
    if cat_config is None:
        cat_config = DEFAULT_CAT_CONFIG
    inc_keys = get_income_keys(cat_config)
    
    buffer = io.BytesIO()
    wb = openpyxl.Workbook()
    ws_sum = wb.active
    ws_sum.title = "財務總覽与各分類統計"
    
    # 樣式定義
    font_title = Font(name="微軟正黑體", size=16, bold=True, color="003366")
    font_h2 = Font(name="微軟正黑體", size=12, bold=True, color="003366")
    font_header = Font(name="微軟正黑體", size=11, bold=True, color="FFFFFF")
    font_body = Font(name="微軟正黑體", size=11)
    font_bold = Font(name="微軟正黑體", size=11, bold=True)
    
    fill_header = PatternFill(start_color="003366", end_color="003366", fill_type="solid")
    fill_sub = PatternFill(start_color="F0F4F8", end_color="F0F4F8", fill_type="solid")
    border_thin = Border(left=Side(style='thin', color='CCCCCC'), right=Side(style='thin', color='CCCCCC'),
                         top=Side(style='thin', color='CCCCCC'), bottom=Side(style='thin', color='CCCCCC'))
    
    time_display = f"{year}年年報" if month == "整年度" else f"{year}年{month.split('-')[1]}月份"
    ws_sum["A1"] = f"勁翔營造工地支出報表 - {project_name} ({time_display})"
    ws_sum["A1"].font = font_title
    ws_sum["A2"] = f"匯出時間：{datetime.now().strftime('%Y-%m-%d %H:%M')}"
    ws_sum["A2"].font = font_body
    
    # 一、財務總覽
    ws_sum["A4"] = "一、財務總覽"
    ws_sum["A4"].font = font_h2
    
    rpt_inc = df[df['類別'].isin(inc_keys)]['總價'].sum()
    rpt_exp = df[~df['類別'].isin(inc_keys)]['總價'].sum()
    rpt_bal = prev_balance + rpt_inc - rpt_exp
    
    sum_headers = ["前期結餘", "本期入帳", "本期支出", "本期結餘"]
    sum_vals = [prev_balance, rpt_inc, rpt_exp, rpt_bal]
    for col_idx, (h, v) in enumerate(zip(sum_headers, sum_vals), start=1):
        c_h = ws_sum.cell(row=5, column=col_idx, value=h)
        c_h.font = font_header; c_h.fill = fill_header; c_h.alignment = Alignment(horizontal="center")
        c_v = ws_sum.cell(row=6, column=col_idx, value=v)
        c_v.font = font_bold; c_v.fill = fill_sub; c_v.number_format = "$#,##0"; c_v.border = border_thin
        
    # 二、支出結構分析
    ws_sum["A8"] = "二、支出結構分析"
    ws_sum["A8"].font = font_h2
    exp_summary = df[~df['類別'].isin(inc_keys)].groupby('類別')['總價'].sum().reset_index().sort_values('總價', ascending=False)
    
    for col_idx, h in enumerate(["支出大項", "金額", "佔比"], start=1):
        c_h = ws_sum.cell(row=9, column=col_idx, value=h)
        c_h.font = font_header; c_h.fill = fill_header; c_h.alignment = Alignment(horizontal="center")
        
    cur_row = 10
    for _, row in exp_summary.iterrows():
        pct = (row['總價'] / rpt_exp) if rpt_exp > 0 else 0
        c1 = ws_sum.cell(row=cur_row, column=1, value=row['類別'])
        c2 = ws_sum.cell(row=cur_row, column=2, value=row['總價'])
        c3 = ws_sum.cell(row=cur_row, column=3, value=pct)
        c1.font = font_body; c2.font = font_body; c3.font = font_body
        c2.number_format = "$#,##0"; c3.number_format = "0.0%"
        c1.border = border_thin; c2.border = border_thin; c3.border = border_thin
        cur_row += 1
        
    for col in range(1, 5):
        ws_sum.column_dimensions[get_column_letter(col)].width = 20

    # 第二分頁：完整收支明細表
    ws_det = wb.create_sheet(title="收支明細表")
    det_headers = ['日期', '星期', '類別', '項目內容', '單位', '數量', '單價', '總價', '購買地點', '經手人', '憑證類型', '發票號碼', '備註']
    for col_idx, h in enumerate(det_headers, start=1):
        c = ws_det.cell(row=1, column=col_idx, value=h)
        c.font = font_header; c.fill = fill_header; c.alignment = Alignment(horizontal="center")
        
    weekdays_list = ["(週一)", "(週二)", "(週三)", "(週四)", "(週五)", "(週六)", "(週日)"]
    df_sorted = df.sort_values(['日期', '類別'], ascending=[True, True]).copy()
    for r_idx, (_, row) in enumerate(df_sorted.iterrows(), start=2):
        try: w_simple = weekdays_list[pd.to_datetime(row['日期']).weekday()]
        except: w_simple = ""
        vals = [
            str(row['日期']), w_simple, str(row['類別']), str(row['項目內容']),
            str(row['單位']), float(row['數量']), float(row['單價']), float(row['總價']),
            str(row['購買地點']), str(row['經手人']), str(row['憑證類型']), str(row['發票號碼']), str(row['備註'])
        ]
        for c_idx, val in enumerate(vals, start=1):
            cell = ws_det.cell(row=r_idx, column=c_idx, value=val)
            cell.font = font_body; cell.border = border_thin
            if c_idx in [7, 8]:
                cell.number_format = "$#,##0"
                
    col_widths_det = [14, 10, 16, 28, 8, 10, 14, 14, 18, 12, 10, 16, 25]
    for c_idx, w in enumerate(col_widths_det, start=1):
        ws_det.column_dimensions[get_column_letter(c_idx)].width = w
    ws_det.freeze_panes = "A2"
    
    wb.save(buffer)
    buffer.seek(0)
    return buffer

# ==========================================
# 3. UI 介面
# ==========================================

settings = load_settings()
df = load_data()

st.title("🏗️ 勁翔營造 工地計帳系統")

if 'last_check_date' not in st.session_state:
    st.session_state.last_check_date = datetime.now(L.TZ).date()

with st.sidebar:
    st.header("📅 專案選擇")
    if not settings["projects"]: settings["projects"] = ["預設專案"]
    current_proj_idx = 0
    if "global_project" in st.session_state and st.session_state.global_project in settings["projects"]:
        current_proj_idx = settings["projects"].index(st.session_state.global_project)
    
    global_project = st.selectbox("目前專案", settings["projects"], index=current_proj_idx)
    st.session_state.global_project = global_project

    global_date = st.date_input("記帳日期", st.session_state.last_check_date)
    if global_date != st.session_state.last_check_date:
        st.session_state.last_check_date = global_date
        components.html("""<script>var tabs=window.parent.document.querySelectorAll('[data-testid="stTab"]');if(tabs.length>0){tabs[0].click();}</script>""", height=0, width=0)
    day_str, is_red = get_date_info(global_date)
    if is_red: st.markdown(f"<h3 style='color: #FF4B4B;'>{global_date} {day_str}</h3>", unsafe_allow_html=True)
    else: st.markdown(f"### {global_date} {day_str}")
    if ss.online:
        st.success(f"雲端已讀取 · {len(active)} 筆")
        st.caption("最後核對 "+ss.sync_time[:19].replace('T',' ')+" 台灣時間")
    else: st.error("離線快照 · 禁止修改、刪除及覆蓋雲端")
    if home:
        st.caption(f"本機快照 {ss.get('local_count') or '待核對'} 筆 ｜ 待同步 {len(queue())} 筆")
    if st.button("🔄 立即同步",use_container_width=True):
        refresh()
        st.rerun()
    st.download_button('💾 立即備份 ZIP',create_zip_backup(),file_name=f"Finance_{L.now()[:10]}.zip",mime="application/zip",use_container_width=True)
    st.caption('工地記帳 2.0 ｜ 同步前請先儲存編輯')
tab_entry,tab_data,tab_dash,tab_settings,protect,audit=st.tabs(["📝 支出填寫","📋 明細管理","📊 收支儀表板","⚙️ 設定與管理","🛡️ 資料保護","📜 操作紀錄"])


# 取得目前專案的獨立設定與收入類別清單
current_cat_config = settings["cat_config"].get(global_project, copy.deepcopy(DEFAULT_CAT_CONFIG))
income_keys = get_income_keys(current_cat_config)
proj_item_details = settings.get("item_details", {}).get(global_project, {})

def group(label):
    st.markdown(f'<div class="fin-group">{label}</div>',unsafe_allow_html=True)
st.markdown('''<style>
.st-key-finentry summary{background:#f1f5fa;color:#203c60;border-radius:8px}
.st-key-finentry summary p{font-weight:600}
.st-key-finentry [data-testid="stVerticalBlock"]{gap:.6rem}
.st-key-finentry [data-baseweb="input"],.st-key-finentry [data-baseweb="select"]>div{background:white;border-color:#d3dce7}
.st-key-finentry [data-baseweb="input"]:focus-within{border-color:#2667ae}
.st-key-finentry button[kind="primary"]{background:#1b508c;border-color:#1b508c;color:white}
.st-key-finentry button[kind="primary"]:hover{background:#103963}
.fin-group{color:#20476e;font-size:.96rem;font-weight:700;border-left:4px solid #3974b1;padding-left:.6rem;margin:.4rem 0 .1rem}
.fin-label{font-size:.875rem;margin-bottom:.4rem}
.fin-amount{font-weight:650;font-size:1.2rem;color:#b33b32;padding:.2rem 0}
.fin-sum{background:#edf4fb;padding:.55rem .8rem;border-radius:8px;color:#334b62;font-size:.92rem}
.fin-sum b{font-size:1.15rem}
@media(max-width:640px){.st-key-finentry [data-testid="stHorizontalBlock"]{flex-wrap:wrap;gap:.45rem}.st-key-finentry [data-testid="stColumn"]{min-width:100%}.st-key-finentry button[kind="primary"]{min-height:46px}}
</style>''',unsafe_allow_html=True)
with tab_entry,st.container(key='finentry'):
    st.info(f"📍 {global_project} ｜ 記帳日 {global_date} {day_str}")
    st.caption("展開類別，選擇這筆款項實際發生的日期。明細與報表依各筆支出或入帳日期統計。")
    continuous=st.toggle("連續新增 · 保留經手人與購買地點",value=True)
    pending=[L.read(p) for p in queue()]
    for category in current_cat_config:
        kind=category['key']
        income=kind in income_keys
        icon='💰' if income else {'施工耗材':'🧱','工具設備':'🛠️','雜貨類':'📦','交通費':'🚗','維修費':'🔧','五金雜貨':'🔩'}.get(kind,'💸')
        with st.expander(f"{icon} {category['display']}",expanded=False):
            prior=[r for r in active if r[1]==global_project and r[2]==kind]
            base=L.digest([global_project,kind])
            counter='seq'+base
            prefix=base+str(ss.get(counter,0))
            carry=ss.get('carry'+base,['','']) if continuous else ['','']
            options=list(dict.fromkeys(settings['items'].get(global_project,{}).get(kind,[])+[str(r[3]) for r in reversed(prior) if r[3]]))
            locations=list(dict.fromkeys(settings['locations'].get(global_project,{}).get(kind,[])+[str(r[8]) for r in reversed(prior) if r[8]]))
            def fill_item(tag,records,details,keep,places):
                val=ss[tag+'sel'] or ''
                last=next((r for r in reversed(records) if r[3]==val),['']*15)
                det=details.get(val,{})
                ss[tag+'item']=val
                if not ss.get(tag+'buyer'): ss[tag+'buyer']=keep[0] or str(last[9])
                if not ss.get(tag+'places') and (not ss.get(tag+'loc') or ss.get(tag+'loc')==ss.get(tag+'auto')):
                    ss[tag+'auto']=ss[tag+'loc']=keep[1] or str(last[8])
                    if ss[tag+'loc'] in places: ss[tag+'places']=ss[tag+'loc']
                ss[tag+'unit']=str(det.get('unit') or last[4] or '式')
                ss[tag+'price']=max(0.,float(det.get('price') or last[6] or 0))
                ss[tag+'type']='發票' if last[10]=='發票' else '收據'
            def put_location(tag):
                ss[tag+'loc']=ss[tag+'places'] or ''
            def money(v): return f'NT$ {v:,.0f}' if v==int(v) else f'NT$ {v:,.2f}'
            date_label='入帳日期' if income else '支出日期'
            group('基本資料')
            d,i,h=st.columns([1,1.55,1])
            actual_date=d.date_input(date_label+' *',value=None,format="YYYY/MM/DD",key=prefix+'actual')
            selected=i.selectbox('常用來源' if income else '常用項目',[None]+options,format_func=lambda x:x or '自行輸入',key=prefix+'sel',on_change=fill_item,args=(prefix,prior,proj_item_details,carry,locations))
            ss.setdefault(prefix+'buyer',carry[0])
            buyer=h.text_input('經手人',key=prefix+'buyer')
            loc=inv=''
            receipt='無'
            if income:
                x,y,z=st.columns([1.25,1,1.35])
                item=x.text_input('入帳來源 *',key=prefix+'item',placeholder='選擇常用來源或直接填寫').strip()
                price=y.number_input('入帳金額 *',min_value=0.,step=1.,format='%.2f',key=prefix+'amt')
                note=z.text_input('備註',key=prefix+'note',placeholder='選填')
                qty,unit,total=1.,'次',L.amount(1,price)
            else:

                x,y=st.columns(2)
                item=x.text_input('項目內容 *',key=prefix+'item',placeholder='選擇常用項目或直接填寫').strip()
                ss.setdefault(prefix+'loc',carry[1])
                if locations: ss.setdefault(prefix+'places',carry[1] if carry[1] in locations else None)
                if locations:
                    y.selectbox('購買地點',[None]+locations,format_func=lambda v:v or '自行輸入地點',key=prefix+'places',on_change=put_location,args=(prefix,))
                if not locations or not ss.get(prefix+'places'):
                    loc=y.text_input('購買地點',key=prefix+'loc',placeholder='輸入店家或地點',label_visibility='collapsed' if locations else 'visible')
                else: loc=ss[prefix+'places']
                group('金額明細')
                direct=st.radio('計算方式',['數量 × 單價','直接輸入金額'],horizontal=True,key=prefix+'mode',label_visibility='collapsed')=='直接輸入金額'
                if direct:
                    c,t=st.columns([2,1])
                    qty,unit=1.,'次'
                    price=c.number_input('支出金額 *',min_value=0.,step=1.,format='%.2f',key=prefix+'amt')
                else:
                    q,u,c,t=st.columns([1,1,1.3,1.35])
                    qty=q.number_input('數量 *',min_value=0.,value=1.,step=.5,format='%.3f',key=prefix+'qty')
                    ss.setdefault(prefix+'unit','式')
                    unit=u.text_input('單位 *',key=prefix+'unit')
                    price=c.number_input('單價 *',min_value=0.,step=1.,format='%.2f',key=prefix+'price')
                total=L.amount(qty,price)
                t.markdown(f'<div class="fin-label">本筆總金額</div><div class="fin-amount">{money(total)}</div>',unsafe_allow_html=True)
                group('憑證與備註')
                r,f=st.columns([1,2.3])
                receipt=r.radio('憑證類型',['收據','發票'],horizontal=True,key=prefix+'type')
                if receipt=='發票':
                    f,n=f.columns([1,1.4])
                    inv=f.text_input('發票號碼',key=prefix+'inv',placeholder='例 AB12345678').strip().upper()
                else: n=f
                note=n.text_input('備註',key=prefix+'note',placeholder='選填')
            draft=[str(actual_date) if actual_date else '',global_project,kind,item,unit,qty,price,total,loc,buyer,receipt,inv,note]
            warn=L.duplicate(active+pending,draft) if actual_date else ''
            ok=True
            if warn or total>=1000000 or (receipt=='發票' and not inv):
                st.warning(warn or ('大額交易' if total>=1000000 else '未填發票號碼'))
                ok=st.checkbox('已核對，仍要新增',key=prefix+L.digest(draft))
            summary,reset,submit=st.columns([3,1,1.4],vertical_alignment='center')
            caption='本筆入帳' if income else '本筆支出'
            color='#107550' if income else '#b33b32'
            when=actual_date.strftime('%Y/%m/%d') if actual_date else '尚未選擇日期'
            summary.markdown(f'<div class="fin-sum">{when}　{caption}　<b style="color:{color}">{money(total)}</b></div>',unsafe_allow_html=True)
            def clear_entry(category_id,seq):
                ss.pop('carry'+category_id,None)
                ss[seq]=ss.get(seq,0)+1
            reset.button('清空',key=prefix+'clear',use_container_width=True,on_click=clear_entry,args=(base,counter))
            if submit.button('💾 儲存紀錄' if ss.online else '暫存至本機待同步',type='primary',key=prefix+'submit',use_container_width=True,disabled=not ok or (not ss.online and not home)):
                if not actual_date: st.error(f'請選擇本筆{date_label}。')
                elif not item or not unit.strip() or total<=0: st.error('請填寫項目和單位，並確認數量、金額大於零。')
                else:
                    token=ss.setdefault('request'+prefix+L.digest(draft),L.uid())
                    row=draft+[token,'']
                    if ss.online: save({token:row},'新增')
                    else:
                        L.atomic(home/'pending'/(token+'.json'),row)
                        ss.notice='已暫存至本機。連線恢復後請至資料保護確認補傳。'
                    ss['carry'+base]=[buyer,loc] if continuous else ['','']
                    ss[counter]=ss.get(counter,0)+1
                    st.rerun()



# --- Tab 2: 明細管理 (強化：支援在關鍵字搜尋模式下直接修改與刪除，保留所有未篩選資料) ---
with tab_data:
    proj_df = df[df['專案'] == global_project].copy()
    if proj_df.empty:
        st.info("⚠️ 本專案尚無任何資料")
    else:
        c_filter1, c_filter2, c_filter3 = st.columns([1, 1, 2])
        proj_df['Year'] = pd.to_datetime(proj_df['日期']).dt.year
        all_years = sorted(proj_df['Year'].unique().tolist(), reverse=True)
        with c_filter1: sel_year = st.selectbox("📅 統計年份", all_years, key="hist_year")
        year_df = proj_df[proj_df['Year'] == sel_year].copy()
        all_months = sorted(year_df['月份'].unique().tolist(), reverse=True)
        with c_filter2: sel_month = st.selectbox("編輯月份", ["整年"] + all_months, key="hist_month")
        order=st.radio('日期排序',['由晚到早','由早到晚','原始登錄順序'],horizontal=True)
        st.caption('整筆連動排序，不改動雲端順序。排序時保留草稿。更新只儲存該表可見列，其他操作前請先儲存。')
        with c_filter3: search_kw = st.text_input("🔍 搜尋關鍵字 (搜尋結果可直接修改或刪除)", placeholder="輸入項目、地點、經手人、備註或發票號碼...")
        
        view_df = year_df.copy()
        if sel_month != "整年":
            view_df = view_df[view_df['月份'] == sel_month]
        if search_kw:
            kw_mask = (
                view_df['項目內容'].str.contains(search_kw, case=False, na=False, regex=False) |
                view_df['備註'].str.contains(search_kw, case=False, na=False, regex=False) |
                view_df['發票號碼'].str.contains(search_kw, case=False, na=False, regex=False) |
                view_df['購買地點'].str.contains(search_kw, case=False, na=False, regex=False) |
                view_df['經手人'].str.contains(search_kw, case=False, na=False, regex=False)
            )
            view_df = view_df[kw_mask]
        
        st.divider()
        if view_df.empty:
            st.warning("查無符合條件的資料")
        else:
            for conf in current_cat_config:
                cat_df = view_df[view_df['類別'] == conf['key']].copy()
                cat_df['總價'] = pd.to_numeric(cat_df['總價'], errors='coerce').fillna(0)
                subtotal = cat_df['總價'].sum()
                count = len(cat_df)
                if count > 0:
                    st.markdown(f"### {conf['display']}")
                    st.caption(f"筆數: {count} | 小計: ${subtotal:,.0f}")
                    cat_df['刪除'] = False
                    cat_df['星期/節日'] = cat_df['日期'].apply(lambda x: get_date_info(x)[0])
                    cols_to_show = ['_row_id', '刪除', '日期', '星期/節日', '項目內容', '單位', '數量', '單價', '總價', '購買地點', '經手人', '憑證類型', '發票號碼', '備註']
                    cols_to_show = [c for c in cols_to_show if c in cat_df.columns]
                    if order!='原始登錄順序': cat_df=cat_df.sort_values('日期',ascending=order=='由早到晚',kind='stable')
                    cat_df_display=cat_df[cols_to_show].reset_index(drop=True)
                    editor_key=L.digest([rev,global_project,conf['key'],int(sel_year),sel_month,search_kw,order])

                    if conf['type'] == 'income':
                        col_config = {
                            "_row_id": None,
                            "刪除": st.column_config.CheckboxColumn(width="small"),
                            "總價": st.column_config.TextColumn(disabled=True),
                            "日期": st.column_config.DateColumn(format="YYYY-MM-DD", width="small"),
                            "星期/節日": st.column_config.TextColumn(disabled=True, width="small"),
                            "項目內容": st.column_config.TextColumn("入帳來源"),
                            "購買地點": None, "憑證類型": None, "發票號碼": None, "數量": None, "單位": None
                        }
                    else:
                        col_config = {
                            "_row_id": None,
                            "刪除": st.column_config.CheckboxColumn(width="small"),
                            "總價": st.column_config.TextColumn(disabled=True),
                            "日期": st.column_config.DateColumn(format="YYYY-MM-DD", width="small"),
                            "星期/節日": st.column_config.TextColumn(disabled=True, width="small")
                        }
                    
                    scope=L.digest([rev,global_project,conf['key']])
                    draft_key='draft'+scope
                    if draft_key not in ss: ss[draft_key]={}
                    def keep_edits(widget,ids,store_key,scope_key):
                        for pos,values in ss[widget]['edited_rows'].items():
                            k=ids[int(pos)]
                            ss[store_key].setdefault(k,{}).update(values)
                        ss[scope_key]=ss.get(scope_key,0)+1
                    for pos,k in enumerate(cat_df_display['_row_id']):
                        for col,val in ss[draft_key].get(k,{}).items():
                            if col not in cat_df_display or col in ['_row_id','星期/節日','總價']: continue
                            if col=='日期' and val:
                                val=pd.Timestamp(val).date()
                                cat_df_display.at[pos,'星期/節日']=get_date_info(val)[0]
                            cat_df_display.at[pos,col]=val
                    cat_df_display['總價']=[f'${L.amount(q,p):,.2f}' if pd.notna(q) and pd.notna(p) else '' for q,p in zip(cat_df_display['數量'],cat_df_display['單價'])]
                    editor_key+='-'+str(ss.get(scope,0))
                    with st.container():
                        edited_cat = st.data_editor(
                            cat_df_display, column_config=col_config, use_container_width=True,
                            num_rows="fixed", disabled=["_row_id","總價","星期/節日"] if ss.online else True,
                            key=editor_key,hide_index=True,on_change=keep_edits,
                            args=(editor_key,cat_df_display['_row_id'].tolist(),draft_key,scope)
                        )
                        c1,c2,c3=st.columns(3)
                        submit_update=c1.button('💾 更新修改',key='update'+editor_key,disabled=not ss.online)
                        submit_delete=c2.button('🗑️ 刪除選取',key='delete'+editor_key,disabled=not ss.online)
                        if c3.button('取消本類編輯',key='reset'+editor_key):
                            ss[draft_key]={}
                            ss[scope]=ss.get(scope,0)+1
                            st.rerun()


                    if submit_update:
                        changes={}
                        for obj in edited_cat.to_dict('records'):
                            k=obj['_row_id']
                            if k not in ss[draft_key]: continue
                            original=all_rows[k]
                            r=original.copy()
                            for i in [0,3,4,5,6,8,9,10,11,12]:
                                if L.FIELDS[i] not in ss[draft_key][k]: continue
                                val=obj[L.FIELDS[i]]
                                if i==0 and pd.isna(val): st.error('日期不可空白'); st.stop()
                                val='' if pd.isna(val) else val
                                if i in (5,6): val=float(val or 0)
                                else: val=str(val)
                                if str(val)!=str(original[i]) and val!=original[i]: r[i]=val
                            if r==original: continue
                            if not str(r[3]).strip() or min(float(r[5]),float(r[6]))<=0:
                                st.error('缺少項目、數量或金額，請確認。'); st.stop()
                            if r[5:7]!=original[5:7]: r[7]=L.amount(r[5],r[6])
                            changes[k]=r
                        if changes:
                            save(changes,'修改')
                            st.rerun()
                        else: st.info('沒有需要更新的內容。')
                    confirm_key='del'+editor_key
                    if submit_delete:
                        ss[confirm_key]=edited_cat.loc[edited_cat['刪除']==True,'_row_id'].tolist()
                        if not ss[confirm_key]: st.warning('請先勾選資料。')
                    if ss.get(confirm_key):
                        ids=ss[confirm_key]
                        st.warning(f'移入回收筒 {len(ids)} 筆，合計 {sum(float(all_rows[k][7]) for k in ids):,.2f} 元')
                        if st.button('確認移入回收筒',key=editor_key+'yes'):
                            save({k:all_rows[k][:14]+[L.now()] for k in ids},'回收')
                            ss.pop(confirm_key,None)
                            st.rerun()
                        if st.button('取消',key=editor_key+'no'):
                            ss.pop(confirm_key,None)
                            st.rerun()


# --- Tab 3: 收支儀表板 (修正動態收入類別計算 + 新增 Excel 報表下載) ---
with tab_dash:
    dash_df = df[df['專案'] == global_project].copy()
    if dash_df.empty:
        st.info("⚠️ 本專案尚無任何收支資料")
    else:
        dash_df['總價'] = pd.to_numeric(dash_df['總價'], errors='coerce').fillna(0)
        
        col_dash_y, col_dash_m = st.columns(2)
        dash_years = sorted(dash_df['Year'].unique().tolist(), reverse=True)
        
        with col_dash_y:
            dash_sel_year = st.selectbox("📊 概況年份", ["全部年度"] + dash_years, key="dash_filter_y")
            
        prev_balance = 0
        
        if dash_sel_year == "全部年度":
            filter_dash_df = dash_df.copy()
            dash_title = "全部年度"
        else:
            dash_year_df = dash_df[dash_df['Year'] == dash_sel_year]
            dash_months = sorted(dash_year_df['月份'].unique().tolist(), reverse=True)
            with col_dash_m:
                dash_sel_month = st.selectbox("📊 概況月份", ["整年份"] + dash_months, key="dash_filter_m")
                
            if dash_sel_month == "整年份":
                filter_dash_df = dash_year_df.copy()
                dash_title = f"{dash_sel_year}年"
                past_df = dash_df[dash_df['Year'] < dash_sel_year]
                if not past_df.empty:
                    prev_balance = past_df[past_df['類別'].isin(income_keys)]['總價'].sum() - past_df[~past_df['類別'].isin(income_keys)]['總價'].sum()
            else:
                filter_dash_df = dash_year_df[dash_year_df['月份'] == dash_sel_month].copy()
                dash_title = f"{dash_sel_month}"
                past_df = dash_df[dash_df['月份'] < dash_sel_month]
                if not past_df.empty:
                    prev_balance = past_df[past_df['類別'].isin(income_keys)]['總價'].sum() - past_df[~past_df['類別'].isin(income_keys)]['總價'].sum()
        
        # 使用動態 income_keys 計算本期收入與支出
        income_df = filter_dash_df[filter_dash_df['類別'].isin(income_keys)]
        expense_df = filter_dash_df[~filter_dash_df['類別'].isin(income_keys)]
        in_total = income_df['總價'].sum()
        out_total = expense_df['總價'].sum()
        
        current_balance = prev_balance + in_total - out_total
        
        st.markdown(f"### 📊 {dash_title} 財務概況")
        
        i1, i2, i3 = st.columns(3)
        i1.metric("前期結餘", f"${prev_balance:,.0f}")
        i2.metric("本期入帳", f"${in_total:,.0f}")
        i3.metric("本期支出", f"${out_total:,.0f}")
        
        st.divider()
        st.metric("💰 專案目前結餘", f"${current_balance:,.0f}")
        
        st.divider()
        st.subheader("支出結構分析")
        col_chart, col_table = st.columns([1.5, 1])
        
        cat_map = {c['key']: c['display'] for c in current_cat_config}
        chart_df = expense_df.groupby('類別')['總價'].sum().reset_index().sort_values('總價', ascending=False)
        chart_df['類別'] = chart_df['類別'].map(cat_map).fillna(chart_df['類別'])
        
        if not chart_df.empty and out_total > 0:
            c = alt.Chart(chart_df).mark_arc(innerRadius=50).encode(
                theta=alt.Theta("總價", stack=True),
                color=alt.Color("類別", title="類別"),
                tooltip=["類別", alt.Tooltip("總價", format="$,.0f")]
            )
            with col_chart: st.altair_chart(c, use_container_width=True)
            
            chart_df['佔比'] = (chart_df['總價'] / out_total * 100).map('{:.1f}%'.format)
            chart_df['金額'] = chart_df['總價'].map('${:,.0f}'.format)
            show_df = chart_df[['類別', '金額', '佔比']]
            with col_table: st.dataframe(show_df, use_container_width=True, hide_index=True)
        else:
            st.info("該期間目前無支出資料。")

        st.divider()
        st.subheader("📄 產出財務報表 (PDF / Excel)")
        c_rpt_y, c_rpt_m = st.columns(2)
        rpt_years = sorted(dash_df['Year'].unique().tolist(), reverse=True)
        with c_rpt_y: rpt_sel_year = st.selectbox("報表年份", rpt_years, key="rpt_y")
        rpt_data_y = dash_df[dash_df['Year'] == rpt_sel_year]
        rpt_months = sorted(rpt_data_y['月份'].unique().tolist(), reverse=True)
        with c_rpt_m: rpt_sel_month = st.selectbox("報表月份", ["整年度"] + rpt_months, key="rpt_m")
        
        rpt_df = rpt_data_y.copy()
        rpt_prev_balance = 0
        if rpt_sel_month != "整年度":
            rpt_df = rpt_df[rpt_df['月份'] == rpt_sel_month]
            rpt_past_df = dash_df[dash_df['月份'] < rpt_sel_month]
        else:
            rpt_past_df = dash_df[dash_df['Year'] < rpt_sel_year]
            
        if not rpt_past_df.empty:
            rpt_prev_balance = rpt_past_df[rpt_past_df['類別'].isin(income_keys)]['總價'].sum() - rpt_past_df[~rpt_past_df['類別'].isin(income_keys)]['總價'].sum()
        
        col_btn_pdf, col_btn_xls, _ = st.columns([1, 1, 2])
        with col_btn_pdf:
            if st.button("📥 產生 PDF 報表", use_container_width=True):
                pdf_data = generate_pdf_report(rpt_df, global_project, rpt_sel_year, rpt_sel_month, rpt_prev_balance, current_cat_config)
                if pdf_data:
                    file_name = f"財務報表_{global_project}_{rpt_sel_year}_{rpt_sel_month}.pdf"
                    st.download_button("👉 點此下載 PDF 檔案", data=pdf_data, file_name=file_name, mime="application/pdf", use_container_width=True)
        with col_btn_xls:
            if HAS_EXCEL_LIB:
                excel_data = generate_excel_report(rpt_df, global_project, rpt_sel_year, rpt_sel_month, rpt_prev_balance, current_cat_config)
                if excel_data:
                    xls_name = f"財務報表_{global_project}_{rpt_sel_year}_{rpt_sel_month}.xlsx"
                    st.download_button("📊 直接下載 Excel 報表", data=excel_data, file_name=xls_name, mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
            else:
                st.caption("未安裝 openpyxl，無法匯出 Excel")

# --- Tab 4: 設定與管理 (修復新增專案崩潰 Bug + 安全備份還原合併機制) ---
with tab_settings:
    st.header("⚙️ 設定與管理")
    
    st.markdown("### 一、專案管理")
    with st.expander("1. 資料備份與還原 (ZIP/CSV) - 安全新增，保留原帳目", expanded=False):
        backup_target = st.selectbox("備份對象", ["所有專案 (完整系統)", global_project])
        st.download_button(
            f"📦 下載備份 ({backup_target})",
            create_zip_backup(target_project=backup_target),
            file_name=f"backup_{backup_target}_{datetime.now().strftime('%Y%m%d')}.zip",
            mime="application/zip"
        )
        uploaded_file=st.file_uploader('安全匯入 ZIP / CSV（僅新增缺少的帳目，既有資料及設定不覆蓋）',type=['csv','zip'])
        if uploaded_file:
            try:
                raw=uploaded_file.getvalue()
                if zipfile.is_zipfile(io.BytesIO(raw)):
                    with zipfile.ZipFile(io.BytesIO(raw)) as z:
                        if z.getinfo('finance_data.csv').file_size>5000000: raise ValueError()
                        raw=z.read('finance_data.csv')
                import csv
                imported=list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
                additions={}
                for obj in imported:
                    r=[obj[c] for c in L.FIELDS]
                    r[5:8]=[float(x) for x in r[5:8]]
                    if r[2] not in [c['key'] for c in settings['cat_config'].get(r[1],[])]: raise ValueError()
                    if r[7]<=0 or not r[3]: raise ValueError()
                    if obj.get('帳目ID') in all_rows or L.duplicate(snap['rows']+list(additions.values()),r): continue
                    k=L.uid()
                    additions[k]=r+[k,'']
                st.info(f'待新增 {len(additions)} 筆 ｜ 已存在或疑似重複 {len(imported)-len(additions)} 筆')
                if additions:
                    st.dataframe(pd.DataFrame(additions.values(),columns=L.HEADER)[L.FIELDS])
                    if st.button('確認匯入上列資料',key=L.digest(imported)):
                        save(additions,'匯入')
                        st.rerun()
            except Exception: st.error('匯入格式、專案或分類不符，請檢查備份。')



    with st.expander("2. 專案管理 (新增/匯入/改名/刪除)", expanded=True):
        c1, c2 = st.columns(2)
        with c1:
            st.subheader("新增與改名")
            with st.form(key="form_add_project", clear_on_submit=True):
                new_proj = st.text_input("新增專案名稱")
                sub_add_proj = st.form_submit_button("➕ 新增專案")
                if sub_add_proj:
                    new_proj = new_proj.strip()
                    if new_proj and new_proj not in settings["projects"]:
                        settings["projects"].append(new_proj)
                        # 關鍵修復：使用 DEFAULT_CAT_CONFIG 初始化，徹底解決原本 iterating dict keys 導致的 TypeError 崩潰
                        settings["cat_config"][new_proj] = copy.deepcopy(DEFAULT_CAT_CONFIG)
                        settings["items"][new_proj] = {c["key"]: [] for c in DEFAULT_CAT_CONFIG}
                        settings["locations"][new_proj] = {c["key"]: [] for c in DEFAULT_CAT_CONFIG}
                        settings["item_details"][new_proj] = {}
                        save_settings(settings)
                        st.session_state.global_project = new_proj
                        st.success(f"已新增專案：{new_proj}")
                        time.sleep(0.8)
                        st.rerun()
                    elif new_proj in settings["projects"]:
                        st.warning("此專案名稱已存在！")
            st.divider()
            with st.form(key="form_ren_project"):
                rename_proj = st.text_input("修改目前專案名稱", value=global_project)
                sub_ren_proj = st.form_submit_button("✏️ 確認改名")
                if sub_ren_proj:
                    rename_proj = rename_proj.strip()
                    if rename_proj and rename_proj != global_project:
                        if rename_proj in settings["projects"]:
                            st.error("目標專案名稱已存在，請換一個名稱！")
                        else:
                            settings["projects"] = [rename_proj if p == global_project else p for p in settings["projects"]]
                            settings["items"][rename_proj] = settings["items"].pop(global_project, {})
                            settings["locations"][rename_proj] = settings["locations"].pop(global_project, {})
                            settings["cat_config"][rename_proj] = settings["cat_config"].pop(global_project, copy.deepcopy(DEFAULT_CAT_CONFIG))
                            if global_project in settings.get("item_details", {}):
                                settings["item_details"][rename_proj] = settings["item_details"].pop(global_project, {})
                            save_settings(settings)

                            st.session_state.global_project = rename_proj
                            st.success(f"專案已改名為：{rename_proj}")
                            time.sleep(0.8)
                            st.rerun()
        with c2:
            st.subheader("匯入與刪除")
            other_projects = [p for p in settings["projects"] if p != global_project]
            if other_projects:
                source_proj = st.selectbox("📥 從其他專案匯入設定", other_projects)
                if "import_confirm" not in st.session_state: st.session_state.import_confirm = False
                if not st.session_state.import_confirm:
                    if st.button("匯入設定"): st.session_state.import_confirm = True; st.rerun()
                else:
                    st.warning(f"確定要從 {source_proj} 匯入選單項目(含預設單價)到 {global_project} 嗎？")
                    iy, in_ = st.columns(2)
                    with iy:
                        if st.button("✔️ 確認匯入"):
                            source_items = settings["items"].get(source_proj, {})
                            target_items = settings["items"].setdefault(global_project, {})
                            source_locs = settings["locations"].get(source_proj, {})
                            target_locs = settings["locations"].setdefault(global_project, {})
                            source_details = settings.get("item_details", {}).get(source_proj, {})
                            target_details = settings.setdefault("item_details", {}).setdefault(global_project, {})
                            
                            for cat, items in source_items.items():
                                if cat not in target_items: target_items[cat] = []
                                for item in items:
                                    if item not in target_items[cat]: target_items[cat].append(item)
                            for cat, locs in source_locs.items():
                                if cat not in target_locs: target_locs[cat] = []
                                for loc in locs:
                                    if loc not in target_locs[cat]: target_locs[cat].append(loc)
                            for item_k, det_v in source_details.items():
                                if item_k not in target_details:
                                    target_details[item_k] = copy.deepcopy(det_v)
                            save_settings(settings)
                            st.success("匯入完成！")
                            st.session_state.import_confirm = False
                            time.sleep(0.8)
                            st.rerun()
                    with in_:
                        if st.button("❌ 取消匯入"): st.session_state.import_confirm = False; st.rerun()
            st.divider()
            st.info(f"正在管理專案：{global_project}")
            if "del_proj_confirm" not in st.session_state: st.session_state.del_proj_confirm = False
            if not st.session_state.del_proj_confirm:
                if st.button("🗑️ 刪除此專案"):
                    if len(settings["projects"]) <= 1: st.error("這是最後一個專案，無法刪除！")
                    else: st.session_state.del_proj_confirm = True; st.rerun()
            else:
                st.warning(f"⚠️ 確定要刪除「{global_project}」及其收支紀錄嗎？仍有帳目時會阻止刪除。")
                col_y, col_n = st.columns(2)
                with col_y:
                    if st.button("✔️ 是，刪除"):
                        settings["projects"].remove(global_project)
                        settings["items"].pop(global_project, None)
                        settings["locations"].pop(global_project, None)
                        settings["cat_config"].pop(global_project, None)
                        settings.get("item_details", {}).pop(global_project, None)
                        save_settings(settings)

                        st.session_state.global_project = settings["projects"][0]
                        st.session_state.del_proj_confirm = False
                        st.success("專案已刪除")
                        time.sleep(0.8)
                        st.rerun()
                with col_n:
                    if st.button("❌ 否，取消"): st.session_state.del_proj_confirm = False; st.rerun()

    st.divider()
    st.markdown("### 二、大項管理")
    with st.expander("0. 匯入其他專案選單 (合併大項、細項與地點)", expanded=True):
        st.info("此功能可將其他專案的大項結構、細項選單、預設單價與地點複製到目前專案。")
        other_projects = [p for p in settings["projects"] if p != global_project]
        if other_projects:
            source_proj = st.selectbox("📥 選擇來源專案", other_projects, key="menu_imp_src")
            if "menu_import_confirm" not in st.session_state: st.session_state.menu_import_confirm = False
            if not st.session_state.menu_import_confirm:
                if st.button("匯入選單"): st.session_state.menu_import_confirm = True; st.rerun()
            else:
                st.warning(f"⚠️ 確定要從【{source_proj}】複製選單到【{global_project}】嗎？這將合併現有項目。")
                iy, in_ = st.columns(2)
                with iy:
                    if st.button("✔️ 確認匯入", key="btn_confirm_menu_imp"):
                        settings["cat_config"][global_project] = copy.deepcopy(settings["cat_config"][source_proj])
                        source_items = settings["items"].get(source_proj, {})
                        target_items = settings["items"].setdefault(global_project, {})
                        source_locs = settings["locations"].get(source_proj, {})
                        target_locs = settings["locations"].setdefault(global_project, {})
                        source_details = settings.get("item_details", {}).get(source_proj, {})
                        target_details = settings.setdefault("item_details", {}).setdefault(global_project, {})
                        
                        for cat, items in source_items.items():
                            if cat not in target_items: target_items[cat] = []
                            for item in items:
                                if item not in target_items[cat]: target_items[cat].append(item)
                        for cat, locs in source_locs.items():
                            if cat not in target_locs: target_locs[cat] = []
                            for loc in locs:
                                if loc not in target_locs[cat]: target_locs[cat].append(loc)
                        for item_k, det_v in source_details.items():
                            if item_k not in target_details:
                                target_details[item_k] = copy.deepcopy(det_v)
                        save_settings(settings)
                        st.success("選單匯入成功！")
                        st.session_state.menu_import_confirm = False
                        time.sleep(0.8)
                        st.rerun()
                with in_:
                    if st.button("❌ 取消", key="btn_cancel_menu_imp"): st.session_state.menu_import_confirm = False; st.rerun()
        else:
            st.warning("目前只有一個專案，無法執行匯入。")

    with st.expander("1. 增加紀錄項目 (大項)", expanded=False):
        st.subheader("➕ 新增管理項目")
        with st.form(key="form_add_cat", clear_on_submit=True):
            nc1, nc2, nc3 = st.columns([2, 1, 1])
            with nc1: new_cat_name = st.text_input("區塊名稱 (例：08. 人事費)")
            with nc2: new_cat_type = st.selectbox("類型", ["expense", "income"], format_func=lambda x: "支出" if x=="expense" else "收入")
            with nc3: 
                st.write("")
                sub_add_cat = st.form_submit_button("新增")
                if sub_add_cat:
                    new_cat_name = new_cat_name.strip()
                    if new_cat_name:
                        new_key = new_cat_name
                        if any(c['key'] == new_key for c in current_cat_config):
                            st.error("名稱重複！")
                        else:
                            current_cat_config.append({"key": new_key, "display": new_cat_name, "type": new_cat_type})
                            settings["cat_config"][global_project] = current_cat_config
                            if new_key not in settings["items"][global_project]:
                                settings["items"][global_project][new_key] = []
                            if new_key not in settings["locations"][global_project]:
                                settings["locations"][global_project][new_key] = []
                            save_settings(settings)
                            st.success("已新增")
                            time.sleep(0.5)
                            st.rerun()

    with st.expander("2. 記錄項目管理 (修改標題/刪除)", expanded=False):
        st.info(f"此處修改將套用於目前專案【{global_project}】。")
        for idx, cat in enumerate(current_cat_config):
            c_label, c_input, c_btn, c_del = st.columns([2, 3, 1, 1])
            with c_label: st.text(f"原標題: {cat['display']}")
            with c_input: new_display = st.text_input(f"新名稱 {idx}", value=cat["display"], label_visibility="collapsed", key=f"cat_ren_{idx}")
            with c_btn:
                if new_display != cat["display"]:
                    if st.button("更新", key=f"btn_upd_cat_{idx}"):
                        current_cat_config[idx]["display"] = new_display
                        settings["cat_config"][global_project] = current_cat_config
                        save_settings(settings)
                        st.success("標題已更新")
                        time.sleep(0.5)
                        st.rerun()
            with c_del:
                del_cat_key = f"del_cat_{idx}_confirm"
                if del_cat_key not in st.session_state: st.session_state[del_cat_key] = False
                if not st.session_state[del_cat_key]:
                    if st.button("刪除", key=f"btn_del_cat_{idx}"): st.session_state[del_cat_key] = True; st.rerun()
                else:
                    if st.button("✔️", key=f"yes_cat_{idx}"):
                        if len(current_cat_config)<=1: st.error("請至少保留一個分類"); st.stop()
                        current_cat_config.pop(idx)
                        settings["cat_config"][global_project] = current_cat_config
                        save_settings(settings)
                        st.session_state[del_cat_key] = False
                        st.rerun()
                    if st.button("❌", key=f"no_cat_{idx}"): st.session_state[del_cat_key] = False; st.rerun()

    with st.expander("3. 細項選單管理 (設定常用細項、預設單價、單位與地點)", expanded=True):
        target_cat = st.selectbox("選擇要管理的大項", [c["display"] for c in current_cat_config])
        cat_key = next(c["key"] for c in current_cat_config if c["display"] == target_cat)
        cat_type = next(c["type"] for c in current_cat_config if c["display"] == target_cat)
        
        if global_project not in settings["items"]: settings["items"][global_project] = {c["key"]: [] for c in current_cat_config}
        if cat_key not in settings["items"][global_project]: settings["items"][global_project][cat_key] = []
        if global_project not in settings["locations"]: settings["locations"][global_project] = {c["key"]: [] for c in current_cat_config}
        if cat_key not in settings["locations"][global_project]: settings["locations"][global_project][cat_key] = []
        if global_project not in settings.get("item_details", {}): settings.setdefault("item_details", {})[global_project] = {}

        if cat_type == "income":
            manage_mode_display = "💰 入帳項目 (Items)"; list_type = "item"
            current_list = settings["items"][global_project][cat_key]
            placeholder_txt = "輸入入帳來源 (如: 零用金撥款)"; st.markdown(f"**管理【{target_cat}】的入帳來源**")
        else:
            mode_sel = st.radio("選擇要管理的清單", ["📦 購買內容 (Items)", "📍 購買地點 (Locations)"], horizontal=True)
            if "內容" in mode_sel:
                manage_mode_display = mode_sel; list_type = "item"
                current_list = settings["items"][global_project][cat_key]; placeholder_txt = "輸入細項名稱 (如: 水泥、砂石)"
            else:
                manage_mode_display = mode_sel; list_type = "location"
                current_list = settings["locations"][global_project][cat_key]; placeholder_txt = "輸入地點名稱 (如: 五金行、加油站)"
            st.markdown(f"在【{target_cat}】中新增 **{manage_mode_display.split()[1]}**")
        
        with st.form(key=f"form_add_item_{list_type}", clear_on_submit=True):
            c_add1, c_add2 = st.columns([4, 1])
            with c_add1: new_item = st.text_input(placeholder_txt, key=f"new_{list_type}_input", label_visibility="collapsed")
            with c_add2:
                sub_add_item = st.form_submit_button("➕ 加入")
                if sub_add_item:
                    new_item = new_item.strip()
                    if new_item and new_item not in current_list:
                        if list_type == "item":
                            settings["items"][global_project][cat_key].append(new_item)
                            settings["item_details"][global_project][new_item] = {"price": 0, "unit": "式"}
                        else:
                            settings["locations"][global_project][cat_key].append(new_item)
                        save_settings(settings)
                        st.success("已加入")
                        st.rerun()
        
        if current_list:
            st.markdown(f"#### 管理現有 {manage_mode_display.split()[1]}")
            
            if list_type == "item":
                h1, h2, h3, h4, h5 = st.columns([2, 1.5, 1, 0.5, 0.5])
                h1.markdown("**項目名稱**"); h2.markdown("**預設單價**"); h3.markdown("**單位**")
                
                for i, it in enumerate(current_list):
                    ic1, ic2, ic3, ic4, ic5 = st.columns([2, 1.5, 1, 0.5, 0.5])
                    curr_detail = settings["item_details"][global_project].get(it, {"price": 0, "unit": "式"})
                    
                    with ic1: rn = st.text_input("N", it, key=f"item_rn_{cat_key}_{i}", label_visibility="collapsed")
                    with ic2: rp = st.number_input("P", value=float(curr_detail.get("price", 0)), step=1.0, key=f"item_rp_{cat_key}_{i}", label_visibility="collapsed")
                    with ic3: ru = st.text_input("U", value=curr_detail.get("unit", "式"), key=f"item_ru_{cat_key}_{i}", label_visibility="collapsed")
                    
                    with ic4:
                        if st.button("💾", key=f"item_sv_{cat_key}_{i}"):
                            rn = rn.strip()
                            if rn != it:
                                settings["items"][global_project][cat_key][i] = rn
                                if not df.empty:
                                    mask = (df['專案'] == global_project) & (df['類別'] == cat_key) & (df['項目內容'] == it)
                                    df.loc[mask, '項目內容'] = rn
                                settings["item_details"][global_project].pop(it, None)
                            settings["item_details"][global_project][rn] = {"price": rp, "unit": ru}
                            save_settings(settings)
                            st.toast("已更新")
                            time.sleep(0.5)
                            st.rerun()
                    with ic5:
                        del_sub_key = f"del_item_confirm_{cat_key}_{i}_{list_type}"
                        if del_sub_key not in st.session_state: st.session_state[del_sub_key] = False
                        if not st.session_state[del_sub_key]:
                            if st.button("🗑️", key=f"item_rm_{cat_key}_{i}"): st.session_state[del_sub_key] = True; st.rerun()
                        else:
                            if st.button("✔️", key=f"item_yes_{cat_key}_{i}"):
                                settings["items"][global_project][cat_key].remove(it)
                                settings["item_details"][global_project].pop(it, None)
                                save_settings(settings)
                                st.session_state[del_sub_key] = False
                                st.rerun()
                            if st.button("❌", key=f"item_no_{cat_key}_{i}"): st.session_state[del_sub_key] = False; st.rerun()
            else:
                h1, h2, h3, h4 = st.columns([2, 3, 1, 1])
                h1.markdown("**原名稱**"); h2.markdown("**改名**"); h3.markdown("**存**"); h4.markdown("**刪**")
                for i, item in enumerate(current_list):
                    ic1, ic2, ic3, ic4 = st.columns([2, 3, 1, 1])
                    with ic1: st.text(item)
                    with ic2: ren_item = st.text_input("改名", value=item, key=f"ren_{cat_key}_{list_type}_{i}", label_visibility="collapsed")
                    with ic3:
                        if ren_item.strip() != item:
                            if st.button("💾", key=f"save_{cat_key}_{list_type}_{i}"):
                                ren_item = ren_item.strip()
                                settings["locations"][global_project][cat_key][i] = ren_item
                                if not df.empty:
                                    mask = (df['專案'] == global_project) & (df['類別'] == cat_key) & (df['購買地點'] == item)
                                    df.loc[mask, '購買地點'] = ren_item
                                save_settings(settings)
                                st.toast("名稱已更新")
                                time.sleep(0.5)
                                st.rerun()
                        else:
                            st.button("💾", key=f"save_{cat_key}_{list_type}_{i}", disabled=True)
                    with ic4:
                        del_sub_key = f"del_{cat_key}_{list_type}_{i}_confirm"
                        if del_sub_key not in st.session_state: st.session_state[del_sub_key] = False
                        if not st.session_state[del_sub_key]:
                            if st.button("🗑️", key=f"del_{cat_key}_{list_type}_{i}"): st.session_state[del_sub_key] = True; st.rerun()
                        else:
                            if st.button("✔️", key=f"yes_{cat_key}_{list_type}_{i}"):
                                settings["locations"][global_project][cat_key].remove(item)
                                save_settings(settings)
                                st.session_state[del_sub_key] = False
                                st.rerun()
                            if st.button("❌", key=f"no_{cat_key}_{list_type}_{i}"): st.session_state[del_sub_key] = False; st.rerun()
        else:
            st.info(f"此類別目前沒有設定常用{manage_mode_display.split()[1]}。")
with protect:
    st.subheader('帳本保護')
    st.caption('每次異動會保留操作前快照。回收紀錄至少保留 90 天，不自動永久刪除。')
    if st.button('建立雲端快照',disabled=not ss.online):
        save({},'備份')
        st.rerun()
    if home:
        st.write('待同步的本機紀錄')
        if not pending: st.caption('沒有待同步資料')
        for row in pending:
            token=row[13]
            st.write(f'{row[0]} ｜ {row[1]} ｜ {row[3]} ｜ {row[7]:,.2f}')
            if token in all_rows:
                if all_rows[token]!=row: st.error('識別碼相同但內容不同，請人工核對。'); continue
                st.success('雲端已有相同紀錄，可移至已處理。')
            reason=L.duplicate(active,row)
            if reason and token not in all_rows:
                if not st.checkbox(reason+'，仍要補傳',key='dupe'+token): continue
            if row[2] not in [c['key'] for c in settings['cat_config'].get(row[1],[])]:
                st.warning('專案或分類已變更，請先確認。'); continue
            if st.button('確認同步' if token not in all_rows else '標為已處理',key='send'+token,disabled=not ss.online):
                if token not in all_rows: save({token:row},'同步')
                (home/'sent').mkdir(exist_ok=True)
                (home/'pending'/(token+'.json')).replace(home/'sent'/(token+'.json'))
                st.rerun()
    st.subheader('回收筒')
    trash=[r for r in snap['rows'] if r[14]]
    if not trash: st.caption('目前沒有回收紀錄')
    for r in trash:
        st.text(f'{r[0]} ｜ {r[1]} ｜ {r[3]} ｜ {r[7]} 元 ｜ 回收於 {r[14][:10]}')
        if st.button('復原這筆',key='recover'+r[13],disabled=not ss.online):
            if r[2] not in [c['key'] for c in settings['cat_config'].get(r[1],[])]:
                st.error('請先復原專案及分類。')
            else:
                save({r[13]:r[:14]+['']},'復原')
                st.rerun()
with audit:
    st.caption('時間採台灣時間。來源為裝置類型與工作階段代碼，未驗證人員身分。')
    if st.button('讀取操作紀錄',disabled=not ss.online):
        try: ss.history=book().worksheet(L.LOG).get('A2:D')
        except Exception: st.error('紀錄讀取失敗，請重新連線。')
    if ss.get('history'):
        st.dataframe(pd.DataFrame([L.pad(r,4) for r in ss.history[::-1]],columns=['時間','來源','操作','摘要']),hide_index=True,use_container_width=True)
        choice=st.selectbox('操作前完整快照',list(range(len(ss.history)-1,-1,-1)),format_func=lambda i: ss.history[i][0]+' '+ss.history[i][2])
        if home and st.button('核對並準備下載',disabled=not ss.online):
            hist=book().worksheet(L.LOG).row_values(choice+2)
            prior_snap=L.unpack(''.join(hist[5:]))
            if L.digest(prior_snap)==hist[4]:
                st.download_button('下載已核對快照',L.dumps(prior_snap),file_name='snapshot-'+str(choice)+'.json')
            else: st.error('快照驗證失敗')


