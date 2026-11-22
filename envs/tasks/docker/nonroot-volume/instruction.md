# The writer container can't write to its volume

`docker run --rm -v appdata:/data writer:1` fails with a permission error. The image is built from `/work/writer` and runs as uid 1000.

Fix it so that command succeeds and leaves `last-run.txt` in the `appdata` volume. The container must keep running as uid 1000: don't change the `USER` line and don't add `--user` or `--privileged` to the run command. Keep the data that's already in the volume.
