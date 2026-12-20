#!/usr/bin/env bash

# ============================================================
# TrustAgent Fabric 基础设施验证
#
# 验证内容：
# 1. 公共脚本及工具环境
# 2. 组织配置与业务身份数量
# 3. 五个 CA 的 Docker 网络与 TLS 连通性
#
# 本脚本只执行检查和查询。
# 不签发证书，不修改账本，不提交业务交易。
# ============================================================

set -Eeuo pipefail

SCRIPT_DIR="$(
    cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1
    pwd -P
)"

# 检查公共脚本语法。
bash -n "${SCRIPT_DIR}/common.sh"

# 加载公共函数。
source "${SCRIPT_DIR}/common.sh"

# ------------------------------------------------------------
# 公共环境检查
# ------------------------------------------------------------

verify_common_environment() {
    printf '\n===== COMMON ENVIRONMENT =====\n'

    initialize_common

    printf 'Fabric version: %s\n' "${FABRIC_VERSION}"
    printf 'Fabric CA version: %s\n' "${FABRIC_CA_VERSION}"
    printf 'Fabric channel: %s\n' "${FABRIC_CHANNEL}"
    printf 'Fabric chaincode: %s\n' "${FABRIC_CHAINCODE}"
    printf 'Fabric network: %s\n' "${FABRIC_NETWORK_NAME}"

    log_success "公共环境验证通过"
}

# ------------------------------------------------------------
# 组织配置检查
# ------------------------------------------------------------

verify_organizations() {
    printf '\n===== ORGANIZATION CONFIGURATION =====\n'

    local org_number
    local actual_msp
    local expected_msp
    local domain
    local ca_name
    local ca_host

    for org_number in 1 2 3 4; do
        actual_msp="$(get_org_msp_id "${org_number}")"
        expected_msp="Org${org_number}MSP"

        domain="$(get_org_domain "${org_number}")"
        ca_name="$(get_org_ca_name "${org_number}")"
        ca_host="$(get_org_ca_host "${org_number}")"

        [[ "${actual_msp}" == "${expected_msp}" ]] \
            || die "Org${org_number} MSP 配置不一致"

        printf 'Org%s MSP: %s\n' \
            "${org_number}" \
            "${actual_msp}"

        printf '  Domain: %s\n' "${domain}"
        printf '  CA name: %s\n' "${ca_name}"
        printf '  CA host: %s\n' "${ca_host}"
    done

    log_success "四个业务组织配置验证通过"
}

# ------------------------------------------------------------
# 身份数量检查
# ------------------------------------------------------------

verify_identity_counts() {
    printf '\n===== IDENTITY COUNTS =====\n'

    local organization_count
    local infrastructure_count
    local business_count
    local runtime_count
    local offline_count
    local unique_actor_count

    organization_count="$(
        jq -er '.organizations | length' \
            "${IDENTITIES_FILE}"
    )"

    infrastructure_count="$(
        jq -er '
            ([.organizations[].infrastructure_identities[]] | length)
            +
            (.ordering_organization.infrastructure_identities | length)
        ' "${IDENTITIES_FILE}"
    )"

    business_count="$(
        jq -er '
            [.organizations[].business_identities[]] | length
        ' "${IDENTITIES_FILE}"
    )"

    runtime_count="$(
        jq -er '
            [
                .organizations[].business_identities[]
                | select(.runtime_enabled == true)
            ] | length
        ' "${IDENTITIES_FILE}"
    )"

    offline_count="$(
        jq -er '
            [
                .organizations[].business_identities[]
                | select(.runtime_enabled == false)
            ] | length
        ' "${IDENTITIES_FILE}"
    )"

    unique_actor_count="$(
        jq -er '
            [.organizations[].business_identities[].actor_id]
            | unique
            | length
        ' "${IDENTITIES_FILE}"
    )"

    printf 'Business organizations: %s\n' \
        "${organization_count}"

    printf 'Infrastructure identities: %s\n' \
        "${infrastructure_count}"

    printf 'Business identities: %s\n' \
        "${business_count}"

    printf 'Runtime identities: %s\n' \
        "${runtime_count}"

    printf 'Offline identities: %s\n' \
        "${offline_count}"

    printf 'Unique actor IDs: %s\n' \
        "${unique_actor_count}"

    [[ "${organization_count}" == "4" ]] \
        || die "业务组织数量错误"

    [[ "${infrastructure_count}" == "10" ]] \
        || die "基础设施身份数量错误"

    [[ "${business_count}" == "10" ]] \
        || die "业务身份数量错误"

    [[ "${runtime_count}" == "9" ]] \
        || die "运行时身份数量错误"

    [[ "${offline_count}" == "1" ]] \
        || die "离线身份数量错误"

    [[ "${unique_actor_count}" == "${business_count}" ]] \
        || die "业务 actor_id 存在重复"

    log_success "身份数量及唯一性验证通过"
}

