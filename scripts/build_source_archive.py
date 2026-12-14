from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile

sys.dont_write_bytecode = True

from release_audit import main as audit


ROOT = Path(__file__).resolve().parents[1]
DESTINATION = ROOT.parent / "release" / "xiazi-source-candidate.zip"


def main() -> int:
    if audit() != 0:
        return 1
    DESTINATION.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(DESTINATION, "w", compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(
            item
            for item in ROOT.rglob("*")
            if item.is_file()
            and ".git" not in item.parts
            and "__pycache__" not in item.parts
            and item.suffix != ".pyc"
        ):
            archive.write(path, Path("xiazi-source-candidate") / path.relative_to(ROOT))
    print(f"Created {DESTINATION}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
