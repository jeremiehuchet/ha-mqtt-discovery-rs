Home Assistant MQTT discovery
=============================

Typed Rust payloads for [Home Assistant MQTT discovery](https://www.home-assistant.io/integrations/mqtt/#mqtt-discovery).

The types are generated from the validation schemas Home Assistant itself uses for
discovery payloads, so they follow Home Assistant exactly. `HA_VERSION` tells which
version they come from.

```rust
use ha_mqtt_discovery::{Component, DeviceInfo, HomeAssistantMqtt, Sensor, SensorDeviceClass};

let sensor = Sensor::builder()
    .name("Temperature")
    .unique_id("kitchen_temperature")
    .state_topic("kitchen/temperature")
    .device_class(SensorDeviceClass::Temperature)
    .unit_of_measurement("°C")
    .device(DeviceInfo::builder().identifiers(vec!["kitchen".into()]).build())
    .build();

let ha = HomeAssistantMqtt::new(mqtt_client, "homeassistant");
ha.publish_component(None, "kitchen_temperature", &Component::from(sensor)).await?;
```

- Each platform has its own type (`Sensor`, `Switch`, `Light`...), and `Component`
  holds any of them. `DeviceDiscovery` is the payload of device-based discovery.
- Payloads are serialized with the abbreviated option names (`stat_t`...), and
  deserialized from both the full and the abbreviated names.
- The `rumqttc` feature (enabled by default) adds `HomeAssistantMqtt`, which publishes
  payloads with a [rumqttc](https://docs.rs/rumqttc) client.

## How the code is generated

```
Home Assistant (PyPI)  ──export_schemas.py──▶  schemas/*.schema.json  ──codegen_rust.py──▶  src/generated/*.rs
```

1. `generator/export_schemas.py` imports the MQTT integration of the Home Assistant
   version in `generator/HA_VERSION`, and converts the `DISCOVERY_SCHEMA` of each
   platform to JSON Schema (draft 2020-12) with Home Assistant's validation library.
   It writes `schemas/`:
   - `components/<platform>.schema.json`: payload of `<prefix>/<platform>/.../config`
   - `device.schema.json`: payload of `<prefix>/device/<object_id>/config`
   - `report.json`: the validation rules that JSON Schema cannot express
2. `generator/codegen_rust.py` generates the Rust types of `src/generated/` from
   `schemas/`. It only needs the Python standard library.

Both `schemas/` and `src/generated/` are committed. Do not edit them by hand.

## Development

The Nix flake provides everything, including the commands below. With direnv, the
environment loads when you enter the directory; otherwise run `nix develop`.

| Command | What it does |
|---|---|
| `ha-update [version]` | Move to a Home Assistant version (the latest release by default), regenerate the schemas and the code, and run the tests. |
| `ha-export-schemas` | Regenerate `schemas/` from `generator/HA_VERSION`, and check them. |
| `ha-codegen` | Regenerate `src/generated/` from `schemas/`. |
| `ha-check-docs <home-assistant.io checkout>` | Check the discovery examples of the documentation against the schemas. |

The Home Assistant versions are installed with uv in `.cache/ha-venv/`.

The commands also run without entering the environment, for example
`nix run .#ha-update`.

## Updates

`.github/workflows/update.yml` runs `ha-update` every Monday, and opens a pull request
when a new Home Assistant release changes the schemas or the types. Renovate keeps
the Rust dependencies, the GitHub Actions and `flake.lock` up to date.
