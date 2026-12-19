FROM ghcr.io/music-assistant/server:2.10.16@sha256:438e425a7490754c6319e7fbacbbd409680922e22a10a991c6b4425101f9c3f6

ARG COVELA_VERSION=2.10.16.16
LABEL io.hass.version="${COVELA_VERSION}" \
      io.hass.name="Music Assistant Frontier" \
      io.hass.description="Native Frontier Silicon multiroom" \
      org.opencontainers.image.source="https://github.com/covela-saticon/musicassistant" \
      io.covela.base.revision="6a730449f3b740f506fd8577c326f92f4dddcf1c"

COPY overlay/ /tmp/frontier-overlay/
COPY install_provider.py /tmp/install_frontier_provider.py
COPY test/test_frontier_native.py /tmp/test_frontier_native.py
COPY test/test_wav_relay.py /tmp/test_wav_relay.py
COPY test/test_spotify_handoff.py /tmp/test_spotify_handoff.py
RUN /app/venv/bin/python /tmp/install_frontier_provider.py && \
    /app/venv/bin/python /tmp/test_frontier_native.py && \
    /app/venv/bin/python /tmp/test_wav_relay.py && \
    /app/venv/bin/python /tmp/test_spotify_handoff.py && \
    rm -rf /tmp/test_spotify_handoff.py /tmp/frontier-overlay /tmp/install_frontier_provider.py /tmp/test_frontier_native.py /tmp/test_wav_relay.py
