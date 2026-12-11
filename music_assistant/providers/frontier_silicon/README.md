# Frontier Silicon (UNDOK)

Enable **Frontier Silicon (UNDOK)** under Music Assistant's player providers. Use the network remote PIN configured on the radios. The default PIN is `1234`. Discovery uses SSDP, so the server must be able to receive discovery replies from the radios and reach their HTTP endpoints. The provider currently uses one PIN for all discovered radios.

The provider reads each radio's role, group ID and group name from Frontier's local FSAPI. Music Assistant shows an existing group on its leader, with the detected clients as synced members. Group membership is refreshed as radios are polled. Create groups in UNDOK. Music Assistant can add or remove radios from an existing group. Only discovered, available radios are shown as members.

For existing groups, enable Music Assistant's standard DLNA provider. Frontier reports the group topology, and Music Assistant uses the DLNA output linked to the group leader by its renderer UUID. Standalone radios can also play through the Frontier provider. Whether the group distributes that source to its clients depends on device firmware. Radios without a discoverable DLNA renderer can still report their group and expose native controls.
