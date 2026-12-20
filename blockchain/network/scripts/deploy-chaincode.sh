#!/usr/bin/env bash

set -Eeuo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

source "${SCRIPT_DIR}/common.sh"

CHAINCODE_SOURCE_DIR="${PROJECT_ROOT}/blockchain/chaincode"

PACKAGE_FILE=""
PACKAGE_ID=""
CHAINCODE_LABEL=""
STAGING_DIR=""

ORDERER_ADDRESS="orderer.trustagent:7050"

ORDERER_TLS_CA="${ORGANIZATIONS_DIR}/ordererOrganizations/trustagent/orderers/orderer.trustagent/tls/ca.crt"

declare -a PEER_CONNECTION_ARGS=()

cleanup() {
    if [[ -n "${STAGING_DIR}" && -d "${STAGING_DIR}" ]]; then
        rm -rf -- "${STAGING_DIR}"
    fi
}



validate_deployment_config() {

    require_env CHAINCODE_VERSION
    require_env CHAINCODE_SEQUENCE
    require_env CHAINCODE_ENDORSEMENT_POLICY

    [[ "${CHAINCODE_SEQUENCE}" == "1" ]] ||
        die "本脚本当前仅支持首次部署，sequence 必须为 1"

    [[ "${CHAINCODE_VERSION}" =~ ^[A-Za-z0-9._-]+$ ]] ||
        die "非法链码版本"

    [[ "${FABRIC_CHAINCODE}" =~ ^[A-Za-z0-9_-]+$ ]] ||
        die "非法链码名称"

    require_directory "${CHAINCODE_SOURCE_DIR}"

    require_file "${CHAINCODE_SOURCE_DIR}/package.json"

    require_file "${CHAINCODE_SOURCE_DIR}/package-lock.json"

    require_file "${CHAINCODE_SOURCE_DIR}/dist/index.js"

    require_file "${ORDERER_TLS_CA}"

    require_directory "${CHANNEL_ARTIFACTS_DIR}"

    CHAINCODE_LABEL="${FABRIC_CHAINCODE}_${CHAINCODE_VERSION}"

    PACKAGE_FILE="${CHANNEL_ARTIFACTS_DIR}/${CHAINCODE_LABEL}.tar.gz"

    log_success "链码部署配置检查通过"
}

print_deployment_config() {

    echo
    echo "========================================"
    echo " TrustAgent Chaincode Deployment"
    echo "========================================"

    echo "Channel: ${FABRIC_CHANNEL}"
    echo "Chaincode: ${FABRIC_CHAINCODE}"
    echo "Version: ${CHAINCODE_VERSION}"
    echo "Sequence: ${CHAINCODE_SEQUENCE}"
    echo "Label: ${CHAINCODE_LABEL}"
    echo "Policy: ${CHAINCODE_ENDORSEMENT_POLICY}"
    echo "Orderer: ${ORDERER_ADDRESS}"
}

normalize_chaincode_list() {

    local raw_json="$1"
    local field_name="$2"

    local normalized_json

    normalized_json="$(
        jq -ce \
            --arg field "${field_name}" \
            '
            if type != "object" then

                error("Expected a JSON object")

            elif length == 0 then

                []

            elif has($field) then

                if (.[$field] | type) == "array" then

                    .[$field]

                elif .[$field] == null then

                    []

                else

                    error("Invalid chaincode list field")

                end

            else

                error("Expected chaincode list field is missing")

            end
            ' <<< "${raw_json}"
    )" || die "无法解析 Fabric 链码列表：${field_name}"

    printf '%s\n' "${normalized_json}"
}

query_committed_chaincodes() {

    local raw_json
    local normalized_json

    raw_json="$(
        peer lifecycle chaincode querycommitted \
            --channelID "${FABRIC_CHANNEL}" \
            --output json
    )" || die "已提交链码定义查询失败"

    normalized_json="$(
        normalize_chaincode_list \
            "${raw_json}" \
            "chaincode_definitions"
    )" || die "已提交链码定义解析失败"

    jq -e '
        all(
            .[];
            type == "object" and
            (.name | type) == "string" and
            (.name | length) > 0
        )
    ' <<< "${normalized_json}" > /dev/null ||
        die "已提交链码定义列表存在非法记录"

    printf '%s\n' "${normalized_json}"
}

