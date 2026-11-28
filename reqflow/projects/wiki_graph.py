"""Build an evidence graph from committed pages, typed relations and citations."""
import json
import math
import re
from collections import defaultdict

LINK = re.compile(r"\[\[([a-z][a-z0-9-]{0,70})(?:\|[^\]\n]+)?\]\]")


def wikilinks(content):
    prose = re.sub(r"```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]*`", "", content)
    return set(LINK.findall(prose))


def build_graph(pages, sources, relations):
    by_key = {p["topic_key"]: p for p in pages}
    source_map = {s["ref"]: s for s in sources}
    neighbors = defaultdict(set)
    nodes = [{"id": p["page_id"], "key": p["topic_key"], "title": p["title"], "type": p["page_type"],
              "stale": bool(p["stale"]), "origin": p["origin"], "tags": json.loads(p["tags"])} for p in pages]
    for source in sources:
        kind = "memory" if source["ref"].startswith(("memory:", "chat:")) else "approved" if source["ref"].startswith("state:") else "note" if source["ref"].startswith("note:") else "document"
        nodes.append({"id": source["ref"], "title": source["title"], "type": kind, "path": source["path"], "stale": False, "tags": []})
    edges, issues = [], []

    def add_edge(left, right, kind, description, refs):
        source, target = by_key[left]["page_id"], by_key[right]["page_id"]
        edges.append({"id": f"{source}:{target}:{kind}", "source": source, "target": target, "kind": kind,
                      "description": description, "source_refs": refs, "stale": not set(refs) <= source_map.keys()})
        neighbors[left].add(right)
        neighbors[right].add(left)

    semantic_pairs = set()
    for relation in relations:
        if relation["from_key"] in by_key and relation["to_key"] in by_key:
            add_edge(relation["from_key"], relation["to_key"], relation["kind"], relation["description"], json.loads(relation["source_refs"]))
            semantic_pairs.add((relation["from_key"], relation["to_key"]))
    for page in pages:
        key = page["topic_key"]
        for target in sorted(wikilinks(page["content"])):
            if target not in by_key:
                issues.append({"kind": "broken_link", "page_id": page["page_id"], "title": page["title"], "detail": f"链接 [[{target}]] 尚无对应知识节点。"})
            elif target != key and (key, target) not in semantic_pairs:
                add_edge(key, target, "links_to", "正文中的知识链接", [])
        refs = json.loads(page["source_refs"])
        if not refs:
            issues.append({"kind": "no_source", "page_id": page["page_id"], "title": page["title"], "detail": "尚未关联原始依据。"})
        missing = [ref for ref in refs if ref not in source_map]
        if missing or page["stale"]:
            issues.append({"kind": "stale", "page_id": page["page_id"], "title": page["title"], "detail": "引用依据已变更或删除，需要复核。"})
        for ref in sorted(set(refs) & source_map.keys()):
            edges.append({"id": page["page_id"] + ":" + ref, "source": page["page_id"], "target": ref,
                          "kind": "cites", "description": "知识的原始依据", "source_refs": [ref], "stale": False})
    # Shared evidence is a retrieval signal, never a claimed business dependency.
    for index, left in enumerate(pages):
        for right in pages[index + 1:]:
            a, b = left["topic_key"], right["topic_key"]
            shared = sorted(set(json.loads(left["source_refs"])) & set(json.loads(right["source_refs"])) & source_map.keys())
            if shared and b not in neighbors[a]:
                add_edge(a, b, "shared_source", "引用了相同的原始依据", shared)
    groups = []
    visited = set()
    for key in by_key:
        if key in visited:
            continue
        group, pending = [], [key]
        while pending:
            current = pending.pop()
            if current in visited:
                continue
            visited.add(current)
            group.append(by_key[current]["page_id"])
            pending.extend(sorted(neighbors[current] - visited))
        groups.append(group)
    for page in pages:
        if not neighbors[page["topic_key"]]:
            issues.append({"kind": "isolated", "page_id": page["page_id"], "title": page["title"], "detail": "还没有与其他知识建立联系。"})
    titles = defaultdict(list)
    for page in pages:
        titles[re.sub(r"\W+", "", page["title"].casefold())].append(page)
    for matches in titles.values():
        if len(matches) > 1:
            for page in matches:
                issues.append({"kind": "duplicate", "page_id": page["page_id"], "title": page["title"], "detail": "存在同名知识节点，请检查是否应合并。"})
    return {"nodes": nodes, "edges": edges, "groups": groups}, issues


def related_pages(page, pages, graph):
    nodes = {p["page_id"]: p for p in pages}
    neighbors = defaultdict(set)
    for edge in graph["edges"]:
        if edge["kind"] != "cites":
            neighbors[edge["source"]].add(edge["target"])
            neighbors[edge["target"]].add(edge["source"])
    result = []
    a = page["page_id"]
    for b, other in nodes.items():
        if a == b:
            continue
        shared = set(json.loads(page["source_refs"])) & set(json.loads(other["source_refs"]))
        common = neighbors[a] & neighbors[b]
        if b not in neighbors[a] and not shared and not common:
            continue
        score = 3 * (b in neighbors[a]) + 4 * len(shared) + (page["page_type"] == other["page_type"])
        score += 1.5 * sum(1 / math.log(len(neighbors[n])) for n in common if len(neighbors[n]) > 1)
        result.append({"page_id": b, "title": other["title"], "score": round(score, 3)})
    return sorted(result, key=lambda p: (-p["score"], p["page_id"]))[:8]
