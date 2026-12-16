# Only an official, unmodified MA 2.11 RC10 server; no core overlay.
FROM ghcr.io/music-assistant/server:2.11.0rc10

ARG COVELA_VERSION=2.11.0rc10-frontier.modules.2
LABEL io.hass.version="${COVELA_VERSION}" \
      io.hass.name="Music Assistant Frontier Modules DEV" \
      io.hass.description="Separate MA 2.11 community-provider test instance" \
      org.opencontainers.image.source="https://github.com/covela-saticon/musicassistant"

ENV PYTHONDEVMODE=1
COPY frontier_silicon/ /opt/covela-providers/frontier_silicon/
COPY frontier_block_profile/ /opt/covela-providers/frontier_block_profile/
COPY tests/ /tmp/covela-tests/
RUN /app/venv/bin/python -c "import json; d=json.load(open('/app/build_info.json')); assert d['version']=='2.11.0rc10',d; assert d['revision'].startswith('a029e61'),d" && \
    PYTHONPATH=/opt/covela-providers /app/venv/bin/python -m unittest discover -s /tmp/covela-tests -v && \
    /app/venv/bin/python -c "from pathlib import Path; from music_assistant.controllers.community_catalog.loader import _provider_folders; assert Path('/opt/covela-providers/frontier_silicon') in _provider_folders(Path('/opt/covela-providers'))" && \
    rm -rf /tmp/covela-tests

# The upstream entrypoint still manages /data. Only supported loader flags are added.
CMD ["--dev-providers-dir", "/opt/covela-providers"]
