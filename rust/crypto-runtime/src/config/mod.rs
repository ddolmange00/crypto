//! Runtime-owned configuration (ARCHITECTURE: the config loader is the runtime's): the ablation
//! arm registry ([`ablation`], PLAN I30 C70-10) and its real-window acceptance check ([`check`],
//! `crypto-runtime ablation check`).
pub mod ablation;
pub mod check;
