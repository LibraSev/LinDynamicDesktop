use crate::config;
use anyhow::{Context, Result, bail};
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;
use std::fs::{self, File};
use std::io::{self, Read};
use std::path::{Component, Path, PathBuf};
use std::time::UNIX_EPOCH;
use zip::ZipArchive;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ThemeConfig {
    pub image_filename: String,
    #[serde(default)]
    pub image_credits: Option<String>,
    #[serde(default)]
    pub day_highlight: Option<i32>,
    #[serde(default)]
    pub night_highlight: Option<i32>,
    #[serde(default)]
    pub sunrise_image_list: Option<Vec<i32>>,
    pub day_image_list: Vec<i32>,
    #[serde(default)]
    pub sunset_image_list: Option<Vec<i32>>,
    pub night_image_list: Vec<i32>,
}

impl ThemeConfig {
    pub fn has_four_segments(&self) -> bool {
        self.sunrise_image_list
            .as_ref()
            .is_some_and(|v| !v.is_empty())
            && self
                .sunset_image_list
                .as_ref()
                .is_some_and(|v| !v.is_empty())
    }

    pub fn image_name_for_id(&self, id: i32) -> String {
        self.image_filename.replace('*', &id.to_string())
    }

    pub fn all_referenced_ids(&self) -> BTreeSet<i32> {
        let mut ids = BTreeSet::new();
        if let Some(list) = &self.sunrise_image_list {
            ids.extend(list.iter().copied());
        }
        ids.extend(self.day_image_list.iter().copied());
        if let Some(list) = &self.sunset_image_list {
            ids.extend(list.iter().copied());
        }
        ids.extend(self.night_image_list.iter().copied());
        if let Some(id) = self.day_highlight {
            ids.insert(id);
        }
        if let Some(id) = self.night_highlight {
            ids.insert(id);
        }
        ids
    }

    pub fn validate(&self) -> Result<()> {
        if !self.image_filename.contains('*') {
            bail!(
                "theme.json imageFilename '{}' must contain wildcard '*'",
                self.image_filename
            );
        }
        if self.day_image_list.is_empty() {
            bail!("theme.json dayImageList cannot be empty");
        }
        if self.night_image_list.is_empty() {
            bail!("theme.json nightImageList cannot be empty");
        }
        Ok(())
    }

    pub fn default_day_highlight(&self) -> i32 {
        self.day_highlight
            .unwrap_or_else(|| self.day_image_list[self.day_image_list.len() / 2])
    }

    pub fn default_night_highlight(&self) -> i32 {
        self.night_highlight
            .unwrap_or_else(|| self.night_image_list[self.night_image_list.len() / 2])
    }
}

#[derive(Debug, Clone)]
pub struct LoadedTheme {
    pub name: String,
    pub source_path: PathBuf,
    pub image_dir: PathBuf,
    pub config: ThemeConfig,
}

impl LoadedTheme {
    pub fn image_path(&self, id: i32) -> PathBuf {
        self.image_dir.join(self.config.image_name_for_id(id))
    }
}

pub fn load_theme(path: &Path) -> Result<LoadedTheme> {
    let cache_root = config::cache_dir()?;
    load_theme_with_cache(path, &cache_root)
}

pub fn load_theme_with_cache(path: &Path, cache_root: &Path) -> Result<LoadedTheme> {
    let abs_path = fs::canonicalize(path)
        .with_context(|| format!("theme path does not exist: {}", path.display()))?;

    let name = abs_path
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("theme")
        .to_string();

    if abs_path.is_dir() {
        return load_from_directory(&abs_path, name);
    }

    load_from_archive(&abs_path, name, cache_root)
}

