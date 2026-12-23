//! JSON-RPC 2.0 envelope types with strict Mana `protocol_version` validation.

use std::fmt;

use schemars::JsonSchema;
use serde::{de::DeserializeOwned, Deserialize, Serialize};
use serde_json::{Map, Value};

use crate::error::ProtocolError;
use crate::{JSONRPC_VERSION, PROTOCOL_VERSION};

/// JSON-RPC request/response identifier (non-null string or integer).
#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize, Deserialize, JsonSchema)]
#[serde(untagged)]
pub enum RpcId {
    String(String),
    Number(i64),
}

impl fmt::Display for RpcId {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::String(s) => f.write_str(s),
            Self::Number(n) => write!(f, "{n}"),
        }
    }
}

impl From<String> for RpcId {
    fn from(value: String) -> Self {
        Self::String(value)
    }
}

impl From<&str> for RpcId {
    fn from(value: &str) -> Self {
        Self::String(value.to_owned())
    }
}

impl From<i64> for RpcId {
    fn from(value: i64) -> Self {
        Self::Number(value)
    }
}

/// JSON-RPC 2.0 error object returned inside a [`JsonRpcResponse`].
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct JsonRpcError {
    pub code: i32,
    pub message: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub data: Option<Value>,
}

impl JsonRpcError {
    /// Creates an error object without extra structured data.
    pub fn new(code: i32, message: impl Into<String>) -> Self {
        Self {
            code,
            message: message.into(),
            data: None,
        }
    }

    /// Creates an error object with structured diagnostic data.
    pub fn with_data(code: i32, message: impl Into<String>, data: Value) -> Self {
        Self {
            code,
            message: message.into(),
            data: Some(data),
        }
    }
}

/// JSON-RPC 2.0 request envelope expecting a matching [`JsonRpcResponse`].
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct JsonRpcRequest {
    pub jsonrpc: String,
    pub protocol_version: String,
    pub id: RpcId,
    pub method: String,
    #[serde(default = "empty_object")]
    pub params: Value,
}

impl JsonRpcRequest {
    /// Constructs a validated v1.0 request envelope with raw JSON parameters.
    pub fn new(id: impl Into<RpcId>, method: impl Into<String>, params: Value) -> Self {
        Self {
            jsonrpc: JSONRPC_VERSION.to_owned(),
            protocol_version: PROTOCOL_VERSION.to_owned(),
            id: id.into(),
            method: method.into(),
            params,
        }
    }

    /// Constructs a v1.0 request envelope by serializing typed parameters.
    pub fn typed<P: Serialize>(
        id: impl Into<RpcId>,
        method: impl Into<String>,
        params: &P,
    ) -> Result<Self, ProtocolError> {
        let value = serde_json::to_value(params)?;
        Ok(Self::new(id, method, value))
    }

    /// Deserializes `params` into the requested strongly typed payload.
    pub fn parse_params<P: DeserializeOwned>(&self) -> Result<P, ProtocolError> {
        serde_json::from_value(self.params.clone())
            .map_err(|err| ProtocolError::InvalidParams(err.to_string()))
    }

    /// Validates `jsonrpc`, `protocol_version`, and `method`.
    pub fn validate(&self) -> Result<(), ProtocolError> {
        validate_versions(&self.jsonrpc, &self.protocol_version)?;
        if self.method.trim().is_empty() {
            return Err(ProtocolError::InvalidRequest(
                "request method must not be empty".to_owned(),
            ));
        }
        Ok(())
    }
}

/// JSON-RPC 2.0 response envelope containing either `result` or `error`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct JsonRpcResponse {
    pub jsonrpc: String,
    pub protocol_version: String,
    pub id: RpcId,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub result: Option<Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub error: Option<JsonRpcError>,
}

impl JsonRpcResponse {
    /// Constructs a successful response with a raw JSON result.
    pub fn ok(id: impl Into<RpcId>, result: Value) -> Self {
        Self {
            jsonrpc: JSONRPC_VERSION.to_owned(),
            protocol_version: PROTOCOL_VERSION.to_owned(),
            id: id.into(),
            result: Some(result),
            error: None,
        }
    }

