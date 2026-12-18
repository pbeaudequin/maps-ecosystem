use crate::cache::{Cache, DEM_PIXEL_M, DEM_SIZE, DEM_ZOOM, GridKey, TerrainGrid};
use crate::geonames::GeoNamesCatalog;
use crate::solar::{MAX_SHADOW_DISTANCE_M, sun_position};
use crate::summits::{self, LOCAL_SUMMITS, Landmark, LandmarkKind};
use chrono::NaiveDate;
use image::codecs::png::PngEncoder;
use image::{ColorType, ImageEncoder, Rgb, RgbImage, Rgba, RgbaImage};
use serde_json::{Value, json};
use std::collections::VecDeque;
use std::error::Error;
use std::sync::Arc;

const BEARINGS: usize = 720;
const EARTH_RADIUS_M: f64 = 6_371_008.8;
type TerrainError = Box<dyn Error + Send + Sync>;
type DemTile = Arc<Vec<f32>>;

const PANORAMA_WIDTH: usize = 1280;
const PANORAMA_HEIGHT: usize = 650;

#[derive(Clone, Debug, serde::Serialize)]
struct Peak {
    azimuth: f64,
    angle: f64,
    prominence: f64,
    distance_km: f64,
    elevation_m: f64,
}

fn round(value: f64, digits: i32) -> f64 {
    let scale = 10_f64.powi(digits);
    (value * scale).round_ties_even() / scale
}

fn validate_location(
    latitude: f64,
    longitude: f64,
    radius_km: i32,
) -> Result<(), Box<dyn Error + Send + Sync>> {
    if !latitude.is_finite()
        || !longitude.is_finite()
        || !(-85.0..=85.0).contains(&latitude)
        || !(-180.0..=180.0).contains(&longitude)
    {
        return Err("Coordinates are outside Terrarium coverage".into());
    }
    if ![20, 40, 80].contains(&radius_km) {
        return Err("Radius must be 20, 40, or 80 km".into());
    }
    Ok(())
}

fn terrarium_elevation(
    latitude: f64,
    longitude: f64,
    cache: &Cache,
) -> Result<f64, Box<dyn Error + Send + Sync>> {
    sample_elevation(latitude, longitude, |x, y| cache.dem_tile(x, y))
}

fn sample_elevation(
    latitude: f64,
    longitude: f64,
    mut tile_at: impl FnMut(i32, i32) -> Result<DemTile, TerrainError>,
) -> Result<f64, TerrainError> {
    let latitude = latitude.clamp(-85.05112878, 85.05112878);
    let world = 1_i32 << DEM_ZOOM;
    let xf = (longitude + 180.0) / 360.0 * world as f64;
    let yf =
        (1.0 - latitude.to_radians().tan().asinh() / std::f64::consts::PI) / 2.0 * world as f64;
    let side = DEM_SIZE as i32;
    let px = xf * side as f64 - 0.5;
    let py = (yf * side as f64 - 0.5).clamp(0.0, (world * side - 1) as f64);
    let ix = px.floor() as i32;
    let iy = py.floor() as i32;
    let tile_x = ix.div_euclid(side);
    let tile_y = iy.div_euclid(side);
    let x = ix.rem_euclid(side) as usize;
    let y = iy.rem_euclid(side) as usize;
    let tile = tile_at(tile_x, tile_y)?;
    let mut sample = |dx: usize, dy: usize| -> Result<f64, Box<dyn Error + Send + Sync>> {
        let sx = x + dx;
        let sy = y + dy;
        if sx < DEM_SIZE && sy < DEM_SIZE {
            return Ok(tile[sy * DEM_SIZE + sx] as f64);
        }
        let adjacent = tile_at(
            tile_x + (sx / DEM_SIZE) as i32,
            (tile_y + (sy / DEM_SIZE) as i32).min(world - 1),
        )?;
        let sy = if iy + dy as i32 >= world * side {
            DEM_SIZE - 1
        } else {
            sy % DEM_SIZE
        };
        Ok(adjacent[sy * DEM_SIZE + sx % DEM_SIZE] as f64)
    };
    let top = mix(sample(0, 0)?, sample(1, 0)?, px - px.floor());
    let bottom = mix(sample(0, 1)?, sample(1, 1)?, px - px.floor());
    Ok(mix(top, bottom, py - py.floor()))
}

fn mix(first: f64, second: f64, weight: f64) -> f64 {
    first + (second - first) * weight
}

fn get_grid(
    latitude: f64,
    longitude: f64,
    radius_km: i32,
    cache: &Cache,
) -> Result<Arc<TerrainGrid>, Box<dyn Error + Send + Sync>> {
    validate_location(latitude, longitude, radius_km)?;
    let key = GridKey(
        (latitude * 100_000.0).round() as i32,
        (longitude * 100_000.0).round() as i32,
        radius_km,
    );
    if let Some(grid) = cache.terrain_grid(key) {
        return Ok(grid);
    }
    let latitude = key.0 as f64 / 100_000.0;
    let longitude = key.1 as f64 / 100_000.0;
    let sample = |lat, lon| {
        let height = terrarium_elevation(lat, lon, cache)?;
        let sea = height <= 4.0
            && cache
                .ocean
                .as_ref()
                .is_some_and(|mask| mask.contains(lat, lon));
        Ok::<_, TerrainError>((if sea { 0.0 } else { height }, sea))
    };
    let (observer, _) = sample(latitude, longitude)?;
    let step_m = match radius_km {
        20 => 100,
        40 => 200,
        _ => 300,
    };
    let distance_count = radius_km as usize * 1000 / step_m;
    let distances: Vec<f64> = (1..=distance_count)
        .map(|index| (index * step_m) as f64)
        .collect();
    let bearings: Vec<f64> = (0..BEARINGS).map(|index| index as f64 * 0.5).collect();
    let mut terrain = vec![0.0_f32; BEARINGS * distance_count];
    let mut sea = vec![false; terrain.len()];
    let latitude_cosine = latitude.to_radians().cos().max(0.01);
    for (index, bearing) in bearings.iter().enumerate() {
        let angle = bearing.to_radians();
        for (distance_index, distance) in distances.iter().enumerate() {
            let north = angle.cos() * distance;
            let east = angle.sin() * distance;
            let point_lat = latitude + (north / EARTH_RADIUS_M).to_degrees();
            let point_lon = longitude + (east / (EARTH_RADIUS_M * latitude_cosine)).to_degrees();
            let cell = index * distance_count + distance_index;
            let (height, is_sea) = sample(point_lat, point_lon)?;
            terrain[cell] = height as f32;
            sea[cell] = is_sea;
        }
    }
    let grid = Arc::new(TerrainGrid {
        observer,
        bearings,
        distances,
        terrain,
        sea,
        step_m,
    });
    cache.store_terrain_grid(key, grid.clone());
    Ok(grid)
}