fn load_from_directory(dir: &Path, name: String) -> Result<LoadedTheme> {
    let json_path = find_theme_json_in_dir(dir)
        .with_context(|| format!("theme.json not found in directory {}", dir.display()))?;
    let image_dir = json_path
        .parent()
        .map(Path::to_path_buf)
        .unwrap_or_else(|| dir.to_path_buf());
    let raw = fs::read_to_string(&json_path)
        .with_context(|| format!("failed to read {}", json_path.display()))?;
    let theme_cfg = parse_theme_json(&raw)?;
    verify_extracted_images(&image_dir, &theme_cfg)?;

    Ok(LoadedTheme {
        name,
        source_path: dir.to_path_buf(),
        image_dir,
        config: theme_cfg,
    })
}

fn find_theme_json_in_dir(dir: &Path) -> Option<PathBuf> {
    let direct = dir.join("theme.json");
    if direct.is_file() {
        return Some(direct);
    }
    let entries = fs::read_dir(dir).ok()?;
    for entry in entries.flatten() {
        let p = entry.path();
        if p.is_file()
            && p.file_name()
                .and_then(|n| n.to_str())
                .is_some_and(|n| n.eq_ignore_ascii_case("theme.json"))
        {
            return Some(p);
        }
    }
    None
}

fn load_from_archive(archive_path: &Path, name: String, cache_root: &Path) -> Result<LoadedTheme> {
    let meta = fs::metadata(archive_path)
        .with_context(|| format!("failed to stat {}", archive_path.display()))?;
    let mtime = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let fingerprint = format!("{}-{}-{:x}", sanitize_stem(&name), meta.len(), mtime);
    let target_dir = cache_root.join(&fingerprint);
    let marker = target_dir.join(".ddw_extracted_ok");

    if marker.is_file()
        && let Ok(loaded) = load_from_directory(&target_dir, name.clone())
    {
        return Ok(LoadedTheme {
            source_path: archive_path.to_path_buf(),
            ..loaded
        });
    }

    let file = File::open(archive_path)
        .with_context(|| format!("failed to open archive {}", archive_path.display()))?;
    let mut archive = ZipArchive::new(file)
        .with_context(|| format!("{} is not a valid .ddw/zip archive", archive_path.display()))?;

    let mut theme_json_entry: Option<(usize, PathBuf)> = None;
    for i in 0..archive.len() {
        let entry = archive.by_index(i)?;
        if entry.is_dir() {
            continue;
        }
        let rel = safe_zip_path(entry.name())?;
        if rel
            .file_name()
            .and_then(|n| n.to_str())
            .is_some_and(|n| n.eq_ignore_ascii_case("theme.json"))
        {
            theme_json_entry = Some((i, rel));
            break;
        }
    }

    let (json_idx, json_rel) = theme_json_entry
        .with_context(|| format!("theme.json not found inside {}", archive_path.display()))?;

    let theme_prefix = json_rel
        .parent()
        .map(Path::to_path_buf)
        .unwrap_or_default();

    let theme_cfg = {
        let mut entry = archive.by_index(json_idx)?;
        let mut raw = String::new();
        entry.read_to_string(&mut raw)?;
        parse_theme_json(&raw)?
    };

    if target_dir.exists() {
        let _ = fs::remove_dir_all(&target_dir);
    }
    fs::create_dir_all(&target_dir)
        .with_context(|| format!("failed to create cache dir {}", target_dir.display()))?;

    for i in 0..archive.len() {
        let mut entry = archive.by_index(i)?;
        if entry.is_dir() {
            continue;
        }
        let rel = safe_zip_path(entry.name())?;
        let stripped = if theme_prefix.as_os_str().is_empty() {
            rel
        } else if let Ok(s) = rel.strip_prefix(&theme_prefix) {
            s.to_path_buf()
        } else {
            continue;
        };

        if stripped.as_os_str().is_empty() {
            continue;
        }
        let out_path = target_dir.join(&stripped);
        if let Some(parent) = out_path.parent() {
            fs::create_dir_all(parent)?;
        }
        let mut out_file = File::create(&out_path)
            .with_context(|| format!("failed to extract {}", out_path.display()))?;
        io::copy(&mut entry, &mut out_file)?;
    }

    verify_extracted_images(&target_dir, &theme_cfg)?;
    fs::write(&marker, b"ok")?;

    Ok(LoadedTheme {
        name,
        source_path: archive_path.to_path_buf(),
        image_dir: target_dir,
        config: theme_cfg,
    })
}

