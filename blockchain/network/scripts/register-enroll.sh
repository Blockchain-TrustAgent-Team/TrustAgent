#!/usr/bin/env bash

# ============================================================
# TrustAgent Fabric 身份注册与证书签发
#
# 使用方式：
#   bash scripts/register-enroll.sh infrastructure
#   bash scripts/register-enroll.sh business
#
# infrastructure:
#   生成五个组织的 MSP、管理员身份、节点身份及 TLS 证书。
#
# business:
#   生成十个独立业务身份及其自定义证书属性。
#
# 所有生成的证书、私钥和注册密码均保存在
# organizations/ 目录下，不提交到 Git。
# ============================================================

set -Eeuo pipefail
umask 077

SCRIPT_DIR="$(
    cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1
    pwd -P
)"

source "${SCRIPT_DIR}/common.sh"

REGISTRATION_SECRETS_DIR="${ORGANIZATIONS_DIR}/registration-secrets"
CA_ADMIN_CLIENTS_DIR="${ORGANIZATIONS_DIR}/ca-admin-clients"

CURRENT_CA_DIRECTORY=""
CURRENT_CA_HOST=""
CURRENT_CA_NAME=""
CURRENT_CA_TLS_CERT=""
CURRENT_CA_ADMIN_HOME=""
CURRENT_ORG_DIRECTORY=""
CURRENT_CA_BOOTSTRAP_PASSWORD=""

# ------------------------------------------------------------
# MSP 文件辅助函数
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

