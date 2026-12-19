#!/usr/bin/env bash

# ============================================================
# TrustAgent Fabric 身份材料验证
#
# 使用方式：
#   bash scripts/verify-identities.sh infrastructure
#   bash scripts/verify-identities.sh business
#
# 验证内容：
#   证书有效期
#   CA 信任链
#   证书与私钥匹配
#   NodeOUs 配置
#   节点 TLS 主机名
#   业务身份自定义属性
#
# 本脚本只读取身份材料，不修改证书和私钥。
# ============================================================

set -Eeuo pipefail

SCRIPT_DIR="$(
    cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1
    pwd -P
)"

source "${SCRIPT_DIR}/common.sh"

MSP_PASSED=0
TLS_PASSED=0
ORG_MSP_PASSED=0
BUSINESS_PASSED=0

# ------------------------------------------------------------
# 文件定位
# ------------------------------------------------------------

find_single_file() {
    local directory="${1:?Directory is required}"
    local -a files=()

    require_directory "${directory}"

    mapfile -t files < <(
        find "${directory}" \
            -maxdepth 1 \
            -type f \
            -print
    )

    [[ "${#files[@]}" -eq 1 ]] \
        || die "目录中的文件数量不为 1：${directory}"

    printf '%s\n' "${files[0]}"
}

# ------------------------------------------------------------
# 证书与私钥匹配验证
# ------------------------------------------------------------

verify_certificate_key_pair() {
    local certificate="${1:?Certificate is required}"
    local private_key="${2:?Private key is required}"

    require_file "${certificate}"
    require_file "${private_key}"

    local certificate_public_key
    local private_public_key

    certificate_public_key="$(
        openssl x509 \
            -in "${certificate}" \
            -pubkey \
            -noout \
            | openssl pkey \
                -pubin \
                -outform DER \
            | sha256sum
    )"

    private_public_key="$(
        openssl pkey \
            -in "${private_key}" \
            -pubout \
            -outform DER \
            | sha256sum
    )"

    [[ "${certificate_public_key}" == "${private_public_key}" ]] \
        || die "证书与私钥不匹配：${certificate}"
}

# ------------------------------------------------------------
# 证书有效期与信任链验证
# ------------------------------------------------------------

verify_certificate_chain() {
    local certificate="${1:?Certificate is required}"
    local ca_certificate="${2:?CA certificate is required}"

    require_file "${certificate}"
    require_file "${ca_certificate}"

    openssl x509 \
        -in "${certificate}" \
        -checkend 0 \
        -noout \
        >/dev/null

    openssl verify \
        -CAfile "${ca_certificate}" \
        "${certificate}" \
        >/dev/null
}

# ------------------------------------------------------------
# MSP NodeOUs 配置验证
# ------------------------------------------------------------

verify_node_ou_config() {
    local msp_directory="${1:?MSP directory is required}"

    local config_file="${msp_directory}/config.yaml"

    require_file "${config_file}"

    grep -Eq \
        '^[[:space:]]*Enable:[[:space:]]*true' \
        "${config_file}" \
        || die "NodeOUs 未启用：${msp_directory}"

    local identifier

    for identifier in \
        ClientOUIdentifier \
        PeerOUIdentifier \
        AdminOUIdentifier \
        OrdererOUIdentifier
    do
        grep -q "${identifier}:" "${config_file}" \
            || die "缺少 NodeOU 配置：${identifier}"
    done

    local certificate_path

    while IFS= read -r certificate_path; do
        require_file "${msp_directory}/${certificate_path}"
    done < <(
        awk '$1 == "Certificate:" {print $2}' \
            "${config_file}"
    )
}

# ------------------------------------------------------------
# Enrollment MSP 验证
# ------------------------------------------------------------

