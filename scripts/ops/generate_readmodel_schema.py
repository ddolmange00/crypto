"""Generate the readmodel JSON-schema mirror from the native domain column contract."""
from pathlib import Path
import json
import re

ROOT = Path(__file__).resolve().parents[2]


def generate_schemas() -> None:
    source = (ROOT / "rust/crypto-domain/src/readmodel.rs").read_text(encoding="utf-8")
    destination = ROOT / "rust/crypto-domain/schemas/readmodel"
    destination.mkdir(parents=True, exist_ok=True)
    definitions = re.findall(r'const ([A-Z]+): &\[Column\] = &\[([^;]+)\];', source)
    if len(definitions) != 12:
        raise ValueError("native readmodel axis definitions differ from twelve-axis contract")
    types = {"text": "string", "integer": "integer", "unsigned": "integer", "boolean": "boolean"}
    for axis, definition in definitions:
        axis = axis.lower()
        properties = {}
        for kind, name in re.findall(r'(text|integer|unsigned|boolean)\("([a-z0-9_]+)"\)', definition):
            field = {"type": types[kind] if name == "key" else [types[kind], "null"]}
            if kind == "unsigned":
                field["minimum"] = 0
            properties[name] = field
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": f"readmodel.{axis}.v1",
            "title": f"Readmodel {axis} v1 row",
            "type": "object",
            "required": ["key"],
            "additionalProperties": False,
            "properties": properties,
        }
        (destination / f"{axis}.v1.json").write_text(
            json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
        )


if __name__ == "__main__":
    generate_schemas()
