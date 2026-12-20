#!/usr/bin/env bash

# ============================================================
# TrustAgent Fabric 网络公共函数
# 本文件供其他 Shell 脚本 source 使用。
# 所有 Shell 脚本均在 Linux 工具容器内执行。
# ============================================================

set -Eeuo pipefail

# 新生成的文件默认仅允许当前用户访问。
umask 077

# 定位项目目录。
COMMON_SCRIPT_DIR="$(
    cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1
    pwd -P
)"

NETWORK_ROOT="$(
    cd -- "${COMMON_SCRIPT_DIR}/.." >/dev/null 2>&1
    pwd -P
)"

PROJECT_ROOT="$(
    cd -- "${NETWORK_ROOT}/../.." >/dev/null 2>&1
    pwd -P
)"

export NETWORK_ROOT
export PROJECT_ROOT

export NETWORK_ENV_FILE="${NETWORK_ENV_FILE:-${NETWORK_ROOT}/.env}"
export NETWORK_CONFIG_DIR="${NETWORK_ROOT}/config"
export NETWORK_SCRIPTS_DIR="${NETWORK_ROOT}/scripts"
export IDENTITIES_FILE="${NETWORK_CONFIG_DIR}/identities.json"
export ORGANIZATIONS_DIR="${NETWORK_ROOT}/organizations"
export CHANNEL_ARTIFACTS_DIR="${NETWORK_ROOT}/channel-artifacts"
export FABRIC_CA_DATA_DIR="${ORGANIZATIONS_DIR}/fabric-ca"

# ------------------------------------------------------------
# 日志函数
# ------------------------------------------------------------

timestamp() {
    date -u '+%Y-%m-%dT%H:%M:%SZ'
}

log_info() {
    printf '[%s] [INFO] %s\n' "$(timestamp)" "$*" >&2
}

log_success() {
    printf '[%s] [OK] %s\n' "$(timestamp)" "$*" >&2
}

log_warn() {
    printf '[%s] [WARN] %s\n' "$(timestamp)" "$*" >&2
}

log_error() {
    printf '[%s] [ERROR] %s\n' "$(timestamp)" "$*" >&2
}

die() {
    log_error "$*"
    exit 1
}

# ------------------------------------------------------------
# 环境与文件检查
# ------------------------------------------------------------

require_command() {
    local command_name="${1:?Command name is required}"

    command -v "${command_name}" >/dev/null 2>&1 \
        || die "缺少必要命令：${command_name}"
}

require_file() {
    local file_path="${1:?File path is required}"

    [[ -f "${file_path}" ]] \
        || die "文件不存在：${file_path}"
}

require_directory() {
    local directory_path="${1:?Directory path is required}"

    [[ -d "${directory_path}" ]] \
        || die "目录不存在：${directory_path}"
}

