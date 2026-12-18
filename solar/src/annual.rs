use crate::cache::{Cache, DEM_PIXEL_M, DEM_SIZE, DEM_ZOOM};
use crate::solar::{
    MAX_SHADOW_DISTANCE_M, shadow_offsets, sun_position_utc, terrain_window, tile_latitude,
    tile_longitude,
};
use chrono::{Datelike, Duration, TimeZone, Utc};
use image::{ColorType, ImageEncoder, RgbaImage, codecs::png::PngEncoder};
use std::error::Error;
use std::f64::consts::{PI, TAU};
use std::fs;
use std::path::{Path, PathBuf};
use std::time::Instant;

const LATITUDE: f64 = 45.9237;
const LONGITUDE: f64 = 6.8694;
const RADIUS_M: f64 = 5_000.0;
const EARTH_RADIUS_M: f64 = 6_371_008.8;
const REFERENCE_YEAR: i32 = 2026;
const SEASONS: usize = 4;
pub(crate) const PERIODS: [&str; SEASONS + 1] = ["year", "winter", "spring", "summer", "autumn"];
pub(crate) const LAZY_ZOOM: i32 = 14;
const PALETTE: [(f64, [u8; 3]); 7] = [
    (0.00, [23, 22, 49]),
    (0.65, [43, 49, 117]),
    (0.80, [88, 74, 158]),
    (0.90, [133, 84, 166]),
    (0.94, [189, 94, 132]),
    (0.97, [236, 147, 96]),
    (1.00, [253, 230, 138]),
];

type Result<T> = std::result::Result<T, Box<dyn Error + Send + Sync>>;

struct SolarBearing {
    offsets: Vec<(isize, f32)>,
    altitudes: [Vec<f32>; SEASONS],
}

struct SolarYear {
    bearings: Vec<SolarBearing>,
    daylight: [usize; SEASONS],
}

impl SolarYear {
    fn new(step_minutes: i64, sectors: usize, latitude: f64, longitude: f64, width: usize) -> Self {
        let cos_latitude = latitude.to_radians().cos();
        let start = Utc.with_ymd_and_hms(REFERENCE_YEAR, 1, 1, 0, 0, 0).unwrap();
        let end = Utc
            .with_ymd_and_hms(REFERENCE_YEAR + 1, 1, 1, 0, 0, 0)
            .unwrap();
        let mut bins = vec![[const { Vec::new() }; SEASONS]; sectors];
        let mut instant = start + Duration::seconds(step_minutes * 30);
        let mut daylight = [0; SEASONS];
        while instant < end {
            let (azimuth, altitude) = sun_position_utc(instant, latitude, longitude);
            if altitude > 0.0 {
                let bin = (azimuth * sectors as f64 / TAU).round() as isize;
                let season = (instant.month() % 12 / 3) as usize;
                bins[bin.rem_euclid(sectors as isize) as usize][season]
                    .push(altitude.to_radians().tan() as f32);
                daylight[season] += 1;
            }
            instant += Duration::minutes(step_minutes);
        }
        let bearings = bins
            .into_iter()
            .enumerate()
            .filter(|(_, altitudes)| altitudes.iter().any(|season| !season.is_empty()))
            .map(|(bin, mut altitudes)| {
                let azimuth = bin as f64 * TAU / sectors as f64;
                let offsets = shadow_offsets(azimuth, cos_latitude)
                    .map(|(dx, dy, distance)| (dy * width as isize + dx, distance.recip() as f32))
                    .collect();
                for season in &mut altitudes {
                    season.sort_unstable_by(f32::total_cmp);
                }
                SolarBearing { offsets, altitudes }
            })
            .collect();
        Self { bearings, daylight }
    }

