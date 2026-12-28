"""Finance ledger. RAW cells only; receipts are never physically removed."""
import base64, copy, hashlib, json, math, os, uuid, zlib
from datetime import datetime, timedelta, timezone, date
from pathlib import Path
from decimal import Decimal, ROUND_HALF_UP

FIELDS = '日期 專案 類別 項目內容 單位 數量 單價 總價 購買地點 經手人 憑證類型 發票號碼 備註'.split()
HEADER = FIELDS + ['帳目ID','回收時間']
LOG = 'FinanceHistory'
TZ = timezone(timedelta(hours=8))
def now(): return datetime.now(TZ).isoformat(timespec='seconds')
def uid(): return uuid.uuid4().hex
def dumps(x): return json.dumps(x,ensure_ascii=False,separators=(',',':'),allow_nan=False)
def digest(x): return hashlib.sha256(dumps(x).encode()).hexdigest()
def amount(q,p): return float((Decimal(str(q))*Decimal(str(p))).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP))
def packed(x): return base64.b64encode(zlib.compress(dumps(x).encode())).decode()
def unpack(x): return json.loads(zlib.decompress(base64.b64decode(x)))
def pad(r,n): return list(r)+['']*(n-len(r))
def quote(t): return "'"+t.replace("'","''")+"'!"
def validate(s):
    ids=set()
    for r in s['rows']:
        if len(r)!=15 or not r[13] or r[13] in ids: raise ValueError('帳目識別碼缺漏或重複')
        ids.add(r[13])
        date.fromisoformat(str(r[0]))
        if not all(math.isfinite(float(x or 0)) for x in r[5:8]): raise ValueError('金額格式錯誤')
    if not s['settings'].get('projects'): raise ValueError('缺少專案')
    return s

def open_book(creds,readonly=False):
    import gspread
    scopes=['https://www.googleapis.com/auth/'+x+('.readonly' if readonly else '') for x in ['drive','spreadsheets']]
    c=gspread.service_account_from_dict(creds,scopes=scopes)
    if hasattr(c,'set_timeout'): c.set_timeout((6,20))
    books=c.openall('FinanceData')
    if len(books)!=1: raise ValueError('找不到唯一帳本')
    b=books[0]
    if os.getenv('FINANCE_ID') and b.id!=os.environ['FINANCE_ID']: raise ValueError('帳本不符')
    return b

def fetch(b,init=False):
    tabs=b.worksheets()
    names={t.title:t.id for t in tabs}
    first=tabs[0].title
    ranges=[quote(first)+'A:O','Settings!A1']
    if LOG in names: ranges+=[LOG+'!A1']
    vs=b.values_batch_get(ranges,params={'valueRenderOption':'UNFORMATTED_VALUE'})['valueRanges']
    data=vs[0]['values']
    cfg=json.loads(vs[1]['values'][0][0])
    if LOG not in names:
        if data[0]!=FIELDS or any(len(r)>13 for r in data[1:]): raise ValueError('欄位不符')
        if not init: raise ValueError('帳本待升級')
        rows=[pad(r,13)+[uid(),''] for r in data[1:]]
        rev='initial'
    else:
        if data[0]!=HEADER: raise ValueError('表頭不符')
        rows=[pad(r,15) for r in data[1:]]
        rev=vs[2]['values'][0][0]
    return validate(dict(rows=rows,settings=cfg,rev=rev,book=b.id)),names,first

def cell(v):
    kind='numberValue' if isinstance(v,(int,float)) else 'stringValue'
    return {'userEnteredValue':{kind:v}}
def write(sid,i,j,rows):
    return {'updateCells':{'start':{'sheetId':sid,'rowIndex':i,'columnIndex':j},'rows':[{'values':[cell(x) for x in r]} for r in rows],'fields':'userEnteredValue'}}
def append(sid,r):
    return {'appendCells':{'sheetId':sid,'rows':[{'values':[cell(v) for v in r]}],'fields':'userEnteredValue'}}
def archive(s,op,who,delta):
    blob=packed(s)
    return [now(),who,op,delta,digest(s)]+[blob[i:i+39000] for i in range(0,len(blob),39000)]
