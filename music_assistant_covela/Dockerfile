# The official stable base corresponds to source commit 6a730449f3b740f506fd8577c326f92f4dddcf1c.
FROM ghcr.io/music-assistant/server:2.10.16@sha256:438e425a7490754c6319e7fbacbbd409680922e22a10a991c6b4425101f9c3f6

ARG COVELA_VERSION=2.10.16.4
LABEL io.hass.version="${COVELA_VERSION}" \
      io.hass.name="Music Assistant" \
      io.hass.description="Custom-Anpassungen für Frontier-Boxen" \
      org.opencontainers.image.source="https://github.com/covela-saticon/musicassistant" \
      org.opencontainers.image.revision="98c3bda7c1e3d77de5c53c044b9281aa4a5ebf46" \
      io.covela.gapless.revision="ac46c081f1b949ecd3a8a93a0ed24b63de1f1f79"

COPY overlay/ /tmp/covela-overlay/
COPY install_overlay.py /tmp/install_covela_overlay.py
COPY test/test_pause_release.py /tmp/test_pause_release.py
COPY test/test_gapless_release.py /tmp/test_gapless_release.py
COPY test/test_frontier_power_release.py /tmp/test_frontier_power_release.py
COPY test/test_metadata_release.py /tmp/test_metadata_release.py
COPY test/test_frontier_native_group.py /tmp/test_frontier_native_group.py
RUN /app/venv/bin/python /tmp/install_covela_overlay.py && \
    /app/venv/bin/python -c "from music_assistant.controllers.streams.output_policy import OutputPolicy; from music_assistant.controllers.streams.controller import StreamsController; import music_assistant.providers.universal_group.player; import music_assistant.providers.spotify_connect.provider; import music_assistant.providers.radiobrowser" && \
    /app/venv/bin/python /tmp/test_pause_release.py && \
    /app/venv/bin/python /tmp/test_gapless_release.py && \
    /app/venv/bin/python /tmp/test_metadata_release.py && \
    /app/venv/bin/python /tmp/test_frontier_power_release.py && \
    /app/venv/bin/python /tmp/test_frontier_native_group.py && \
    rm -rf /tmp/covela-overlay /tmp/install_covela_overlay.py /tmp/test_pause_release.py /tmp/test_gapless_release.py /tmp/test_frontier_power_release.py /tmp/test_metadata_release.py /tmp/test_frontier_native_group.py
# Inherit the upstream production ENTRYPOINT and /data volume; never build on startup.