msp_is_complete() {
    local msp_directory="${1:?MSP directory is required}"

    [[ -d "${msp_directory}/signcerts" ]] \
        || return 1

    [[ -d "${msp_directory}/keystore" ]] \
        || return 1

    [[ -d "${msp_directory}/cacerts" ]] \
        || return 1

    [[ -n "$(
        find "${msp_directory}/signcerts" \
            -maxdepth 1 -type f -print -quit
    )" ]] || return 1

    [[ -n "$(
        find "${msp_directory}/keystore" \
            -maxdepth 1 -type f -print -quit
    )" ]] || return 1

    [[ -n "$(
        find "${msp_directory}/cacerts" \
            -maxdepth 1 -type f -print -quit
    )" ]] || return 1
}

# ------------------------------------------------------------
# 当前 CA 配置
# ------------------------------------------------------------

select_ca() {
    CURRENT_CA_DIRECTORY="${1:?CA directory is required}"
    CURRENT_CA_HOST="${2:?CA host is required}"
    CURRENT_CA_NAME="${3:?CA name is required}"
    CURRENT_ORG_DIRECTORY="${4:?Organization directory is required}"

    local password_variable="${5:?Password variable is required}"

    require_env "${password_variable}"

    CURRENT_CA_BOOTSTRAP_PASSWORD="${!password_variable}"

    CURRENT_CA_TLS_CERT="${FABRIC_CA_DATA_DIR}/${CURRENT_CA_DIRECTORY}/tls-cert.pem"

    CURRENT_CA_ADMIN_HOME="${CA_ADMIN_CLIENTS_DIR}/${CURRENT_CA_DIRECTORY}"

    require_file "${CURRENT_CA_TLS_CERT}"

    mkdir -p \
        "${CURRENT_ORG_DIRECTORY}" \
        "${CURRENT_CA_ADMIN_HOME}" \
        "${REGISTRATION_SECRETS_DIR}/${CURRENT_CA_DIRECTORY}"

    log_info "已选择 CA：${CURRENT_CA_NAME}"
}

select_orderer_ca() {
    local org_directory

    org_directory="${ORGANIZATIONS_DIR}/ordererOrganizations/trustagent"

    select_ca \
        "orderer" \
        "${ORDERER_CA_HOST}" \
        "${ORDERER_CA_NAME}" \
        "${org_directory}" \
        "ORDERER_CA_BOOTSTRAP_PASSWORD"
}

select_peer_org_ca() {
    local org_number="${1:?Organization number is required}"

    validate_org_number "${org_number}"

    local ca_host
    local ca_name
    local org_directory

    ca_host="$(get_org_ca_host "${org_number}")"
    ca_name="$(get_org_ca_name "${org_number}")"
    org_directory="$(get_org_directory "${org_number}")"

    select_ca \
        "org${org_number}" \
        "${ca_host}" \
        "${ca_name}" \
        "${org_directory}" \
        "ORG${org_number}_CA_BOOTSTRAP_PASSWORD"
}

# ------------------------------------------------------------
# CA Client 调用
# ------------------------------------------------------------

ca_admin_client() {
    fabric-ca-client "$@" \
        --home "${CURRENT_CA_ADMIN_HOME}" \
        --caname "${CURRENT_CA_NAME}" \
        --tls.certfiles "${CURRENT_CA_TLS_CERT}"
}

# 生成安全的 CA enrollment URL。
# 注册密码由 openssl 或 Python 生成，仅包含十六进制字符。
make_enrollment_url() {
    local enrollment_id="${1:?Enrollment ID is required}"
    local enrollment_secret="${2:?Enrollment secret is required}"

    printf 'https://%s:%s@%s:%s\n' \
        "${enrollment_id}" \
        "${enrollment_secret}" \
        "${CURRENT_CA_HOST}" \
        "${CA_INTERNAL_PORT:-7054}"
}

# ------------------------------------------------------------
# CA 注册管理员证书
# ------------------------------------------------------------

enroll_ca_admin() {
    local admin_msp="${CURRENT_CA_ADMIN_HOME}/msp"

    if msp_is_complete "${admin_msp}"; then
        log_info "${CURRENT_CA_NAME} 注册管理员身份已存在"
        return 0
    fi

    if [[ -d "${admin_msp}" ]]; then
        die "${CURRENT_CA_NAME} 注册管理员 MSP 不完整，请先检查已有数据"
    fi

    local enrollment_url

    enrollment_url="$(
        make_enrollment_url \
            "${CA_BOOTSTRAP_USER:-ca-admin}" \
            "${CURRENT_CA_BOOTSTRAP_PASSWORD}"
    )"

    log_info "正在签发 ${CURRENT_CA_NAME} 注册管理员证书"

    ca_admin_client enroll \
        -u "${enrollment_url}" \
        --mspdir "${admin_msp}"

    msp_is_complete "${admin_msp}" \
        || die "${CURRENT_CA_NAME} 注册管理员证书签发不完整"

    log_success "${CURRENT_CA_NAME} 注册管理员证书已就绪"
}

# ------------------------------------------------------------
# 注册密码持久化
# ------------------------------------------------------------

get_registration_secret() {
    local enrollment_id="${1:?Enrollment ID is required}"

    [[ "${enrollment_id}" =~ ^[A-Za-z0-9._-]+$ ]] \
        || die "无效 enrollment_id"

    local secret_file

    secret_file="${REGISTRATION_SECRETS_DIR}/${CURRENT_CA_DIRECTORY}/${enrollment_id}.secret"

    if [[ ! -f "${secret_file}" ]]; then
        openssl rand -hex 24 > "${secret_file}"
        chmod 600 "${secret_file}"
    fi

    local secret

    secret="$(<"${secret_file}")"

    [[ "${secret}" =~ ^[a-fA-F0-9]{48}$ ]] \
        || die "注册密码文件格式不正确：${enrollment_id}"

    printf '%s\n' "${secret}"
}

# ------------------------------------------------------------
# 注册身份
# ------------------------------------------------------------

identity_is_registered() {
    local enrollment_id="${1:?Enrollment ID is required}"
    local result

    # 查询身份是否已经注册。
    if result="$(
        ca_admin_client identity list \
            --id "${enrollment_id}" \
            2>&1
    )"; then
        return 0
    fi

    # Fabric CA 1.5.15 实际返回的身份不存在错误。
    # 必须同时匹配错误代码及具体错误描述，
    # 避免将其他数据库、网络或权限异常误判为身份不存在。
    if grep -Fq \
        'Error Code: 63 - Failed to get User: sql: no rows in result set' \
        <<< "${result}"; then

        log_info "身份尚未注册：${CURRENT_CA_NAME}/${enrollment_id}"

        return 1
    fi

    # 未知错误采用安全停止策略。
    # 不自动注册，不删除证书，不修改已有身份。
    die "无法确认 ${CURRENT_CA_NAME}/${enrollment_id} 注册状态，请单独执行身份查询诊断"
}

register_identity() {
    local enrollment_id="${1:?Enrollment ID is required}"
    local identity_type="${2:?Identity type is required}"
    local role="${3:-}"
    local actor_id="${4:-}"

    local enrollment_secret

    enrollment_secret="$(
        get_registration_secret "${enrollment_id}"
    )"

    if identity_is_registered "${enrollment_id}"; then
        log_info "身份已注册：${CURRENT_CA_NAME}/${enrollment_id}"
        return 0
    fi

    local -a arguments=(
        register
        --id.name "${enrollment_id}"
        --id.secret "${enrollment_secret}"
        --id.type "${identity_type}"
        --id.maxenrollments -1
    )

    if [[ -n "${role}" || -n "${actor_id}" ]]; then
        [[ -n "${role}" && -n "${actor_id}" ]] \
            || die "业务身份必须同时包含 role 和 actor_id"

        arguments+=(
            --id.attrs
            "trustagent.role=${role}:ecert,trustagent.actor_id=${actor_id}:ecert"
        )
    fi

    log_info "正在注册身份：${CURRENT_CA_NAME}/${enrollment_id}"

    ca_admin_client "${arguments[@]}" >/dev/null

    log_success "身份注册完成：${enrollment_id}"
}

