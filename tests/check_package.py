"""Checks an installed Dr.Tako, not the source folder. Run it with the Python it is installed in:
    PYTHON -I tests/check_package.py
Offline: no sandbox, container or model is started."""
import importlib.metadata
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent

def main():
    with tempfile.TemporaryDirectory() as home:
        os.environ["DR_TAKO_HOME"] = home  # read when dr_tako is imported
        import dr_tako
        from dr_tako import configure, paths, settings, tui  # noqa: F401  tui: it needs Textual
        assert ROOT not in paths.PACKAGE.parents, f"this is the source folder, not an installation: {paths.PACKAGE}"
        source = re.search(r'__version__ = "(.+?)"', (ROOT / "dr_tako" / "__init__.py").read_text(encoding="utf-8"))[1]
        assert source == dr_tako.__version__ == importlib.metadata.version("dr-tako"), "the versions differ"
        # Every file of the source package is installed, unchanged.
        expected = {path: path.relative_to(ROOT / "dr_tako") for path in (ROOT / "dr_tako").rglob("*")
                    if path.is_file() and "__pycache__" not in path.parts and path.name != ".DS_Store"}
        expected[ROOT / "docs" / "GUIDE.md"] = Path("docs/GUIDE.md")
        wrong = [str(name) for path, name in expected.items()
                 if not (paths.PACKAGE / name).is_file() or (paths.PACKAGE / name).read_bytes() != path.read_bytes()]
        assert not wrong, f"missing or different once installed: {', '.join(sorted(wrong))}"
        assert configure.guide_text("guide-examples").startswith("## Examples"), "the guide cannot be read"
        paths.prepare(settings.PATH)
        settings.load()
        command = Path(sys.executable).with_name("dr-tako")
        shown = subprocess.run([command, "--version"], capture_output=True, text=True, check=True).stdout.strip()
        assert shown == f"dr-tako {source}", shown
        print(f"{shown}: {len(expected)} files installed and readable, Python {sys.version.split()[0]}")

if __name__ == "__main__":
    main()
