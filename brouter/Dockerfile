FROM nginx:1.31.11-alpine@sha256:25a0ee122bb000ec1286aa01f6dd34c8e01fb1a2c730e723398c513093cdc2c8 AS release
ADD --checksum=sha256:023fec3ba997758e8cd7ab9e1bae52e962af3f00b57683e3de86b84ffad01532 https://github.com/abrensch/brouter/releases/download/v1.7.10/brouter-1.7.10.zip /tmp/brouter.zip
RUN unzip -q /tmp/brouter.zip -d /tmp/brouter

FROM ghcr.io/abrensch/brouter@sha256:3c6c8a616f054f9237c900760add5fec6b88fc17108348fb2733a1dd62444165
COPY --from=release /tmp/brouter/brouter-1.7.10/brouter-1.7.10-all.jar /brouter.jar
COPY --from=release /tmp/brouter/brouter-1.7.10/profiles2/ /profiles2/
LABEL org.opencontainers.image.version="v1.7.10"
