#!/usr/bin/env python3
"""Generate JSON Schemas (draft 2020-12) for Home Assistant MQTT discovery payloads.

The schemas are converted from the validation schemas Home Assistant itself uses
(``DISCOVERY_SCHEMA`` of each MQTT platform), so they follow the installed
``homeassistant`` version exactly. Run it with the Python interpreter of a
virtual environment where ``homeassistant`` and the requirements of the MQTT
platforms are installed (see README.md).

Output (in --out, default ./out):
  components/<component>.schema.json   one self-contained schema per component,
                                       for <prefix>/<component>/[<node_id>/]<object_id>/config
  device.schema.json                   device-based discovery,
                                       for <prefix>/device/<object_id>/config
  report.json                          what could not be expressed in JSON Schema
"""

from __future__ import annotations

import argparse
import copy
import functools
import importlib
import inspect
import json
import pathlib
import types
from typing import Any

import probatio

import homeassistant.helpers.config_validation as cv
from homeassistant.components.mqtt import abbreviations, schemas, util
from homeassistant.components.mqtt.const import ENTITY_PLATFORMS, SUPPORTED_COMPONENTS
from homeassistant.const import EntityCategory, __version__ as HA_VERSION

JSON_SCHEMA_DRAFT = "https://json-schema.org/draft/2020-12/schema"

# Component name -> (module in homeassistant.components.mqtt, schema attribute)
SCHEMA_LOCATION: dict[str, tuple[str, str]] = {
    "device_automation": ("device_trigger", "TRIGGER_DISCOVERY_SCHEMA"),
}

# --------------------------------------------------------------------------- #
# Field-level validators: plain Python functions that probatio cannot read.   #
# Each one gets the JSON Schema of the canonical value Home Assistant expects. #
# Home Assistant is more lenient on input (it coerces numbers to strings,      #
# "on"/"yes" to booleans...), the schemas describe what a producer should send.#
# --------------------------------------------------------------------------- #

# Characters that valid_topic rejects: C0/C1 control characters (includes NUL).
_TOPIC_CHAR = r"[^\u0000-\u001f\u007f-\u009f"
_PUBLISH_TOPIC = {
    "type": "string",
    "minLength": 1,
    "pattern": rf"^{_TOPIC_CHAR}+#]+$",
    "description": "MQTT topic name. Wildcards are not allowed. A leading or trailing ~ is replaced by the base topic.",
}
_LEVEL = rf"(?:\+|{_TOPIC_CHAR}/+#]*)"
_SUBSCRIBE_TOPIC = {
    "type": "string",
    "minLength": 1,
    "pattern": rf"^(?:#|{_LEVEL}(?:/{_LEVEL})*(?:/#)?)$",
    "description": "MQTT topic filter. + must fill a whole level, # must be the last level. A leading or trailing ~ is replaced by the base topic.",
}
_TIME_PERIOD = {
    "type": "object",
    "properties": {
        unit: {"type": "number", "minimum": 0}
        for unit in ("days", "hours", "minutes", "seconds", "milliseconds")
    },
    "additionalProperties": False,
    "minProperties": 1,
}

FIELD_VALIDATORS: dict[Any, dict[str, Any]] = {
    cv.string: {"type": "string"},
    cv.boolean: {"type": "boolean"},
    cv.template: {"type": "string", "description": "Jinja2 template."},
    cv.icon: {"type": "string", "pattern": r"^\S*:\S*$", "examples": ["mdi:thermometer"]},
    cv.url: {"type": "string", "format": "uri"},
    cv.configuration_url: {"type": "string", "format": "uri"},
    cv.temperature_unit: {"type": "string", "enum": ["C", "F"]},
    cv.is_regex: {"type": "string", "format": "regex"},
    util.valid_publish_topic: _PUBLISH_TOPIC,
    util.valid_subscribe_topic: _SUBSCRIBE_TOPIC,
    util.valid_qos_schema: {"type": "integer", "enum": [0, 1, 2]},
    util.valid_encoding: {
        "type": "string",
        "description": "Python codec name. An empty string passes the raw payload.",
    },
    util.entity_category_without_config: {
        "title": "EntityCategoryWithoutConfig",
        "type": "string",
        "enum": [c.value for c in EntityCategory if c is not EntityCategory.CONFIG],
    },
    schemas.valid_message_expiry_interval: {
        "anyOf": [{"type": "integer", "minimum": 0}, _TIME_PERIOD],
        "description": "Message expiry interval, in seconds or as a time period.",
    },
}

