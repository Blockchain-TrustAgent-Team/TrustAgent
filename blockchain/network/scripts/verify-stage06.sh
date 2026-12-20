#!/usr/bin/env bash
set -Eeuo pipefail

(

set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

source "${SCRIPT_DIR}/upgrade-chaincode.sh"

PASSED=0


pass() {

    PASSED=$((PASSED + 1))

    printf '[PASS] %s\n' "$1"
}


expect_success() {

    local name="$1"

    shift

    if "$@" > /dev/null 2>&1; then

        pass "${name}"

    else

        printf '[FAIL] %s\n' "${name}" >&2

        exit 1

    fi
}


expect_rejected() {

    local name="$1"

    shift

    if "$@" > /dev/null 2>&1; then

        printf '[FAIL] %s\n' "${name}" >&2

        exit 1

    else

        pass "${name}"

    fi
}


echo "===== LIFECYCLE UPGRADE DEFINITION TESTS ====="

bash -n "${SCRIPT_DIR}/deploy-chaincode.sh"

pass "Deployment script syntax valid"

bash -n "${SCRIPT_DIR}/upgrade-chaincode.sh"

pass "Upgrade definition module syntax valid"

bash -c '
    source "$1"

    declare -F install_chaincode_for_org > /dev/null

    declare -F approve_chaincode_for_org > /dev/null

    declare -F check_commit_readiness > /dev/null

    declare -F commit_chaincode_definition > /dev/null

    declare -F verify_committed_definition > /dev/null
' _ "${SCRIPT_DIR}/deploy-chaincode.sh"

pass "Existing Lifecycle functions can be imported"

FABRIC_CHANNEL="${UPGRADE_EXPECTED_CHANNEL}"

FABRIC_CHAINCODE="${UPGRADE_EXPECTED_CHAINCODE}"

CHAINCODE_VERSION="${UPGRADE_TARGET_VERSION}"

CHAINCODE_SEQUENCE="${UPGRADE_TARGET_SEQUENCE}"

CHAINCODE_ENDORSEMENT_POLICY="${UPGRADE_EXPECTED_POLICY}"

expect_success \
    "Expected upgrade target accepted" \
    validate_upgrade_target

FABRIC_CHANNEL="wrong-channel" \
    expect_rejected \
    "Unexpected channel rejected" \
    validate_upgrade_target

FABRIC_CHAINCODE="wrong-chaincode" \
    expect_rejected \
    "Unexpected chaincode name rejected" \
    validate_upgrade_target

CHAINCODE_VERSION="3.0" \
    expect_rejected \
    "Unexpected target version rejected" \
    validate_upgrade_target

CHAINCODE_SEQUENCE="3" \
    expect_rejected \
    "Skipped sequence rejected" \
    validate_upgrade_target

CHAINCODE_ENDORSEMENT_POLICY="OR('Org1MSP.peer')" \
    expect_rejected \
    "Weakened endorsement policy rejected" \
    validate_upgrade_target

BASELINE='{
    "version": "1.0",
    "sequence": 1,
    "init_required": false,
    "endorsement_plugin": "escc",
    "validation_plugin": "vscc",
    "validation_parameter": "synthetic-policy",
    "collections": {}
}'

expect_success \
    "Expected committed baseline accepted" \
    validate_committed_upgrade_base \
    "${BASELINE}"

expect_rejected \
    "Already upgraded definition rejected" \
    validate_committed_upgrade_base \
    "$(jq '.version = "2.0" | .sequence = 2' <<< "${BASELINE}")"

expect_rejected \
    "Unexpected initialization requirement rejected" \
    validate_committed_upgrade_base \
    "$(jq '.init_required = true' <<< "${BASELINE}")"

expect_rejected \
    "Unexpected endorsement plugin rejected" \
    validate_committed_upgrade_base \
    "$(jq '.endorsement_plugin = "other"' <<< "${BASELINE}")"

expect_rejected \
    "Unexpected validation plugin rejected" \
    validate_committed_upgrade_base \
    "$(jq '.validation_plugin = "other"' <<< "${BASELINE}")"

expect_rejected \
    "Missing validation parameter rejected" \
    validate_committed_upgrade_base \
    "$(jq 'del(.validation_parameter)' <<< "${BASELINE}")"

expect_rejected \
    "Unexpected private data collections rejected" \
    validate_committed_upgrade_base \
    "$(jq '.collections.config = [{}]' <<< "${BASELINE}")"

