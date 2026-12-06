"""文档抽取（PDF/DOCX/纯文本/XLSX）领域服务。

从 routers/media.py 抽出；路由与 attachment service 共用同一实现。
"""
from __future__ import annotations

import io
from datetime import datetime

MAX_XLSX_ROWS = 5000
MAX_PDF_PAGES = 50


def _extract_pdf_text(data: bytes) -> str:
    """按页提取 PDF 纯文本并拼接。pypdf 失败或提取过少时回退 PyMuPDF
    （对 CJK 编码、复杂字体的文本型 PDF 兼容性更好）。"""
    text = ""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception:
        text = ""
    if len(text.strip()) >= 20:
        return text
    try:
        import fitz  # PyMuPDF

        with fitz.open(stream=data, filetype="pdf") as doc:
            alt = "\n".join(page.get_text() for page in doc)
            if len(alt.strip()) > len(text.strip()):
                return alt
    except ImportError:
        pass
    except Exception:
        pass
    return text


def _extract_docx_text(data: bytes) -> str:
    """提取 docx 段落与表格文本。"""
    from docx import Document

    doc = Document(io.BytesIO(data))
    lines = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                lines.append("\t".join(cells))
    return "\n".join(lines)


def _extract_plain_text(data: bytes) -> str:
    """解码 txt/md/csv 文本，utf-8 失败则回退 gbk。"""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("gbk", errors="replace")


def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M" if value.hour or value.minute else "%Y-%m-%d")
    return str(value).strip()


def _detect_header_row(rows: list[list[str]]) -> int:
    """在前 10 行里找最像表头的一行：命中关键词最多且非空列 ≥2。"""
    keys = ("日期", "时间", "部位", "位置", "区域", "类型", "内容", "事项", "问题",
            "处理", "人员", "记录", "工程", "施工", "巡视", "旁站", "验收", "见证")
    best, best_score = -1, 0
    for idx, row in enumerate(rows[:10]):
        cells = [cell for cell in row if cell]
        if len(cells) < 2:
            continue
        # 合并单元格的大标题（A1:G1 = 项目名）不能当表头：整行值相同且无字段名。
        if len(set(cells)) < 2:
            continue
        # 表头应是若干短标签；长标题行（如“沙盛四路等4条道路工程”）一律跳过。
        if max(len(cell) for cell in cells) > 24:
            continue
        score = sum(1 for cell in cells if any(key in cell for key in keys))
        if score > best_score:
            best, best_score = idx, score
    return best


def _extract_xlsx_blocks(data: bytes) -> dict:
    """xlsx → 结构化行块；合并单元格回填，保留 sheet/行号。"""
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), data_only=True)
    blocks: list[dict] = []
    tables: list[dict] = []
    text_lines: list[str] = []
    truncated = False
    for ws in wb.worksheets:
        rows: list[list[str]] = []
        for row in ws.iter_rows(values_only=True):
            rows.append([_cell_text(cell) for cell in row])
            if len(rows) > MAX_XLSX_ROWS:
                truncated = True
                break
        if not any(any(cell for cell in row) for row in rows):
            continue
        # 合并单元格：把左上角的值回填到整个区域，避免“日期只写第一行”丢归属
        for merged in ws.merged_cells.ranges:
            top = _cell_text(ws.cell(merged.min_row, merged.min_col).value)
            if not top:
                continue
            for r in range(merged.min_row, min(merged.max_row, len(rows)) + 1):
                for c in range(merged.min_col, merged.max_col + 1):
                    if r - 1 < len(rows) and c - 1 < len(rows[r - 1]) and not rows[r - 1][c - 1]:
                        rows[r - 1][c - 1] = top
        header_row = _detect_header_row(rows)
        if header_row >= 0:
            headers = [cell or f"列{i + 1}" for i, cell in enumerate(rows[header_row])]
        else:
            width0 = max((len(row) for row in rows[:10]), default=0)
            headers = [f"列{i + 1}" for i in range(width0)]
        width = len(headers)
        tables.append({
            "sheet": ws.title, "header_row": (header_row + 1) if header_row >= 0 else 0,
            "headers": headers[:width],
            "row_count": max(0, len(rows) - (header_row + 1)),
        })
        text_lines.append(f"【工作表：{ws.title}】")
        for idx in range(max(header_row, 0), len(rows)):
            cells = rows[idx]
            if not any(cells):
                continue
            mapped = {
                headers[i]: cells[i]
                for i in range(min(width, len(cells)))
                if i < width and cells[i]
            }
            line = " | ".join(f"{key}：{value}" for key, value in mapped.items())
            if not line:
                continue
            text_lines.append(line)
            # 表头行本身不作为记录块
            if idx == header_row:
                continue
            blocks.append({
                "id": f"xlsx:{ws.title}:{idx + 1}",
                "kind": "row", "sheet": ws.title, "row": idx + 1,
                "cells": mapped, "text": line,
            })
    return {
        "blocks": blocks, "tables": tables,
        "text": "\n".join(text_lines),
        "meta": {
            "sheets": len(wb.worksheets), "block_count": len(blocks),
            "truncated": truncated,
        },
    }


def _extract_pdf_blocks(data: bytes) -> dict:
    """PDF → 逐页文本块；优先 pypdf，提取过少时回退 PyMuPDF。"""
    pages: list[str] = []
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        pages = [(page.extract_text() or "") for page in reader.pages[:MAX_PDF_PAGES]]
    except Exception:
        pages = []
    if sum(len(text.strip()) for text in pages) < 20:
        try:
            import fitz  # PyMuPDF

            with fitz.open(stream=data, filetype="pdf") as doc:
                pages = [page.get_text() for page in doc][:MAX_PDF_PAGES]
        except ImportError:
            pass
        except Exception:
            pass
    blocks = [
        {"id": f"pdf:{idx + 1}", "kind": "page", "page": idx + 1, "text": text.strip()}
        for idx, text in enumerate(pages) if text.strip()
    ]
    return {
        "blocks": blocks, "tables": [],
        "text": "\n\n".join(block["text"] for block in blocks),
        "meta": {
            "pages": len(pages), "block_count": len(blocks),
            "truncated": len(pages) >= MAX_PDF_PAGES,
            "scanned": not blocks,
        },
    }
