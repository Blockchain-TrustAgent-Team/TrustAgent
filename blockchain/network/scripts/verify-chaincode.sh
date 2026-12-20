#!/usr/bin/env bash

set -Eeuo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

source "${SCRIPT_DIR}/common.sh"

DEFINITION_PASSED=0
IDENTITY_PASSED=0

EXPECTED_POLICY=""
REFERENCE_VALIDATION_PARAMETER=""

verify_committed_definitions() {

    echo
    echo "===== COMMITTED DEFINITIONS ====="

    local org_number
    local result
    local validation_parameter

    for org_number in 1 2 3 4; do

        use_org_admin "${org_number}"

        result="$(
            peer lifecycle chaincode querycommitted \
                --channelID "${FABRIC_CHANNEL}" \
                --name "${FABRIC_CHAINCODE}" \
                --output json
        )"

        jq -e \
            --arg version "${CHAINCODE_VERSION}" \
            --arg sequence "${CHAINCODE_SEQUENCE}" \
            '
            .version == $version and
            (.sequence | tostring) == $sequence and
            .init_required != true and
            .endorsement_plugin == "escc" and
            .validation_plugin == "vscc"
            ' <<< "${result}" > /dev/null ||
            die "Org${org_number} 链码定义不符合预期"

        validation_parameter="$(
            jq -er '.validation_parameter' <<< "${result}"
        )"

        if [[ -z "${REFERENCE_VALIDATION_PARAMETER}" ]]; then

            REFERENCE_VALIDATION_PARAMETER="${validation_parameter}"

        else

            [[ "${validation_parameter}" == "${REFERENCE_VALIDATION_PARAMETER}" ]] ||
                die "四个 Peer 的背书策略编码不一致"

        fi

        echo "[PASS] Org${org_number} committed definition"

        DEFINITION_PASSED=$((DEFINITION_PASSED + 1))

    done
}

verify_endorsement_policy() {

    echo
    echo "===== ENDORSEMENT POLICY ====="

    local decoded_policy
    local identity_count
    local index
    local classification
    local principal_type
    local principal_base64
    local decoded_principal

    # 第一层解码：ApplicationPolicy。

    decoded_policy="$(
        printf '%s' "${REFERENCE_VALIDATION_PARAMETER}" |
            base64 -d |
            configtxlator proto_decode \
                --type protos.ApplicationPolicy
    )"

    identity_count="$(
        jq -er '
            .signature_policy.identities |
            select(type == "array") |
            length
        ' <<< "${decoded_policy}"
    )"

    [[ "${identity_count}" == "4" ]] ||
        die "链码背书身份数量不是预期的四个"

    # 第二层解码：MSPRole。
    # 兼容 Base64 字符串和已经展开的 JSON 对象。

    for ((index=0; index<identity_count; index++)); do

        classification="$(
            jq -er \
                --argjson index "${index}" \
                '.signature_policy.identities[$index].principal_classification' \
                <<< "${decoded_policy}"
        )"

        [[ "${classification}" == "ROLE" ]] ||
            die "背书身份 ${index} 不是 ROLE 分类"

        principal_type="$(
            jq -r \
                --argjson index "${index}" \
                '.signature_policy.identities[$index].principal | type' \
                <<< "${decoded_policy}"
        )"

        case "${principal_type}" in

            string)

                principal_base64="$(
                    jq -er \
                        --argjson index "${index}" \
                        '
                        .signature_policy.identities[$index].principal |
                        select(length > 0)
                        ' \
                        <<< "${decoded_policy}"
                )"

                decoded_principal="$(
                    printf '%s' "${principal_base64}" |
                        base64 -d |
                        configtxlator proto_decode \
                            --type common.MSPRole
                )"

                ;;

            object)

                decoded_principal="$(
                    jq -ce \
                        --argjson index "${index}" \
                        '.signature_policy.identities[$index].principal' \
                        <<< "${decoded_policy}"
                )"

                ;;

            *)

                die "不支持的背书身份数据类型：${principal_type}"

                ;;

        esac

        jq -e '
            (.msp_identifier | type == "string" and length > 0) and
            .role == "PEER"
        ' <<< "${decoded_principal}" > /dev/null ||
            die "背书身份 ${index} 的 MSPRole 验证失败"

        decoded_policy="$(
            jq \
                --argjson index "${index}" \
                --argjson principal "${decoded_principal}" \
                '
                .signature_policy.identities[$index].principal =
                    $principal
                ' \
                <<< "${decoded_policy}"
        )"

    done

    jq . <<< "${decoded_policy}"

    # 验证四组织三背书策略的完整语义。

    jq -e '

        .signature_policy.version == 0 and

        .signature_policy.rule.n_out_of.n == 3 and

        (.signature_policy.rule.n_out_of.rules | length) == 4 and

        (
            [
                .signature_policy.rule.n_out_of.rules[].signed_by
            ] | sort
        ) == [0, 1, 2, 3] and

        (.signature_policy.identities | length) == 4 and

        (
            [
                .signature_policy.identities[].principal.msp_identifier
            ] | sort
        ) == [
            "Org1MSP",
            "Org2MSP",
            "Org3MSP",
            "Org4MSP"
        ] and

        all(
            .signature_policy.identities[];
            .principal_classification == "ROLE" and
            .principal.role == "PEER"
        )

    ' <<< "${decoded_policy}" > /dev/null ||
        die "实际链上背书策略不是预期的四组织三背书策略"

    log_success "已提交链码背书策略验证通过"
}