expect_success \
    "Four matching organization definitions accepted" \
    validate_four_org_definitions \
    "${BASELINE}" \
    "${BASELINE}" \
    "${BASELINE}" \
    "${BASELINE}"

expect_rejected \
    "Incomplete organization definitions rejected" \
    validate_four_org_definitions \
    "${BASELINE}" \
    "${BASELINE}" \
    "${BASELINE}"

expect_rejected \
    "Inconsistent organization policy rejected" \
    validate_four_org_definitions \
    "${BASELINE}" \
    "${BASELINE}" \
    "${BASELINE}" \
    "$(jq '.validation_parameter = "different"' <<< "${BASELINE}")"

expect_rejected \
    "Inconsistent organization sequence rejected" \
    validate_four_org_definitions \
    "${BASELINE}" \
    "${BASELINE}" \
    "${BASELINE}" \
    "$(jq '.sequence = 2' <<< "${BASELINE}")"

expect_rejected \
    "Malformed committed definition rejected" \
    validate_committed_upgrade_base \
    'invalid-json'

echo
echo "Upgrade definition tests: ${PASSED}/21"

[[ "${PASSED}" -eq 21 ]]

echo "ALL UPGRADE DEFINITION TESTS PASSED"
)

(

set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

source "${SCRIPT_DIR}/upgrade-chaincode.sh"

PASSED=0

TEST_ROOT="$(mktemp -d)"

trap 'rm -rf -- "${TEST_ROOT}"' EXIT

TRACE_FILE="${TEST_ROOT}/trace"

SOURCE_COMMIT="$(printf 'a%.0s' {1..40})"

PACKAGE_HASH="$(printf 'b%.0s' {1..64})"

PACKAGE_ID="trustagent_2.0:${PACKAGE_HASH}"

CHAINCODE_LABEL="trustagent_2.0"

CHAINCODE_VERSION="2.0"

CHAINCODE_SEQUENCE="2"

FABRIC_CHANNEL="trustagent-channel"

FABRIC_CHAINCODE="trustagent"

CURRENT_ORG=1

MISSING_ORG=0

CONFLICT_ORG=0

QUERY_FAILURE_ORG=0

APPROVAL_MISMATCH_ORG=0

INSTALL_FAILURE_ORG=0

APPROVAL_FAILURE_ORG=0


pass() {

    PASSED=$((PASSED + 1))

    printf '[PASS] %s\n' "$1"
}


assert_true() {

    local name="$1"

    shift

    if "$@"; then

        pass "${name}"

    else

        printf '[FAIL] %s\n' "${name}" >&2

        exit 1

    fi
}


expect_rejected() {

    local name="$1"

    shift

    # Use a separate subshell so die() cannot
    # terminate the entire verification suite.

    local status=0

    (
        "$@"
    ) > /dev/null 2>&1 || status=$?

    if [[ "${status}" -eq 0 ]]; then

        printf '[FAIL] %s\n' "${name}" >&2

        exit 1

    fi

    pass "${name}"
}


reset_trace() {

    : > "${TRACE_FILE}"
}


trace() {

    printf '%s\n' "$*" >> "${TRACE_FILE}"
}


trace_equals() {

    local expected="$1"

    [[ "$(cat "${TRACE_FILE}")" == "${expected}" ]]
}


trace_empty() {

    [[ ! -s "${TRACE_FILE}" ]]
}


# --------------------------------------------------
# Mock Fabric operations.
# No real peer commands are permitted in this suite.
# --------------------------------------------------

use_org_admin() {

    CURRENT_ORG="$1"
}


query_installed_chaincodes() {

    if [[ "${CURRENT_ORG}" -eq "${QUERY_FAILURE_ORG}" ]]; then

        return 1

    fi

    if [[ "${CURRENT_ORG}" -eq "${CONFLICT_ORG}" ]]; then

        jq -nc \
            --arg label "${CHAINCODE_LABEL}" \
            '
            [
                {
                    package_id: "conflicting-package",
                    label: $label
                }
            ]
            '

    elif [[ "${CURRENT_ORG}" -eq "${MISSING_ORG}" ]]; then

        echo '[]'

    else

        jq -nc \
            --arg id "${PACKAGE_ID}" \
            --arg label "${CHAINCODE_LABEL}" \
            '
            [
                {
                    package_id: $id,
                    label: $label
                }
            ]
            '

    fi
}


install_chaincode_for_org() {

    local org_number="$1"

    trace "install:${org_number}"

    if [[ "${org_number}" -eq "${INSTALL_FAILURE_ORG}" ]]; then

        die "Synthetic installation failure."

    fi

    if [[ "${org_number}" -eq "${MISSING_ORG}" ]]; then

        MISSING_ORG=0

    fi
}


approve_chaincode_for_org() {

    local org_number="$1"

    trace "approve:${org_number}"

    if [[ "${org_number}" -eq "${APPROVAL_FAILURE_ORG}" ]]; then

        die "Synthetic approval failure."

    fi
}


check_all_upgrade_approval_states() {

    return 0
}


check_commit_readiness() {

    trace "readiness"
}


peer() {

    if [[ "${1:-}" != "lifecycle" ||
          "${2:-}" != "chaincode" ||
          "${3:-}" != "queryapproved" ]]; then

        die "Unexpected peer command in offline test."

    fi

    trace "queryapproved:${CURRENT_ORG}"

    local approved_id="${PACKAGE_ID}"

    if [[ "${CURRENT_ORG}" -eq "${APPROVAL_MISMATCH_ORG}" ]]; then

        approved_id="different-package"

    fi

    jq -nc \
        --arg id "${approved_id}" \
        '
        {
            version: "2.0",
            sequence: 2,
            init_required: false,
            endorsement_plugin: "escc",
            validation_plugin: "vscc",
            source: {
                Type: {
                    LocalPackage: {
                        package_id: $id
                    }
                }
            }
        }
        '
}


echo "===== UPGRADE EXECUTION TESTS ====="

bash -n "${SCRIPT_DIR}/upgrade-chaincode.sh"

pass "Upgrade execution script syntax valid"

for mode in check install approve readiness; do

    assert_true \
        "Supported mode accepted: ${mode}" \
        validate_upgrade_mode "${mode}"

done

expect_rejected \
    "Commit mode rejected" \
    validate_upgrade_mode commit

expect_rejected \
    "Unknown mode rejected" \
    validate_upgrade_mode unknown

expect_rejected \
    "Empty mode rejected" \
    validate_upgrade_mode ""

assert_true \
    "Valid package identity accepted" \
    validate_upgrade_package_identity \
    "${SOURCE_COMMIT}" \
    "${PACKAGE_ID}"

expect_rejected \
    "Personal branch source rejected" \
    validate_upgrade_package_identity \
    "feat/05-fabric-gateway" \
    "${PACKAGE_ID}"

expect_rejected \
    "Incorrect package label rejected" \
    validate_upgrade_package_identity \
    "${SOURCE_COMMIT}" \
    "trustagent_fixture:${PACKAGE_HASH}"

expect_rejected \
    "Invalid package digest rejected" \
    validate_upgrade_package_identity \
    "${SOURCE_COMMIT}" \
    "trustagent_2.0:invalid"

assert_true \
    "Installed package recognized" \
    test "$(get_org_installation_state 1)" = "INSTALLED"

MISSING_ORG=2

assert_true \
    "Missing package recognized" \
    test "$(get_org_installation_state 2)" = "MISSING"

MISSING_ORG=0

CONFLICT_ORG=3

assert_true \
    "Conflicting package recognized" \
    test "$(get_org_installation_state 3)" = "CONFLICT"

CONFLICT_ORG=0

QUERY_FAILURE_ORG=4

expect_rejected \
    "Installation query failure rejected" \
    get_org_installation_state 4

QUERY_FAILURE_ORG=0

reset_trace

run_upgrade_mode check > /dev/null

assert_true \
    "Check mode performs no write operation" \
    trace_empty

reset_trace

CONFLICT_ORG=4

expect_rejected \
    "Installation blocked by organization conflict" \
    run_upgrade_mode install

assert_true \
    "Conflict detected before any installation" \
    trace_empty

CONFLICT_ORG=0

reset_trace

MISSING_ORG=2

run_upgrade_mode install > /dev/null

assert_true \
    "Four organizations processed in installation order" \
    trace_equals \
    $'install:1\ninstall:2\ninstall:3\ninstall:4'

assert_true \
    "Missing installation resolved" \
    test "${MISSING_ORG}" -eq 0

reset_trace

INSTALL_FAILURE_ORG=2

expect_rejected \
    "Installation failure stops execution" \
    run_upgrade_mode install

assert_true \
    "No later organization installed after failure" \
    trace_equals \
    $'install:1\ninstall:2'

INSTALL_FAILURE_ORG=0

reset_trace

MISSING_ORG=4

expect_rejected \
    "Approval blocked when package is missing" \
    run_upgrade_mode approve

assert_true \
    "No approval submitted before installation completion" \
    trace_empty

MISSING_ORG=0

reset_trace

run_upgrade_mode approve > /dev/null

assert_true \
    "Approval order and package verification correct" \
    trace_equals \
    $'approve:1\napprove:2\napprove:3\napprove:4\nqueryapproved:1\nqueryapproved:2\nqueryapproved:3\nqueryapproved:4\nreadiness'

reset_trace

APPROVAL_FAILURE_ORG=2

expect_rejected \
    "Approval failure stops execution" \
    run_upgrade_mode approve

assert_true \
    "No later approval or readiness after failure" \
    trace_equals \
    $'approve:1\napprove:2'

APPROVAL_FAILURE_ORG=0

reset_trace

run_upgrade_mode readiness > /dev/null

assert_true \
    "Readiness performs approval queries without writes" \
    trace_equals \
    $'queryapproved:1\nqueryapproved:2\nqueryapproved:3\nqueryapproved:4\nreadiness'

reset_trace

APPROVAL_MISMATCH_ORG=3

expect_rejected \
    "Approved Package ID mismatch rejected" \
    run_upgrade_mode readiness

assert_true \
    "Package mismatch prevents readiness success" \
    trace_equals \
    $'queryapproved:1\nqueryapproved:2\nqueryapproved:3'

APPROVAL_MISMATCH_ORG=0

echo

echo "Upgrade execution tests: ${PASSED}/31"

[[ "${PASSED}" -eq 31 ]]

echo "ALL UPGRADE EXECUTION TESTS PASSED"
)

