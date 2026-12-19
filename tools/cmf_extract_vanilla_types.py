#!/usr/bin/env python3
"""
Extract types and templates from vanilla EU5 GUI files.

Creates GUI files containing only the type/template definitions from vanilla files,
allowing dependent mods to override the original files (for top-level widgets like
lateralviews) without losing the shared type/template definitions.

Definitions that the mod already overrides (outside the vanilla output folder)
are automatically excluded to avoid conflicts.

The game directory is auto-detected from the known Steam install locations. Set
'game_directory' (or 'beta_game_directory') in tools/config.toml to override, or
pass --game-dir.

Usage:
    python tools/cmf_extract_vanilla_types.py                 # standard EU5 install
    python tools/cmf_extract_vanilla_types.py -b              # closed beta (Project Caesar Review)
    python tools/cmf_extract_vanilla_types.py --game-dir DIR  # explicit game directory
    python tools/cmf_extract_vanilla_types.py -s              # also strip unmodified vanilla copies from mod files
"""

import argparse
import re
import sys
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    try:
        import tomli as tomllib
    except ModuleNotFoundError:
        tomllib = None

PREFIX = "cmf_"

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
CONFIG_PATH = SCRIPT_DIR / "config.toml"
MOD_GUI_DIR = PROJECT_ROOT / "in_game" / "gui"
OUTPUT_DIR = MOD_GUI_DIR / "vanilla"

GUI_SUBPATH = Path("in_game") / "gui"

STEAM_GAME_PATHS = [
    Path(r"C:\Steam\steamapps\common\Europa Universalis V\game"),
    Path(r"C:\Program Files (x86)\Steam\steamapps\common\Europa Universalis V\game"),
    Path(r"C:\Program Files\Steam\steamapps\common\Europa Universalis V\game"),
]

BETA_STEAM_GAME_PATHS = [
    Path(r"C:\Steam\steamapps\common\Project Caesar Review\game"),
    Path(r"C:\Program Files (x86)\Steam\steamapps\common\Project Caesar Review\game"),
    Path(r"C:\Program Files\Steam\steamapps\common\Project Caesar Review\game"),
]

VANILLA_FILES = [
	"battle_lateralview.gui",
	"country_dhe_lateralview.gui",
	"expand_raw_goods_lateralview.gui",
	"food_production_lateralview.gui",
	"foreign_country_lateralview.gui",
	"government_lateralview.gui",
	"ingame_topbar.gui",
	"location_window.gui",
	"map_markers.gui",
	"multiplayer_chat.gui",
	"multiplayer_lobby.gui",
	"panels/organization/catholic_church.gui",
	"outliner_entries.gui",
	"production_lateralview.gui",
	"recruit_location_lateralview.gui",
	"single_unit_window.gui",
	"technology_lateralview.gui",
	"town_rights.gui",
]

BOM = "\ufeff"
MARKER = "CMF:"

TYPE_DEF_RE = re.compile(r'^type\s+(?:"([^"]+)"|(\w+))\s*=')
TEMPLATE_RE = re.compile(r'^template\s+(?:"([^"]+)"|(\w+))')


def _name_from_match(match):
    """Return the captured name from either the quoted or unquoted group."""
    return match.group(1) or match.group(2)


def parse_braces(line):
    """Return (net_depth_change, has_open) for a line, ignoring strings and comments."""
    in_string = False
    depth = 0
    has_open = False
    for ch in line:
        if ch == "#" and not in_string:
            break
        if ch == '"':
            in_string = not in_string
        if not in_string:
            if ch == "{":
                depth += 1
                has_open = True
            elif ch == "}":
                depth -= 1
    return depth, has_open


def find_block_end(lines, start):
    """Find the end of a brace-delimited block starting at `start`. Returns end index (exclusive)."""
    brace_depth = 0
    seen_open = False
    i = start
    while i < len(lines):
        delta, has_open = parse_braces(lines[i])
        brace_depth += delta
        if has_open:
            seen_open = True
        i += 1
        if seen_open and brace_depth <= 0:
            break
    return i


