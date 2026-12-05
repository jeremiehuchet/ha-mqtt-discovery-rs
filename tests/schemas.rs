//! The payloads built with the generated types must validate against the JSON
//! Schemas exported from Home Assistant.

use ha_mqtt_discovery::{
    Availability, BaseDeviceInfo, Component, DeviceDiscovery, DeviceInfo, Light, LightBasic,
    LightJson, Origin, Sensor, SensorDeviceClass, StateClass, Switch, SupportedColorModes,
};
use serde_json::{Value, json};
use std::collections::HashMap;

fn schema(path: &str) -> jsonschema::Validator {
    let file = format!("{}/schemas/{path}", env!("CARGO_MANIFEST_DIR"));
    let schema: Value = serde_json::from_str(&std::fs::read_to_string(&file).unwrap()).unwrap();
    jsonschema::options()
        .should_validate_formats(true)
        .build(&schema)
        .unwrap_or_else(|err| panic!("{file} is not a valid schema: {err}"))
}

fn assert_valid(path: &str, payload: &Value) {
    let errors: Vec<String> = schema(path)
        .iter_errors(payload)
        .map(|err| format!("{}: {err}", err.instance_path()))
        .collect();
    assert!(errors.is_empty(), "{payload:#}\n{}", errors.join("\n"));
}

fn device() -> DeviceInfo {
    DeviceInfo::builder()
        .identifiers(vec!["barometer-09AF".into()])
        .name("Barometer")
        .manufacturer("Awesome corp")
        .build()
}

fn sensor() -> Sensor {
    Sensor::builder()
        .name("Pressure")
        .unique_id("barometer_pressure")
        .state_topic("~/pressure")
        .base_topic("barometer")
        .device_class(SensorDeviceClass::AtmosphericPressure)
        .state_class(StateClass::Measurement)
        .unit_of_measurement("hPa")
        .availability(vec![Availability::builder().topic("barometer/status").build()])
        .device(device())
        .build()
}

#[test]
fn sensor_is_serialized_with_abbreviations() {
    let payload = serde_json::to_value(sensor()).unwrap();
    assert_eq!(
        payload,
        json!({
            "name": "Pressure",
            "uniq_id": "barometer_pressure",
            "stat_t": "~/pressure",
            "~": "barometer",
            "dev_cla": "atmospheric_pressure",
            "stat_cla": "measurement",
            "unit_of_meas": "hPa",
            "avty": [{"t": "barometer/status"}],
            "dev": {"ids": ["barometer-09AF"], "name": "Barometer", "mf": "Awesome corp"},
        })
    );
    assert_valid("components/sensor.schema.json", &payload);
}

#[test]
fn payload_with_full_names_is_deserialized() {
    let sensor: Sensor = serde_json::from_value(json!({
        "name": "Pressure",
        "state_topic": "barometer/pressure",
        "device": {"identifiers": ["barometer-09AF"]},
    }))
    .unwrap();
    assert_eq!(sensor.state_topic, "barometer/pressure");
    assert_eq!(sensor.device.unwrap().identifiers.unwrap(), ["barometer-09AF"]);
}

#[test]
fn light_variants_are_tagged_with_their_schema() {
    let json_light = Light::from(
        LightJson::builder()
            .command_topic("kitchen/light/set")
            .supported_color_modes(vec![SupportedColorModes::Rgb])
            .build(),
    );
    let payload = serde_json::to_value(&json_light).unwrap();
    assert_eq!(payload["schema"], "json");
    assert_valid("components/light.schema.json", &payload);

    let basic_light = Light::from(LightBasic::builder().command_topic("hall/light/set").build());
    assert_valid(
        "components/light.schema.json",
        &serde_json::to_value(&basic_light).unwrap(),
    );
}

#[test]
fn invalid_payload_is_rejected_by_the_schema() {
    let mut payload = serde_json::to_value(sensor()).unwrap();
    payload["qos"] = json!(3);
    assert!(!schema("components/sensor.schema.json").is_valid(&payload));
}

#[test]
fn device_discovery_payload_is_valid() {
    let switch = Switch::builder()
        .unique_id("barometer_heater")
        .command_topic("barometer/heater/set")
        .build();
    let device = DeviceDiscovery::builder()
        .device(
            BaseDeviceInfo::builder()
                .identifiers(vec!["barometer-09AF".into()])
                .build(),
        )
        .origin(Origin::builder().name("ha-mqtt-discovery tests").build())
        .components(HashMap::from([
            ("pressure".to_string(), Component::from(sensor())),
            ("heater".to_string(), Component::from(switch)),
        ]))
        .build();

    let payload = serde_json::to_value(&device).unwrap();
    assert_eq!(payload["cmps"]["heater"]["p"], "switch");
    assert_eq!(payload["cmps"]["pressure"]["p"], "sensor");
    assert_valid("device.schema.json", &payload);

    let parsed: DeviceDiscovery = serde_json::from_value(payload).unwrap();
    assert_eq!(parsed, device);
}

#[test]
fn every_component_has_a_schema() {
    let dir = format!("{}/schemas/components", env!("CARGO_MANIFEST_DIR"));
    assert_eq!(Component::PLATFORMS.len(), std::fs::read_dir(dir).unwrap().count());
    for platform in Component::PLATFORMS {
        schema(&format!("components/{platform}.schema.json"));
    }
}
