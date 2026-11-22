FROM busybox:1.36
COPY www /www
EXPOSE 8080
HEALTHCHECK --interval=2s --timeout=2s --retries=2 CMD curl -fsS http://127.0.0.1:8080/health || exit 1
CMD ["httpd", "-f", "-p", "8080", "-h", "/www"]
