use crate::config;
use anyhow::{Context, Result, bail};
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;
use std::fs::{self, File};
use std::io::{self, Read, Seek, Write};
use std::path::{Component, Path, PathBuf};
use std::time::UNIX_EPOCH;
use zip::ZipArchive;

/// 元数据文件上限。真实的 theme.json 通常只有几 KB，超过这个量级一定是拿错了文件。
const MAX_METADATA_BYTES: u64 = 256 * 1024;
/// 解压总字节数上限，可用环境变量 `DDW_MAX_EXTRACT_BYTES` 覆盖。
const DEFAULT_MAX_EXTRACT_BYTES: u64 = 3 * 1024 * 1024 * 1024;
const MARKER_FILE: &str = ".ddw_extracted_ok";
/// 记录"本次解压选中的元数据文件相对路径"，保证缓存命中和首次解压走同一条确定性路径。
const METADATA_SIDECAR: &str = ".ddw_metadata";

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ThemeConfig {
    pub image_filename: String,
    #[serde(default)]
    pub image_credits: Option<String>,
    /// WinDynamicDesktop 的部分主题会带 displayName，用于界面展示；缺失时回落到主题名。
    #[serde(default)]
    pub display_name: Option<String>,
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
        // imageFilename 会与 image_dir 拼接后读取，必须禁止绝对路径与上跳，
        // 否则一个恶意主题包可以读取系统任意文件。
        let candidate = Path::new(&self.image_filename);
        if candidate.is_absolute() {
            bail!(
                "theme.json imageFilename '{}' must be a relative path",
                self.image_filename
            );
        }
        if candidate
            .components()
            .any(|c| matches!(c, Component::ParentDir))
        {
            bail!(
                "theme.json imageFilename '{}' must not contain '..'",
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

    /// 界面展示名：优先 displayName，其次由调用方回落到主题文件名。
    pub fn display_label(&self, fallback: &str) -> String {
        self.display_name
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .unwrap_or(fallback)
            .to_string()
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

    pub fn display_label(&self) -> String {
        self.config.display_label(&self.name)
    }
}

/// 选中的元数据文件及其解析结果。
struct PickedMetadata {
    /// 相对于主题根（归档根 / 目录根）的路径。
    rel: PathBuf,
    config: ThemeConfig,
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
    let picked = find_theme_metadata_in_dir(dir, &name)?;
    let image_dir = resolve_theme_root(dir, &picked.rel);
    verify_extracted_images(&image_dir, &picked.config)?;

    Ok(LoadedTheme {
        name,
        source_path: dir.to_path_buf(),
        image_dir,
        config: picked.config,
    })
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
    let marker = target_dir.join(MARKER_FILE);
    let sidecar = target_dir.join(METADATA_SIDECAR);

    if marker.is_file() {
        // 正常路径：按 sidecar 精确定位上次选中的元数据文件。
        if let Some(loaded) = load_cached_with_sidecar(&sidecar, &name, archive_path) {
            return Ok(loaded);
        }
        // 兼容旧版缓存（没有 sidecar）：整个目录里唯一可解析的 json 也能命中，
        // 否则视为缓存不可信，走下面的重新解压。
        if let Ok(loaded) = load_from_directory(&target_dir, name.clone()) {
            return Ok(LoadedTheme {
                source_path: archive_path.to_path_buf(),
                ..loaded
            });
        }
    }

    let file = File::open(archive_path)
        .with_context(|| format!("failed to open archive {}", archive_path.display()))?;
    let mut archive = ZipArchive::new(file)
        .with_context(|| format!("{} is not a valid .ddw/zip archive", archive_path.display()))?;

    let picked = find_theme_metadata_in_zip(&mut archive, &name)?;
    let theme_root = theme_root_rel(&picked.rel);

    if target_dir.exists() {
        let _ = fs::remove_dir_all(&target_dir);
    }
    fs::create_dir_all(&target_dir)
        .with_context(|| format!("failed to create cache dir {}", target_dir.display()))?;

    extract_archive(&mut archive, &target_dir, max_extract_bytes())?;

    let image_dir = target_dir.join(&theme_root);
    if let Err(e) = verify_extracted_images(&image_dir, &picked.config) {
        let _ = fs::remove_dir_all(&target_dir);
        return Err(e);
    }

    // sidecar 只记录可 UTF-8 表示的相对路径；否则下次靠目录搜索命中。
    if let Some(rel_str) = picked.rel.to_str() {
        fs::write(&sidecar, format!("{rel_str}\n"))
            .with_context(|| format!("failed to write metadata sidecar {}", sidecar.display()))?;
    }
    {
        let mut f = File::create(&marker)
            .with_context(|| format!("failed to write cache marker {}", marker.display()))?;
        f.write_all(b"ok")?;
        f.sync_all()?;
    }

    Ok(LoadedTheme {
        name,
        source_path: archive_path.to_path_buf(),
        image_dir,
        config: picked.config,
    })
}

fn load_cached_with_sidecar(
    sidecar: &Path,
    name: &str,
    archive_path: &Path,
) -> Option<LoadedTheme> {
    let raw = fs::read_to_string(sidecar).ok()?;
    let rel = PathBuf::from(raw.trim());
    if rel.as_os_str().is_empty() || !is_safe_rel(&rel) {
        return None;
    }
    let json_path = sidecar.parent()?.join(&rel);
    if !json_path.is_file() {
        return None;
    }
    let loaded = load_from_exact_json(&json_path, name, archive_path).ok()?;
    Some(loaded)
}

fn load_from_exact_json(json_path: &Path, name: &str, source: &Path) -> Result<LoadedTheme> {
    let raw = fs::read_to_string(json_path)
        .with_context(|| format!("failed to read {}", json_path.display()))?;
    let config = parse_theme_json(&raw)
        .with_context(|| format!("failed to parse {}", json_path.display()))?;
    let image_dir = json_path
        .parent()
        .map(Path::to_path_buf)
        .unwrap_or_else(|| PathBuf::from("."));
    verify_extracted_images(&image_dir, &config)?;

    Ok(LoadedTheme {
        name: name.to_string(),
        source_path: source.to_path_buf(),
        image_dir,
        config,
    })
}

fn resolve_theme_root(base: &Path, metadata_rel: &Path) -> PathBuf {
    let parent = theme_root_rel(metadata_rel);
    if parent.as_os_str().is_empty() {
        base.to_path_buf()
    } else {
        base.join(parent)
    }
}

fn theme_root_rel(metadata_rel: &Path) -> PathBuf {
    metadata_rel
        .parent()
        .map(Path::to_path_buf)
        .unwrap_or_default()
}

// ---------------------------------------------------------------------------
// 元数据发现与裁决
// ---------------------------------------------------------------------------

fn find_theme_metadata_in_dir(dir: &Path, hint: &str) -> Result<PickedMetadata> {
    if !dir.is_dir() {
        bail!("theme directory does not exist: {}", dir.display());
    }

    let candidates = collect_dir_candidates(dir)?;
    if !candidates.is_empty() {
        return pick_from_candidates(&candidates, hint);
    }

    // 单层包裹：用户把 .ddw 解压进一个外层文件夹，元数据在唯一的子目录里。
    let mut subdirs: Vec<PathBuf> = Vec::new();
    for entry in
        fs::read_dir(dir).with_context(|| format!("failed to read dir {}", dir.display()))?
    {
        let entry = entry?;
        let path = entry.path();
        if !path.is_dir() {
            continue;
        }
        let is_hidden = entry
            .file_name()
            .to_str()
            .is_some_and(|n| n.starts_with('.'));
        if is_hidden {
            continue;
        }
        subdirs.push(path);
    }

    if subdirs.len() == 1
        && let Some(sub) = subdirs.first()
    {
        let mut sub_candidates = collect_dir_candidates(sub)?;
        if !sub_candidates.is_empty() {
            let prefix = sub.file_name().map(PathBuf::from).unwrap_or_default();
            for candidate in &mut sub_candidates {
                candidate.0 = prefix.join(&candidate.0);
            }
            return pick_from_candidates(&sub_candidates, hint);
        }
    }

    bail!(
        "no theme metadata (*.json) found in {} — expected theme.json or a single theme descriptor JSON",
        dir.display()
    )
}

/// 只收集目录**第一层**的 *.json，返回 (文件名, 原始内容)。
fn collect_dir_candidates(dir: &Path) -> Result<Vec<(PathBuf, String)>> {
    let mut out: Vec<(PathBuf, String)> = Vec::new();
    for entry in
        fs::read_dir(dir).with_context(|| format!("failed to read dir {}", dir.display()))?
    {
        let entry = entry?;
        let path = entry.path();
        if !path.is_file() || !has_json_ext(&path) {
            continue;
        }
        if entry.metadata().map(|m| m.len()).unwrap_or(0) > MAX_METADATA_BYTES {
            continue;
        }
        let Ok(raw) = fs::read_to_string(&path) else {
            continue;
        };
        out.push((PathBuf::from(entry.file_name()), raw));
    }
    out.sort_by(|a, b| a.0.cmp(&b.0));
    Ok(out)
}

fn find_theme_metadata_in_zip<R: Read + Seek>(
    archive: &mut ZipArchive<R>,
    hint: &str,
) -> Result<PickedMetadata> {
    let mut root: Vec<(usize, PathBuf)> = Vec::new();
    let mut nested: Vec<(usize, PathBuf)> = Vec::new();

    for i in 0..archive.len() {
        let entry = archive.by_index(i)?;
        if entry.is_dir() || entry.size() > MAX_METADATA_BYTES {
            continue;
        }
        let rel = safe_zip_path(entry.name())?;
        if !has_json_ext(&rel) {
            continue;
        }
        match rel.components().count() {
            1 => root.push((i, rel)),
            2 => nested.push((i, rel)),
            // 更深的 json 极可能是资源清单，不参与裁决。
            _ => {}
        }
    }

    let level = if root.is_empty() { nested } else { root };
    if level.is_empty() {
        bail!("no theme metadata (*.json) found inside archive (hint: {hint})");
    }

    let mut candidates: Vec<(PathBuf, String)> = Vec::with_capacity(level.len());
    for (idx, rel) in level {
        let mut entry = archive.by_index(idx)?;
        let mut buf = Vec::new();
        entry.read_to_end(&mut buf)?;
        candidates.push((rel, String::from_utf8_lossy(&buf).into_owned()));
    }
    candidates.sort_by(|a, b| a.0.cmp(&b.0));

    pick_from_candidates(&candidates, hint)
}

/// 裁决规则（严格按序，错误信息里带上每一份失败原因）：
/// 1. 存在 theme.json → 直接用；它坏了就报错，绝不回退到别的 json。
/// 2. 否则逐个尝试其余 *.json：恰好 1 个成功就用它。
/// 3. 0 个成功 → 聚合报错。
/// 4. 多个成功 → 取文件名主干与主题名（归档名/目录名）相同的那个；仍无法判定则报歧义。
fn pick_from_candidates(candidates: &[(PathBuf, String)], hint: &str) -> Result<PickedMetadata> {
    if let Some((rel, raw)) = candidates.iter().find(|(rel, _)| is_theme_json_name(rel)) {
        let config = parse_theme_json(raw).with_context(|| {
            format!(
                "failed to parse {} (cannot fall back to other files)",
                rel.display()
            )
        })?;
        return Ok(PickedMetadata {
            rel: rel.clone(),
            config,
        });
    }

    let mut parsed: Vec<PickedMetadata> = Vec::new();
    let mut errors: Vec<String> = Vec::new();
    for (rel, raw) in candidates {
        match parse_theme_json(raw) {
            Ok(config) => parsed.push(PickedMetadata {
                rel: rel.clone(),
                config,
            }),
            Err(e) => errors.push(format!("{}: {e:#}", rel.display())),
        }
    }

    match parsed.len() {
        0 => bail!(
            "no usable theme metadata in {hint}: {}",
            if errors.is_empty() {
                "no *.json candidates".to_string()
            } else {
                errors.join("; ")
            }
        ),
        1 => Ok(parsed.remove(0)),
        _ => {
            if let Some(idx) = parsed.iter().position(|p| stem_matches_hint(&p.rel, hint)) {
                return Ok(parsed.remove(idx));
            }
            let names: Vec<String> = parsed.iter().map(|p| p.rel.display().to_string()).collect();
            bail!(
                "ambiguous theme metadata in {hint}: {} all parse as themes; rename the intended one to theme.json",
                names.join(", ")
            )
        }
    }
}

fn parse_theme_json(raw: &str) -> Result<ThemeConfig> {
    let cleaned = raw.trim_start_matches('\u{feff}').trim();
    let cfg: ThemeConfig = serde_json::from_str(cleaned).context("failed to parse theme.json")?;
    cfg.validate()?;
    Ok(cfg)
}

fn has_json_ext(path: &Path) -> bool {
    path.extension()
        .and_then(|e| e.to_str())
        .is_some_and(|e| e.eq_ignore_ascii_case("json"))
}

fn is_theme_json_name(path: &Path) -> bool {
    path.file_name()
        .and_then(|n| n.to_str())
        .is_some_and(|n| n.eq_ignore_ascii_case("theme.json"))
}

fn stem_matches_hint(rel: &Path, hint: &str) -> bool {
    rel.file_stem()
        .and_then(|s| s.to_str())
        .is_some_and(|s| s.eq_ignore_ascii_case(hint))
}

fn is_safe_rel(rel: &Path) -> bool {
    !rel.is_absolute()
        && rel
            .components()
            .all(|c| matches!(c, Component::Normal(_) | Component::CurDir))
}

// ---------------------------------------------------------------------------
// 解压
// ---------------------------------------------------------------------------

fn max_extract_bytes() -> u64 {
    std::env::var("DDW_MAX_EXTRACT_BYTES")
        .ok()
        .and_then(|v| v.trim().parse::<u64>().ok())
        .filter(|v| *v > 0)
        .unwrap_or(DEFAULT_MAX_EXTRACT_BYTES)
}

/// 全量按相对路径解压，**不裁剪任何前缀**。
/// 旧实现会在元数据位于子目录时把根目录条目 `continue` 掉，导致图片被静默丢弃，
/// 再被 `verify_extracted_images` 报成"图片不存在"，错误信息完全误导。
fn extract_archive<R: Read + Seek>(
    archive: &mut ZipArchive<R>,
    target_dir: &Path,
    max_total: u64,
) -> Result<()> {
    let mut total: u64 = 0;
    for i in 0..archive.len() {
        let mut entry = archive.by_index(i)?;
        if entry.is_dir() {
            continue;
        }
        if is_symlink_entry(&entry) {
            eprintln!("[ddw] skipping symlink entry in archive: {}", entry.name());
            continue;
        }
        let rel = safe_zip_path(entry.name())?;
        if rel.as_os_str().is_empty() {
            continue;
        }

        total = total.saturating_add(entry.size());
        if total > max_total {
            let _ = fs::remove_dir_all(target_dir);
            bail!("archive expands beyond the {max_total} byte safety limit; refusing to extract");
        }

        let out_path = target_dir.join(&rel);
        if let Some(parent) = out_path.parent() {
            fs::create_dir_all(parent)?;
        }
        let mut out_file = File::create(&out_path)
            .with_context(|| format!("failed to extract {}", out_path.display()))?;
        io::copy(&mut entry, &mut out_file)?;
    }
    Ok(())
}

fn is_symlink_entry<R: Read>(entry: &zip::read::ZipFile<'_, R>) -> bool {
    entry
        .unix_mode()
        .is_some_and(|mode| mode & 0o170000 == 0o120000)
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
        if fs::metadata(&path).map(|m| m.len()).unwrap_or(0) == 0 {
            bail!(
                "theme image '{}' (id={}) is empty — the archive is likely truncated",
                filename,
                id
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
    use zip::write::SimpleFileOptions;

    fn temp_base(tag: &str) -> PathBuf {
        // 每个测试必须独占目录：测试是并行跑的，同名 tag 会互相覆盖归档文件。
        static SEQ: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);
        let seq = SEQ.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let base =
            std::env::temp_dir().join(format!("ddw-theme-{}-{}-{}", tag, std::process::id(), seq));
        let _ = fs::remove_dir_all(&base);
        fs::create_dir_all(&base).unwrap();
        base
    }

    fn four_segment_json() -> String {
        r#"{
  "imageFilename": "Sample_*.jpg",
  "sunriseImageList": [1, 2],
  "dayImageList": [3, 4, 5, 6],
  "sunsetImageList": [7, 8],
  "nightImageList": [9, 10]
}"#
        .to_string()
    }

    /// 写一个 zip：entries 为 (路径, 内容)，返回归档路径。
    fn write_zip(path: &Path, entries: &[(&str, &[u8])]) {
        let f = File::create(path).unwrap();
        let mut z = zip::ZipWriter::new(f);
        let opts = SimpleFileOptions::default();
        for (name, body) in entries {
            z.start_file(*name, opts).unwrap();
            z.write_all(body).unwrap();
        }
        z.finish().unwrap();
    }

    fn images(prefix: &str, ids: &[i32]) -> Vec<(String, Vec<u8>)> {
        ids.iter()
            .map(|i| (format!("{prefix}_{i}.jpg"), b"fakejpg".to_vec()))
            .collect()
    }

    fn build_archive(name: &str, extra: &[(String, String)], ids: &[i32]) -> (PathBuf, PathBuf) {
        let base = temp_base(name);
        let ddw = base.join(format!("{name}.ddw"));
        let cache = base.join("cache");

        let mut owned: Vec<(String, Vec<u8>)> = Vec::new();
        for (fname, body) in extra {
            owned.push((fname.clone(), body.clone().into_bytes()));
        }
        for (fname, body) in images("Sample", ids) {
            owned.push((fname, body));
        }
        let refs: Vec<(&str, &[u8])> = owned
            .iter()
            .map(|(n, b)| (n.as_str(), b.as_slice()))
            .collect();
        write_zip(&ddw, &refs);
        (ddw, cache)
    }

    #[test]
    fn extract_valid_ddw_with_bom_and_crlf() {
        let base = temp_base("bom");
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

    /// 镜像本机 Zelda 主题：元数据文件叫主题名，而不是 theme.json。
    #[test]
    fn metadata_single_custom_json_archive() {
        let json = r#"{
  "imageFilename": "Sample_*.jpg",
  "displayName": "Zelda: Wind Waker - Outset Island",
  "dayHighlight": 6,
  "nightHighlight": 9,
  "sunriseImageList": [1, 2],
  "dayImageList": [3, 4, 5, 6],
  "sunsetImageList": [7, 8],
  "nightImageList": [9, 10]
}"#;
        // 归档名 Sample 与 json 名 Sample 一致，命中"主干与主题名相同"规则。
        let (ddw, cache) = build_archive(
            "Sample",
            &[("Sample.json".to_string(), json.to_string())],
            &[1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
        );

        let theme = load_theme_with_cache(&ddw, &cache).unwrap();
        assert_eq!(theme.name, "Sample");
        assert!(theme.config.has_four_segments());
        assert_eq!(theme.display_label(), "Zelda: Wind Waker - Outset Island");
        assert!(theme.image_path(10).is_file());

        let _ = fs::remove_dir_all(ddw.parent().unwrap());
    }

    #[test]
    fn metadata_prefers_theme_json() {
        let primary = four_segment_json().replace('}', r#", "imageCredits": "PRIMARY"}"#);
        let secondary = four_segment_json().replace('}', r#", "imageCredits": "SECONDARY"}"#);
        let (ddw, cache) = build_archive(
            "Sample",
            &[
                ("theme.json".to_string(), primary),
                ("other.json".to_string(), secondary),
            ],
            &[1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
        );

        let theme = load_theme_with_cache(&ddw, &cache).unwrap();
        assert_eq!(theme.config.image_credits.as_deref(), Some("PRIMARY"));

        let _ = fs::remove_dir_all(ddw.parent().unwrap());
    }

    #[test]
    fn metadata_ambiguous_is_rejected() {
        let a = four_segment_json();
        let b = four_segment_json().replace("Sample_", "Other_");
        let (ddw, cache) = build_archive(
            "Unrelated",
            &[("a.json".to_string(), a), ("b.json".to_string(), b)],
            &[1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
        );

        let err = load_theme_with_cache(&ddw, &cache).unwrap_err();
        let msg = format!("{err:#}");
        assert!(msg.contains("ambiguous"), "unexpected error: {msg}");

        let _ = fs::remove_dir_all(ddw.parent().unwrap());
    }

    #[test]
    fn invalid_theme_json_is_not_silently_skipped() {
        // theme.json 缺少 nightImageList → 非法；同时存在合法的 alt.json。
        // 规则要求：不能因为 theme.json 坏了就偷偷改用 alt.json。
        let broken = r#"{"imageFilename": "Sample_*.jpg", "dayImageList": [3, 4]}"#;
        let (ddw, cache) = build_archive(
            "Sample",
            &[
                ("theme.json".to_string(), broken.to_string()),
                ("alt.json".to_string(), four_segment_json()),
            ],
            &[1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
        );

        let err = load_theme_with_cache(&ddw, &cache).unwrap_err();
        let msg = format!("{err:#}");
        assert!(msg.contains("theme.json"), "unexpected error: {msg}");

        let _ = fs::remove_dir_all(ddw.parent().unwrap());
    }

    /// 回归旧 strip_prefix bug：元数据在 pkg/ 子目录时，根目录条目不能被丢弃，
    /// 且 image_dir 必须指向 pkg/。
    #[test]
    fn nested_prefix_archive_keeps_all_images() {
        let base = temp_base("nested");
        let ddw = base.join("Sample.ddw");
        let cache = base.join("cache");

        let mut entries: Vec<(String, Vec<u8>)> = vec![
            (
                "pkg/theme.json".to_string(),
                four_segment_json().into_bytes(),
            ),
            ("readme.txt".to_string(), b"extra root file".to_vec()),
        ];
        for (name, body) in images("pkg/Sample", &[1, 2, 3, 4, 5, 6, 7, 8, 9, 10]) {
            entries.push((name, body));
        }
        let refs: Vec<(&str, &[u8])> = entries
            .iter()
            .map(|(n, b)| (n.as_str(), b.as_slice()))
            .collect();
        write_zip(&ddw, &refs);

        let theme = load_theme_with_cache(&ddw, &cache).unwrap();
        assert!(
            theme.image_dir.ends_with("pkg"),
            "image_dir={:?}",
            theme.image_dir
        );
        assert!(theme.image_path(10).is_file());
        // 根目录的无关文件也必须被保留（旧实现会静默丢弃）。
        assert!(
            theme
                .image_dir
                .parent()
                .unwrap()
                .join("readme.txt")
                .is_file()
        );

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn reject_absolute_image_filename() {
        let raw = four_segment_json().replace("Sample_*.jpg", "/etc/*.jpg");
        let cfg: ThemeConfig = serde_json::from_str(&raw).unwrap();
        assert!(cfg.validate().is_err());
    }

    #[test]
    fn reject_parent_dir_image_filename() {
        let raw = four_segment_json().replace("Sample_*.jpg", "../*.jpg");
        let cfg: ThemeConfig = serde_json::from_str(&raw).unwrap();
        assert!(cfg.validate().is_err());
    }

    #[test]
    fn reject_zip_bomb_over_limit() {
        let base = temp_base("bomb");
        let ddw = base.join("Bomb.ddw");

        {
            let f = File::create(&ddw).unwrap();
            let mut z = zip::ZipWriter::new(f);
            let opts = SimpleFileOptions::default();
            z.start_file("theme.json", opts).unwrap();
            z.write_all(four_segment_json().as_bytes()).unwrap();
            for i in 1..=8 {
                z.start_file(format!("Sample_{i}.jpg"), opts).unwrap();
                z.write_all(&vec![0u8; 4096]).unwrap();
            }
            z.finish().unwrap();
        }

        let f = File::open(&ddw).unwrap();
        let mut archive = ZipArchive::new(f).unwrap();
        let target = base.join("out");
        fs::create_dir_all(&target).unwrap();

        // 上限设得比内容小，必须报错并清理目标目录。
        let err = extract_archive(&mut archive, &target, 4096).unwrap_err();
        assert!(
            format!("{err}").contains("safety limit"),
            "unexpected: {err}"
        );
        assert!(!target.exists(), "target dir should be cleaned up");

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn directory_theme_with_custom_json_name() {
        let base = temp_base("dirjson");
        let dir = base.join("MyTheme");
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join("MyTheme.json"), four_segment_json()).unwrap();
        for id in 1..=10 {
            fs::write(dir.join(format!("Sample_{id}.jpg")), b"fakejpg").unwrap();
        }

        let theme = load_theme_with_cache(&dir, &base.join("cache")).unwrap();
        assert_eq!(theme.name, "MyTheme");
        assert!(theme.config.has_four_segments());
        assert!(theme.image_path(1).is_file());

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn directory_without_metadata_is_rejected() {
        let base = temp_base("nometa");
        let dir = base.join("Empty");
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join("readme.txt"), b"nothing here").unwrap();

        let err = load_theme_with_cache(&dir, &base.join("cache")).unwrap_err();
        assert!(format!("{err:#}").contains("no theme metadata"));

        let _ = fs::remove_dir_all(&base);
    }
}
