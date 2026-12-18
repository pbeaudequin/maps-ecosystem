use crate::cache::{Cache, DEM_PIXEL_M, DEM_SIZE, DEM_ZOOM};
use chrono::{DateTime, NaiveDate, Offset, TimeZone, Utc};
use chrono_tz::Europe::Paris;
use image::codecs::png::PngEncoder;
use image::imageops::{FilterType, crop_imm, resize};
use image::{ColorType, GenericImageView, GrayImage, ImageEncoder};
use std::error::Error;

pub const MAX_SHADOW_DISTANCE_M: f64 = 8_200.0;
pub const MAX_LATITUDE: f64 = 70.0;
const SHADOW_ALPHA: u8 = 147;

// Opacity samples from the selected “Bord plus net” curve, spaced 1/16 apart.
const SHADOW_OPACITY_CURVE: [f32; 11] = [
    0.0, 0.005, 0.015, 0.035, 0.14, 0.58, 0.70, 0.725, 0.735, 0.74, 0.74,
];

pub fn sun_position(day: NaiveDate, minute: i32, latitude: f64, longitude: f64) -> (f64, f64) {
    let local = day
        .and_hms_opt((minute / 60) as u32, (minute % 60) as u32, 0)
        .unwrap();
    let instant = match Paris.from_local_datetime(&local).earliest() {
        Some(value) => value.with_timezone(&Utc),
        None => {
            let midnight = day.and_hms_opt(0, 0, 0).unwrap();
            let offset = Paris
                .from_local_datetime(&midnight)
                .earliest()
                .unwrap()
                .offset()
                .fix()
                .local_minus_utc();
            (local - chrono::Duration::seconds(offset as i64)).and_utc()
        }
    };
    sun_position_utc(instant, latitude, longitude)
}

pub(crate) fn sun_position_utc(
    instant: DateTime<Utc>,
    latitude: f64,
    longitude: f64,
) -> (f64, f64) {
    let days = instant.timestamp() as f64 / 86_400.0 - 10_957.5;
    let anomaly = (357.528 + 0.9856003 * days).to_radians();
    let sun_longitude =
        (280.460 + 0.9856474 * days + 1.915 * anomaly.sin() + 0.020 * (2.0 * anomaly).sin())
            .rem_euclid(360.0)
            .to_radians();
    let tilt = (23.439 - 0.0000004 * days).to_radians();
    let right_ascension = (tilt.cos() * sun_longitude.sin()).atan2(sun_longitude.cos());
    let declination = (tilt.sin() * sun_longitude.sin()).asin();
    let hour_angle = (280.46061837 + 360.98564736629 * days + longitude)
        .rem_euclid(360.0)
        .to_radians()
        - right_ascension;
    let lat = latitude.to_radians();
    let east = -declination.cos() * hour_angle.sin();
    let north = declination.sin() * lat.cos() - declination.cos() * hour_angle.cos() * lat.sin();
    let up = declination.sin() * lat.sin() + declination.cos() * hour_angle.cos() * lat.cos();
    (east.atan2(north), up.clamp(-1.0, 1.0).asin().to_degrees())
}

pub(crate) fn terrain_window(
    x: i32,
    y: i32,
    zoom: i32,
    padding: usize,
    cache: &Cache,
) -> Result<(Vec<f32>, usize), Box<dyn Error + Send + Sync>> {
    let factor = 1_usize << (zoom - DEM_ZOOM);
    let core = DEM_SIZE / factor;
    let left = x as i64 * core as i64 - padding as i64;
    let top = y as i64 * core as i64 - padding as i64;
    let width = core + 2 * padding;
    let height = core + 2 * padding;
    let first_x = left.div_euclid(DEM_SIZE as i64);
    let last_x = (left + width as i64 - 1).div_euclid(DEM_SIZE as i64);
    let first_y = top.div_euclid(DEM_SIZE as i64);
    let last_y = (top + height as i64 - 1).div_euclid(DEM_SIZE as i64);
    let mut terrain = vec![0.0_f32; width * height];
    for source_y in first_y..=last_y {
        let dest_y = source_y * DEM_SIZE as i64 - top;
        let y0 = dest_y.max(0) as usize;
        let y1 = (dest_y + DEM_SIZE as i64).min(height as i64) as usize;
        for source_x in first_x..=last_x {
            let dem = cache.dem_tile(source_x as i32, source_y as i32)?;
            let dest_x = source_x * DEM_SIZE as i64 - left;
            let x0 = dest_x.max(0) as usize;
            let x1 = (dest_x + DEM_SIZE as i64).min(width as i64) as usize;
            for row in y0..y1 {
                let src = (row as i64 - dest_y) as usize * DEM_SIZE + (x0 as i64 - dest_x) as usize;
                let dst = row * width + x0;
                terrain[dst..dst + (x1 - x0)].copy_from_slice(&dem[src..src + (x1 - x0)]);
            }
        }
    }
    Ok((terrain, width))
}

