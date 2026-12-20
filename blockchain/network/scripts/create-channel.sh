#!/usr/bin/env bash

# ============================================================
# TrustAgent Fabric Channel Creation
#
# 1. Generate application channel genesis block.
# 2. Join Orderer through Channel Participation API.
# 3. Join four organization peers.
# 4. Verify channel membership.
#
# Existing channels and genesis blocks are not deleted.
# ============================================================

set -Eeuo pipefail
umask 077

SCRIPT_DIR="$(
    cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1
    pwd -P
)"

source "${SCRIPT_DIR}/common.sh"

CHANNEL_PROFILE="TrustAgentChannel"

ORDERER_ORG_DIRECTORY=""
ORDERER_NODE_DIRECTORY=""
ORDERER_ADMIN_DIRECTORY=""

ORDERER_TLS_CA=""
ORDERER_ADMIN_TLS_CERT=""
ORDERER_ADMIN_TLS_KEY=""

CHANNEL_BLOCK=""

# ------------------------------------------------------------
# Initialize channel configuration
# ------------------------------------------------------------

initialize_channel_configuration() {

    initialize_common

    require_env ORDERER_HOST

    [[ "${FABRIC_CHANNEL}" =~ ^[a-z][a-z0-9.-]*$ ]] \
        || die "无效的 Fabric 通道名称"

    ORDERER_ORG_DIRECTORY="${ORGANIZATIONS_DIR}/ordererOrganizations/trustagent"

    ORDERER_NODE_DIRECTORY="${ORDERER_ORG_DIRECTORY}/orderers/${ORDERER_HOST}"

    ORDERER_ADMIN_DIRECTORY="${ORDERER_ORG_DIRECTORY}/users/Admin@trustagent"

    ORDERER_TLS_CA="${ORDERER_NODE_DIRECTORY}/tls/ca.crt"

    ORDERER_ADMIN_TLS_CERT="${ORDERER_ADMIN_DIRECTORY}/tls/server.crt"

    ORDERER_ADMIN_TLS_KEY="${ORDERER_ADMIN_DIRECTORY}/tls/server.key"

    CHANNEL_BLOCK="${CHANNEL_ARTIFACTS_DIR}/${FABRIC_CHANNEL}.block"

    require_file "${NETWORK_CONFIG_DIR}/configtx.yaml"

    require_file "${ORDERER_TLS_CA}"

    require_file "${ORDERER_ADMIN_TLS_CERT}"

    require_file "${ORDERER_ADMIN_TLS_KEY}"

    require_directory "${CHANNEL_ARTIFACTS_DIR}"

    require_file "${ORDERER_ORG_DIRECTORY}/msp/config.yaml"

    local org_number
    local org_directory

    for org_number in 1 2 3 4; do

        org_directory="$(get_org_directory "${org_number}")"

        require_file "${org_directory}/msp/config.yaml"

    done
}

# ------------------------------------------------------------
# Orderer administration client
# ------------------------------------------------------------

orderer_admin() {

    osnadmin channel "$@" \
        -o "${ORDERER_HOST}:${ORDERER_ADMIN_PORT:-7053}" \
        --ca-file "${ORDERER_TLS_CA}" \
        --client-cert "${ORDERER_ADMIN_TLS_CERT}" \
        --client-key "${ORDERER_ADMIN_TLS_KEY}"
}

# ------------------------------------------------------------
# Extract JSON response from osnadmin output
# ------------------------------------------------------------

extract_orderer_json() {

    python3 -c '
import json
import sys

text = sys.stdin.read()
start = text.find("{")

if start < 0:
    raise SystemExit("Orderer response does not contain JSON")

data, _ = json.JSONDecoder().raw_decode(text[start:])
print(json.dumps(data))
'
}

# ------------------------------------------------------------
# Check Orderer availability
# ------------------------------------------------------------

check_orderer_available() {

    orderer_admin list >/dev/null 2>&1
}