def _collect_types_from_block(lines, start, end, mod_types):
    """Collect type names defined within a types block."""
    depth = 0
    for i in range(start, end):
        stripped = lines[i].strip()
        if not stripped or stripped.startswith("#"):
            continue
        old_depth = depth
        delta, _ = parse_braces(lines[i])
        depth += delta
        if old_depth == 1:
            match = TYPE_DEF_RE.match(stripped)
            if match:
                mod_types.add(_name_from_match(match))


def collect_mod_definitions():
    """Scan mod GUI files (excluding vanilla output) for type and template names."""
    mod_types = set()
    mod_templates = set()

    for gui_file in MOD_GUI_DIR.rglob("*.gui"):
        if gui_file.is_relative_to(OUTPUT_DIR):
            continue

        try:
            content = gui_file.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            continue

        lines = content.split("\n")
        i = 0

        while i < len(lines):
            stripped = lines[i].strip()

            if not stripped or stripped.startswith("#"):
                i += 1
                continue

            match = TEMPLATE_RE.match(stripped)
            if match:
                mod_templates.add(_name_from_match(match))
                i = find_block_end(lines, i)
                continue

            if stripped.startswith("types "):
                block_end = find_block_end(lines, i)
                _collect_types_from_block(lines, i, block_end, mod_types)
                i = block_end
                continue

            if "{" in stripped:
                i = find_block_end(lines, i)
            else:
                i += 1

    return mod_types, mod_templates


def _types_block_body_start(lines, start, end):
    """Return the index of the first line inside a types block's opening brace."""
    depth = 0
    for idx in range(start, end):
        delta, has_open = parse_braces(lines[idx])
        depth += delta
        if has_open and depth >= 1:
            return idx + 1
    return end


def iter_definitions(lines):
    """Yield every top-level template and every type inside a top-level types block.

    Each item is a dict with kind, name, start and end (the definition's lines),
    comment_start (where the comment lines directly above it begin), and for a
    type the enclosing block's block_start and block_end.
    """
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()

        if not stripped or stripped.startswith("#"):
            i += 1
            continue

        match = TEMPLATE_RE.match(stripped)
        if match:
            end = find_block_end(lines, i)
            yield {
                "kind": "template",
                "name": _name_from_match(match),
                "start": i,
                "end": end,
                "comment_start": _comment_start(lines, i, 0),
            }
            i = end
            continue

        if stripped.startswith("types "):
            block_end = find_block_end(lines, i)
            body_start = _types_block_body_start(lines, i, block_end)
            j = body_start
            while j < block_end - 1:
                inner = lines[j].strip()
                if not inner or inner.startswith("#"):
                    j += 1
                    continue
                type_end = find_block_end(lines, j)
                match = TYPE_DEF_RE.match(inner)
                if match:
                    yield {
                        "kind": "type",
                        "name": _name_from_match(match),
                        "start": j,
                        "end": type_end,
                        "comment_start": _comment_start(lines, j, body_start),
                        "block_start": i,
                        "block_end": block_end,
                    }
                j = type_end if "{" in inner else j + 1
            i = block_end
            continue

        i = find_block_end(lines, i) if "{" in stripped else i + 1


def _comment_start(lines, start, floor):
    """Return the first line of the comment run directly above `start`."""
    i = start
    while i > floor and lines[i - 1].strip().startswith("#"):
        i -= 1
    return i


def _normalize(lines):
    """Return a definition's lines with indentation, line endings and blank lines ignored."""
    return tuple(line.strip() for line in lines if line.strip())


def collect_vanilla_definitions(game_gui_dir):
    """Map each type and template the extracts publish to its normalized vanilla bodies."""
    definitions = {}
    for filename in VANILLA_FILES:
        path = game_gui_dir / filename
        if not path.exists():
            continue
        lines = path.read_text(encoding="utf-8-sig").split("\n")
        for d in iter_definitions(lines):
            body = _normalize(lines[d["start"]:d["end"]])
            definitions.setdefault((d["kind"], d["name"]), set()).add(body)
    return definitions