fn skyline(grid: &TerrainGrid, observer: f64) -> (Vec<f64>, Vec<usize>, Vec<Peak>) {
    let distances = &grid.distances;
    let mut horizon = vec![0.0; BEARINGS];
    let mut indices = vec![0; BEARINGS];
    let mut horizon_distance = vec![0.0; BEARINGS];
    let mut horizon_elevation = vec![0.0; BEARINGS];
    for bearing in 0..BEARINGS {
        let mut best_index = 0;
        let mut best_angle = f64::NEG_INFINITY;
        for (distance_index, distance) in distances.iter().enumerate() {
            let elevation = grid.terrain[bearing * distances.len() + distance_index] as f64;
            let angle = apparent_angle(elevation, observer, *distance);
            if angle > best_angle {
                best_angle = angle;
                best_index = distance_index;
            }
        }
        horizon[bearing] = best_angle;
        indices[bearing] = best_index;
        horizon_distance[bearing] = distances[best_index];
        horizon_elevation[bearing] = grid.terrain[bearing * distances.len() + best_index] as f64;
    }
    let mut peaks = Vec::new();
    for index in 0..BEARINGS {
        let altitude = horizon[index];
        let left = horizon[(index + BEARINGS - 2) % BEARINGS];
        let right = horizon[(index + 2) % BEARINGS];
        let left_min = (2..13)
            .map(|offset| horizon[(index + BEARINGS - offset) % BEARINGS])
            .fold(f64::INFINITY, f64::min);
        let right_min = (2..13)
            .map(|offset| horizon[(index + offset) % BEARINGS])
            .fold(f64::INFINITY, f64::min);
        let prominence = altitude - left_min.max(right_min);
        if altitude >= left && altitude > right && altitude > 0.15 && prominence >= 0.35 {
            peaks.push(Peak {
                azimuth: round(grid.bearings[index], 1),
                angle: round(altitude, 2),
                prominence: round(prominence, 2),
                distance_km: round(horizon_distance[index] / 1000.0, 1),
                elevation_m: round(horizon_elevation[index], 0),
            });
        }
    }
    peaks.sort_by(|a, b| b.angle.total_cmp(&a.angle));
    peaks.truncate(30);
    (horizon, indices, peaks)
}

pub fn panorama(
    latitude: f64,
    longitude: f64,
    radius_km: i32,
    height_m: Option<f64>,
    cache: &Cache,
    geonames: Option<&GeoNamesCatalog>,
) -> Result<Value, Box<dyn Error + Send + Sync>> {
    let grid = get_grid(latitude, longitude, radius_km, cache)?;
    let observer = grid.observer + height_m.unwrap_or(0.0);
    let (horizon, _, peaks) = skyline(&grid, observer);
    let mut result = json!({
        "observer_elevation_m": round(grid.observer, 0), "radius_km": radius_km,
        "step_m": grid.step_m, "bearings": grid.bearings.iter().map(|v| round(*v, 1)).collect::<Vec<_>>(),
        "horizon": horizon.iter().map(|v| round(*v, 2)).collect::<Vec<_>>(), "peaks": peaks,
    });
    if let Some(height) = height_m {
        result["viewpoint_elevation_m"] = json!(round(observer, 0));
        result["height_m"] = json!(height);
        result["ridges"] = json!(ridge_profiles(&grid, observer));
        result["ocean"] = if grid.sea.iter().any(|&value| value) {
            json!(visible_bands(&grid, observer, |cell, _, _, _| grid.sea[cell]))
        } else {
            json!([])
        };
        let local_region =
            (45.48..=46.36).contains(&latitude) && (6.32..=7.27).contains(&longitude);
        let catalog = match geonames {
            Some(catalog) => catalog.nearby(latitude, longitude, radius_km),
            None => LOCAL_SUMMITS.iter().collect(),
        };
        let (summits, nearby) =
            visible_landmarks(catalog, latitude, longitude, &grid, observer, cache);
        result["named_peaks"] = json!(summits);
        result["points_of_interest"] = json!(nearby);
        result["peak_catalog_available"] = json!(geonames.is_some() || local_region);
        result["peak_source"] = json!(if geonames.is_some() {
            "geonames"
        } else {
            "openstreetmap"
        });
    }
    Ok(result)
}

fn apparent_angle(elevation: f64, observer: f64, distance: f64) -> f64 {
    let curvature = distance * distance / (2.0 * EARTH_RADIUS_M);
    ((elevation - observer - curvature) / distance)
        .atan()
        .to_degrees()
}

