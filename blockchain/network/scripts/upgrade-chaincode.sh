#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/deploy-chaincode.sh"
# Read-only validation of the first chaincode upgrade.

UPGRADE_BASE_VERSION="1.0"
UPGRADE_BASE_SEQUENCE="1"

UPGRADE_TARGET_VERSION="2.0"
UPGRADE_TARGET_SEQUENCE="2"

case "${UPGRADE_PROFILE:-first}" in
    first) ;;
    buyer-v1)
        UPGRADE_BASE_VERSION="2.0"
        UPGRADE_BASE_SEQUENCE="2"
        UPGRADE_TARGET_VERSION="3.0"
        UPGRADE_TARGET_SEQUENCE="3"
        ;;
    *) echo '[BLOCKED] Unknown upgrade profile.' >&2; exit 1 ;;
esac

UPGRADE_EXPECTED_CHANNEL="trustagent-channel"
UPGRADE_EXPECTED_CHAINCODE="trustagent"

UPGRADE_EXPECTED_POLICY="OutOf(3, 'Org1MSP.peer', 'Org2MSP.peer', 'Org3MSP.peer', 'Org4MSP.peer')"


upgrade_error() {

    printf '[BLOCKED] %s\n' "$*" >&2

    return 1
}


validate_upgrade_target() {

    [[ "${FABRIC_CHANNEL:-}" == "${UPGRADE_EXPECTED_CHANNEL}" ]] ||
        upgrade_error "Unexpected upgrade channel." ||
        return 1

    [[ "${FABRIC_CHAINCODE:-}" == "${UPGRADE_EXPECTED_CHAINCODE}" ]] ||
        upgrade_error "Unexpected chaincode name." ||
        return 1

    [[ "${CHAINCODE_VERSION:-}" == "${UPGRADE_TARGET_VERSION}" ]] ||
        upgrade_error "Unexpected target version." ||
        return 1

    [[ "${CHAINCODE_SEQUENCE:-}" == "${UPGRADE_TARGET_SEQUENCE}" ]] ||
        upgrade_error "Unexpected target sequence." ||
        return 1

    [[ "${CHAINCODE_ENDORSEMENT_POLICY:-}" == "${UPGRADE_EXPECTED_POLICY}" ]] ||
        upgrade_error "Unexpected endorsement policy." ||
        return 1

    return 0
}