# ------------------------------------------------------------
# 签发 Enrollment MSP
# ------------------------------------------------------------

enroll_identity_msp() {
    local enrollment_id="${1:?Enrollment ID is required}"
    local target_msp="${2:?Target MSP is required}"
    local role="${3:-}"
    local actor_id="${4:-}"

    if msp_is_complete "${target_msp}"; then
        log_info "MSP 已存在：${enrollment_id}"
        return 0
    fi

    if [[ -e "${target_msp}" ]]; then
        die "发现不完整的 MSP：${target_msp}"
    fi

    local enrollment_secret
    local enrollment_url
    local target_parent
    local temporary_directory

    enrollment_secret="$(
        get_registration_secret "${enrollment_id}"
    )"

    enrollment_url="$(
        make_enrollment_url \
            "${enrollment_id}" \
            "${enrollment_secret}"
    )"

    target_parent="$(dirname -- "${target_msp}")"

    mkdir -p "${target_parent}"

    temporary_directory="$(
        mktemp -d "${target_parent}/.enroll-XXXXXX"
    )"

    local -a arguments=(
        enroll
        -u "${enrollment_url}"
        --caname "${CURRENT_CA_NAME}"
        --tls.certfiles "${CURRENT_CA_TLS_CERT}"
        --home "${temporary_directory}/client"
        --mspdir "${temporary_directory}/msp"
    )

    if [[ -n "${role}" && -n "${actor_id}" ]]; then
        arguments+=(
            --enrollment.attrs
            "trustagent.role,trustagent.actor_id"
        )
    fi

    log_info "正在签发 MSP：${enrollment_id}"

    fabric-ca-client "${arguments[@]}"

    msp_is_complete "${temporary_directory}/msp" \
        || die "证书签发结果不完整：${enrollment_id}"

    mv -- \
        "${temporary_directory}/msp" \
        "${target_msp}"

    rm -rf -- "${temporary_directory}"

    log_success "MSP 签发完成：${enrollment_id}"
}

