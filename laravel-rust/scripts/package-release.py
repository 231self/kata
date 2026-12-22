"""Package a built Kata release without including local configuration or data."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import tomllib


def main():
    bundle, revision, architecture, output = sys.argv[1:]
    app = Path(__file__).resolve().parents[1]
    repo = app.parent
    with (app / "Cargo.toml").open("rb") as manifest:
        version = tomllib.load(manifest)["package"]["version"]
    targets = Path(os.environ.get("CARGO_TARGET_DIR", app / "target"))
    with tempfile.TemporaryDirectory(dir=output) as temp:
        root = Path(temp) / bundle
        root.mkdir()
        for source, destination in [
            (targets / "release/kata-laravel-rust", "kata-laravel-rust"),
            (repo / "LICENSE", "LICENSE"),
            (app / "LICENSE.md", "LICENSE-LARAVEL.md"),
            (app / "CUTOVER.md", "CUTOVER.md"),
        ]:
            shutil.copy2(source, root / destination)
        (root / "scripts").mkdir()
        for name in ("serve-kata.sh", "pi_guard.ts", "pi_docker.ts", "claude_review_guard.py", "legacy_snapshot.py"):
            shutil.copy2(app / "scripts" / name, root / "scripts" / name)
        shutil.copytree(repo / "workflows", root / "workflows")
        shutil.copytree(app / "resources/views", root / "resources/views")
        shutil.copytree(app / "public/build", root / "public/build")
        files = {}
        for file in sorted(root.rglob("*")):
            if file.is_file():
                with file.open("rb") as stream:
                    files[file.relative_to(root).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
        contents = {"version": version, "revision": revision, "platform": f"linux-{architecture}", "files": files}
        (root / "release.json").write_text(json.dumps(contents, indent=2) + "\n")
        with tarfile.open(Path(output) / f"{bundle}.tar.gz", "w:gz") as archive:
            archive.add(root, arcname=bundle)


if __name__ == "__main__":
    main()
