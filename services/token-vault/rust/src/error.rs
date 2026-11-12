use thiserror::Error;

/// Every failure the vault can report. Messages never contain card data.
#[derive(Debug, Error)]
pub enum VaultError {
    #[error("invalid card number")]
    InvalidCard,
    #[error("invalid request: {0}")]
    InvalidRequest(String),
    #[error("token not found")]
    NotFound,
    #[error("caller {0} is not allowed to {1}")]
    Forbidden(String, &'static str),
    #[error("destination not allowed: {0}")]
    DestinationNotAllowed(String),
    #[error("crypto failure: {0}")]
    Crypto(String),
    #[error("storage failure: {0}")]
    Storage(String),
    #[error("forward failed: {0}")]
    Forward(String),
}

impl From<VaultError> for tonic::Status {
    fn from(e: VaultError) -> Self {
        use tonic::Code;
        let code = match &e {
            VaultError::InvalidCard | VaultError::InvalidRequest(_) => Code::InvalidArgument,
            VaultError::NotFound => Code::NotFound,
            VaultError::Forbidden(..) | VaultError::DestinationNotAllowed(_) => {
                Code::PermissionDenied
            }
            VaultError::Forward(_) => Code::Unavailable,
            VaultError::Crypto(_) | VaultError::Storage(_) => Code::Internal,
        };
        tonic::Status::new(code, e.to_string())
    }
}
