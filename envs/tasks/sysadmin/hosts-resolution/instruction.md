# dbcheck says the database address is wrong

`dbcheck` (in `/usr/local/bin`) checks that the hostname the app uses for its database resolves to the address in `/etc/app/db.env`. It currently fails.

Fix name resolution on this machine so `dbcheck` passes. Do not edit `dbcheck` or `/etc/app/db.env`, and don't remove the other entries in `/etc/hosts`.
