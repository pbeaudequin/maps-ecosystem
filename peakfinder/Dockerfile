FROM python:3.13.18-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY peakfinder/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY peakfinder/app.py peakfinder/mediawiki.py ./
COPY peakfinder/static ./static
COPY common/solar-timeline/ static/
USER 1000:1000
EXPOSE 8000
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "8", "--timeout", "200", "--worker-tmp-dir", "/tmp", "app:app"]