# ------------------------------------------------------------
# TLS 证书签发
# ------------------------------------------------------------

tls_is_complete() {
    local tls_directory="${1:?TLS directory is required}"

    [[ -s "${tls_directory}/ca.crt" ]] \
        && [[ -s "${tls_directory}/server.crt" ]] \
        && [[ -s "${tls_directory}/server.key" ]]
}

enroll_tls() {
    local enrollment_id="${1:?Enrollment ID is required}"
    local host_name="${2:?Host name is required}"
    local target_tls="${3:?Target TLS directory is required}"

    if tls_is_complete "${target_tls}"; then
        log_info "TLS 证书已存在：${enrollment_id}"
        return 0
    fi

    if [[ -e "${target_tls}" ]]; then
        die "发现不完整的 TLS 目录：${target_tls}"
    fi

    local enrollment_secret
    local enrollment_url
    local target_parent
    local temporary_directory
    local tls_msp

    enrollment_secret="$(
        get_registration_secret "${enrollment_id}"
    )"

    enrollment_url="$(
        make_enrollment_url \
            "${enrollment_id}" \
            "${enrollment_secret}"
    )"

    target_parent="$(dirname -- "${target_tls}")"

    mkdir -p "${target_parent}"

    temporary_directory="$(
        mktemp -d "${target_parent}/.tls-XXXXXX"
    )"

    tls_msp="${temporary_directory}/msp"

    log_info "正在签发 TLS 证书：${enrollment_id}"

    fabric-ca-client enroll \
        -u "${enrollment_url}" \
        --caname "${CURRENT_CA_NAME}" \
        --tls.certfiles "${CURRENT_CA_TLS_CERT}" \
        --home "${temporary_directory}/client" \
        --mspdir "${tls_msp}" \
        --enrollment.profile tls \
        --csr.hosts "${host_name},localhost,127.0.0.1"

    local tls_ca_file
    local tls_cert_file
    local tls_key_file

    tls_ca_file="$(
        find_single_file "${tls_msp}/tlscacerts"
    )"

    tls_cert_file="$(
        find_single_file "${tls_msp}/signcerts"
    )"

    tls_key_file="$(
        find_single_file "${tls_msp}/keystore"
    )"

    mkdir -p "${temporary_directory}/result"

    cp -- \
        "${tls_ca_file}" \
        "${temporary_directory}/result/ca.crt"

    cp -- \
        "${tls_cert_file}" \
        "${temporary_directory}/result/server.crt"

    cp -- \
        "${tls_key_file}" \
        "${temporary_directory}/result/server.key"

    chmod 600 "${temporary_directory}/result/server.key"

    openssl verify \
        -CAfile "${temporary_directory}/result/ca.crt" \
        "${temporary_directory}/result/server.crt" \
        >/dev/null

    mv -- \
        "${temporary_directory}/result" \
        "${target_tls}"

    rm -rf -- "${temporary_directory}"

    log_success "TLS 证书签发完成：${enrollment_id}"
}

# ------------------------------------------------------------
# NodeOUs 配置
# ------------------------------------------------------------

write_node_ou_config() {
    local msp_directory="${1:?MSP directory is required}"
    local ca_certificate="${2:?CA certificate is required}"

    require_directory "${msp_directory}"
    require_file "${msp_directory}/${ca_certificate}"

    cat > "${msp_directory}/config.yaml" <<EOF
NodeOUs:
  Enable: true
  ClientOUIdentifier:
    Certificate: ${ca_certificate}
    OrganizationalUnitIdentifier: client
  PeerOUIdentifier:
    Certificate: ${ca_certificate}
    OrganizationalUnitIdentifier: peer
  AdminOUIdentifier:
    Certificate: ${ca_certificate}
    OrganizationalUnitIdentifier: admin
  OrdererOUIdentifier:
    Certificate: ${ca_certificate}
    OrganizationalUnitIdentifier: orderer
EOF
}

