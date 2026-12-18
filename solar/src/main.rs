mod annual;
mod cache;
mod geonames;
mod horizon;
mod ocean;
mod solar;
mod summits;
mod sunshine_cache;
use axum::response::IntoResponse;

use axum::body::Body;
use axum::extract::rejection::JsonRejection;
use axum::extract::{Path, State};
use axum::http::{HeaderMap, Response, StatusCode, header};
use axum::routing::{get, post};
use axum::{Json, Router};
use base64::Engine;
use cache::Cache;
use chrono::{Datelike, NaiveDate};
use geonames::GeoNamesCatalog;
use serde::Deserialize;
use serde_json::{Value, json};
use std::env;
use std::fs;
use std::io::{Read, Write};
use std::net::SocketAddr;
use std::net::TcpStream;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::Semaphore;

#[derive(Clone)]
struct AppState {
    cache: Arc<Cache>,
    geonames: Option<Arc<GeoNamesCatalog>>,
    sunshine: Option<Arc<sunshine_cache::SunshineCache>>,
    token: Arc<Vec<u8>>,
    accepted: Arc<Semaphore>,
    workers: Arc<Semaphore>,
}

fn authorized(headers: &HeaderMap, token: &[u8]) -> bool {
    let Some(value) = headers
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
    else {
        return false;
    };
    let Some(supplied) = value.strip_prefix("Bearer ") else {
        return false;
    };
    use subtle::ConstantTimeEq;
    supplied.as_bytes().len() == token.len() && supplied.as_bytes().ct_eq(token).into()
}

fn text(status: StatusCode, body: &'static str) -> Response<Body> {
    Response::builder()
        .status(status)
        .header(header::CONTENT_TYPE, "text/plain; charset=utf-8")
        .body(Body::from(body))
        .unwrap()
}
fn unauthorized() -> Response<Body> {
    Response::builder()
        .status(StatusCode::UNAUTHORIZED)
        .header(header::WWW_AUTHENTICATE, "Bearer")
        .header(header::CACHE_CONTROL, "no-store")
        .body(Body::from("Private solar service\n"))
        .unwrap()
}
fn json_error(status: StatusCode, code: &'static str) -> Response<Body> {
    Response::builder()
        .status(status)
        .header(header::CONTENT_TYPE, "application/json")
        .body(Body::from(json!({"error":code}).to_string()))
        .unwrap()
}
fn busy() -> Response<Body> {
    Response::builder()
        .status(StatusCode::TOO_MANY_REQUESTS)
        .header("retry-after", "5")
        .header(header::CACHE_CONTROL, "no-store")
        .body(Body::from("Solar calculations busy\n"))
        .unwrap()
}
async fn bounded<T: Send + 'static>(
    state: &AppState,
    work: impl FnOnce() -> T + Send + 'static,
) -> Result<T, ()> {
    let _accepted = state.accepted.clone().try_acquire_owned().map_err(|_| ())?;
    let worker = state.workers.clone();
    tokio::time::timeout(
        Duration::from_secs(100),
        tokio::task::spawn_blocking(move || {
            let _worker = worker.blocking_acquire_owned().map_err(|_| ())?;
            Ok::<T, ()>(work())
        }),
    )
    .await
    .map_err(|_| ())?
    .map_err(|_| ())?
}

async fn health() -> Json<Value> {
    Json(json!({"status":"ok"}))
}

