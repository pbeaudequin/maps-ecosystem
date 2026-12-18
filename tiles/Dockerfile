FROM python:3.13.18-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS python-deps
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
FROM rust:1-slim-bookworm@sha256:e7e97f5b70b6b2ddad4aa07a235d2cf56863618ea254483aebf9e93fbac6f3bc AS radar-build
WORKDIR /src
COPY --from=python-deps /usr/local/lib/python3.13/site-packages/rasterio.libs/ /gdal/
COPY radar_render.rs .
RUN set -- /gdal/libgdal-*.so.*; \
    test "$#" -eq 1 && test -f "$1" && \
    rustc --edition 2021 --crate-type cdylib -C opt-level=3 -C panic=abort \
      -L native=/gdal -l dylib:+verbatim="$(basename "$1")" \
      -C link-arg=-Wl,-rpath,/usr/local/lib/python3.13/site-packages/rasterio.libs \
      radar_render.rs -o libradar_render.so

FROM python-deps
COPY --from=radar-build /src/libradar_render.so ./
COPY app.py aqx_access.py aqx_metrics.py ski_run_tiles.py ./
COPY radar_ranges.py .
COPY arome_pi.py .
COPY radar_ingest.py .
COPY snow_archive.py .
COPY snow_tiles.py snow_depth.py ./
COPY boundaries/s2m-alps.geojson boundaries/s2m-alps.geojson
COPY snow_ingest.py .
COPY boundaries/france-metropolitan-regions.geojson boundaries/france-metropolitan-regions.geojson
COPY boundaries/france-alpine-regions-ign-latest.geojson boundaries/france-alpine-regions-ign-latest.geojson
COPY boundaries/france-alpine-regions-ign-latest-provenance.json boundaries/france-alpine-regions-ign-latest-provenance.json
COPY boundaries/france-maritime-3km.geojson boundaries/france-maritime-3km.geojson
COPY boundaries/france-maritime-3km-provenance.json boundaries/france-maritime-3km-provenance.json
COPY boundaries/france-neighbor-border-gaps.geojson boundaries/france-neighbor-border-gaps.geojson
COPY boundaries/france-neighbor-border-gaps-provenance.json boundaries/france-neighbor-border-gaps-provenance.json
COPY boundaries/switzerland-italy-border-gaps.geojson boundaries/switzerland-italy-border-gaps.geojson
COPY boundaries/switzerland-italy-border-gaps-provenance.json boundaries/switzerland-italy-border-gaps-provenance.json
COPY boundaries/switzerland-national-boundary.geojson boundaries/switzerland-national-boundary.geojson
COPY boundaries/switzerland-national-boundary-provenance.json boundaries/switzerland-national-boundary-provenance.json
COPY boundaries/austria-national-boundary.geojson boundaries/austria-national-boundary.geojson
COPY boundaries/austria-national-boundary-provenance.json boundaries/austria-national-boundary-provenance.json
COPY boundaries/spain-national-boundary.geojson boundaries/spain-national-boundary.geojson
COPY boundaries/spain-national-boundary-provenance.json boundaries/spain-national-boundary-provenance.json
COPY boundaries/italy-national-boundary.geojson boundaries/italy-national-boundary.geojson
COPY boundaries/italy-national-boundary-provenance.json boundaries/italy-national-boundary-provenance.json
USER 1000:1000
EXPOSE 8000
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "32", "--timeout", "120", "--worker-tmp-dir", "/tmp", "app:app"]