(

set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

source "${SCRIPT_DIR}/upgrade-chaincode.sh"

PASSED=0

TEST_ROOT="$(mktemp -d)"

trap 'rm -rf -- "${TEST_ROOT}"' EXIT

TRACE="${TEST_ROOT}/trace"

CURRENT_ORG=1

FABRIC_CHANNEL="trustagent-channel"

FABRIC_CHAINCODE="trustagent"

CHAINCODE_VERSION="2.0"

CHAINCODE_SEQUENCE="2"

CHAINCODE_ENDORSEMENT_POLICY="${UPGRADE_EXPECTED_POLICY}"

PACKAGE_ID="trustagent_2.0:$(printf 'a%.0s' {1..64})"

declare -A STATES

reset_fixture() {

    STATES=(
        [1]="APPROVED"
        [2]="APPROVED"
        [3]="APPROVED"
        [4]="APPROVED"
    )

    : > "${TRACE}"
}


check() {

    local name="$1"

    shift

    if "$@"; then

        PASSED=$((PASSED + 1))

        printf '[PASS] %s\n' "${name}"

    else

        printf '[FAIL] %s\n' "${name}" >&2

        exit 1

    fi
}


expect_rejected() {

    local name="$1"

    shift

    local status=0

    (
        "$@"
    ) > /dev/null 2>&1 || status=$?

    check "${name}" test "${status}" -ne 0
}


use_org_admin() {

    CURRENT_ORG="$1"
}


get_org_msp_id() {

    printf 'Org%sMSP\n' "$1"
}


peer() {

    local command="${3:-}"

    local state="${STATES[${CURRENT_ORG}]}"

    case "${command}" in

        checkcommitreadiness)

            case "${state}" in

                READINESS_ERROR)
                    return 1
                    ;;

                MALFORMED_READINESS)
                    echo '{"approvals":{}}'
                    return 0
                    ;;

                MISSING|POLICY_CONFLICT)

                    jq -nc \
                        --arg msp "Org${CURRENT_ORG}MSP" \
                        '{approvals:{($msp):false}}'
                    ;;

                *)

                    jq -nc \
                        --arg msp "Org${CURRENT_ORG}MSP" \
                        '{approvals:{($msp):true}}'
                    ;;

            esac
            ;;

        queryapproved)

            case "${state}" in

                MISSING|INCONSISTENT_MISSING)

                    printf '%s\n' \
                        "could not fetch approved chaincode definition (name: '${FABRIC_CHAINCODE}', sequence: '${CHAINCODE_SEQUENCE}') on channel '${FABRIC_CHANNEL}'" \
                        >&2

                    return 1
                    ;;

                QUERY_ERROR)

                    echo "Synthetic TLS failure" >&2

                    return 1
                    ;;

                MALFORMED_APPROVAL)

                    echo 'invalid-json'

                    return 0
                    ;;

            esac

            local result

            result="$(
                jq -nc \
                    --arg id "${PACKAGE_ID}" \
                    '
                    {
                        version:"2.0",
                        sequence:2,
                        init_required:false,
                        endorsement_plugin:"escc",
                        validation_plugin:"vscc",
                        collections:{},
                        source:{
                            Type:{
                                LocalPackage:{
                                    package_id:$id
                                }
                            }
                        }
                    }
                    '
            )"

            case "${state}" in

                PACKAGE_CONFLICT)

                    jq \
                        '.source.Type.LocalPackage.package_id = "wrong-package"' \
                        <<< "${result}"
                    ;;

                VERSION_CONFLICT)

                    jq '.version = "3.0"' \
                        <<< "${result}"
                    ;;

                SEQUENCE_CONFLICT)

                    jq '.sequence = 3' \
                        <<< "${result}"
                    ;;

                INIT_CONFLICT)

                    jq '.init_required = true' \
                        <<< "${result}"
                    ;;

                COLLECTION_CONFLICT)

                    jq '.collections.config = [{}]' \
                        <<< "${result}"
                    ;;

                PLUGIN_CONFLICT)

                    jq '.validation_plugin = "wrong-plugin"' \
                        <<< "${result}"
                    ;;

                *)

                    printf '%s\n' "${result}"
                    ;;

            esac
            ;;

        *)

            die "Unexpected real peer operation."
            ;;

    esac
}


