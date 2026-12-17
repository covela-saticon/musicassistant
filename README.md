# Music Assistant Covela2 – 2.11

Separate Home Assistant app **in development**, based on official MA 2.11.0
(`dd04057ff91fbfa138bbf52853fe99013a82f65e`). Does not modify the existing
Covela Stable, Meta Test or upstream Universal Group provider.

The goal is to preserve the known-good Covela Meta Test
(`ca53b6587291f59f3af6cc9023c528b82311f888`) while making future ports small
and verifiable. See [PORTING.md](PORTING.md) for the actual parity matrix,
upgrade procedure and acceptance tests. **Do not migrate production to this
initial development milestone yet.**

## Layout
- `providers/frontier_silicon`: native FSAPI control, editable automatic Frontier/Block audio defaults,
  metadata forwarding and narrowly scoped 24-bit policy.
- `providers/covela_universal_group`: separate group domain, derived from
  upstream; original remains available.
- `patches/edits.json`: exact, unique-context server hooks; entry mismatch
  aborts a build, not a silent fallback.
- `scripts/install.py`: build-time installation, no boot-time rebuild.
- `tests/`: regression tests executed in the actual official Docker image.
- `music_assistant_covela1/`: isolated Home Assistant app and version.

Repository: `https://github.com/covela-saticon/musicassistant#covela1-2.11`.
Stop other MA instances before testing (host networking, discovery and ports
can conflict). Never reuse the working app's live database.
 
Covela2 is an update of the same app slug and branch; no new data directory.

Frontier does not hide any playback settings. Defaults apply only when no explicit user setting exists.
