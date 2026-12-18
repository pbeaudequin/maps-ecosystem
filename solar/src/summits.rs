use reqwest::blocking::Client;
use serde::Deserialize;
use std::collections::{HashMap, VecDeque};
use std::fs;
use std::io::Read;
use std::path::Path;
use std::sync::{Arc, LazyLock, Mutex};
use std::time::{Duration, Instant};

#[derive(Deserialize, serde::Serialize)]
pub struct Landmark {
    pub lat: f64,
    pub lon: f64,
    pub name: String,
    pub elevation: Option<f64>,
    #[serde(default)]
    pub kind: LandmarkKind,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Deserialize, serde::Serialize)]
#[serde(rename_all = "snake_case")]
pub enum LandmarkKind {
    #[default]
    Summit,
    Hut,
    Pass,
    Lake,
    Viewpoint,
    City,
}

impl LandmarkKind {
    pub fn from_code(code: &str) -> Option<Self> {
        match code {
            "summit" => Some(Self::Summit),
            "hut" => Some(Self::Hut),
            "pass" => Some(Self::Pass),
            "lake" => Some(Self::Lake),
            "viewpoint" => Some(Self::Viewpoint),
            "city" => Some(Self::City),
            _ => None,
        }
    }
}

pub static LOCAL_SUMMITS: LazyLock<Vec<Landmark>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../data/chamonix-peaks.json")).expect("valid summit catalog")
});

#[derive(Deserialize)]
struct Node {
    lat: f64,
    lon: f64,
    tags: HashMap<String, String>,
}

#[derive(Deserialize)]
struct OverpassResponse {
    elements: Vec<Node>,
    remark: Option<String>,
}

type Area = (i32, i32, i32);
type CachedArea = (Area, Instant, Option<Arc<Vec<Landmark>>>);
static AREAS: Mutex<VecDeque<CachedArea>> = Mutex::new(VecDeque::new());
static DOWNLOAD: Mutex<()> = Mutex::new(());
static CLIENT: LazyLock<Result<Client, reqwest::Error>> = LazyLock::new(|| {
    Client::builder()
        .user_agent("Horizon b8n (private panorama viewer)")
        .timeout(Duration::from_secs(14))
        .build()
});

fn fetch((latitude, longitude, radius): Area) -> Option<Arc<Vec<Landmark>>> {
    // Use a rounded center for reuse between nearby viewpoints. The 10 km
    // margin covers the maximum rounding error in both coordinates.
    let lat = latitude as f64 / 10.0;
    let lon = longitude as f64 / 10.0;
    let span = (radius as f64 + 10.0) / 110.0;
    let lon_span = span / (lat.abs() + span).to_radians().cos();
    let wrap = |value: f64| (value + 180.0).rem_euclid(360.0) - 180.0;
    let (south, west, north, east) = (
        lat - span,
        wrap(lon - lon_span),
        lat + span,
        wrap(lon + lon_span),
    );
    let query = format!(
        "[out:json][timeout:12];node[\"natural\"=\"peak\"][\"name\"]({south:.5},{west:.5},{north:.5},{east:.5});out;"
    );
    let result = download(
        "https://maps.vk.com/osm/tools/overpass/api/interpreter",
        &query,
    )
    .or_else(|| {
        download(
            "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
            &query,
        )
    })?;
    Some(Arc::new(
        result
            .elements
            .into_iter()
            .filter_map(|node| {
                let name = node.tags.get("name:fr").or_else(|| node.tags.get("name"))?;
                let elevation = node
                    .tags
                    .get("ele")
                    .and_then(|value| value.trim().trim_end_matches(" m").parse::<f64>().ok())
                    .filter(|value| (-500.0..=9_000.0).contains(value));
                Some(Landmark {
                    lat: node.lat,
                    lon: node.lon,
                    name: name.clone(),
                    elevation,
                    kind: LandmarkKind::Summit,
                })
            })
            .collect(),
    ))
}