query_installed_chaincodes() {

    local raw_json
    local normalized_json

    raw_json="$(
        peer lifecycle chaincode queryinstalled \
            --output json
    )" || die "已安装链码查询失败"

    normalized_json="$(
        normalize_chaincode_list \
            "${raw_json}" \
            "installed_chaincodes"
    )" || die "已安装链码列表解析失败"

    jq -e '
        all(
            .[];
            type == "object" and
            (.package_id | type) == "string" and
            (.package_id | length) > 0 and
            (.label | type) == "string" and
            (.label | length) > 0
        )
    ' <<< "${normalized_json}" > /dev/null ||
        die "已安装链码列表存在非法记录"

    printf '%s\n' "${normalized_json}"
}

ensure_first_deployment() {

    echo
    echo "===== EXISTING DEFINITION CHECK ====="

    use_org_admin 1

    local committed_json
    local committed_count

    committed_json="$(query_committed_chaincodes)"

    committed_count="$(
        jq 'length' <<< "${committed_json}"
    )"

    echo "Committed chaincode count: ${committed_count}"

    if jq -e \
        --arg name "${FABRIC_CHAINCODE}" \
        '
        any(.[]; .name == $name)
        ' <<< "${committed_json}" > /dev/null; then

        die "链码定义已经提交，请执行验证脚本，不允许直接覆盖"
    fi

    log_success "当前通道不存在同名已提交链码"
}

prepare_chaincode_package() {

    echo
    echo "===== CHAINCODE PACKAGING ====="

    STAGING_DIR="$(mktemp -d)"

    cp "${CHAINCODE_SOURCE_DIR}/package.json" \
        "${STAGING_DIR}/package.json"

    cp "${CHAINCODE_SOURCE_DIR}/package-lock.json" \
        "${STAGING_DIR}/package-lock.json"

    cp -R "${CHAINCODE_SOURCE_DIR}/dist" \
        "${STAGING_DIR}/dist"

    require_file "${STAGING_DIR}/dist/index.js"

    jq -e '
        .main == "dist/index.js" and
        (.scripts.start | type) == "string"
    ' "${STAGING_DIR}/package.json" > /dev/null ||
        die "链码 package.json 入口配置不符合预期"

    if [[ -f "${PACKAGE_FILE}" ]]; then

        log_info "发现已有链码安装包，将验证其内容"

        local comparison_dir
        local packaged_source_dir

        comparison_dir="${STAGING_DIR}/.comparison"

        mkdir -p "${comparison_dir}"

        tar -xzf "${PACKAGE_FILE}" \
            -C "${comparison_dir}" \
            metadata.json code.tar.gz

        jq -e \
            --arg label "${CHAINCODE_LABEL}" \
            '
            .label == $label and
            .type == "node"
            ' "${comparison_dir}/metadata.json" > /dev/null ||
            die "已有安装包元数据不一致"

        mkdir -p "${comparison_dir}/code"

        tar -xzf "${comparison_dir}/code.tar.gz" \
            -C "${comparison_dir}/code"

        packaged_source_dir="${comparison_dir}/code/src"

        require_directory "${packaged_source_dir}"

        require_file "${packaged_source_dir}/package.json"

        require_file "${packaged_source_dir}/package-lock.json"

        require_directory "${packaged_source_dir}/dist"

        require_file "${packaged_source_dir}/dist/index.js"

        cmp "${STAGING_DIR}/package.json" \
            "${packaged_source_dir}/package.json" ||
            die "已有安装包 package.json 不一致"

        cmp "${STAGING_DIR}/package-lock.json" \
            "${packaged_source_dir}/package-lock.json" ||
            die "已有安装包依赖锁定文件不一致"

        diff -qr "${STAGING_DIR}/dist" \
            "${packaged_source_dir}/dist" ||
            die "已有安装包构建产物不一致"

        log_success "已有安装包与当前构建产物一致"

    else

        peer lifecycle chaincode package \
            "${PACKAGE_FILE}" \
            --path "${STAGING_DIR}" \
            --lang node \
            --label "${CHAINCODE_LABEL}"

        log_success "链码安装包生成完成"
    fi

    PACKAGE_ID="$(
        peer lifecycle chaincode calculatepackageid \
            "${PACKAGE_FILE}"
    )"

    [[ "${PACKAGE_ID}" == "${CHAINCODE_LABEL}:"* ]] ||
        die "链码 Package ID 格式不符合预期"

    echo "Package label: ${CHAINCODE_LABEL}"

    echo "Package ID: ${PACKAGE_ID}"

    sha256sum "${PACKAGE_FILE}"
}