async fn tile(
    State(state): State<AppState>,
    Path(path): Path<String>,
    headers: HeaderMap,
) -> Response<Body> {
    if !authorized(&headers, &state.token) {
        return unauthorized();
    }
    let segments: Vec<_> = path.split('/').collect();
    if segments.len() != 5 {
        return text(StatusCode::BAD_REQUEST, "Invalid solar request\n");
    }
    let (Ok(zoom), Ok(x), Ok(y), Some(minute)) = (
        segments[0].parse::<i32>(),
        segments[1].parse::<i32>(),
        segments[2].parse::<i32>(),
        segments[4]
            .strip_suffix(".png")
            .and_then(|value| value.parse::<i32>().ok()),
    ) else {
        return text(StatusCode::BAD_REQUEST, "Invalid solar request\n");
    };
    let day = segments[3];
    let Some(date) = NaiveDate::parse_from_str(day, "%Y-%m-%d")
        .ok()
        .filter(|d| (2000..=2099).contains(&d.year()))
    else {
        return text(StatusCode::BAD_REQUEST, "Invalid solar request\n");
    };
    if !(12..=16).contains(&zoom)
        || x < 0
        || y < 0
        || x >= 1 << zoom
        || y >= 1 << zoom
        || !(0..1440).contains(&minute)
        || minute % 5 != 0
    {
        return text(StatusCode::BAD_REQUEST, "Invalid solar request\n");
    }
    let cache = state.cache.clone();
    let result = bounded(&state, move || {
        solar::shadow_tile(x, y, zoom, date, minute, &cache)
    })
    .await;
    match result {
        Err(()) => busy(),
        Ok(Err(_)) => Response::builder()
            .status(StatusCode::SERVICE_UNAVAILABLE)
            .header("retry-after", "30")
            .header(header::CACHE_CONTROL, "no-store")
            .body(Body::from("Solar calculation unavailable\n"))
            .unwrap(),
        Ok(Ok((bytes, hit))) => Response::builder()
            .status(StatusCode::OK)
            .header(header::CONTENT_TYPE, "image/png")
            .header(header::CACHE_CONTROL, "private, max-age=86400")
            .header(header::VARY, "Authorization")
            .header("x-solar-cache", if hit { "HIT" } else { "MISS" })
            .body(Body::from(bytes))
            .unwrap(),
    }
}

async fn sunshine_tile(
    State(state): State<AppState>,
    Path((zoom, x, y, filename)): Path<(i32, i32, i32, String)>,
    headers: HeaderMap,
) -> Response<Body> {
    if !authorized(&headers, &state.token) {
        return unauthorized();
    }
    if zoom != annual::LAZY_ZOOM
        || !(0..1 << zoom).contains(&x)
        || !(0..1 << zoom).contains(&y)
        || solar::tile_latitude(y, zoom).abs() > solar::MAX_LATITUDE
    {
        return text(StatusCode::NOT_FOUND, "Outside sunshine coverage");
    }
    let Some(period) = filename
        .strip_suffix(".png")
        .and_then(|name| annual::PERIODS.iter().position(|&period| period == name))
    else {
        return text(StatusCode::NOT_FOUND, "Unknown sunshine period");
    };
    let Some(cache) = state.sunshine else {
        return sunshine_wait(StatusCode::SERVICE_UNAVAILABLE, "UNAVAILABLE", "15");
    };
    match tokio::task::spawn_blocking(move || cache.request(state.cache, x, y, period)).await {
        Ok(sunshine_cache::Tile::Ready(bytes)) => Response::builder()
            .status(StatusCode::OK)
            .header(header::CONTENT_TYPE, "image/png")
            .header(header::CACHE_CONTROL, "private, max-age=86400")
            .header(header::VARY, "Authorization")
            .header("x-sunshine-cache", "HIT")
            .body(Body::from(bytes))
            .unwrap(),
        Ok(sunshine_cache::Tile::Started) => sunshine_wait(StatusCode::ACCEPTED, "MISS", "2"),
        Ok(sunshine_cache::Tile::Pending) => sunshine_wait(StatusCode::ACCEPTED, "PENDING", "2"),
        _ => sunshine_wait(StatusCode::SERVICE_UNAVAILABLE, "UNAVAILABLE", "15"),
    }
}

fn sunshine_wait(status: StatusCode, cache: &'static str, delay: &'static str) -> Response<Body> {
    Response::builder()
        .status(status)
        .header("retry-after", delay)
        .header(header::CACHE_CONTROL, "no-store")
        .header("x-sunshine-cache", cache)
        .body(Body::empty())
        .unwrap()
}