verify_local_msp() {
    local label="${1:?Identity label is required}"
    local msp_directory="${2:?MSP directory is required}"
    local expected_ou="${3:?Expected OU is required}"
    local trusted_root="${4:?Trusted root CA is required}"

    local certificate
    local private_key
    local ca_certificate
    local subject

    certificate="$(
        find_single_file "${msp_directory}/signcerts"
    )"

    private_key="$(
        find_single_file "${msp_directory}/keystore"
    )"

    ca_certificate="$(
        find_single_file "${msp_directory}/cacerts"
    )"

    verify_certificate_chain \
        "${certificate}" \
        "${trusted_root}"

    # 确认本地 MSP 使用的根证书与组织根证书一致。
    local local_fingerprint
    local trusted_fingerprint

    local_fingerprint="$(
        openssl x509 \
            -in "${ca_certificate}" \
            -noout \
            -fingerprint \
            -sha256
    )"

    trusted_fingerprint="$(
        openssl x509 \
            -in "${trusted_root}" \
            -noout \
            -fingerprint \
            -sha256
    )"

    [[ "${local_fingerprint}" == "${trusted_fingerprint}" ]] \
        || die "MSP 根证书与组织根证书不一致：${label}"

    verify_certificate_key_pair \
        "${certificate}" \
        "${private_key}"

    verify_node_ou_config "${msp_directory}"

    subject="$(
        openssl x509 \
            -in "${certificate}" \
            -noout \
            -subject \
            -nameopt RFC2253
    )"

    if ! grep -Eq \
        "(^subject=|,)OU=${expected_ou}(,|$)" \
        <<< "${subject}"; then
        die "证书 OU 不符合预期：${label}"
    fi

    printf '[PASS] MSP: %s (OU=%s)\n' \
        "${label}" \
        "${expected_ou}"

    MSP_PASSED=$((MSP_PASSED + 1))
}

# ------------------------------------------------------------
# 组织级 MSP 验证
# ------------------------------------------------------------

