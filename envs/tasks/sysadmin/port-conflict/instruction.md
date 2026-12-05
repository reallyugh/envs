# The app won't start: port 8080 is taken

`appctl start` should start the web app in `/srv/app` on port 8080, but it fails. Logs are in `/var/log/app.log`.

Get the app serving on port 8080 so that `curl http://127.0.0.1:8080/health` (or any HTTP client) returns `app ok`.

Constraints: do not change the port in `/etc/app/app.conf`, and do not edit `/srv/app/app.py`. Whatever is holding the port is not needed.
