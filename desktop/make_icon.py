"""Copy the shared ReqFlow mark into the desktop packaging resources.

The checked-in PNG is large enough for electron-builder to derive the platform
icon formats. Run `python desktop/make_icon.py` after replacing the web mark.
"""

from pathlib import Path
from shutil import copyfile

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "web" / "src" / "assets" / "reqflow-mark.png"
OUT = HERE / "build" / "reqflow-icon.png"


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    copyfile(SOURCE, OUT)
    print(f"wrote {OUT} from {SOURCE.name}")


if __name__ == "__main__":
    main()