install_chaincode_for_org() {

    local org_number="$1"

    echo
    echo "===== ORG${org_number} INSTALL ====="

    use_org_admin "${org_number}"

    local installed_json

    installed_json="$(query_installed_chaincodes)"

    echo "Installed chaincode count: $(jq 'length' <<< "${installed_json}")"

    if jq -e \
        --arg id "${PACKAGE_ID}" \
        '
        any(.[]; .package_id == $id)
        ' <<< "${installed_json}" > /dev/null; then

        log_info "Org${org_number} 已安装相同 Package ID"

    else

        if jq -e \
            --arg label "${CHAINCODE_LABEL}" \
            '
            any(.[]; .label == $label)
            ' <<< "${installed_json}" > /dev/null; then

            die "Org${org_number} 已存在同标签但不同 Package ID 的安装包"
        fi

        peer lifecycle chaincode install \
            "${PACKAGE_FILE}"

    fi

    installed_json="$(query_installed_chaincodes)"

    jq -e \
        --arg id "${PACKAGE_ID}" \
        --arg label "${CHAINCODE_LABEL}" \
        '
        any(
            .[];
            .package_id == $id and
            .label == $label
        )
        ' <<< "${installed_json}" > /dev/null ||
        die "Org${org_number} 链码安装结果验证失败"

    log_success "Org${org_number} 链码安装验证通过"
}

