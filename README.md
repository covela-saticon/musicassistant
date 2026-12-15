# Covela Music Assistant for Home Assistant

Install the app repository URL in Home Assistant:

`https://github.com/covela-saticon/musicassistant#covela-ha`

Covela Stable uses the original Music Assistant 2.10.16 image and applies only
the runtime changes from the tested server commit
`98c3bda7c1e3d77de5c53c044b9281aa4a5ebf46`.
Release 2.10.16-covela.6 includes native Frontier Silicon power for individual devices and Universal Groups, retaining the tested DLNA title updates for Spotify Connect and groups.
It starts normally from its container image, without installing a server
repository or dependencies on every restart.

The existing Music Assistant DEV SERVER can remain installed for development.
Stop other Music Assistant instances before running this app: they share host
network ports. Back up the data before migrating, and do not uninstall the
existing instance until you have verified the new one.

This release contains no personal instance data. See the app documentation.
