"""Builds the demo Plugin installer: build/DemoPlugin-1.0.0.pkg and build/SHA256.txt.

    python fixtures/demo-plugin/build_pkg.py            # into fixtures/demo-plugin/build/
    python fixtures/demo-plugin/build_pkg.py <out_dir>  # anywhere else (the runner tests do this)

Uses macOS `pkgbuild`. The package is deliberately unsigned (a seeded defect for the
"installer is signed" case). No binary is committed: the .pkg is always built from payload/.
Installing it for real is never needed: the desktop_plugin adapter expands it into a sandbox.
"""
from __future__ import annotations

import hashlib
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
IDENTIFIER = "com.example.demoplugin"
VERSION = "1.0.0"
PKG_NAME = f"DemoPlugin-{VERSION}.pkg"
EXECUTABLES = ("Library/Application Support/DemoPlugin/demo-engine",
               "Library/Application Support/DemoPlugin/uninstall.sh")


def build(out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    pkg = out_dir / PKG_NAME
    with tempfile.TemporaryDirectory() as tmp:
        root, scripts = Path(tmp) / "root", Path(tmp) / "scripts"
        ignore = shutil.ignore_patterns(".DS_Store", "._*")
        shutil.copytree(HERE / "payload", root, ignore=ignore)
        shutil.copytree(HERE / "scripts", scripts, ignore=ignore)
        mode = stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH
        for rel in EXECUTABLES:
            (root / rel).chmod(mode)
        for s in scripts.iterdir():
            s.chmod(mode)
        pkg.unlink(missing_ok=True)
        subprocess.run(["pkgbuild", "--quiet", "--root", str(root), "--scripts", str(scripts),
                        "--identifier", IDENTIFIER, "--version", VERSION, "--install-location", "/",
                        str(pkg)], check=True)
    digest = hashlib.sha256(pkg.read_bytes()).hexdigest()
    (out_dir / "SHA256.txt").write_text(f"{digest}  {PKG_NAME}\n", encoding="utf-8")
    return pkg


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "build"
    print(build(target))
