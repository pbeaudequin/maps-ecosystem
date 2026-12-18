use crate::ocean::OceanMask;
use fs2::available_space;
use image::ImageReader;
use reqwest::blocking::Client;
use std::collections::{HashMap, VecDeque};
use std::error::Error;
use std::fs::{self, OpenOptions};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

pub const DEM_ZOOM: i32 = 12;
pub const DEM_SIZE: usize = 256;
pub const DEM_PIXEL_M: f64 = 40_075_016.686 / ((1_u64 << DEM_ZOOM) as f64 * DEM_SIZE as f64);
const DEM_ROOT: &str = "solar-dem-v1";
const OUTPUT_ROOT: &str = "solar-shadow-v3";
const DEM_MEMORY_TILES: usize = 512;
static TEMP_ID: AtomicU64 = AtomicU64::new(0);

#[derive(Clone, Copy, Hash, Eq, PartialEq)]
pub struct GridKey(pub i32, pub i32, pub i32);

pub struct TerrainGrid {
    pub observer: f64,
    pub bearings: Vec<f64>,
    pub distances: Vec<f64>,
    pub terrain: Vec<f32>,
    pub sea: Vec<bool>,
    pub step_m: usize,
}

pub struct Cache {
    pub root: PathBuf,
    pub ocean: Option<OceanMask>,
    cap_bytes: u64,
    size: Mutex<u64>,
    dem_memory: Mutex<(HashMap<(i32, i32), Arc<Vec<f32>>>, VecDeque<(i32, i32)>)>,
    terrain_memory: Mutex<(HashMap<GridKey, Arc<TerrainGrid>>, VecDeque<GridKey>)>,
    dem_client: Client,
}

impl Cache {
    pub fn new(root: PathBuf, cap_bytes: u64) -> Result<Self, Box<dyn Error>> {
        fs::create_dir_all(&root)?;
        let size = directory_png_size(&root)?;
        let dem_client = Client::builder()
            .user_agent("maps.example.invalid terrain-shadow")
            .timeout(Duration::from_secs(20))
            .build()?;
        let ocean = std::env::var_os("SOLAR_OCEAN_FILE")
            .map(|path| OceanMask::open(Path::new(&path)))
            .transpose()?;
        Ok(Self {
            root,
            ocean,
            cap_bytes,
            size: Mutex::new(size),
            dem_memory: Mutex::new((HashMap::new(), VecDeque::new())),
            terrain_memory: Mutex::new((HashMap::new(), VecDeque::new())),
            dem_client,
        })
    }

    pub fn output_path(&self, zoom: i32, x: i32, y: i32, day: &str, minute: i32) -> PathBuf {
        self.root
            .join(OUTPUT_ROOT)
            .join(zoom.to_string())
            .join(x.to_string())
            .join(y.to_string())
            .join(day)
            .join(format!("{minute}.png"))
    }

    pub fn read_output(
        &self,
        zoom: i32,
        x: i32,
        y: i32,
        day: &str,
        minute: i32,
    ) -> std::io::Result<Vec<u8>> {
        fs::read(self.output_path(zoom, x, y, day, minute))
    }

    pub fn write_output(
        &self,
        zoom: i32,
        x: i32,
        y: i32,
        day: &str,
        minute: i32,
        bytes: &[u8],
    ) -> std::io::Result<()> {
        let path = self.output_path(zoom, x, y, day, minute);
        self.store(&path, bytes)
    }

    pub fn terrain_grid(&self, key: GridKey) -> Option<Arc<TerrainGrid>> {
        let mut memory = self
            .terrain_memory
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let value = memory.0.get(&key)?.clone();
        touch(&mut memory.1, key);
        Some(value)
    }

    pub fn store_terrain_grid(&self, key: GridKey, value: Arc<TerrainGrid>) {
        let mut memory = self
            .terrain_memory
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        memory.0.insert(key, value);
        touch(&mut memory.1, key);
        while memory.0.len() > 8 {
            if let Some(oldest) = memory.1.pop_front() {
                memory.0.remove(&oldest);
            }
        }
    }