fn parse_theme_json(raw: &str) -> Result<ThemeConfig> {
    let cleaned = raw.trim_start_matches('\u{feff}').trim();
    let cfg: ThemeConfig =
        serde_json::from_str(cleaned).context("failed to parse theme.json")?;
    cfg.validate()?;
    Ok(cfg)
}

fn verify_extracted_images(image_dir: &Path, cfg: &ThemeConfig) -> Result<()> {
    for id in cfg.all_referenced_ids() {
        let filename = cfg.image_name_for_id(id);
        let path = image_dir.join(&filename);
        if !path.is_file() {
            bail!(
                "theme references image '{}' (id={}) which was not found in {}",
                filename,
                id,
                image_dir.display()
            );
        }
    }
    Ok(())
}

fn safe_zip_path(name: &str) -> Result<PathBuf> {
    let normalized = name.replace('\\', "/");
    let path = Path::new(&normalized);
    let mut clean = PathBuf::new();
    for comp in path.components() {
        match comp {
            Component::Normal(c) => clean.push(c),
            Component::CurDir => {}
            Component::ParentDir | Component::RootDir | Component::Prefix(_) => {
                bail!("unsafe path '{}' in archive", name);
            }
        }
    }
    Ok(clean)
}

fn sanitize_stem(stem: &str) -> String {
    stem.chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '-' || c == '_' {
                c
            } else {
                '_'
            }
        })
        .collect()
}

pub fn clear_cache() -> Result<u64> {
    let dir = config::cache_dir()?;
    if !dir.exists() {
        return Ok(0);
    }
    let mut removed = 0u64;
    for entry in fs::read_dir(&dir)? {
        let entry = entry?;
        let path = entry.path();
        if path.is_dir() {
            fs::remove_dir_all(&path)?;
            removed += 1;
        } else {
            fs::remove_file(&path)?;
            removed += 1;
        }
    }
    Ok(removed)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use zip::write::SimpleFileOptions;

    #[test]
    fn extract_valid_ddw_with_bom_and_crlf() {
        let base = std::env::temp_dir().join(format!("ddw-theme-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        fs::create_dir_all(&base).unwrap();
        let ddw_path = base.join("Sample.ddw");
        let cache_dir = base.join("cache");

        {
            let f = File::create(&ddw_path).unwrap();
            let mut z = zip::ZipWriter::new(f);
            let opts = SimpleFileOptions::default();
            z.start_file("theme.json", opts).unwrap();
            z.write_all(
                "\u{feff}{\r\n  \"imageFilename\": \"Sample_*.jpg\",\r\n  \"sunriseImageList\": [1],\r\n  \"dayImageList\": [2],\r\n  \"sunsetImageList\": [3],\r\n  \"nightImageList\": [4]\r\n}\r\n"
                    .as_bytes(),
            )
            .unwrap();
            for i in 1..=4 {
                z.start_file(format!("Sample_{i}.jpg"), opts).unwrap();
                z.write_all(b"fakejpg").unwrap();
            }
            z.finish().unwrap();
        }

        let theme = load_theme_with_cache(&ddw_path, &cache_dir).unwrap();
        assert_eq!(theme.name, "Sample");
        assert!(theme.config.has_four_segments());
        assert!(theme.image_path(2).is_file());

        // Second load should reuse cache
        let theme2 = load_theme_with_cache(&ddw_path, &cache_dir).unwrap();
        assert_eq!(theme.image_dir, theme2.image_dir);

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn reject_zip_path_traversal() {
        assert!(safe_zip_path("../evil.jpg").is_err());
        assert!(safe_zip_path("/etc/passwd").is_err());
        assert_eq!(
            safe_zip_path("nested/Mojave_1.jpg").unwrap(),
            PathBuf::from("nested/Mojave_1.jpg")
        );
    }
}
