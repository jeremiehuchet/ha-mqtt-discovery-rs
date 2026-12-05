use crate::{Component, DeviceDiscovery, component_topic, device_topic};
use rumqttc::v5::{AsyncClient, ClientError, mqttbytes::QoS};
use std::fmt;

/// Publishes discovery payloads with a [rumqttc](https://docs.rs/rumqttc) client.
///
/// Payloads are published retained, with QoS 1, so Home Assistant finds them again
/// when it restarts.
#[derive(Clone)]
pub struct HomeAssistantMqtt {
    client: AsyncClient,
    discovery_prefix: String,
}

impl HomeAssistantMqtt {
    /// `discovery_prefix` is `homeassistant` unless it was changed in Home Assistant.
    pub fn new(client: AsyncClient, discovery_prefix: impl Into<String>) -> Self {
        Self {
            client,
            discovery_prefix: discovery_prefix.into(),
        }
    }

    /// Publish one component on
    /// `<discovery_prefix>/<component>/[<node_id>/]<object_id>/config`.
    pub async fn publish_component(
        &self,
        node_id: Option<&str>,
        object_id: &str,
        component: &Component,
    ) -> Result<(), Error> {
        let topic = component_topic(&self.discovery_prefix, component, node_id, object_id);
        self.publish(topic, serde_json::to_vec(component)?).await
    }

    /// Remove a component published with [`Self::publish_component`].
    pub async fn remove_component(
        &self,
        node_id: Option<&str>,
        object_id: &str,
        component: &Component,
    ) -> Result<(), Error> {
        let topic = component_topic(&self.discovery_prefix, component, node_id, object_id);
        self.publish(topic, Vec::new()).await
    }

    /// Publish a device and all its components on
    /// `<discovery_prefix>/device/<object_id>/config`.
    pub async fn publish_device(
        &self,
        object_id: &str,
        device: &DeviceDiscovery,
    ) -> Result<(), Error> {
        let topic = device_topic(&self.discovery_prefix, object_id);
        self.publish(topic, serde_json::to_vec(device)?).await
    }

    /// Remove a device published with [`Self::publish_device`], and its components.
    pub async fn remove_device(&self, object_id: &str) -> Result<(), Error> {
        let topic = device_topic(&self.discovery_prefix, object_id);
        self.publish(topic, Vec::new()).await
    }

    async fn publish(&self, topic: String, payload: Vec<u8>) -> Result<(), Error> {
        self.client
            .publish(topic, QoS::AtLeastOnce, true, payload)
            .await?;
        Ok(())
    }
}

/// An error while publishing a discovery payload.
#[derive(Debug)]
pub enum Error {
    /// The payload could not be serialized.
    Serialization(serde_json::Error),
    /// The MQTT client rejected the message.
    Client(Box<ClientError>),
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Serialization(err) => write!(f, "cannot serialize the discovery payload: {err}"),
            Self::Client(err) => write!(f, "cannot publish the discovery payload: {err}"),
        }
    }
}

impl std::error::Error for Error {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            Self::Serialization(err) => Some(err),
            Self::Client(err) => Some(err.as_ref()),
        }
    }
}

impl From<serde_json::Error> for Error {
    fn from(err: serde_json::Error) -> Self {
        Self::Serialization(err)
    }
}

impl From<ClientError> for Error {
    fn from(err: ClientError) -> Self {
        Self::Client(Box::new(err))
    }
}
