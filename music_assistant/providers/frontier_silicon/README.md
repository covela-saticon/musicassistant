# Frontier Silicon (UNDOK)

Enable **Frontier Silicon (UNDOK)** under Music Assistant's player providers. Use the network remote PIN configured on the radios. The default PIN is `1234`. Discovery uses SSDP, so the server must be able to receive discovery replies from the radios and reach their HTTP endpoints. The provider currently uses one PIN for all discovered radios.

The provider reads each radio's role, group ID and group name from Frontier's local FSAPI. Music Assistant shows an existing group on its leader, with the detected clients as synced members. Group membership is refreshed as radios are polled. Create a named group through the Frontier provider in Music Assistant, or add radios through the controls of a compatible player. The first radio selected for a named group becomes its leader. Music Assistant sends group changes directly to the radios over FSAPI. Groups created in UNDOK are also detected. Only discovered, available radios are shown as members.

Music Assistant sends its audio to the group leader's DLNA MediaRenderer using the renderer UUID advertised by FSAPI. Whether the group distributes that source to its clients depends on device firmware. Radios without a discoverable DLNA renderer can still report their group and expose native controls.
