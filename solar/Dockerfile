FROM rust:1-slim-bookworm@sha256:e7e97f5b70b6b2ddad4aa07a235d2cf56863618ea254483aebf9e93fbac6f3bc AS build
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
RUN mkdir src && printf 'fn main() {}\n' > src/main.rs && cargo build --release --locked
COPY src ./src
COPY data ./data
RUN touch src/*.rs && cargo build --release --locked

FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0
WORKDIR /app
COPY --from=build /src/target/release/b8n-solar /usr/local/bin/b8n-solar
USER 1000:1000
EXPOSE 8000
ENTRYPOINT ["/usr/local/bin/b8n-solar"]