check_all_installation_states() {

    return 0
}


approve_chaincode_for_org() {

    printf 'approve:%s\n' "$1" >> "${TRACE}"
}


verify_all_upgrade_approvals() {

    printf 'verify\n' >> "${TRACE}"
}


echo "===== APPROVAL PREFLIGHT TESTS ====="

bash -n "${SCRIPT_DIR}/upgrade-chaincode.sh"

check "Preflight syntax valid" true

reset_fixture

check \
    "Matching approval recognized" \
    test "$(query_org_upgrade_approval_state 1)" = "APPROVED"

STATES[1]="MISSING"

check \
    "Missing approval recognized" \
    test "$(query_org_upgrade_approval_state 1)" = "MISSING"

for fixture in \
    PACKAGE_CONFLICT \
    VERSION_CONFLICT \
    SEQUENCE_CONFLICT \
    INIT_CONFLICT \
    COLLECTION_CONFLICT \
    PLUGIN_CONFLICT \
    POLICY_CONFLICT \
    INCONSISTENT_MISSING \
    MALFORMED_APPROVAL
do

    STATES[1]="${fixture}"

    check \
        "Conflicting approval rejected: ${fixture}" \
        test "$(query_org_upgrade_approval_state 1 2>/dev/null)" = "CONFLICT"