def find_unmodified_definitions(vanilla_definitions):
    """Find mod definitions identical to the vanilla ones the extracts publish.

    Returns {mod file path: [definition dicts]}. A definition with a marker
    comment directly above it, or whose name vanilla defines more than one
    way, is never reported.
    """
    found = {}
    for gui_file in sorted(MOD_GUI_DIR.rglob("*.gui")):
        if gui_file.is_relative_to(OUTPUT_DIR):
            continue
        try:
            lines = gui_file.read_text(encoding="utf-8-sig").split("\n")
        except (OSError, UnicodeDecodeError):
            continue
        for d in iter_definitions(lines):
            bodies = vanilla_definitions.get((d["kind"], d["name"]))
            if not bodies or len(bodies) != 1:
                continue
            if any(MARKER in line for line in lines[d["comment_start"]:d["start"]]):
                continue
            if _normalize(lines[d["start"]:d["end"]]) in bodies:
                found.setdefault(gui_file, []).append(d)
    return found


def strip_definitions(gui_file, definitions):
    """Remove the given definitions from a mod file, and any types block they empty."""
    raw = gui_file.read_bytes().decode("utf-8")
    has_bom = raw.startswith(BOM)
    lines = raw.removeprefix(BOM).split("\n")

    remove = set()
    for d in definitions:
        remove.update(range(d["comment_start"], d["end"]))

    blocks = {}
    for d in iter_definitions(lines):
        if d["kind"] == "type":
            blocks.setdefault((d["block_start"], d["block_end"]), []).append(d)
    for (block_start, block_end), types in blocks.items():
        if all(set(range(t["start"], t["end"])) <= remove for t in types):
            remove.update(range(_comment_start(lines, block_start, 0), block_end))

    kept = []
    after_removal = False
    for idx, line in enumerate(lines):
        if idx in remove:
            after_removal = True
            continue
        if after_removal and not line.strip() and kept and (
            not kept[-1].strip() or kept[-1].strip().endswith("{")
        ):
            after_removal = False
            continue
        after_removal = False
        kept.append(line)

    text = "\n".join(kept)
    gui_file.write_bytes(((BOM if has_bom else "") + text).encode("utf-8"))


def filter_types_block(block_lines, mod_types):
    """Remove overridden type definitions from a types block.

    Returns (filtered_lines or None, list of removed type names).
    """
    if not mod_types:
        return block_lines, []

    # Find body start (after opening brace of types block)
    depth = 0
    body_start = 0
    for idx in range(len(block_lines)):
        delta, has_open = parse_braces(block_lines[idx])
        depth += delta
        if has_open and depth >= 1:
            body_start = idx + 1
            break

    header = block_lines[:body_start]
    body = block_lines[body_start:-1]
    footer = block_lines[-1:]

    filtered_body = []
    comment_buffer = []
    removed = []
    kept_count = 0
    total_types = 0
    i = 0

    while i < len(body):
        stripped = body[i].strip()

        if not stripped or stripped.startswith("#"):
            comment_buffer.append(body[i])
            i += 1
            continue

        match = TYPE_DEF_RE.match(stripped)
        if match:
            type_name = _name_from_match(match)
            total_types += 1
            type_end = find_block_end(body, i)

            if type_name in mod_types:
                comment_buffer = []
                removed.append(type_name)
                i = type_end
                continue

            filtered_body.extend(comment_buffer)
            comment_buffer = []
            filtered_body.extend(body[i:type_end])
            kept_count += 1
            i = type_end
            continue

        # Non-type content (variables, etc.) — keep
        filtered_body.extend(comment_buffer)
        comment_buffer = []
        if "{" in stripped:
            block_end = find_block_end(body, i)
            filtered_body.extend(body[i:block_end])
            i = block_end
        else:
            filtered_body.append(body[i])
            i += 1

    if kept_count == 0 and total_types > 0:
        return None, removed

    return header + filtered_body + footer, removed


