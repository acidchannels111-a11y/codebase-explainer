"""Import and symbol extraction.

Python uses the standard-library ``ast`` module. JavaScript, TypeScript/TSX, Go
and Rust use tree-sitter grammars. Other languages are still ingested and
explained; they simply contribute no graph edges. To add a language, implement
a parser function returning ``(raw_imports, symbols)`` and a resolver, then
register both in ``parse_file``.
"""

from __future__ import annotations

import ast
import posixpath
from dataclasses import dataclass, field
from functools import lru_cache

from .models import FileRecord, Repository

JS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".json")
MAX_IMPORT_EDGES_PER_FILE = 40


@dataclass
class ParsedFile:
    language: str
    raw_imports: list[str] = field(default_factory=list)
    resolved: list[str] = field(default_factory=list)
    external: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)


def _norm_join(base_dir: str, spec: str) -> str | None:
    """Join and normalise a repo-relative POSIX path; None if it escapes."""
    joined = posixpath.normpath(posixpath.join(base_dir, spec))
    if joined.startswith("../") or joined == ".." or joined.startswith("/"):
        return None
    return joined


# --------------------------------------------------------------------------- Python


def _python_symbols(tree: ast.AST) -> list[str]:
    names: list[str] = []
    for node in getattr(tree, "body", []):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id.isupper() and len(target.id) > 2:
                    names.append(target.id)
    return list(dict.fromkeys(names))[:40]


def _python_parse(text: str) -> tuple[list[str], list[str], ast.AST | None]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return [], [], None
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            dots = "." * int(node.level or 0)
            imports.append(f"{dots}{node.module or ''}|{','.join(a.name for a in node.names)}")
    return imports, _python_symbols(tree), tree


class PythonResolver:
    def __init__(self, paths: set[str]):
        self.paths = paths
        self.by_module: dict[str, str] = {}
        for path in sorted(paths):
            if not path.endswith(".py"):
                continue
            parts = path[:-3].split("/")
            if parts and parts[0] == "src" and len(parts) > 1:
                parts = parts[1:]
            if parts and parts[-1] == "__init__":
                parts = parts[:-1]
            if parts:
                self.by_module[".".join(parts)] = path

    def _lookup(self, dotted: str, current: str) -> str | None:
        if dotted in self.by_module:
            return self.by_module[dotted]
        # Also accept a package that lives under another source root (lib/, app/).
        suffix = "." + dotted
        matches = [p for m, p in self.by_module.items() if m.endswith(suffix)]
        if len(matches) == 1:
            return matches[0]
        return None

    def resolve(self, current: str, raw: str) -> list[str]:
        targets: list[str] = []
        if "|" in raw:
            module, names = raw.split("|", 1)
            names_list = [n for n in names.split(",") if n]
            dots = len(module) - len(module.lstrip("."))
            body = module[dots:]
            if dots:
                cur_parts = current[:-3].split("/")
                if cur_parts and cur_parts[0] == "src":
                    cur_parts = cur_parts[1:]
                if cur_parts and cur_parts[-1] == "__init__":
                    package = cur_parts[:-1]
                else:
                    package = cur_parts[:-1]
                up = dots - 1
                if up > len(package):
                    return []
                base = package[: len(package) - up] + (body.split(".") if body else [])
                for name in names_list:
                    hit = self._lookup(".".join(base + [name]), current)
                    if hit:
                        targets.append(hit)
                hit = self._lookup(".".join(base), current)
                if hit:
                    targets.append(hit)
            else:
                for name in names_list:
                    hit = self._lookup(f"{body}.{name}" if body else name, current)
                    if hit:
                        targets.append(hit)
                hit = self._lookup(body, current)
                if hit:
                    targets.append(hit)
        else:
            hit = self._lookup(raw, current)
            if hit:
                targets.append(hit)
        return [t for t in dict.fromkeys(targets) if t != current]


# --------------------------------------------------------------------------- JS / TS


@lru_cache(maxsize=8)
def _ts_language(key: str):
    from tree_sitter import Language

    if key == "javascript":
        import tree_sitter_javascript as mod

        return Language(mod.language())
    if key == "typescript":
        import tree_sitter_typescript as mod

        return Language(mod.language_typescript())
    if key == "tsx":
        import tree_sitter_typescript as mod

        return Language(mod.language_tsx())
    if key == "go":
        import tree_sitter_go as mod

        return Language(mod.language())
    if key == "rust":
        import tree_sitter_rust as mod

        return Language(mod.language())
    raise KeyError(key)