fn ridge_profiles(grid: &TerrainGrid, observer: f64) -> Vec<Vec<f64>> {
    let count = grid.distances.len();
    let mut start = 0;
    [750.0, 2_000.0, 5_000.0, 12_000.0, 30_000.0, f64::INFINITY]
        .into_iter()
        .filter_map(|limit| {
            let end = grid
                .distances
                .partition_point(|distance| *distance <= limit);
            if start == end {
                return None;
            }
            let ridge = grid
                .terrain
                .chunks_exact(count)
                .map(|samples| {
                    let angle = samples[start..end]
                        .iter()
                        .zip(&grid.distances[start..end])
                        .map(|(elevation, distance)| {
                            apparent_angle(*elevation as f64, observer, *distance)
                        })
                        .fold(f64::NEG_INFINITY, f64::max);
                    round(angle, 2)
                })
                .collect();
            start = end;
            Some(ridge)
        })
        .collect()
}

pub fn panorama_summits(
    latitude: f64,
    longitude: f64,
    radius: i32,
    height: f64,
    cache: &Cache,
) -> Result<Value, Box<dyn Error + Send + Sync>> {
    let grid = get_grid(latitude, longitude, radius, cache)?;
    let catalog = summits::catalog(latitude, longitude, radius, &cache.root)
        .ok_or("summit catalog unavailable")?;
    Ok(
        json!({"named_peaks": visible_landmarks(catalog.iter(), latitude, longitude, &grid, grid.observer + height, cache).0}),
    )
}

fn visible_landmarks<'a>(
    catalog: impl IntoIterator<Item = &'a Landmark>,
    latitude: f64,
    longitude: f64,
    grid: &TerrainGrid,
    observer: f64,
    cache: &Cache,
) -> (Vec<Value>, Vec<Value>) {
    let max_distance = grid.distances.last().copied().unwrap_or_default();
    let latitude_cosine = latitude.to_radians().cos();
    let resolution = DEM_PIXEL_M * latitude_cosine;
    let mut tiles: VecDeque<((i32, i32), DemTile)> = VecDeque::new();
    let mut elevation_at = |north: f64, east: f64| {
        let lat = latitude + (north / EARTH_RADIUS_M).to_degrees();
        let lon = longitude + (east / (EARTH_RADIUS_M * latitude_cosine)).to_degrees();
        sample_elevation(lat, lon, |x, y| {
            let key = (x, y);
            if let Some((_, tile)) = tiles.iter().find(|(cached, _)| *cached == key) {
                return Ok(tile.clone());
            }
            let tile = cache.dem_tile(x, y)?;
            tiles.push_back((key, tile.clone()));
            if tiles.len() > 16 {
                tiles.pop_front();
            }
            Ok(tile)
        })
        .ok()
    };
    let mut peaks = Vec::new();
    let mut nearby = Vec::new();
    for place in catalog {
        let dlat = (place.lat - latitude).to_radians();
        let dlon = ((place.lon - longitude + 180.0).rem_euclid(360.0) - 180.0).to_radians();
        let north = dlat * EARTH_RADIUS_M;
        let east = dlon * EARTH_RADIUS_M * latitude_cosine;
        let distance = north.hypot(east);
        let is_summit = place.kind == LandmarkKind::Summit;
        let limit = if is_summit {
            max_distance
        } else {
            max_distance.min(15_000.0)
        };
        if distance < 100.0 || distance > limit {
            continue;
        }
        let terrain_point = if is_summit {
            // Use the crest for the marker while keeping the published height
            // and horizontal distance of the catalog point for the label.
            summit_position(north, east, resolution, &mut elevation_at)
        } else {
            elevation_at(north, east).map(|height| (north, east, height))
        };
        let Some((north, east, terrain_elevation)) = terrain_point else {
            continue;
        };
        let ray_distance = north.hypot(east);
        if ray_distance < 100.0 || ray_distance > limit {
            continue;
        }
        let along_ray = |sample| {
            let ratio = sample / ray_distance;
            elevation_at(ratio * north, ratio * east)
        };
        let angle = if is_summit {
            visible_summit(ray_distance, max_distance, resolution, observer, along_ray)
                .map(|(_, angle)| angle)
        } else {
            let angle = apparent_angle(terrain_elevation + 2.0, observer, ray_distance);
            foreground_clear(ray_distance, resolution, observer, angle, along_ray).then_some(angle)
        };
        let Some(angle) = angle else {
            continue;
        };
        let azimuth = east.atan2(north).to_degrees().rem_euclid(360.0);
        let elevation = place.elevation.unwrap_or(terrain_elevation);
        let haversine = (dlat / 2.0).sin().powi(2)
            + latitude_cosine * place.lat.to_radians().cos() * (dlon / 2.0).sin().powi(2);
        let distance_km = 2.0 * EARTH_RADIUS_M / 1000.0 * haversine.clamp(0.0, 1.0).sqrt().asin();
        let item = json!({
            "name": place.name, "kind": place.kind, "lat": round(place.lat, 6), "lon": round(place.lon, 6),
            "azimuth": round(azimuth, 3),
            "angle": round(angle, 3), "distance_km": round(distance_km, 2), "elevation_m": round(elevation, 0),
        });
        if is_summit {
            peaks.push((elevation, item));
        } else {
            nearby.push((distance_km, item));
        }
    }
    peaks.sort_by(|a, b| b.0.total_cmp(&a.0));
    nearby.sort_by(|a, b| a.0.total_cmp(&b.0));
    (
        peaks.into_iter().map(|(_, item)| item).collect(),
        nearby.into_iter().map(|(_, item)| item).collect(),
    )
}

