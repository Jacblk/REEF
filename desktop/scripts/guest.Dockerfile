# Only the allowlisted guest overlay, this file and the assembler enter the build context.
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 AS system
RUN apt-get update --error-on=any && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends mmdebstrap grub-pc-bin e2fsprogs python3 ca-certificates xz-utils

ARG PACKAGES
RUN --mount=type=secret,id=tls,mode=0444 mmdebstrap --aptopt="Acquire::https::CaInfo \"/run/secrets/tls\";" --mode=root --format=directory --variant=minbase --architectures=amd64 \
  --include="$PACKAGES" \
  --customize-hook='rm -f "$1"/etc/hostname "$1"/etc/resolv.conf "$1"/etc/.resolv.conf.systemd-resolved.bak "$1"/run/systemd/resolve/stub-resolv.conf' \
  trixie /system "deb https://deb.debian.org/debian trixie main" "deb https://deb.debian.org/debian trixie-updates main" "deb https://deb.debian.org/debian-security trixie-security main"

# Include Debian sources for the exact binaries and their Built-Using dependencies.
FROM system AS sources
RUN --mount=type=secret,id=tls,mode=0444 set -eu; \
    sed 's/^deb /deb-src /' /system/etc/apt/sources.list > /etc/apt/sources.list; \
    rm -f /etc/apt/sources.list.d/debian.sources; \
    apt-get -o Acquire::https::CaInfo=/run/secrets/tls update --error-on=any; \
    { chroot /system dpkg-query -W -f='${source:Package}=${source:Version}\n'; \
      chroot /system dpkg-query -W -f='${Built-Using}\n' | tr ',' '\n' | sed -En 's/^ *([^ ]+) \(= ([^ ]+)\)$/\1=\2/p'; } | sort -u > /versions; \
    mkdir /sources; cd /sources; chown _apt .; \
    xargs -a /versions apt-get -o Acquire::https::CaInfo=/run/secrets/tls --only-source --download-only source; \
    cp /versions /sources/packages.txt; tar --sort=name --owner=0 --group=0 -cf /debian-sources.tar .

FROM system AS notices
RUN --network=none chroot /system sh -ec ' \
    for package in $(dpkg-query -W -f="\${Package}\\n"); do \
        test -s "/usr/share/doc/$package/copyright" || { echo "Missing notice for $package" >&2; exit 1; }; \
    done; \
    for file in /usr/share/doc/*/copyright /usr/share/common-licenses/*; do \
        printf "\\n### %s\\n\\n" "$file"; sed "s/^/    /" "$file"; \
    done' > /debian-notices.md

FROM system AS disk
COPY reef.tar assemble_guest.py /
RUN --network=none python3 -IB /assemble_guest.py

FROM scratch
COPY --from=disk /output/ /guest/
COPY --from=sources /debian-sources.tar /Reef-Debian-sources.tar
COPY --from=notices /debian-notices.md /debian-notices.md
