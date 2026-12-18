use std::cell::RefCell;
use std::collections::VecDeque;
use std::ffi::{c_char, c_int, c_void, CStr};
use std::fs;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::ptr;
use std::slice;

const SIDE: c_int = 256;
const PIXELS: usize = SIDE as usize * SIDE as usize;
const MAX_READERS: usize = 4;
const GDT_UINT32: c_int = 4;

extern "C" {
    fn GDALOpen(path: *const c_char, access: c_int) -> *mut c_void;
    fn GDALClose(dataset: *mut c_void) -> c_int;
    fn GDALGetRasterBand(dataset: *mut c_void, band: c_int) -> *mut c_void;
    fn GDALRasterIO(
        band: *mut c_void,
        mode: c_int,
        x: c_int,
        y: c_int,
        width: c_int,
        height: c_int,
        buffer: *mut c_void,
        buffer_width: c_int,
        buffer_height: c_int,
        datatype: c_int,
        pixel_space: c_int,
        line_space: c_int,
    ) -> c_int;
    fn GDALGetDriverByName(name: *const c_char) -> *mut c_void;
    fn GDALCreate(
        driver: *mut c_void,
        name: *const c_char,
        width: c_int,
        height: c_int,
        bands: c_int,
        datatype: c_int,
        options: *const *const c_char,
    ) -> *mut c_void;
    fn GDALSetGeoTransform(dataset: *mut c_void, transform: *const f64) -> c_int;
    fn GDALSetSpatialRef(dataset: *mut c_void, spatial_ref: *const c_void) -> c_int;
    fn GDALReprojectImage(
        source: *mut c_void,
        source_wkt: *const c_char,
        destination: *mut c_void,
        destination_wkt: *const c_char,
        resampling: c_int,
        memory_limit: f64,
        max_error: f64,
        progress: *const c_void,
        progress_arg: *mut c_void,
        options: *mut c_void,
    ) -> c_int;
    fn OSRNewSpatialReference(wkt: *const c_char) -> *mut c_void;
    fn OSRImportFromEPSG(spatial_ref: *mut c_void, epsg: c_int) -> c_int;
    fn OSRDestroySpatialReference(spatial_ref: *mut c_void);

}

struct Dataset(*mut c_void);

impl Drop for Dataset {
    fn drop(&mut self) {
        unsafe { GDALClose(self.0) };
    }
}

struct SpatialRef(*mut c_void);

impl SpatialRef {
    fn web_mercator() -> Result<Self, c_int> {
        let handle = unsafe { OSRNewSpatialReference(ptr::null()) };
        if handle.is_null() {
            return Err(2);
        }
        let spatial_ref = Self(handle);
        if unsafe { OSRImportFromEPSG(spatial_ref.0, 3857) } != 0 {
            return Err(2);
        }
        Ok(spatial_ref)
    }
}

impl Drop for SpatialRef {
    fn drop(&mut self) {
        unsafe { OSRDestroySpatialReference(self.0) };
    }
}

#[derive(PartialEq)]
struct FileVersion {
    device: u64,
    inode: u64,
    modified: (i64, i64),
    changed: (i64, i64),
}

impl FileVersion {
    fn read(path: &Path) -> Result<Self, c_int> {
        let metadata = fs::metadata(path).map_err(|error| {
            if error.kind() == std::io::ErrorKind::NotFound {
                1
            } else {
                2
            }
        })?;
        Ok(Self {
            device: metadata.dev(),
            inode: metadata.ino(),
            modified: (metadata.mtime(), metadata.mtime_nsec()),
            changed: (metadata.ctime(), metadata.ctime_nsec()),
        })
    }
}

struct Reader {
    path: PathBuf,
    version: FileVersion,
    dataset: Dataset,
}

thread_local! {
    // Each render worker owns its GDAL datasets.
    static READERS: RefCell<VecDeque<Reader>> = const { RefCell::new(VecDeque::new()) };
    static WEB_MERCATOR: Result<SpatialRef, c_int> = SpatialRef::web_mercator();
}

