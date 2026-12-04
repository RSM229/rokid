#!/bin/bash
# 生产/ staging 关键 Agent 文件哈希对比；在宿主 rokid-r640 上运行。
P=/home/baize/rokid_glass/cloud-backend
S=/home/baize/rokid_glass/cloud_backend_stage
for f in app/routers/agent.py app/services/agent_runtime_v2.py app/services/agent_tools.py app/services/agent_skills.py app/services/agent_mcp.py app/services/agent_capabilities.py app/services/rag_index.py app/services/knowledge_service.py app/services/knowledge_compiler/runtime.py app/services/knowledge_compiler/evidence.py app/services/knowledge_compiler/data/knowledge_pack.json app/models/agent_draft.py skills/supervision-records/SKILL.md; do
  if [ -f "$P/$f" ] && [ -f "$S/$f" ]; then
    A=$(sha256sum "$P/$f" | cut -d' ' -f1)
    B=$(sha256sum "$S/$f" | cut -d' ' -f1)
    if [ "$A" = "$B" ]; then echo "SAME $f"; else echo "DIFF $f"; fi
  else
    echo "MISSING $f prod=$([ -f "$P/$f" ] && echo 1 || echo 0) stage=$([ -f "$S/$f" ] && echo 1 || echo 0)"
  fi
done