def extract_types_templates(content, mod_types=None, mod_templates=None):
    """Extract variables, templates, and types blocks from GUI file content.

    Skips types and templates already defined in mod files (overrides).
    Returns (extracted_lines, stats, overridden_names).
    """
    mod_types = mod_types or set()
    mod_templates = mod_templates or set()

    lines = content.split("\n")
    result = []
    buffer = []  # Pending comment/blank lines before next block
    stats = {"variables": 0, "templates": 0, "types_blocks": 0, "skipped": 0}
    overridden = []
    i = 0

    while i < len(lines):
        stripped = lines[i].strip()

        # Collect comments and blank lines in buffer
        if not stripped or stripped.startswith("#"):
            buffer.append(lines[i])
            i += 1
            continue

        # Variable definition (@name = value)
        if stripped.startswith("@"):
            result.extend(buffer)
            buffer = []
            result.append(lines[i])
            stats["variables"] += 1
            i += 1
            continue

        # Template block
        if stripped.startswith("template "):
            match = TEMPLATE_RE.match(stripped)
            block_end = find_block_end(lines, i)
            if match and _name_from_match(match) in mod_templates:
                overridden.append(f"template {_name_from_match(match)}")
                buffer = []
                i = block_end
                continue
            result.extend(buffer)
            buffer = []
            result.extend(lines[i:block_end])
            result.append("")
            stats["templates"] += 1
            i = block_end
            continue

        # Types block
        if stripped.startswith("types "):
            block_end = find_block_end(lines, i)
            block_lines = lines[i:block_end]
            filtered, removed = filter_types_block(block_lines, mod_types)
            for name in removed:
                overridden.append(f"type {name}")
            if filtered is None:
                buffer = []
                i = block_end
                continue
            result.extend(buffer)
            buffer = []
            result.extend(filtered)
            result.append("")
            stats["types_blocks"] += 1
            i = block_end
            continue

        # Any other top-level block (widget, lateralview, select_menu, etc.) — skip
        buffer = []
        stats["skipped"] += 1
        if "{" in stripped:
            i = find_block_end(lines, i)
        else:
            i += 1

    return result, stats, overridden


def process_file(filename, game_gui_dir, mod_types, mod_templates):
    """Process a single vanilla GUI file and write extracted types/templates."""
    input_path = game_gui_dir / filename
    if not input_path.exists():
        print(f"  SKIP: {input_path} not found")
        return False

    content = input_path.read_text(encoding="utf-8-sig")
    extracted, stats, overridden = extract_types_templates(
        content, mod_types, mod_templates
    )

    # Strip trailing blank lines
    while extracted and not extracted[-1].strip():
        extracted.pop()

    stem = filename.removesuffix(".gui")
    output_name = f"{PREFIX}{stem}_vanilla_types.gui"
    output_path = OUTPUT_DIR / output_name

    # Variables are file-scoped; an output with no types or templates publishes
    # nothing other files can consume and breaks the game when loaded.
    if not stats["templates"] and not stats["types_blocks"]:
        if overridden:
            print(f"  SKIP: All types/templates overridden by mod ({len(overridden)} items)")
            for item in overridden:
                print(f"    {item}")
        elif stats["variables"]:
            print(f"  SKIP: Only file-scoped variables, no types or templates")
        else:
            print(f"  SKIP: No types or templates found")
        return False

    header = [
        f"# Vanilla types and templates extracted from {filename}",
        "# Auto-generated by tools/cmf_extract_vanilla_types.py",
        "",
    ]

    output_content = BOM + "\n".join(header + extracted) + "\n"
    output_path.write_bytes(output_content.encode("utf-8"))

    parts = []
    if stats["variables"]:
        parts.append(f"{stats['variables']} vars")
    if stats["templates"]:
        parts.append(f"{stats['templates']} templates")
    if stats["types_blocks"]:
        parts.append(f"{stats['types_blocks']} types blocks")
    if overridden:
        parts.append(f"{len(overridden)} overrides skipped")
    print(f"  OK: {output_name} ({', '.join(parts)})")
    for item in overridden:
        print(f"    Skipped: {item}")
    return True