done

for fixture in \
    QUERY_ERROR \
    READINESS_ERROR \
    MALFORMED_READINESS
do

    STATES[1]="${fixture}"

    expect_rejected \
        "Unknown approval state rejected: ${fixture}" \
        query_org_upgrade_approval_state 1

done

reset_fixture

check_all_upgrade_approval_states > /dev/null

check \
    "Four matching approvals accepted" \
    test ! -s "${TRACE}"

STATES[2]="MISSING"

STATES[4]="MISSING"

check_all_upgrade_approval_states > /dev/null

check \
    "Mixed matching and missing approvals accepted" \
    test ! -s "${TRACE}"

reset_fixture

STATES[4]="PACKAGE_CONFLICT"

expect_rejected \
    "Org4 conflict blocks approval execution" \
    run_upgrade_mode approve

check \
    "No organization approved before conflict detection" \
    test ! -s "${TRACE}"

reset_fixture

STATES[4]="QUERY_ERROR"

expect_rejected \
    "Org4 query failure blocks approval execution" \
    run_upgrade_mode approve

check \
    "No approval submitted after uncertain query" \
    test ! -s "${TRACE}"

reset_fixture

STATES[2]="MISSING"

run_upgrade_mode approve > /dev/null

check \
    "Successful preflight permits ordered approval execution" \
    test "$(cat "${TRACE}")" = \
    $'approve:1\napprove:2\napprove:3\napprove:4\nverify'

