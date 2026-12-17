"""Stage 2 — dependency graph, directory/coupling module clusters and file ranking."""

from __future__ import annotations

import math
import posixpath
import re
from collections import defaultdict

from .languages import is_code_language, is_docs_path
from .models import Dependency, Module, Repository


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "module"


def build_dependencies(repo: Repository) -> list[Dependency]:
    edges: dict[tuple[str, str], int] = defaultdict(int)
    for record in repo.files:
        for target in record.imports:
            if target != record.path:
                edges[(record.path, target)] += 1
    return [
        Dependency(source=s, target=t, weight=w, kind="import")
        for (s, t), w in sorted(edges.items())
    ]


# --------------------------------------------------------------------------- clustering


def _group_maps(repo: Repository):
    """Return (group_key_for_path, group_label, rel_path_for_path, group_order)."""
    packages = sorted(repo.detection.packages, key=lambda p: len(p["path"]), reverse=True)
    labels: dict[str, str] = {}
    order: list[str] = []
    if repo.detection.monorepo and packages:
        for pkg in sorted(packages, key=lambda p: p["path"]):
            key = pkg["path"]
            name = pkg.get("name") or pkg["path"]
            labels[key] = name
            order.append(key)
        labels["__root__"] = "root"
        order.append("__root__")
    else:
        labels["__repo__"] = ""
        order.append("__repo__")

    def locate(path: str) -> tuple[str, str]:
        if "__repo__" in labels:
            return "__repo__", path
        for pkg in packages:
            prefix = pkg["path"] + "/"
            if path.startswith(prefix):
                return pkg["path"], path[len(prefix):]
        return "__root__", path

    return locate, labels, order


def _cluster(
    repo: Repository,
    edges: list[tuple[str, str, int]],
    max_modules: int,
) -> dict[tuple[str, str], set[str]]:
    locate, _labels, order = _group_maps(repo)
    clusters: dict[tuple[str, str], set[str]] = defaultdict(set)
    for record in repo.files:
        group, rel = locate(record.path)
        directory = posixpath.dirname(rel)
        clusters[(group, directory)].add(record.path)

    def couplings(mapping: dict[str, tuple[str, str]]) -> dict[tuple[str, str], dict[tuple[str, str], int]]:
        out: dict[tuple[str, str], dict[tuple[str, str], int]] = defaultdict(lambda: defaultdict(int))
        for source, target, weight in edges:
            a, b = mapping.get(source), mapping.get(target)
            if a is None or b is None or a == b:
                continue
            out[a][b] += weight
            out[b][a] += weight
        return out

    def merge(src, dst) -> None:
        clusters[dst] |= clusters.pop(src)

    def snapshot() -> dict[str, tuple[str, str]]:
        return {path: cid for cid, paths in clusters.items() for path in paths}

    # Step 1: small directories join the directory they are most coupled to
    # inside the same package group. Directories with no coupling stay alone.
    while True:
        mapping = snapshot()
        weight = couplings(mapping)
        merged = False
        for cid in sorted(clusters, key=lambda c: (len(clusters[c]), c)):
            if len(clusters) <= 1:
                break
            if len(clusters[cid]) >= 3:
                continue
            candidates = {n: w for n, w in weight.get(cid, {}).items() if n[0] == cid[0]}
            if not candidates:
                roots = [c for c in clusters if c[0] == cid[0] and c != cid and c[1] == ""]
                if cid[0] != "__repo__" and roots:
                    merge(cid, roots[0])
                    merged = True
                    break
                continue
            best = max(candidates, key=lambda n: (candidates[n], -len(clusters[n]), n))
            # Only merge when the coupling is meaningful relative to the cluster.
            if candidates[best] >= 2 or len(clusters[cid]) <= 1:
                merge(cid, best)
                merged = True
                break
        if not merged:
            break

    # Step 2: cap the module count by merging the least connected clusters.
    guard = 0
    while len(clusters) > max(1, max_modules) and guard < 500:
        guard += 1
        mapping = snapshot()
        weight = couplings(mapping)
        sizes = {cid: len(paths) for cid, paths in clusters.items()}
        cid = min(clusters, key=lambda c: (sizes[c] + sum(weight.get(c, {}).values()), sizes[c], c))
        candidates = {n: w for n, w in weight.get(cid, {}).items() if n[0] == cid[0] and n != cid}
        if candidates:
            best = max(candidates, key=lambda n: (candidates[n], sizes[n], n))
        else:
            same_group = [c for c in clusters if c[0] == cid[0] and c != cid]
            pool = same_group or [c for c in clusters if c != cid]
            if not pool:
                break
            best = max(pool, key=lambda c: (sizes[c], c))
        merge(cid, best)

    return clusters