approve_chaincode_for_org() {

    local org_number="$1"

    local approved_json=""
    local readiness_json=""
    local org_msp_id=""
    local approval_state=""
    local query_error_file=""

    echo
    echo "===== ORG${org_number} APPROVAL ====="

    use_org_admin "${org_number}"

    org_msp_id="$(get_org_msp_id "${org_number}")"

    # 先查询当前组织对目标链码定义的审批状态。
    # 查询失败时直接停止，不将网络异常误判为未审批。

    readiness_json="$(
        peer lifecycle chaincode checkcommitreadiness \
            --channelID "${FABRIC_CHANNEL}" \
            --name "${FABRIC_CHAINCODE}" \
            --version "${CHAINCODE_VERSION}" \
            --sequence "${CHAINCODE_SEQUENCE}" \
            --signature-policy "${CHAINCODE_ENDORSEMENT_POLICY}" \
            --output json
    )" || die "Org${org_number} 链码审批就绪状态查询失败"

    jq -e \
        --arg msp_id "${org_msp_id}" \
        '
        (.approvals | type == "object") and
        (.approvals[$msp_id] | type == "boolean")
        ' <<< "${readiness_json}" > /dev/null ||
        die "Org${org_number} 审批就绪状态返回结构异常"

    approval_state="$(
        jq -r \
            --arg msp_id "${org_msp_id}" \
            '.approvals[$msp_id]' \
            <<< "${readiness_json}"
    )"

    # 查询当前组织已有的审批定义。
    # 即使 readiness 为 false，也不能直接覆盖已有审批。

    query_error_file="$(mktemp)"

    if approved_json="$(
        peer lifecycle chaincode queryapproved \
            --channelID "${FABRIC_CHANNEL}" \
            --name "${FABRIC_CHAINCODE}" \
            --sequence "${CHAINCODE_SEQUENCE}" \
            --output json \
            2> "${query_error_file}"
    )"; then

        rm -f "${query_error_file}"

        jq -e \
            --arg version "${CHAINCODE_VERSION}" \
            --arg sequence "${CHAINCODE_SEQUENCE}" \
            --arg package_id "${PACKAGE_ID}" \
            '
            .version == $version and
            (.sequence | tostring) == $sequence and
            .init_required != true and
            .endorsement_plugin == "escc" and
            .validation_plugin == "vscc" and
            .source.Type.LocalPackage.package_id == $package_id
            ' <<< "${approved_json}" > /dev/null ||
            die "Org${org_number} 已有审批参数不一致，禁止自动覆盖"

        [[ "${approval_state}" == "true" ]] ||
            die "Org${org_number} 已有审批与目标链码定义不一致"

        log_info "Org${org_number} 已审批相同链码定义，跳过审批交易"

        log_success "Org${org_number} 链码审批验证通过"

        return 0

    else

        # 仅在明确不存在目标审批定义时允许首次审批。
        # TLS、权限、连接等其他查询异常一律停止。

        local expected_missing_error

        expected_missing_error="could not fetch approved chaincode definition (name: '${FABRIC_CHAINCODE}', sequence: '${CHAINCODE_SEQUENCE}') on channel '${FABRIC_CHANNEL}'"

        if ! grep -Fq -- \
            "${expected_missing_error}" \
            "${query_error_file}"; then

            cat "${query_error_file}" >&2

            rm -f "${query_error_file}"

            die "Org${org_number} 已有审批查询失败，禁止盲目提交"

        fi

        rm -f "${query_error_file}"

        [[ "${approval_state}" == "false" ]] ||
            die "Org${org_number} 审批查询与就绪状态不一致"

        log_info "Org${org_number} 尚未审批目标链码定义"

    fi

    # 仅对确认尚未审批的组织提交真实审批交易。

    peer lifecycle chaincode approveformyorg \
        --orderer "${ORDERER_ADDRESS}" \
        --ordererTLSHostnameOverride "orderer.trustagent" \
        --tls \
        --cafile "${ORDERER_TLS_CA}" \
        --channelID "${FABRIC_CHANNEL}" \
        --name "${FABRIC_CHAINCODE}" \
        --version "${CHAINCODE_VERSION}" \
        --package-id "${PACKAGE_ID}" \
        --sequence "${CHAINCODE_SEQUENCE}" \
        --signature-policy "${CHAINCODE_ENDORSEMENT_POLICY}" \
        --waitForEvent \
        --waitForEventTimeout 120s

    # 提交后重新查询实际审批记录。

    approved_json="$(
        peer lifecycle chaincode queryapproved \
            --channelID "${FABRIC_CHANNEL}" \
            --name "${FABRIC_CHAINCODE}" \
            --sequence "${CHAINCODE_SEQUENCE}" \
            --output json
    )" || die "Org${org_number} 审批后查询失败"

    jq -e \
        --arg version "${CHAINCODE_VERSION}" \
        --arg sequence "${CHAINCODE_SEQUENCE}" \
        --arg package_id "${PACKAGE_ID}" \
        '
        .version == $version and
        (.sequence | tostring) == $sequence and
        .init_required != true and
        .endorsement_plugin == "escc" and
        .validation_plugin == "vscc" and
        .source.Type.LocalPackage.package_id == $package_id
        ' <<< "${approved_json}" > /dev/null ||
        die "Org${org_number} 审批后链码定义验证失败"

    readiness_json="$(
        peer lifecycle chaincode checkcommitreadiness \
            --channelID "${FABRIC_CHANNEL}" \
            --name "${FABRIC_CHAINCODE}" \
            --version "${CHAINCODE_VERSION}" \
            --sequence "${CHAINCODE_SEQUENCE}" \
            --signature-policy "${CHAINCODE_ENDORSEMENT_POLICY}" \
            --output json
    )" || die "Org${org_number} 审批后就绪状态查询失败"

    jq -e \
        --arg msp_id "${org_msp_id}" \
        '.approvals[$msp_id] == true' \
        <<< "${readiness_json}" > /dev/null ||
        die "Org${org_number} 审批后就绪状态验证失败"

    log_success "Org${org_number} 链码审批验证通过"
}

