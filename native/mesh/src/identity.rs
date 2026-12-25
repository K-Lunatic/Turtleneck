//! Device identity: one Ed25519 key signs mesh messages and backs the TLS certificates.
use crate::store;
use anyhow::{bail, Context, Result};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD as B64, Engine};
use rcgen::{
    BasicConstraints, CertificateParams, DnType, ExtendedKeyUsagePurpose, IsCa, Issuer, KeyPair,
    KeyUsagePurpose, PKCS_ED25519,
};
use ring::signature::{Ed25519KeyPair, KeyPair as _, UnparsedPublicKey, ED25519};
use serde::{Deserialize, Serialize};
use std::path::Path;

pub const TLS_NAME: &str = "turtleneck-mesh.local";

/// Public half of a device, safe to put in invites and on disk.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PeerCard {
    pub peer_id: String,
    pub public_key: String,
    pub ca_der: String,
    pub leaf_der: String,
    pub alias: String,
}

pub struct Identity {
    pub card: PeerCard,
    key: Ed25519KeyPair,
    pkcs8: Vec<u8>,
}

pub fn peer_id(public_key: &[u8]) -> String {
    hex::encode(&ring::digest::digest(&ring::digest::SHA256, public_key).as_ref()[..16])
}

impl Identity {
    /// Load the identity, creating it on first use. The private key never touches a file.
    pub fn load_or_create(dir: &Path, alias: &str) -> Result<Identity> {
        store::private_dir(dir)?;
        let card_path = dir.join("identity.json");
        let pkcs8 = store::load_device_key(dir)?;
        match (pkcs8, card_path.exists()) {
            (Some(pkcs8), true) => {
                let card: PeerCard = store::read_json(&card_path)?;
                let key = Ed25519KeyPair::from_pkcs8(&pkcs8).map_err(|_| anyhow::anyhow!("device key is corrupt"))?;
                if B64.encode(key.public_key().as_ref()) != card.public_key {
                    bail!("device key does not match identity.json");
                }
                Ok(Identity { card, key, pkcs8 })
            }
            (None, true) => bail!("identity.json exists but the device key is missing from the secret store; run `rotate-key` to start over"),
            _ => {
                let identity = Self::generate(alias)?;
                store::save_device_key(dir, &identity.pkcs8)?;
                store::write_json(&card_path, &identity.card)?;
                Ok(identity)
            }
        }
    }

    pub fn load(dir: &Path) -> Result<Identity> {
        if !dir.join("identity.json").exists() {
            bail!("no mesh identity yet; run `identity` first");
        }
        Self::load_or_create(dir, "")
    }

    fn generate(alias: &str) -> Result<Identity> {
        let device = KeyPair::generate_for(&PKCS_ED25519)?;
        let pkcs8 = device.serialize_der();
        let key = Ed25519KeyPair::from_pkcs8(&pkcs8).map_err(|_| anyhow::anyhow!("generated key rejected"))?;
        let id = peer_id(key.public_key().as_ref());

        let mut ca = CertificateParams::new(Vec::<String>::new())?;
        ca.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
        ca.key_usages = vec![KeyUsagePurpose::KeyCertSign, KeyUsagePurpose::DigitalSignature];
        ca.distinguished_name.push(DnType::CommonName, format!("turtleneck-mesh ca {id}"));
        let ca_cert = ca.self_signed(&device)?;

        let mut leaf = CertificateParams::new(vec![TLS_NAME.to_string()])?;
        leaf.distinguished_name.push(DnType::CommonName, format!("turtleneck-mesh {id}"));
        leaf.key_usages = vec![KeyUsagePurpose::DigitalSignature];
        leaf.extended_key_usages = vec![ExtendedKeyUsagePurpose::ServerAuth, ExtendedKeyUsagePurpose::ClientAuth];
        let issuer = Issuer::new(ca, KeyPair::try_from(pkcs8.as_slice())?);
        let leaf_cert = leaf.signed_by(&device, &issuer)?;

        let card = PeerCard {
            peer_id: id,
            public_key: B64.encode(key.public_key().as_ref()),
            ca_der: B64.encode(ca_cert.der()),
            leaf_der: B64.encode(leaf_cert.der()),
            alias: alias.to_string(),
        };
        Ok(Identity { card, key, pkcs8 })
    }

    pub fn sign(&self, message: &[u8]) -> String {
        B64.encode(self.key.sign(message).as_ref())
    }

    pub fn tls_key(&self) -> rustls::pki_types::PrivateKeyDer<'static> {
        rustls::pki_types::PrivatePkcs8KeyDer::from(self.pkcs8.clone()).into()
    }
}

pub fn verify(public_key_b64: &str, message: &[u8], signature_b64: &str) -> Result<()> {
    let key = B64.decode(public_key_b64).context("bad public key")?;
    let sig = B64.decode(signature_b64).context("bad signature encoding")?;
    UnparsedPublicKey::new(&ED25519, key)
        .verify(message, &sig)
        .map_err(|_| anyhow::anyhow!("bad signature"))
}

/// A card is only trusted if its id is derived from its own key.
pub fn check_card(card: &PeerCard) -> Result<()> {
    let key = B64.decode(&card.public_key).context("bad public key")?;
    if key.len() != 32 || peer_id(&key) != card.peer_id {
        bail!("peer id does not match its public key");
    }
    Ok(())
}

pub fn der(b64: &str) -> Result<Vec<u8>> {
    Ok(B64.decode(b64)?)
}
