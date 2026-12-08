"""Packs the built program into a ZIP file for a GitHub release.

Run after build_windows.bat, with the project's virtual environment:
    .venv\\Scripts\\python packaging\\make_release.py

Copies the license texts of the program and of the bundled third-party
software into dist\\SpectraWorkshop\\licenses and writes
dist\\SpectraWorkshop-<version>-windows-x64.zip.
"""

import shutil
import sys
import zipfile
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "dist" / "SpectraWorkshop"
LICENSE_DIR = APP_DIR / "licenses"

sys.path.insert(0, str(ROOT / "src"))
from spectra_workshop import __version__  # noqa: E402

# Distribution name -> license as shown in THIRD_PARTY_NOTICES.txt
PACKAGES = {
    "PySide6": "LGPL-3.0 (Qt for Python and the Qt libraries)",
    "PySide6_Essentials": "LGPL-3.0",
    "shiboken6": "LGPL-3.0",
    "pandas": "BSD-3-Clause",
    "numpy": "BSD-3-Clause (and bundled libraries, see its license file)",
    "openpyxl": "MIT",
    "et_xmlfile": "MIT",
    "python-dateutil": "Apache-2.0 / BSD-3-Clause",
    "tzdata": "Apache-2.0",
}

NOTICE_HEAD = f"""SpectraWorkshop {__version__}
Copyright (c) 2026 HansWernerP - MIT License (see LICENSE.txt)
Source code: https://github.com/HansWernerP/SpectraWorkshop

This program bundles the following third-party software. Their license
texts are in this folder.

  Python {sys.version.split()[0]}  - PSF License (Python-LICENSE.txt)
"""

NOTICE_QT = """
Qt / PySide6 (LGPL-3.0)
-----------------------
The Qt libraries and PySide6 are used under the GNU Lesser General Public
License version 3 (LGPL-3.0.txt). They are stored as separate files in the
_internal folder and can be replaced by other compatible versions of the
same libraries. The source code of Qt and PySide6 is available from
https://download.qt.io/official_releases/ and https://code.qt.io/.
The LGPL-3.0 builds on the GNU General Public License version 3:
https://www.gnu.org/licenses/gpl-3.0.txt
"""


def find_lgpl_text() -> Path | None:
    """Looks for a copy of the LGPL-3.0 text in the installed packages."""
    for path in Path(sys.prefix, "Lib", "site-packages").rglob("LICENSE*"):
        try:
            head = path.read_text(encoding="utf-8", errors="ignore")[:200]
        except OSError:
            continue
        if "GNU LESSER GENERAL PUBLIC LICENSE" in head and "Version 3" in head:
            return path
    return None


def copy_licenses() -> None:
    if LICENSE_DIR.exists():
        shutil.rmtree(LICENSE_DIR)
    LICENSE_DIR.mkdir()
    shutil.copy(ROOT / "LICENSE", LICENSE_DIR / "LICENSE.txt")

    python_license = Path(sys.base_prefix, "LICENSE.txt")
    if python_license.exists():
        shutil.copy(python_license, LICENSE_DIR / "Python-LICENSE.txt")

    lgpl = find_lgpl_text()
    if lgpl is None:
        sys.exit("No LGPL-3.0 text found in the virtual environment.")
    shutil.copy(lgpl, LICENSE_DIR / "LGPL-3.0.txt")

    lines = [NOTICE_HEAD]
    for name, license_name in PACKAGES.items():
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        lines.append(f"  {name} {dist.version}  - {license_name}")
        for file in dist.files or []:
            file_name = Path(file).name
            if "licen" not in file_name.lower() or "Commercial" in file_name:
                continue
            source = Path(file.locate())
            if source.is_file():
                shutil.copy(source, LICENSE_DIR / f"{name}-{file_name}")
    lines.append(NOTICE_QT)
    (LICENSE_DIR / "THIRD_PARTY_NOTICES.txt").write_text(
        "\n".join(lines), encoding="utf-8")


def make_zip() -> Path:
    target = ROOT / "dist" / f"SpectraWorkshop-{__version__}-windows-x64.zip"
    target.unlink(missing_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(APP_DIR.rglob("*")):
            zf.write(path, Path("SpectraWorkshop") / path.relative_to(APP_DIR))
    return target


def main() -> None:
    if not (APP_DIR / "SpectraWorkshop.exe").exists():
        sys.exit("Build the program first: packaging\\build_windows.bat")
    copy_licenses()
    target = make_zip()
    print(f"Done: {target} ({target.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
