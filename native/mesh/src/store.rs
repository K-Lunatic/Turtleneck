//! Private on-disk state and the device secret store.
use anyhow::{bail, Context, Result};
use serde::{de::DeserializeOwned, Serialize};
use std::fs;
use std::path::{Path, PathBuf};

/// Mesh state lives beside the rest of Turtleneck's data, never in the bundle.
pub fn mesh_dir() -> PathBuf {
    if let Some(dir) = std::env::var_os("TURTLENECK_MESH_DIR") {
        return PathBuf::from(dir);
    }
    let home = std::env::var_os("HOME").or_else(|| std::env::var_os("USERPROFILE")).unwrap_or_default();
    PathBuf::from(home).join(".university-agent").join("mesh")
}

pub fn private_dir(path: &Path) -> Result<()> {
    match fs::symlink_metadata(path) {
        Ok(meta) if meta.file_type().is_symlink() || !meta.is_dir() => {
            bail!("not a private directory: {}", path.display())
        }
        Ok(_) => {}
        Err(_) => fs::create_dir_all(path)?,
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(path, fs::Permissions::from_mode(0o700))?;
    }
    Ok(())
}

/// Atomic 0600 write: temp file in the same directory, then rename.
pub fn write_private(path: &Path, data: &[u8]) -> Result<()> {
    use std::io::Write;
    let dir = path.parent().context("path has no parent")?;
    private_dir(dir)?;
    if fs::symlink_metadata(path).map(|m| m.file_type().is_symlink()).unwrap_or(false) {
        bail!("refusing to write through a symlink: {}", path.display());
    }
    let tmp = dir.join(format!(".{}.tmp", path.file_name().unwrap().to_string_lossy()));
    let mut options = fs::OpenOptions::new();
    options.write(true).create(true).truncate(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    let mut file = options.open(&tmp)?;
    file.write_all(data)?;
    file.sync_all()?;
    fs::rename(&tmp, path)?;
    Ok(())
}

pub fn write_json<T: Serialize>(path: &Path, value: &T) -> Result<()> {
    write_private(path, &serde_json::to_vec_pretty(value)?)
}

pub fn read_json<T: DeserializeOwned>(path: &Path) -> Result<T> {
    let meta = fs::symlink_metadata(path).with_context(|| format!("missing {}", path.display()))?;
    if meta.file_type().is_symlink() {
        bail!("refusing to read through a symlink: {}", path.display());
    }
    Ok(serde_json::from_slice(&fs::read(path)?)?)
}

pub fn read_json_or<T: DeserializeOwned + Default>(path: &Path) -> Result<T> {
    if path.exists() { read_json(path) } else { Ok(T::default()) }
}

const SERVICE: &str = "university-agent/mesh-device";

/// The device private key (PKCS#8) lives only in the OS secret store.
pub fn load_device_key(dir: &Path) -> Result<Option<Vec<u8>>> {
    if let Some(path) = test_keystore(dir) {
        return Ok(fs::read(path).ok());
    }
    platform::load(SERVICE, &account(dir))
}

pub fn save_device_key(dir: &Path, pkcs8: &[u8]) -> Result<()> {
    if let Some(path) = test_keystore(dir) {
        return write_private(&path, pkcs8);
    }
    platform::save(SERVICE, &account(dir), pkcs8)
}

pub fn delete_device_key(dir: &Path) -> Result<()> {
    if let Some(path) = test_keystore(dir) {
        let _ = fs::remove_file(path);
        return Ok(());
    }
    platform::delete(SERVICE, &account(dir))
}

/// One Keychain item per mesh directory, so test and real installs never share a key.
fn account(dir: &Path) -> String {
    dir.to_string_lossy().into_owned()
}

/// Tests only: a plain 0600 file instead of the OS store. Never set in a real install.
fn test_keystore(dir: &Path) -> Option<PathBuf> {
    (std::env::var("TURTLENECK_MESH_INSECURE_TEST_KEYSTORE").as_deref() == Ok("1"))
        .then(|| dir.join("INSECURE-test-device-key"))
}

#[cfg(target_os = "macos")]
mod platform {
    use anyhow::{Context, Result};
    use security_framework::passwords::{delete_generic_password, get_generic_password, set_generic_password};

    // errSecItemNotFound
    const NOT_FOUND: i32 = -25300;

    pub fn load(service: &str, account: &str) -> Result<Option<Vec<u8>>> {
        match get_generic_password(service, account) {
            Ok(data) => Ok(Some(data)),
            Err(error) if error.code() == NOT_FOUND => Ok(None),
            Err(error) => Err(error).context("Keychain is unavailable (locked or access denied)"),
        }
    }

    // shortcut: default Keychain accessibility, not ThisDeviceOnly; switch to the data-protection keychain when the binary is signed.
    pub fn save(service: &str, account: &str, secret: &[u8]) -> Result<()> {
        set_generic_password(service, account, secret).context("could not save the device key to Keychain")
    }

    pub fn delete(service: &str, account: &str) -> Result<()> {
        match delete_generic_password(service, account) {
            Err(error) if error.code() != NOT_FOUND => Err(error).context("could not delete the device key"),
            _ => Ok(()),
        }
    }
}

#[cfg(not(target_os = "macos"))]
mod platform {
    use anyhow::{bail, Result};
    // shortcut: Windows DPAPI is not wired yet; Mesh reports itself unavailable there until it is.
    pub fn load(_: &str, _: &str) -> Result<Option<Vec<u8>>> {
        bail!("mesh secret store is only implemented on macOS")
    }
    pub fn save(_: &str, _: &str, _: &[u8]) -> Result<()> {
        bail!("mesh secret store is only implemented on macOS")
    }
    pub fn delete(_: &str, _: &str) -> Result<()> {
        Ok(())
    }
}
