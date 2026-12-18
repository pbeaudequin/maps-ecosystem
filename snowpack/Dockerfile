FROM python:3.13-alpine@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e
RUN apk add --no-cache libstdc++ && pip install --no-cache-dir --only-binary=:all: numpy==2.4.3 omfiles==1.2.0
ENV OPENBLAS_NUM_THREADS=1

COPY archive.py italy.py grid.py history.py watchdog.py /
CMD ["python", "-Bu", "/archive.py"]
