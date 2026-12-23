"""Export authoritative OpenAPI 3.1 contract to docs/openapi.json for frontend codegen."""

from __future__ import annotations

import json
from pathlib import Path

from ews_control_plane.main import create_app


def main() -> None:
    app = create_app()
    schema = app.openapi()
    output_path = Path(__file__).resolve().parent.parent / "docs" / "openapi.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Exported OpenAPI 3.1 schema ({len(schema.get('paths', {}))} paths) -> {output_path}")


if __name__ == "__main__":
    main()
