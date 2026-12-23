#!/usr/bin/env bash
# 离线初始化演示积分及验收授权身份，专用证书不进入运行时网关。
set -Eeuo pipefail
umask 077
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/common.sh"

use_identity() {
    local org="$1" enrollment="$2" domain
    domain="$(get_org_domain "${org}")"
    export CORE_PEER_LOCALMSPID="$(get_org_msp_id "${org}")"
    export CORE_PEER_MSPCONFIGPATH="$(get_org_directory "${org}")/users/${enrollment}@${domain}/msp"
    export CORE_PEER_TLS_ENABLED=true
    export CORE_PEER_TLS_ROOTCERT_FILE="$(get_org_peer_tls_ca_path "${org}")"
    export CORE_PEER_ADDRESS="peer0.${domain}:${PEER_INTERNAL_PORT:-7051}"
    require_directory "${CORE_PEER_MSPCONFIGPATH}/signcerts"
    require_directory "${CORE_PEER_MSPCONFIGPATH}/keystore"
    require_file "${CORE_PEER_TLS_ROOTCERT_FILE}"
}

main() {
    initialize_common
    use_identity 4 initializer
    local orderer_ca payload invocation org domain tls_ca
    orderer_ca="${ORGANIZATIONS_DIR}/ordererOrganizations/trustagent/orderers/orderer.trustagent/tls/ca.crt"
    require_file "${orderer_ca}"
    payload='{"ai_reviewer_id":"SVC-AI-REVIEWER","supervisor_id":"USR-005"}'
    invocation="$(jq -cn --arg fn "${FABRIC_CONTRACT}:InitializeFinance" --arg p "${payload}" \
        '{Args:[$fn,$p,"finance-initialize-v1"]}')"
    local -a peers=()
    for org in 1 2 3 4; do
        domain="$(get_org_domain "${org}")"
        tls_ca="$(get_org_peer_tls_ca_path "${org}")"
        require_file "${tls_ca}"
        peers+=(--peerAddresses "peer0.${domain}:${PEER_INTERNAL_PORT:-7051}" --tlsRootCertFiles "${tls_ca}")
    done
    # 等待有效提交后才查询余额。失败或超时时退出，重试沿用同一幂等键。
    peer chaincode invoke --orderer "${ORDERER_HOST}:${ORDERER_PORT}" \
        --ordererTLSHostnameOverride "${ORDERER_HOST}" --tls --cafile "${orderer_ca}" \
        --channelID "${FABRIC_CHANNEL}" --name "${FABRIC_CHAINCODE}" \
        --ctor "${invocation}" "${peers[@]}" --waitForEvent --waitForEventTimeout 120s

    local enrollment wallet result entry
    for entry in "1 buyer1 USR-001" "1 buyer2 USR-002" "2 provider2 ORG-002" "3 provider3 ORG-003"; do
        read -r org enrollment wallet <<< "${entry}"
        use_identity "${org}" "${enrollment}"
        invocation="$(jq -cn --arg fn "${FABRIC_CONTRACT}:GetWallet" --arg id "${wallet}" \
            '{Args:[$fn,({wallet_id:$id}|tojson)]}')"
        result="$(peer chaincode query --channelID "${FABRIC_CHANNEL}" --name "${FABRIC_CHAINCODE}" --ctor "${invocation}")"
        jq -e --arg id "${wallet}" '.wallet_id == $id and (.available_balance|type)=="number" and (.frozen_balance|type)=="number"' \
            <<< "${result}" >/dev/null
        jq -c '{wallet_id,available_balance,frozen_balance}' <<< "${result}"
    done
    printf '\nFINANCE INITIALIZATION VERIFIED\n'
    printf 'Existing balances are preserved when initialization is repeated.\n'
}

main "$@"
