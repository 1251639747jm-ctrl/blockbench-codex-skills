"""Report local capabilities without loading plugins or changing the machine."""
import argparse
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import sys


def find_file(explicit, candidates):
    if explicit:
        p = Path(explicit).expanduser()
        return str(p.resolve()) if p.is_file() else None
    return next((str(p.resolve()) for p in candidates if p and p.is_file()), None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blockbench")
    parser.add_argument("--gradient")
    parser.add_argument("--workshop")
    parser.add_argument("--plugin-dir", action="append", default=[])
    args = parser.parse_args()
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    roaming = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming"))
    folders = [Path(p).expanduser() for p in args.plugin_dir]
    folders += [roaming / "Blockbench/plugins", Path.home() / ".config/Blockbench/plugins",
                Path.home() / "Library/Application Support/Blockbench/plugins"]
    skill = Path(__file__).resolve().parents[1]
    native = shutil.which("blockbench")
    result = {
        "python": sys.executable, "numpy": bool(find_spec("numpy")),
        "Pillow": bool(find_spec("PIL")), "shapely": bool(find_spec("shapely")), "node": shutil.which("node"),
        "blockbench": find_file(args.blockbench, [Path(native) if native else None,
                              local / "Programs/Blockbench/Blockbench.exe",
                              Path("/Applications/Blockbench.app/Contents/MacOS/Blockbench")]),
        "gradient_file": find_file(args.gradient, [p / "colour_gradient_generator.js" for p in folders]),
        "workshop_file": find_file(args.workshop, [p / "basecolor_workshop.js" for p in folders]),
        "edge_audit": str(skill / "scripts/audit_shared_edges.py"),
        "native_review": find_file(None, [skill / "scripts/native.mjs"]),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

