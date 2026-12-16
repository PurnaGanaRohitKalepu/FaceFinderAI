import os
import subprocess
import sys

import uvicorn


def main() -> None:
    if os.environ.get("RUN_MIGRATIONS", "1") == "1":
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)

    raw_port = (os.environ.get("PORT") or "8000").strip()
    port = int(raw_port)
    uvicorn.run("app.main:app", host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()
