"""Stage 5 — render one self-contained, offline HTML report."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

from .models import Analysis, Citation, Claim, FileRecord, Module

ASSETS = Path(__file__).with_name("assets")
TEMPLATE_FILE = "template.html"
CSS_FILE = "report.css"
JS_FILE = "report.js"

PLACEHOLDER_RE = re.compile(r"__(TITLE|REPO_NAME|CSS|JS|DATA_JSON|CONTENT)__")


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def plural(count: int, singular: str, plural_form: str | None = None) -> str:
    return f"{count} {singular if count == 1 else (plural_form or singular + 's')}"


def cite_button(citation: Citation) -> str:
    excerpt = citation.excerpt or "(no excerpt available)"
    aria = f"Show source excerpt from {citation.label()}"
    return (
        f'<button type="button" class="cite" data-file="{esc(citation.file)}" '
        f'data-start="{citation.start_line}" data-end="{citation.end_line}" '
        f'data-excerpt="{esc(excerpt)}" aria-label="{esc(aria)}" title="{esc(citation.label())}">'
        f'<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true"><path d="M6.4 9.6a2.5 2.5 0 0 0 3.5 0l2.3-2.3a2.5 2.5 0 0 0-3.5-3.5L7.5 5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><path d="M9.6 6.4a2.5 2.5 0 0 0-3.5 0L3.8 8.7a2.5 2.5 0 0 0 3.5 3.5l1.2-1.2" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>'
        f'<span>{esc(citation.label())}</span></button>'
    )


def claim_html(claim: Claim, element: str = "p", extra_class: str = "") -> str:
    if not claim.text:
        return f'<{element} class="claim claim-missing {extra_class}">No verified statement was kept for this item.</{element}>'
    cites = "".join(cite_button(c) for c in claim.citations)
    flag = ""
    note = ""
    if claim.status == "uncertain":
        reason = claim.note or "The verifier was not certain this citation proves the claim."
        flag = f'<span class="flag" title="{esc(reason)}">Uncertain</span>'
        note = f'<span class="claim-note">Verifier: {esc(reason)}</span>'
    elif claim.status == "unsupported":
        flag = '<span class="flag flag-danger">Removed</span>'
    cite_block = f'<span class="cites">{cites}</span>' if cites else '<span class="no-cite">No citation</span>'
    return f'<{element} class="claim {extra_class}">{esc(claim.text)}{flag}{note}{cite_block}</{element}>'


def _section_head(number: str, kicker: str, title: str, lede: str = "") -> str:
    lede_html = f'<p class="section-lede">{esc(lede)}</p>' if lede else ""
    return (
        f'<header class="section-head"><p class="kicker"><span class="kicker-num">{esc(number)}</span>{esc(kicker)}</p>'
        f'<h2>{esc(title)}</h2>{lede_html}</header>'
    )


# --------------------------------------------------------------------------- sections


def render_overview(analysis: Analysis) -> str:
    repo = analysis.repository
    narrative = analysis.narrative
    d = repo.detection
    parts = ['<section id="overview" class="section" aria-labelledby="overview-title">']
    parts.append(
        '<header class="section-head"><p class="kicker"><span class="kicker-num">01</span>Overview</p>'
        '<h2 id="overview-title">What this project is</h2></header>'
    )
    parts.append('<div class="overview-grid">')
    parts.append('<div class="overview-main">')
    parts.append('<h3 class="minor-heading">In plain words</h3>')
    parts.append(claim_html(narrative.overview, "p", "lead-claim"))
    parts.append('<h3 class="minor-heading">Who it is for</h3>')
    if narrative.audience:
        parts.append('<div class="audience-list">' + "".join(claim_html(c) for c in narrative.audience) + "</div>")
    else:
        parts.append(
            '<p class="empty-inline">The README and manifests do not explicitly name an audience. '
            "Read the overview and Start here with that question in mind.</p>"
        )
    parts.append("</div>")

    # At-a-glance panel.
    code_files = sum(d.languages.values())
    parts.append('<aside class="fact-card" aria-label="Repository at a glance">')
    parts.append('<p class="fact-kicker">At a glance</p>')
    parts.append('<dl class="fact-list">')
    parts.append(f'<div><dt>Files analysed</dt><dd>{analysis.selected_files}<span> of {analysis.total_files} ingested</span></dd></div>')
    parts.append(f'<div><dt>Modules</dt><dd>{len(analysis.modules)}</dd></div>')
    parts.append(f'<div><dt>Import edges</dt><dd>{len(analysis.dependencies)}</dd></div>')
    parts.append(f'<div><dt>Languages</dt><dd>{len(d.languages)}<span> · {plural(code_files, "code file")}</span></dd></div>')
    parts.append(f'<div><dt>Entry points</dt><dd>{len(d.entry_points)}</dd></div>')
    parts.append(f'<div><dt>History examined</dt><dd>{repo.git_commits_examined}<span> commits{" · shallow clone" if repo.is_shallow else ""}</span></dd></div>')
    parts.append("</dl>")
    if d.languages:
        top = list(d.languages.items())[:5]
        max_count = max(c for _, c in top) or 1
        parts.append('<div class="lang-bars" aria-label="Language mix by file count">')
        for language, count in top:
            width = max(6, round(count / max_count * 100))
            parts.append(
                f'<div class="lang-row"><span class="lang-name">{esc(language)}</span>'
                f'<span class="bar-track"><span class="bar-fill" style="width:{width}%"></span></span>'
                f'<span class="lang-count">{count}</span></div>'
            )
        parts.append("</div>")
    parts.append("</aside>")
    parts.append("</div>")

    # Tech stack band.
    parts.append('<div class="stack-band">')
    parts.append('<div class="stack-head"><h3 class="minor-heading">Tech stack</h3><p class="section-note">Only what manifests, lock-ready config and file types actually show.</p></div>')
    if narrative.tech_stack:
        parts.append('<div class="stack-grid">')
        for claim in narrative.tech_stack:
            text = claim.text
            if ":" in text:
                name, rest = text.split(":", 1)
                parts.append(f'<div class="stack-item"><span class="stack-name">{esc(name.strip())}</span>{claim_html(Claim(rest.strip(), claim.citations, claim.status, claim.note), "p", "stack-detail")}</div>')
            else:
                parts.append(f'<div class="stack-item">{claim_html(claim, "p", "stack-detail")}</div>')
        parts.append("</div>")
    else:
        parts.append('<p class="empty-inline">No technology could be confirmed from the manifests or file types.</p>')
    parts.append("</div>")
    parts.append("</section>")
    return "".join(parts)


def _module_text_list(analysis: Analysis) -> str:
    parts = ['<details class="module-index"><summary>Read module summaries as text</summary><div class="module-text-list">']
    by_path = analysis.repository.by_path()
    for module in analysis.modules:
        parts.append(f'<article class="module-text" id="module-text-{esc(module.id)}">')
        parts.append(f'<p class="module-text-meta">{esc(module.group or "single package")}</p>')
        parts.append(f'<h4>{esc(module.name)} <span class="muted">· {plural(len(module.files), "file")}</span></h4>')
        if module.summary:
            parts.append(claim_html(module.summary.purpose))
            if module.summary.responsibilities:
                parts.append('<ul class="plain-list">' + "".join(f"<li>{claim_html(c, 'div')}</li>" for c in module.summary.responsibilities) + "</ul>")
        deps = [m for m in analysis.modules if m.id in module.depends_on]
        if deps:
            parts.append('<p class="module-text-deps"><span>Depends on:</span> ' + ", ".join(esc(m.name) for m in deps) + "</p>")
    parts.append("</div></details>")
    return "".join(parts)


def render_map(analysis: Analysis) -> str:
    modules = analysis.modules
    parts = ['<section id="map" class="section section-map" aria-labelledby="map-title">']
    parts.append(
        '<header class="section-head"><p class="kicker"><span class="kicker-num">02</span>Architecture</p>'
        '<h2 id="map-title">How the pieces fit</h2>'
        '<p class="section-lede">Each node is a module: a directory cluster, merged by coupling where that makes the map easier to read. '
        "Arrows point from a module to the modules it imports. Drag to pan, scroll or use the buttons to zoom, and select a module for its field note.</p></header>"
    )
    if not modules:
        parts.append('<div class="empty-state"><p>No modules could be built because no text files were ingested.</p></div></section>')
        return "".join(parts)
    parts.append('<div class="map-layout">')
    parts.append('<div class="graph-card">')
    parts.append('<div class="graph-toolbar" role="toolbar" aria-label="Graph controls">')
    parts.append('<div class="graph-legend" id="graph-legend" aria-label="Package groups"></div>')
    parts.append('<div class="graph-buttons">')
    parts.append('<button type="button" class="icon-btn" id="zoom-out" aria-label="Zoom out" title="Zoom out"><svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true"><path d="M5 10h10" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg></button>')
    parts.append('<button type="button" class="icon-btn" id="zoom-in" aria-label="Zoom in" title="Zoom in"><svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true"><path d="M10 5v10M5 10h10" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg></button>')
    parts.append('<button type="button" class="text-btn" id="zoom-fit">Fit</button>')
    parts.append("</div></div>")
    parts.append('<div class="graph-stage" id="graph-stage"><svg id="module-graph" role="img" aria-label="Module dependency graph: select a module node to inspect it in the field note panel"></svg><div class="graph-empty" id="graph-empty" hidden><p>This report has no module graph.</p></div><p class="graph-hint" id="graph-hint">Drag to pan · pinch or scroll to zoom · click a node</p></div>')
    parts.append(_module_text_list(analysis))
    parts.append("</div>")
    parts.append('<aside class="module-panel" id="module-panel" aria-live="polite" aria-label="Selected module field note">')
    parts.append('<div class="panel-empty" id="panel-empty"><p class="panel-kicker">Field note</p><p>Select a module in the map to read its summary, key files and dependencies.</p></div>')
    parts.append("</aside>")
    parts.append("</div>")
    parts.append("</section>")
    return "".join(parts)


def render_start_here(analysis: Analysis) -> str:
    narrative = analysis.narrative
    items = narrative.start_here
    by_path = analysis.repository.by_path()
    parts = ['<section id="start-here" class="section" aria-labelledby="start-title">']
    if items:
        title = f"Read these {plural(len(items), 'file')} first"
    else:
        title = "Start here"
    parts.append(
        '<header class="section-head"><p class="kicker"><span class="kicker-num">03</span>Start here</p>'
        f'<h2 id="start-title">{esc(title)}</h2>'
        '<p class="section-lede">In reading order, chosen by entry-point status, import centrality, size and recent churn. Tests and docs are held back until you know the shape of the code.</p></header>'
    )
    if not items:
        parts.append('<div class="empty-state"><p>No ordered reading list survived verification. Browse the module map or the file index instead.</p></div></section>')
        return "".join(parts)
    parts.append('<ol class="start-list">')
    for item in items:
        record = by_path.get(item.file)
        parts.append('<li class="start-card">')
        parts.append(f'<div class="start-number" aria-hidden="true">{item.order:02d}</div>')
        parts.append('<div class="start-body">')
        parts.append(f'<div class="start-file-row"><button type="button" class="file-chip file-chip-lg" data-jump-file="{esc(item.file)}">{esc(item.file)}</button>')
        if record:
            badges = []
            if record.is_entry_point:
                badges.append('<span class="badge badge-accent">entry point</span>')
            if record.is_test:
                badges.append('<span class="badge">test</span>')
            badges.append(f'<span class="badge">{esc(record.language)}</span>')
            badges.append(f'<span class="badge">{plural(record.line_count, "line")}</span>')
            parts.append("".join(badges))
        parts.append("</div>")
        parts.append(claim_html(item.why, "div", "start-why"))
        if record and record.summary and record.summary.key_points:
            parts.append('<details class="start-more"><summary>What is inside this file</summary><ul class="plain-list">')
            for point in record.summary.key_points[:3]:
                parts.append(f"<li>{claim_html(point, 'div')}</li>")
            parts.append("</ul></details>")
        parts.append("</div></li>")
    parts.append("</ol></section>")
    return "".join(parts)


def render_glossary(analysis: Analysis) -> str:
    narrative = analysis.narrative
    parts = ['<section id="glossary" class="section" aria-labelledby="glossary-title">']
    parts.append(
        '<header class="section-head"><p class="kicker"><span class="kicker-num">04</span>Glossary</p>'
        '<h2 id="glossary-title">Words this project uses</h2>'
        '<p class="section-lede">Project-specific types and terms, not general programming vocabulary. Each definition points at where it is defined or explained.</p></header>'
    )
    if not narrative.glossary:
        parts.append('<div class="empty-state"><p>No project-specific terms could be extracted with confidence. The file and module summaries are the best place to look.</p></div></section>')
        return "".join(parts)
    parts.append('<dl class="glossary-grid">')
    for entry in narrative.glossary:
        parts.append(f'<div class="term-card"><dt>{esc(entry.term)}</dt><dd>{claim_html(entry.definition)}</dd></div>')
    parts.append("</dl></section>")
    return "".join(parts)


def render_runbook(analysis: Analysis) -> str:
    rb = analysis.runbook
    parts = ['<section id="runbook" class="section section-runbook" aria-labelledby="runbook-title">']
    parts.append(
        '<header class="section-head"><p class="kicker"><span class="kicker-num">05</span>Run, build, test</p>'
        '<h2 id="runbook-title">Commands that actually exist</h2>'
        '<p class="section-lede">Copied from the README, Makefile and CI configuration — never composed. Each command links to the exact line it came from.</p></header>'
    )
    if rb.notes:
        parts.append('<div class="notice">' + "".join(claim_html(n) for n in rb.notes) + "</div>")
    columns = [
        ("install", "Install", "Get dependencies in place"),
        ("run", "Run", "Start the app, CLI or example"),
        ("build", "Build", "Compile or package the project"),
        ("test", "Test", "Run the test suite"),
    ]
    parts.append('<div class="runbook-grid">')
    for key, label, hint in columns:
        claims = getattr(rb, key)
        parts.append(f'<div class="runbook-card" id="runbook-{key}"><div class="runbook-head"><h3>{esc(label)}</h3><p>{esc(hint)}</p></div>')
        if not claims:
            parts.append(f'<p class="empty-inline">No {esc(label.lower())} command was found in the README, Makefile or CI config.</p>')
        else:
            for claim in claims:
                cites = "".join(cite_button(c) for c in claim.citations)
                parts.append(
                    '<div class="command-block"><div class="command-row">'
                    f'<pre><code>{esc(claim.text)}</code></pre>'
                    f'<button type="button" class="copy-btn" data-copy="{esc(claim.text)}" aria-label="Copy command">Copy</button></div>'
                    f'<div class="command-cites">{cites}</div></div>'
                )
        parts.append("</div>")
    parts.append("</div></section>")
    return "".join(parts)


def render_data_flow(analysis: Analysis) -> str:
    narrative = analysis.narrative
    parts = ['<section id="data-flow" class="section" aria-labelledby="flow-title">']
    parts.append(
        '<header class="section-head"><p class="kicker"><span class="kicker-num">06</span>Data flow</p>'
        '<h2 id="flow-title">Follow a request through the code</h2>'
        '<p class="section-lede">Traces follow real import edges from a detected entry point, with each stop explained by its cited summary. '
        "Import order is static structure, not a recorded runtime call stack.</p></header>"
    )
    if not narrative.data_flow:
        parts.append('<div class="empty-state"><p>No trace could be built, usually because no entry point or import edges were found. Check the module map for the dependency shape.</p></div></section>')
        return "".join(parts)
    for flow in narrative.data_flow:
        parts.append('<article class="flow-card">')
        parts.append(f'<h3>{esc(flow.title)}</h3>')
        parts.append(claim_html(flow.summary, "p", "flow-summary"))
        if flow.steps:
            parts.append('<ol class="flow-steps">')
            for step in flow.steps:
                file_chip = ""
                if step.file:
                    file_chip = f'<button type="button" class="file-chip" data-jump-file="{esc(step.file)}">{esc(step.file)}</button>'
                cites = "".join(cite_button(c) for c in step.citations)
                flag = ""
                note = ""
                if step.status == "uncertain":
                    flag = '<span class="flag">Uncertain</span>'
                parts.append(
                    '<li class="flow-step"><div class="step-marker" aria-hidden="true"></div><div class="step-body">'
                    f'{file_chip}<p class="claim">{esc(step.text)}{flag}{cites}</p></div></li>'
                )
            parts.append("</ol>")
        parts.append("</article>")
    parts.append("</section>")
    return "".join(parts)


def render_extend(analysis: Analysis) -> str:
    narrative = analysis.narrative
    parts = ['<section id="extend" class="section" aria-labelledby="extend-title">']
    parts.append(
        '<header class="section-head"><p class="kicker"><span class="kicker-num">07</span>Extension points</p>'
        '<h2 id="extend-title">Where do I add X?</h2>'
        '<p class="section-lede">The changes a new contributor is asked for most often, mapped to the place in this repository that owns them.</p></header>'
    )
    if not narrative.where_to_add:
        parts.append('<div class="empty-state"><p>No extension points could be confirmed from the sources. The module map and Start here list are the best entry points.</p></div></section>')
        return "".join(parts)
    parts.append('<div class="extend-grid">')
    for index, item in enumerate(narrative.where_to_add, start=1):
        where_html = f'<button type="button" class="file-chip" data-jump-file="{esc(item.where)}">{esc(item.where)}</button>' if item.where else ""
        parts.append(
            f'<article class="extend-card"><span class="extend-num" aria-hidden="true">{index:02d}</span>'
            f'<h3>{esc(item.task)}</h3><div class="extend-where">{where_html}</div>'
            f'{claim_html(item.how)}</article>'
        )
    parts.append("</div></section>")
    return "".join(parts)


def render_files(analysis: Analysis, data: dict) -> str:
    files = [f for f in analysis.repository.files if f.selected]
    files.sort(key=lambda f: (f.rank if f.rank > 0 else 10**9, f.path))
    parts = ['<section id="files" class="section" aria-labelledby="files-title">']
    parts.append(
        '<header class="section-head"><p class="kicker"><span class="kicker-num">08</span>File index</p>'
        '<h2 id="files-title">The ranked source map</h2>'
        '<p class="section-lede">Every analysed file in importance order: 50% import centrality, 20% entry point, 15% size and 15% recent churn, with test files weighted down. '
        "Use the search box to jump straight to one.</p></header>"
    )
    if not files:
        parts.append('<div class="empty-state"><p>No files were analysed.</p></div></section>')
        return "".join(parts)
    parts.append('<div class="table-wrap"><table class="file-table"><thead><tr><th scope="col">#</th><th scope="col">File</th><th scope="col">Language</th><th scope="col">Lines</th><th scope="col">Importance</th><th scope="col">What it is for</th></tr></thead><tbody>')
    for record in files:
        tags = []
        if record.is_entry_point:
            tags.append('<span class="badge badge-accent">entry</span>')
        if record.is_test:
            tags.append('<span class="badge">test</span>')
        score_pct = max(0, min(100, round(record.score * 100)))
        summary_html = claim_html(record.summary.purpose, "div", "file-purpose") if record.summary else '<span class="muted">No summary (outside the analysis budget).</span>'
        parts.append(
            f'<tr id="file-row-{record.rank}" data-file-path="{esc(record.path)}">'
            f'<td class="num">{record.rank}</td>'
            f'<td class="file-cell"><span class="file-path">{esc(record.path)}</span>{"".join(tags)}</td>'
            f'<td>{esc(record.language)}</td><td class="num">{record.line_count}</td>'
            f'<td><span class="score"><span class="score-bar"><span style="width:{score_pct}%"></span></span><span class="num">{record.score:.2f}</span></span></td>'
            f'<td>{summary_html}</td></tr>'
        )
    parts.append("</tbody></table></div></section>")
    return "".join(parts)


def render_method(analysis: Analysis) -> str:
    v = analysis.verification
    repo = analysis.repository
    parts = ['<section id="method" class="section" aria-labelledby="method-title">']
    parts.append(
        '<header class="section-head"><p class="kicker"><span class="kicker-num">09</span>Method &amp; coverage</p>'
        '<h2 id="method-title">How this guide was made</h2></header>'
    )
    if analysis.mode == "offline":
        banner = (
            "<strong>Offline extractive report.</strong> No language model was called. File and module summaries are assembled "
            "from source lines, docstrings, README prose and manifests; the repository guide is built from those facts. "
            "Every statement is tied to a file and line range, and a second pass re-checked each citation against the source."
        )
    else:
        banner = (
            f"<strong>Model-written report, verified.</strong> Summaries and the guide were written by <code>{esc(analysis.model)}</code>. "
            f"A second pass then checked each claim against its cited excerpts (verifier: <code>{esc(v.verifier_model or analysis.model)}</code>); "
            "unsupported claims were removed and uncertain ones are flagged in place."
        )
    parts.append(f'<div class="method-banner"><p>{banner}</p></div>')
    parts.append('<dl class="stats-grid">')
    stats = [
        ("Claims checked", str(v.total_claims)),
        ("Supported", str(v.supported)),
        ("Kept, flagged uncertain", str(v.uncertain)),
        ("Removed as unsupported", str(v.removed)),
        ("Invalid citations dropped", str(v.invalid_citations)),
        ("Cache hits on this run", str(analysis.cached_summaries)),
        ("Model calls", str(analysis.llm_calls)),
        ("Tokens (in / out)", f"{analysis.llm_input_tokens:,} / {analysis.llm_output_tokens:,}"),
        ("Estimated cost", f"${analysis.estimated_cost_usd:.4f}"),
        ("Actual cost", f"${analysis.actual_cost_usd:.4f}"),
    ]
    for label, value in stats:
        parts.append(f'<div class="stat"><dt>{esc(label)}</dt><dd>{esc(value)}</dd></div>')
    parts.append("</dl>")
    parts.append('<div class="method-grid">')
    parts.append('<div class="method-card"><h3>Verification method</h3>')
    parts.append(f'<p>{esc(v.method)}.</p>')
    parts.append('<p class="muted">Files were parsed for imports and symbols, clustered into modules, and ranked. '
                 'Churn uses the commits available in this checkout'
                 + (" (this was a shallow clone, so history is partial)" if repo.is_shallow else "")
                 + ".</p></div>")
    parts.append('<div class="method-card"><h3>Coverage and limits</h3>')
    parts.append(f'<p>{analysis.selected_files} of {analysis.total_files} ingested files were analysed in detail. '
                 f'{len(modules_safe(analysis))} modules were built over all ingested files. Skipped sources: lockfiles, generated and vendored directories, '
                 'binaries, files over the size limit, and symlinks.</p>')
    if repo.readme_path:
        parts.append(f'<p class="muted">README in use: <code>{esc(repo.readme_path)}</code>.</p>')
    parts.append("</div>")
    parts.append("</div>")
    if repo.warnings:
        parts.append('<div class="method-card warning-card"><h3>Run notes</h3><ul class="plain-list">')
        for warning in repo.warnings:
            parts.append(f"<li>{esc(warning)}</li>")
        parts.append("</ul></div>")
    if repo.skipped:
        parts.append(f'<details class="skipped-list"><summary>Skipped files and directories ({len(repo.skipped)})</summary><ul class="plain-list">')
        for entry in repo.skipped[:60]:
            parts.append(f'<li><code>{esc(entry["path"])}</code> — {esc(entry["reason"])}</li>')
        if len(repo.skipped) > 60:
            parts.append(f"<li>… and {len(repo.skipped) - 60} more</li>")
        parts.append("</ul></details>")
    parts.append("</section>")
    return "".join(parts)


def modules_safe(analysis: Analysis):
    return analysis.modules


def render_content(analysis: Analysis, data: dict) -> str:
    repo = analysis.repository
    narrative = analysis.narrative
    d = repo.detection
    facts = []
    if d.languages:
        facts.append(("Top language", next(iter(d.languages))))
    if d.frameworks:
        facts.append(("Frameworks", ", ".join(f["name"] for f in d.frameworks[:3])))
    facts.append(("Modules", str(len(analysis.modules))))
    facts.append(("Files analysed", f"{analysis.selected_files} of {analysis.total_files}"))

    parts: list[str] = []
    parts.append('<section class="hero" aria-labelledby="hero-title">')
    parts.append('<div class="hero-grid">')
    parts.append('<div class="hero-copy">')
    parts.append(f'<p class="hero-eyebrow">A field guide to <span class="hero-repo-source">{esc(repo.name)}</span></p>')
    parts.append(f'<h1 id="hero-title">{esc(repo.name)}</h1>')
    parts.append(claim_html(narrative.overview, "p", "hero-lede"))
    parts.append('<div class="hero-actions">')
    parts.append('<a class="btn btn-primary" href="#map">Explore the map</a>')
    parts.append('<a class="btn btn-ghost" href="#start-here">Start reading</a>')
    parts.append("</div>")
    parts.append('<div class="hero-facts">')
    for label, value in facts:
        parts.append(f'<div class="hero-fact"><span>{esc(label)}</span><strong>{esc(value)}</strong></div>')
    parts.append("</div></div>")

    parts.append('<aside class="hero-note" aria-label="How to use this guide">')
    parts.append('<p class="note-kicker">How to read this</p>')
    parts.append('<ol class="how-list">')
    parts.append('<li><span>1</span><div><strong>Get the shape</strong><p>Skim the overview, then play with the module map.</p></div></li>')
    parts.append('<li><span>2</span><div><strong>Read in order</strong><p>Open the five Start here files; each reason explains why it earns its place.</p></div></li>')
    parts.append('<li><span>3</span><div><strong>Trace a path</strong><p>Follow one data-flow trace before you change anything.</p></div></li>')
    parts.append("</ol>")
    parts.append('<p class="note-foot">Every statement carries a citation. Select a citation chip to see the exact source lines.</p>')
    parts.append("</aside>")
    parts.append("</div></section>")

    parts.append(render_overview(analysis))
    parts.append(render_map(analysis))
    parts.append(render_start_here(analysis))
    parts.append(render_glossary(analysis))
    parts.append(render_runbook(analysis))
    parts.append(render_data_flow(analysis))
    parts.append(render_extend(analysis))
    parts.append(render_files(analysis, data))
    parts.append(render_method(analysis))
    return "\n".join(parts)


def render_report(analysis: Analysis) -> str:
    data = analysis.to_report_dict()
    # Inline JSON must not be able to close the script element or start a comment.
    json_text = (
        json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    template = (ASSETS / TEMPLATE_FILE).read_text(encoding="utf-8")
    css = (ASSETS / CSS_FILE).read_text(encoding="utf-8")
    js = (ASSETS / JS_FILE).read_text(encoding="utf-8")
    content = render_content(analysis, data)
    title = f"{analysis.repository.name} — Codebase Explainer"
    mapping = {
        "TITLE": esc(title),
        "REPO_NAME": esc(analysis.repository.name),
        "CSS": css,
        "JS": js,
        "DATA_JSON": json_text,
        "CONTENT": content,
    }
    return PLACEHOLDER_RE.sub(lambda m: mapping[m.group(1)], template)