wait_for_orderer() {

    printf '\n===== ORDERER READINESS =====\n'

    retry \
        "${CLI_MAX_RETRIES:-10}" \
        "${CLI_RETRY_DELAY_SECONDS:-3}" \
        check_orderer_available

    log_success "Orderer 管理接口已就绪"
}

# ------------------------------------------------------------
# Read Orderer channel list
# ------------------------------------------------------------

read_orderer_channels() {

    local response

    response="$(orderer_admin list)" \
        || die "无法查询 Orderer 通道列表"

    extract_orderer_json <<< "${response}"
}

orderer_has_channel() {

    local channels

    channels="$(read_orderer_channels)" \
        || return 2

    jq -e \
        --arg channel "${FABRIC_CHANNEL}" \
        '
        (.channels | type == "array")
        and
        any(.channels[]; .name == $channel)
        ' \
        <<< "${channels}" \
        >/dev/null
}

# ------------------------------------------------------------
# Validate genesis block
# ------------------------------------------------------------

validate_channel_block() {

    local block_file="${1:?Block file is required}"

    require_file "${block_file}"

    configtxgen \
        -configPath "${NETWORK_CONFIG_DIR}" \
        -inspectBlock "${block_file}" \
        | jq -e \
            --arg channel "${FABRIC_CHANNEL}" \
            '
            .data.data[0].payload.header.channel_header.channel_id == $channel
            and
            (.header.number | tonumber) == 0
            and
            (
                .data.data[0].payload.data.config.channel_group.groups.Application.groups
                | keys
            ) == [
                "Org1MSP",
                "Org2MSP",
                "Org3MSP",
                "Org4MSP"
            ]
            and
            (
                .data.data[0].payload.data.config.channel_group.groups.Orderer.groups
                | keys
            ) == ["OrdererMSP"]
            ' \
            >/dev/null
}

# ------------------------------------------------------------
# Generate application channel genesis block
# ------------------------------------------------------------

generate_channel_block() {

    printf '\n===== CHANNEL GENESIS BLOCK =====\n'

    if [[ -f "${CHANNEL_BLOCK}" ]]; then

        log_info "通道创世区块已存在，执行内容检查"

        validate_channel_block "${CHANNEL_BLOCK}" \
            || die "已有通道创世区块配置不符合预期"

        log_success "复用已有通道创世区块"

        return 0

    fi

    local temporary_block

    temporary_block="$(
        mktemp "${CHANNEL_ARTIFACTS_DIR}/.channel-XXXXXX.block"
    )"

    if ! configtxgen \
        -configPath "${NETWORK_CONFIG_DIR}" \
        -profile "${CHANNEL_PROFILE}" \
        -channelID "${FABRIC_CHANNEL}" \
        -outputBlock "${temporary_block}"
    then

        rm -f -- "${temporary_block}"

        die "通道创世区块生成失败"

    fi

    if ! validate_channel_block "${temporary_block}"; then

        rm -f -- "${temporary_block}"

        die "通道创世区块内容验证失败"

    fi

    mv -- "${temporary_block}" "${CHANNEL_BLOCK}"

    log_success "通道创世区块生成完成：${FABRIC_CHANNEL}.block"

    sha256sum "${CHANNEL_BLOCK}"
}

# ------------------------------------------------------------
# Wait for active Orderer channel
# ------------------------------------------------------------

check_orderer_channel_active() {

    local response
    local channel_info

    response="$(
        orderer_admin list \
            --channelID "${FABRIC_CHANNEL}" \
            2>/dev/null
    )" || return 1

    channel_info="$(
        extract_orderer_json <<< "${response}"
    )" || return 1

    jq -e \
        --arg channel "${FABRIC_CHANNEL}" \
        '
        .name == $channel
        and .status == "active"
        and .consensusRelation == "consenter"
        and (.height | tonumber) >= 1
        ' \
        <<< "${channel_info}" \
        >/dev/null
}

# ------------------------------------------------------------
# Join Orderer
# ------------------------------------------------------------

