#!/usr/bin/env python
"""Export JSON Schemas for the stable protocol objects and knowledge models."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import write_json
from planarmag.core.models import CORE_PROTOCOL_OBJECTS
from planarmag.knowledge.models import EngineeringKnowledgeEntry, ExtractedKnowledge, LiteratureRecord, ReproductionResult


def main() -> int:
    out = ROOT / "schemas"
    out.mkdir(parents=True, exist_ok=True)
    index = {"schema_version": "0.1.0", "objects": {}}
    models = list(CORE_PROTOCOL_OBJECTS) + [LiteratureRecord, ExtractedKnowledge, EngineeringKnowledgeEntry, ReproductionResult]
    for cls in models:
        name = cls.__name__
        schema = cls.model_json_schema()
        path = out / f"{name}.schema.json"
        write_json(path, schema)
        index["objects"][name] = {"file": path.name, "title": schema.get("title"), "required": schema.get("required", [])}
    write_json(out / "index.json", index)
    print(f"Wrote {len(models)} schemas to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
