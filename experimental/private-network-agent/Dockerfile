# Build Linux static private-agent and frpc outside this image first.
# No privileged container or NET_ADMIN capability required.
FROM scratch
COPY private-agent /private-agent
COPY frpc /usr/local/lib/md-next-private/frpc
COPY ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
USER 65532:65532
VOLUME ["/etc/md-next-private", "/var/lib/md-next-agent", "/tmp"]
EXPOSE 8080
ENTRYPOINT ["/private-agent", "-config", "/etc/md-next-private/agent.json", "-web-listen", ":8080", "-state", "/var/lib/md-next-agent"]