join_orderer() {

    printf '\n===== ORDERER CHANNEL JOIN =====\n'

    local membership_status=0

    orderer_has_channel \
        || membership_status=$?

    case "${membership_status}" in

        0)

            log_info "Orderer 已加入通道"

            ;;

        1)

            log_info "正在将 Orderer 加入通道"

            orderer_admin join \
                --channelID "${FABRIC_CHANNEL}" \
                --config-block "${CHANNEL_BLOCK}"

            ;;

        *)

            die "无法确认 Orderer 通道状态"

            ;;

    esac

    retry \
        "${CLI_MAX_RETRIES:-10}" \
        "${CLI_RETRY_DELAY_SECONDS:-3}" \
        check_orderer_channel_active

    orderer_admin list \
        --channelID "${FABRIC_CHANNEL}"

    log_success "Orderer 通道状态为 active"
}

# ------------------------------------------------------------
# Peer membership query
# ------------------------------------------------------------

read_peer_channels() {

    peer channel list
}

check_peer_channel_membership() {

    local response

    response="$(read_peer_channels 2>&1)" \
        || return 2

    grep -Fxq \
        "${FABRIC_CHANNEL}" \
        <<< "${response}"
}

# ------------------------------------------------------------
# Check peer ledger availability
# ------------------------------------------------------------

check_peer_ledger() {

    local response
    local blockchain_info

    response="$(
        peer channel getinfo \
            -c "${FABRIC_CHANNEL}" \
            2>/dev/null
    )" || return 1

    blockchain_info="$(
        sed -n \
            's/^Blockchain info: //p' \
            <<< "${response}"
    )"

    [[ -n "${blockchain_info}" ]] \
        || return 1

    jq -e \
        '(.height | tonumber) >= 1' \
        <<< "${blockchain_info}" \
        >/dev/null
}

# ------------------------------------------------------------
# Join one organization peer
# ------------------------------------------------------------

join_peer() {

    local org_number="${1:?Organization number is required}"

    validate_org_number "${org_number}"

    printf '\n===== ORG%s PEER CHANNEL JOIN =====\n' \
        "${org_number}"

    use_org_admin "${org_number}"

    local membership_status=0

    check_peer_channel_membership \
        || membership_status=$?

    case "${membership_status}" in

        0)

            log_info "Org${org_number} Peer 已加入通道"

            ;;

        1)

            log_info "正在将 Org${org_number} Peer 加入通道"

            peer channel join \
                -b "${CHANNEL_BLOCK}"

            ;;

        *)

            die "无法查询 Org${org_number} Peer 通道状态"

            ;;

    esac

    retry \
        "${CLI_MAX_RETRIES:-10}" \
        "${CLI_RETRY_DELAY_SECONDS:-3}" \
        check_peer_ledger

    peer channel getinfo \
        -c "${FABRIC_CHANNEL}"

    log_success "Org${org_number} Peer 通道账本已就绪"
}

# ------------------------------------------------------------
# Main
# ------------------------------------------------------------

main() {

    initialize_channel_configuration

    wait_for_orderer

    local membership_status=0

    orderer_has_channel \
        || membership_status=$?

    case "${membership_status}" in

        0)

            [[ -f "${CHANNEL_BLOCK}" ]] \
                || die "Orderer 已存在通道，但本地创世区块缺失，禁止重新生成"

            ;;

        1)

            ;;

        *)

            die "无法确认已有通道状态"

            ;;

    esac

    generate_channel_block

    join_orderer

    local org_number

    for org_number in 1 2 3 4; do

        join_peer "${org_number}"

    done

    printf '\n'
    printf '========================================\n'
    printf ' CHANNEL CREATION COMPLETED\n'
    printf '========================================\n'

    printf 'Channel: %s\n' "${FABRIC_CHANNEL}"

    printf 'Orderer joined: 1/1\n'

    printf 'Peers joined: 4/4\n'
}

main "$@"