fn summit_position(
    north: f64,
    east: f64,
    resolution: f64,
    mut elevation_at: impl FnMut(f64, f64) -> Option<f64>,
) -> Option<(f64, f64, f64)> {
    let mut best = (north, east, elevation_at(north, east)?);
    // A named peak can be reported at the edge of a DEM pixel. Look within
    // one pixel of its coordinates for the actual crest.
    for index in 0..8 {
        let (dy, dx) = (index as f64 * std::f64::consts::FRAC_PI_4).sin_cos();
        let y = north + dy * resolution;
        let x = east + dx * resolution;
        if let Some(altitude) = elevation_at(y, x).filter(|height| *height > best.2) {
            best = (y, x, altitude);
        }
    }
    Some(best)
}

fn visible_summit(
    distance: f64,
    max_distance: f64,
    resolution: f64,
    observer: f64,
    mut elevation_at: impl FnMut(f64) -> Option<f64>,
) -> Option<(f64, f64)> {
    // The topographic crest can precede the catalog point on the same spur,
    // especially for a sharp summit averaged into the DEM. Locate that crest
    // locally, then check the entire foreground independently.
    let footprint = (resolution * 8.0).clamp(125.0, 225.0).min(distance * 0.24);
    let start = distance - footprint;
    let end = (distance + footprint).min(max_distance);
    let steps = ((end - start) / resolution).ceil() as usize;
    let crest = (0..=steps)
        .filter_map(|index| {
            let sample = mix(start, end, index as f64 / steps as f64);
            elevation_at(sample).map(|height| (sample, apparent_angle(height, observer, sample)))
        })
        .max_by(|a, b| a.1.total_cmp(&b.1))?;

    foreground_clear(start, resolution, observer, crest.1, elevation_at).then_some(crest)
}

fn foreground_clear(
    distance: f64,
    resolution: f64,
    observer: f64,
    angle: f64,
    mut elevation_at: impl FnMut(f64) -> Option<f64>,
) -> bool {
    let count = (distance / resolution).ceil() as usize;
    (1..count).all(|index| {
        let sample = index as f64 * distance / count as f64;
        elevation_at(sample)
            .is_some_and(|height| apparent_angle(height - 0.75, observer, sample) <= angle)
    })
}

pub fn panorama_shadows(
    latitude: f64,
    longitude: f64,
    radius: i32,
    height: f64,
    day: NaiveDate,
    minute: i32,
    cache: &Cache,
) -> Result<Value, Box<dyn Error + Send + Sync>> {
    let grid = get_grid(latitude, longitude, radius, cache)?;
    let (azimuth, altitude) = sun_position(day, minute, latitude, longitude);
    let observer = grid.observer + height;
    Ok(json!({"shadows": shadow_profiles(&grid, observer, azimuth, altitude)}))
}

fn grid_elevation(grid: &TerrainGrid, north: f64, east: f64) -> Option<f64> {
    let radial = north.hypot(east) / grid.step_m as f64;
    let count = grid.distances.len();
    if radial > count as f64 {
        return None;
    }
    let ray = east.atan2(north).to_degrees().rem_euclid(360.0) * 2.0;
    let left = ray.floor() as usize % BEARINGS;
    let right = (left + 1) % BEARINGS;
    let sample = |distance: usize| {
        if distance == 0 {
            return grid.observer;
        }
        let index = distance.min(count) - 1;
        mix(
            grid.terrain[left * count + index] as f64,
            grid.terrain[right * count + index] as f64,
            ray.fract(),
        )
    };
    let previous = radial.floor() as usize;
    Some(mix(sample(previous), sample(previous + 1), radial.fract()))
}

fn shadow_profiles(
    grid: &TerrainGrid,
    observer: f64,
    azimuth: f64,
    altitude: f64,
) -> Vec<Vec<[f64; 2]>> {
    let step = (grid.step_m as f64 / 2.0).max(85.0);
    let rise = altitude.to_radians().tan();
    let (sun_east, sun_north) = azimuth.sin_cos();
    let shadowed = |north: f64, east: f64, elevation: f64| {
        if altitude <= 0.0 {
            return true;
        }
        let mut distance = step;
        while distance <= MAX_SHADOW_DISTANCE_M {
            let Some(remote) = grid_elevation(
                grid,
                north + distance * sun_north,
                east + distance * sun_east,
            ) else {
                break;
            };
            let curvature = distance * distance / (2.0 * EARTH_RADIUS_M);
            if remote > elevation + distance * rise + curvature + 1.0 {
                return true;
            }
            distance += step;
        }
        false
    };
    visible_bands(grid, observer, |_, north, east, elevation| {
        shadowed(north, east, elevation)
    })
}

fn visible_bands(
    grid: &TerrainGrid,
    observer: f64,
    mut paint: impl FnMut(usize, f64, f64, f64) -> bool,
) -> Vec<Vec<[f64; 2]>> {
    grid.terrain
        .chunks_exact(grid.distances.len())
        .enumerate()
        .map(|(index, samples)| {
            let (east, north) = grid.bearings[index].to_radians().sin_cos();
            let mut skyline = -90.0;
            let mut bands: Vec<[f64; 2]> = Vec::new();
            // Only samples rising above nearer terrain can color visible slopes.
            for (sample, (&elevation, &distance)) in samples.iter().zip(&grid.distances).enumerate()
            {
                let angle = apparent_angle(elevation as f64, observer, distance);
                if angle <= skyline {
                    continue;
                }
                let bottom = round(skyline, 2);
                let top = round(angle, 2);
                if top > bottom
                    && paint(
                        index * grid.distances.len() + sample,
                        distance * north,
                        distance * east,
                        elevation as f64,
                    )
                {
                    if let Some(last) = bands.last_mut().filter(|last| last[1] == bottom) {
                        last[1] = top;
                    } else {
                        bands.push([bottom, top]);
                    }
                }
                skyline = angle;
            }
            bands
        })
        .collect()
}

