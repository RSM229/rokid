import re, glob, os
from collections import defaultdict, Counter
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.drawing.image import Image as XLImage

root = os.path.dirname(os.path.abspath(__file__))
logs = sorted(glob.glob(os.path.join(root, 'artifacts', 'loop-*')), key=os.path.getmtime)
if not logs:
    raise SystemExit('no loop artifacts')
run_dir = logs[-1]
log_path = os.path.join(run_dir, 'loop.log')
text = open(log_path, encoding='utf-8').read()

route_names = {'A':'巡视','B':'旁站','C':'验收','D':'见证','E':'平行检验','F':'危大','G':'起重机械','H':'隐患','I':'文书'}
variants = {}
for m in re.finditer(r"id: '([A-I]\d+)', text: '([^']*)'", open(os.path.join(root,'routes.cjs'),encoding='utf-8').read()):
    variants[m.group(1)] = m.group(2)

rows = []
for line in text.splitlines():
    m = re.match(r'\[(\d{2}:\d{2}:\d{2})\]\s*([✓✗])\s*([A-I]\d+)\s*第(\d+)轮(?:：(.+))?', line)
    if not m:
        continue
    t, mark, vid, rnd, reason = m.groups()
    rows.append({
        'time': t, 'ok': mark == '✓', 'variant': vid, 'round': int(rnd),
        'route': route_names.get(vid[0], ''), 'text': variants.get(vid, ''), 'reason': (reason or '').strip(),
    })

wb = Workbook()
ws = wb.active
ws.title = '概览'
thin = Side(style='thin', color='FFD0D7E2')
border = Border(left=thin, right=thin, top=thin, bottom=thin)
head_fill = PatternFill('solid', fgColor='FF123A6B')
pass_fill = PatternFill('solid', fgColor='FFE6F4EA')
fail_fill = PatternFill('solid', fgColor='FFFDECEA')

def style_header(row, ws, n):
    for c in range(1, n+1):
        cell = ws.cell(row=row, column=c)
        cell.fill = head_fill
        cell.font = Font(name='微软雅黑', size=10, bold=True, color='FFFFFFFF')
        cell.alignment = Alignment(horizontal='center', vertical='center')
        cell.border = border

ws.merge_cells('A1:F1')
ws['A1'] = '监理通工作台·自动化测试结果'
ws['A1'].font = Font(name='微软雅黑', size=16, bold=True, color='FF123A6B')
ws['A2'] = f'数据来源：{os.path.basename(run_dir)}　记录 {len(rows)} 条　生成时间：2026-11-29 23:15'
ws['A2'].font = Font(name='微软雅黑', size=9, color='FF6B7280')

headers = ['路线', '变体', '话术', '执行次数', '通过', '通过率', '主要失败原因']
for c, h in enumerate(headers, 1):
    ws.cell(row=4, column=c, value=h)
style_header(4, ws, len(headers))
widths = [12, 8, 52, 9, 8, 9, 46]
for c, w in enumerate(widths, 1):
    ws.column_dimensions[get_column_letter(c)].width = w

stats = defaultdict(lambda: {'total':0,'pass':0,'reasons':[]})
for r in rows:
    s = stats[r['variant']]
    s['total'] += 1
    if r['ok']: s['pass'] += 1
    elif r['reason']: s['reasons'].append(r['reason'])

r = 5
for vid in sorted(stats, key=lambda v: (v[0], int(v[1:]))):
    s = stats[vid]
    rate = s['pass'] / s['total'] if s['total'] else 0
    reason = Counter(s['reasons']).most_common(1)[0][0] if s['reasons'] else ''
    for c, v in enumerate([route_names.get(vid[0],''), vid, variants.get(vid,''), s['total'], s['pass'], rate, reason], 1):
        cell = ws.cell(row=r, column=c, value=v)
        cell.border = border
        cell.font = Font(name='微软雅黑', size=9)
        cell.alignment = Alignment(vertical='top', wrap_text=(c in (3,7)), horizontal='center' if c in (2,4,5,6) else 'left')
        if c == 6:
            cell.number_format = '0%'
    ws.cell(row=r, column=6).fill = pass_fill if rate == 1 else (fail_fill if rate == 0 else PatternFill('solid', fgColor='FFFFF4E5'))
    ws.row_dimensions[r].height = 34
    r += 1

# 明细
ws2 = wb.create_sheet('明细')
h2 = ['时间', '路线', '变体', '轮次', '结果', '话术', '失败原因']
for c, h in enumerate(h2, 1):
    ws2.cell(row=1, column=c, value=h)
style_header(1, ws2, len(h2))
for c, w in enumerate([10, 10, 8, 6, 8, 50, 50], 1):
    ws2.column_dimensions[get_column_letter(c)].width = w
for i, rec in enumerate(rows, 2):
    vals = [rec['time'], rec['route'], rec['variant'], rec['round'], '通过' if rec['ok'] else '失败', rec['text'], rec['reason']]
    for c, v in enumerate(vals, 1):
        cell = ws2.cell(row=i, column=c, value=v)
        cell.border = border
        cell.font = Font(name='微软雅黑', size=9)
        cell.alignment = Alignment(vertical='top', wrap_text=(c in (6,7)))
    ws2.cell(row=i, column=5).fill = pass_fill if rec['ok'] else fail_fill
ws2.freeze_panes = 'A2'
ws2.auto_filter.ref = f'A1:G{len(rows)+1}'

# 失败分析
ws3 = wb.create_sheet('失败分析')
h3 = ['失败原因', '次数', '涉及变体']
for c, h in enumerate(h3, 1):
    ws3.cell(row=1, column=c, value=h)
style_header(1, ws3, len(h3))
ws3.column_dimensions['A'].width = 60
ws3.column_dimensions['B'].width = 10
ws3.column_dimensions['C'].width = 40
reasons = defaultdict(list)
for rec in rows:
    if not rec['ok']:
        reasons[rec['reason'] or '（无原因）'].append(rec['variant'])
for i, (reason, vs) in enumerate(sorted(reasons.items(), key=lambda x: -len(x[1])), 2):
    ws3.cell(row=i, column=1, value=reason).font = Font(name='微软雅黑', size=9)
    ws3.cell(row=i, column=2, value=len(vs)).font = Font(name='微软雅黑', size=9, bold=True)
    ws3.cell(row=i, column=3, value='、'.join(sorted(set(vs)))).font = Font(name='微软雅黑', size=9)
    for c in range(1, 4):
        ws3.cell(row=i, column=c).border = border

# 截图
ws4 = wb.create_sheet('截图')
ws4.cell(row=1, column=1, value='失败截图（每个变体最近一张）').font = Font(name='微软雅黑', size=12, bold=True, color='FF123A6B')
imgs = sorted(glob.glob(os.path.join(run_dir, '*.png')))
by_variant = {}
for p in imgs:
    m = re.search(r'-([A-I]\d+)-r\d+-fail\.png$', p)
    if m: by_variant.setdefault(m.group(1), []).append(p)
row = 3
for vid in sorted(by_variant):
    ws4.cell(row=row, column=1, value=vid).font = Font(name='微软雅黑', size=9, bold=True)
    try:
        img = XLImage(by_variant[vid][-1])
        img.width, img.height = 220, 390
        ws4.add_image(img, f'B{row}')
    except Exception:
        pass
    row += 22

out = 'D:/xm/自动化测试结果.xlsx'
wb.save(out)
print('saved', out, len(rows))
