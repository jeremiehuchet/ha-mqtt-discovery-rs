#!/usr/bin/env python3
"""Check the generated schemas.

1. Every schema is a valid JSON Schema (draft 2020-12).
2. Hand-written payloads are accepted or rejected as expected.
3. Discovery examples from the documentation (*.mqtt.markdown, mqtt.markdown) validate.

Usage: check.py <schemas dir> [<home-assistant.io source/_integrations dir>]
"""

from __future__ import annotations

import json
import pathlib
import re
import sys

from jsonschema import Draft202012Validator

out = pathlib.Path(sys.argv[1])
docs = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else None

validators: dict[str, Draft202012Validator] = {}
for path in sorted(out.glob("components/*.schema.json")) + [out / "device.schema.json"]:
    schema = json.loads(path.read_text())
    Draft202012Validator.check_schema(schema)
    name = "device" if path.name == "device.schema.json" else path.name.split(".")[0]
    validators[name] = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
print(f"1. {len(validators)} schemas are valid JSON Schema")


def errors(kind: str, payload: dict) -> list[str]:
    return [
        f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message[:140]}"
        for e in validators[kind].iter_errors(payload)
    ]


CASES = [
    ("sensor", True, {"name": "Temp", "state_topic": "home/temp", "unit_of_measurement": "°C"}),
    ("sensor", True, {"~": "home/temp", "stat_t": "~/state", "uniq_id": "t1", "dev": {"ids": "t1"}}),
    ("sensor", True, {"state_topic": "home/temp", "expire_after": 60, "qos": 1}),
    ("sensor", False, {"name": "No state topic"}),
    ("sensor", False, {"state_topic": "home/temp", "qos": 3}),
    ("sensor", False, {"state_topic": "home/temp", "device_class": "not_a_class"}),
    ("sensor", False, {"state_topic": "home/temp", "dev": {"name": "No identifier"}}),
    ("switch", True, {"command_topic": "home/switch/set", "state_topic": "home/switch/+"}),
    ("switch", False, {"command_topic": "home/switch/#"}),
    ("light", True, {"schema": "json", "command_topic": "home/light/set", "supported_color_modes": ["rgb"]}),
    ("light", False, {"schema": "unknown", "command_topic": "home/light/set"}),
    ("device", True, {
        "dev": {"ids": "ea334450945afc", "name": "Kitchen"},
        "o": {"name": "bla2mqtt"},
        "cmps": {
            "temp": {"p": "sensor", "stat_t": "kitchen/temp", "uniq_id": "kt1"},
            "light": {"p": "light", "cmd_t": "kitchen/light/set", "uniq_id": "kl1"},
        },
    }),
    ("device", True, {"dev": {"ids": "x"}, "o": {"name": "y"}, "stat_t": "root/state",
                      "cmps": {"t": {"p": "sensor", "uniq_id": "t"}}}),  # inherited state_topic
    ("sensor", True, {"stat_t": "a/b", "dev": {"ids": "strip", "cdev": {"ids": "outlet_1"}}}),
    ("device", False, {"dev": {"ids": "x"}, "o": {"name": "y"}}),  # no components
    ("device", False, {"dev": {"ids": "x"}, "o": {"name": "y"},
                       "cmps": {"t": {"p": "sensor", "stat_t": "a/b"}}}),  # no unique_id
    # Known limitation: Home Assistant rejects this (state_topic is missing both at
    # the root and in the component), but JSON Schema cannot make a component
    # depend on the root, so the schema only checks options a component cannot inherit.
    ("device", True, {"dev": {"ids": "x"}, "o": {"name": "y"},
                      "cmps": {"t": {"p": "sensor", "uniq_id": "t"}}}),
]

failures = 0
for kind, expected, payload in CASES:
    found = errors(kind, payload)
    if (not found) != expected:
        failures += 1
        print(f"   FAIL {kind} expected {'valid' if expected else 'invalid'}: {payload}\n        {found[:3]}")
print(f"2. {len(CASES) - failures}/{len(CASES)} hand-written cases behave as expected")

if docs:
    topic_re = re.compile(r"[\w-]+/(\w+)/(?:[\w-]+/)?[\w-]+/config")
    checked = invalid = 0
    for page in sorted(docs.glob("*mqtt.markdown")):
        lines = page.read_text().splitlines()
        for i, line in enumerate(lines):
            if not line.strip().startswith("```json"):
                continue
            context = "\n".join(lines[max(0, i - 10):i])
            topics = topic_re.findall(context)
            if not topics or topics[-1] not in validators:
                continue
            end = next(j for j in range(i + 1, len(lines)) if lines[j].strip().startswith("```"))
            try:
                payload = json.loads("\n".join(lines[i + 1:end]))
            except json.JSONDecodeError as err:
                print(f"   SKIP {page.name}:{i + 1} not valid JSON ({err.msg})")
                continue
            checked += 1
            if found := errors(topics[-1], payload):
                invalid += 1
                print(f"   INVALID {page.name}:{i + 1} ({topics[-1]})")
                for message in found[:4]:
                    print(f"      {message}")
    print(f"3. {checked - invalid}/{checked} discovery examples from the documentation validate")
    failures += invalid

sys.exit(1 if failures else 0)