pub fn tile_latitude(y: i32, zoom: i32) -> f64 {
    (std::f64::consts::PI * (1.0 - 2.0 * (y as f64 + 0.5) / (1_u64 << zoom) as f64))
        .sinh()
        .atan()
        .to_degrees()
}

pub fn tile_longitude(x: i32, zoom: i32) -> f64 {
    (x as f64 + 0.5) / (1_u64 << zoom) as f64 * 360.0 - 180.0
}

pub(crate) fn shadow_offsets(
    azimuth: f64,
    cos_latitude: f64,
) -> impl Iterator<Item = (isize, isize, f64)> {
    let sin_az = azimuth.sin();
    let minus_cos_az = -azimuth.cos();
    let steps = (MAX_SHADOW_DISTANCE_M / (DEM_PIXEL_M * cos_latitude)).ceil() as usize + 1;
    let mut previous = (0, 0);
    (1..=steps)
        .filter_map(move |step| {
            let dx = (step as f64 * sin_az).round() as isize;
            let dy = (step as f64 * minus_cos_az).round() as isize;
            if (dx, dy) == previous {
                return None;
            }
            previous = (dx, dy);
            Some((
                dx,
                dy,
                (dx as f64).hypot(dy as f64) * DEM_PIXEL_M * cos_latitude,
            ))
        })
        .take_while(|&(_, _, distance)| distance <= MAX_SHADOW_DISTANCE_M)
}

pub fn route_exposure(
    cache: &Cache,
    instant: DateTime<Utc>,
    lat: f64,
    lon: f64,
) -> Result<&'static str, Box<dyn Error + Send + Sync>> {
    let (azimuth, altitude) = sun_position_utc(instant, lat, lon);
    if altitude <= 0.0 {
        return Ok("night");
    }
    let cos_lat = lat.to_radians().cos();
    let size = DEM_SIZE as f64 * (1 << DEM_ZOOM) as f64;
    let x = ((lon + 180.0) / 360.0 * size).floor() as i32;
    let y =
        ((1.0 - lat.to_radians().tan().asinh() / std::f64::consts::PI) / 2.0 * size).floor() as i32;
    let dem_size = DEM_SIZE as i32;
    let sample = |x: i32, y: i32| {
        cache
            .dem_tile(x.div_euclid(dem_size), y.div_euclid(dem_size))
            .map(|tile| {
                tile[y.rem_euclid(dem_size) as usize * DEM_SIZE + x.rem_euclid(dem_size) as usize]
            })
    };
    let elevation = sample(x, y)?;
    let tangent = altitude.to_radians().tan();
    for (dx, dy, distance) in shadow_offsets(azimuth, cos_lat) {
        if sample(x + dx as i32, y + dy as i32)? - elevation > (distance * tangent) as f32 {
            return Ok("shade");
        }
    }
    Ok("sun")
}