    pub fn dem_tile(&self, x: i32, y: i32) -> Result<Arc<Vec<f32>>, Box<dyn Error + Send + Sync>> {
        let count = 1_i32 << DEM_ZOOM;
        if !(0..count).contains(&y) {
            return Err("solar tile is outside terrain coverage".into());
        }
        let x = x.rem_euclid(count);
        let key = (x, y);
        {
            let mut memory = self.dem_memory.lock().unwrap_or_else(|e| e.into_inner());
            if let Some(value) = memory.0.get(&key).cloned() {
                touch(&mut memory.1, key);
                return Ok(value);
            }
        }

        let path = self
            .root
            .join(DEM_ROOT)
            .join(DEM_ZOOM.to_string())
            .join(x.to_string())
            .join(format!("{y}.png"));
        let encoded = match fs::read(&path) {
            Ok(data) => data,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                let url = format!(
                    "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{DEM_ZOOM}/{x}/{y}.png"
                );
                let response = self.dem_client.get(url).send()?.error_for_status()?;
                if response
                    .content_length()
                    .is_some_and(|size| size > 1_000_000)
                {
                    return Err("terrain tile is too large".into());
                }
                let mut data = Vec::new();
                response.take(1_000_001).read_to_end(&mut data)?;
                if data.len() > 1_000_000 {
                    return Err("terrain tile is too large".into());
                }
                let image = image::load_from_memory(&data)?.into_rgb8();
                if image.width() != DEM_SIZE as u32 || image.height() != DEM_SIZE as u32 {
                    return Err("unexpected terrain tile".into());
                }
                self.store(&path, &data)?;
                data
            }
            Err(error) => return Err(error.into()),
        };
        let image = ImageReader::new(std::io::Cursor::new(encoded))
            .with_guessed_format()?
            .decode()?
            .into_rgb8();
        if image.width() != DEM_SIZE as u32 || image.height() != DEM_SIZE as u32 {
            return Err("unexpected terrain tile".into());
        }
        let elevation: Vec<f32> = image
            .as_raw()
            .chunks_exact(3)
            .map(|p| p[0] as f32 * 256.0 + p[1] as f32 + p[2] as f32 / 256.0 - 32_768.0)
            .collect();
        let elevation = Arc::new(elevation);
        let mut memory = self.dem_memory.lock().unwrap_or_else(|e| e.into_inner());
        memory.0.insert(key, elevation.clone());
        touch(&mut memory.1, key);
        while memory.0.len() > DEM_MEMORY_TILES {
            if let Some(oldest) = memory.1.pop_front() {
                memory.0.remove(&oldest);
            }
        }
        Ok(elevation)
    }

    fn store(&self, path: &Path, data: &[u8]) -> std::io::Result<()> {
        if available_space(&self.root).unwrap_or(0) < 2 * 1024 * 1024 * 1024 {
            return Ok(());
        }
        let mut size = self.size.lock().unwrap_or_else(|e| e.into_inner());
        fs::create_dir_all(
            path.parent()
                .ok_or_else(|| std::io::Error::other("missing cache directory"))?,
        )?;
        let old_size = path.metadata().map(|meta| meta.len()).unwrap_or(0);
        if size.saturating_sub(old_size) + data.len() as u64 > self.cap_bytes {
            let mut files = Vec::new();
            collect_pngs(&self.root, &mut files)?;
            files.sort_by_key(|file| file.metadata().and_then(|meta| meta.modified()).ok());
            for file in files {
                if file == path {
                    continue;
                }
                if let Ok(meta) = file.metadata() {
                    if fs::remove_file(&file).is_ok() {
                        *size = size.saturating_sub(meta.len());
                    }
                }
                if size.saturating_sub(old_size) + data.len() as u64 <= self.cap_bytes * 9 / 10 {
                    break;
                }
            }
        }
        let id = TEMP_ID.fetch_add(1, Ordering::Relaxed);
        let temporary = path.with_extension(format!("{}.{}.tmp", std::process::id(), id));
        let mut file = OpenOptions::new()
            .create_new(true)
            .write(true)
            .open(&temporary)?;
        if let Err(error) = file.write_all(data).and_then(|()| file.sync_all()) {
            let _ = fs::remove_file(&temporary);
            return Err(error);
        }
        fs::rename(&temporary, path)?;
        *size = size
            .saturating_sub(old_size)
            .saturating_add(data.len() as u64);
        Ok(())
    }
}

fn touch<T: Copy + Eq>(queue: &mut VecDeque<T>, value: T) {
    if let Some(index) = queue.iter().position(|item| *item == value) {
        queue.remove(index);
    }
    queue.push_back(value);
}

fn collect_pngs(root: &Path, files: &mut Vec<PathBuf>) -> std::io::Result<()> {
    for entry in fs::read_dir(root)? {
        let path = entry?.path();
        if path.is_dir() {
            collect_pngs(&path, files)?;
        } else if path.extension().is_some_and(|ext| ext == "png") {
            files.push(path);
        }
    }
    Ok(())
}

fn directory_png_size(root: &Path) -> std::io::Result<u64> {
    let mut files = Vec::new();
    if root.exists() {
        collect_pngs(root, &mut files)?;
    }
    Ok(files
        .iter()
        .filter_map(|path| path.metadata().ok().map(|meta| meta.len()))
        .sum())
}
