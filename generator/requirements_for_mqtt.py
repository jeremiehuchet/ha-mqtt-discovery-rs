#!/usr/bin/env python3
"""Print the pip requirements needed to import every MQTT platform of Home Assistant.

Runs before those requirements are installed, so it reads the platform list from the
source of the MQTT integration instead of importing it.
"""

import ast
import json
import pathlib
from importlib.util import find_spec

components = pathlib.Path(find_spec("homeassistant").origin).parent / "components"


def supported_components() -> list[str]:
    tree = ast.parse((components / "mqtt" / "const.py").read_text())
    for node in ast.walk(tree):
        targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
        if any(getattr(t, "id", None) == "SUPPORTED_COMPONENTS" for t in targets):
            return list(ast.literal_eval(node.value))
    raise SystemExit("SUPPORTED_COMPONENTS not found in mqtt/const.py")


todo, seen, requirements = ["mqtt", *supported_components()], set(), set()
while todo:
    domain = todo.pop()
    manifest = components / domain / "manifest.json"
    if domain in seen or not manifest.exists():
        continue
    seen.add(domain)
    data = json.loads(manifest.read_text())
    requirements.update(data.get("requirements", []))
    todo += data.get("dependencies", []) + data.get("after_dependencies", [])

print("\n".join(sorted(requirements)))
