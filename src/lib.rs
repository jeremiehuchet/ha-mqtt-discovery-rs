//! Typed [Home Assistant MQTT discovery](https://www.home-assistant.io/integrations/mqtt/#mqtt-discovery)
//! payloads.
//!
//! The types in this crate are generated from the validation schemas Home Assistant
//! itself uses for discovery payloads, see [`HA_VERSION`] for the version they come
//! from. Each platform has its own type ([`Sensor`], [`Switch`], [`Light`]...), and
//! [`Component`] holds any of them.
//!
//! Payloads are serialized with the abbreviated option names (`stat_t` for
//! `state_topic`...), and deserialized from both the full and the abbreviated names.
//!
//! ```
//! use ha_mqtt_discovery::{Component, DeviceInfo, Sensor};
//!
//! let sensor = Sensor::builder()
//!     .name("Temperature")
//!     .unique_id("kitchen_temperature")
//!     .state_topic("kitchen/temperature")
//!     .unit_of_measurement("°C")
//!     .device(DeviceInfo::builder().identifiers(vec!["kitchen".into()]).build())
//!     .build();
//!
//! let component = Component::from(sensor);
//! assert_eq!(
//!     ha_mqtt_discovery::component_topic("homeassistant", &component, None, "kitchen_temperature"),
//!     "homeassistant/sensor/kitchen_temperature/config"
//! );
//! ```

mod generated;
pub use generated::*;

#[cfg(feature = "rumqttc")]
mod publisher;
#[cfg(feature = "rumqttc")]
pub use publisher::{Error, HomeAssistantMqtt};

/// The discovery topic of a single component:
/// `<discovery_prefix>/<component>/[<node_id>/]<object_id>/config`.
///
/// `node_id` and `object_id` may only contain `[a-zA-Z0-9_-]`, see [`object_id`].
pub fn component_topic(
    discovery_prefix: &str,
    component: &Component,
    node_id: Option<&str>,
    object_id: &str,
) -> String {
    let prefix = discovery_prefix.trim_end_matches('/');
    let platform = component.platform();
    match node_id {
        Some(node_id) => format!("{prefix}/{platform}/{node_id}/{object_id}/config"),
        None => format!("{prefix}/{platform}/{object_id}/config"),
    }
}

/// The discovery topic of a device: `<discovery_prefix>/device/<object_id>/config`.
pub fn device_topic(discovery_prefix: &str, object_id: &str) -> String {
    let prefix = discovery_prefix.trim_end_matches('/');
    format!("{prefix}/device/{object_id}/config")
}

/// Turn any text into a valid node ID or object ID, by replacing the characters
/// outside `[a-zA-Z0-9_-]` with `_`.
pub fn object_id(text: &str) -> String {
    text.chars()
        .map(|c| match c {
            'a'..='z' | 'A'..='Z' | '0'..='9' | '_' | '-' => c,
            _ => '_',
        })
        .collect()
}
