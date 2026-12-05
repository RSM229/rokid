"""逐条分类 claim-aware 降级：claim 是否出现在 user_text / tool result 中。

容器内运行：
  python /app/classify_claim_downgrades.py
"""
from __future__ import annotations

import asyncio
import json
from collections import Counter
from pathlib import Path

from sqlalchemy import select

from app.db import async_session
from app.models.agent_session_event import AgentSessionEvent
from app.services.knowledge_compiler.evidence import extract_claims

EVAL = Path("/app/eval100-v3b.json")
CASES = Path("/app/eval-cases-v3-100.jsonl")
OUT = Path("/app/claim-downgrade-classification.json")


async def main() -> None:
    evaluation = json.loads(EVAL.read_text(encoding="utf-8"))
    cases = {json.loads(line)["case_id"]: json.loads(line)
             for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()}
    results = []
    async with async_session() as db:
        for row in evaluation["results"]:
            if row.get("claim_aware") or not row["ok"]:
                continue
            case = cases.get(row["case_id"], {})
            user_values = {claim["value"] for claim in extract_claims(case.get("input", ""))}
            conv = (await db.execute(
                select(AgentSessionEvent.conversation_id)
                .where(AgentSessionEvent.conversation_id.like(f"eval-{row['case_id']}-%"))
                .order_by(AgentSessionEvent.id.desc()).limit(1)
            )).scalar_one_or_none()
            tools: list[tuple[str, str]] = []
            if conv:
                events = (await db.execute(
                    select(AgentSessionEvent).where(AgentSessionEvent.conversation_id == conv)
                )).scalars().all()
                for event in events:
                    if event.type != "tool/result":
                        continue
                    data = event.data_json or {}
                    tools.append((str(data.get("tool") or ""),
                                  json.dumps(data.get("result") or {}, ensure_ascii=False)))
            details = []
            for claim in extract_claims(str(row.get("reply") or "")):
                if claim["value"] in user_values:
                    continue
                evidence_hits = [tool for tool, blob in tools
                                 if tool not in {"final", "ask_user"} and not tool.startswith("skill")
                                 and claim["value"] in blob]
                ask_hits = [tool for tool, blob in tools
                            if tool == "ask_user" and claim["value"] in blob]
                final_hits = [tool for tool, blob in tools
                              if tool == "final" and claim["value"] in blob]
                if evidence_hits:
                    category = "tool_evidence"
                    hits = evidence_hits
                elif ask_hits:
                    category = "ask_user_option"
                    hits = ask_hits
                elif final_hits:
                    category = "model_output"
                    hits = final_hits
                else:
                    category = "real_unsupported"
                    hits = []
                details.append({"type": claim["type"], "value": claim["value"],
                                "category": category, "tools": hits})
            categories = {item["category"] for item in details}
            if not details:
                case_category = "no_checkable_claim"
            elif "real_unsupported" in categories:
                case_category = "real_unsupported"
            elif "model_output" in categories:
                case_category = "model_output"
            elif categories == {"ask_user_option"}:
                case_category = "ask_user_option"
            elif "tool_evidence" in categories:
                case_category = "tool_evidence"
            else:
                case_category = "skill_only"
            results.append({"case_id": row["case_id"], "layer": row["layer"],
                            "case_category": case_category, "claims": details})
    summary = Counter(item["case_category"] for item in results)
    OUT.write_text(json.dumps({"summary": dict(summary), "cases": results},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"cases": len(results), "summary": dict(summary)}, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
