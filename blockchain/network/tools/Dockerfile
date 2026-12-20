# Fabric CLI 和 CA Client 使用与正式网络一致的版本。
ARG FABRIC_VERSION=2.5.16
ARG FABRIC_CA_VERSION=1.5.15

# 直接从已下载的官方镜像提取程序。
FROM hyperledger/fabric-peer:${FABRIC_VERSION} AS fabric-peer

FROM hyperledger/fabric-orderer:${FABRIC_VERSION} AS fabric-orderer

FROM hyperledger/fabric-ca:${FABRIC_CA_VERSION} AS fabric-ca

# 下载官方 Fabric CLI 发布包。
FROM ubuntu:24.04 AS fabric-cli-download

ARG FABRIC_VERSION
ARG TARGETARCH

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        tar \
    && rm -rf /var/lib/apt/lists/*

RUN set -eux; \
    architecture="${TARGETARCH:-amd64}"; \
    case "${architecture}" in \
        amd64|arm64) ;; \
        *) echo "Unsupported architecture: ${architecture}"; exit 1 ;; \
    esac; \
    archive="hyperledger-fabric-linux-${architecture}-${FABRIC_VERSION}.tar.gz"; \
    curl --fail --location \
        --retry 3 \
        --connect-timeout 30 \
        "https://github.com/hyperledger/fabric/releases/download/v${FABRIC_VERSION}/${archive}" \
        --output /tmp/fabric.tar.gz; \
    mkdir -p /opt/fabric; \
    tar -xzf /tmp/fabric.tar.gz -C /opt/fabric; \
    rm -f /tmp/fabric.tar.gz; \
    test -x /opt/fabric/bin/configtxgen; \
    test -x /opt/fabric/bin/osnadmin

# 最终工具容器。
FROM ubuntu:24.04

ARG FABRIC_VERSION
ARG FABRIC_CA_VERSION

LABEL org.opencontainers.image.title="TrustAgent Fabric Tools"
LABEL org.opencontainers.image.description="Fabric CLI tools for the TrustAgent development network"
LABEL org.opencontainers.image.version="${FABRIC_VERSION}"

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        bash \
        ca-certificates \
        coreutils \
        curl \
        findutils \
        jq \
        openssl \
        python3 \
        tar \
    && rm -rf /var/lib/apt/lists/*

# Fabric 官方 CLI。
COPY --from=fabric-cli-download /opt/fabric/bin/ /usr/local/bin/
COPY --from=fabric-cli-download /opt/fabric/config/ /etc/hyperledger/fabric/

# 与实际节点镜像一致的程序。
COPY --from=fabric-peer /usr/local/bin/peer /usr/local/bin/peer
COPY --from=fabric-orderer /usr/local/bin/orderer /usr/local/bin/orderer
COPY --from=fabric-ca /usr/local/bin/fabric-ca-client /usr/local/bin/fabric-ca-client

ENV FABRIC_CFG_PATH=/etc/hyperledger/fabric
ENV FABRIC_VERSION=${FABRIC_VERSION}
ENV FABRIC_CA_VERSION=${FABRIC_CA_VERSION}

WORKDIR /workspace/blockchain/network

RUN peer version \
    && orderer version \
    && configtxgen --version \
    && fabric-ca-client version \
    && jq --version \
    && python3 --version

CMD ["bash"]