validate_committed_upgrade_base() {

    local definition_json="$1"

    jq -e \
        --arg version "${UPGRADE_BASE_VERSION}" \
        --arg sequence "${UPGRADE_BASE_SEQUENCE}" \
        '
        type == "object" and
        .version == $version and
        (.sequence | tostring) == $sequence and
        (.init_required // false) == false and
        .endorsement_plugin == "escc" and
        .validation_plugin == "vscc" and
        (.validation_parameter | type) == "string" and
        (.validation_parameter | length) > 0 and
        ((.collections // {}) | type) == "object" and
        ((.collections.config // []) | length) == 0
        ' <<< "${definition_json}" > /dev/null ||
        upgrade_error "Current committed definition is not the expected baseline." ||
        return 1

    return 0
}


normalize_upgrade_definition() {

    local definition_json="$1"

    validate_committed_upgrade_base \
        "${definition_json}" ||
        return 1

    jq -ceS '
        {
            version,
            sequence: (.sequence | tostring),
            init_required: (.init_required // false),
            endorsement_plugin,
            validation_plugin,
            validation_parameter,
            collections: (.collections.config // [])
        }
        ' <<< "${definition_json}"
}


validate_four_org_definitions() {

    [[ "$#" -eq 4 ]] ||
        upgrade_error "Exactly four organization definitions required." ||
        return 1

    local reference=""
    local normalized=""
    local definition=""

    for definition in "$@"; do

        normalized="$(
            normalize_upgrade_definition "${definition}"
        )" || return 1

        if [[ -z "${reference}" ]]; then

            reference="${normalized}"

        elif [[ "${reference}" != "${normalized}" ]]; then

            upgrade_error "Committed definitions differ across organizations."

            return 1

        fi

    done

    return 0
}


query_upgrade_base_definition() {

    peer lifecycle chaincode querycommitted \
        --channelID "${FABRIC_CHANNEL}" \
        --name "${FABRIC_CHAINCODE}" \
        --output json
}


check_upgrade_base_on_all_peers() {

    local org_number
    local definition

    local -a definitions=()

    for org_number in 1 2 3 4; do

        use_org_admin "${org_number}" ||
            return 1

        definition="$(
            query_upgrade_base_definition
        )" ||
            upgrade_error "Org${org_number} committed definition query failed." ||
            return 1

        definitions+=("${definition}")

    done

    validate_four_org_definitions \
        "${definitions[@]}" ||
        return 1

    printf '[PASS] Four peers agree on baseline version=%s sequence=%s\n' \
        "${UPGRADE_BASE_VERSION}" \
        "${UPGRADE_BASE_SEQUENCE}"

    return 0
}

# Read-only approval preflight for the first chaincode upgrade.



query_org_upgrade_approval_state() {

    local org_number="$1"

    use_org_admin "${org_number}" ||
        die "Unable to select organization administrator."

    local msp_id
    local readiness_json
    local approval_state
    local approved_json
    local error_file

    msp_id="$(get_org_msp_id "${org_number}")" ||
        die "Unable to resolve organization MSP."

    readiness_json="$(
        peer lifecycle chaincode checkcommitreadiness \
            --channelID "${FABRIC_CHANNEL}" \
            --name "${FABRIC_CHAINCODE}" \
            --version "${CHAINCODE_VERSION}" \
            --sequence "${CHAINCODE_SEQUENCE}" \
            --signature-policy "${CHAINCODE_ENDORSEMENT_POLICY}" \
            --output json
    )" ||
        die "Org${org_number} readiness query failed."

    approval_state="$(
        jq -er \
            --arg msp "${msp_id}" \
            '
            if (.approvals | type) == "object" and
               (.approvals[$msp] | type) == "boolean"
            then
                .approvals[$msp] | tostring
            else
                error("Invalid approval state")
            end
            ' <<< "${readiness_json}"
    )" ||
        die "Org${org_number} invalid readiness response."

    error_file="$(mktemp)" ||
        die "Unable to create temporary query file."

    if approved_json="$(
        peer lifecycle chaincode queryapproved \
            --channelID "${FABRIC_CHANNEL}" \
            --name "${FABRIC_CHAINCODE}" \
            --sequence "${CHAINCODE_SEQUENCE}" \
            --output json \
            2> "${error_file}"
    )"; then

        rm -f -- "${error_file}"

        if jq -e \
            --arg version "${CHAINCODE_VERSION}" \
            --arg sequence "${CHAINCODE_SEQUENCE}" \
            --arg package_id "${PACKAGE_ID}" \
            '
            type == "object" and
            .version == $version and
            (.sequence | tostring) == $sequence and
            (
                (has("init_required") | not) or
                .init_required == false
            ) and
            .endorsement_plugin == "escc" and
            .validation_plugin == "vscc" and
            .source.Type.LocalPackage.package_id == $package_id and
            (
                (.collections // {}) | type
            ) == "object" and
            (
                (.collections.config // []) | type
            ) == "array" and
            (
                (.collections.config // []) | length
            ) == 0
            ' <<< "${approved_json}" > /dev/null &&
            [[ "${approval_state}" == "true" ]]; then

            echo "APPROVED"

        else

            echo "CONFLICT"

        fi

        return 0

    fi

    local expected_error

    expected_error="could not fetch approved chaincode definition (name: '${FABRIC_CHAINCODE}', sequence: '${CHAINCODE_SEQUENCE}') on channel '${FABRIC_CHANNEL}'"

    if grep -Fq -- "${expected_error}" "${error_file}"; then

        rm -f -- "${error_file}"

        if [[ "${approval_state}" == "false" ]]; then

            echo "MISSING"

        else

            echo "CONFLICT"

        fi

        return 0

    fi

    rm -f -- "${error_file}"

    die "Org${org_number} approval query outcome unknown."
}


check_all_upgrade_approval_states() {

    local org_number
    local approval_state

    local approved_count=0
    local missing_count=0

    for org_number in 1 2 3 4; do

        approval_state="$(
            query_org_upgrade_approval_state \
                "${org_number}"
        )" ||
            die "Org${org_number} approval state unavailable."

        case "${approval_state}" in

            APPROVED)

                approved_count=$((approved_count + 1))
                ;;

            MISSING)

                missing_count=$((missing_count + 1))
                ;;

            CONFLICT)

                die "Org${org_number} conflicting approval detected."
                ;;

            *)

                die "Unexpected organization approval state."
                ;;

        esac

        echo "Org${org_number} approval: ${approval_state}"

    done

    echo "Approved organizations: ${approved_count}/4"

    echo "Missing approvals: ${missing_count}/4"

    log_success "Four-organization approval preflight passed."
}

