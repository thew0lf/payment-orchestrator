//! Payment Orchestrator token vault.
//!
//! The only service in the platform allowed to hold a card number. It runs in the segmented PCI
//! zone, speaks gRPC over mTLS, and prefers `Forward` (card inserted into an outbound processor
//! request inside the zone) over `Detokenize`. See PP-01 Section 10 and PP-05.

pub mod audit;
pub mod bins;
pub mod config;
pub mod crypto;
pub mod error;
pub mod forward;
pub mod kms;
pub mod pg;
pub mod rewrap;
pub mod service;
pub mod store;

/// Generated contract code.
#[allow(clippy::all, missing_docs)]
pub mod pb {
    pub mod payorch {
        pub mod common {
            pub mod v1 {
                tonic::include_proto!("payorch.common.v1");
            }
        }
        pub mod vault {
            pub mod v1 {
                tonic::include_proto!("payorch.vault.v1");
            }
        }
    }
    pub use payorch::common::v1 as common;
    pub use payorch::vault::v1 as vault;
}
