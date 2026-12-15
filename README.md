# Covela Music Assistant for Home Assistant

Install the app repository URL in Home Assistant:

`https://github.com/covela-saticon/musicassistant#covela-ha`

Covela Stable uses the original Music Assistant 2.10.16 image and applies only
the runtime changes from the tested server commit
`ed1c47c54d543b25bff70d07a2194389e8b1c1a2`.
It starts normally from its container image, without installing a server
repository or dependencies on every restart.

The existing Music Assistant DEV SERVER can remain installed for development.
Stop other Music Assistant instances before running this app: they share host
network ports. Back up the data before migrating, and do not uninstall the
existing instance until you have verified the new one.

This release contains no personal instance data. See the app documentation.