echo

echo "Upgrade approval preflight tests: ${PASSED}/22"

[[ "${PASSED}" -eq 22 ]]

echo "ALL UPGRADE APPROVAL PREFLIGHT TESTS PASSED"
)

(

set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

source "${SCRIPT_DIR}/upgrade-chaincode.sh"

PASSED=0

TEST_ROOT="$(mktemp -d)"

trap 'rm -rf -- "${TEST_ROOT}"' EXIT

TRACE="${TEST_ROOT}/trace"

STATE_FILE="${TEST_ROOT}/state"

CURRENT_ORG=1

FAIL_QUERY_ORG=0

DIFFERENT_POLICY_ORG=0

FAIL_INSTALL_CHECK=0

FAIL_APPROVAL_CHECK=0

COMMIT_EXIT_CODE=0

COMMIT_APPLIES=1

BASELINE='{
    "version": "1.0",
    "sequence": 1,
    "init_required": false,
    "endorsement_plugin": "escc",
    "validation_plugin": "vscc",
    "validation_parameter": "fixture-policy",
    "collections": {}
}'

TARGET="$(
    jq '.version = "2.0" | .sequence = 2' <<< "${BASELINE}"
)"


pass() {

    PASSED=$((PASSED + 1))

    printf '[PASS] %s\n' "$1"
}


check() {

    local name="$1"

    shift

    if "$@"; then

        pass "${name}"

    else

        printf '[FAIL] %s\n' "${name}" >&2

        exit 1

    fi
}


expect_status() {

    local expected="$1"
    local name="$2"

    shift 2

    local actual=0

    (
        "$@"
    ) > /dev/null 2>&1 || actual=$?

    check "${name}" test "${actual}" -eq "${expected}"
}


reset_fixture() {

    : > "${TRACE}"

    printf 'BASELINE\n' > "${STATE_FILE}"

    FAIL_QUERY_ORG=0

    DIFFERENT_POLICY_ORG=0

    FAIL_INSTALL_CHECK=0

    FAIL_APPROVAL_CHECK=0

    COMMIT_EXIT_CODE=0

    COMMIT_APPLIES=1
}


trace() {

    printf '%s\n' "$*" >> "${TRACE}"
}


commit_count() {

    awk '$0 == "commit" { count++ } END { print count+0 }' \
        "${TRACE}"
}


# Verify the real imported commit function propagates
# a synthetic Peer CLI error before replacing it.

use_org_admin() {

    CURRENT_ORG="$1"
}


build_peer_connection_args() {

    PEER_CONNECTION_ARGS=()
}


peer() {

    return 17
}


FABRIC_CHANNEL="trustagent-channel"

FABRIC_CHAINCODE="trustagent"

CHAINCODE_VERSION="2.0"

CHAINCODE_SEQUENCE="2"

CHAINCODE_ENDORSEMENT_POLICY="${UPGRADE_EXPECTED_POLICY}"


echo "===== UPGRADE COMMIT TESTS ====="

bash -n "${SCRIPT_DIR}/upgrade-chaincode.sh"

pass "Commit executor syntax valid"

expect_status 17 \
    "Original commit function propagates Peer CLI failure" \
    commit_chaincode_definition


# Mock the remaining Lifecycle operations.

query_upgrade_base_definition() {

    if [[ "${CURRENT_ORG}" -eq "${FAIL_QUERY_ORG}" ]]; then

        return 1

    fi

    local state

    state="$(cat "${STATE_FILE}")"

    local definition

    case "${state}" in

        BASELINE)
            definition="${BASELINE}"
            ;;

        TARGET)
            definition="${TARGET}"
            ;;

        MIXED)

            if [[ "${CURRENT_ORG}" -eq 4 ]]; then

                definition="${BASELINE}"

            else

                definition="${TARGET}"

            fi
            ;;

        *)

            return 1
            ;;

    esac

    if [[ "${CURRENT_ORG}" -eq "${DIFFERENT_POLICY_ORG}" ]]; then

        jq '.validation_parameter = "different-policy"' \
            <<< "${definition}"

    else

        printf '%s\n' "${definition}"

    fi
}


check_all_installation_states() {

    trace "install-check"

    [[ "${FAIL_INSTALL_CHECK}" -eq 0 ]] ||
        die "Synthetic installation check failure."
}


