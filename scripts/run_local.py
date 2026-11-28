import os
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
ALLOWED_SETTINGS = {
    "APP_ENV", "APP_API_TOKEN", "DATA_DIR", "MAX_UPLOAD_MB", "LLM_PROVIDER",
    "GATEWAY_BASE_URL", "GATEWAY_API_KEY", "GATEWAY_MODEL_ID",
    "AWS_REGION", "BEDROCK_MODEL_ID", "AWS_PROFILE", "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
}


def load_environment(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, separator, value = line.partition("=")
        name = name.strip()
        if not separator or name not in ALLOWED_SETTINGS:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        os.environ.setdefault(name, value)


def main() -> None:
    load_environment(ROOT / ".env")
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, access_log=False)


if __name__ == "__main__":
    main()
