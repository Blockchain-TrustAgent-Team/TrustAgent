#!/usr/bin/env bash

# ============================================================
# TrustAgent Fabric Network Verification
#
# Read-only checks:
#   1. Orderer channel status
#   2. Orderer ledger height
#   3. Four peer channel memberships
#   4. Four peer ledger heights
#   5. Current block hash consistency
#
# No channel modification.
# No chaincode deployment.
# No business transactions.
# ============================================================

set -Eeuo pipefail

SCRIPT_DIR="$(
    cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1
    pwd -P
)"

source "${SCRIPT_DIR}/common.sh"

ORDERER_HEIGHT=0
PEERS_PASSED=0

declare -a PEER_HEIGHTS=()
declare -a PEER_BLOCK_HASHES=()

# ------------------------------------------------------------
# Extract JSON from osnadmin response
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
# Verify Orderer channel
# ------------------------------------------------------------

verify_orderer() {

    printf '\n===== ORDERER CHANNEL STATUS =====\n'

    local org_directory

    org_directory="${ORGANIZATIONS_DIR}/ordererOrganizations/trustagent"

    local node_directory

    node_directory="${org_directory}/orderers/${ORDERER_HOST}"

    local admin_directory

    admin_directory="${org_directory}/users/Admin@trustagent"

    local tls_ca="${node_directory}/tls/ca.crt"

    local client_cert="${admin_directory}/tls/server.crt"

    local client_key="${admin_directory}/tls/server.key"

    require_file "${tls_ca}"

    require_file "${client_cert}"

    require_file "${client_key}"

    local response
    local channel_info

    response="$(
        osnadmin channel list \
            --channelID "${FABRIC_CHANNEL}" \
            -o "${ORDERER_HOST}:${ORDERER_ADMIN_PORT:-7053}" \
            --ca-file "${tls_ca}" \
            --client-cert "${client_cert}" \
            --client-key "${client_key}"
    )"

    channel_info="$(
        extract_orderer_json <<< "${response}"
    )"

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

    ORDERER_HEIGHT="$(
        jq -er '.height | tonumber' \
            <<< "${channel_info}"
    )"

    printf 'Channel: %s\n' "${FABRIC_CHANNEL}"

    printf 'Status: active\n'

    printf 'Consensus relation: consenter\n'

    printf 'Ledger height: %s\n' "${ORDERER_HEIGHT}"

    log_success "Orderer 通道验证通过"
}

# ------------------------------------------------------------
# Verify one peer
# ------------------------------------------------------------

verify_peer() {

    local org_number="${1:?Organization number is required}"

    validate_org_number "${org_number}"

    printf '\n===== ORG%s PEER STATUS =====\n' \
        "${org_number}"

    use_org_admin "${org_number}"

    local channel_list

    channel_list="$(
        peer channel list 2>&1
    )"

    grep -Fxq \
        "${FABRIC_CHANNEL}" \
        <<< "${channel_list}" \
        || die "Org${org_number} Peer 未加入目标通道"

    local response
    local blockchain_info

    response="$(
        peer channel getinfo \
            -c "${FABRIC_CHANNEL}"
    )"

    blockchain_info="$(
        sed -n \
            's/^Blockchain info: //p' \
            <<< "${response}"
    )"

    [[ -n "${blockchain_info}" ]] \
        || die "无法读取 Org${org_number} 账本信息"

    local height
    local current_hash

    height="$(
        jq -er '.height | tonumber' \
            <<< "${blockchain_info}"
    )"

    current_hash="$(
        jq -er '
            .currentBlockHash
            | select(type == "string" and length > 0)
        ' \
            <<< "${blockchain_info}"
    )"

    [[ "${height}" =~ ^[0-9]+$ ]] \
        || die "账本高度格式错误"

    (( height >= 1 )) \
        || die "账本高度小于 1"

    PEER_HEIGHTS+=("${height}")

    PEER_BLOCK_HASHES+=("${current_hash}")

    printf 'MSP: %s\n' "${CORE_PEER_LOCALMSPID}"

    printf 'Peer endpoint: %s\n' "${CORE_PEER_ADDRESS}"

    printf 'Channel: %s\n' "${FABRIC_CHANNEL}"

    printf 'Ledger height: %s\n' "${height}"

    printf 'Current block hash (Base64): %s\n' "${current_hash}"

    PEERS_PASSED=$((PEERS_PASSED + 1))

    log_success "Org${org_number} Peer 通道验证通过"
}

# ------------------------------------------------------------
# Verify ledger consistency
# ------------------------------------------------------------

verify_ledger_consistency() {

    printf '\n===== LEDGER CONSISTENCY =====\n'

    [[ "${#PEER_HEIGHTS[@]}" -eq 4 ]] \
        || die "Peer 账本高度数量不正确"

    [[ "${#PEER_BLOCK_HASHES[@]}" -eq 4 ]] \
        || die "Peer 区块哈希数量不正确"

    local reference_height="${PEER_HEIGHTS[0]}"

    local reference_hash="${PEER_BLOCK_HASHES[0]}"

    local index

    for index in 0 1 2 3; do

        [[ "${PEER_HEIGHTS[${index}]}" == "${reference_height}" ]] \
            || die "四个 Peer 的账本高度暂不一致"

        [[ "${PEER_BLOCK_HASHES[${index}]}" == "${reference_hash}" ]] \
            || die "相同高度的 Peer 当前区块哈希不一致"

    done

    [[ "${ORDERER_HEIGHT}" == "${reference_height}" ]] \
        || die "Orderer 与 Peer 的账本高度暂不一致"

    printf 'Orderer height: %s\n' "${ORDERER_HEIGHT}"

    printf 'Org1 height: %s\n' "${PEER_HEIGHTS[0]}"

    printf 'Org2 height: %s\n' "${PEER_HEIGHTS[1]}"

    printf 'Org3 height: %s\n' "${PEER_HEIGHTS[2]}"

    printf 'Org4 height: %s\n' "${PEER_HEIGHTS[3]}"

    printf 'Peer block hashes: MATCH\n'

    log_success "静止状态下的账本一致性验证通过"
}

# ------------------------------------------------------------
# Main
# ------------------------------------------------------------

main() {

    initialize_common

    require_env ORDERER_HOST

    printf '\n'
    printf '========================================\n'
    printf ' TrustAgent Fabric Network Verification\n'
    printf '========================================\n'

    verify_orderer

    local org_number

    for org_number in 1 2 3 4; do

        verify_peer "${org_number}"

    done

    verify_ledger_consistency

    printf '\n===== VERIFICATION SUMMARY =====\n'

    printf 'Channel: %s\n' "${FABRIC_CHANNEL}"

    printf 'Orderer active: 1/1\n'

    printf 'Peers verified: %s/4\n' "${PEERS_PASSED}"

    printf 'Ledger consistency: PASS\n'

    [[ "${PEERS_PASSED}" == "4" ]] \
        || die "Peer 验证数量不正确"

    printf '\n'
    printf '========================================\n'
    printf ' NETWORK VERIFICATION PASSED\n'
    printf '========================================\n'
}

main "$@"