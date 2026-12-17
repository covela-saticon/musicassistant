# Pinned official MA release; no runtime installation or compilation of our changes.
FROM ghcr.io/music-assistant/server:2.11.0
ARG COVELA_VERSION=2.11.0-covela2.1
LABEL io.hass.version="${COVELA_VERSION}" \
      io.hass.name="Music Assistant Covela2 – 2.11" \
      io.hass.description="Separate MA 2.11.0 Covela development instance" \
      org.opencontainers.image.source="https://github.com/covela-saticon/musicassistant"
COPY providers/ /tmp/covela/providers/
COPY patches/ /tmp/covela/patches/
COPY scripts/ /tmp/covela/scripts/
COPY tests/ /tmp/covela/tests/
RUN /app/venv/bin/python -c "import json; d=json.load(open('/app/build_info.json')); assert d['version']=='2.11.0',d; assert d['revision'].startswith('dd04057'),d" && \
    /app/venv/bin/python /tmp/covela/scripts/install.py "$(/app/venv/bin/python -c 'import pathlib,music_assistant; print(pathlib.Path(music_assistant.__file__).parent)')" && \
    /app/venv/bin/python -m unittest discover -s /tmp/covela/tests -v && \
    rm -rf /tmp/covela
