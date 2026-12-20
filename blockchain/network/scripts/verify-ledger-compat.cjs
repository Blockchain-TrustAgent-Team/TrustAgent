"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const ROOT = path.resolve(__dirname, "../../..");

const BASE_URL = "http://127.0.0.1:3000/api/v1";

const CONFIG_FILE = path.join(
    ROOT,
    "runtime/gateway/config/actors.env"
);

const content = fs.readFileSync(
    CONFIG_FILE,
    "utf8"
).trim();

const match = /^GATEWAY_ACTOR_TOKENS='(.+)'$/.exec(
    content
);

assert.ok(match, "Invalid actor configuration");

const tokens = JSON.parse(match[1]);

const token = tokens["SVC-PLATFORM"];

assert.ok(
    typeof token === "string",
    "Platform token missing"
);

let passed = 0;


function pass(name) {

    passed++;

    console.log(`[PASS] ${name}`);
}


async function request(endpoint, authenticated = true) {

    const headers = {

        Accept: "application/json",

        "X-Request-ID": "REQ-05-LEDGER-COMPAT",
    };

    if (authenticated) {

        headers.Authorization = `Bearer ${token}`;
    }

    const response = await fetch(

        BASE_URL + endpoint,

        {

            method: "GET",

            headers,

            redirect: "error",

            signal: AbortSignal.timeout(15000),
        }
    );

    const body = await response.json();

    assert.equal(

        body.request_id,

        "REQ-05-LEDGER-COMPAT",

        "Request ID mismatch"
    );

    return {

        status: response.status,

        body,
    };
}


async function getData(endpoint) {

    const response = await request(endpoint);

    assert.equal(

        response.status,

        200,

        `${endpoint}: unexpected HTTP status`
    );

    assert.equal(

        response.body.code,

        0,

        `${endpoint}: unexpected business code`
    );

    assert.ok(

        response.body.data !== null &&

        typeof response.body.data === "object",

        `${endpoint}: invalid response data`
    );

    return response.body.data;
}


function assertNoBusinessClaims(data) {

    const fields = [

        "business_id",

        "chaincode_business_id",

        "business_reference_source",

        "business_refs",

        "artifact_id",

        "execution_id",

        "tx_type",
    ];

    for (const field of fields) {

        assert.equal(

            Object.hasOwn(data, field),

            false,

            `Unexpected business claim: ${field}`
        );
    }
}


async function main() {

    console.log(
        "\n===== LEDGER OVERVIEW COMPATIBILITY ====="
    );

    const before = await getData(
        "/ledger/overview"
    );

    const overview = await getData(
        "/overview"
    );

    assert.deepEqual(overview, before);

    pass("Overview alias matches original endpoint");

    assert.equal(

        overview.channel,

        "trustagent-channel"
    );

    assert.match(

        overview.height,

        /^[1-9][0-9]*$/
    );

    assert.equal(

        BigInt(overview.latest_block_number),

        BigInt(overview.height) - 1n
    );

    pass("Overview alias preserves real ledger metadata");


    console.log(
        "\n===== LEDGER BLOCK COMPATIBILITY ====="
    );

    const number = overview.latest_block_number;

    const originalBlock = await getData(
        `/ledger/blocks/${number}`
    );

    const block = await getData(
        `/blocks/${number}`
    );

    assert.deepEqual(block, originalBlock);

    pass("Block alias matches original endpoint");

    assert.equal(

        block.block_number,

        number
    );

    assert.equal(

        block.channel,

        overview.channel
    );

    assert.ok(
        Array.isArray(block.transactions)
    );

    assert.equal(

        block.transaction_count,

        block.transactions.length
    );

    pass("Block alias preserves transaction metadata");


    console.log(
        "\n===== KNOWN TRANSACTION COMPATIBILITY ====="
    );

    const known = block.transactions.find(

        item =>

            typeof item.tx_id === "string" &&

            /^[0-9a-f]{64}$/.test(item.tx_id) &&

            item.validation_status === "VALID"
    );

    assert.ok(

        known,

        "No VALID transaction found in latest block"
    );

    const originalTransaction = await getData(
        `/ledger/transactions/${known.tx_id}`
    );

    const transaction = await getData(
        `/transactions/${known.tx_id}`
    );

    const expectedTransaction = {
        ...originalTransaction,
    };

    if (Object.hasOwn(expectedTransaction, "tx_type")) {

        expectedTransaction.fabric_tx_type =
            expectedTransaction.tx_type;

        delete expectedTransaction.tx_type;
    }

    assert.deepEqual(

        transaction,

        expectedTransaction
    );

    pass("Transaction alias preserves data with Fabric type mapping");

    assert.equal(

        transaction.tx_id,

        known.tx_id
    );

    assert.equal(

        transaction.block_number,

        number
    );

    assert.equal(

        transaction.validation_status,

        "VALID"
    );

    assert.equal(

        transaction.validation_code,

        0
    );

    pass("Transaction alias preserves VALID confirmation");

    // Current ledger contains only baseline infrastructure
    // and chaincode lifecycle transactions.

    assertNoBusinessClaims(transaction);

    pass("Infrastructure transaction has no fabricated business identity");


    console.log(
        "\n===== UNKNOWN TRANSACTION COMPATIBILITY ====="
    );

    const unknownId = "0".repeat(64);

    const originalUnknown = await getData(
        `/ledger/transactions/${unknownId}`
    );

    const unknown = await getData(
        `/transactions/${unknownId}`
    );

    const expectedUnknown = {
        ...originalUnknown,
    };

    if (Object.hasOwn(expectedUnknown, "tx_type")) {

        if (expectedUnknown.tx_type !== null) {

            expectedUnknown.fabric_tx_type =
                expectedUnknown.tx_type;
        }

        delete expectedUnknown.tx_type;
    }

    if (expectedUnknown.business_id === null) {

        delete expectedUnknown.business_id;
    }

    assert.deepEqual(

        unknown,

        expectedUnknown
    );

    pass("Unknown transaction alias preserves safe response semantics");

    assert.equal(

        unknown.tx_id,

        unknownId
    );

    assert.equal(

        unknown.validation_status,

        "UNKNOWN"
    );

    assert.equal(

        unknown.block_number,

        null
    );

    pass("Unknown transaction is not classified as INVALID");

    assertNoBusinessClaims(unknown);

    pass("Unknown transaction has no fabricated business references");


    console.log(
        "\n===== COMPATIBILITY ROUTE AUTHENTICATION ====="
    );

    const aliases = [

        "/overview",

        `/blocks/${number}`,

        `/transactions/${known.tx_id}`,
    ];

    for (const endpoint of aliases) {

        const response = await request(

            endpoint,

            false
        );

        assert.equal(

            response.status,

            401,

            `${endpoint}: authentication bypass`
        );

        assert.notEqual(

            response.body.code,

            0
        );

        pass(`${endpoint} requires authentication`);
    }


    console.log(
        "\n===== LEDGER READ-ONLY VERIFICATION ====="
    );

    const after = await getData(
        "/overview"
    );

    assert.deepEqual(

        after,

        before,

        "Ledger changed during read-only verification"
    );

    pass("Ledger unchanged after compatibility queries");


    console.log(
        "\n===== LEDGER COMPATIBILITY TEST SUMMARY ====="
    );

    assert.equal(passed, 14);

    console.log(
        `Ledger compatibility tests: ${passed}/14`
    );

    console.log(
        "ALL LEDGER COMPATIBILITY TESTS PASSED"
    );
}


main().catch(error => {

    console.error(

        "LEDGER COMPATIBILITY TEST FAILED:",

        error.message
    );

    process.exitCode = 1;
});