# The solver image: everything that runs in batch. Interactive tools are installed natively.
# Built from Debian's signed packages plus two pinned, checksummed downloads, for amd64 and arm64.
# Nothing here is specific to one laptop, so the same image can run on a cloud backend later.
FROM debian:12-slim
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl \
      ngspice gmsh calculix-ccx openfoam openmpi-bin openssh-client openems python3-openems \
      python3 python3-numpy python3-h5py python3-matplotlib \
      libgdiplus libicu72 && \
    rm -rf /var/lib/apt/lists/*

ARG TARGETARCH
RUN set -eu; cd /tmp; \
    arch="${TARGETARCH:-$(dpkg --print-architecture)}"; \
    case "$arch" in \
      amd64) ren=renode-1.17.1.linux-portable.tar.gz; rsum=ac94177678f0ad8f76f0a95bb1b8ad666b448d9a71545b1a06c80b3a847f8d9c; \
             fr=freerouting-cli-2.6.0-linux-x64.tar.gz; fsum=dafccebde17577c6752e755eaba40504a6b37df03842b57be8b1bc9d17132445 ;; \
      arm64) ren=renode-1.17.1.linux-arm64-portable.tar.gz; rsum=b5f3a084a760d9efb27655bf0e6e030b81a1265801ea1104e0fdf0ca43b5100e; \
             fr=freerouting-cli-2.6.0-linux-arm64.tar.gz; fsum=fdbe82a36a1ae1e937819670630cfb5d05e6844850afc0144792e5d6c4ca9ab5 ;; \
      *) echo "no Renode or FreeRouting build for $arch" >&2; exit 1 ;; \
    esac; \
    curl -fsSL --retry 3 -o ren.tgz "https://github.com/renode/renode/releases/download/v1.17.1/$ren"; \
    curl -fsSL --retry 3 -o fr.tgz "https://github.com/freerouting/freerouting/releases/download/v2.6.0/$fr"; \
    echo "$rsum  ren.tgz" | sha256sum -c -; echo "$fsum  fr.tgz" | sha256sum -c -; \
    mkdir -p /opt/renode /opt/freerouting; \
    tar xzf ren.tgz -C /opt/renode --strip-components=1; tar xzf fr.tgz -C /opt/freerouting; \
    rm -f ren.tgz fr.tgz; ls /opt/renode | head -30; find /opt/freerouting -maxdepth 4 | head -30
RUN ln -s /opt/renode/renode /usr/local/bin/renode && \
    fr="$(find /opt/freerouting -type f -name 'freerouting*' -perm -u+x | head -1)" && [ -n "$fr" ] && ln -s "$fr" /usr/local/bin/freerouting
# Debian 12's openEMS uses names its numpy has dropped, so every port fails without this
RUN sed -i -E 's/\bnp\.(float|int)\b/\1/g' /usr/lib/python3/dist-packages/openEMS/ports.py
ENV HOME=/tmp WM_PROJECT_DIR=/usr/share/openfoam
WORKDIR /work