#[derive(Deserialize)]
struct Location {
    #[serde(rename = "lat")]
    latitude: f64,
    #[serde(rename = "lon")]
    longitude: f64,
    #[serde(default = "default_radius")]
    radius_km: i32,
    height_m: Option<f64>,
}
impl Location {
    fn valid(&self) -> bool {
        (-85.0..=85.0).contains(&self.latitude)
            && (-180.0..=180.0).contains(&self.longitude)
            && [20, 40, 80].contains(&self.radius_km)
            && self
                .height_m
                .is_none_or(|height| (0.0..=10_000.0).contains(&height))
    }
}
#[derive(Deserialize)]
struct ShadowsRequest {
    #[serde(flatten)]
    location: Location,
    date: String,
    minute: i32,
}
#[derive(Deserialize)]
struct SunPathRequest {
    date: String,
    minute: i32,
    #[serde(rename = "lat")]
    latitude: f64,
    #[serde(rename = "lon")]
    longitude: f64,
    horizon: Vec<f64>,
}
#[derive(Deserialize)]
struct PanoramaRequest {
    #[serde(rename = "lat")]
    latitude: f64,
    #[serde(rename = "lon")]
    longitude: f64,
    #[serde(default = "default_radius")]
    radius_km: i32,
    #[serde(default)]
    heading: f64,
    date: String,
    minute: i32,
}
fn default_radius() -> i32 {
    40
}

fn date(s: &str) -> Option<NaiveDate> {
    NaiveDate::parse_from_str(s, "%Y-%m-%d")
        .ok()
        .filter(|d| (2000..=2099).contains(&d.year()))
}
async fn peakfinder(
    State(state): State<AppState>,
    headers: HeaderMap,
    body: Result<Json<Location>, JsonRejection>,
) -> Response<Body> {
    if !authorized(&headers, &state.token) {
        return unauthorized();
    }
    let Json(req) = match body {
        Ok(body) => body,
        Err(_) => return json_error(StatusCode::BAD_REQUEST, "invalid_parameters"),
    };
    if !req.valid() {
        return json_error(StatusCode::BAD_REQUEST, "invalid_parameters");
    }
    let cache = state.cache.clone();
    let geonames = state.geonames.clone();
    match bounded(&state, move || {
        horizon::panorama(
            req.latitude,
            req.longitude,
            req.radius_km,
            req.height_m,
            &cache,
            geonames.as_deref(),
        )
    })
    .await
    {
        Err(()) => busy(),
        Ok(Err(_)) => json_error(StatusCode::SERVICE_UNAVAILABLE, "terrain_unavailable"),
        Ok(Ok(value)) => Response::builder()
            .header(header::CONTENT_TYPE, "application/json")
            .header(header::CACHE_CONTROL, "private, max-age=86400")
            .body(Body::from(value.to_string()))
            .unwrap(),
    }
}
async fn panorama_summits(
    State(state): State<AppState>,
    headers: HeaderMap,
    body: Result<Json<Location>, JsonRejection>,
) -> Response<Body> {
    if !authorized(&headers, &state.token) {
        return unauthorized();
    }
    let Ok(Json(req)) = body else {
        return json_error(StatusCode::BAD_REQUEST, "invalid_parameters");
    };
    if !req.valid() {
        return json_error(StatusCode::BAD_REQUEST, "invalid_parameters");
    }
    let cache = state.cache.clone();
    match bounded(&state, move || {
        horizon::panorama_summits(
            req.latitude,
            req.longitude,
            req.radius_km,
            req.height_m.unwrap_or(0.0),
            &cache,
        )
    })
    .await
    {
        Err(()) => busy(),
        Ok(Err(_)) => json_error(StatusCode::SERVICE_UNAVAILABLE, "summits_unavailable"),
        Ok(Ok(value)) => Json(value).into_response(),
    }
}

async fn panorama_shadows(
    State(state): State<AppState>,
    headers: HeaderMap,
    body: Result<Json<ShadowsRequest>, JsonRejection>,
) -> Response<Body> {
    if !authorized(&headers, &state.token) {
        return unauthorized();
    }
    let Ok(Json(req)) = body else {
        return json_error(StatusCode::BAD_REQUEST, "invalid_parameters");
    };
    let Some(day) = date(&req.date) else {
        return json_error(StatusCode::BAD_REQUEST, "invalid_parameters");
    };
    if !req.location.valid() || !(0..1440).contains(&req.minute) {
        return json_error(StatusCode::BAD_REQUEST, "invalid_parameters");
    }
    let Location {
        latitude,
        longitude,
        radius_km,
        height_m,
    } = req.location;
    let cache = state.cache.clone();
    match bounded(&state, move || {
        horizon::panorama_shadows(
            latitude,
            longitude,
            radius_km,
            height_m.unwrap_or(0.0),
            day,
            req.minute,
            &cache,
        )
    })
    .await
    {
        Err(()) => busy(),
        Ok(Err(_)) => json_error(StatusCode::SERVICE_UNAVAILABLE, "terrain_unavailable"),
        Ok(Ok(value)) => Json(value).into_response(),
    }
}

