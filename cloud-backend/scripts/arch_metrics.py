"""Architecture fitness metrics for the backend.

Usage:
    python scripts/arch_metrics.py [--json]

This is intentionally dependency-free (stdlib only). It measures:
- key file size,
- app module import graph,
- strongly connected components (cycles),
- service -> router edges,
- agent endpoint count.
"""
from __future__ import annotations

import ast
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"

KEY_FILES = [
    "app/services/agent_tools.py",
    "app/routers/agent.py",
    "app/services/agent_runtime_v2.py",
    "app/routers/auth.py",
]

AGENT_ROUTER_FILES = [
    "app/routers/agent.py",
    "app/routers/agent_conversations.py",
    "app/routers/agent_requests.py",
    "app/routers/agent_memory_routes.py",
    "app/routers/agent_review_routes.py",
]


def module_name(path: Path) -> str:
    rel = path.relative_to(APP).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return "app." + ".".join(parts)


def load_modules() -> dict[str, Path]:
    out = {}
    for path in APP.rglob("*.py"):
        out[module_name(path)] = path
    return out


def build_graph(modules: dict[str, Path]) -> dict[str, set[str]]:
    graph = {name: set() for name in modules}
    for name, path in modules.items():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        targets: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("app."):
                targets.append(node.module)
                for alias in node.names:
                    candidate = f"{node.module}.{alias.name}"
                    if candidate in modules:
                        targets.append(candidate)
            elif isinstance(node, ast.Import):
                targets.extend(alias.name for alias in node.names if alias.name.startswith("app."))
        for target in targets:
            if target in modules and target != name:
                graph[name].add(target)
    return graph


def strongly_connected(graph: dict[str, set[str]]) -> list[list[str]]:
    index = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    low: dict[str, int] = {}
    result: list[list[str]] = []

    def visit(v: str) -> None:
        nonlocal index
        indices[v] = low[v] = index
        index += 1
        stack.append(v)
        on_stack.add(v)
        for w in graph.get(v, ()):
            if w not in indices:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], indices[w])
        if low[v] == indices[v]:
            comp = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                result.append(sorted(comp))

    for v in list(graph):
        if v not in indices:
            visit(v)
    return sorted(result, key=len, reverse=True)


def count_endpoints(path: Path) -> int:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    count = 0
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute):
                if dec.func.attr in {"get", "post", "put", "patch", "delete"}:
                    count += 1
    return count


def collect() -> dict:
    modules = load_modules()
    graph = build_graph(modules)
    cycles = strongly_connected(graph)
    service_to_router = sorted(
        (src, dst)
        for src, dsts in graph.items()
        for dst in dsts
        if src.startswith("app.services") and dst.startswith("app.routers")
    )
    fan_in = Counter()
    for dsts in graph.values():
        for dst in dsts:
            fan_in[dst] += 1

    files = {}
    for rel in KEY_FILES:
        path = ROOT / rel
        if path.exists():
            text = path.read_text(encoding="utf-8")
            tree = ast.parse(text)
            files[rel] = {
                "lines": len(text.splitlines()),
                "bytes": len(text.encode("utf-8")),
                "top_functions": sum(
                    isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) for n in tree.body
                ),
                "top_classes": sum(isinstance(n, ast.ClassDef) for n in tree.body),
            }

    agent_endpoint_files = {
        rel: count_endpoints(ROOT / rel)
        for rel in AGENT_ROUTER_FILES
        if (ROOT / rel).exists()
    }

    def count_in(files: list[Path], needle: str) -> int:
        return sum(
            path.read_text(encoding="utf-8").count(needle)
            for path in files
            if path.exists()
        )

    router_files = sorted((APP / "routers").glob("*.py"))
    service_files = sorted((APP / "services").glob("*.py"))
    transaction_metrics = {
        "router_sql": count_in(router_files, "select("),
        "router_commits": count_in(router_files, ".commit()"),
        "router_flushes": count_in(router_files, ".flush()"),
        "router_locks": count_in(router_files, "with_for_update"),
        "service_commits": count_in(service_files, ".commit()"),
        "service_locks": count_in(service_files, "with_for_update"),
    }
    return {
        "modules": len(modules),
        "edges": sum(len(v) for v in graph.values()),
        "cycles": [
            {"size": len(comp), "modules": comp[:20]} for comp in cycles
        ],
        "service_to_router": [{"from": s, "to": d} for s, d in service_to_router],
        "agent_endpoints": sum(agent_endpoint_files.values()),
        "agent_endpoint_files": agent_endpoint_files,
        "transaction_metrics": transaction_metrics,
        "files": files,
        "top_fan_in": fan_in.most_common(10),
    }


def main() -> int:
    data = collect()
    if "--json" in sys.argv:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0

    print(f"modules={data['modules']} edges={data['edges']}")
    print(f"cycles={len(data['cycles'])}")
    for cycle in data["cycles"]:
        print(f"  SCC {cycle['size']}: {', '.join(cycle['modules'][:8])}")
    print(f"service_to_router={len(data['service_to_router'])}")
    for edge in data["service_to_router"]:
        print(f"  {edge['from']} -> {edge['to']}")
    print(f"agent_endpoints={data['agent_endpoints']}")
    tx = data["transaction_metrics"]
    print(
        "tx: router_sql={router_sql} router_commits={router_commits} "
        "router_locks={router_locks} service_commits={service_commits}".format(**tx)
    )
    for name, info in data["files"].items():
        print(f"{name}: lines={info['lines']} funcs={info['top_functions']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