    /// Constructs a successful response by serializing a typed result payload.
    pub fn ok_typed<R: Serialize>(id: impl Into<RpcId>, result: &R) -> Result<Self, ProtocolError> {
        let value = serde_json::to_value(result)?;
        Ok(Self::ok(id, value))
    }

    /// Constructs an error response.
    pub fn err(id: impl Into<RpcId>, error: JsonRpcError) -> Self {
        Self {
            jsonrpc: JSONRPC_VERSION.to_owned(),
            protocol_version: PROTOCOL_VERSION.to_owned(),
            id: id.into(),
            result: None,
            error: Some(error),
        }
    }

    /// Returns `true` if this response carries a `result`.
    pub fn is_ok(&self) -> bool {
        self.result.is_some() && self.error.is_none()
    }

    /// Returns `true` if this response carries an `error`.
    pub fn is_err(&self) -> bool {
        self.error.is_some() && self.result.is_none()
    }

    /// Deserializes `result` into the expected strongly typed payload.
    pub fn parse_result<R: DeserializeOwned>(&self) -> Result<R, ProtocolError> {
        let Some(value) = &self.result else {
            return Err(ProtocolError::InvalidParams(
                "response does not contain a result field".to_owned(),
            ));
        };
        serde_json::from_value(value.clone())
            .map_err(|err| ProtocolError::InvalidParams(err.to_string()))
    }

    /// Validates `jsonrpc`, `protocol_version`, and mutual exclusivity of `result`/`error`.
    pub fn validate(&self) -> Result<(), ProtocolError> {
        validate_versions(&self.jsonrpc, &self.protocol_version)?;
        match (&self.result, &self.error) {
            (Some(_), None) | (None, Some(_)) => Ok(()),
            (Some(_), Some(_)) => Err(ProtocolError::InvalidRequest(
                "response must not contain both result and error".to_owned(),
            )),
            (None, None) => Err(ProtocolError::InvalidRequest(
                "response must contain either result or error".to_owned(),
            )),
        }
    }
}

/// One-way JSON-RPC 2.0 notification envelope (no `id`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct JsonRpcNotification {
    pub jsonrpc: String,
    pub protocol_version: String,
    pub method: String,
    #[serde(default = "empty_object")]
    pub params: Value,
}

impl JsonRpcNotification {
    /// Constructs a v1.0 notification envelope with raw JSON parameters.
    pub fn new(method: impl Into<String>, params: Value) -> Self {
        Self {
            jsonrpc: JSONRPC_VERSION.to_owned(),
            protocol_version: PROTOCOL_VERSION.to_owned(),
            method: method.into(),
            params,
        }
    }

    /// Constructs a v1.0 notification envelope by serializing typed parameters.
    pub fn typed<P: Serialize>(
        method: impl Into<String>,
        params: &P,
    ) -> Result<Self, ProtocolError> {
        let value = serde_json::to_value(params)?;
        Ok(Self::new(method, value))
    }

    /// Deserializes `params` into the requested strongly typed payload.
    pub fn parse_params<P: DeserializeOwned>(&self) -> Result<P, ProtocolError> {
        serde_json::from_value(self.params.clone())
            .map_err(|err| ProtocolError::InvalidParams(err.to_string()))
    }

    /// Validates `jsonrpc`, `protocol_version`, and `method`.
    pub fn validate(&self) -> Result<(), ProtocolError> {
        validate_versions(&self.jsonrpc, &self.protocol_version)?;
        if self.method.trim().is_empty() {
            return Err(ProtocolError::InvalidRequest(
                "notification method must not be empty".to_owned(),
            ));
        }
        Ok(())
    }
}

/// Parsed JSON-RPC 2.0 message union.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(untagged)]
pub enum RpcMessage {
    Request(JsonRpcRequest),
    Response(JsonRpcResponse),
    Notification(JsonRpcNotification),
}

impl RpcMessage {
    /// Validates the envelope according to JSON-RPC 2.0 and Mana v1.0 rules.
    pub fn validate(&self) -> Result<(), ProtocolError> {
        match self {
            Self::Request(req) => req.validate(),
            Self::Response(resp) => resp.validate(),
            Self::Notification(notif) => notif.validate(),
        }
    }