use_business_identity() {

    local org_number="$1"
    local enrollment_id="$2"

    local domain
    local org_directory
    local identity_msp

    domain="$(get_org_domain "${org_number}")"

    org_directory="$(get_org_directory "${org_number}")"

    identity_msp="${org_directory}/users/${enrollment_id}@${domain}/msp"

    require_directory "${identity_msp}"

    require_directory "${identity_msp}/signcerts"

    require_directory "${identity_msp}/keystore"

    export CORE_PEER_LOCALMSPID

    CORE_PEER_LOCALMSPID="$(get_org_msp_id "${org_number}")"

    export CORE_PEER_MSPCONFIGPATH="${identity_msp}"

    export CORE_PEER_TLS_ENABLED=true

    export CORE_PEER_TLS_ROOTCERT_FILE

    CORE_PEER_TLS_ROOTCERT_FILE="$(
        get_org_peer_tls_ca_path "${org_number}"
    )"

    export CORE_PEER_ADDRESS="peer0.${domain}:7051"

    require_file "${CORE_PEER_TLS_ROOTCERT_FILE}"
}

verify_identity_call() {

    local org_number="$1"
    local enrollment_id="$2"
    local actor_id="$3"
    local role="$4"

    local expected_msp
    local actual_msp
    local invocation_json

    expected_msp="$(get_org_msp_id "${org_number}")"

    use_business_identity \
        "${org_number}" \
        "${enrollment_id}"

    invocation_json="$(
        jq -cn \
            --arg function "${FABRIC_CONTRACT}:GetCallerMSP" \
            '{Args: [$function]}'
    )"

    actual_msp="$(
        peer chaincode query \
            --channelID "${FABRIC_CHANNEL}" \
            --name "${FABRIC_CHAINCODE}" \
            --ctor "${invocation_json}"
    )"

    [[ "${actual_msp}" == "${expected_msp}" ]] ||
        die "身份 ${enrollment_id} 返回了非预期 MSP：${actual_msp}"

    printf '[PASS] %s | %s | %s | %s\n' \
        "${enrollment_id}" \
        "${actor_id}" \
        "${role}" \
        "${actual_msp}"

    IDENTITY_PASSED=$((IDENTITY_PASSED + 1))
}

verify_business_identity_calls() {

    echo
    echo "===== BUSINESS IDENTITY CALLS ====="

    local org_number
    local identities_json
    local enrollment_id
    local actor_id
    local role

    for org_number in 1 2 3 4; do

        identities_json="$(
            get_org_config "${org_number}" |
                jq -r '
                    .business_identities[] |
                    [
                        .enrollment_id,
                        .actor_id,
                        .role
                    ] |
                    @tsv
                '
        )"

        [[ -n "${identities_json}" ]] ||
            die "Org${org_number} 未配置业务身份"

        while IFS=$'\t' read -r enrollment_id actor_id role; do

            verify_identity_call \
                "${org_number}" \
                "${enrollment_id}" \
                "${actor_id}" \
                "${role}"

        done <<< "${identities_json}"

    done

    [[ "${IDENTITY_PASSED}" -eq 10 ]] ||
        die "业务身份调用数量不符合预期"
}

main() {

    initialize_common

    require_env CHAINCODE_VERSION

    require_env CHAINCODE_SEQUENCE

    require_env FABRIC_CONTRACT

    echo
    echo "========================================"
    echo " TrustAgent Chaincode Verification"
    echo "========================================"

    echo "Channel: ${FABRIC_CHANNEL}"

    echo "Chaincode: ${FABRIC_CHAINCODE}"

    echo "Contract: ${FABRIC_CONTRACT}"

    verify_committed_definitions

    verify_endorsement_policy

    verify_business_identity_calls

    echo
    echo "===== VERIFICATION SUMMARY ====="

    echo "Committed definitions: ${DEFINITION_PASSED}/4"

    echo "Endorsement policy: PASS"

    echo "Business identity calls: ${IDENTITY_PASSED}/10"

    echo
    echo "========================================"
    echo " CHAINCODE VERIFICATION PASSED"
    echo "========================================"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then

    main "$@"

fi