# Cross-field rules that can be written in JSON Schema.
RULES: dict[Any, dict[str, Any]] = {
    # A device needs at least one value in identifiers (ids) or connections (cns).
    schemas.validate_device_has_at_least_one_identifier: {
        "anyOf": [
            {"required": [key], "properties": {key: {"minItems": 1, "minLength": 1}}}
            for key in ("identifiers", "ids", "connections", "cns")
        ]
    },
    # Written as a rule on each component in device.schema.json.
    schemas.check_unique_id: {},
}

# Functions that only normalize a value and never reject anything.
HARMLESS = {sorted, probatio.Lower, schemas.remove_self_referencing_via_device}


class Converter:
    """Convert one probatio schema, recording what it could not express."""

    def __init__(self) -> None:
        self.unconverted: set[str] = set()
        self.deprecated: dict[str, dict[str, Any]] = {}

    def convert(self, schema: Any) -> dict[str, Any]:
        return probatio.to_json_schema(schema, custom_serializer=self.serialize)

    def serialize(self, node: Any) -> Any:
        try:
            if node in FIELD_VALIDATORS:
                return copy.deepcopy(FIELD_VALIDATORS[node])
        except TypeError:  # unhashable node
            pass

        # Discriminated union (light "schema", infrared "schema"): one branch per tag.
        if isinstance(node, probatio.TaggedUnion):
            branches = []
            for tag, case in node.cases.items():
                branch = self.convert(case)
                branch.setdefault("properties", {})[node.key] = {"const": tag}
                if node.key not in branch.setdefault("required", []):
                    branch["required"].append(node.key)
                branch["x-ha-tag"] = tag
                branches.append(branch)
            if node.default is not None:
                branches.append(self.convert(node.default))
            return {"anyOf": branches, "x-ha-discriminator": node.key}

        # A bare EnsureList (options, preset_modes...) takes any value, but Home
        # Assistant uses it for lists of strings.
        if isinstance(node, probatio.EnsureList):
            return {"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]}

        # EnsureList followed by [item] (and maybe Length...): one item or a list.
        if isinstance(node, probatio.All):
            validators = list(node.validators)
            if (
                len(validators) >= 2
                and isinstance(validators[0], probatio.EnsureList)
                and isinstance(validators[1], list)
                and len(validators[1]) == 1
            ):
                item = self.convert(validators[1][0])
                if len(validators) == 2:
                    many = {"type": "array", "items": item}
                else:
                    many = self.convert(probatio.All(*validators[1:]))
                return {"anyOf": [item, many]}
            return probatio.UNSUPPORTED

        if not _is_function(node):
            return probatio.UNSUPPORTED

        if node in HARMLESS:
            return {}
        if node in RULES:
            return copy.deepcopy(RULES[node])

        # cv.deprecated / cv.removed: keep the information for the report.
        closure = inspect.getclosurevars(node).nonlocals if hasattr(node, "__code__") else {}
        if "option_removed" in closure and "key" in closure:
            self.deprecated[closure["key"]] = {
                "removed": closure["option_removed"],
                "replacement": closure.get("replacement_key"),
                "breaks_in_ha_version": closure.get("breaks_in_ha_version"),
            }
            return {}

        # Cross-field rule (validate_*): cannot be expressed, so it is reported.
        self.unconverted.add(_qualified_name(node))
        return {}


def _is_function(node: Any) -> bool:
    return isinstance(
        node,
        types.FunctionType | types.BuiltinFunctionType | functools.partial,
    ) or type(node).__name__ == "_lru_cache_wrapper"


def _qualified_name(node: Any) -> str:
    node = getattr(node, "__wrapped__", node)
    return f"{getattr(node, '__module__', '?')}.{getattr(node, '__qualname__', repr(node))}"


# --------------------------------------------------------------------------- #
# Abbreviations and the ~ base topic                                           #
# --------------------------------------------------------------------------- #

def _invert(table: dict[str, str]) -> dict[str, str]:
    return {full: abbr for abbr, full in table.items() if abbr != full}


ENTITY = _invert(abbreviations.ABBREVIATIONS)
DEVICE = _invert(abbreviations.DEVICE_ABBREVIATIONS)
ORIGIN = _invert(abbreviations.ORIGIN_ABBREVIATIONS)
CHILD_DEVICE = {**ENTITY, **DEVICE}

# Which abbreviation table applies below a given property.
NESTED_CONTEXT = {
    "device": DEVICE,
    "child_device": DEVICE,
    "origin": ORIGIN,
    "availability": ENTITY,
    "child_devices": CHILD_DEVICE,
}


def add_abbreviations(node: Any, table: dict[str, str] | None, *, base_topic: bool) -> None:
    """Accept the abbreviated name of every property, and the ~ base topic."""
    if not isinstance(node, dict):
        return
    for key in ("anyOf", "allOf", "oneOf"):
        for branch in node.get(key, []):
            add_abbreviations(branch, table, base_topic=base_topic)
    for key in ("items", "then", "else"):
        if key in node:
            add_abbreviations(node[key], table, base_topic=base_topic)

    properties = node.get("properties")
    if properties is not None:
        for name, sub in list(properties.items()):
            nested = NESTED_CONTEXT.get(name)
            add_abbreviations(sub, nested, base_topic=nested is ENTITY or nested is CHILD_DEVICE)
        if table:
            for name in list(properties):
                abbr = table.get(name)
                if abbr and abbr not in properties:
                    properties[abbr] = properties[name]
                    # Tells code generators which short name to send.
                    properties[name] = {**properties[name], "x-ha-abbreviation": abbr}
            required = node.get("required", [])
            if any(name in table for name in required):
                node["required"] = [name for name in required if name not in table]
                if not node["required"]:
                    del node["required"]
                node.setdefault("allOf", []).extend(
                    {"anyOf": [{"required": [name]}, {"required": [table[name]]}]}
                    for name in required
                    if name in table
                )
        if base_topic and table is not None:
            properties.setdefault(
                "~",
                {"type": "string", "description": "Base topic, replaces a leading or trailing ~ in the *_topic options."},
            )
    elif base_topic and table is not None and node.get("type") == "object":
        node["properties"] = {"~": {"type": "string"}}


# --------------------------------------------------------------------------- #
# Device-based discovery                                                       #
# --------------------------------------------------------------------------- #

# In a device payload, each component inherits the device and origin, and the
# shared options set at the root (state_topic, command_topic, qos...).
INHERITED = {"device", "origin", *schemas.SHARED_OPTIONS}


def relax_inherited(node: Any) -> Any:
    """Copy a component schema, without requiring the options it can inherit."""
    node = copy.deepcopy(node)

    def walk(n: Any) -> None:
        if not isinstance(n, dict):
            return
        if "required" in n:
            n["required"] = [k for k in n["required"] if k not in INHERITED]
            if not n["required"]:
                del n["required"]
        if "allOf" in n:
            # Drop the "full name or abbreviation" rules added by add_abbreviations.
            n["allOf"] = [
                rule
                for rule in n["allOf"]
                if not (
                    set(rule) == {"anyOf"}
                    and len(rule["anyOf"]) == 2
                    and all(set(r) == {"required"} for r in rule["anyOf"])
                    and rule["anyOf"][0]["required"][0] in INHERITED
                )
            ]
        for key in ("anyOf", "allOf", "oneOf"):
            for branch in n.get(key, []):
                walk(branch)
        for key in ("then", "else"):
            walk(n.get(key))

    walk(node)
    return node


def _platform_dispatch(platforms: list[str]) -> dict[str, Any]:
    """Validate a component of a device payload against its platform schema."""
    rules = []
    for platform in platforms:
        then: dict[str, Any] = {"$ref": f"#/$defs/{platform}"}
        if platform in ENTITY_PLATFORMS:
            # check_unique_id: an entity needs a unique ID, unless the component
            # only holds its platform (that removes the component).
            then = {
                "allOf": [
                    then,
                    {"anyOf": [{"required": ["unique_id"]}, {"required": ["uniq_id"]}, {"maxProperties": 1}]},
                ]
            }
        rules.append(
            {
                "if": {
                    "anyOf": [
                        {"required": ["platform"], "properties": {"platform": {"const": platform}}},
                        {"required": ["p"], "properties": {"p": {"const": platform}}},
                    ]
                },
                "then": then,
            }
        )
    return {
        "type": "object",
        "properties": {"platform": {"enum": platforms}, "p": {"enum": platforms}},
        "anyOf": [{"required": ["platform"]}, {"required": ["p"]}],
        "allOf": rules,
    }


def device_schema(converter: Converter) -> dict[str, Any]:
    schema = converter.convert(schemas.DEVICE_DISCOVERY_SCHEMA)
    props = schema["properties"]
    # Device information without child_device, as used by device triggers and tags.
    props["device"]["title"] = "BaseDeviceInfo"
    props["components"] = {
        "type": "object",
        "additionalProperties": _platform_dispatch(list(SUPPORTED_COMPONENTS)),
    }
    child = props["child_devices"]["items"]
    child["properties"]["components"] = {
        "type": "object",
        "additionalProperties": _platform_dispatch([str(p) for p in ENTITY_PLATFORMS]),
    }
    add_abbreviations(schema, ENTITY, base_topic=True)
    # validate_device_discovery_components
    schema.setdefault("allOf", []).append(
        {
            "anyOf": [
                {"required": [key]}
                for key in ("components", "cmps", "child_devices", "cdevs")
            ]
        }
    )
    return schema


# --------------------------------------------------------------------------- #

def apply_tag_defaults(schema: dict[str, Any]) -> None:
    """Let the default branch of a union be chosen when its tag is left out.

    The light schema sets ``schema: basic`` by default before routing on it, so a
    light payload without ``schema`` is a basic light.
    """
    for union in schema.get("allOf", []) + [schema]:
        key = union.get("x-ha-discriminator")
        if key is None:
            continue
        default = schema.get("properties", {}).get(key, {}).get("default")
        for branch in union["anyOf"]:
            if branch.get("x-ha-tag") == default and key in branch.get("required", []):
                branch["required"].remove(key)


def load_schema(component: str) -> Any:
    module, attr = SCHEMA_LOCATION.get(component, (component, "DISCOVERY_SCHEMA"))
    return getattr(importlib.import_module(f"homeassistant.components.mqtt.{module}"), attr)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=pathlib.Path, default=pathlib.Path("out"))
    args = parser.parse_args()
    (args.out / "components").mkdir(parents=True, exist_ok=True)

    defs: dict[str, Any] = {}
    report: dict[str, Any] = {"home_assistant_version": HA_VERSION, "components": {}}

    for component in SUPPORTED_COMPONENTS:
        converter = Converter()
        schema = converter.convert(load_schema(component))
        apply_tag_defaults(schema)
        add_abbreviations(schema, ENTITY, base_topic=True)
        for key, info in converter.deprecated.items():
            prop = schema.get("properties", {}).get(key)
            if prop is not None:
                prop["deprecated"] = True
        defs[component] = relax_inherited(schema)
        report["components"][component] = {
            "unconverted_rules": sorted(converter.unconverted),
            "deprecated_options": converter.deprecated,
        }
        _write(
            args.out / "components" / f"{component}.schema.json",
            {
                "$schema": JSON_SCHEMA_DRAFT,
                "title": f"MQTT discovery payload: {component}",
                "description": f"Payload of <discovery_prefix>/{component}/[<node_id>/]<object_id>/config. Home Assistant {HA_VERSION}.",
                **schema,
            },
        )

    converter = Converter()
    device = device_schema(converter)
    report["device"] = {"unconverted_rules": sorted(converter.unconverted)}
    _write(
        args.out / "device.schema.json",
        {
            "$schema": JSON_SCHEMA_DRAFT,
            "title": "MQTT device discovery payload",
            "description": f"Payload of <discovery_prefix>/device/<object_id>/config. Home Assistant {HA_VERSION}.",
            **device,
            "$defs": defs,
        },
    )
    _write(args.out / "report.json", report)

    unconverted = sum(len(c["unconverted_rules"]) for c in report["components"].values())
    print(f"Home Assistant {HA_VERSION}: {len(defs)} components written to {args.out}")
    print(f"{unconverted} cross-field rules could not be expressed (see report.json)")


def _write(path: pathlib.Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n")


if __name__ == "__main__":
    main()