configure_local_msp() {
    local msp_directory="${1:?MSP directory is required}"
    local ca_certificate

    ca_certificate="$(
        find_single_file "${msp_directory}/cacerts"
    )"

    write_node_ou_config \
        "${msp_directory}" \
        "cacerts/$(basename -- "${ca_certificate}")"
}

# ------------------------------------------------------------
# 组织级 MSP
# ------------------------------------------------------------

create_organization_msp() {
    local admin_msp="${1:?Admin MSP is required}"
    local node_tls="${2:?Node TLS directory is required}"

    local organization_msp="${CURRENT_ORG_DIRECTORY}/msp"
    local root_ca

    root_ca="$(
        find_single_file "${admin_msp}/cacerts"
    )"

    require_file "${node_tls}/ca.crt"

    mkdir -p \
        "${organization_msp}/cacerts" \
        "${organization_msp}/tlscacerts" \
        "${CURRENT_ORG_DIRECTORY}/tlsca" \
        "${CURRENT_ORG_DIRECTORY}/ca"

    cp -- \
        "${root_ca}" \
        "${organization_msp}/cacerts/ca-cert.pem"

    cp -- \
        "${node_tls}/ca.crt" \
        "${organization_msp}/tlscacerts/tlsca-cert.pem"

    cp -- \
        "${root_ca}" \
        "${CURRENT_ORG_DIRECTORY}/ca/ca-cert.pem"

    cp -- \
        "${node_tls}/ca.crt" \
        "${CURRENT_ORG_DIRECTORY}/tlsca/tlsca-cert.pem"

    write_node_ou_config \
        "${organization_msp}" \
        "cacerts/ca-cert.pem"

    log_success "组织级 MSP 已就绪：${CURRENT_CA_NAME}"
}

# ------------------------------------------------------------
# 排序组织基础设施
# ------------------------------------------------------------

create_orderer_infrastructure() {
    printf '\n===== ORDERER INFRASTRUCTURE =====\n'

    select_orderer_ca
    enroll_ca_admin

    local admin_directory
    local node_directory

    admin_directory="${CURRENT_ORG_DIRECTORY}/users/Admin@trustagent"

    node_directory="${CURRENT_ORG_DIRECTORY}/orderers/${ORDERER_HOST}"

    register_identity \
        "orderer-admin" \
        "admin"

    enroll_identity_msp \
        "orderer-admin" \
        "${admin_directory}/msp"

    configure_local_msp \
        "${admin_directory}/msp"

    # 排序组织管理员独立 TLS 身份。
    # 后续用于 osnadmin 通道管理接口的双向 TLS。
    enroll_tls \
        "orderer-admin" \
        "orderer-admin.trustagent" \
        "${admin_directory}/tls"

    register_identity \
        "orderer" \
        "orderer"

    enroll_identity_msp \
        "orderer" \
        "${node_directory}/msp"

    configure_local_msp \
        "${node_directory}/msp"

    enroll_tls \
        "orderer" \
        "${ORDERER_HOST}" \
        "${node_directory}/tls"

    create_organization_msp \
        "${admin_directory}/msp" \
        "${node_directory}/tls"

    log_success "排序组织基础设施身份生成完成"
}

# ------------------------------------------------------------
# Peer 组织基础设施
# ------------------------------------------------------------

