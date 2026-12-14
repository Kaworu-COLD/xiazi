"""Container entry point; secrets are provided by the server environment."""

import os
from pathlib import Path
import sys

from web_access import public_origin


def main():
    origin = public_origin(os.environ.get("XIAZI_PUBLIC_ORIGIN", ""))
    script = Path(__file__).with_name("serve_api.py")
    os.execv(sys.executable, [sys.executable, "-B", str(script), "--device", "cpu",
                            "--host", "0.0.0.0", "--port", "8778", "--public-origin", origin])


if __name__ == "__main__":
    main()
