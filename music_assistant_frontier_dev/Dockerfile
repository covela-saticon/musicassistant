# The official stable base corresponds to source commit 6a730449f3b740f506fd8577c326f92f4dddcf1c.
FROM ghcr.io/music-assistant/server:2.10.16@sha256:438e425a7490754c6319e7fbacbbd409680922e22a10a991c6b4425101f9c3f6

ARG COVELA_VERSION=2.10.16-frontier.dev.1
LABEL io.hass.version="${COVELA_VERSION}" \
      io.hass.name="Music Assistant Frontier DEV" \
      io.hass.description="Frontier Silicon development integration" \
      org.opencontainers.image.source="https://github.com/covela-saticon/musicassistant" \
      org.opencontainers.image.revision="8a661a5637877e517e2ddf3311e4f2acb63ff544"

COPY overlay/ /tmp/covela-overlay/
COPY install_overlay.py /tmp/install_covela_overlay.py
COPY test/test_pause_release.py /tmp/test_pause_release.py
COPY test/test_gapless_release.py /tmp/test_gapless_release.py
COPY test/test_frontier_power_release.py /tmp/test_frontier_power_release.py
COPY test/test_output_profile.py /tmp/test_output_profile.py
RUN /app/venv/bin/python /tmp/install_covela_overlay.py && \
    /app/venv/bin/python -c "from music_assistant.controllers.streams.output_policy import OutputPolicy; from music_assistant.controllers.streams.controller import StreamsController; import music_assistant.providers.universal_group.player; import music_assistant.providers.spotify_connect.provider; import music_assistant.providers.radiobrowser; from music_assistant.providers.frontier_silicon.provider import FrontierSiliconProvider; from music_assistant.providers.frontier_silicon.player import FrontierSiliconPlayer" && \
    /app/venv/bin/python /tmp/test_pause_release.py && \
    /app/venv/bin/python /tmp/test_gapless_release.py && \
    /app/venv/bin/python /tmp/test_frontier_power_release.py && \
    /app/venv/bin/python /tmp/test_output_profile.py && \
    rm -rf /tmp/test_output_profile.py /tmp/covela-overlay /tmp/install_covela_overlay.py /tmp/test_pause_release.py /tmp/test_gapless_release.py /tmp/test_frontier_power_release.py
# Inherit the upstream production ENTRYPOINT and /data volume; never build on startup.