require_env() {
    local variable_name="${1:?Variable name is required}"

    [[ "${variable_name}" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] \
        || die "无效环境变量名称"

    [[ -n "${!variable_name:-}" ]] \
        || die "缺少环境变量：${variable_name}"
}

# 只解析 KEY=VALUE 形式的配置，不使用 source 或 eval。
# 因此不会将配置内容当作 Shell 命令执行。
load_network_env() {
    require_file "${NETWORK_ENV_FILE}"

    local line=""
    local key=""
    local value=""

    while IFS= read -r line || [[ -n "${line}" ]]; do
        # 兼容 Windows CRLF。
        line="${line%$'\r'}"

        # 跳过空行和注释。
        [[ "${line}" =~ ^[[:space:]]*$ ]] && continue
        [[ "${line}" =~ ^[[:space:]]*# ]] && continue

        [[ "${line}" == *=* ]] \
            || die "网络配置存在无效行"

        key="${line%%=*}"
        value="${line#*=}"

        [[ "${key}" =~ ^[A-Z_][A-Z0-9_]*$ ]] \
            || die "网络配置存在无效变量名称"

        # 支持简单的成对单引号或双引号。
        if [[ "${value}" == \"*\" && "${#value}" -ge 2 ]]; then
            value="${value:1:${#value}-2}"
        elif [[ "${value}" == \'*\' && "${#value}" -ge 2 ]]; then
            value="${value:1:${#value}-2}"
        fi

        # 容器显式注入的环境变量优先于文件配置。
        if [[ ! -v "${key}" ]]; then
            export "${key}=${value}"
        fi
    done < "${NETWORK_ENV_FILE}"

    require_env FABRIC_VERSION
    require_env FABRIC_CA_VERSION
    require_env FABRIC_CHANNEL
    require_env FABRIC_CHAINCODE
    require_env FABRIC_NETWORK_NAME

    log_success "Fabric 网络公共配置加载完成"
}

# ------------------------------------------------------------
# 重试机制
# ------------------------------------------------------------

# 用法：
# retry 10 3 command arg1 arg2
#
# 只用于网络就绪检查、查询等可安全重复的操作。
# 不允许用于未经幂等保护的业务交易提交。
retry() {
    local max_attempts="${1:?Maximum attempts is required}"
    local delay_seconds="${2:?Retry delay is required}"

    shift 2

    [[ "$#" -gt 0 ]] \
        || die "retry 缺少执行命令"

    [[ "${max_attempts}" =~ ^[1-9][0-9]*$ ]] \
        || die "无效重试次数"

    [[ "${delay_seconds}" =~ ^[0-9]+$ ]] \
        || die "无效重试间隔"

    local attempt=1
    local exit_code=0

    while (( attempt <= max_attempts )); do
        if "$@"; then
            return 0
        else
            exit_code=$?
        fi

        if (( attempt == max_attempts )); then
            break
        fi

        # 不输出完整命令，避免泄漏认证参数。
        log_warn "操作失败，第 ${attempt}/${max_attempts} 次尝试"

        sleep "${delay_seconds}"

        attempt=$((attempt + 1))
    done

    log_error "操作达到最大重试次数：${max_attempts}"

    return "${exit_code}"
}

# ------------------------------------------------------------
# 组织配置读取
# ------------------------------------------------------------

validate_org_number() {
    local org_number="${1:?Organization number is required}"

    case "${org_number}" in
        1|2|3|4)
            ;;
        *)
            die "无效业务组织编号：${org_number}"
            ;;
    esac
}

get_org_config() {
    local org_number="${1:?Organization number is required}"

    validate_org_number "${org_number}"
    require_command jq
    require_file "${IDENTITIES_FILE}"

    jq -ce \
        --arg name "Org${org_number}" \
        '.organizations[] | select(.name == $name)' \
        "${IDENTITIES_FILE}"
}

get_org_field() {
    local org_number="${1:?Organization number is required}"
    local field_name="${2:?Field name is required}"

    get_org_config "${org_number}" \
        | jq -er --arg field "${field_name}" '.[$field]'
}

get_org_msp_id() {
    get_org_field "${1}" "msp_id"
}

get_org_domain() {
    get_org_field "${1}" "domain"
}

get_org_ca_name() {
    get_org_field "${1}" "ca_name"
}

get_org_ca_host() {
    get_org_field "${1}" "ca_host"
}

# ------------------------------------------------------------
# 路径辅助函数
# ------------------------------------------------------------

get_org_directory() {
    local org_number="${1:?Organization number is required}"
    local domain

    domain="$(get_org_domain "${org_number}")"

    printf '%s/peerOrganizations/%s\n' \
        "${ORGANIZATIONS_DIR}" \
        "${domain}"
}

get_org_admin_msp_path() {
    local org_number="${1:?Organization number is required}"
    local org_directory
    local domain

    org_directory="$(get_org_directory "${org_number}")"
    domain="$(get_org_domain "${org_number}")"

    printf '%s/users/Admin@%s/msp\n' \
        "${org_directory}" \
        "${domain}"
}

get_org_peer_directory() {
    local org_number="${1:?Organization number is required}"
    local org_directory
    local domain

    org_directory="$(get_org_directory "${org_number}")"
    domain="$(get_org_domain "${org_number}")"

    printf '%s/peers/peer0.%s\n' \
        "${org_directory}" \
        "${domain}"
}

get_org_peer_tls_ca_path() {
    local org_number="${1:?Organization number is required}"
    local peer_directory

    peer_directory="$(get_org_peer_directory "${org_number}")"

    printf '%s/tls/ca.crt\n' "${peer_directory}"
}

# ------------------------------------------------------------
# Peer CLI 身份切换
# ------------------------------------------------------------

# 使用组织基础设施管理员身份执行通道及链码生命周期操作。
# 禁止将此身份用于正常业务交易签名。
use_org_admin() {
    local org_number="${1:?Organization number is required}"
    local domain
    local admin_msp_path
    local tls_ca_path

    validate_org_number "${org_number}"

    domain="$(get_org_domain "${org_number}")"
    admin_msp_path="$(get_org_admin_msp_path "${org_number}")"
    tls_ca_path="$(get_org_peer_tls_ca_path "${org_number}")"

    require_directory "${admin_msp_path}"
    require_file "${tls_ca_path}"

    export CORE_PEER_LOCALMSPID
    CORE_PEER_LOCALMSPID="$(get_org_msp_id "${org_number}")"

    export CORE_PEER_MSPCONFIGPATH="${admin_msp_path}"
    export CORE_PEER_TLS_ENABLED=true
    export CORE_PEER_TLS_ROOTCERT_FILE="${tls_ca_path}"
    export CORE_PEER_ADDRESS="peer0.${domain}:${PEER_INTERNAL_PORT:-7051}"

    log_info "已切换至 Org${org_number} 基础设施管理员"
}

# ------------------------------------------------------------
# 初始化本地目录
# ------------------------------------------------------------

prepare_network_directories() {
    mkdir -p \
        "${ORGANIZATIONS_DIR}" \
        "${FABRIC_CA_DATA_DIR}" \
        "${CHANNEL_ARTIFACTS_DIR}"

    local ca_directory

    for ca_directory in orderer org1 org2 org3 org4; do
        mkdir -p "${FABRIC_CA_DATA_DIR}/${ca_directory}"
    done

    log_success "Fabric 网络运行目录准备完成"
}

# ------------------------------------------------------------
# 工具环境检查
# ------------------------------------------------------------

check_tools() {
    local tool

    for tool in \
        bash \
        peer \
        orderer \
        configtxgen \
        configtxlator \
        osnadmin \
        fabric-ca-client \
        jq \
        openssl \
        python3
    do
        require_command "${tool}"
    done

    log_success "Fabric CLI 工具检查通过"
}

# ------------------------------------------------------------
# 公共初始化入口
# ------------------------------------------------------------

initialize_common() {
    load_network_env
    require_file "${IDENTITIES_FILE}"
    check_tools
}