# TrustAgent first business chaincode upgrade.
# Lifecycle preparation only: no commit operation.







validate_upgrade_mode() {

    case "${1:-}" in

        check|install|approve|readiness)
            return 0
            ;;

        *)
            upgrade_error "Unsupported upgrade preparation mode."

            return 1
            ;;

    esac
}


validate_upgrade_package_identity() {

    local source_commit="$1"

    local expected_package_id="$2"

    [[ "${source_commit}" =~ ^[a-f0-9]{40}$ ]] ||
        die "Full source commit hash required."

    [[ "${expected_package_id}" == "trustagent_${UPGRADE_TARGET_VERSION}:"* && "${expected_package_id##*:}" =~ ^[a-f0-9]{64}$ ]] ||
        die "Invalid upgrade Package ID."
}


configure_upgrade_target() {

    export CHAINCODE_VERSION="${UPGRADE_TARGET_VERSION}"

    export CHAINCODE_SEQUENCE="${UPGRADE_TARGET_SEQUENCE}"

    export CHAINCODE_ENDORSEMENT_POLICY="${UPGRADE_EXPECTED_POLICY}"

    CHAINCODE_LABEL="${FABRIC_CHAINCODE}_${CHAINCODE_VERSION}"

    validate_upgrade_target ||
        die "Upgrade target configuration rejected."

    require_file "${ORDERER_TLS_CA}"
}


