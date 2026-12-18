FROM python:3.13.18-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY aqx/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY tiles/generate_aqx.py tiles/aqx_access.py aqx/server.py aqx/generate_onlinemap.py ./
COPY aqx/geoip.py aqx/update_geoip.py ./
USER 1000:1000
EXPOSE 8000
CMD ["python", "server.py"]