pub fn render_shadow(
    x: i32,
    y: i32,
    zoom: i32,
    day: NaiveDate,
    minute: i32,
    cache: &Cache,
) -> Result<Vec<u8>, Box<dyn Error + Send + Sync>> {
    if !(12..=16).contains(&zoom)
        || minute < 0
        || minute >= 1440
        || minute % 5 != 0
        || x < 0
        || y < 0
        || x >= (1 << zoom)
        || y >= (1 << zoom)
    {
        return Err("invalid solar tile parameters".into());
    }
    let latitude = tile_latitude(y, zoom);
    let longitude = tile_longitude(x, zoom);
    if latitude.abs() > MAX_LATITUDE {
        return Err("solar calculation is limited to 70 degrees latitude".into());
    }
    let padding =
        (MAX_SHADOW_DISTANCE_M / (DEM_PIXEL_M * latitude.to_radians().cos())).ceil() as usize + 1;
    // Include one DEM sample on each side so interpolation crosses tile boundaries.
    let (terrain, width) = terrain_window(x, y, zoom, padding + 1, cache)?;
    let factor = 1_usize << (zoom - DEM_ZOOM);
    let mask_size = DEM_SIZE / factor + 2;
    let (azimuth, altitude) = sun_position(day, minute, latitude, longitude);
    let mut shadow = vec![0_u8; mask_size * mask_size];
    if altitude <= 0.0 {
        shadow.fill(SHADOW_ALPHA);
    } else {
        let tangent = altitude.to_radians().tan();
        for (dx, dy, distance) in shadow_offsets(azimuth, latitude.to_radians().cos()) {
            let threshold = (distance * tangent) as f32;
            let remote_col = (padding as isize + dx) as usize;
            for (row, shadow_row) in shadow.chunks_exact_mut(mask_size).enumerate() {
                let base_start = (padding + row) * width + padding;
                let remote_row = ((padding + row) as isize + dy) as usize;
                let remote_start = remote_row * width + remote_col;
                for (col, alpha) in shadow_row.iter_mut().enumerate() {
                    if *alpha == 0
                        && terrain[remote_start + col] - terrain[base_start + col] > threshold
                    {
                        *alpha = SHADOW_ALPHA;
                    }
                }
            }
            if shadow.iter().all(|value| *value != 0) {
                break;
            }
        }
    }
    let mask = GrayImage::from_raw(mask_size as u32, mask_size as u32, shadow).unwrap();
    let padded_size = (mask_size * factor) as u32;
    let scaled = resize(&mask, padded_size, padded_size, FilterType::Triangle);
    let size = DEM_SIZE as u32;
    let tile = crop_imm(&scaled, factor as u32, factor as u32, size, size);
    // Apply the steeper curve after interpolation to keep a soft but narrower edge.
    let opacity: [u8; SHADOW_ALPHA as usize + 1] = std::array::from_fn(|alpha| {
        let position = alpha as f32 * 16.0 / 255.0;
        let index = position as usize;
        let low = SHADOW_OPACITY_CURVE[index];
        let high = SHADOW_OPACITY_CURVE[index + 1];
        ((low + (high - low) * position.fract()) * 255.0).round() as u8
    });
    let mut rgba = Vec::with_capacity(DEM_SIZE * DEM_SIZE * 4);
    for (_, _, pixel) in tile.pixels() {
        rgba.extend_from_slice(&[37, 46, 75, opacity[pixel[0] as usize]]);
    }
    let mut png = Vec::new();
    PngEncoder::new(&mut png).write_image(
        &rgba,
        DEM_SIZE as u32,
        DEM_SIZE as u32,
        ColorType::Rgba8.into(),
    )?;
    Ok(png)
}

pub fn shadow_tile(
    x: i32,
    y: i32,
    zoom: i32,
    day: NaiveDate,
    minute: i32,
    cache: &Cache,
) -> Result<(Vec<u8>, bool), Box<dyn Error + Send + Sync>> {
    let day_text = day.format("%Y-%m-%d").to_string();
    match cache.read_output(zoom, x, y, &day_text, minute) {
        Ok(bytes) => return Ok((bytes, true)),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => (),
        Err(error) => return Err(error.into()),
    }
    let bytes = render_shadow(x, y, zoom, day, minute, cache)?;
    cache.write_output(zoom, x, y, &day_text, minute, &bytes)?;
    Ok((bytes, false))
}
