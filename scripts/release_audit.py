from pathlib import Path
import ast
import re
import sys


ROOT = Path(__file__).resolve().parents[1]
RULES = {
    "private-key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "credential-literal": re.compile(
        r"(?im)\b(?:api[_-]?key|secret[_-]?key|access[_-]?key|password|token)"
        r"\s*[:=]\s*[\"'][A-Za-z0-9_./+=-]{20,}[\"']"
    ),
    "local-user-path": re.compile(r"(?i)[A-Z]:\\Users\\[^\\]+\\"),
    "former-cloud-ip": re.compile(r"\b1\.92\.157\.147\b"),
}


def main() -> int:
    failures: list[tuple[str, str]] = []
    files = [
        path
        for path in ROOT.rglob("*")
        if path.is_file()
        and ".git" not in path.parts
        and "__pycache__" not in path.parts
        and path.suffix != ".pyc"
    ]
    for path in files:
        text = path.read_text(encoding="utf-8", errors="ignore")
        if path.suffix == ".py":
            try:
                ast.parse(text, filename=str(path))
            except SyntaxError:
                failures.append((path.relative_to(ROOT).as_posix(), "python-syntax"))
        for label, pattern in RULES.items():
            if pattern.search(text):
                failures.append((path.relative_to(ROOT).as_posix(), label))

    print(f"Scanned {len(files)} files")
    if failures:
        for path, label in failures:
            print(f"FAIL {label}: {path}")
        return 1
    print("PASS syntax and secret/path patterns")
    return 0


if __name__ == "__main__":
    sys.exit(main())