create_peer_org_infrastructure() {
    local org_number="${1:?Organization number is required}"

    validate_org_number "${org_number}"

    printf '\n===== ORG%s INFRASTRUCTURE =====\n' \
        "${org_number}"

    select_peer_org_ca "${org_number}"
    enroll_ca_admin

    local domain
    local admin_id
    local admin_directory
    local peer_host
    local peer_directory

    domain="$(get_org_domain "${org_number}")"

    admin_id="org${org_number}-admin"

    admin_directory="$(
        dirname -- "$(get_org_admin_msp_path "${org_number}")"
    )"

    peer_host="peer0.${domain}"

    peer_directory="$(
        get_org_peer_directory "${org_number}"
    )"

    register_identity \
        "${admin_id}" \
        "admin"

    enroll_identity_msp \
        "${admin_id}" \
        "${admin_directory}/msp"

    configure_local_msp \
        "${admin_directory}/msp"

    register_identity \
        "peer0" \
        "peer"

    enroll_identity_msp \
        "peer0" \
        "${peer_directory}/msp"

    configure_local_msp \
        "${peer_directory}/msp"

    enroll_tls \
        "peer0" \
        "${peer_host}" \
        "${peer_directory}/tls"

    create_organization_msp \
        "${admin_directory}/msp" \
        "${peer_directory}/tls"

    log_success "Org${org_number} 基础设施身份生成完成"
}

# ------------------------------------------------------------
# 业务身份签发
# ------------------------------------------------------------

create_peer_org_business_identities() {
    local org_number="${1:?Organization number is required}"

    validate_org_number "${org_number}"

    printf '\n===== ORG%s BUSINESS IDENTITIES =====\n' \
        "${org_number}"

    select_peer_org_ca "${org_number}"
    enroll_ca_admin

    require_file "${CURRENT_ORG_DIRECTORY}/msp/config.yaml"

    local domain
    local identity
    local enrollment_id
    local identity_type
    local role
    local actor_id
    local identity_directory

    domain="$(get_org_domain "${org_number}")"

    local -a identities=()

    mapfile -t identities < <(
        get_org_config "${org_number}" \
            | jq -ce '.business_identities[]'
    )

    [[ "${#identities[@]}" -gt 0 ]] \
        || die "Org${org_number} 没有业务身份配置"

    for identity in "${identities[@]}"; do
        enrollment_id="$(
            jq -er '.enrollment_id' <<< "${identity}"
        )"

        identity_type="$(
            jq -er '.type' <<< "${identity}"
        )"

        role="$(
            jq -er '.role' <<< "${identity}"
        )"

        actor_id="$(
            jq -er '.actor_id' <<< "${identity}"
        )"

        [[ "${identity_type}" == "client" ]] \
            || die "业务身份必须使用 client 类型"

        [[ "${enrollment_id}" =~ ^[A-Za-z0-9._-]+$ ]] \
            || die "业务 enrollment_id 格式错误"

        [[ "${role}" =~ ^[A-Z_]+$ ]] \
            || die "业务 role 格式错误"

        [[ "${actor_id}" =~ ^[A-Za-z0-9._-]+$ ]] \
            || die "业务 actor_id 格式错误"

        identity_directory="${CURRENT_ORG_DIRECTORY}/users/${enrollment_id}@${domain}"

        register_identity \
            "${enrollment_id}" \
            "${identity_type}" \
            "${role}" \
            "${actor_id}"

        enroll_identity_msp \
            "${enrollment_id}" \
            "${identity_directory}/msp" \
            "${role}" \
            "${actor_id}"

        configure_local_msp \
            "${identity_directory}/msp"

        log_success "业务身份已就绪：${enrollment_id} (${role})"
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
    prepare_network_directories

    mkdir -p \
        "${REGISTRATION_SECRETS_DIR}" \
        "${CA_ADMIN_CLIENTS_DIR}"

    local org_number

    case "${mode}" in
        infrastructure)
            create_orderer_infrastructure

            for org_number in 1 2 3 4; do
                create_peer_org_infrastructure \
                    "${org_number}"
            done

            printf '\n'
            printf '========================================\n'
            printf ' INFRASTRUCTURE ENROLLMENT COMPLETED\n'
            printf '========================================\n'
            ;;

        business)
            for org_number in 1 2 3 4; do
                create_peer_org_business_identities \
                    "${org_number}"
            done

            printf '\n'
            printf '========================================\n'
            printf ' BUSINESS ENROLLMENT COMPLETED\n'
            printf '========================================\n'
            ;;
    esac
}

main "$@"