fn read_prefix(path: &CStr, transform: &[f64; 6]) -> Result<Vec<u32>, c_int> {
    let file = Path::new(std::ffi::OsStr::from_bytes(path.to_bytes()));
    let version = FileVersion::read(file)?;
    READERS.with(|readers| {
        let mut readers = readers.borrow_mut();
        let cached = readers
            .iter()
            .position(|reader| reader.path == file)
            .and_then(|index| readers.remove(index))
            .filter(|reader| reader.version == version);
        let reader = match cached {
            Some(reader) => reader,
            None => {
                let dataset = unsafe { GDALOpen(path.as_ptr(), 0) };
                if dataset.is_null() {
                    return Err(2);
                }
                Reader {
                    path: file.to_owned(),
                    version,
                    dataset: Dataset(dataset),
                }
            }
        };
        let source = reader.dataset.0;
        readers.push_back(reader);
        if readers.len() > MAX_READERS {
            readers.pop_front();
        }
        let driver = unsafe { GDALGetDriverByName(c"MEM".as_ptr()) };
        if driver.is_null() {
            return Err(2);
        }
        let warped =
            unsafe { GDALCreate(driver, c"".as_ptr(), SIDE, SIDE, 1, GDT_UINT32, ptr::null()) };
        if warped.is_null() {
            return Err(2);
        }
        let warped = Dataset(warped);
        WEB_MERCATOR.with(|spatial_ref| {
            let spatial_ref = spatial_ref.as_ref().map_err(|status| *status)?;
            let errors = unsafe {
                GDALSetSpatialRef(warped.0, spatial_ref.0) != 0
                    || GDALSetGeoTransform(warped.0, transform.as_ptr()) != 0
                    || GDALReprojectImage(
                        source,
                        ptr::null(),
                        warped.0,
                        ptr::null(),
                        0,
                        0.0,
                        0.125,
                        ptr::null(),
                        ptr::null_mut(),
                        ptr::null_mut(),
                    ) != 0
            };
            if errors {
                Err(2)
            } else {
                Ok(())
            }
        })?;
        let band = unsafe { GDALGetRasterBand(warped.0, 1) };
        let mut values = vec![0u32; PIXELS];
        if band.is_null()
            || unsafe {
                GDALRasterIO(
                    band,
                    0,
                    0,
                    0,
                    SIDE,
                    SIDE,
                    values.as_mut_ptr().cast(),
                    SIDE,
                    SIDE,
                    GDT_UINT32,
                    0,
                    0,
                )
            } != 0
        {
            return Err(2);
        }
        Ok(values)
    })
}

fn color(amount: f64, stops: &[[f32; 4]]) -> [u8; 4] {
    let amount = ((amount as f32) / 100.0).max(stops[0][0]);
    let upper = stops.partition_point(|stop| stop[0] <= amount);
    let low = &stops[upper.saturating_sub(1)];
    let high = &stops[upper.min(stops.len() - 1)];
    let mut rgba = [0, 0, 0, 205];
    let fraction = if low[0] == high[0] || amount == low[0] {
        0.0
    } else {
        let left = f64::from(low[0].log10());
        (f64::from(amount.log10()) - left) / (f64::from(high[0].log10()) - left)
    };
    for (channel, component) in rgba[..3].iter_mut().enumerate() {
        let from = f64::from(low[channel + 1]);
        let to = f64::from(high[channel + 1]);
        *component = (from + (to - from) * fraction) as u8;
    }
    rgba
}

fn render(
    baseline: &CStr,
    end: &CStr,
    next: Option<&CStr>,
    fraction: f64,
    bounds: &[f64],
    stops: &[[f32; 4]],
    mask: Option<&[u8]>,
    output: &mut [[u8; 4]],
) -> Result<(), c_int> {
    let transform = [
        bounds[0],
        (bounds[2] - bounds[0]) / f64::from(SIDE),
        0.0,
        bounds[3],
        0.0,
        (bounds[1] - bounds[3]) / f64::from(SIDE),
    ];
    let baseline = read_prefix(baseline, &transform)?;
    let end = read_prefix(end, &transform)?;
    let next = next.map(|path| read_prefix(path, &transform)).transpose()?;
    for (index, pixel) in output.iter_mut().enumerate() {
        if mask.is_some_and(|mask| mask[index] == 0) {
            continue;
        }
        let start = f64::from(baseline[index]);
        let start = next.as_ref().map_or(start, |next| {
            start + (f64::from(next[index]) - start) * fraction
        });
        let amount = f64::from(end[index]) - start;
        if amount > 0.0 {
            *pixel = color(amount, stops);
        }
    }
    Ok(())
}

// The caller supplies four bounds, count RGBA color stops, 256² optional mask
// bytes and a zeroed 256² RGBA buffer. GDAL is registered by the caller.
#[no_mangle]
pub unsafe extern "C" fn render_radar_range(
    baseline: *const c_char,
    end: *const c_char,
    next: *const c_char,
    fraction: f64,
    bounds: *const f64,
    stops: *const [f32; 4],
    count: usize,
    mask: *const u8,
    output: *mut [u8; 4],
) -> c_int {
    let result = render(
        CStr::from_ptr(baseline),
        CStr::from_ptr(end),
        (!next.is_null()).then(|| CStr::from_ptr(next)),
        fraction,
        slice::from_raw_parts(bounds, 4),
        slice::from_raw_parts(stops, count),
        (!mask.is_null()).then(|| slice::from_raw_parts(mask, PIXELS)),
        slice::from_raw_parts_mut(output, PIXELS),
    );
    result.err().unwrap_or(0)
}
