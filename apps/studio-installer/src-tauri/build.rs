use std::fs;
use std::fs::File;
use std::io::{self, Read, Seek, Write};
use std::path::{Path, PathBuf};
use zip::write::SimpleFileOptions;
use zip::{CompressionMethod, ZipWriter};

// 载荷打包：把 src-tauri/payload/ 打成
// $OUT_DIR/embedded_payload.zip，并置 EMBEDDED_PAYLOAD_AVAILABLE=1。
// 注意：payload/ 不存在（或为空）时生成空 zip 且 available=0，安装器会走
// 外部载荷候选与（仅 debug）占位分支——构建流水线必须先把 payload/ 铺好。

fn main() {
    emit_studio_app_version();

    if let Err(err) = build_embedded_payload() {
        panic!("failed to build embedded payload: {err}");
    }

    tauri_build::build()
}

fn emit_studio_app_version() {
    let manifest_dir =
        PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").expect("CARGO_MANIFEST_DIR must be set"));
    let version_py = manifest_dir
        .join("..")
        .join("..")
        .join("..")
        .join("studio")
        .join("version.py");
    println!("cargo:rerun-if-changed={}", version_py.display());

    let parsed = fs::read_to_string(&version_py)
        .ok()
        .and_then(|content| parse_python_app_version(&content));
    let version = parsed.unwrap_or_else(|| env!("CARGO_PKG_VERSION").to_string());
    println!("cargo:rustc-env=STUDIO_APP_VERSION={version}");
}

fn parse_python_app_version(content: &str) -> Option<String> {
    for line in content.lines() {
        let trimmed = line.trim();
        let Some(rest) = trimmed.strip_prefix("APP_VERSION") else {
            continue;
        };
        let rest = rest.trim_start().strip_prefix('=')?.trim();
        let quote = rest.chars().next()?;
        if quote != '\'' && quote != '"' {
            continue;
        }
        let inner = rest.get(1..)?.split(quote).next()?.trim();
        if !inner.is_empty() {
            return Some(inner.to_string());
        }
    }
    None
}

fn build_embedded_payload() -> Result<(), Box<dyn std::error::Error>> {
    let manifest_dir = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR")?);
    let payload_dir = manifest_dir.join("payload");
    let out_dir = PathBuf::from(std::env::var("OUT_DIR")?);
    let out_zip = out_dir.join("embedded_payload.zip");

    println!("cargo:rerun-if-changed={}", payload_dir.display());

    let mut file_count = 0usize;
    if payload_dir.exists() && payload_dir.is_dir() {
        file_count = create_payload_zip(&payload_dir, &out_zip)?;
        emit_rerun_for_files(&payload_dir)?;
    } else {
        create_empty_zip(&out_zip)?;
    }

    let available = if file_count > 0 { "1" } else { "0" };
    println!("cargo:rustc-env=EMBEDDED_PAYLOAD_AVAILABLE={available}");
    println!("cargo:warning=embedded payload files: {file_count}");

    Ok(())
}

fn emit_rerun_for_files(dir: &Path) -> io::Result<()> {
    for entry in fs::read_dir(dir)? {
        let entry = entry?;
        let path = entry.path();
        println!("cargo:rerun-if-changed={}", path.display());
        if path.is_dir() {
            emit_rerun_for_files(&path)?;
        }
    }
    Ok(())
}

fn create_empty_zip(out_zip: &Path) -> zip::result::ZipResult<()> {
    let file = File::create(out_zip)?;
    let zip = ZipWriter::new(file);
    zip.finish()?;
    Ok(())
}

fn create_payload_zip(payload_dir: &Path, out_zip: &Path) -> zip::result::ZipResult<usize> {
    let file = File::create(out_zip)?;
    let mut zip = ZipWriter::new(file);
    let options = SimpleFileOptions::default().compression_method(CompressionMethod::Deflated);

    let mut file_count = 0usize;
    add_dir_to_zip(&mut zip, payload_dir, payload_dir, options, &mut file_count)?;

    zip.finish()?;
    Ok(file_count)
}

fn add_dir_to_zip<W: Write + Seek>(
    zip: &mut ZipWriter<W>,
    root: &Path,
    current: &Path,
    options: SimpleFileOptions,
    file_count: &mut usize,
) -> zip::result::ZipResult<()> {
    let mut entries = fs::read_dir(current)?
        .collect::<Result<Vec<_>, _>>()
        .map_err(zip::result::ZipError::Io)?;
    entries.sort_by_key(|entry| entry.file_name());

    for entry in entries {
        let path = entry.path();
        let rel = path
            .strip_prefix(root)
            .map_err(|_| zip::result::ZipError::FileNotFound)?;
        let rel_name = rel.to_string_lossy().replace('\\', "/");

        if path.is_dir() {
            zip.add_directory(format!("{rel_name}/"), options)?;
            add_dir_to_zip(zip, root, &path, options, file_count)?;
            continue;
        }

        zip.start_file(rel_name, options)?;
        let mut src = File::open(&path)?;
        let mut buf = Vec::new();
        src.read_to_end(&mut buf)?;
        zip.write_all(&buf)?;
        *file_count += 1;
    }

    Ok(())
}