fn download(endpoint: &str, query: &str) -> Option<OverpassResponse> {
    let response = CLIENT
        .as_ref()
        .ok()?
        .get(endpoint)
        .query(&[("data", query)])
        .send()
        .ok()?
        .error_for_status()
        .ok()?;
    const MAX_BYTES: u64 = 4_000_000;
    let mut body = Vec::new();
    response.take(MAX_BYTES + 1).read_to_end(&mut body).ok()?;
    if body.len() as u64 > MAX_BYTES {
        return None;
    }
    let result: OverpassResponse = serde_json::from_slice(&body).ok()?;
    if result.remark.is_some() {
        return None;
    }
    Some(result)
}

fn cached_file(path: &Path) -> Option<(Duration, Arc<Vec<Landmark>>)> {
    let info = fs::metadata(path).ok()?;
    if info.len() > 4_000_000 {
        return None;
    }
    let age = info.modified().ok()?.elapsed().ok()?;
    let contents = fs::read(path).ok()?;
    Some((age, Arc::new(serde_json::from_slice(&contents).ok()?)))
}

fn cache_to_disk(path: &Path, landmarks: &[Landmark]) -> Result<(), Box<dyn std::error::Error>> {
    let directory = path.parent().ok_or("missing summit cache directory")?;
    fs::create_dir_all(directory)?;
    let temp = path.with_extension("tmp");
    fs::write(&temp, serde_json::to_vec(landmarks)?)?;
    fs::rename(&temp, path)?;
    let mut files: Vec<_> = fs::read_dir(directory)?
        .filter_map(Result::ok)
        .filter(|file| file.path().extension().is_some_and(|ext| ext == "json"))
        .collect();
    files.sort_by_key(|file| file.metadata().and_then(|meta| meta.modified()).ok());
    let excess = files.len().saturating_sub(48);
    for file in files.iter().take(excess) {
        let _ = fs::remove_file(file.path());
    }
    Ok(())
}

pub fn catalog(
    latitude: f64,
    longitude: f64,
    radius: i32,
    root: &Path,
) -> Option<Arc<Vec<Landmark>>> {
    let area = (
        (latitude * 10.0).round() as i32,
        (longitude * 10.0).round() as i32,
        radius,
    );
    {
        let cache = AREAS.lock().ok()?;
        if let Some((_, _, result)) = cache
            .iter()
            .find(|(key, until, _)| *key == area && *until > Instant::now())
        {
            return result.clone();
        }
    }

    let path = root
        .join("osm-summits")
        .join(format!("{}-{}-{}.json", area.0, area.1, area.2));
    let disk = cached_file(&path);
    // One uncached query at a time keeps this private viewer within the
    // public instance's usage limits without occupying multiple Solar workers.
    let Ok(_download) = DOWNLOAD.try_lock() else {
        return disk.map(|(_, catalog)| catalog);
    };
    {
        let cache = AREAS.lock().ok()?;
        if let Some((_, _, result)) = cache
            .iter()
            .find(|(key, until, _)| *key == area && *until > Instant::now())
        {
            return result.clone();
        }
    }
    let result = match disk {
        Some((age, ref catalog)) if age < Duration::from_secs(7 * 86_400) => Some(catalog.clone()),
        _ => {
            if let Some(downloaded) = fetch(area) {
                let _ = cache_to_disk(&path, &downloaded);
                Some(downloaded)
            } else {
                disk.map(|(_, catalog)| catalog)
            }
        }
    };
    let ttl = Duration::from_secs(if result.is_some() { 86_400 } else { 10 });
    let mut cache = AREAS.lock().ok()?;
    cache.retain(|(key, until, _)| *key != area && *until > Instant::now());
    cache.push_back((area, Instant::now() + ttl, result.clone()));
    if cache.len() > 32 {
        cache.pop_front();
    }
    result
}
