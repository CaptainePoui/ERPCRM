# Environnement de compilation de l'application Simple IP pour Windows depuis Linux
# (Tauri 2 : installateur NSIS via cargo-xwin). Aucun outil installe sur l'hote.
FROM rust:1.88-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends \
      nsis lld llvm clang nodejs npm xvfb libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev \
    && rm -rf /var/lib/apt/lists/*
RUN rustup target add x86_64-pc-windows-msvc && cargo install --locked cargo-xwin@0.18.4
RUN npm install -g @tauri-apps/cli@2.5.0
ENV XWIN_ACCEPT_LICENSE=1
WORKDIR /src
