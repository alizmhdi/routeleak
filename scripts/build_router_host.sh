#!/usr/bin/env bash
# Host (no Docker) build of the namespace-first sglang-router 0.3.2 used for the
# same-router salt-scoping ablation. Same source and patches as build_router.sh:
# SGLang v0.5.19 sgl-model-gateway + router-patch/{sgl-model-gateway,openai-protocol}.patch.
# Output: build/sglang_router_scoped/sglang_router/  (a copy of the installed Python
# package with only the compiled core replaced), used via
#   PYTHONPATH=build/sglang_router_scoped .venv/bin/python -m sglang_router.launch_router ...
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
export PATH="$HOME/.cargo/bin:$PATH"
SRC=third_party/routers/sglang-v0.5.19
PROTO=openai-protocol-1.0.0
GW="$SRC/sgl-model-gateway"
mkdir -p build third_party/routers
# prost-build needs protoc; use the official release binary (not torch's bundled 3.x).
if [ ! -x build/protoc/bin/protoc ]; then
  curl -sfL -o build/protoc.zip \
    https://github.com/protocolbuffers/protobuf/releases/download/v28.3/protoc-28.3-linux-x86_64.zip
  python3 -c "import zipfile;zipfile.ZipFile('build/protoc.zip').extractall('build/protoc')"
  chmod +x build/protoc/bin/protoc
fi
export PROTOC="$ROOT/build/protoc/bin/protoc"
"$PROTOC" --version
if [ ! -d "$SRC/.git" ]; then
  git clone -q --depth 1 --filter=blob:none --sparse --branch v0.5.19 \
    https://github.com/sgl-project/sglang.git "$SRC"
  git -C "$SRC" sparse-checkout set sgl-model-gateway
fi
git -C "$SRC" checkout -q -- sgl-model-gateway
rm -f "$GW/src/routers/http/cache_namespace.rs"
git -C "$SRC" apply --directory=sgl-model-gateway "$ROOT/router-patch/sgl-model-gateway.patch"
curl -sfL -o "build/$PROTO.crate" "https://crates.io/api/v1/crates/openai-protocol/1.0.0/download"
echo "b365334e1e57a6f57ed932951878b31c1fe9087a90149db6f5d071c3504f6dff  build/$PROTO.crate" | sha256sum -c --quiet
rm -rf "$GW/vendor" && mkdir -p "$GW/vendor"
tar -xzf "build/$PROTO.crate" -C "$GW/vendor"
mv "$GW/vendor/$PROTO" "$GW/vendor/openai-protocol"
patch -s -d "$GW/vendor/openai-protocol" -p1 < router-patch/openai-protocol.patch
grep -n "version" "$GW/bindings/python/pyproject.toml" 2>/dev/null | head -3 || true
# vendored-openssl matches the official wheel (no dynamic libssl dependency).
(cd "$GW" && cargo test -q --lib -p sgl-model-gateway --features vendored-openssl cache_namespace && \
             cargo build -q --release -p sgl-model-gateway-python --features vendored-openssl)
SITE=$(.venv/bin/python -c "import sglang_router,os;print(os.path.dirname(sglang_router.__file__))")
rm -rf build/sglang_router_scoped && mkdir -p build/sglang_router_scoped
cp -r "$SITE" build/sglang_router_scoped/sglang_router
SO=$(ls build/sglang_router_scoped/sglang_router/*.so | head -1)
echo "replacing $SO"
cp "$GW/target/release/libsglang_router_rs.so" "$SO"
sha256sum "$SO" > build/sglang_router_scoped/SHA256
echo BUILD_DONE
