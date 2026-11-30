FROM kindest/node:v1.32.2

RUN apt-get update -qq && \
    apt-get install -y -qq --no-install-recommends \
      wireguard-tools \
      iptables \
      lvm2 \
      thin-provisioning-tools \
      libdevmapper1.02.1 \
      curl \
      ca-certificates && \
    rm -rf /var/lib/apt/lists/*

# Pre-install gVisor (runsc + containerd-shim-runsc-v1)
ARG GVISOR_VERSION=latest
RUN ARCH=$(uname -m) && \
    URL="https://storage.googleapis.com/gvisor/releases/release/${GVISOR_VERSION}/${ARCH}" && \
    curl -fsSL "${URL}/runsc" -o /usr/local/bin/runsc && \
    curl -fsSL "${URL}/containerd-shim-runsc-v1" -o /usr/local/bin/containerd-shim-runsc-v1 && \
    chmod 755 /usr/local/bin/runsc /usr/local/bin/containerd-shim-runsc-v1
