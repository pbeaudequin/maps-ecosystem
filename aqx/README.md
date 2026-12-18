# AQX onboarding

Generates individual AlpineQuest and Cartograph maps with per-device credentials. The access registry, GeoIP database and production bootstrap are provided by the hosting environment. Tokens are issued on demand and persisted as hashes.

AQX requires a trusted reverse proxy that authenticates clients and overwrites `Remote-User` and `Remote-Groups`. Configure `AQX_PUBLIC_ORIGIN` and `TILES_PUBLIC_ORIGIN` for deployment. Do not expose the container directly to untrusted clients.

Run the HTTP contract tests with disposable registries:

```sh
PYTHONPATH=../tiles uv run --python 3.13 --with-requirements requirements.txt --with pytest pytest -q
```