verify_organization_msp() {
    local label="${1:?Organization label is required}"
    local msp_directory="${2:?MSP directory is required}"

    require_file "${msp_directory}/cacerts/ca-cert.pem"
    require_file "${msp_directory}/tlscacerts/tlsca-cert.pem"

    verify_node_ou_config "${msp_directory}"

    openssl x509 \
        -in "${msp_directory}/cacerts/ca-cert.pem" \
        -checkend 0 \
        -noout \
        >/dev/null

    openssl x509 \
        -in "${msp_directory}/tlscacerts/tlsca-cert.pem" \
        -checkend 0 \
        -noout \
        >/dev/null

    # 组织级 MSP 是公开信任材料，不应包含私钥。
    if [[ -d "${msp_directory}/keystore" ]]; then
        if [[ -n "$(
            find "${msp_directory}/keystore" \
                -type f -print -quit
        )" ]]; then
            die "组织级 MSP 不应包含私钥：${label}"
        fi
    fi

    printf '[PASS] Organization MSP: %s\n' \
        "${label}"

    ORG_MSP_PASSED=$((ORG_MSP_PASSED + 1))
}

# ------------------------------------------------------------
# TLS 验证
# ------------------------------------------------------------

verify_tls() {
    local label="${1:?TLS label is required}"
    local tls_directory="${2:?TLS directory is required}"
    local expected_host="${3:?Expected host is required}"
    local trusted_root="${4:?Trusted TLS root is required}"

    local certificate="${tls_directory}/server.crt"
    local private_key="${tls_directory}/server.key"
    local ca_certificate="${tls_directory}/ca.crt"

    require_file "${certificate}"
    require_file "${private_key}"
    require_file "${ca_certificate}"

    verify_certificate_chain \
        "${certificate}" \
        "${trusted_root}"

    verify_certificate_key_pair \
        "${certificate}" \
        "${private_key}"

    openssl verify \
        -CAfile "${ca_certificate}" \
        -verify_hostname "${expected_host}" \
        "${certificate}" \
        >/dev/null

    printf '[PASS] TLS: %s (%s)\n' \
        "${label}" \
        "${expected_host}"

    TLS_PASSED=$((TLS_PASSED + 1))
}

# ------------------------------------------------------------
# 业务证书属性验证
# ------------------------------------------------------------

verify_business_attributes() {
    local certificate="${1:?Certificate is required}"
    local expected_role="${2:?Expected role is required}"
    local expected_actor_id="${3:?Expected actor ID is required}"

    require_file "${certificate}"

    # Fabric CA 自定义属性证书扩展 OID：
    # 1.2.3.4.5.6.7.8.1
    #
    # 扩展内容包含 attrs JSON 对象。
    # 这里通过 OpenSSL 提取扩展内容，再使用 Python
    # 验证 role 和 actor_id 的精确值。

    python3 - \
        "${certificate}" \
        "${expected_role}" \
        "${expected_actor_id}" <<'PY'
import json
import subprocess
import sys

certificate, expected_role, expected_actor_id = sys.argv[1:]

result = subprocess.run(
    [
        "openssl",
        "x509",
        "-in",
        certificate,
        "-noout",
        "-text",
    ],
    check=True,
    capture_output=True,
    text=True,
)

oid = "1.2.3.4.5.6.7.8.1:"
text = result.stdout

if oid not in text:
    raise SystemExit("Fabric CA attribute extension missing")

extension = text.split(oid, 1)[1]

start = extension.find("{")

if start < 0:
    raise SystemExit("Fabric CA attribute JSON missing")

try:
    payload, _ = json.JSONDecoder().raw_decode(
        extension[start:]
    )
except json.JSONDecodeError as exc:
    raise SystemExit(
        f"Invalid Fabric CA attribute JSON: {exc}"
    )

attributes = payload.get("attrs")

if not isinstance(attributes, dict):
    raise SystemExit("Invalid Fabric CA attribute object")

if attributes.get("trustagent.role") != expected_role:
    raise SystemExit("trustagent.role mismatch")

if attributes.get("trustagent.actor_id") != expected_actor_id:
    raise SystemExit("trustagent.actor_id mismatch")

print(
    "[PASS] Attributes: "
    f"role={expected_role}, "
    f"actor_id={expected_actor_id}"
)
PY

    BUSINESS_PASSED=$((BUSINESS_PASSED + 1))
}

# ------------------------------------------------------------
# 排序组织验证
# ------------------------------------------------------------

verify_orderer_infrastructure() {
    printf '\n===== ORDERER INFRASTRUCTURE =====\n'

    local org_directory

    org_directory="${ORGANIZATIONS_DIR}/ordererOrganizations/trustagent"

    local org_msp="${org_directory}/msp"

    local root_ca="${org_msp}/cacerts/ca-cert.pem"
    local tls_root="${org_msp}/tlscacerts/tlsca-cert.pem"

    local admin_directory="${org_directory}/users/Admin@trustagent"
    local node_directory="${org_directory}/orderers/${ORDERER_HOST}"

    verify_organization_msp \
        "OrdererMSP" \
        "${org_msp}"

    verify_local_msp \
        "Orderer admin" \
        "${admin_directory}/msp" \
        "admin" \
        "${root_ca}"

    verify_local_msp \
        "Orderer node" \
        "${node_directory}/msp" \
        "orderer" \
        "${root_ca}"

    verify_tls \
        "Orderer node" \
        "${node_directory}/tls" \
        "${ORDERER_HOST}" \
        "${tls_root}"

    verify_tls \
        "Orderer admin" \
        "${admin_directory}/tls" \
        "orderer-admin.trustagent" \
        "${tls_root}"

    # 排序管理客户端证书还需要支持 TLS 客户端用途。
    openssl verify \
        -CAfile "${tls_root}" \
        -purpose sslclient \
        "${admin_directory}/tls/server.crt" \
        >/dev/null

    printf '[PASS] Orderer admin TLS client purpose\n'
}

# ------------------------------------------------------------
# Peer 组织验证
# ------------------------------------------------------------

verify_peer_org_infrastructure() {
    local org_number="${1:?Organization number is required}"

    validate_org_number "${org_number}"

    printf '\n===== ORG%s INFRASTRUCTURE =====\n' \
        "${org_number}"

    local org_directory
    local domain
    local admin_msp
    local peer_directory

    org_directory="$(get_org_directory "${org_number}")"
    domain="$(get_org_domain "${org_number}")"
    admin_msp="$(get_org_admin_msp_path "${org_number}")"
    peer_directory="$(get_org_peer_directory "${org_number}")"

    local org_msp="${org_directory}/msp"
    local root_ca="${org_msp}/cacerts/ca-cert.pem"
    local tls_root="${org_msp}/tlscacerts/tlsca-cert.pem"

    verify_organization_msp \
        "Org${org_number}MSP" \
        "${org_msp}"

    verify_local_msp \
        "Org${org_number} admin" \
        "${admin_msp}" \
        "admin" \
        "${root_ca}"

    verify_local_msp \
        "Org${org_number} peer0" \
        "${peer_directory}/msp" \
        "peer" \
        "${root_ca}"

    verify_tls \
        "Org${org_number} peer0" \
        "${peer_directory}/tls" \
        "peer0.${domain}" \
        "${tls_root}"
}

# ------------------------------------------------------------
# 业务身份验证
# ------------------------------------------------------------

verify_peer_org_business_identities() {
    local org_number="${1:?Organization number is required}"

    validate_org_number "${org_number}"

    printf '\n===== ORG%s BUSINESS IDENTITIES =====\n' \
        "${org_number}"

    local org_directory
    local domain

    org_directory="$(get_org_directory "${org_number}")"
    domain="$(get_org_domain "${org_number}")"

    local root_ca="${org_directory}/msp/cacerts/ca-cert.pem"

    local -a identities=()

    mapfile -t identities < <(
        get_org_config "${org_number}" \
            | jq -ce '.business_identities[]'
    )

    local identity
    local enrollment_id
    local role
    local actor_id
    local msp_directory
    local certificate

    for identity in "${identities[@]}"; do
        enrollment_id="$(
            jq -er '.enrollment_id' <<< "${identity}"
        )"

        role="$(
            jq -er '.role' <<< "${identity}"
        )"

        actor_id="$(
            jq -er '.actor_id' <<< "${identity}"
        )"

        msp_directory="${org_directory}/users/${enrollment_id}@${domain}/msp"

        verify_local_msp \
            "Org${org_number}/${enrollment_id}" \
            "${msp_directory}" \
            "client" \
            "${root_ca}"

        certificate="$(
            find_single_file "${msp_directory}/signcerts"
        )"

        verify_business_attributes \
            "${certificate}" \
            "${role}" \
            "${actor_id}"
    done
}

