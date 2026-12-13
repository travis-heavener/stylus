from dataclasses import dataclass
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from exception import StylusException
from tools import get_public_path

_OUTPUT_FIELD = re.compile(r"\{([A-Za-z_][A-Za-z_0-9]*)\}")
_PATH_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
_RESERVED_NAME = re.compile(r"(?:aux|con|nul|prn|com[1-9]|lpt[1-9])(?:\.|$)", re.IGNORECASE)
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


# ==== Collection entries ====

@dataclass(frozen=True)
class Entry:
    path: Path
    item: object
    data_file: Path
    template: str
    url: str
    canonical: str


# ==== JSON loading ====

# Returns JSON object w/ unique field names
def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = {}
    for name, value in pairs:
        if name in fields:
            raise ValueError(f"Duplicate JSON field: {name!r}")
        fields[name] = value
    return fields


# Reject Python JSON extensions for non-finite constants
def _reject_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


# Returns entry array from UTF-8 JSON file
def _read_entries(path: Path) -> list:
    try:
        if not path.is_file():
            raise ValueError("Expected a regular file")
        text = path.read_text(encoding="utf-8")
        data = json.loads(
            text, object_pairs_hook=_unique_fields, parse_constant=_reject_constant
        )
    except (OSError, ValueError, RecursionError) as e:
        raise StylusException(f"Cannot read collection data {path}: {e}") from e

    if not isinstance(data, list):
        raise StylusException(f"Expected a JSON array in {path}")
    return data


# ==== Output path validation ====

# Returns site path prefix for collection links
def _site_path(base_address: str) -> str:
    try:
        base = urlsplit(base_address)
        base.port  # Validate optional port
    except ValueError as e:
        raise StylusException(f"Invalid baseAddress for collections: {e}") from e

    if (
        base.scheme not in ("http", "https")
        or not base.hostname
        or base.username is not None
        or base.path.startswith("//")
        or any(c in base_address for c in "\\?#")
        or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in base_address)
    ):
        raise StylusException(
            "Collections require an absolute HTTP(S) baseAddress without credentials, a query, or a fragment"
        )
    return base.path or "/"


# Returns validated output path for entry
def _output_path(pattern: str, item: dict, config) -> Path:
    def substitute(match: re.Match) -> str:
        key = match.group(1)
        value = item.get(key)
        if not isinstance(value, str) or not _SLUG.fullmatch(value):
            raise StylusException(f"Output field '{key}' must be a lowercase URL slug")
        return value

    # Reject unsafe or reserved output names
    relative = _OUTPUT_FIELD.sub(substitute, pattern)
    parts = relative.split("/")
    if any(
        not _PATH_SEGMENT.fullmatch(part) or part.endswith(".") or _RESERVED_NAME.match(part)
        for part in parts
    ):
        raise StylusException(f"Invalid output path: {relative!r}")
    if not relative.endswith(config.build_file_exts):
        raise StylusException(f"Output path must use a configured build extension: {relative!r}")
    if parts[0].lower() == "sitemap.xml":
        raise StylusException(f"Reserved collection output: {relative!r}")

    # Reject collisions w/ sources and alternate directory indexes
    source = Path(config.input_dir).joinpath(*parts)
    candidates = [source]
    if source.name in config.index_files:
        candidates = [source.with_name(name) for name in config.index_files]
    if any(path.exists() or path.is_symlink() for path in candidates):
        raise StylusException(f"Collection output conflicts with source: {relative!r}")
    if any(
        parent.is_symlink() or parent.exists() and not parent.is_dir()
        for parent in source.parents
    ):
        raise StylusException(f"Collection output conflicts with source: {relative!r}")

    # Reject destinations reached through output symlinks
    destination = Path(config.output_dir).joinpath(*parts)
    if destination.resolve() != destination:
        raise StylusException(f"Collection output uses a symlink: {relative!r}")
    return destination


# Keep collection inputs outside copied and mutable build directories
def check_data_path(path: Path, config) -> None:
    for directory in (config.input_dir, config.output_dir, config.backup_dir):
        if path.is_relative_to(directory):
            raise StylusException(
                f"Collection data must be outside input, output, and backup directories: {path}"
            )


# ==== Collection build plan ====

# Returns published entries grouped by collection name
def load_collections(config) -> dict[str, list[Entry]]:
    if not config.collections: return {}

    site_path = _site_path(config.base_address)
    collections = {}
    targets = set()
    routes = set()

    for name, spec in config.collections.items():
        data_file = (config.config_dir / spec["data"]).resolve()
        check_data_path(data_file, config)

        entries = []
        for index, item in enumerate(_read_entries(data_file), start=1):
            try:
                if not isinstance(item, dict):
                    raise StylusException("Expected an object")

                draft = item.get("draft", False)
                if not isinstance(draft, bool):
                    raise StylusException("Draft must be a boolean")
                if draft: continue

                # Reserve paths and URLs case-insensitively for portability
                target = _output_path(spec["output"], item, config)
                target_key = target.as_posix().casefold()
                if target_key in targets:
                    raise StylusException(f"Duplicate collection output: {target}")

                relative = get_public_path(
                    target.relative_to(config.output_dir).as_posix(), config.index_files
                )
                route_key = relative.casefold()
                if route_key in routes:
                    raise StylusException(f"Duplicate collection URL: {site_path + relative}")

                targets.add(target_key)
                routes.add(route_key)
                entries.append(Entry(
                    target, item, data_file, spec["template"],
                    site_path + relative, config.base_address + relative,
                ))
            except StylusException as e:
                raise StylusException(f"Collection '{name}', entry {index} in {data_file}: {e.msg}") from e
        collections[name] = entries

    # Reject overlaps that would use one path as both file and directory
    for entries in collections.values():
        for entry in entries:
            if any(parent.as_posix().casefold() in targets for parent in entry.path.parents):
                raise StylusException(f"Collection outputs conflict: {entry.path}")

    return collections