#[derive(Deserialize)]
struct RouteSample {
    lat: f64,
    lon: f64,
    at: chrono::DateTime<chrono::Utc>,
}

async fn route_exposure(
    State(state): State<AppState>,
    headers: HeaderMap,
    body: Result<Json<Vec<RouteSample>>, JsonRejection>,
) -> Response<Body> {
    if !authorized(&headers, &state.token) {
        return unauthorized();
    }
    let Ok(Json(samples)) = body else {
        return json_error(StatusCode::BAD_REQUEST, "invalid_parameters");
    };
    if samples.is_empty()
        || samples.len() > 200
        || samples.iter().any(|sample| {
            !(-solar::MAX_LATITUDE..=solar::MAX_LATITUDE).contains(&sample.lat)
                || !(-180.0..=180.0).contains(&sample.lon)
                || !(1999..=2100).contains(&sample.at.year())
        })
    {
        return json_error(StatusCode::BAD_REQUEST, "invalid_parameters");
    }
    let cache = state.cache.clone();
    match bounded(&state, move || {
        samples
            .into_iter()
            .map(|sample| {
                solar::route_exposure(&cache, sample.at, sample.lat, sample.lon)
                    .unwrap_or("unknown")
            })
            .collect::<Vec<_>>()
    })
    .await
    {
        Ok(exposure) => Json(json!({"exposure":exposure})).into_response(),
        Err(()) => busy(),
    }
}

async fn sunpath(
    State(state): State<AppState>,
    headers: HeaderMap,
    body: Result<Json<SunPathRequest>, JsonRejection>,
) -> Response<Body> {
    if !authorized(&headers, &state.token) {
        return unauthorized();
    }
    let Json(req) = match body {
        Ok(body) => body,
        Err(_) => return json_error(StatusCode::BAD_REQUEST, "invalid_parameters"),
    };
    let Some(day) = date(&req.date) else {
        return json_error(StatusCode::BAD_REQUEST, "invalid_parameters");
    };
    if !(0..1440).contains(&req.minute)
        || !req.latitude.is_finite()
        || !req.longitude.is_finite()
        || req.latitude.abs() > 85.0
        || req.longitude.abs() > 180.0
        || req.horizon.len() != 720
        || req.horizon.iter().any(|v| !v.is_finite())
    {
        return json_error(StatusCode::BAD_REQUEST, "invalid_parameters");
    }
    Response::builder()
        .header(header::CONTENT_TYPE, "application/json")
        .body(Body::from(
            horizon::solar_path(day, req.minute, req.latitude, req.longitude, &req.horizon)
                .to_string(),
        ))
        .unwrap()
}
async fn panorama_png(
    State(state): State<AppState>,
    headers: HeaderMap,
    body: Result<Json<PanoramaRequest>, JsonRejection>,
) -> Response<Body> {
    if !authorized(&headers, &state.token) {
        return unauthorized();
    }
    let Json(req) = match body {
        Ok(body) => body,
        Err(_) => return json_error(StatusCode::BAD_REQUEST, "invalid_parameters"),
    };
    let Some(day) = date(&req.date) else {
        return json_error(StatusCode::BAD_REQUEST, "invalid_parameters");
    };
    if !(0..1440).contains(&req.minute)
        || !req.latitude.is_finite()
        || !req.longitude.is_finite()
        || !req.heading.is_finite()
        || !(-85.0..=85.0).contains(&req.latitude)
        || !(-180.0..=180.0).contains(&req.longitude)
        || ![20, 40, 80].contains(&req.radius_km)
    {
        return json_error(StatusCode::BAD_REQUEST, "invalid_parameters");
    }
    let cache = state.cache.clone();
    match bounded(&state, move || {
        horizon::render_panorama(
            req.latitude,
            req.longitude,
            req.radius_km,
            req.heading.rem_euclid(360.0),
            day,
            req.minute,
            &cache,
        )
    })
    .await
    {
        Err(()) => busy(),
        Ok(Err(_)) => json_error(StatusCode::SERVICE_UNAVAILABLE, "terrain_unavailable"),
        Ok(Ok((png, metadata))) => {
            let encoded = base64::engine::general_purpose::STANDARD.encode(metadata.to_string());
            Response::builder()
                .header(header::CONTENT_TYPE, "image/png")
                .header(header::CACHE_CONTROL, "no-store")
                .header("x-horizon-metadata", encoded)
                .body(Body::from(png))
                .unwrap()
        }
    }
}