# ------------------------------------------------------------
# 单个 CA 连通性检查
# ------------------------------------------------------------

verify_ca() {
    local ca_directory="${1:?CA directory is required}"
    local ca_host="${2:?CA host is required}"
    local ca_name="${3:?CA name is required}"

    local tls_cert
    local ca_url
    local client_home
    local exit_code=0

    tls_cert="${FABRIC_CA_DATA_DIR}/${ca_directory}/tls-cert.pem"

    ca_url="https://${ca_host}:${CA_INTERNAL_PORT:-7054}"

    printf '\n===== CA: %s =====\n' "${ca_name}"
    printf 'Endpoint: %s\n' "${ca_url}"

    require_file "${tls_cert}"

    # 检查 TLS 证书是否能够正常解析。
    openssl x509 \
        -in "${tls_cert}" \
        -noout \
        -subject \
        -issuer \
        -dates

    # CA Client 的临时数据仅保存在工具容器内。
    client_home="$(mktemp -d)"

    # 使用 CA TLS 证书进行真实 HTTPS 请求。
    # 不关闭证书验证，不使用注册管理员凭据。
    fabric-ca-client getcainfo \
        -u "${ca_url}" \
        --caname "${ca_name}" \
        --tls.certfiles "${tls_cert}" \
        --home "${client_home}" \
        || exit_code=$?

    rm -rf -- "${client_home}"

    if (( exit_code != 0 )); then
        log_error "${ca_name} TLS 连通性验证失败"
        return "${exit_code}"
    fi

    log_success "${ca_name} TLS 连通性验证通过"
}

# ------------------------------------------------------------
# 五个 CA 连通性检查
# ------------------------------------------------------------

verify_all_cas() {
    printf '\n===== CA CONNECTIVITY =====\n'

    local passed=0
    local org_number
    local ca_host
    local ca_name

    require_env ORDERER_CA_HOST
    require_env ORDERER_CA_NAME

    verify_ca \
        "orderer" \
        "${ORDERER_CA_HOST}" \
        "${ORDERER_CA_NAME}"

    passed=$((passed + 1))

    for org_number in 1 2 3 4; do
        ca_host="$(get_org_ca_host "${org_number}")"
        ca_name="$(get_org_ca_name "${org_number}")"

        verify_ca \
            "org${org_number}" \
            "${ca_host}" \
            "${ca_name}"

        passed=$((passed + 1))
    done

    printf '\nCA TLS connectivity: %s/5\n' "${passed}"

    [[ "${passed}" == "5" ]] \
        || die "CA 连通性验证未全部通过"

    log_success "五个 CA 网络及 TLS 验证全部通过"
}

# ------------------------------------------------------------
# 主入口
# ------------------------------------------------------------

main() {
    printf '\n'
    printf '========================================\n'
    printf ' TrustAgent Fabric Bootstrap Verification\n'
    printf '========================================\n'

    verify_common_environment
    verify_organizations
    verify_identity_counts
    verify_all_cas

    printf '\n'
    printf '========================================\n'
    printf ' BOOTSTRAP VERIFICATION PASSED\n'
    printf '========================================\n'
}

main "$@"