prepare_verified_upgrade_package() {

    local source_commit="$1"

    local expected_package_id="$2"

    validate_upgrade_package_identity \
        "${source_commit}" \
        "${expected_package_id}"

    local package_directory

    package_directory="${PROJECT_ROOT}/runtime/chaincode-upgrade/${source_commit}/fabric-package"

    local source_package

    source_package="${package_directory}/${CHAINCODE_LABEL}.tar.gz"

    local manifest_file

    manifest_file="${package_directory}/fabric-package-manifest.json"

    require_directory "${package_directory}"

    require_file "${source_package}"

    require_file "${manifest_file}"

    [[ ! -L "${package_directory}" ]] ||
        die "Symbolic package directory rejected."

    [[ ! -L "${source_package}" ]] ||
        die "Symbolic package file rejected."

    [[ ! -L "${manifest_file}" ]] ||
        die "Symbolic package manifest rejected."

    local expected_hash

    expected_hash="${expected_package_id#*:}"

    jq -e \
        --arg commit "${source_commit}" \
        --arg id "${expected_package_id}" \
        --arg label "${CHAINCODE_LABEL}" \
        --arg hash "${expected_hash}" \
        --arg filename "${CHAINCODE_LABEL}.tar.gz" \
        '
        .schema_version == 1 and
        .source_commit == $commit and
        .package_id == $id and
        .package_label == $label and
        .package_sha256 == $hash and
        .package_filename == $filename and
        (.package_size_bytes | type) == "number" and
        .package_size_bytes > 0 and
        .package_size_bytes <= 167772160
        ' "${manifest_file}" > /dev/null ||
        die "Upgrade package manifest mismatch."

    local expected_size

    expected_size="$(
        jq -er '.package_size_bytes' "${manifest_file}"
    )"

    local actual_size

    actual_size="$(stat -c '%s' "${source_package}")"

    [[ "${actual_size}" == "${expected_size}" ]] ||
        die "Upgrade package size mismatch."

    STAGING_DIR="$(mktemp -d)"

    PACKAGE_FILE="${STAGING_DIR}/${CHAINCODE_LABEL}.tar.gz"

    cp -- "${source_package}" "${PACKAGE_FILE}"

    chmod 400 "${PACKAGE_FILE}"

    local actual_hash

    actual_hash="$(
        sha256sum "${PACKAGE_FILE}" |
            cut -d ' ' -f 1
    )"

    [[ "${actual_hash}" == "${expected_hash}" ]] ||
        die "Upgrade package SHA256 mismatch."

    PACKAGE_ID="$(
        peer lifecycle chaincode calculatepackageid \
            "${PACKAGE_FILE}"
    )" ||
        die "Fabric Package ID calculation failed."

    [[ "${PACKAGE_ID}" == "${expected_package_id}" ]] ||
        die "Fabric Package ID mismatch."

    log_success "Upgrade package identity verified."

    echo "Source commit: ${source_commit}"

    echo "Package ID: ${PACKAGE_ID}"
}


get_org_installation_state() {

    local org_number="$1"

    use_org_admin "${org_number}"

    local installed_json

    installed_json="$(query_installed_chaincodes)" ||
        die "Org${org_number} installation query failed."

    jq -er \
        --arg id "${PACKAGE_ID}" \
        --arg label "${CHAINCODE_LABEL}" \
        '
        if any(
            .[];
            .label == $label and
            .package_id != $id
        ) then

            "CONFLICT"

        elif any(
            .[];
            .package_id == $id and
            .label != $label
        ) then

            "CONFLICT"

        elif any(
            .[];
            .package_id == $id and
            .label == $label
        ) then

            "INSTALLED"

        else

            "MISSING"

        end
        ' <<< "${installed_json}"
}


check_all_installation_states() {

    local require_all="${1:-false}"

    local org_number

    local state

    local installed_count=0

    for org_number in 1 2 3 4; do

        state="$(
            get_org_installation_state "${org_number}"
        )" ||
            die "Org${org_number} installation state unavailable."

        case "${state}" in

            INSTALLED)

                installed_count=$((installed_count + 1))
                ;;

            MISSING)

                ;;

            CONFLICT)

                die "Org${org_number} conflicting package detected."
                ;;

            *)

                die "Unexpected installation state."
                ;;

        esac

        echo "Org${org_number}: ${state}"

    done

    echo "Installed organizations: ${installed_count}/4"

    if [[ "${require_all}" == "true" ]]; then

        [[ "${installed_count}" -eq 4 ]] ||
            die "All four organizations must install before approval."

    fi
}


assert_org_approval_matches_package() {

    local org_number="$1"

    use_org_admin "${org_number}"

    local approved_json

    approved_json="$(
        peer lifecycle chaincode queryapproved \
            --channelID "${FABRIC_CHANNEL}" \
            --name "${FABRIC_CHAINCODE}" \
            --sequence "${CHAINCODE_SEQUENCE}" \
            --output json
    )" ||
        die "Org${org_number} approval query failed."

    jq -e \
        --arg version "${CHAINCODE_VERSION}" \
        --arg sequence "${CHAINCODE_SEQUENCE}" \
        --arg package_id "${PACKAGE_ID}" \
        '
        .version == $version and
        (.sequence | tostring) == $sequence and
        (.init_required // false) == false and
        .endorsement_plugin == "escc" and
        .validation_plugin == "vscc" and
        .source.Type.LocalPackage.package_id == $package_id
        ' <<< "${approved_json}" > /dev/null ||
        die "Org${org_number} approved package or definition mismatch."

    log_success "Org${org_number} approved Package ID verified."
}


