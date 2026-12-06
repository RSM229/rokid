"""知识库文档文本抽取（Path 版），从 knowledge_service 下沉。"""
from __future__ import annotations

import html
import re
import zipfile
from pathlib import Path


_CHECKBOX = "\u25a1"  # □ 标准勾选框


def sanitize_display_text(text: str) -> str:
    """清洗展示文本：私用区字符归一为 □，丢弃控制字符。"""
    if not text:
        return text
    out = []
    for ch in text:
        cp = ord(ch)
        if ch in "\n\t\r":
            out.append(ch)
        elif (0xE000 <= cp <= 0xF8FF
              or 0xF0000 <= cp <= 0xFFFFD
              or 0x100000 <= cp <= 0x10FFFD):
            out.append(_CHECKBOX)
        elif cp < 32 or 0x7F <= cp <= 0x9F:
            continue
        else:
            out.append(ch)
    return "".join(out)


def _extract_docx_text(file_path: Path) -> str:
    """提取 docx 文本内容"""
    try:
        from docx import Document
        doc = Document(str(file_path))
        texts = []
        for para in doc.paragraphs:
            if para.text.strip():
                texts.append(para.text.strip())
        for table in doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    if cell.text.strip():
                        texts.append(cell.text.strip())
        return sanitize_display_text("\n".join(texts))
    except ImportError:
        return ""
    except Exception:
        return ""


def _extract_xlsx_text(file_path: Path) -> str:
    """提取 xlsx 文本内容（openpyxl 常规读取 + ZIP 直读兜底）。"""
    via_openpyxl = _extract_xlsx_via_openpyxl(file_path)
    if via_openpyxl:
        return via_openpyxl
    return _extract_xlsx_via_zip(file_path)


def _extract_xlsx_via_openpyxl(file_path: Path) -> str:
    try:
        from openpyxl import load_workbook
    except ImportError:
        return ""
    for read_only in (True, False):
        try:
            wb = load_workbook(str(file_path), read_only=read_only, data_only=True)
            texts = []
            for ws in wb.worksheets:
                texts.append(f"【工作表：{ws.title}】")
                for row_index, row in enumerate(ws.iter_rows(values_only=True), 1):
                    cells = [str(cell).strip() for cell in row if cell is not None and str(cell).strip()]
                    if cells:
                        texts.append(f"第{row_index}行：" + " | ".join(cells))
            wb.close()
            if texts:
                return sanitize_display_text("\n".join(texts))
        except Exception:
            continue
    return ""


def _extract_xlsx_via_zip(file_path: Path) -> str:
    """不依赖 openpyxl 的兜底抽取：直接解 ZIP 取文本节点。"""
    try:
        with zipfile.ZipFile(str(file_path)) as archive:
            names = archive.namelist()
            targets = [n for n in names if n == "xl/sharedStrings.xml"]
            targets += [
                n for n in names
                if n.startswith("xl/worksheets/") and n.endswith(".xml")
            ]
            parts: list[str] = []
            for target in targets:
                try:
                    xml = archive.read(target).decode("utf-8", "replace")
                except Exception:
                    continue
                for raw in re.findall(r"<t[^>]*>(.*?)</t>", xml, re.S):
                    value = html.unescape(re.sub(r"<[^>]+>", "", raw)).strip()
                    if value:
                        parts.append(value)
        return sanitize_display_text("\n".join(parts))
    except Exception:
        return ""


def _extract_pdf_text(file_path: Path) -> str:
    """提取 PDF 文本内容（使用 pypdf）"""
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(file_path))
        texts = []
        for page in reader.pages:
            text = page.extract_text()
            if text and text.strip():
                texts.append(text.strip())
        return sanitize_display_text("\n".join(texts))
    except ImportError:
        return ""
    except Exception:
        return ""