@lru_cache(maxsize=8)
def _ts_parser(key: str):
    from tree_sitter import Parser

    return Parser(_ts_language(key))


def _node_text(node) -> str:
    return node.text.decode("utf-8", errors="replace") if node.text is not None else ""


def _walk(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.children))


def _string_value(node) -> str | None:
    """Extract the text of a JS string literal node."""
    if node is None or node.type not in {"string", "template_string"}:
        return None
    for child in node.children:
        if child.type in {"string_fragment", "template_substitution"}:
            if child.type == "string_fragment":
                return _node_text(child)
    raw = _node_text(node).strip()
    if len(raw) >= 2 and raw[0] in "'\"`" and raw[-1] == raw[0]:
        return raw[1:-1]
    return None


def _js_parse(text: str, language: str) -> tuple[list[str], list[str]]:
    key = {"JavaScript": "javascript", "TypeScript": "typescript", "TSX": "tsx"}[language]
    parser = _ts_parser(key)
    tree = parser.parse(text.encode("utf-8"))
    root = tree.root_node
    raw: list[str] = []

    for node in _walk(root):
        if node.type == "import_statement":
            for child in node.children:
                if child.type == "string":
                    value = _string_value(child)
                    if value:
                        raw.append(value)
                    break
        elif node.type == "export_statement":
            source = node.child_by_field_name("source")
            value = _string_value(source) if source is not None else None
            if value:
                raw.append(value)
        elif node.type == "call_expression":
            func = node.child_by_field_name("function")
            args = node.child_by_field_name("arguments")
            if func is not None and _node_text(func) in {"require", "import"} and args is not None:
                for child in args.children:
                    if child.type == "string":
                        value = _string_value(child)
                        if value:
                            raw.append(value)
                        break
        elif node.type == "import_require_clause":
            for child in node.children:
                if child.type == "string":
                    value = _string_value(child)
                    if value:
                        raw.append(value)

    symbols: list[str] = []
    wanted = {
        "function_declaration", "class_declaration", "interface_declaration",
        "type_alias_declaration", "enum_declaration", "abstract_class_declaration",
    }

    def collect_symbols(container) -> None:
        for child in container.children:
            node = child
            if child.type == "export_statement":
                decl = child.child_by_field_name("declaration")
                if decl is not None:
                    node = decl
                elif child.child_by_field_name("source") is not None:
                    continue
            if node.type in wanted:
                name = node.child_by_field_name("name")
                if name is not None:
                    symbols.append(_node_text(name))
            elif node.type == "lexical_declaration" or node.type == "variable_declaration":
                for sub in node.children:
                    if sub.type == "variable_declarator":
                        name = sub.child_by_field_name("name")
                        value = sub.child_by_field_name("value")
                        if name is not None and _node_text(name).isidentifier():
                            if value is None or value.type in {"arrow_function", "function_expression", "call_expression"}:
                                symbols.append(_node_text(name))

    collect_symbols(root)
    return list(dict.fromkeys(raw)), list(dict.fromkeys(symbols))[:40]


def _js_resolve(current: str, raw: str, paths: set[str]) -> tuple[list[str], str | None]:
    if not raw.startswith(".") and not raw.startswith("/"):
        return [], raw
    base_dir = posixpath.dirname(current)
    spec = raw[1:] if raw.startswith("/") else raw
    base = _norm_join(base_dir, spec)
    if base is None:
        return [], None
    candidates: list[str] = [base]
    root, ext = posixpath.splitext(base)
    for wanted in JS_EXTENSIONS:
        candidates.append(root + wanted)
    if ext in {".js", ".jsx", ".mjs", ".cjs"}:
        for wanted in (".ts", ".tsx", ".mts", ".cts"):
            candidates.append(root + wanted)
    for wanted in JS_EXTENSIONS:
        candidates.append(posixpath.join(base, "index" + wanted))
    for candidate in candidates:
        if candidate in paths and candidate != current:
            return [candidate], None
    return [], None


# --------------------------------------------------------------------------- Go


