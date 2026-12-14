import json
from pathlib import Path
import os
import shutil
import sys

from args import get_args
from logger import *
from manifest import Manifest

# Returns all paths that are nested or are relative to one-another (including those that match)
def _get_nested_paths(*path_strs: list[str]) -> tuple[Path]:
    paths = tuple([ Path(p).expanduser().resolve() for p in path_strs ])
    invalid_paths = set()

    for i, A in enumerate(paths):
        for j, B in enumerate(paths):
            if i == j: continue

            # Verify non-cyclical
            if A.is_relative_to(B) or B.is_relative_to(A):
                invalid_paths.add(A)
                invalid_paths.add(B)

    # Return conflicting paths
    return tuple(invalid_paths)

# Helper to validate arguments
_new_directories: list[list[Path]] = []
def _cleanup_new_directories() -> None:
    global _new_directories
    for created_chain in _new_directories:
        for p in created_chain:
            try:
                if p.exists():
                    os.rmdir(str(p))
            except Exception:
                pass
    _new_directories.clear()

def _validate_dir_path(root_path: str, data: dict, key: str, make_if_missing: bool=False) -> str:
    global _new_directories
    path = Path(data[key]).expanduser()

    # Resolve relative path
    if not path.is_absolute():
        path = Path(root_path) / path

    # Verify path is to a directory
    if path.exists():
        if path.is_dir():
            return str(path.resolve())
        err(f"In config file, {data[key]} must be a directory")
        raise NotADirectoryError()

    # Otherwise, directory doesn't exist
    if make_if_missing:
        created = []
        curr = path
        while not curr.exists() and curr != curr.parent:
            created.append(curr)
            curr = curr.parent

        path.mkdir(parents=True, exist_ok=True)
        _new_directories.append(created)
        vlog(f"Created missing directory: {path}")
        return str(path.resolve())

    err(f"Unknown path for \"{key}\": \"{data[key]}\"")
    raise FileNotFoundError()

# Config singleton
class _Config:
    def __init__(self, new_path: str) -> None:
        global _new_directories
        _new_directories.clear()

        # Resolve config directory before loading relative paths
        self.config_dir = Path(new_path).resolve().parent

        # Store build manifest alongside config file
        self.manifest_path = str(self.config_dir / "build-manifest.json")

        # Load json
        with open(new_path, "r") as f:
            data = json.load(f)

        # Init self
        try:
            # Load path fields
            self.input_dir = _validate_dir_path( self.config_dir, data, "inputDir" )
            self.output_dir = _validate_dir_path( self.config_dir, data, "outputDir", make_if_missing=True )
            self.components_dir = _validate_dir_path( self.config_dir, data, "componentsDir" )
            self.text_files_dir = _validate_dir_path( self.config_dir, data, "textFilesDir" )

            # Buffer staging directory
            self.backup_dir = os.path.abspath( self.config_dir / "stylus-tmp" )

            # Verify directory fields are non-nested
            nested_paths = _get_nested_paths(
                self.input_dir, self.output_dir, self.components_dir, self.text_files_dir, self.backup_dir
            )
            if len(nested_paths):
                err("Paths in configuration file must NOT be nested within one another")
                for i, path in enumerate(nested_paths):
                    print(f"  - Path #{i+1}: {path}", file=sys.stderr)

                    # Check new directories
                    for created_chain in _new_directories:
                        try:
                            if created_chain and path.resolve() == created_chain[0].resolve():
                                print(f"      - Removed this directory since it was just created", file=sys.stderr)
                                for p in created_chain:
                                    try:
                                        if p.exists():
                                            os.rmdir(str(p))
                                    except Exception:
                                        pass
                        except:
                            err(f"Failed to remove directory: {path}")

                _cleanup_new_directories()
                # Finally, raise the exception to abort
                raise Exception()

            # Clean any stale staging directory from previous runs
            if os.path.exists(self.backup_dir):
                shutil.rmtree(self.backup_dir)

            self.build_file_exts = tuple(data["buildExtensions"])
            self.sitemap_file_exts = tuple(data["sitemapExtensions"])
            self.index_files = tuple(data["indexFiles"])

            # Parse base address
            self.base_address = data["baseAddress"]
            if not self.base_address.endswith("/"): self.base_address += "/"

            # Sitemap fields
            self.generate_sitemap = data["generateSitemap"]
            self.sitemap_lastmod = data.get("sitemapLastmod", True)
            if not isinstance(self.sitemap_lastmod, bool):
                raise ValueError("sitemapLastmod must be a boolean")
            self.sitemap_ignore: list[str] = data["sitemapIgnore"]
            self.truncate_sitemap_index_files = data["truncateSitemapIndexFiles"]

            # HTML auditor
            self.html_lang = data["htmlLang"]
            self.canonical_ignore: list[str] = data["canonicalIgnore"]

            # Validate collection declarations
            self.collections = data.get("collections", {})
            if not isinstance(self.collections, dict):
                raise ValueError("Expected an object for collections")

            for name, collection in self.collections.items():
                if not name or not isinstance(collection, dict) or any(
                    not isinstance(collection.get(key), str) or not collection[key].strip()
                    for key in ("data", "template", "output")
                ):
                    raise ValueError(f"Collection {name!r} requires data, template, and output strings")

            # Load manifest inside protected block before clearing _new_directories (N9)
            self.manifest = Manifest(self.manifest_path)

            # Successful init, clear tracking
            _new_directories.clear()
        except KeyError as e:
            _cleanup_new_directories()
            err(f"Failed to parse config file, missing JSON key: \"{e}\"")
            sys.exit(1)
        except Exception as e:
            _cleanup_new_directories()
            if str(e):
                err(f"Failed to initialize configuration: {e}")
            else:
                err("Failed to parse config file")
            sys.exit(1)

# Global hidden config variable
_config = None

# Loads global config variable
def load_config():
    global _config, _new_directories
    _new_directories.clear()
    args = get_args()

    path = args.config
    if path is None:
        # Use default path
        path = Path(__file__).resolve().parent.parent / "config.json"
    else:
        # Resolve path
        path = Path(path).expanduser().resolve()

    # Update CWD to project root after resolving path to config file
    os.chdir( Path(__file__).resolve().parent.parent )

    # Load config
    _config = _Config(path)

# Get config file
def get_config():
    if _config is None:
        raise RuntimeError("Config not loaded")
    return _config