def _load_config():
    """Return parsed config.toml as a dict, or empty dict if unavailable."""
    if tomllib is None:
        return {}
    try:
        with open(CONFIG_PATH, "rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        return {}


def _resolve_game_gui_dir(args):
    """Resolve the vanilla in_game/gui directory.

    Honors --game-dir, then config.toml (game_directory / beta_game_directory),
    then the known Steam install locations. Exits if no game directory is found.
    """
    if args.game_dir:
        game_dir = Path(args.game_dir)
        if game_dir.is_dir():
            return game_dir / GUI_SUBPATH
        print(f"ERROR: Game directory not found: {game_dir}")
        sys.exit(1)

    cfg = _load_config()
    if args.beta:
        cfg_dir = cfg.get("beta_game_directory", "")
        search_paths = BETA_STEAM_GAME_PATHS
        config_key = "beta_game_directory"
        label = "EU5 closed beta (Project Caesar Review)"
    else:
        cfg_dir = cfg.get("game_directory", "")
        search_paths = STEAM_GAME_PATHS
        config_key = "game_directory"
        label = "EU5 game"

    if cfg_dir and Path(cfg_dir).is_dir():
        return Path(cfg_dir) / GUI_SUBPATH

    for p in search_paths:
        if p.is_dir():
            return p / GUI_SUBPATH

    print(f"ERROR: Could not locate {label} directory.")
    print(f"Set '{config_key}' in config.toml or use --game-dir.")
    sys.exit(1)


def main():
    parser = argparse.ArgumentParser(
        description="Extract types and templates from vanilla EU5 GUI files."
    )
    parser.add_argument(
        "-b",
        "--beta",
        action="store_true",
        help="Read vanilla files from the closed beta install (Project Caesar Review).",
    )
    parser.add_argument(
        "--game-dir",
        help="EU5 game directory to read vanilla files from "
             "(overrides config.toml and auto-detection).",
    )
    parser.add_argument(
        "-s",
        "--strip-unmodified",
        action="store_true",
        help="Remove mod copies of vanilla types and templates that are identical "
             "to vanilla, so the extracts publish them instead.",
    )
    args = parser.parse_args()

    game_gui_dir = _resolve_game_gui_dir(args)
    if not game_gui_dir.is_dir():
        print(f"ERROR: GUI directory not found: {game_gui_dir}")
        return 1

    unmodified = find_unmodified_definitions(collect_vanilla_definitions(game_gui_dir))
    if unmodified:
        verb = "Stripping" if args.strip_unmodified else "Found"
        print(f"{verb} unmodified vanilla definitions in mod files:")
        for gui_file, definitions in unmodified.items():
            print(f"  {gui_file.relative_to(PROJECT_ROOT).as_posix()}")
            for d in definitions:
                print(f"    {d['kind']} {d['name']}")
            if args.strip_unmodified:
                strip_definitions(gui_file, definitions)
        if not args.strip_unmodified:
            print("Run with --strip-unmodified to remove them and extract them instead.")
        print()

    if OUTPUT_DIR.exists():
        for f in OUTPUT_DIR.glob("*.gui"):
            f.unlink()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    mod_types, mod_templates = collect_mod_definitions()

    print(f"Source: {game_gui_dir}")
    print(f"Output: {OUTPUT_DIR}")
    print(
        f"Mod overrides: {len(mod_types)} types, "
        f"{len(mod_templates)} templates\n"
    )

    count = 0
    for filename in VANILLA_FILES:
        print(f"Processing {filename}...")
        if process_file(filename, game_gui_dir, mod_types, mod_templates):
            count += 1

    print(f"\nDone: {count}/{len(VANILLA_FILES)} files processed")
    return 0 if count > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
