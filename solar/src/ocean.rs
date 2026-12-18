use std::fs::File;
use std::io::{self, BufReader, Read};
use std::path::Path;

const ROWS_PER_DEGREE: usize = 250;
const ROWS: usize = 180 * ROWS_PER_DEGREE;

pub struct OceanMask {
    rows: Vec<Vec<f32>>,
}

impl OceanMask {
    pub fn open(path: &Path) -> io::Result<Self> {
        let mut reader = BufReader::new(File::open(path)?);
        if read_word(&mut reader)? != *b"NEO1" {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "invalid ocean mask",
            ));
        }
        let mut rows = Vec::with_capacity(ROWS);
        for _ in 0..ROWS {
            let count = u32::from_le_bytes(read_word(&mut reader)?) as usize;
            if count > 12_000 || count % 2 != 0 {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidData,
                    "invalid ocean scanline",
                ));
            }
            let mut row = Vec::with_capacity(count);
            for _ in 0..count {
                row.push(f32::from_le_bytes(read_word(&mut reader)?));
            }
            rows.push(row);
        }
        Ok(Self { rows })
    }

    pub fn contains(&self, latitude: f64, longitude: f64) -> bool {
        let index = (((latitude + 90.0) * ROWS_PER_DEGREE as f64) as usize).min(ROWS - 1);
        let longitude = ((longitude + 180.0).rem_euclid(360.0) - 180.0) as f32;
        self.rows[index].partition_point(|crossing| *crossing <= longitude) % 2 == 1
    }
}

fn read_word(reader: &mut impl Read) -> io::Result<[u8; 4]> {
    let mut bytes = [0; 4];
    reader.read_exact(&mut bytes)?;
    Ok(bytes)
}