def _go_parse(text: str) -> tuple[list[str], list[str]]:
    parser = _ts_parser("go")
    root = parser.parse(text.encode("utf-8")).root_node
    raw: list[str] = []
    symbols: list[str] = []
    for node in _walk(root):
        if node.type == "import_spec":
            for child in node.children:
                if child.type in {"interpreted_string_literal", "raw_string_literal"}:
                    raw.append(_node_text(child).strip("\"`"))
                    break
        elif node.type == "function_declaration":
            name = node.child_by_field_name("name")
            if name is not None:
                symbols.append(_node_text(name))
        elif node.type == "method_declaration":
            name = node.child_by_field_name("name")
            receiver = node.child_by_field_name("receiver")
            recv = ""
            if receiver is not None:
                inside = [c for c in receiver.children if c.type == "parameter_declaration"]
                if inside:
                    recv = _node_text(inside[0].child_by_field_name("type") or inside[0]).strip("*")
            if name is not None:
                symbols.append(f"{recv}.{_node_text(name)}" if recv else _node_text(name))
        elif node.type == "type_spec":
            name = node.child_by_field_name("name")
            if name is not None:
                symbols.append(_node_text(name))
    return list(dict.fromkeys(raw)), list(dict.fromkeys(symbols))[:40]


def _go_resolve(current: str, raw: str, paths: set[str], go_module: str, go_dirs: dict[str, list[str]]) -> tuple[list[str], str | None]:
    if go_module and (raw == go_module or raw.startswith(go_module + "/")):
        rel = raw[len(go_module):].lstrip("/")
        targets = [p for p in go_dirs.get(rel, []) if p != current]
        if targets:
            return targets[:20], None
        return [], None
    if "." in raw.split("/")[0]:
        return [], raw  # external module path
    # No go.mod module path: fall back to matching a directory suffix.
    parts = raw.split("/")
    for cut in range(len(parts)):
        rel = "/".join(parts[cut:])
        targets = [p for p in go_dirs.get(rel, []) if p != current]
        if targets:
            return targets[:20], None
    return [], None


# --------------------------------------------------------------------------- Rust


def _rust_parse(text: str) -> tuple[list[str], list[str]]:
    parser = _ts_parser("rust")
    root = parser.parse(text.encode("utf-8")).root_node
    raw: list[str] = []
    symbols: list[str] = []
    for node in _walk(root):
        if node.type == "use_declaration":
            raw.append(" ".join(_node_text(node).split()))
        elif node.type == "mod_item":
            name = node.child_by_field_name("name")
            has_body = any(c.type == "declaration_list" for c in node.children)
            if name is not None and not has_body:
                raw.append("mod " + _node_text(name))
        elif node.type in {"function_item", "struct_item", "enum_item", "trait_item", "type_item", "const_item"}:
            name = node.child_by_field_name("name")
            if name is not None:
                symbols.append(_node_text(name))
        elif node.type == "impl_item":
            typ = node.child_by_field_name("type")
            if typ is not None:
                symbols.append(f"impl {_node_text(typ)}")
    return list(dict.fromkeys(raw)), list(dict.fromkeys(symbols))[:40]


def _rust_resolve(current: str, raw: str, paths: set[str]) -> list[str]:
    if raw.startswith("mod "):
        name = raw[4:].strip()
        base_dir = posixpath.dirname(current)
        for candidate in (posixpath.join(base_dir, f"{name}.rs"), posixpath.join(base_dir, name, "mod.rs")):
            if candidate in paths and candidate != current:
                return [candidate]
        return []
    text = raw[len("use "):].strip().rstrip(";").strip()
    if text.startswith("::"):
        text = text[2:]
    # Drop alias and grouped imports; resolve the module path before the braces.
    text = text.split(" as ")[0].strip()
    if "{" in text:
        text = text.split("{", 1)[0].rstrip(":").strip()
    segments = [s for s in text.split("::") if s]
    if not segments or segments[0] in {"std", "core", "alloc"} or (segments[0] not in {"crate", "self", "super"} and len(segments) == 1):
        return []
    targets: list[str] = []
    if segments[0] == "crate":
        stem = segments[1:]
        suffix_candidates = []
        for cut in range(len(stem) + 1):
            part = "/".join(stem[: len(stem) - cut]) if cut < len(stem) else ""
            if not part:
                continue
            suffix_candidates.extend([f"src/{part}.rs", f"src/{part}/mod.rs", f"{part}.rs", f"{part}/mod.rs"])
        for candidate in suffix_candidates:
            hits = [p for p in paths if p == candidate or p.endswith("/" + candidate)]
            if hits:
                targets.extend(h for h in hits if h != current)
                break
        # `use crate::thing;` where thing is an item in the crate root.
        if not targets and len(segments) > 1:
            for candidate in ("src/lib.rs", "src/main.rs"):
                hits = [p for p in paths if p == candidate or p.endswith("/" + candidate)]
                targets.extend(h for h in hits if h != current)
    elif segments[0] in {"self", "super"}:
        base_dir = posixpath.dirname(current)
        depth = 0
        rest = segments[1:]
        while rest and rest[0] == "super":
            depth += 1
            rest = rest[1:]
        while depth > 0:
            base_dir = posixpath.dirname(base_dir)
            depth -= 1
        stem = "/".join(rest)
        candidates = []
        for cut in range(len(rest) + 1):
            part = "/".join(rest[: len(rest) - cut])
            if part:
                candidates.extend([posixpath.join(base_dir, part + ".rs"), posixpath.join(base_dir, part, "mod.rs")])
        candidates.append(posixpath.join(base_dir, "mod.rs"))
        for candidate in candidates:
            if candidate in paths and candidate != current:
                targets.append(candidate)
                break
    return list(dict.fromkeys(t for t in targets if t != current))[:10]


