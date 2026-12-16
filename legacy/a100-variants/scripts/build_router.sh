#!/usr/bin/env bash
# Builds the salt-aware sglang-router 0.3.2 (SGLang v0.5.19 sgl-model-gateway
# + router-patch/*.patch) inside the SGLang image, runs the patch's unit tests,
# and writes build/sglang_router_rs.abi3.so. Use it with:
#   ROUTER_SO=build/sglang_router_rs.abi3.so scripts/launch.sh cache_aware 4
set -euo pipefail
cd "$(dirname "$0")/.."

IMAGE=${SGLANG_IMAGE:-lmsysorg/sglang:v0.5.19-cu129}
SRC=${ROUTER_SRC:-$HOME/mahdi/src/sglang-saltaware}
CACHE=${CARGO_CACHE:-$HOME/mahdi/cargo-cache}
PROTO=openai-protocol-1.0.0
GW="$SRC/sgl-model-gateway"
mkdir -p build "$CACHE/registry" "$CACHE/rustup" "$CACHE/target"

[ -d "$SRC" ] || git clone -q --depth 1 --branch v0.5.19 \
  https://github.com/sgl-project/sglang.git "$SRC"
git -C "$SRC" checkout -q -- sgl-model-gateway
rm -f "$GW/src/routers/http/cache_namespace.rs"
git -C "$SRC" apply --directory=sgl-model-gateway "$PWD/router-patch/sgl-model-gateway.patch"

# Vendor the crate Cargo.toml pins (=1.0.0); checksum from the crates.io index.
curl -sfL -o "build/$PROTO.crate" \
  "https://crates.io/api/v1/crates/openai-protocol/1.0.0/download"
echo "b365334e1e57a6f57ed932951878b31c1fe9087a90149db6f5d071c3504f6dff  build/$PROTO.crate" \
  | sha256sum -c --quiet
rm -rf "$GW/vendor" && mkdir -p "$GW/vendor"
tar -xzf "build/$PROTO.crate" -C "$GW/vendor"
mv "$GW/vendor/$PROTO" "$GW/vendor/openai-protocol"
patch -s -d "$GW/vendor/openai-protocol" -p1 < router-patch/openai-protocol.patch

# Raised nofile: Docker's default soft limit (1024) is too low for cargo's
# parallel rustc processes on many-core hosts (256 cores on Chameleon liqid).
sudo docker run --rm --ulimit nofile=65536:524288 \
  -v "$SRC":/src \
  -v "$CACHE/registry":/root/.cargo/registry \
  -v "$CACHE/rustup":/rustup \
  -v "$CACHE/target":/target \
  -v "$PWD/build":/out \
  -e CARGO_TARGET_DIR=/target -e RUSTUP_HOME=/rustup \
  -w /src/sgl-model-gateway \
  "$IMAGE" bash -c "
    set -e
    cargo test -q --lib -p sgl-model-gateway cache_namespace
    cargo build -q --release -p sgl-model-gateway-python
    cp /target/release/libsglang_router_rs.so /out/sglang_router_rs.abi3.so
    chown $(id -u):$(id -g) /out/sglang_router_rs.abi3.so
  "
echo "built: build/sglang_router_rs.abi3.so"
