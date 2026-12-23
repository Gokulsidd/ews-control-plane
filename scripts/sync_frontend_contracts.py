"""Export OpenAPI 3.1 from FastAPI and sync snapshots into both frontend repositories."""

from __future__ import annotations

import json
from pathlib import Path

from ews_control_plane.main import create_app


def main() -> None:
    app = create_app()
    schema = app.openapi()
    serialized = json.dumps(schema, indent=2, sort_keys=True) + "\n"

    repo_root = Path(__file__).resolve().parent.parent
    workspace_root = repo_root.parent

    targets = [
        repo_root / "docs" / "openapi.json",
        workspace_root / "EWS_Portal" / "src" / "contracts" / "control-plane-openapi.json",
        workspace_root
        / "ews-registration-admin"
        / "src"
        / "contracts"
        / "control-plane-openapi.json",
    ]
    for path in targets:
        if path.parent.parent.exists() or path.parent == repo_root / "docs":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(serialized, encoding="utf-8")
            print(f"Synced OpenAPI 3.1 ({len(schema.get('paths', {}))} paths) -> {path}")


if __name__ == "__main__":
    main()