    fn fractions(&self, terrain: &[f32], origin: usize) -> [f64; SEASONS + 1] {
        let elevation = terrain[origin];
        let mut lit = [0; SEASONS];
        for bearing in &self.bearings {
            let horizon =
                bearing
                    .offsets
                    .iter()
                    .fold(0.0_f32, |horizon, &(offset, inverse_distance)| {
                        let rise = terrain[origin.wrapping_add_signed(offset)] - elevation;
                        horizon.max(rise * inverse_distance)
                    });
            for (season, altitudes) in lit.iter_mut().zip(&bearing.altitudes) {
                *season +=
                    altitudes.len() - altitudes.partition_point(|&altitude| altitude < horizon);
            }
        }
        let mut fractions = [0.0; SEASONS + 1];
        fractions[0] =
            lit.iter().sum::<usize>() as f64 / self.daylight.iter().sum::<usize>() as f64;
        for ((fraction, lit), daylight) in fractions[1..].iter_mut().zip(lit).zip(self.daylight) {
            *fraction = lit as f64 / daylight as f64;
        }
        fractions
    }
}

fn color(fraction: f64) -> [u8; 4] {
    let high = PALETTE
        .partition_point(|&(stop, _)| stop < fraction)
        .clamp(1, PALETTE.len() - 1);
    let (low_stop, low) = PALETTE[high - 1];
    let (high_stop, high) = PALETTE[high];
    let mix = (fraction - low_stop) / (high_stop - low_stop);
    let mut rgba = [0, 0, 0, 255];
    for (channel, component) in rgba[..3].iter_mut().enumerate() {
        *component = (low[channel] as f64 * (1.0 - mix) + high[channel] as f64 * mix).round() as u8;
    }
    rgba
}

fn covered(x: usize, y: usize, circumference: f64) -> bool {
    let latitude = (PI * (1.0 - 2.0 * (y as f64 + 0.5) / circumference))
        .sinh()
        .atan();
    let longitude = TAU * ((x as f64 + 0.5) / circumference - 0.5);
    let center_latitude = LATITUDE.to_radians();
    let dlat = ((latitude - center_latitude) / 2.0).sin().powi(2);
    let dlon = ((longitude - LONGITUDE.to_radians()) / 2.0).sin().powi(2);
    let distance = 2.0
        * EARTH_RADIUS_M
        * (dlat + latitude.cos() * center_latitude.cos() * dlon)
            .sqrt()
            .asin();
    distance <= RADIUS_M
}

pub(crate) fn render_tile(x: i32, y: i32, cache: &Cache) -> Result<[Vec<u8>; PERIODS.len()]> {
    let parent_shift = LAZY_ZOOM - DEM_ZOOM;
    let (parent_x, parent_y) = (x >> parent_shift, y >> parent_shift);
    // Keep the solar position constant across all subtiles of the same DEM tile.
    // The pilot used a common location for its six DEM tiles.
    let (latitude, longitude) =
        if (2127..=2128).contains(&parent_x) && (1493..=1495).contains(&parent_y) {
            (LATITUDE, LONGITUDE)
        } else {
            (
                tile_latitude(parent_y, DEM_ZOOM),
                tile_longitude(parent_x, DEM_ZOOM),
            )
        };
    let pixel_m = DEM_PIXEL_M * latitude.to_radians().cos();
    let padding = (MAX_SHADOW_DISTANCE_M / pixel_m).ceil() as usize + 1;
    let core = DEM_SIZE >> parent_shift;
    let (terrain, width) = terrain_window(x, y, LAZY_ZOOM, padding, cache)?;
    let year = SolarYear::new(10, 720, latitude, longitude, width);
    let mut images = PERIODS.map(|_| RgbaImage::new(core as u32, core as u32));
    for row in 0..core {
        for col in 0..core {
            let origin = (row + padding) * width + col + padding;
            for (image, fraction) in images.iter_mut().zip(year.fractions(&terrain, origin)) {
                image.put_pixel(col as u32, row as u32, image::Rgba(color(fraction)));
            }
        }
    }

    let mut tiles = PERIODS.map(|_| Vec::new());
    for (bytes, image) in tiles.iter_mut().zip(images) {
        PngEncoder::new(bytes).write_image(
            image.as_raw(),
            image.width(),
            image.height(),
            ColorType::Rgba8.into(),
        )?;
    }
    Ok(tiles)
}