    /// Strictly parses and validates an [`RpcMessage`] from a generic JSON [`Value`].
    ///
    /// Inspecting the JSON object directly yields explicit error variants for version
    /// mismatches, missing fields, and ambiguous envelopes.
    pub fn from_value_strict(value: Value) -> Result<Self, ProtocolError> {
        let Value::Object(map) = value else {
            return Err(ProtocolError::InvalidRequest(
                "message must be a JSON object".to_owned(),
            ));
        };

        validate_version_fields(&map)?;

        let has_id = map.contains_key("id");
        let has_method = map.contains_key("method");
        let has_result = map.contains_key("result");
        let has_error = map.contains_key("error");

        let message = if has_method {
            if has_result || has_error {
                return Err(ProtocolError::InvalidRequest(
                    "request or notification must not contain result or error".to_owned(),
                ));
            }
            if has_id {
                let req: JsonRpcRequest =
                    serde_json::from_value(Value::Object(map)).map_err(|err| {
                        ProtocolError::InvalidRequest(format!("invalid request envelope: {err}"))
                    })?;
                Self::Request(req)
            } else {
                let notif: JsonRpcNotification = serde_json::from_value(Value::Object(map))
                    .map_err(|err| {
                        ProtocolError::InvalidRequest(format!(
                            "invalid notification envelope: {err}"
                        ))
                    })?;
                Self::Notification(notif)
            }
        } else if has_result || has_error {
            if !has_id {
                return Err(ProtocolError::InvalidRequest(
                    "response must include a non-null id".to_owned(),
                ));
            }
            if has_result && has_error {
                return Err(ProtocolError::InvalidRequest(
                    "response must not contain both result and error".to_owned(),
                ));
            }
            let resp: JsonRpcResponse =
                serde_json::from_value(Value::Object(map)).map_err(|err| {
                    ProtocolError::InvalidRequest(format!("invalid response envelope: {err}"))
                })?;
            Self::Response(resp)
        } else {
            return Err(ProtocolError::InvalidRequest(
                "message must contain method (request/notification) or result/error (response)"
                    .to_owned(),
            ));
        };

        message.validate()?;
        Ok(message)
    }

    /// Returns the method name for requests and notifications, or `None` for responses.
    pub fn method(&self) -> Option<&str> {
        match self {
            Self::Request(req) => Some(&req.method),
            Self::Notification(notif) => Some(&notif.method),
            Self::Response(_) => None,
        }
    }

    /// Returns the message ID for requests and responses, or `None` for notifications.
    pub fn id(&self) -> Option<&RpcId> {
        match self {
            Self::Request(req) => Some(&req.id),
            Self::Response(resp) => Some(&resp.id),
            Self::Notification(_) => None,
        }
    }
}

fn empty_object() -> Value {
    Value::Object(Map::new())
}

fn validate_versions(jsonrpc: &str, protocol_version: &str) -> Result<(), ProtocolError> {
    if jsonrpc != JSONRPC_VERSION {
        return Err(ProtocolError::InvalidJsonRpcVersion(Some(
            jsonrpc.to_owned(),
        )));
    }
    if protocol_version != PROTOCOL_VERSION {
        return Err(ProtocolError::InvalidProtocolVersion(Some(
            protocol_version.to_owned(),
        )));
    }
    Ok(())
}

fn validate_version_fields(map: &Map<String, Value>) -> Result<(), ProtocolError> {
    match map.get("jsonrpc") {
        Some(Value::String(v)) if v == JSONRPC_VERSION => {}
        Some(Value::String(v)) => {
            return Err(ProtocolError::InvalidJsonRpcVersion(Some(v.clone())));
        }
        Some(other) => {
            return Err(ProtocolError::InvalidJsonRpcVersion(Some(
                other.to_string(),
            )));
        }
        None => {
            return Err(ProtocolError::InvalidJsonRpcVersion(None));
        }
    }

    match map.get("protocol_version") {
        Some(Value::String(v)) if v == PROTOCOL_VERSION => {}
        Some(Value::String(v)) => {
            return Err(ProtocolError::InvalidProtocolVersion(Some(v.clone())));
        }
        Some(other) => {
            return Err(ProtocolError::InvalidProtocolVersion(Some(
                other.to_string(),
            )));
        }
        None => {
            return Err(ProtocolError::InvalidProtocolVersion(None));
        }
    }

    Ok(())
}