# ------------------------------------------------------------
# 主入口
# ------------------------------------------------------------

main() {
    local mode="${1:-}"

    case "${mode}" in
        infrastructure|business)
            ;;
        *)
            printf 'Usage: %s infrastructure|business\n' \
                "$0" >&2
            exit 2
            ;;
    esac

    initialize_common

    local org_number

    case "${mode}" in
        infrastructure)
            verify_orderer_infrastructure

            for org_number in 1 2 3 4; do
                verify_peer_org_infrastructure \
                    "${org_number}"
            done

            printf '\n===== VERIFICATION SUMMARY =====\n'

            printf 'Organization MSP: %s/5\n' \
                "${ORG_MSP_PASSED}"

            printf 'Infrastructure MSP: %s/10\n' \
                "${MSP_PASSED}"

            printf 'TLS certificates: %s/6\n' \
                "${TLS_PASSED}"

            [[ "${ORG_MSP_PASSED}" == "5" ]] \
                || die "组织 MSP 数量错误"

            [[ "${MSP_PASSED}" == "10" ]] \
                || die "基础设施 MSP 数量错误"

            [[ "${TLS_PASSED}" == "6" ]] \
                || die "TLS 证书数量错误"

            printf '\n'
            printf '========================================\n'
            printf ' INFRASTRUCTURE VERIFICATION PASSED\n'
            printf '========================================\n'
            ;;

        business)
            for org_number in 1 2 3 4; do
                verify_peer_org_business_identities \
                    "${org_number}"
            done

            printf '\n===== VERIFICATION SUMMARY =====\n'

            printf 'Business MSP: %s/10\n' \
                "${MSP_PASSED}"

            printf 'Business certificate attributes: %s/10\n' \
                "${BUSINESS_PASSED}"

            [[ "${MSP_PASSED}" == "10" ]] \
                || die "业务 MSP 数量错误"

            [[ "${BUSINESS_PASSED}" == "10" ]] \
                || die "业务证书属性验证数量错误"

            printf '\n'
            printf '========================================\n'
            printf ' BUSINESS VERIFICATION PASSED\n'
            printf '========================================\n'
            ;;
    esac
}

main "$@"