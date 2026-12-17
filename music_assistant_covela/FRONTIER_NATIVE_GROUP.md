# Native Frontier group test – 2.10.16.4

## Scope

This is stage 1 of native grouping, not a replacement for the existing Universal
Group Player. Playback targets the **existing** DLNA player representing the
Frontier group server, exactly as with a standalone device. No synthetic group
queue, no additional stream server, and no modification of existing player
settings. Create/dissolve the physical group in UNDOK for this test.

## Why this test

UNDOK 3.3.36 selects the device with native group state SERVER (2); clients
have state CLIENT (1), and ungrouped devices state NO_GROUP (0).
The distributed audio is handled by Frontier's internal AudioSync path.
The Block VR-120 firmware has a distinct client playback display, including
the localized "Spielt vom" text. The server's metadata is therefore not
evidence of identical metadata at every member.

The optional provider performs only allowlisted FSAPI GET requests on already
recognized Frontier DLNA devices, using the same recognition rules and
default PIN as the power integration. No SET, no discovery of arbitrary IPs,
no regular background polling. Values are read separately per device; the
group ID and role are checked again at the end. The track name is rechecked
to avoid combining data from two tracks. Unknown values remain unknown.
The actual duration and position numbers are retained as reported by FSAPI,
without conversion or guessing. Cover URLs are never logged; the test
reports presence and equality instead.

## Test procedure

1. Back up the Music Assistant app and its data using Home Assistant.
2. Install the update only once the image build and regression tests pass.
3. Add the optional player provider **Frontier Native Group (Test)**.
4. Create a native group in UNDOK. Keep the existing MA Universal Group
   idle. Play a known track directly on the native group's server (the
   existing MA individual player; do not select the MA Universal Group).
5. In provider settings click **Native Frontier-Gruppen prüfen**. The result
   identifies the server and detected clients. In the MA server log, search
   for `Frontier native group test:` to see the per-device field comparison.
6. Repeat for Tidal, NFS, Spotify Connect, and a title transition. Check
   both physical displays and UNDOK. Only share the relevant test result;
   it contains track and device names. A zero value is retained separately
   from an unsupported or unreadable node.

To stop the experiment, remove the optional provider and dissolve the group
in UNDOK. The existing MA groups and queues were not modified by the probe.

## Rollback

Base: 2.10.16.3, source commit
`5ba8ff4616b48368effccdebd3d072c5d1a40f52`, preserved on
`backup/custom-frontier-2.10.16.3-before-native-group`.
The original version/image tag is not overwritten. The upstream MA image
digest, its database schema, app slug, existing permissions and settings
are unchanged. Restore the Home Assistant app backup to return to the
exact original version and data. A restore also discards changes made since
the backup. A Git branch is not a database backup.

## Follow-up

Only after a hardware test confirms server/client state and metadata, decide
whether to add a separate selectable logical group player or use the existing
server identity. Do not copy the Universal Group's forced flow path into the
native group. Automatic group creation and member control are not included
in this read-only test.