pub fn solar_path(
    day: NaiveDate,
    selected_minute: i32,
    latitude: f64,
    longitude: f64,
    horizon: &[f64],
) -> Value {
    let path: Vec<Value> = (0..=1440).step_by(5).map(|minute| {
        let (azimuth, altitude) = sun_position(day, minute % 1440, latitude, longitude);
        json!({"minute":minute,"azimuth":round(azimuth.to_degrees().rem_euclid(360.0),2),"altitude":round(altitude,2)})
    }).collect();
    let (azimuth, altitude) = sun_position(day, selected_minute, latitude, longitude);
    let azimuth_degrees = azimuth.to_degrees().rem_euclid(360.0);
    let horizon_index = (azimuth_degrees * 2.0).round() as usize % horizon.len();
    json!({"solar_path":path,"sun":{"azimuth":round(azimuth_degrees,2),"altitude":round(altitude,2),"visible":altitude > horizon[horizon_index]}})
}

#[derive(Clone, Copy)]
struct Point {
    x: f64,
    y: f64,
    z: f64,
}

pub fn render_panorama(
    latitude: f64,
    longitude: f64,
    radius_km: i32,
    heading: f64,
    day: NaiveDate,
    selected_minute: i32,
    cache: &Cache,
) -> Result<(Vec<u8>, Value), Box<dyn Error + Send + Sync>> {
    let grid = get_grid(latitude, longitude, radius_km, cache)?;
    let (horizon, _, peaks) = skyline(&grid, grid.observer);
    let width = PANORAMA_WIDTH;
    let height = PANORAMA_HEIGHT;
    let fov: f64 = 110.0;
    let focal = width as f64 / (2.0 * (fov / 2.0).to_radians().tan());
    let camera_pitch = 7_f64.to_radians();
    let center_x = width as f64 / 2.0;
    let horizon_y = (height as f64 * 0.84) as f64;
    let delta: Vec<f64> = grid
        .bearings
        .iter()
        .map(|bearing| (bearing - heading + 180.0).rem_euclid(360.0) - 180.0)
        .collect();
    let mut visible_rows: Vec<usize> = (0..BEARINGS)
        .filter(|index| delta[*index].abs() <= fov / 2.0 + 0.5)
        .collect();
    visible_rows.sort_by(|a, b| delta[*a].total_cmp(&delta[*b]));
    let render_rows = visible_rows.clone();
    let render_rings: Vec<usize> = (0..grid.distances.len()).collect();
    let render_distances: Vec<f64> = render_rings
        .iter()
        .map(|index| grid.distances[*index])
        .collect();
    let mut projected = vec![
        Point {
            x: 0.0,
            y: 0.0,
            z: 0.0
        };
        render_rows.len() * render_rings.len()
    ];
    for (row_pos, row) in render_rows.iter().enumerate() {
        let angle = delta[*row].to_radians();
        for (ring_pos, ring) in render_rings.iter().enumerate() {
            let distance = grid.distances[*ring];
            let forward = distance * angle.cos();
            let lateral = distance * angle.sin();
            let elevation = grid.terrain[*row * grid.distances.len() + *ring] as f64
                - grid.observer
                - distance * distance / (2.0 * EARTH_RADIUS_M)
                - 1.7;
            let screen_x = center_x + focal * lateral / forward;
            let screen_y = horizon_y - focal * ((elevation).atan2(forward) - camera_pitch).tan();
            projected[row_pos * render_rings.len() + ring_pos] = Point {
                x: screen_x,
                y: screen_y,
                z: forward,
            };
        }
    }
    let mut image = RgbImage::from_pixel(width as u32, height as u32, Rgb([239, 242, 242]));
    for y in 0..horizon_y as usize {
        let blend = y as f64 / horizon_y.max(1.0);
        let color = Rgb([
            (218.0 + 31.0 * blend) as u8,
            (231.0 + 23.0 * blend) as u8,
            (238.0 + 16.0 * blend) as u8,
        ]);
        for x in 0..width {
            image.put_pixel(x as u32, y as u32, color);
        }
    }
    // Azimuth guides use the same 15-degree cadence and smoothed skyline as Horizon.
    let mut display_horizon = vec![0.0; BEARINGS];
    for (index, value) in display_horizon.iter_mut().enumerate() {
        *value = (-2_i32..=2)
            .map(|offset| {
                let weight = match offset.abs() {
                    0 => 3.0,
                    1 => 2.0,
                    _ => 1.0,
                };
                horizon[(index as i32 + offset).rem_euclid(BEARINGS as i32) as usize] * weight
            })
            .sum::<f64>()
            / 9.0;
    }
    let first_azimuth = ((heading - fov / 2.0) / 15.0).ceil() as i32 * 15;
    let last_azimuth = ((heading + fov / 2.0) / 15.0).floor() as i32 * 15;
    for marked in (first_azimuth..=last_azimuth).step_by(15) {
        let bearing = (marked as f64).rem_euclid(360.0);
        let offset = (bearing - heading + 180.0).rem_euclid(360.0) - 180.0;
        let x = center_x + focal * offset.to_radians().tan();
        let index = (bearing * 2.0).round() as usize % BEARINGS;
        let end_y = horizon_y - focal * (display_horizon[index].to_radians() - camera_pitch).tan();
        draw_line(
            &mut image,
            (x, 24.0),
            (x, end_y.max(24.0)),
            Rgb([83, 89, 90]),
            1,
        );
        let label_x = (x.round() as i32 - 12).clamp(3, width as i32 - 35);
        draw_bitmap_text(
            &mut image,
            &format!("{:03}°", bearing.round() as i32 % 360),
            label_x,
            7,
            (47, 53, 54),
            1,
        );
    }
    // Draw the visible sun path before terrain facets, matching the Python renderer's layering.
    let mut path_points = Vec::new();
    for minute in (0..=1440).step_by(5) {
        let (sun_azimuth, sun_altitude) = sun_position(day, minute % 1440, latitude, longitude);
        let azimuth = sun_azimuth.to_degrees().rem_euclid(360.0);
        let offset = (azimuth - heading + 180.0).rem_euclid(360.0) - 180.0;
        let h_index = (azimuth * 2.0).round() as usize % BEARINGS;
        if offset.abs() <= fov / 2.0 && sun_altitude > horizon[h_index] && sun_altitude > -2.0 {
            let px = center_x + focal * offset.to_radians().tan();
            let py = horizon_y - focal * (sun_altitude.to_radians() - camera_pitch).tan();
            path_points.push(Some((px, py)));
        } else {
            path_points.push(None);
        }
    }
    let orange = Rgb([239, 133, 28]);
    for window in path_points.windows(2) {
        if let [Some(a), Some(b)] = window {
            draw_line(&mut image, *a, *b, orange, 3);
        }
    }
    let (sun_azimuth, sun_altitude) = sun_position(day, selected_minute, latitude, longitude);
    let sun_azimuth = sun_azimuth.to_degrees().rem_euclid(360.0);
    let sun_offset = (sun_azimuth - heading + 180.0).rem_euclid(360.0) - 180.0;
    let sun_index = (sun_azimuth * 2.0).round() as usize % BEARINGS;
    let sun_visible = sun_altitude > horizon[sun_index];
    if sun_offset.abs() <= fov / 2.0 && sun_visible {
        let x = center_x + focal * sun_offset.to_radians().tan();
        let y = horizon_y - focal * (sun_altitude.to_radians() - camera_pitch).tan();
        draw_circle(
            &mut image,
            x.round() as i32,
            y.round() as i32,
            14,
            Rgb([255, 205, 38]),
            Rgb([255, 248, 180]),
            4,
        );
    }
    for ring_pos in (0..render_rings.len().saturating_sub(1)).rev() {
        for row_pos in 0..render_rows.len().saturating_sub(1) {
            let a = projected[row_pos * render_rings.len() + ring_pos];
            let b = projected[(row_pos + 1) * render_rings.len() + ring_pos];
            let c = projected[row_pos * render_rings.len() + ring_pos + 1];
            let d = projected[(row_pos + 1) * render_rings.len() + ring_pos + 1];
            if a.z.min(b.z).min(c.z).min(d.z) <= 20.0 {
                continue;
            }
            let ring = render_rings[ring_pos];
            let next_ring = render_rings[ring_pos + 1];
            let row = render_rows[row_pos];
            let next_row = render_rows[row_pos + 1];
            let ha = grid.terrain[row * grid.distances.len() + ring] as f64;
            let hb = grid.terrain[next_row * grid.distances.len() + ring] as f64;
            let hc = grid.terrain[row * grid.distances.len() + next_ring] as f64;
            let bearing_step = (delta[next_row] - delta[row]).abs().to_radians();
            let cross_distance =
                (render_distances[ring_pos] * bearing_step).max(grid.step_m as f64);
            let radial_distance = (render_distances[ring_pos + 1] - render_distances[ring_pos])
                .max(grid.step_m as f64);
            let cross_slope = (hb - ha) / cross_distance;
            let radial_slope = (hc - ha) / radial_distance;
            let illumination = 70.0 * (0.6 * cross_slope - 0.4 * radial_slope);
            let depth = render_distances[ring_pos] / (radius_km as f64 * 1000.0);
            let shade = (214.0 - depth * 28.0 + illumination).clamp(112.0, 238.0) as u8;
            let fill = Rgb([shade, shade, shade.saturating_add(2)]);
            draw_triangle(&mut image, a, b, c, fill);
            draw_triangle(&mut image, b, c, d, fill);
        }
    }
    let mut skyline_line = Vec::new();
    for row in &visible_rows {
        let x = center_x + focal * delta[*row].to_radians().tan();
        let y = horizon_y - focal * (display_horizon[*row].to_radians() - camera_pitch).tan();
        skyline_line.push(((x * 2.0).round() as i32, (y * 2.0).round() as i32));
    }
    if skyline_line.len() > 1 {
        let mut line_layer =
            RgbaImage::from_pixel(width as u32 * 2, height as u32 * 2, Rgba([0, 0, 0, 0]));
        for pair in skyline_line.windows(2) {
            draw_line_rgba(
                &mut line_layer,
                pair[0],
                pair[1],
                Rgba([22, 25, 26, 255]),
                4,
            );
        }
        let resized = image::imageops::resize(
            &line_layer,
            width as u32,
            height as u32,
            image::imageops::FilterType::Lanczos3,
        );
        for (x, y, over) in resized.enumerate_pixels() {
            let alpha = over[3] as f32 / 255.0;
            if alpha > 0.0 {
                let under = image.get_pixel(x, y);
                image.put_pixel(
                    x,
                    y,
                    Rgb([
                        (under[0] as f32 * (1.0 - alpha) + over[0] as f32 * alpha).round() as u8,
                        (under[1] as f32 * (1.0 - alpha) + over[1] as f32 * alpha).round() as u8,
                        (under[2] as f32 * (1.0 - alpha) + over[2] as f32 * alpha).round() as u8,
                    ]),
                );
            }
        }
    }
    for (index, peak) in peaks.iter().take(12).enumerate() {
        let offset = (peak.azimuth - heading + 180.0).rem_euclid(360.0) - 180.0;
        if offset.abs() > fov / 2.0 {
            continue;
        }
        let x = center_x + focal * offset.to_radians().tan();
        let y = horizon_y - focal * (peak.angle.to_radians() - camera_pitch).tan();
        if !(4.0..(width as f64 - 4.0)).contains(&x) {
            continue;
        }
        let label_y = 26 + index as i32 * 18;
        draw_line(
            &mut image,
            (x, label_y as f64 + 20.0),
            (x, (label_y as f64 + 24.0).max(y)),
            Rgb([36, 41, 44]),
            1,
        );
        draw_bitmap_text(
            &mut image,
            format!("{} m", peak.elevation_m as i32).as_str(),
            x.round() as i32 + 4,
            label_y,
            (23, 28, 30),
            1,
        );
    }
    draw_rect(
        &mut image,
        width as i32 - 100,
        20,
        width as i32 - 20,
        76,
        Rgb([250, 252, 252]),
        Rgb([180, 190, 192]),
    );
    let directions = ["N", "NE", "E", "SE", "S", "SO", "O", "NO"];
    let compass = format!(
        "{} {:03.0}",
        directions[((heading / 45.0).round() as usize) % 8],
        heading.rem_euclid(360.0)
    );
    draw_bitmap_text(&mut image, &compass, width as i32 - 82, 39, (28, 45, 50), 2);
    let mut png = Vec::new();
    PngEncoder::new(&mut png).write_image(
        image.as_raw(),
        width as u32,
        height as u32,
        ColorType::Rgb8.into(),
    )?;
    let metadata = json!({"observer_elevation_m":round(grid.observer,0),"peaks":peaks,
        "sun_visible":sun_visible,"sun_altitude":round(sun_altitude,1),"sun_azimuth":round(sun_azimuth,1)});
    Ok((png, metadata))
}

fn draw_line_rgba(
    image: &mut RgbaImage,
    from: (i32, i32),
    to: (i32, i32),
    color: Rgba<u8>,
    thickness: i32,
) {
    let (mut x0, mut y0) = from;
    let (x1, y1) = to;
    let dx = (x1 - x0).abs();
    let sx = if x0 < x1 { 1 } else { -1 };
    let dy = -(y1 - y0).abs();
    let sy = if y0 < y1 { 1 } else { -1 };
    let mut error = dx + dy;
    loop {
        for oy in -thickness / 2..=thickness / 2 {
            for ox in -thickness / 2..=thickness / 2 {
                let x = x0 + ox;
                let y = y0 + oy;
                if x >= 0 && y >= 0 && x < image.width() as i32 && y < image.height() as i32 {
                    image.put_pixel(x as u32, y as u32, color);
                }
            }
        }
        if x0 == x1 && y0 == y1 {
            break;
        }
        let twice = 2 * error;
        if twice >= dy {
            error += dy;
            x0 += sx;
        }
        if twice <= dx {
            error += dx;
            y0 += sy;
        }
    }
}

fn draw_line(
    image: &mut RgbImage,
    from: (f64, f64),
    to: (f64, f64),
    color: Rgb<u8>,
    thickness: i32,
) {
    let (mut x0, mut y0) = (from.0.round() as i32, from.1.round() as i32);
    let (x1, y1) = (to.0.round() as i32, to.1.round() as i32);
    let dx = (x1 - x0).abs();
    let sx = if x0 < x1 { 1 } else { -1 };
    let dy = -(y1 - y0).abs();
    let sy = if y0 < y1 { 1 } else { -1 };
    let mut error = dx + dy;
    loop {
        for oy in -thickness / 2..=thickness / 2 {
            for ox in -thickness / 2..=thickness / 2 {
                let x = x0 + ox;
                let y = y0 + oy;
                if x >= 0 && y >= 0 && x < image.width() as i32 && y < image.height() as i32 {
                    image.put_pixel(x as u32, y as u32, color);
                }
            }
        }
        if x0 == x1 && y0 == y1 {
            break;
        }
        let twice = 2 * error;
        if twice >= dy {
            error += dy;
            x0 += sx;
        }
        if twice <= dx {
            error += dx;
            y0 += sy;
        }
    }
}

fn draw_circle(
    image: &mut RgbImage,
    cx: i32,
    cy: i32,
    radius: i32,
    fill: Rgb<u8>,
    outline: Rgb<u8>,
    width: i32,
) {
    for y in (cy - radius - width).max(0)..=(cy + radius + width).min(image.height() as i32 - 1) {
        for x in (cx - radius - width).max(0)..=(cx + radius + width).min(image.width() as i32 - 1)
        {
            let distance = ((x - cx) * (x - cx) + (y - cy) * (y - cy)) as f64;
            if distance <= (radius * radius) as f64 {
                image.put_pixel(x as u32, y as u32, fill);
            } else if distance <= ((radius + width) * (radius + width)) as f64 {
                image.put_pixel(x as u32, y as u32, outline);
            }
        }
    }
}

fn draw_rect(
    image: &mut RgbImage,
    x0: i32,
    y0: i32,
    x1: i32,
    y1: i32,
    fill: Rgb<u8>,
    outline: Rgb<u8>,
) {
    for y in y0.max(0)..y1.min(image.height() as i32) {
        for x in x0.max(0)..x1.min(image.width() as i32) {
            let border = x - x0 < 2 || x1 - x <= 2 || y - y0 < 2 || y1 - y <= 2;
            image.put_pixel(x as u32, y as u32, if border { outline } else { fill });
        }
    }
}

