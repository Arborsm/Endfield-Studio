//! Fast pure-Rust DDS decoder for EFF viewer textures.
//!
//! Handles vertically flipped Format-3 DDS textures (`EFF_Blender` exports DDS
//! with Unity bottom-up row order), BC1..BC7 + uncompressed DXGI formats via
//! `image_dds`, mipmap selection when `max_size > 0` to skip full 8K decodes
//! when mips exist, and atomic PNG cache writes.

use std::collections::hash_map::DefaultHasher;
use std::fs::{self, File};
use std::hash::{Hash, Hasher};
use std::io::{BufReader, BufWriter, Write};
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

use image::codecs::png::{CompressionType, FilterType as PngFilterType, PngEncoder};
use image::imageops::{flip_vertical_in_place, resize, FilterType};
use image::{ExtendedColorType, ImageEncoder};
use serde::Serialize;

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DecodedTexInfo {
    pub relative_path: String,
    pub width: u32,
    pub height: u32,
    pub cached: bool,
}

fn cache_key(src: &Path, size: u64, mtime_secs: u64, max_size: u32, flip_y: bool) -> String {
    let mut h = DefaultHasher::new();
    src.to_string_lossy().hash(&mut h);
    size.hash(&mut h);
    mtime_secs.hash(&mut h);
    max_size.hash(&mut h);
    flip_y.hash(&mut h);
    "v2".hash(&mut h);
    let hi = h.finish();
    // Second pass with reversed salt to get 20+ hex chars and low collision rate.
    let mut h2 = DefaultHasher::new();
    hi.hash(&mut h2);
    src.file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .hash(&mut h2);
    format!("rs_{hi:016x}{:04x}", h2.finish() & 0xffff)
}

fn pick_mipmap_for_max_size(dds: &ddsfile::Dds, max_size: u32) -> (u32, bool) {
    if max_size == 0 {
        return (0, false);
    }
    let w0 = dds.get_width();
    let h0 = dds.get_height();
    let mip_count = dds.get_num_mipmap_levels().max(1);
    if w0.max(h0) <= max_size {
        return (0, false);
    }
    // Walk mip chain while resolution still >= max_size so we get crisp quality without 8K decode cost.
    let mut chosen = 0u32;
    for mip in 1..mip_count {
        let mw = (w0 >> mip).max(1);
        let mh = (h0 >> mip).max(1);
        if mw.max(mh) >= max_size {
            chosen = mip;
        } else {
            break;
        }
    }
    let cw = (w0 >> chosen).max(1);
    let ch = (h0 >> chosen).max(1);
    (chosen, cw.max(ch) > max_size)
}

pub fn decode_dds_to_cache_sync(
    package_dir: &Path,
    dds_rel: &str,
    cache_dir: &Path,
    max_size: u32,
    flip_y: bool,
) -> Result<DecodedTexInfo, String> {
    let pkg_canon =
        fs::canonicalize(package_dir).map_err(|e| format!("invalid package dir: {e}"))?;
    let joined = pkg_canon.join(dds_rel);
    let src = fs::canonicalize(&joined).map_err(|e| format!("dds not found ({dds_rel}): {e}"))?;
    if !src.starts_with(&pkg_canon) || !src.is_file() {
        return Err(format!("dds path escapes package: {dds_rel}"));
    }

    let meta = fs::metadata(&src).map_err(|e| format!("stat failed: {e}"))?;
    let mtime = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_secs())
        .unwrap_or(0);

    let key = cache_key(&src, meta.len(), mtime, max_size, flip_y);
    let filename = format!("{key}.png");
    fs::create_dir_all(cache_dir).map_err(|e| format!("mkdir cache failed: {e}"))?;
    let out_path = cache_dir.join(&filename);
    if out_path.is_file() {
        if let Ok(dim) = image::image_dimensions(&out_path) {
            return Ok(DecodedTexInfo {
                relative_path: filename,
                width: dim.0,
                height: dim.1,
                cached: true,
            });
        }
    }

    let file = File::open(&src).map_err(|e| format!("open dds failed: {e}"))?;
    let mut reader = BufReader::new(file);
    let dds = ddsfile::Dds::read(&mut reader).map_err(|e| format!("parse dds failed: {e}"))?;

    let (mip, needs_resize) = pick_mipmap_for_max_size(&dds, max_size);
    let mut img =
        image_dds::image_from_dds(&dds, mip).map_err(|e| format!("decode dds failed: {e}"))?;

    if needs_resize && max_size > 0 && img.width().max(img.height()) > max_size {
        let scale = max_size as f64 / img.width().max(img.height()) as f64;
        let nw = ((img.width() as f64 * scale).round() as u32).max(1);
        let nh = ((img.height() as f64 * scale).round() as u32).max(1);
        img = resize(&img, nw, nh, FilterType::Triangle);
    }

    if flip_y {
        flip_vertical_in_place(&mut img);
    }

    let (width, height) = (img.width(), img.height());
    let tmp_path: PathBuf = cache_dir.join(format!("{key}.{}.tmp.png", std::process::id()));
    write_fast_png(&tmp_path, img.as_raw(), width, height)?;
    if let Err(err) = fs::rename(&tmp_path, &out_path) {
        if !out_path.is_file() {
            let _ = fs::remove_file(&tmp_path);
            return Err(format!("rename png failed: {err}"));
        }
        let _ = fs::remove_file(&tmp_path);
    }

    Ok(DecodedTexInfo {
        relative_path: filename,
        width,
        height,
        cached: false,
    })
}

fn write_fast_png(path: &Path, rgba: &[u8], width: u32, height: u32) -> Result<(), String> {
    let file = File::create(path).map_err(|e| format!("write png failed: {e}"))?;
    let mut writer = BufWriter::new(file);
    let encoder =
        PngEncoder::new_with_quality(&mut writer, CompressionType::Fast, PngFilterType::NoFilter);
    if let Err(e) = encoder.write_image(rgba, width, height, ExtendedColorType::Rgba8) {
        drop(writer);
        let _ = fs::remove_file(path);
        return Err(format!("write png failed: {e}"));
    }
    if let Err(e) = writer.flush() {
        drop(writer);
        let _ = fs::remove_file(path);
        return Err(format!("flush png failed: {e}"));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::SystemTime;

    #[test]
    fn write_fast_png_roundtrips_exact_rgba_pixels() {
        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let path = std::env::temp_dir().join(format!(
            "studio_dds_fast_png_{}_{nonce}.png",
            std::process::id()
        ));
        let (w, h) = (16u32, 8u32);
        let mut rgba = Vec::with_capacity((w * h * 4) as usize);
        for y in 0..h {
            for x in 0..w {
                rgba.extend_from_slice(&[
                    (x * 16) as u8,
                    (y * 32) as u8,
                    ((x + y) * 10) as u8,
                    if (x + y) % 2 == 0 { 255 } else { 128 },
                ]);
            }
        }

        write_fast_png(&path, &rgba, w, h).expect("write fast png");
        let decoded = image::open(&path).expect("decode written png").into_rgba8();
        assert_eq!(decoded.dimensions(), (w, h));
        assert_eq!(decoded.as_raw(), &rgba);

        let _ = fs::remove_file(&path);
    }
}
