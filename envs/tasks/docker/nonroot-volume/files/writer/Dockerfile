FROM busybox:1.36
COPY write.sh /usr/local/bin/write.sh
RUN chmod 755 /usr/local/bin/write.sh
USER 1000:1000
CMD ["/usr/local/bin/write.sh"]