verify_all_upgrade_approvals() {

    local org_number

    for org_number in 1 2 3 4; do

        assert_org_approval_matches_package \
            "${org_number}"

    done

    check_commit_readiness
}


run_upgrade_mode() {

    local mode="$1"

    local org_number

    validate_upgrade_mode "${mode}" ||
        die "Invalid upgrade preparation mode."

    case "${mode}" in

        check)

            check_all_installation_states false

            echo "UPGRADE PREPARATION CHECK PASSED"
            ;;

        install)

            # Check every organization before modifying
            # any peer installation state.

            check_all_installation_states false

            for org_number in 1 2 3 4; do

                install_chaincode_for_org \
                    "${org_number}"

            done

            check_all_installation_states true

            echo "UPGRADE INSTALLATION COMPLETED"
            ;;

        approve)

            # No approval is permitted until the
            # same package is installed on all peers.

            check_all_installation_states true

            check_all_upgrade_approval_states

            for org_number in 1 2 3 4; do

                approve_chaincode_for_org \
                    "${org_number}"

            done

            verify_all_upgrade_approvals

            echo "UPGRADE APPROVAL COMPLETED"
            ;;

        readiness)

            check_all_installation_states true

            verify_all_upgrade_approvals

            echo "UPGRADE COMMIT READINESS VERIFIED"
            ;;

    esac
}


upgrade_main() {

    trap cleanup EXIT

    trap 'log_error "Upgrade preparation failed. Inspect actual state before retrying."' ERR

    [[ "$#" -eq 3 ]] ||
        die "Usage: upgrade-chaincode.sh {check|install|approve|readiness} SOURCE_COMMIT PACKAGE_ID"

    local mode="$1"

    local source_commit="$2"

    local expected_package_id="$3"

    validate_upgrade_mode "${mode}" ||
        die "Invalid upgrade preparation mode."

    validate_upgrade_package_identity \
        "${source_commit}" \
        "${expected_package_id}"

    initialize_common

    configure_upgrade_target

    prepare_verified_upgrade_package \
        "${source_commit}" \
        "${expected_package_id}"

    check_upgrade_base_on_all_peers ||
        die "Committed upgrade baseline verification failed."

    run_upgrade_mode "${mode}"
}

# Commit the first business chaincode upgrade.
# Never automatically retry an uncertain commit.





validate_commit_mode() {

    case "${1:-}" in

        check|commit|inspect)
            return 0
            ;;

        *)
            return 1
            ;;

    esac
}