#[tokio::main]
async fn main() {
    let mut args = env::args_os().skip(1);
    if args.next().is_some_and(|arg| arg == "annual-chamonix") {
        let root = PathBuf::from(args.next().expect("expected output directory"));
        let dem = PathBuf::from(args.next().expect("expected DEM cache directory"));
        if let Err(error) = annual::generate(&root, dem) {
            eprintln!("Annual sunshine generation failed: {error}");
            std::process::exit(1);
        }
        return;
    }
    if env::args().nth(1).as_deref() == Some("healthcheck") {
        let healthy =
            TcpStream::connect_timeout(&"127.0.0.1:8000".parse().unwrap(), Duration::from_secs(2))
                .and_then(|mut stream| {
                    stream.set_read_timeout(Some(Duration::from_secs(2)))?;
                    stream.write_all(b"GET /healthz HTTP/1.0\r\nHost: localhost\r\n\r\n")?;
                    let mut response = [0_u8; 128];
                    let count = stream.read(&mut response)?;
                    Ok(response[..count].starts_with(b"HTTP/1.1 200")
                        || response[..count].starts_with(b"HTTP/1.0 200"))
                })
                .unwrap_or(false);
        if !healthy {
            std::process::exit(1);
        }
        return;
    }
    let token_path =
        env::var("SOLAR_TOKEN_FILE").unwrap_or_else(|_| "/run/secrets/access-token".into());
    let token = fs::read_to_string(token_path)
        .expect("service token is required")
        .trim()
        .as_bytes()
        .to_vec();
    assert!(
        token.len() >= 32,
        "service token must contain at least 32 bytes"
    );
    let root = PathBuf::from(env::var("SOLAR_DATA").unwrap_or_else(|_| "/data/cache".into()));
    let cap = env::var("SOLAR_CACHE_BYTES")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(1024_u64.pow(3));
    let worker_count = env::var("SOLAR_WORKERS")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(3)
        .clamp(1, 8);
    let queue = env::var("SOLAR_MAX_INFLIGHT")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(80)
        .max(worker_count);
    let geonames = env::var_os("SOLAR_GEONAMES_FILE").map(|path| {
        let catalog = GeoNamesCatalog::open(&PathBuf::from(path))
            .expect("GeoNames catalog initialization failed");
        Arc::new(catalog)
    });
    let sunshine = env::var_os("SOLAR_SUNSHINE_DATA").map(|path| {
        Arc::new(
            sunshine_cache::SunshineCache::new(PathBuf::from(path))
                .expect("sunshine cache initialization failed"),
        )
    });
    let cache = tokio::task::spawn_blocking(move || {
        Cache::new(root, cap).map_err(|error| error.to_string())
    })
    .await
    .expect("cache initialization task failed")
    .expect("cache initialization failed");
    let state = AppState {
        geonames,
        sunshine,
        cache: Arc::new(cache),
        token: Arc::new(token),
        accepted: Arc::new(Semaphore::new(queue)),
        workers: Arc::new(Semaphore::new(worker_count)),
    };
    let app = Router::new()
        .route("/healthz", get(health))
        .route("/solar/{*path}", get(tile))
        .route("/sunshine/v1/{zoom}/{x}/{y}/{filename}", get(sunshine_tile))
        .route("/peakfinder", post(peakfinder))
        .route("/peakfinder/summits", post(panorama_summits))
        .route("/peakfinder/shadows", post(panorama_shadows))
        .route("/sunpath", post(sunpath))
        .route("/route-exposure", post(route_exposure))
        .route("/panorama.png", post(panorama_png))
        .with_state(state);
    let address: SocketAddr = env::var("SOLAR_BIND")
        .unwrap_or_else(|_| "0.0.0.0:8000".into())
        .parse()
        .expect("invalid Solar bind address");
    let listener = tokio::net::TcpListener::bind(address)
        .await
        .expect("bind failed");
    axum::serve(listener, app).await.expect("server failed");
}
