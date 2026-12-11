# -*- coding: utf-8 -*-
"""④ LLM rerank 演示：keyword/向量候选合并 → deepseek 精选。只跑效果，不接线。"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import model_gateway
from app.services.acceptance_checklists import search
from app.services.acceptance_semantic import semantic_search

SYSTEM = (
    "你是工程监理要点匹配的 reranker。给定用户一句话和候选工序列表"
    "（每条带 序号|类别|分部|工序名|要点摘要），选出最贴合用户描述的一条。"
    "只依据语义贴合度判断，不臆造；没有一条贴合就返回 null。"
    '只输出 JSON：{"pick": 序号或null, "reason": "一句话理由"}'
)


def _brief(points: str, n: int = 60) -> str:
    return (points or "").replace("\n", " ")[:n]


def build_candidates(query: str, k_kw: int = 3, k_vec: int = 3):
    """keyword + 向量两路取候选，按序号去重合并。"""
    merged: dict[tuple, dict] = {}
    for h in search(query, limit=k_kw):
        key = (h["kind"], h["no"])
        merged.setdefault(key, {**h, "src": "kw"})
    for h in semantic_search(query, limit=k_vec):
        key = (h.get("kind"), h.get("no"))
        if key in merged:
            merged[key]["src"] = "kw+vec"
        else:
            merged.setdefault(key, {**h, "src": "vec", "score": h.get("score")})
    out = list(merged.values())
    # kw 命中排前，各自保序
    out.sort(key=lambda h: (0 if h.get("src") == "kw" else (1 if h.get("src") == "kw+vec" else 2)))
    return out[:6]


def prompt_for(query: str, cands: list[dict]) -> list[dict]:
    lines = []
    for i, c in enumerate(cands, 1):
        lines.append(f"{i}. [{c.get('kind')}] 分部:{c.get('div')} | 工序:{c.get('item')} | 要点摘要:{_brief(c.get('points'))}")
    user = f"用户说：{query}\n\n候选：\n" + "\n".join(lines) + ("\n\n选最贴合的一条。" if cands else "")
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


CASES = [
    "现场正在给承压管道做打压",          # 语义兜底案例（词表空手）
    "埋管子",                            # 向量兜底命中案例
    "砼养护",                            # 别名展开后词表可中
    "楼上漏水做防水",                    # 歧义（防水多处出现）
    "渗水了涂了层膜",                    # 已知会误命中滤层——看 rerank 能否纠正
    "今天检查钢筋笼",                    # 强命中场景（rerank 应顺位确认）
]


async def main():
    for q in CASES:
        cands = build_candidates(q)
        print(f"\n===== {q!r} =====")
        for i, c in enumerate(cands, 1):
            print(f"  候选{i} [{c.get('src')}] {c.get('item')}（{c.get('div')}）")
        if not cands:
            print("  （两路均无候选 → 走追问引导，无需 rerank）")
            continue
        try:
            content, _cfg = await model_gateway.chat_completion(
                prompt_for(q, cands),
                temperature=0.0, max_tokens=200, thinking=False,
                response_format={"type": "json_object"},
            )
            pick = json.loads(content)
            idx = pick.get("pick")
            chosen = cands[idx - 1] if isinstance(idx, int) and 1 <= idx <= len(cands) else None
            print(f"  → rerank 选中: {chosen['item']}（{chosen['div']}）" if chosen
                  else f"  → rerank 弃选: {pick.get('reason')}")
            print(f"    理由: {pick.get('reason')}")
        except Exception as e:
            print(f"  ✗ rerank 调用失败: {type(e).__name__}: {e}")


if __name__ == "__main__":
    asyncio.run(main())