classify_committed_definition() {

    local definition="$1"

    if ! jq -e '
        type == "object" and
        (.version | type) == "string" and
        (.sequence | type) == "number" and
        (.init_required // false) == false and
        .endorsement_plugin == "escc" and
        .validation_plugin == "vscc" and
        (.validation_parameter | type) == "string" and
        (.validation_parameter | length) > 0 and
        ((.collections // {}) | type) == "object" and
        ((.collections.config // []) | length) == 0
    ' <<< "${definition}" > /dev/null; then

        echo "UNEXPECTED"

        return 0

    fi

    local version
    local sequence

    version="$(jq -r '.version' <<< "${definition}")"

    sequence="$(jq -r '.sequence' <<< "${definition}")"

    case "${version}:${sequence}" in

        "${UPGRADE_BASE_VERSION}:${UPGRADE_BASE_SEQUENCE}")
            echo "BASELINE"
            ;;

        "${UPGRADE_TARGET_VERSION}:${UPGRADE_TARGET_SEQUENCE}")
            echo "TARGET"
            ;;

        *)
            echo "UNEXPECTED"
            ;;

    esac
}


inspect_upgrade_state() {

    local org_number
    local definition
    local state
    local normalized

    local baseline_count=0
    local target_count=0
    local unknown_count=0

    local reference=""

    for org_number in 1 2 3 4; do

        use_org_admin "${org_number}"

        if ! definition="$(
            query_upgrade_base_definition
        )"; then

            printf 'Org%s: UNKNOWN\n' \
                "${org_number}" >&2

            unknown_count=$((unknown_count + 1))

            continue

        fi

        state="$(
            classify_committed_definition "${definition}"
        )" || state="UNKNOWN"

        printf 'Org%s: %s\n' \
            "${org_number}" "${state}" >&2

        case "${state}" in

            BASELINE)
                baseline_count=$((baseline_count + 1))
                ;;

            TARGET)
                target_count=$((target_count + 1))
                ;;

            *)
                unknown_count=$((unknown_count + 1))

                continue
                ;;

        esac

        normalized="$(
            jq -ceS '
                {
                    version,
                    sequence,
                    init_required: (.init_required // false),
                    endorsement_plugin,
                    validation_plugin,
                    validation_parameter,
                    collections: (.collections.config // [])
                }
            ' <<< "${definition}"
        )" || {

            unknown_count=$((unknown_count + 1))

            continue
        }

        if [[ -z "${reference}" ]]; then

            reference="${normalized}"

        elif [[ "${reference}" != "${normalized}" ]]; then

            unknown_count=$((unknown_count + 1))

        fi

    done

    if [[ "${unknown_count}" -ne 0 ]]; then

        echo "UNKNOWN"

    elif [[ "${baseline_count}" -eq 4 ]]; then

        echo "BASELINE"

    elif [[ "${target_count}" -eq 4 ]]; then

        echo "TARGET"

    else

        echo "UNKNOWN"

    fi
}


assert_commit_prerequisites() {

    local state

    state="$(inspect_upgrade_state)" ||
        die "Unable to inspect committed definition."

    [[ "${state}" == "BASELINE" ]] ||
        die "Commit requires four matching baseline definitions."

    check_all_installation_states true

    verify_all_upgrade_approvals

    log_success "Upgrade commit prerequisites verified."
}


verify_upgrade_commit_result() {

    local state

    state="$(inspect_upgrade_state)" ||
        die "Unable to inspect upgrade result."

    [[ "${state}" == "TARGET" ]] ||
        die "Upgrade result is not confirmed on all four peers."

    verify_committed_definition

    log_success "Target definition confirmed on all four peers."
}


submit_upgrade_commit_once() {

    assert_commit_prerequisites

    echo "UPGRADE COMMIT SUBMISSION STARTED"

    # The original function is called exactly once.
    # Run it in a subshell with explicit failure handling.

    local commit_status=0

    (
        set -Eeuo pipefail

        commit_chaincode_definition

    ) || commit_status=$?

    if [[ "${commit_status}" -ne 0 ]]; then

        log_warn "Commit command failed or outcome is uncertain."

        local observed_state

        observed_state="$(inspect_upgrade_state)" ||
            observed_state="UNKNOWN"

        echo "Observed definition state: ${observed_state}"

        if [[ "${observed_state}" == "TARGET" ]]; then

            verify_upgrade_commit_result

            echo "UPGRADE TARGET OBSERVED AFTER COMMIT ERROR"

            echo "Transaction-level recovery is still required."

            return 3

        fi

        echo "UPGRADE COMMIT OUTCOME UNCONFIRMED"

        echo "Do not automatically resubmit."

        return 3

    fi

    verify_upgrade_commit_result

    echo "UPGRADE COMMIT COMPLETED"
}


