"""DOCX 单元格/段落底层填充工具。

从 form_renderer.py 下沉；form_renderer 与 municipal_fillers 共用，
避免两个 service 双向依赖。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Iterable

from docx import Document as DocxDocument
from docx.oxml.ns import qn
from docx.table import _Cell, Table
from docx.text.paragraph import Paragraph


def _cell_text(cell: _Cell) -> str:
    return cell.text.replace("\t", " ").replace("\n", "").strip()


def _apply_run_font(run: Any, font_name: str, font_size: Any = None) -> None:
    """显式设置 run 字体（ascii/hAnsi/eastAsia + 字号）；eastAsia 需手动设 rFonts。"""
    try:
        run.font.name = font_name
        if font_size is not None:
            run.font.size = font_size
        rpr = run._element.get_or_add_rPr()
        rfonts = rpr.find(qn("w:rFonts"))
        if rfonts is None:
            rfonts = rpr.makeelement(qn("w:rFonts"), {})
            rpr.append(rfonts)
        rfonts.set(qn("w:eastAsia"), font_name)
    except Exception:  # noqa: BLE001
        pass


def _set_cell_text(cell: _Cell, text: str, font_name: str | None = None, font_size: Any = None) -> None:
    """清空单元格（保留首段）后写入文本；多行文本按段落展开。

    font_name/font_size 传入时对写入的所有 run 显式设置字体（如官方样表的宋体 10pt），
    避免新 run 无 rPr 回退到文档默认字体导致与标签格式不一致。
    """
    # 分点内容「1. …；2. …」一律拆成多行（含历史旧数据），避免挤成一段
    text = re.sub(r"；(?=\s*\d+[.、])", "\n", str(text or ""))
    lines = [ln for ln in text.split("\n")]
    first = cell.paragraphs[0]
    # 删除首段之后的所有段落
    for p in cell.paragraphs[1:]:
        p._element.getparent().remove(p._element)
    # 清空首段所有 run
    for r in list(first.runs):
        r._element.getparent().remove(r._element)
    if lines:
        first.text = lines[0]
        for ln in lines[1:]:
            p = cell.add_paragraph(ln)
            _copy_font(first, p)
    # 若源内容本身是空行（如空字符串），保留一个可见占位以避免空段影响布局
    if not lines or lines == [""]:
        first.text = ""
    if font_name:
        for para in cell.paragraphs:
            for run in para.runs:
                _apply_run_font(run, font_name, font_size)


def _copy_font(src: Paragraph, dst: Paragraph) -> None:
    """把 src 段落的字体拷贝到 dst（新建段落时保持统一字号）。"""
    try:
        if src.runs:
            src_font = src.runs[0].font
            for run in dst.runs:
                try:
                    if src_font.size:
                        run.font.size = src_font.size
                    if src_font.name:
                        run.font.name = src_font.name
                except Exception:
                    pass
    except Exception:
        pass


def _find_label_cell(table: Table, label: str) -> _Cell | None:
    """在表格中按标签文字找单元格（模糊匹配：忽略空白）。

    先精确匹配（归一化后相等），再退化为“以标签开头”。
    """
    norm = re.sub(r"\s+", "", label)
    for row in table.rows:
        seen: set[int] = set()
        for cell in row.cells:
            key = id(cell._tc)
            if key in seen:
                continue
            seen.add(key)
            text = _cell_text(cell)
            compact = re.sub(r"\s+", "", text)
            if compact == norm:
                return cell
    for row in table.rows:
        seen = set()
        for cell in row.cells:
            key = id(cell._tc)
            if key in seen:
                continue
            seen.add(key)
            text = _cell_text(cell)
            compact = re.sub(r"\s+", "", text)
            if compact.startswith(norm):
                return cell
    return None


def _same_cell(a: _Cell, b: _Cell) -> bool:
    return id(a._tc) == id(b._tc)


def _right_neighbor(table: Table, cell: _Cell) -> _Cell | None:
    """向右找第一个不同 tc 的兄弟单元格（合并单元格的后续网格列）。"""
    for row in table.rows:
        cells = row.cells
        for i, c in enumerate(cells):
            if _same_cell(c, cell):
                # 同一行中该 tc 之后首个不同 tc 的 cell
                for j in range(i + 1, len(cells)):
                    if not _same_cell(cells[j], cell):
                        return cells[j]
                return None
    return None


def _append_after_label(cell: _Cell, label: str, text: str) -> bool:
    """在含 label 的段落后插入正文（每行一段）。

    内容大单元格通常是「标签：…\n空行…\n签名行」结构，正文必须紧跟标签段
    插入，而不是追加到单元格末尾（末尾一般是签名/日期）。
    """
    text = str(text).strip()
    if not text:
        return False
    paras = cell.paragraphs
    anchor_idx = None
    for idx, p in enumerate(paras):
        if label in p.text:
            anchor_idx = idx
            break
    if anchor_idx is not None:
        # 在锚点段之后插入：等价于向“锚点下一段”连续 insert_paragraph_before
        anchor = paras[anchor_idx]
        insert_before = paras[anchor_idx + 1] if anchor_idx + 1 < len(paras) else None
        for ln in text.split("\n"):
            if not ln.strip():
                continue
            if insert_before is not None:
                new_p = insert_before.insert_paragraph_before(ln)
            else:
                new_p = cell.add_paragraph(ln)
                _copy_font(anchor, new_p)
        return True
    # 标签段没找到：退化为在末尾追加
    for ln in text.split("\n"):
        if not ln.strip():
            continue
        p = cell.add_paragraph(ln)
        if paras:
            _copy_font(paras[0], p)
    return False


def _fill_units_across_row(row_cells: list, value: Any) -> None:
    """“年/月/日/时/分”分散在不同网格列时，逐个单元格回填。"""
    if value is None or value == "":
        return
    import datetime as dt
    value = _coerce_datetime(value)
    if isinstance(value, dt.datetime):
        units = {"年": value.year, "月": value.month, "日": value.day, "时": value.hour, "分": value.minute}
    elif isinstance(value, dt.date):
        units = {"年": value.year, "月": value.month, "日": value.day}
    else:
        return
    # 保留 XML 节点引用；只存 id 会因代理对象回收后 id 复用而误跳过后续签章行。
    seen_tcs: list = []
    for cell in row_cells:
        if any(cell._tc is tc for tc in seen_tcs):
            continue
        seen_tcs.append(cell._tc)
        txt = cell.text
        for unit in ("年", "月", "日", "时", "分"):
            if unit in txt and unit in units:
                _fill_date_cell(cell, {unit: units[unit]})
                units.pop(unit, None)
                break


# ---------------------------------------------------------------------------
# 头部段落（工程名称/编号）
# ---------------------------------------------------------------------------

def _fill_header(doc: DocxDocument, project_name: str, doc_number: str) -> None:
    """按 \t 或固定标签填充头部段落中的项目名称与编号。"""
    pat = re.compile(r"(工程项目名称：|工程名称：)\s*([^\t]*?)(\t|$)(编号：)\s*([^\t]*)")
    pat2 = re.compile(r"(工程项目名称：|工程名称：)\s*(.*)")

    for para in doc.paragraphs:
        text = para.text
        if "项目名称：" not in text and "工程名称：" not in text:
            continue
        if "\t" in text or "编号：" in text:
            m = pat.search(text)
            if m:
                # 重建段落：保留文字标签、把值替换为真实内容
                _rewrite_header_paragraph(para, project_name, doc_number)
                return
        m2 = pat2.match(text)
        if m2 and (project_name or doc_number):
            prefix = "工程项目名称：" if "工程项目名称：" in text else "工程名称："
            _rewrite_header_paragraph(para, project_name, doc_number, prefix=prefix)
            return


def _rewrite_header_paragraph(para: Paragraph, project_name: str, doc_number: str,
                              prefix: str = "") -> None:
    """按“工程项目名称：X  编号：Y”重写一个头部段落。"""
    text = para.text
    # 定位前缀位置
    if "编号：" in text:
        # 形如： 工程项目名称：\t编号：
        left, right = text.split("编号：", 1)
        left_prefix = "工程项目名称：" if "工程项目名称：" in left else ("工程名称：" if "工程名称：" in left else "")
        new_text = f"{left_prefix}{project_name or ''}\t编号：{doc_number or ''}"
    else:
        new_text = f"{prefix or '工程项目名称：'}{project_name or ''}"
    # 重建段落 runs
    for r in list(para.runs):
        r._element.getparent().remove(r._element)
    para.add_run(new_text)


# ---------------------------------------------------------------------------
# 时间占位（年月日时分 回填）
# ---------------------------------------------------------------------------

def _coerce_datetime(value: Any):
    """把 ISO/常见字符串时间转成 datetime/date。"""
    import datetime as dt
    if value is None or isinstance(value, (dt.datetime, dt.date)):
        return value
    if isinstance(value, str):
        s = value.strip().replace("T", " ")
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M", "%Y/%m/%d"):
            try:
                parsed = dt.datetime.strptime(s, fmt)
                return parsed.date() if "H" not in fmt else parsed
            except ValueError:
                continue
    return value


def _fill_paragraph_unit(para: Paragraph, unit: str, num: Any) -> bool:
    """把 num 插入到段落中单位字符前（如 ‘年’ → ‘2026年’）。"""
    if num is None or num == "":
        return False
    for run in list(para.runs):
        t = run.text
        if unit in t:
            run.text = t.replace(unit, f"{num}{unit}", 1)
            return True
    # 无 run 匹配（可能是空 run 或已拆开）——整段替换
    full = para.text
    if unit in full:
        for r in list(para.runs):
            r._element.getparent().remove(r._element)
        para.add_run(full.replace(unit, f"{num}{unit}", 1))
        return True
    return False


def _set_cell_text_keep(cell: _Cell, text: str) -> None:
    """在单元格末尾追加一行文字（不清空原有内容，适合合并大格中的子标签）。"""
    text = str(text).strip()
    if not text:
        return
    p = cell.add_paragraph(text)
    if cell.paragraphs:
        _copy_font(cell.paragraphs[0], p)


def _fill_date_cell(cell: _Cell, value: Any) -> None:
    """把时间值写入“年 月 日 时 分”式占位单元格。

    value 支持 datetime/date、ISO 字符串、int/float。
    单元格若含年月日占位则原位回填；否则直接写文本。
    """
    if value is None or value == "":
        return
    import datetime as dt
    # 传入 {单位: 数值}（_fill_units_across_row 用）时直接按单位回填
    if isinstance(value, dict):
        units = {k: v for k, v in value.items() if k in ("年", "月", "日", "时", "分")}
        if not units:
            return
        for p in cell.paragraphs:
            for run in list(p.runs):
                run_text = run.text
                if not run_text:
                    continue
                new_text = run_text
                for unit in ("年", "月", "日", "时", "分"):
                    if unit in units and unit in new_text:
                        new_text = new_text.replace(unit, f"{units[unit]}{unit}", 1)
                        units.pop(unit, None)
                if new_text != run_text:
                    run.text = new_text
        return
    value = _coerce_datetime(value)
    text = cell.text
    has_units = any(u in text for u in ("年", "月", "日"))
    if not has_units:
        _set_cell_text(cell, str(value)[:19] if not isinstance(value, str) else value)
        return
    if isinstance(value, dt.datetime):
        units = {"年": value.year, "月": value.month, "日": value.day, "时": value.hour, "分": value.minute}
    elif isinstance(value, dt.date):
        units = {"年": value.year, "月": value.month, "日": value.day}
    else:
        _set_cell_text(cell, str(value))
        return

    for p in cell.paragraphs:
        for run in list(p.runs):
            run_text = run.text
            if not run_text:
                continue
            new_text = run_text
            for unit in ("年", "月", "日", "时", "分"):
                if unit in units and unit in new_text:
                    new_text = new_text.replace(unit, f"{units[unit]}{unit}", 1)
                    units.pop(unit, None)
            if new_text != run_text:
                run.text = new_text


def _is_date_placeholder_para(para: Paragraph) -> bool:
    """段落是否为「年 月 日」占位段（去掉数字/年月日时分/空白后无残留正文）。"""
    t = para.text
    if not ("年" in t and "月" in t and "日" in t):
        return False
    return re.sub(r"[\d年月日时分\s\u00a0\t:：.·\-]", "", t) == ""


def _fill_date_runs(para: Paragraph, value: Any) -> None:
    """只在指定段落的 run 内按 年/月/日 占位回填（防误伤含「X日内」等正文）。"""
    import datetime as dt
    value = _coerce_datetime(value)
    if isinstance(value, dt.datetime):
        units = {"年": value.year, "月": value.month, "日": value.day, "时": value.hour, "分": value.minute}
    elif isinstance(value, dt.date):
        units = {"年": value.year, "月": value.month, "日": value.day}
    else:
        return
    for run in list(para.runs):
        new_text = run.text
        for unit in ("年", "月", "日", "时", "分"):
            if unit in units and unit in new_text:
                new_text = new_text.replace(unit, f"{units[unit]}{unit}", 1)
                units.pop(unit, None)
        if new_text != run.text:
            run.text = new_text
        if not units:
            break


def _append_signature_text(cell: _Cell, extra: str) -> None:
    """在单元格末尾补一行（通常用于签名日期等）。"""
    if extra and extra.strip():
        cell.add_paragraph(extra)


# ---------------------------------------------------------------------------
# 渲染调度
# ---------------------------------------------------------------------------

#: 内容型大单元格的“标签→追加正文”说明由各 fill 函数直接操作单元格坐标，
#: 因为每个模板的表格结构不同。下面的函数按模板差异实现。

def _fill_gdb_common(doc: DocxDocument, data: dict, skip_body: tuple[str, ...] = ()) -> None:
    """巡视 GD-B-214 / 旁站 GD-B-212 / 平行检查 GD-B-213 等公用头部与整表。"""
    project_name = data.get("project_name", "")
    doc_number = data.get("doc_number", "")
    if project_name or doc_number:
        _fill_header(doc, project_name, doc_number)

    table = doc.tables[0]
    # 通用规则：遇到“标签：”→ 填右侧空格；“XXX时间：”→ 填右侧“年月日”占位
    # 先处理需要明确坐标的模板（在 fill_* 内做），这里只做通用行级匹配。
    label_value_rows: list[tuple[str, str]] = [
        # (标签, 目标字段)
        ("巡视的工程部位", "section"),
        ("巡视开始时间", "start_time"),
        ("巡视结束时间", "end_time"),
        ("巡视时间", "time"),
        ("施工人数", "worker_count"),
        ("旁站的关键部位、关键工序", "section"),
        ("旁站开始时间", "start_time"),
        ("旁站结束时间", "end_time"),
        ("检查时间", "time"),
        ("检查部位", "section"),
        ("检查项目", "acceptance_content"),
        ("检查方法", "method"),
        ("检查依据", "basis"),
        ("施工单位", "construction_unit"),
    ]
    for row in table.rows:
        cells = row.cells
        # 找出该行唯一“非空标签单元格”与其右侧目标
        seen = set()
        label_cells = []
        for ci, c in enumerate(cells):
            key = id(c._tc)
            if key in seen:
                continue
            seen.add(key)
            txt = _cell_text(c)
            if txt and ci == 0 or (txt and not any(_cell_text(x) == txt for x in cells[:ci])):
                label_cells.append((ci, c, txt))
        for ci, cell, txt in label_cells:
            for label, field in label_value_rows:
                if re.sub(r"\s+", "", txt).startswith(re.sub(r"\s+", "", label)):
                    target = _right_neighbor(table, cell)
                    if target is None:
                        continue
                    val = data.get(field)
                    if val is None:
                        continue
                    # 时间类字段：目标单元格含“年月日”字样 → 日期回填
                    if any(u in _cell_text(target) for u in ("年", "月", "日")) and field.endswith("_time"):
                        _fill_date_cell(target, val)
                    else:
                        _set_cell_text(target, str(val))
                    break
    # 大内容区：按行内文本前缀追加正文（巡视内容/问题、旁站问题、检查记录等）
    _fill_body_areas(table, data, skip=skip_body)


_BODY_LABELS = [
    # (行内包含文本, data 字段, 追加前缀是否保留行首)
    ("巡视内容", "content", False),
    ("巡视发现的问题及处理情况", "problems", False),
    ("旁站发现的问题及处理情况", "problems", False),
    ("检查记录", "record", False),
    ("检查结论", "conclusion", False),
    ("处理记录", "handling", False),
]


def _fill_body_areas(table: Table, data: dict, skip: tuple[str, ...] = ()) -> None:
    """在内容型大单元格的“标签：”之后插入正文行。skip 里的标签跳过（保持预印文本不变）。"""
    for row in table.rows:
        seen: set[int] = set()
        for cell in row.cells:
            key = id(cell._tc)
            if key in seen:
                continue
            seen.add(key)
            txt = _cell_text(cell)
            compact = re.sub(r"\s+", "", txt)
            for label, field, _keep in _BODY_LABELS:
                if any(label == s for s in skip):
                    continue
                if compact.startswith(label) or (label in compact and len(compact) < 200):
                    val = data.get(field)
                    if val:
                        # 内容大单元格的标签正文一般紧跟行首标签
                        _append_after_label(cell, label, str(val))
                    break


# ---------------------------------------------------------------------------
# 各模板专用填充器
# ---------------------------------------------------------------------------

def _table0(doc: DocxDocument) -> Table:
    return doc.tables[0]


def _append_missing_fields(doc, data, fields, heading: str = "记录字段补充"):
    # 模板原本无独立栏位时附字段补充，保证数据不被吞掉。
    values = [(label, data.get(key)) for key, label in fields if data.get(key) not in (None, "")]
    if values:
        doc.add_paragraph(heading)
        for label, value in values:
            doc.add_paragraph(f"{label}：{value}")


def _fill_signature_inline(cell: _Cell, marker: str, name: str) -> bool:
    """把姓名插到单元格内 marker（如「（签名）：」）之后，保留原字体。"""
    name = str(name or "").strip()
    if not name:
        return False
    for para in cell.paragraphs:
        if marker not in para.text or name in para.text:
            continue
        for run in para.runs:
            if marker in run.text:
                run.text = run.text.replace(marker, f"{marker}{name} ", 1)
                return True
        # marker 被拆分到多个 run：整段重建（沿用首 run 字体）
        full = para.text.replace(marker, f"{marker}{name} ", 1)
        fonts = [(r.font.size, r.font.name) for r in para.runs[:1]]
        for r in list(para.runs):
            r._element.getparent().remove(r._element)
        new_run = para.add_run(full)
        try:
            if fonts and fonts[0][0]:
                new_run.font.size = fonts[0][0]
            if fonts and fonts[0][1]:
                new_run.font.name = fonts[0][1]
        except Exception:  # noqa: BLE001
            pass
        return True
    return False


def _insert_after_text(paragraphs: Iterable[Paragraph], anchor: str, value: str) -> bool:
    """把值插到段落中 anchor 文字之后（同段，保留原字体）。"""
    value = str(value or "").strip()
    if not value:
        return False
    for para in paragraphs:
        if anchor not in para.text:
            continue
        for run in para.runs:
            if anchor in run.text:
                run.text = run.text.replace(anchor, f"{anchor}{value}", 1)
                return True
        full = para.text.replace(anchor, f"{anchor}{value}", 1)
        fonts = [(r.font.size, r.font.name) for r in para.runs[:1]]
        for r in list(para.runs):
            r._element.getparent().remove(r._element)
        new_run = para.add_run(full)
        try:
            if fonts and fonts[0][0]:
                new_run.font.size = fonts[0][0]
            if fonts and fonts[0][1]:
                new_run.font.name = fonts[0][1]
        except Exception:  # noqa: BLE001
            pass
        return True
    return False

