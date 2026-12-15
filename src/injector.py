from dataclasses import replace
from datetime import datetime
from html import escape
from pathlib import Path
import re
from uuid import uuid4

from collections_data import Entry, check_data_path
from config import get_config
from exception import StylusException
from tools import ComponentSource, DATETIME_PATTERN, TEXTFILE_PATTERN, resolve_text_file_path


# ==== Component directive patterns ====

_DIRECTIVE = re.compile(
    r'(?P<indent>^[ \t]*)?<\$\s*(?:'
    r'(?P<component>[^:"\x27\s/>]+)|'
    r'(?P<value>Value|HtmlFile)\s*:\s*"(?P<key>[^"]+)"|'
    r'Each\s*:\s*"(?P<collection>[^"]+)"\s*,\s*"(?P<template>[^"]+)"'
    r')\s*/\s*>', re.MULTILINE
)
_UNRESOLVED = re.compile(r"<\$\s*([^>]+?)\s*/?\s*>")


# ==== Scoped HTML rendering ====

class HtmlRenderer:
    def __init__(self, collections: dict[str, list[Entry]], components: dict[str, ComponentSource]):
        self.config = get_config()
        self.collections = collections
        self.components = components
        self.prepared = {}

        # Verify template names even for empty collections
        for spec in self.config.collections.values():
            self._component(spec["template"])

    def _component(self, name: str) -> str:
        if name not in self.components:
            raise StylusException(f"Invalid component: {name!r}")
        return self.components[name].text

    # Returns rendered HTML for one collection entry
    def render_entry(self, entry: Entry) -> str:
        body, _ = self.render(self._component(entry.template), entry.path, entry)
        return body

    def render(self, body: str, path: Path, entry: Entry | None = None) -> tuple[str, bool]:
        stack = (entry.template,) if entry else ()
        fragments = []
        marker = None
        uses_collection = False

        # Resolve URLs and nested fields from current entry
        def resolve(key: str, context: Entry | None):
            if context is None:
                raise StylusException(f"'{key}' requires a collection entry")
            if key == "route.url":
                return context.url
            if key == "route.canonical":
                return context.canonical

            namespace, *fields = key.split(".")
            value = context.item
            if namespace != "item":
                raise StylusException(f"Unknown collection field: {key!r}")

            for field in fields:
                if not isinstance(value, dict) or field not in value:
                    raise StylusException(f"Unknown collection field: {key!r}")
                value = value[field]
            return value

        # Expand nested components w/ cycle detection
        def component(name: str, context: Entry | None, ancestors: tuple[str, ...]) -> str:
            if name in ancestors or len(ancestors) >= 50:
                raise StylusException(f"Circular or excessively nested component reference: {name!r}")

            # Cache context-independent pseudo expansion once per build
            if name not in self.prepared:
                self.prepared[name] = inject_pseudos(None, self._component(name), component_name=name)

            return expand(self.prepared[name], context, (*ancestors, name))

        # Dispatch directives while preserving component indentation
        def expand(source: str, context: Entry | None, ancestors: tuple[str, ...]) -> str:
            def directive(match: re.Match) -> str:
                nonlocal marker, uses_collection

                if name := match["component"]:
                    rendered = component(name, context, ancestors)

                elif name := match["collection"]:
                    # Track named collections for subsequent incremental builds
                    template = match["template"]
                    self._component(template)

                    if name in self.collections:
                        uses_collection = True
                        items = self.collections[name]
                    elif name == "item" or name.startswith("item."):
                        # Bind array element while preserving article route
                        values = resolve(name, context)
                        if not isinstance(values, list):
                            raise StylusException(f"Expected an array for Each: {name!r}")
                        items = (replace(context, item=value) for value in values)
                    else:
                        raise StylusException(f"Unknown collection: {name!r}")

                    rendered = "\n".join(
                        component(template, item, ancestors) for item in items
                    )

                else:
                    key = match["key"]
                    value = resolve(key, context)

                    if match["value"] == "Value":
                        if not isinstance(value, (str, int, float, bool)):
                            raise StylusException(f"Expected a scalar for Value: {key!r}")
                        rendered = escape(str(value), quote=True)
                    else:
                        if not isinstance(value, str) or not value.strip() or Path(value).anchor:
                            raise StylusException(f"Expected a relative file path for HtmlFile: {key!r}")

                        # Resolve fragment inside collection data directory
                        root = context.data_file.parent
                        fragment_path = (root / value).resolve()
                        if not fragment_path.is_relative_to(root):
                            raise StylusException(f"HtmlFile escapes the collection data directory: {value!r}")
                        check_data_path(fragment_path, self.config)

                        # Read only regular HTML fragments
                        if fragment_path.suffix.lower() not in (".html", ".htm"):
                            raise StylusException(f"HtmlFile requires an .html or .htm fragment: {value!r}")
                        if not fragment_path.is_file():
                            raise StylusException(
                                f"Cannot read HtmlFile {fragment_path}: expected a regular file"
                            )

                        try:
                            fragment = fragment_path.read_text(encoding="utf-8")
                        except (OSError, UnicodeError) as e:
                            raise StylusException(f"Cannot read HtmlFile {fragment_path}: {e}") from e

                        # Hold raw fragment until directive processing finishes
                        if marker is None:
                            marker = f"__stylus_html_{uuid4().hex}_"
                        rendered = f"{marker}{len(fragments)}__"
                        fragments.append(inject_cache_bust(str(path), fragment))

                indent = match["indent"] or ""
                return indent + rendered.replace("\n", "\n" + indent)

            return _DIRECTIVE.sub(directive, source)

        try:
            # Expand directives before checking for unresolved syntax
            body = inject_pseudos(str(path), expand(body, entry, stack))
            if leftover := _UNRESOLVED.search(body):
                raw = leftover.group(1).strip().removesuffix("/").strip()
                raise StylusException(f"Invalid component: {raw!r}")

            # Restore literal HTML without changing fragment indentation
            if marker is not None:
                body = re.sub(marker + r"(\d+)__", lambda m: fragments[int(m[1])], body)

            return body, uses_collection
        except StylusException as e:
            raise StylusException(f"{path}: {e.msg}") from e


