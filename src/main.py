#!/usr/bin/env python3

"""

Author: Travis Heavener
Date: April 23, 2026

"""

from hashlib import sha256
import json
import os
from pathlib import Path
from stat import S_ISREG
from time import time
import traceback

from args import init_argparser
from auditor import audit_html
from collections_data import Entry, load_collections
from config import get_config, load_config
from exception import StylusException
from injector import HtmlRenderer
from logger import *
from tools import *


# ==== HTML build ====

# Returns paths written by HTML build
def build_pages(
    config,
    renderer: HtmlRenderer,
    entries: dict[Path, Entry],
    updated_files: tuple[str],
) -> tuple[str, ...]:
    input_dir = Path(config.input_dir)
    output_dir = Path(config.output_dir)
    changed = {Path(path) for path in updated_files if path.endswith(config.build_file_exts)}

    # Load previous outputs and collect new render hashes
    manifest = config.manifest
    old_hashes = manifest.data.get("collectionHashes", {})
    previous_generated = manifest.get_generated_paths()
    new_hashes = {}
    built = []

    # Revisit pages that previously rendered collections
    pages = changed.copy()
    for relative in old_hashes.keys() - previous_generated:
        if not relative.endswith(config.build_file_exts): continue

        destination = manifest.output_path(output_dir, relative)
        if (input_dir / relative).is_file():
            pages.add(destination)

    def write_page(destination: Path, body: str, track: bool, generated: bool = False) -> None:
        relative = destination.relative_to(output_dir).as_posix()
        contents = body.encode("utf-8")

        if track:
            # Verify collection output ownership and file type
            manifest.output_path(output_dir, relative)
            try:
                current = destination.stat()
            except FileNotFoundError:
                current = None

            if current is not None:
                if generated and relative not in previous_generated:
                    raise StylusException(f"Collection output already exists: {relative!r}")
                if not S_ISREG(current.st_mode) or current.st_nlink != 1:
                    raise StylusException(f"Collection output is not an ordinary unshared file: {relative!r}")

            # Preserve unchanged output, including downstream minification
            digest = sha256(contents).hexdigest()
            new_hashes[relative] = digest
            if current is not None and destination not in changed and old_hashes.get(relative) == digest:
                return

        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(contents)
        built.append(str(destination))
        vlog(f"Built {destination}")

    # Render source pages w/ updated collection data
    for destination in sorted(pages):
        source = input_dir / destination.relative_to(output_dir)
        body = source.read_text(encoding="utf-8")
        rendered, uses_collection = renderer.render(body, destination)
        write_page(destination, rendered, uses_collection)

    # Render generated pages after checking for alternate indexes
    for destination, entry in entries.items():
        if destination.name in config.index_files:
            for name in config.index_files:
                other = destination.with_name(name)
                if other != destination and (other.exists() or other.is_symlink()):
                    raise StylusException(f"Collection output conflicts with another index: {other}")

        write_page(destination, renderer.render_entry(entry), track=True, generated=True)

    config.manifest.data["collectionHashes"] = new_hashes
    return tuple(built)


# ==== Build lifecycle ====

# Returns build exit code
def main() -> int:
    # Debug profiling
    start = time()

    # Load arguments
    init_argparser()

    # Load config
    try:
        load_config()
        config = get_config()
    except FileNotFoundError as e:
        err(f"Failed to load config file\nFileNotFoundError: {e}")
        exit(1)
    except json.decoder.JSONDecodeError as e:
        err(f"Failed to load config file\nJSONDecodeError: {e}")
        exit(1)

    try:
        init_backup_state()

        # Plan collection outputs before writing files
        collections = load_collections(config)
        components = read_components()
        renderer = HtmlRenderer(collections, components)
        output_dir = Path(config.output_dir)
        entries = {entry.path: entry for items in collections.values() for entry in items}
        generated_paths = {path.relative_to(output_dir).as_posix() for path in entries}

        # Copy source and prune deleted ordinary pages
        updated_files = copy_source(generated_paths, components)
        config.manifest.prune(config)

        # Render source and collection pages
        updated_build_files = build_pages(config, renderer, entries, updated_files)
        config.manifest.data["generatedPaths"] = sorted(generated_paths)

        # Audit changed pages
        if updated_build_files:
            if not get_args().a:
                audit_html(updated_build_files)
            else:
                warn("Skipping HTML audit")

        # Build sitemap after retiring obsolete outputs
        sitemap_path = os.path.join( config.output_dir, "sitemap.xml" )
        if config.generate_sitemap:
            files = [str(p) for p in Path(config.output_dir).rglob("*") if p.is_file()]
            sitemap_files = tuple(
                f for f in files
                if f.endswith(config.sitemap_file_exts)
            )
            build_sitemap(sitemap_path, sitemap_files)
        else:
            if os.path.exists( sitemap_path ):
                os.remove( sitemap_path )
            config.manifest.remove(os.path.abspath(sitemap_path))

        # Persist manifest after successful build
        if config.manifest.export() == 1:
            restore_output_from_backup()
            return 1

        # Log success
        log(f"Build success ({round(time() - start)}s).")
        return 0
    except KeyboardInterrupt:
        err(f"\nBuild interrupted by user ({round(time() - start)}s).")
        restore_output_from_backup()
        return 130
    except Exception as e:
        err(f"Build failed ({round(time() - start)}s):")

        if isinstance(e, StylusException):
            err(e.msg)
        else:
            traceback.print_exc()

        # Restore backup
        restore_output_from_backup()
        return 1

if __name__ == "__main__":
    status = main()

    # Remove backup contents only if restoration did not fail (H8)
    try:
        from tools import should_preserve_backup
        if not should_preserve_backup():
            config = get_config()
            if config and config.backup_dir:
                backup_dir = Path(config.backup_dir)
                if backup_dir.exists(): shutil.rmtree(backup_dir)
    except Exception:
        pass

    exit(status)