# --------------------------------------------------------------------------- entry point


def parse_file(record: FileRecord, paths: set[str], go_module: str = "", python_resolver: PythonResolver | None = None) -> ParsedFile:
    result = ParsedFile(language=record.language)
    text = record.text
    if record.language == "Python":
        raw, symbols, _ = _python_parse(text)
        resolver = python_resolver or PythonResolver(paths)
        result.raw_imports = raw
        result.symbols = symbols
        for item in raw:
            targets = resolver.resolve(record.path, item)
            if "|" not in item and not targets:
                result.external.append(item)
            result.resolved.extend(targets)
    elif record.language in {"JavaScript", "TypeScript", "TSX"}:
        raw, symbols = _js_parse(text, record.language)
        result.raw_imports = raw
        result.symbols = symbols
        for item in raw:
            targets, external = _js_resolve(record.path, item, paths)
            result.resolved.extend(targets)
            if external:
                result.external.append(external)
    elif record.language == "Go":
        raw, symbols = _go_parse(text)
        result.raw_imports = raw
        result.symbols = symbols
        go_dirs: dict[str, list[str]] = {}
        for p in paths:
            if p.endswith(".go"):
                go_dirs.setdefault(posixpath.dirname(p), []).append(p)
        for item in raw:
            targets, external = _go_resolve(record.path, item, paths, go_module, go_dirs)
            result.resolved.extend(targets)
            if external:
                result.external.append(external)
    elif record.language == "Rust":
        raw, symbols = _rust_parse(text)
        result.raw_imports = raw
        result.symbols = symbols
        for item in raw:
            targets = _rust_resolve(record.path, item, paths)
            if targets:
                result.resolved.extend(targets)
            elif not raw_item_is_local(item):
                if item.startswith("use "):
                    head = item[4:].strip().split("::")[0]
                    if head and head not in {"crate", "self", "super"}:
                        result.external.append(head)
    result.resolved = [t for t in dict.fromkeys(result.resolved) if t != record.path][:MAX_IMPORT_EDGES_PER_FILE]
    result.external = list(dict.fromkeys(result.external))[:40]
    return result


def raw_item_is_local(item: str) -> bool:
    return item.startswith("mod ")


def _go_module_path(repository: Repository) -> str:
    for record in repository.files:
        if record.path == "go.mod":
            for line in record.text.splitlines():
                stripped = line.strip()
                if stripped.startswith("module "):
                    return stripped.split(None, 1)[1].strip().strip('"')
    return ""


def analyze_imports(repository: Repository) -> dict[str, ParsedFile]:
    """Parse every file and attach resolved imports + symbols to FileRecords."""
    paths = {r.path for r in repository.files}
    go_module = _go_module_path(repository)
    resolver = PythonResolver(paths)
    parsed: dict[str, ParsedFile] = {}
    for record in repository.files:
        result = parse_file(record, paths, go_module, resolver)
        record.imports = result.resolved
        record.external_imports = result.external
        record.symbols = result.symbols
        parsed[record.path] = result
    return parsed
