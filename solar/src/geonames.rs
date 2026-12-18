use crate::summits::{Landmark, LandmarkKind};
use std::collections::HashMap;
use std::fs::File;
use std::io::{self, BufRead, BufReader};
use std::path::Path;

pub struct GeoNamesCatalog {
    cells: HashMap<(i16, i16), Vec<Landmark>>,
}

impl GeoNamesCatalog {
    pub fn open(path: &Path) -> io::Result<Self> {
        Self::read(BufReader::new(File::open(path)?))
    }

    fn read(reader: impl BufRead) -> io::Result<Self> {
        let mut cells: HashMap<_, Vec<_>> = HashMap::new();
        for (index, line) in reader.lines().enumerate() {
            let line = line?;
            if index == 0 && line.starts_with("# GeoNames ") {
                continue;
            }
            let summit = parse_landmark(&line).ok_or_else(|| {
                io::Error::new(
                    io::ErrorKind::InvalidData,
                    format!("invalid landmark at line {}", index + 1),
                )
            })?;
            let cell = (
                summit.lat.floor() as i16,
                wrap_cell(summit.lon.floor() as i16),
            );
            cells.entry(cell).or_default().push(summit);
        }
        if cells.is_empty() {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "empty GeoNames catalog",
            ));
        }
        Ok(Self { cells })
    }

    pub fn nearby(&self, latitude: f64, longitude: f64, radius_km: i32) -> Vec<&Landmark> {
        // Use the same local distance model as the skyline. Expand slightly
        // before selecting cells to keep all candidates for the exact check.
        let dy = radius_km as f64 / 110.0;
        let dx = dy / latitude.to_radians().cos();
        let degrees = |start: f64, end: f64| (start.floor() as i16)..=(end.floor() as i16);
        let mut peaks = Vec::new();
        for y in degrees(latitude - dy, latitude + dy) {
            for x in degrees(longitude - dx, longitude + dx) {
                if let Some(cell) = self.cells.get(&(y, wrap_cell(x))) {
                    peaks.extend(cell);
                }
            }
        }
        peaks
    }
}

fn wrap_cell(longitude: i16) -> i16 {
    (longitude + 180).rem_euclid(360) - 180
}

fn parse_landmark(line: &str) -> Option<Landmark> {
    let mut fields = line.splitn(5, '\t');
    let lat = fields.next()?.parse().ok()?;
    let lon = fields.next()?.parse().ok()?;
    let elevation = match fields.next()? {
        "" => None,
        value => Some(value.parse::<f64>().ok()?),
    };
    let name = fields.next()?;
    let kind = LandmarkKind::from_code(fields.next().unwrap_or("summit"))?;
    if !(-90.0..=90.0).contains(&lat)
        || !(-180.0..=180.0).contains(&lon)
        || elevation.is_some_and(|height| !(-500.0..=9_000.0).contains(&height))
        || name.is_empty()
    {
        return None;
    }
    Some(Landmark {
        lat,
        lon,
        name: name.into(),
        elevation,
        kind,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn retrieves_cells_across_the_antimeridian_and_keeps_real_elevations() {
        let raw = "# GeoNames test\n51.0\t179.9\t1200\tWest summit\n51.0\t-179.9\t\tEast hut\thut\n51.0\t-160.0\t500\tToo far\n";
        let catalog = GeoNamesCatalog::read(raw.as_bytes()).unwrap();
        let nearby = catalog.nearby(51.0, 179.95, 20);
        assert_eq!(
            nearby
                .iter()
                .map(|peak| peak.name.as_str())
                .collect::<Vec<_>>(),
            ["West summit", "East hut"]
        );
        assert_eq!(nearby[0].elevation, Some(1200.0));
        assert_eq!(nearby[0].kind, LandmarkKind::Summit);
        assert_eq!(nearby[1].kind, LandmarkKind::Hut);
        assert_eq!(nearby[1].elevation, None);
    }
    #[test]
    fn reads_cities_from_the_same_index_as_summits() {
        let city = parse_landmark("45.92\t6.86\t1035\tChamonix\tcity").unwrap();
        assert_eq!(city.kind, LandmarkKind::City);
        assert_eq!(city.name, "Chamonix");
    }
}