run_commit_mode() {

    local mode="$1"

    case "${mode}" in

        check)

            assert_commit_prerequisites

            echo "UPGRADE COMMIT PREFLIGHT PASSED"
            ;;

        commit)

            submit_upgrade_commit_once
            ;;

        inspect)

            local state

            state="$(inspect_upgrade_state)" ||
                state="UNKNOWN"

            echo "Observed definition state: ${state}"

            case "${state}" in

                BASELINE)

                    echo "BASELINE DEFINITION OBSERVED"
                    ;;

                TARGET)

                    echo "TARGET DEFINITION OBSERVED"
                    ;;

                *)

                    echo "UPGRADE STATE UNCONFIRMED"

                    return 3
                    ;;

            esac
            ;;

        *)

            die "Unsupported commit mode."
            ;;

    esac
}


commit_upgrade_main() {

    trap cleanup EXIT

    [[ "$#" -ge 1 ]] ||
        die "Commit mode required."

    local mode="$1"

    validate_commit_mode "${mode}" ||
        die "Invalid commit mode."

    if [[ "${mode}" == "inspect" ]]; then

        [[ "$#" -eq 1 ]] ||
            die "Usage: upgrade-chaincode.sh inspect"

        initialize_common

        configure_upgrade_target

        run_commit_mode inspect

        return

    fi

    [[ "$#" -eq 3 ]] ||
        die "Usage: upgrade-chaincode.sh {commit-check|commit} SOURCE_COMMIT PACKAGE_ID"

    local source_commit="$2"

    local expected_package_id="$3"

    validate_upgrade_package_identity \
        "${source_commit}" \
        "${expected_package_id}"

    initialize_common

    configure_upgrade_target

    prepare_verified_upgrade_package \
        "${source_commit}" \
        "${expected_package_id}"

    run_commit_mode "${mode}"
}

# Capture the pre-upgrade ledger baseline.
# Read-only queries. No business transactions.






query_peer_ledger_info() {

    local response
    local blockchain_info

    response="$(
        peer channel getinfo \
            -c "${FABRIC_CHANNEL}"
    )" || return 1

    blockchain_info="$(
        sed -n \
            's/^Blockchain info: //p' \
            <<< "${response}"
    )"

    jq -ceS '

        select(

            type == "object" and

            (.height | type) == "number" and

            .height >= 2 and

            (.height | floor) == .height and

            (.currentBlockHash | type) == "string" and

            (.currentBlockHash | length) > 0 and

            (.previousBlockHash | type) == "string" and

            (.previousBlockHash | length) > 0

        ) |

        {
            height,
            current_block_hash: .currentBlockHash,
            previous_block_hash: .previousBlockHash
        }

    ' <<< "${blockchain_info}"
}


