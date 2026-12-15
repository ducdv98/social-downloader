import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from social_downloader.api.app import app


def render() -> str:
    return json.dumps(app.openapi(), indent=2) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "path",
        type=Path,
    )
    args = parser.parse_args(argv)
    args.path.write_text(render(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