def _make_modules(
    repo: Repository,
    dependencies: list[Dependency],
    max_modules: int,
) -> list[Module]:
    locate, labels, order = _group_maps(repo)
    edges = [(d.source, d.target, d.weight) for d in dependencies]
    clusters = _cluster(repo, edges, max_modules)
    mapping = {path: cid for cid, paths in clusters.items() for path in paths}
    by_path = repo.by_path()

    used_ids: set[str] = set()
    id_for: dict[tuple[str, str], str] = {}
    modules: list[Module] = []
    ordered_clusters = sorted(clusters, key=lambda c: (order.index(c[0]) if c[0] in order else 999, c[1]))
    module_order: dict[str, int] = {}
    for index, cid in enumerate(ordered_clusters):
        group_key, directory = cid
        label = labels.get(group_key, group_key)
        base_name = directory if directory else ("(package root)" if group_key not in {"__repo__"} else "(root)")
        base_id = _slug(f"{group_key}-{directory or 'root'}")
        module_id = base_id
        suffix = 2
        while module_id in used_ids:
            module_id = f"{base_id}-{suffix}"
            suffix += 1
        used_ids.add(module_id)
        id_for[cid] = module_id
        module_order[module_id] = index
        files = sorted(clusters[cid], key=lambda p: (-by_path[p].score, p))
        modules.append(
            Module(
                id=module_id,
                name=base_name,
                group=label,
                files=files,
            )
        )
    by_id = {m.id: m for m in modules}
    dep_weights: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for dep in dependencies:
        a, b = mapping.get(dep.source), mapping.get(dep.target)
        if a is None or b is None or a == b:
            continue
        dep_weights[id_for[a]][id_for[b]] += dep.weight
    for module in modules:
        module.depends_on = dict(sorted(dep_weights.get(module.id, {}).items(), key=lambda kv: (-kv[1], kv[0])))
        module.score = sum(by_path[p].score for p in module.files)
    return sorted(modules, key=lambda m: (module_order.get(m.id, 0), -m.score, m.id))


# --------------------------------------------------------------------------- ranking


def _pagerank(files: list[str], edges: list[tuple[str, str, int]], damping: float = 0.85, iterations: int = 30) -> dict[str, float]:
    if not files:
        return {}
    out_weight: dict[str, float] = defaultdict(float)
    incoming: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for source, target, weight in edges:
        if source == target:
            continue
        out_weight[source] += weight
        incoming[target].append((source, float(weight)))
    n = len(files)
    rank = {f: 1.0 / n for f in files}
    for _ in range(iterations):
        dangling = sum(rank[f] for f in files if out_weight.get(f, 0.0) == 0.0)
        new_rank = {f: (1.0 - damping) / n + damping * dangling / n for f in files}
        for target, sources in incoming.items():
            if target not in rank:
                continue
            total = 0.0
            for source, weight in sources:
                if out_weight.get(source, 0.0) > 0:
                    total += rank.get(source, 0.0) * weight / out_weight[source]
            new_rank[target] += damping * total
        rank = new_rank
    return rank


def rank_files(repo: Repository, dependencies: list[Dependency]) -> None:
    """Assign every file a score in [0, 1], an ordinal rank and reasons.

    Weights: import centrality 50%, entry point 20%, size 15%, churn 15%. Test
    files are multiplied by 0.55 so "Start here" favours implementation code.
    """
    files = repo.files
    if not files:
        return
    paths = [f.path for f in files]
    edges = [(d.source, d.target, d.weight) for d in dependencies]
    pr = _pagerank(paths, edges)
    pr_values = [pr.get(p, 0.0) for p in paths]
    pr_max = max(pr_values) or 1.0
    size_logs = [math.log1p(f.size) for f in files]
    size_max = max(size_logs) or 1.0
    churn_max = max((f.churn for f in files), default=0) or 1
    inbound_count: dict[str, int] = defaultdict(int)
    for d in dependencies:
        inbound_count[d.target] += 1

    raw: dict[str, float] = {}
    for record, pr_value, size_log in zip(files, pr_values, size_logs):
        centrality = pr_value / pr_max
        entry = 1.0 if record.is_entry_point else 0.0
        size_norm = size_log / size_max
        churn_norm = record.churn / churn_max
        score = 0.50 * centrality + 0.20 * entry + 0.15 * size_norm + 0.15 * churn_norm
        if record.is_test:
            score *= 0.55
        if not is_code_language(record.language):
            score *= 0.45
        raw[record.path] = score
    top_score = max(raw.values()) or 1.0
    for record in files:
        record.score = raw[record.path] / top_score
        reasons: list[str] = []
        if record.is_entry_point:
            reasons.append("entry point")
        if pr[record.path] >= pr_max * 0.45 and inbound_count.get(record.path, 0) > 0:
            reasons.append(f"imported by {inbound_count[record.path]} file" + ("s" if inbound_count[record.path] != 1 else ""))
        if record.churn > 0 and record.churn >= max(2, int(churn_max * 0.5)):
            reasons.append(f"recently active ({record.churn} of the last {max(repo.git_commits_examined, record.churn, 1)} commits)")
        if size_logs[files.index(record)] >= size_max * 0.85:
            reasons.append(f"one of the largest files ({record.line_count} lines)")
        if record.is_test:
            reasons.append("test file")
        elif is_docs_path(record.path) and not record.is_entry_point:
            reasons.append("documentation")
        record.rank_reasons = reasons

    ranked = sorted(files, key=lambda f: (-f.score, -f.size, f.path))
    for index, record in enumerate(ranked, start=1):
        record.rank = index


def build_graph(repo: Repository, max_modules: int = 36) -> list[Module]:
    dependencies = build_dependencies(repo)
    rank_files(repo, dependencies)
    return _make_modules(repo, dependencies, max_modules)


def module_for_file(modules: list[Module]) -> dict[str, str]:
    return {path: module.id for module in modules for path in module.files}


def shortest_path(edges: list[tuple[str, str]], start: str, goal: str, limit: int = 12) -> list[str] | None:
    """Breadth-first path from *start* to *goal* following import edges."""
    if start == goal:
        return [start]
    adjacency: dict[str, list[str]] = defaultdict(list)
    for source, target in edges:
        adjacency[source].append(target)
    queue: list[list[str]] = [[start]]
    seen = {start}
    while queue:
        path = queue.pop(0)
        if len(path) > limit:
            continue
        for nxt in adjacency.get(path[-1], []):
            if nxt in seen:
                continue
            new_path = path + [nxt]
            if nxt == goal:
                return new_path
            seen.add(nxt)
            queue.append(new_path)
    return None
