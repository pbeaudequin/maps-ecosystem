FROM node:22.24.0-alpine@sha256:2dcba0c1231f6aeb65339ab6c76a46f4c1e5f697de5a48243abdcbf50edbc498 AS annotations
WORKDIR /build
COPY maps/annotations/package.json maps/annotations/package-lock.json ./annotations/
RUN cd annotations && npm ci --ignore-scripts --no-audit --no-fund
COPY maps/annotations/editor.jsx maps/annotations/vite.config.js maps/annotations/EXCALIDRAW-LICENSE.txt maps/annotations/FONT-NOTICES.md ./annotations/
RUN cd annotations && npm run build

FROM node:22.24.0-alpine@sha256:2dcba0c1231f6aeb65339ab6c76a46f4c1e5f697de5a48243abdcbf50edbc498 AS maplibre
WORKDIR /build
COPY maps/maplibre/package.json maps/maplibre/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund

FROM python:3.13.18-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY maps/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY maps/app.py .
COPY tiles/aqx_metrics.py .
COPY maps/trace_store.py maps/annotation_store.py ./
COPY maps/bra.py maps/aineva.py maps/aineva-regions.geojson.gz ./
COPY maps/avalanches.py maps/ski_outings.py maps/ski_archive.py maps/ski_runs.py maps/winter_tracks.py ./
COPY maps/vigilance_cache.py maps/snapshot_cache.py maps/bra_cache.py ./
COPY maps/static static
COPY --from=maplibre /build/node_modules/maplibre-gl/dist/maplibre-gl.mjs static/vendor/maplibre-gl.mjs
COPY --from=maplibre /build/node_modules/maplibre-gl/dist/maplibre-gl-worker.mjs static/vendor/maplibre-gl-worker.mjs
COPY --from=maplibre /build/node_modules/maplibre-gl/dist/maplibre-gl.css static/vendor/maplibre-gl.css
COPY --from=maplibre /build/node_modules/maplibre-gl/LICENSE.txt static/vendor/maplibre-gl-LICENSE.txt
COPY common/solar-timeline/ static/
COPY --from=annotations /build/static/annotations static/annotations
USER 1000:1000
EXPOSE 8000
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "32", "--timeout", "120", "--worker-tmp-dir", "/tmp", "app:app"]