check_commit_readiness() {

    echo
    echo "===== COMMIT READINESS ====="

    use_org_admin 1

    local readiness_json

    readiness_json="$(
        peer lifecycle chaincode checkcommitreadiness \
            --channelID "${FABRIC_CHANNEL}" \
            --name "${FABRIC_CHAINCODE}" \
            --version "${CHAINCODE_VERSION}" \
            --sequence "${CHAINCODE_SEQUENCE}" \
            --signature-policy "${CHAINCODE_ENDORSEMENT_POLICY}" \
            --output json
    )"

    jq . <<< "${readiness_json}"

    jq -e '
        .approvals.Org1MSP == true and
        .approvals.Org2MSP == true and
        .approvals.Org3MSP == true and
        .approvals.Org4MSP == true
    ' <<< "${readiness_json}" > /dev/null ||
        die "尚未取得全部四个组织的链码审批"

    log_success "四组织链码审批状态全部为 true"
}

build_peer_connection_args() {

    PEER_CONNECTION_ARGS=()

    local org_number
    local domain
    local tls_ca

    for org_number in 1 2 3 4; do

        domain="$(get_org_domain "${org_number}")"

        tls_ca="$(get_org_peer_tls_ca_path "${org_number}")"

        require_file "${tls_ca}"

        PEER_CONNECTION_ARGS+=(
            --peerAddresses
            "peer0.${domain}:7051"
            --tlsRootCertFiles
            "${tls_ca}"
        )

    done
}

commit_chaincode_definition() {

    echo
    echo "===== COMMIT CHAINCODE DEFINITION ====="

    use_org_admin 1

    build_peer_connection_args

    peer lifecycle chaincode commit \
        --orderer "${ORDERER_ADDRESS}" \
        --ordererTLSHostnameOverride "orderer.trustagent" \
        --tls \
        --cafile "${ORDERER_TLS_CA}" \
        --channelID "${FABRIC_CHANNEL}" \
        --name "${FABRIC_CHAINCODE}" \
        --version "${CHAINCODE_VERSION}" \
        --sequence "${CHAINCODE_SEQUENCE}" \
        --signature-policy "${CHAINCODE_ENDORSEMENT_POLICY}" \
        "${PEER_CONNECTION_ARGS[@]}" \
        --waitForEvent \
        --waitForEventTimeout 120s || return $?

    log_success "链码定义提交命令执行完成"
}

verify_committed_definition() {

    echo
    echo "===== COMMITTED DEFINITION ====="

    local org_number
    local committed_json

    for org_number in 1 2 3 4; do

        use_org_admin "${org_number}"

        committed_json="$(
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
            .init_required != true
            ' <<< "${committed_json}" > /dev/null ||
            die "Org${org_number} 已提交定义验证失败"

        echo "Org${org_number}: version=${CHAINCODE_VERSION}, sequence=${CHAINCODE_SEQUENCE}"

    done

    log_success "四个 Peer 均已查询到已提交链码定义"
}

main() {

    trap cleanup EXIT

    trap 'log_error "链码部署失败，行号：${LINENO}。请检查实际链上状态后再继续。"' ERR

    initialize_common

    validate_deployment_config

    print_deployment_config

    local mode="${1:-}"

    case "${mode}" in

        package)

            ensure_first_deployment

            prepare_chaincode_package

            echo
            echo "CHAINCODE PACKAGING COMPLETED"
            ;;

        install)

            ensure_first_deployment

            prepare_chaincode_package

            local org_number

            for org_number in 1 2 3 4; do
                install_chaincode_for_org "${org_number}"
            done

            echo
            echo "CHAINCODE INSTALLATION COMPLETED"
            ;;

        approve)

            ensure_first_deployment

            prepare_chaincode_package

            local org_number

            for org_number in 1 2 3 4; do
                approve_chaincode_for_org "${org_number}"
            done

            check_commit_readiness

            echo
            echo "CHAINCODE APPROVAL COMPLETED"
            ;;

        commit)

            ensure_first_deployment

            check_commit_readiness

            commit_chaincode_definition

            verify_committed_definition

            echo
            echo "CHAINCODE COMMIT COMPLETED"
            ;;

        *)

            die "Usage: deploy-chaincode.sh {package|install|approve|commit}"
            ;;

    esac
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi