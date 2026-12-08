# -*- coding: utf-8 -*-
"""⑩ 点选交互自测：验收工序候选以 chips 下发 + chip 原文回传可被主链接住。

不连库不调模型。chips 是服务端下发、前端点击后原样发回 /agent/chat 的
界面元素（前端 agent-chip 前缀 → handleLlmChat），因此关键契约：
1. 未强命中 → result["chips"] 有候选、正文仍只一句追问；
2. chip 原文（'[房建]工序名（分部）'）走 _acceptance_query + strong_match_hier
   能精确命中对应分支（⑦ 层级令牌保证）；
3. 回复数字仍可经隐藏候选 _acceptance_resolve 解析（向后兼容）。
"""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import agent_tools as at
from app.services.acceptance_hierarchy import strong_match_hier

FAILED = 0


def check(name: str, cond: bool, detail: str = ""):
    global FAILED
    status = "PASS" if cond else "FAIL"
    if not cond:
        FAILED += 1
    print(f"  {status}  {name}{(' | ' + detail) if detail else ''}")


class FakeDB:
    def __init__(self):
        self.added = []
        self._next = 1

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = self._next
                self._next += 1

    async def commit(self):
        pass


LOOP = asyncio.new_event_loop()


def create(args: dict, message: str, project_name: str = "某某医院项目"):
    c = at.ToolContext(
        db=FakeDB(),
        user=SimpleNamespace(id=1, username="测试员"),
        project_id=1,
        project=SimpleNamespace(name=project_name),
        message=message,
    )
    return LOOP.run_until_complete(at._create_work_record(c, dict(args)))


def accept_args(**kw):
    base = {"record_type": "验收",
            "extra_fields": {"acceptance_type": "隐蔽工程"},
            "section": "", "acceptance_result": "合格"}
    base.update(kw)
    return base


def chip_text(c):
    return f"[{c.get('kind') or ''}]{c.get('item') or ''}（{c.get('div') or ''}）"


print("== 1. 未强命中（口语说法）→ chips 下发、正文仍单句追问 ==")
r = create(accept_args(section="管子接口"), "记一条验收：管子接口")
chips = r.get("chips") or []
check("chips 非空且 ≤4", 0 < len(chips) <= 4, f"chips={chips}")
check("chips 带分支括注（分部信息）",
      all("（" in c and c.startswith("[") for c in chips), str(chips[:2]))
check("正文仍只一句追问（不列候选值）",
      len(str(r.get("reply") or "").splitlines()) == 1 and "、" not in str(r.get("reply") or ""),
      str(r.get("reply") or "")[:60])

print("\n== 2. chip 原文回传 → 主链强命中对应分支 ==")
# 用第 1 步真实下发的 chips 逐个回传验证
all_hit = True
detail = []
for t in chips:
    q = at._acceptance_query("", "", "", t)
    hit = strong_match_hier(q)
    ok = hit is not None and f"[{hit['kind']}]{hit['item']}" in t
    all_hit = all_hit and ok
    detail.append(f"{t}->{hit['item'] if hit else None}")
check("每个 chip 回传都精确命中自身条目", all_hit, "; ".join(detail))

print("\n== 3. 完全无匹配 → 按验收类型推常见工序 chips（死代码激活） ==")
r2 = create(accept_args(section="招牌安装"), "记一条验收：招牌安装")
chips2 = r2.get("chips") or []
check("无匹配时下发类型推荐 chips", 0 < len(chips2) <= 4, str(chips2[:2]))

print("\n== 4. 数字回复向后兼容（隐藏候选解析） ==")
cands = at._acceptance_candidates("管道接口连接", limit=4)
res = at._acceptance_resolve("1", cands)
check("隐藏候选回「1」可解析", res is not None, f"got={res}")

print("\n== 5. 强命中唯一工序 → 不下发 chips（不打扰） ==")
r3 = create(accept_args(section="3号楼桩基钢筋笼隐蔽"), "记一条验收：钢筋笼隐蔽前验收")
check("ask_mode=together 且无 chips",
      r3.get("ask_mode") == "together" and not (r3.get("chips") or []),
      f"chips={r3.get('chips')}")

print()
if FAILED:
    print(f"FAILED: {FAILED}")
    sys.exit(1)
print("ALL PASS")
