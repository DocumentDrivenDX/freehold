FROM scratch
COPY --chmod=0444 ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
COPY --chmod=0555 router /router
ENTRYPOINT ["/router"]
CMD ["/run/router/config.json"]