capture_baseline() {

    initialize_common

    [[ "${FABRIC_CHANNEL}" == "${UPGRADE_EXPECTED_CHANNEL}" ]] ||
        die "Unexpected baseline channel."

    [[ "${FABRIC_CHAINCODE}" == "${UPGRADE_EXPECTED_CHAINCODE}" ]] ||
        die "Unexpected baseline chaincode."

    local org_number
    local ledger_before
    local ledger_after
    local definition
    local normalized_definition
    local reference_ledger=""
    local reference_definition=""
    local observations="[]"

    for org_number in 1 2 3 4; do

        use_org_admin "${org_number}"

        ledger_before="$(
            query_peer_ledger_info
        )" ||
            die "Org${org_number} ledger query failed."

        definition="$(
            query_upgrade_base_definition
        )" ||
            die "Org${org_number} definition query failed."

        normalized_definition="$(
            normalize_upgrade_definition \
                "${definition}"
        )" ||
            die "Org${org_number} unexpected definition."

        ledger_after="$(
            query_peer_ledger_info
        )" ||
            die "Org${org_number} ledger recheck failed."

        [[ "${ledger_before}" == "${ledger_after}" ]] ||
            die "Org${org_number} ledger changed during capture."

        if [[ -z "${reference_ledger}" ]]; then

            reference_ledger="${ledger_before}"

            reference_definition="${normalized_definition}"

        else

            [[ "${ledger_before}" == "${reference_ledger}" ]] ||
                die "Peer ledger states differ."

            [[ "${normalized_definition}" == "${reference_definition}" ]] ||
                die "Peer chaincode definitions differ."

        fi

        observations="$(
            jq -ce \
                --arg msp "${CORE_PEER_LOCALMSPID}" \
                --argjson ledger "${ledger_before}" \
                '
                . + [
                    {
                        msp_id: $msp,
                        ledger: $ledger
                    }
                ]
                ' <<< "${observations}"
        )"

        log_success "Org${org_number} baseline captured."

    done

    # Recheck all peers after collecting the initial observations.

    for org_number in 1 2 3 4; do

        use_org_admin "${org_number}"

        ledger_after="$(
            query_peer_ledger_info
        )" ||
            die "Final ledger recheck failed."

        [[ "${ledger_after}" == "${reference_ledger}" ]] ||
            die "Ledger changed before baseline capture completed."

    done

    jq -nS \
        --arg channel "${FABRIC_CHANNEL}" \
        --arg chaincode "${FABRIC_CHAINCODE}" \
        --arg captured_at "$(timestamp)" \
        --argjson ledger "${reference_ledger}" \
        --argjson definition "${reference_definition}" \
        --argjson peers "${observations}" \
        '
        {
            schema_version: 1,
            channel: $channel,
            chaincode: $chaincode,
            captured_at: $captured_at,
            ledger: $ledger,
            definition: $definition,
            peers: $peers
        }
        '
}

# Verify the actual committed endorsement policy.
# No business identity calls or ledger writes.






verify_upgrade_policy() {

    local org_number
    local definition
    local reference_definition

    local -a definitions=()

    initialize_common

    [[ "${FABRIC_CHANNEL}" == "${UPGRADE_EXPECTED_CHANNEL}" ]] ||
        die "Unexpected channel."

    [[ "${FABRIC_CHAINCODE}" == "${UPGRADE_EXPECTED_CHAINCODE}" ]] ||
        die "Unexpected chaincode."

    for org_number in 1 2 3 4; do

        use_org_admin "${org_number}"

        definition="$(
            query_upgrade_base_definition
        )" ||
            die "Org${org_number} definition query failed."

        definitions+=("${definition}")

    done

    validate_four_org_definitions \
        "${definitions[@]}" ||
        die "Baseline definitions are inconsistent."

    reference_definition="${definitions[0]}"

    REFERENCE_VALIDATION_PARAMETER="$(
        jq -er '
            .validation_parameter |
            select(type == "string" and length > 0)
        ' <<< "${reference_definition}"
    )"

    verify_endorsement_policy

    echo

    echo "===== UPGRADE POLICY SUMMARY ====="

    echo "Baseline version: ${UPGRADE_BASE_VERSION}"

    echo "Baseline sequence: ${UPGRADE_BASE_SEQUENCE}"

    echo "Organization definitions: MATCH"

    echo "Endorsement threshold: 3/4"

    echo "Endorsement principals: PEER"

    echo "Endorsement organizations: Org1MSP Org2MSP Org3MSP Org4MSP"

    echo "Business identity calls: NONE"

    echo "UPGRADE POLICY VERIFICATION PASSED"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    case "${1:-}" in
        inspect|commit)
            commit_upgrade_main "$@"
            ;;
        commit-check)
            shift
            commit_upgrade_main check "$@"
            ;;
        baseline)
            [[ $# == 1 ]] || die "Baseline accepts no additional arguments."
            capture_baseline
            ;;
        policy)
            [[ $# == 1 ]] || die "Policy accepts no additional arguments."
            source "${SCRIPT_DIR}/verify-chaincode.sh"
            verify_upgrade_policy
            ;;
        *)
            upgrade_main "$@"
            ;;
    esac
fi
