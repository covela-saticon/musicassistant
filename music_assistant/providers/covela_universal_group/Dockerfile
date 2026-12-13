# Build a minimal overlay on the official Stable release, not the dev runtime.
FROM ghcr.io/music-assistant/server:2.10.16

LABEL io.hass.version="2.10.16-covela.1" \
      io.hass.name="Music Assistant - Covela Stable" \
      io.hass.description="Stable Music Assistant with optional Covela Universal Player" \
      org.opencontainers.image.source="https://github.com/covela-saticon/musicassistant"

COPY __init__.py player.py provider.py manifest.json strings.json /tmp/covela-overlay/
COPY install_overlay.py /tmp/covela-overlay/install_overlay.py

# Deliberately do not reinstall the server, dependency wheels or FFmpeg.
RUN /app/venv/bin/python /tmp/covela-overlay/install_overlay.py && \
    rm -rf /tmp/covela-overlay