fn draw_triangle(image: &mut RgbImage, a: Point, b: Point, c: Point, color: Rgb<u8>) {
    let min_x = a.x.min(b.x).min(c.x).floor().max(0.0) as i32;
    let max_x = a.x.max(b.x).max(c.x).ceil().min(image.width() as f64 - 1.0) as i32;
    let min_y = a.y.min(b.y).min(c.y).floor().max(0.0) as i32;
    let max_y =
        a.y.max(b.y)
            .max(c.y)
            .ceil()
            .min(image.height() as f64 - 1.0) as i32;
    let edge = |p: (f64, f64), q: (f64, f64), x: f64, y: f64| {
        (x - p.0) * (q.1 - p.1) - (y - p.1) * (q.0 - p.0)
    };
    let area = edge((a.x, a.y), (b.x, b.y), c.x, c.y);
    if area.abs() < 0.001 {
        return;
    }
    for y in min_y..=max_y {
        for x in min_x..=max_x {
            let px = x as f64 + 0.5;
            let py = y as f64 + 0.5;
            let e0 = edge((a.x, a.y), (b.x, b.y), px, py);
            let e1 = edge((b.x, b.y), (c.x, c.y), px, py);
            let e2 = edge((c.x, c.y), (a.x, a.y), px, py);
            if (e0 >= 0.0 && e1 >= 0.0 && e2 >= 0.0) || (e0 <= 0.0 && e1 <= 0.0 && e2 <= 0.0) {
                image.put_pixel(x as u32, y as u32, color);
            }
        }
    }
}

fn glyph(ch: char) -> [u8; 7] {
    match ch.to_ascii_uppercase() {
        '0' => [14, 17, 19, 21, 25, 17, 14],
        '1' => [4, 12, 4, 4, 4, 4, 14],
        '2' => [14, 17, 1, 2, 4, 8, 31],
        '3' => [30, 1, 1, 14, 1, 1, 30],
        '4' => [2, 6, 10, 18, 31, 2, 2],
        '5' => [31, 16, 16, 30, 1, 1, 30],
        '6' => [14, 16, 16, 30, 17, 17, 14],
        '7' => [31, 1, 2, 4, 8, 8, 8],
        '8' => [14, 17, 17, 14, 17, 17, 14],
        '9' => [14, 17, 17, 15, 1, 1, 14],
        'M' => [17, 27, 21, 21, 17, 17, 17],
        'N' => [17, 25, 25, 21, 19, 19, 17],
        'S' => [15, 16, 16, 14, 1, 1, 30],
        'E' => [31, 16, 16, 30, 16, 16, 31],
        'O' => [14, 17, 17, 17, 17, 17, 14],
        'W' => [17, 17, 17, 21, 21, 21, 10],
        ' ' => [0; 7],
        _ => [0; 7],
    }
}

fn draw_bitmap_text(
    image: &mut RgbImage,
    text: &str,
    x: i32,
    y: i32,
    color: (u8, u8, u8),
    scale: i32,
) {
    let color = Rgb([color.0, color.1, color.2]);
    let mut cursor = x;
    for ch in text.chars() {
        let bits = glyph(ch);
        for (row, mask) in bits.iter().enumerate() {
            for col in 0..5 {
                if mask & (1 << (4 - col)) != 0 {
                    for sy in 0..scale {
                        for sx in 0..scale {
                            let px = cursor + col * scale + sx;
                            let py = y + row as i32 * scale + sy;
                            if px >= 0
                                && py >= 0
                                && px < image.width() as i32
                                && py < image.height() as i32
                            {
                                image.put_pixel(px as u32, py as u32, color);
                            }
                        }
                    }
                }
            }
        }
        cursor += 6 * scale;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn marine_bands_stop_at_foreground_land() {
        let mut grid = TerrainGrid {
            observer: 10.0,
            bearings: vec![0.0],
            distances: vec![100.0, 200.0, 300.0],
            terrain: vec![50.0, 0.0, 0.0],
            sea: vec![false, true, true],
            step_m: 100,
        };
        let draw = |grid: &TerrainGrid| visible_bands(grid, 10.0, |cell, _, _, _| grid.sea[cell]);
        assert!(draw(&grid)[0].is_empty());
        grid.terrain[0] = 0.0;
        assert!(!draw(&grid)[0].is_empty());
    }

    #[test]
    fn ridge_casts_a_shadow_only_when_foreground_is_behind_it() {
        let grid = TerrainGrid {
            observer: 100.0,
            bearings: (0..BEARINGS).map(|index| index as f64 / 2.0).collect(),
            distances: vec![100.0, 200.0, 300.0, 400.0],
            terrain: (0..BEARINGS)
                .flat_map(|index| {
                    let ridge = if !(40..680).contains(&index) {
                        300.0
                    } else {
                        100.0
                    };
                    [100.0, 100.0, ridge, 100.0]
                })
                .collect(),
            sea: Vec::new(),
            step_m: 100,
        };
        let north = shadow_profiles(&grid, 120.0, 0.0, 12.0);
        let south = shadow_profiles(&grid, 120.0, std::f64::consts::PI, 12.0);
        let night = shadow_profiles(&grid, 120.0, 0.0, -5.0);
        assert_eq!(north[0].first().unwrap()[0], -90.0);
        assert!(south[0].is_empty());
        assert_eq!(night[0], vec![[-90.0, 30.96]]);
    }

    #[test]
    fn raised_viewpoint_reveals_a_summit_behind_a_near_ridge() {
        let summit_distance = 400.0;
        let summit_elevation = 190.0;
        for (height, visible) in [(2.0, false), (50.0, true)] {
            let observer = 100.0 + height;
            assert_eq!(
                visible_summit(summit_distance, 800.0, 20.0, observer, |sample| {
                    // A narrow foreground ridge between the old model's 100 m samples,
                    // and a crest slightly ahead of its catalog point.
                    Some(if (150.0..=177.0).contains(&sample) {
                        145.0
                    } else if (358.0..=383.0).contains(&sample) {
                        summit_elevation
                    } else {
                        100.0
                    })
                })
                .is_some(),
                visible
            );
        }
    }
}
