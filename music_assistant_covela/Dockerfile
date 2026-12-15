# The official stable base corresponds to source commit 6a730449f3b740f506fd8577c326f92f4dddcf1c.
FROM ghcr.io/music-assistant/server:2.10.16

ARG COVELA_VERSION=2.10.16-covela.3
LABEL io.hass.version="${COVELA_VERSION}" \
      io.hass.name="Music Assistant Covela Stable" \
      io.hass.description="Music Assistant with Covela source-aware output and Spotify Connect fixes" \
      org.opencontainers.image.source="https://github.com/covela-saticon/musicassistant" \
      org.opencontainers.image.revision="ed1c47c54d543b25bff70d07a2194389e8b1c1a2"

COPY overlay/ /tmp/covela-overlay/
COPY install_overlay.py /tmp/install_covela_overlay.py
RUN /app/venv/bin/python /tmp/install_covela_overlay.py && \
    /app/venv/bin/python -c "from music_assistant.controllers.streams.output_policy import OutputPolicy; from music_assistant.controllers.streams.controller import StreamsController; import music_assistant.providers.universal_group.player; import music_assistant.providers.spotify_connect.provider; import music_assistant.providers.radiobrowser" && \
    rm -rf /tmp/covela-overlay /tmp/install_covela_overlay.py
# Inherit the upstream production ENTRYPOINT and /data volume; never build on startup.