verify_all_upgrade_approvals() {

    trace "approval-check"

    [[ "${FAIL_APPROVAL_CHECK}" -eq 0 ]] ||
        die "Synthetic approval check failure."
}


commit_chaincode_definition() {

    trace "commit"

    if [[ "${COMMIT_APPLIES}" -eq 1 ]]; then

        printf 'TARGET\n' > "${STATE_FILE}"

    fi

    return "${COMMIT_EXIT_CODE}"
}


verify_committed_definition() {

    trace "verify"
}


reset_fixture

for mode in check commit inspect; do

    check \
        "Supported commit mode: ${mode}" \
        validate_commit_mode "${mode}"

done

expect_status 1 \
    "Unsupported commit mode rejected" \
    validate_commit_mode install

check \
    "Baseline definition classified" \
    test "$(classify_committed_definition "${BASELINE}")" = "BASELINE"

check \
    "Target definition classified" \
    test "$(classify_committed_definition "${TARGET}")" = "TARGET"

check \
    "Malformed definition rejected" \
    test "$(classify_committed_definition 'invalid')" = "UNEXPECTED"

check \
    "Unexpected sequence rejected" \
    test "$(
        classify_committed_definition \
            "$(jq '.sequence = 3' <<< "${TARGET}")"
    )" = "UNEXPECTED"

check \
    "Four baseline peers recognized" \
    test "$(inspect_upgrade_state 2>/dev/null)" = "BASELINE"

printf 'TARGET\n' > "${STATE_FILE}"

check \
    "Four target peers recognized" \
    test "$(inspect_upgrade_state 2>/dev/null)" = "TARGET"

printf 'MIXED\n' > "${STATE_FILE}"

check \
    "Mixed peer definitions remain unknown" \
    test "$(inspect_upgrade_state 2>/dev/null)" = "UNKNOWN"

reset_fixture

FAIL_QUERY_ORG=3

check \
    "Unavailable peer leaves state unknown" \
    test "$(inspect_upgrade_state 2>/dev/null)" = "UNKNOWN"

reset_fixture

DIFFERENT_POLICY_ORG=4

check \
    "Inconsistent policy leaves state unknown" \
    test "$(inspect_upgrade_state 2>/dev/null)" = "UNKNOWN"

reset_fixture

run_commit_mode check > /dev/null 2>&1

check \
    "Preflight performs no commit" \
    test "$(commit_count)" -eq 0

reset_fixture

FAIL_INSTALL_CHECK=1

expect_status 1 \
    "Missing installation blocks commit" \
    run_commit_mode commit

check \
    "No commit after installation check failure" \
    test "$(commit_count)" -eq 0

reset_fixture

FAIL_APPROVAL_CHECK=1

expect_status 1 \
    "Approval failure blocks commit" \
    run_commit_mode commit

check \
    "No commit after approval check failure" \
    test "$(commit_count)" -eq 0

reset_fixture

run_commit_mode commit > /dev/null 2>&1

check \
    "Successful commit submitted exactly once" \
    test "$(commit_count)" -eq 1

check \
    "Successful commit verified afterward" \
    grep -qx "verify" "${TRACE}"

expect_status 1 \
    "Already upgraded definition blocks repeated commit" \
    run_commit_mode commit

check \
    "Repeated commit does not submit again" \
    test "$(commit_count)" -eq 1

reset_fixture

COMMIT_EXIT_CODE=1

COMMIT_APPLIES=0

expect_status 3 \
    "Failed commit with baseline remains unconfirmed" \
    run_commit_mode commit

check \
    "Unconfirmed commit is not automatically retried" \
    test "$(commit_count)" -eq 1

reset_fixture

COMMIT_EXIT_CODE=1

COMMIT_APPLIES=1

expect_status 3 \
    "Target observed after error requires recovery" \
    run_commit_mode commit

check \
    "Observed target does not trigger resubmission" \
    test "$(commit_count)" -eq 1

reset_fixture

run_commit_mode inspect > /dev/null 2>&1

check \
    "Inspection performs no write operation" \
    test ! -s "${TRACE}"

printf 'MIXED\n' > "${STATE_FILE}"

expect_status 3 \
    "Mixed definition inspection remains unconfirmed" \
    run_commit_mode inspect

echo

echo "Upgrade commit tests: ${PASSED}/30"

[[ "${PASSED}" -eq 30 ]]

echo "ALL UPGRADE COMMIT TESTS PASSED"
)

echo "ALL STAGE 06 SHELL TESTS PASSED"
