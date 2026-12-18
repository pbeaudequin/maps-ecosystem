use crate::{annual, cache::Cache};
use fs2::available_space;
use std::fs::{self, File};
use std::io::{self, Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tokio::sync::Semaphore;

const PERIOD_COUNT: usize = annual::PERIODS.len();
const MAX_PNG_BYTES: u32 = 128 * 1024;
const CACHE_BYTES: u64 = 512 * 1024 * 1024;
const MIN_FREE_BYTES: u64 = 5 * 1024 * 1024 * 1024;

pub struct SunshineCache {
    root: PathBuf,
    worker: Arc<Semaphore>,
    failed: Mutex<Option<Instant>>,
}

pub enum Tile {
    Ready(Vec<u8>),
    Started,
    Pending,
    Unavailable,
}

impl SunshineCache {
    pub fn new(path: PathBuf) -> io::Result<Self> {
        let root = path.join("sunshine-v1");
        fs::create_dir_all(&root)?;
        match fs::remove_file(root.join("pending.tmp")) {
            Ok(()) => {}
            Err(error) if error.kind() == io::ErrorKind::NotFound => {}
            Err(error) => return Err(error),
        }
        Ok(Self {
            root,
            worker: Arc::new(Semaphore::new(1)),
            failed: Mutex::new(None),
        })
    }

    pub fn request(self: Arc<Self>, terrain: Arc<Cache>, x: i32, y: i32, period: usize) -> Tile {
        let path = self.root.join(format!("{x}-{y}.bundle"));
        if let Ok(bytes) = read_tile(&path, period) {
            return Tile::Ready(bytes);
        }

        let Ok(permit) = self.worker.clone().try_acquire_owned() else {
            return Tile::Pending;
        };
        // A worker may have finished between the first read and acquisition.
        if let Ok(bytes) = read_tile(&path, period) {
            return Tile::Ready(bytes);
        }
        if self
            .failed
            .lock()
            .unwrap()
            .is_some_and(|time| time.elapsed() < Duration::from_secs(15))
            || available_space(&self.root).unwrap_or(0) < MIN_FREE_BYTES
        {
            return Tile::Unavailable;
        }

        tokio::task::spawn_blocking(move || {
            let _permit = permit;
            let start = Instant::now();
            let result = annual::render_tile(x, y, &terrain)
                .and_then(|tiles| Ok(self.publish(&path, &tiles)?));
            match result {
                Ok(()) => eprintln!(
                    "sunshine {x}/{y} generated in {:.2}s",
                    start.elapsed().as_secs_f64()
                ),
                Err(error) => {
                    *self.failed.lock().unwrap() = Some(Instant::now());
                    eprintln!("sunshine {x}/{y} failed: {error}");
                }
            }
        });
        Tile::Started
    }

    fn publish(&self, path: &Path, tiles: &[Vec<u8>; PERIOD_COUNT]) -> io::Result<()> {
        let bytes = tiles.iter().map(|png| png.len() as u64 + 4).sum::<u64>();
        if available_space(&self.root)? < MIN_FREE_BYTES + bytes {
            return Err(io::Error::other(
                "insufficient NVMe space for sunshine tile",
            ));
        }

        let mut files = Vec::new();
        let mut size = bytes;
        for entry in fs::read_dir(&self.root)? {
            let entry = entry?;
            let candidate = entry.path();
            if candidate != path && candidate.extension().is_some_and(|ext| ext == "bundle") {
                let info = entry.metadata()?;
                size += info.len();
                files.push((info.modified()?, info.len(), candidate));
            }
        }
        if size > CACHE_BYTES {
            files.sort_unstable_by_key(|(modified, _, _)| *modified);
            for (_, bytes, candidate) in files {
                fs::remove_file(candidate)?;
                size -= bytes;
                if size <= CACHE_BYTES * 9 / 10 {
                    break;
                }
            }
        }

        let temporary = self.root.join("pending.tmp");
        let result = write_bundle(&temporary, tiles).and_then(|()| fs::rename(&temporary, path));
        if result.is_err() {
            let _ = fs::remove_file(temporary);
        }
        result
    }
}

fn write_bundle(path: &Path, tiles: &[Vec<u8>; PERIOD_COUNT]) -> io::Result<()> {
    let mut file = File::create(path)?;
    for png in tiles {
        file.write_all(&(png.len() as u32).to_le_bytes())?;
    }
    for png in tiles {
        file.write_all(png)?;
    }
    file.sync_all()
}

fn read_tile(path: &Path, period: usize) -> io::Result<Vec<u8>> {
    let mut file = File::open(path)?;
    let mut lengths = [0; PERIOD_COUNT];
    for length in &mut lengths {
        let mut bytes = [0; 4];
        file.read_exact(&mut bytes)?;
        *length = u32::from_le_bytes(bytes);
        if !(8..=MAX_PNG_BYTES).contains(length) {
            return Err(io::Error::other("invalid sunshine bundle"));
        }
    }
    file.seek(SeekFrom::Current(
        lengths[..period].iter().map(|&len| i64::from(len)).sum(),
    ))?;
    let mut png = vec![0; lengths[period] as usize];
    file.read_exact(&mut png)?;
    Ok(png)
}
