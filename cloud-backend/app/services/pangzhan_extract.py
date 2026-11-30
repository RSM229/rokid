"""从用户对话/图片水印文本中提取旁站检查项的实际值（优先通道2）。

规则提取，不调模型；提取不到返回 None 交给追问通道。
口径：只提取用户明确说出的值，不臆测、不虚构。
"""
from __future__ import annotations

import re


def extract_pangzhan_fields(text: str) -> dict[str, str]:
    """从文本提取旁站细项值，返回 {canonical: value}（仅明确说出的）。"""
    s = str(text or "")
    out: dict[str, str] = {}

    # 施工人数：8人 / 约10人 / 12个工人
    m = re.search(r"(\d+)\s*(?:个)?\s*(?:人|工人|作业人员)", s)
    if m:
        out["worker_count"] = m.group(1)

    # 材料信息：C30混凝土 / HRB400 Φ25钢筋 / 商品混凝土C35
    m = re.search(r"(?:混凝土\s*)?(C\d{2}(?:\s*混凝土)?)|(HRB\d{3}\s*[Φφ]?\s*\d+)", s, re.I)
    if m:
        out["material_info"] = (m.group(1) or m.group(2)).strip()

    # 机械设备：振捣器2台 / 泵车1辆 / 挖机
    m = re.search(r"(\d+)\s*台\s*(振捣器|泵车|挖掘机|压路机|打夯机)|(振捣器|泵车|挖掘机|压路机)\s*(\d+)\s*台", s)
    if m:
        out["mechanical"] = (m.group(1) or m.group(4), m.group(2) or m.group(3))
        out["mechanical"] = f"{out['mechanical'][1]}{out['mechanical'][0]}台"

    # 质检员/安全员到岗：质检员到岗、安全员在场
    if re.search(r"质检员.{0,4}(到岗|在场|到位)", s):
        out["qa_onsite"] = "是"
    if re.search(r"安全员.{0,4}(到岗|在场|到位)", s):
        out["safety_onsite"] = "是"
    if re.search(r"(自检|自查).{0,4}(合格|完成|通过)", s):
        out["self_check"] = "是"

    # 坍落度：坍落度120mm / 坍落度18cm
    m = re.search(r"坍落度\s*(\d+)\s*(mm|cm|MM|CM)", s)
    if m:
        out["slump"] = m.group(1) + m.group(2).lower()

    # 试块组数：标养2组 / 试块3组
    m = re.search(r"(?:标养|同条件|拆模)?\s*试块\s*(\d+)\s*组|(\d+)\s*组\s*(?:标养|同条件|试块)", s)
    if m:
        out["test_blocks"] = (m.group(1) or m.group(2)) + "组"

    return out