# ==== Legacy pseudo-components and cache busting ====

__cachebust_attr_pattern = re.compile( r"""\$stylus-cache-bust-([A-Za-z_:][\w:.-]*)\s*=\s*(["'])((?:\\.|(?!\2).)*)\2""" )
def inject_pseudos(current_path: str | None, body: str, component_name: str | None = None) -> str:
    config = get_config()

    # Datetime pseudos
    body = DATETIME_PATTERN.sub(
        lambda m: datetime.now().strftime(m.group(1)),
        body
    )

    # TextFile pseudos
    try:
        def read_text(path: str) -> str:
            resolved_path = resolve_text_file_path(config.text_files_dir, path)
            with open(resolved_path, "r") as f:
                return f.read()

        body = TEXTFILE_PATTERN.sub(
            lambda f: read_text(f.group(1)),
            body
        )
    except FileNotFoundError as e:
        raise StylusException(f"Failed to resolve TextFile pseudo-component\nFileNotFoundError: {e}")

    return inject_cache_bust(current_path, body, component_name)


# Resolve cache-bust attributes without expanding other pseudo-components
def inject_cache_bust(current_path: str | None, body: str, component_name: str | None = None) -> str:
    config = get_config()

    # Cache bust pseudo-attributes
    try:
        input_dir = Path(config.input_dir).resolve()
        output_dir = Path(config.output_dir).resolve()

        def resolve_cache_bust_path(match: re.Match, attr_path: str) -> Path:
            # Strip hash & query string
            if "?" in attr_path: attr_path = attr_path[ :attr_path.index("?") ]
            if "#" in attr_path: attr_path = attr_path[ :attr_path.index("#") ]

            # Web-root relative paths
            if attr_path.startswith("/"):
                target = (input_dir / attr_path.removeprefix("/")).resolve()
            else:
                # Paths relative to current_path
                nonlocal current_path
                if current_path is None:
                    raise StylusException(
                        f"Cannot use Cache Bust pseudo-attribute w/ relative path in component.\n"
                        "Use absolute paths for cache busting in components.\n"
                        f"Context:\n  {match.group()}"
                    )

                current_file = Path(current_path).resolve()
                current_rel_parent = current_file.parent.relative_to(output_dir)
                source_parent = input_dir / current_rel_parent
                target = (source_parent / attr_path).resolve()

            if not target.is_relative_to(input_dir):
                raise StylusException(
                    "Failed to resolve Cache Bust pseudo-attribute (path escapes input directory)\n"
                    f"Source: {(component_name + ' (Component)') if current_path is None else current_path}\n"
                    f"Context:\n  {match.group()}"
                )

            if not target.exists():
                raise FileNotFoundError(f"'{target}' does not exist")

            if target.is_dir():
                for idx in config.index_files:
                    try:
                        candidate = (target / idx).resolve()
                        if candidate.is_file():
                            target = candidate
                            break
                    except (OSError, RuntimeError):
                        continue

            if not target.is_relative_to(input_dir):
                raise StylusException(
                    "Failed to resolve Cache Bust pseudo-attribute (path escapes input directory)\n"
                    f"Source: {(component_name + ' (Component)') if current_path is None else current_path}\n"
                    f"Context:\n  {match.group()}"
                )

            return target

        def replace_cache_bust(match: re.Match) -> str:
            attr, quote, path = match.groups()

            try:
                target_path = resolve_cache_bust_path(match, path)
                mod = int( target_path.stat().st_mtime * 1000 )
            except FileNotFoundError as e:
                raise StylusException(
                    "Failed to resolve Cache Bust pseudo-attribute (file not found)\n"
                    f"Source: {(component_name + ' (Component)') if current_path is None else current_path}\n"
                    f"Context:\n  {match.group()}"
                )

            # Isolate URL hash, if exists
            if "#" in path:
                base_path, hash_part = path.split("#", 1)
                hash_part = f"#{hash_part}"
            else:
                base_path = path
                hash_part = ""

            # Check & append cache-bust param
            if "?" in base_path:
                updated_base = f"{base_path}&_m={mod}"
            else:
                updated_base = f"{base_path}?_m={mod}"

            # Rebuild path w/ new query string & hash
            return f"{attr}={quote}{updated_base}{hash_part}{quote}"

        body = __cachebust_attr_pattern.sub(replace_cache_bust, body)
    except FileNotFoundError as e:
        raise StylusException(f"Failed to resolve Cache Bust pseudo-attribute\nFileNotFoundError: {e}")

    return body