pub fn generate(root: &Path, dem: PathBuf) -> Result<()> {
    let start = Instant::now();
    let cache = Cache::new(dem, 256 * 1024 * 1024).map_err(|error| error.to_string())?;
    let latitude = LATITUDE.to_radians();
    let pixel_m = DEM_PIXEL_M * latitude.cos();
    let padding = (MAX_SHADOW_DISTANCE_M / pixel_m).ceil() as usize + 1;
    let width = DEM_SIZE + 2 * padding;
    let circumference = (DEM_SIZE << DEM_ZOOM) as f64;
    let center_x = circumference * (LONGITUDE / 360.0 + 0.5);
    let center_y = circumference * (0.5 - latitude.tan().asinh() / TAU);
    // One extra native pixel covers the scale variation across the pilot area.
    let radius_px = (RADIUS_M / pixel_m).ceil() + 1.0;
    let tile = |point: f64| (point / DEM_SIZE as f64).floor() as i32;
    let year = SolarYear::new(10, 720, LATITUDE, LONGITUDE, width);
    let reference = SolarYear::new(1, 2880, LATITUDE, LONGITUDE, width);

    fs::create_dir(root)?;
    let mut covered_cells = 0;
    let mut errors = [const { Vec::new() }; PERIODS.len()];
    let mut ranges = [(1.0_f64, 0.0_f64); PERIODS.len()];
    for ty in tile(center_y - radius_px)..=tile(center_y + radius_px) {
        for tx in tile(center_x - radius_px)..=tile(center_x + radius_px) {
            let (terrain, _) = terrain_window(tx, ty, DEM_ZOOM, padding, &cache)?;
            let mut images = PERIODS.map(|_| RgbaImage::new(DEM_SIZE as u32, DEM_SIZE as u32));
            for pixel in 0..DEM_SIZE * DEM_SIZE {
                let (col, row) = (pixel % DEM_SIZE, pixel / DEM_SIZE);
                let x = tx as usize * DEM_SIZE + col;
                let y = ty as usize * DEM_SIZE + row;
                if !covered(x, y, circumference) {
                    continue;
                }
                let origin = (row + padding) * width + col + padding;
                let fractions = year.fractions(&terrain, origin);
                if x % 13 == 0 && y % 13 == 0 {
                    let reference = reference.fractions(&terrain, origin);
                    for ((errors, observed), expected) in
                        errors.iter_mut().zip(fractions).zip(reference)
                    {
                        errors.push(100.0 * (observed - expected).abs());
                    }
                }
                for ((image, range), fraction) in images.iter_mut().zip(&mut ranges).zip(fractions)
                {
                    *range = (range.0.min(fraction), range.1.max(fraction));
                    image.put_pixel(col as u32, row as u32, image::Rgba(color(fraction)));
                }
                covered_cells += 1;
            }
            for (period, image) in PERIODS.into_iter().zip(images) {
                let directory = root
                    .join(period)
                    .join(DEM_ZOOM.to_string())
                    .join(tx.to_string());
                fs::create_dir_all(&directory)?;
                image.save(directory.join(format!("{ty}.png")))?;
            }
        }
    }

    println!(
        "{covered_cells} cells at {pixel_m:.2} m; {:.1} s",
        start.elapsed().as_secs_f64()
    );
    for ((period, errors), range) in PERIODS.into_iter().zip(&mut errors).zip(ranges) {
        errors.sort_unstable_by(f64::total_cmp);
        let p95 = errors[(errors.len() * 95).div_ceil(100) - 1];
        let max = errors[errors.len() - 1];
        println!(
            "{period}: sunlight {:.2}–{:.2}%; {} comparisons against 1 min / 0.125°: p95 {p95:.3} pp, max {max:.3} pp",
            range.0 * 100.0,
            range.1 * 100.0,
            errors.len(),
        );
        if p95 >= 2.0 {
            return Err(format!("{period} calibration exceeded 2 percentage points at p95").into());
        }
    }
    Ok(())
}