def migrate(b,expected):
    s,names,first=fetch(b,True)
    if s['rev']!='initial': return s
    if expected!=[r[:13] for r in s['rows']]: raise ValueError('原帳本有變動')
    lid=uuid.uuid4().int%2000000000+1
    rev=uid()
    req=[{'addSheet':{'properties':{'sheetId':lid,'title':LOG,'hidden':True,'gridProperties':{'rowCount':100,'columnCount':26}}}},
         write(names[first],0,13,[HEADER[13:]]+[r[13:] for r in s['rows']]),
         write(lid,0,0,[[rev,'操作來源','操作','摘要','校驗碼','備份'],archive(s,'升級','維護',str(len(s['rows']))+' 筆')])]
    b.batch_update({'requests':req})
    s['rev']=rev
    actual=fetch(b)[0]
    if actual!=s: raise RuntimeError('升級核對失敗')
    return actual

class Conflict(Exception): pass
def duplicate(rows,row):
    for r in rows:
        if r[14]: continue
        inv=str(row[11]).replace(' ','').upper()
        if inv and inv==str(r[11]).replace(' ','').upper(): return '相同發票號碼'
        if row[:4]==r[:4] and float(row[7])==float(r[7]): return '同日、同專案、同類別、同項目及金額'
    return ''

def commit(b,old,changes,settings,op,who):
    current,names,first=fetch(b)
    if old!=current: raise Conflict('雲端已有其他變更，請重新同步')
    result=copy.deepcopy(old)
    rows=result['rows']
    index={r[13]:i for i,r in enumerate(rows)}
    sid=names[first]
    lid=names[LOG]
    # Each previous revision can be claimed only once in an atomic Sheets batch.
    req=[{'addNamedRange':{'namedRange':{'name':'FinanceTxn_'+old['rev'],'range':{'sheetId':lid,'startRowIndex':0,'endRowIndex':1,'startColumnIndex':0,'endColumnIndex':1}}}}]
    notes=[]
    for k,row in changes.items():
        if row[13]!=k: raise ValueError('識別碼錯誤')
        if k in index:
            i=index[k]
            orig=rows[i]
            if row==orig: continue
            if row[14]!=orig[14] and row[:13]!=orig[:13]: raise ValueError('回收只可改變狀態')
            for col,(a,v) in enumerate(zip(orig,row)):
                if a!=v:
                    req.append(write(sid,i+1,col,[[v]]))
                    notes.append(f'{k[:8]} {HEADER[col]} {a} → {v}')
            rows[i]=row
        else:
            if row[14] or op not in ('新增','同步','匯入'): raise ValueError('未知帳目')
            rows.append(row)
            req.append(append(sid,row))
            notes.append(f'{k[:8]} {row[0]} {row[3]} {row[7]}')
    if settings is not None and settings!=old['settings']:
        result['settings']=settings
        req.append(write(names['Settings'],0,0,[[dumps(settings)]]))
        notes.append('設定異動')
    validate(result)
    if not notes and op!='備份': return current
    result['rev']=uid()
    req+=[write(lid,0,0,[[result['rev']]]),append(lid,archive(old,op,who,'；'.join(notes)[:3000]))]
    b.batch_update({'requests':req})
    actual=fetch(b)[0]
    if actual!=result: raise Conflict('寫入後資料有變動，請同步確認，勿重複送出')
    return actual

def atomic(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(uid()+'.tmp')
    tmp.write_text(dumps({'hash':digest(data),'data':data}),encoding='utf8')
    if read(tmp)!=data: raise IOError('備份驗證失敗')
    os.replace(tmp,path)
def read(path):
    obj=json.loads(path.read_text(encoding='utf8'))
    if digest(obj['data'])!=obj['hash']: raise ValueError('校驗失敗')
    return obj['data']
def snapshot(root,s):
    validate(s)
    if s['book']!=os.environ.get('FINANCE_ID',s['book']): raise ValueError('帳本不符')
    today=datetime.now(TZ)
    for folder,fmt,limit in [('daily','%Y-%m-%d',30),('weekly','%G-W%V',12),('monthly','%Y-%m',None)]:
        dest=root/folder/(today.strftime(fmt)+'.json')
        if not dest.exists(): atomic(dest,s)
        if limit:
            for old in sorted(dest.parent.glob('*.json'),reverse=True)[limit:]:
                if old.stem[:4].isdigit() and read(old).get('book')==s['book']: old.unlink()
    atomic(root/'latest.json',s)

