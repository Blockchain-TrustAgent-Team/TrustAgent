"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const ROOT = path.resolve(__dirname, "../../..");

const BASE_URL = "http://127.0.0.1:3000";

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

let passed = 0;

const routes = [

    ["POST", "/agents"],

    ["PATCH", "/agents/AGT-TEST/price"],

    ["GET", "/agents/AGT-TEST"],

    ["POST", "/orders"],

    ["GET", "/orders/ORD-TEST"],

    ["POST", "/orders/ORD-TEST/evidence"],

    ["POST", "/orders/ORD-TEST/failure"],

    ["POST", "/evidence/verify"],

    ["POST", "/orders/ORD-TEST/reviews"],

    ["POST", "/reviews/REV-TEST/votes"],

    ["GET", "/reviews/REV-TEST"],

    ["GET", "/orders/ORD-TEST/settlement"],

    ["GET", "/wallets/USR-001"],

    ["GET", "/tasks/TASK-TEST/order"],

    ["GET", "/orders/ORD-TEST/evidence/ART-TEST/1"],

    ["GET", "/orders/ORD-TEST/failures/1/SUB-TEST/1"],

    ["GET", "/orders/ORD-TEST/history"],
];


async function request(
    method,
    endpoint,
    actor,
    body
) {

    const headers = {

        "Accept": "application/json",

        "X-Request-ID": "REQ-05-ROUTE-TEST",
    };

    if (actor !== null) {

        assert.ok(
            typeof tokens[actor] === "string",
            `Missing actor configuration: ${actor}`
        );

        headers.Authorization =
            `Bearer ${tokens[actor]}`;
    }

    if (body !== undefined) {

        headers["Content-Type"] =
            "application/json";
    }

    // Intentionally omit Idempotency-Key.
    // No business write should reach Fabric.

    const response = await fetch(

        BASE_URL + "/api/v1" + endpoint,

        {

            method,

            headers,

            body: body === undefined
                ? undefined
                : JSON.stringify(body),

            redirect: "error",

            signal: AbortSignal.timeout(10000),
        }
    );

    const result = await response.json();

    return {

        status: response.status,

        result,
    };
}


async function expectStatus(
    name,
    method,
    endpoint,
    actor,
    body,
    expected
) {

    const response = await request(

        method,

        endpoint,

        actor,

        body
    );

    assert.equal(

        response.status,

        expected,

        `${name}: expected HTTP ${expected}, got ${response.status}`
    );

    assert.ok(

        Number.isInteger(response.result.code),

        `${name}: invalid response code`
    );

    assert.notEqual(

        response.result.code,

        0,

        `${name}: rejected request returned success code`
    );

    assert.equal(

        response.result.request_id,

        "REQ-05-ROUTE-TEST",

        `${name}: request ID mismatch`
    );

    assert.ok(

        !response.result.data?.tx_id,

        `${name}: rejected request unexpectedly returned transaction ID`
    );

    passed++;

    console.log(`[PASS] ${name}`);
}


async function main() {

    console.log(
        "\n===== BUSINESS ROUTE AUTHENTICATION ====="
    );

    for (const [method, endpoint] of routes) {

        await expectStatus(

            `${method} ${endpoint} requires authentication`,

            method,

            endpoint,

            null,

            method === "GET" ? undefined : {},

            401
        );
    }


    console.log(
        "\n===== BUSINESS ROLE RESTRICTIONS ====="
    );

    const forbidden = [

        [
            "Buyer cannot register agent",
            "POST",
            "/agents",
            "USR-001",
        ],

        [
            "Buyer cannot update agent price",
            "PATCH",
            "/agents/AGT-TEST/price",
            "USR-001",
        ],

        [
            "Provider cannot escrow order",
            "POST",
            "/orders",
            "USR-003",
        ],

        [
            "Platform cannot submit evidence",
            "POST",
            "/orders/ORD-TEST/evidence",
            "SVC-PLATFORM",
        ],

        [
            "Buyer cannot record execution failure",
            "POST",
            "/orders/ORD-TEST/failure",
            "USR-001",
        ],

        [
            "Provider cannot start review",
            "POST",
            "/orders/ORD-TEST/reviews",
            "USR-003",
        ],

        [
            "Platform cannot submit review vote",
            "POST",
            "/reviews/REV-TEST/votes",
            "SVC-PLATFORM",
        ],

        [
            "AI reviewer cannot query wallet",
            "GET",
            "/wallets/USR-001",
            "SVC-AI-REVIEWER",
        ],
    ];

    for (
        const [name, method, endpoint, actor]
        of forbidden
    ) {

        await expectStatus(

            name,

            method,

            endpoint,

            actor,

            method === "GET" ? undefined : {},

            403
        );
    }


    console.log(
        "\n===== AUTHORIZED ROUTE VALIDATION ====="
    );

    const invalid = [

        [
            "RegisterAgent rejects incomplete request",
            "POST",
            "/agents",
            "USR-003",
        ],

        [
            "UpdateAgentPrice rejects incomplete request",
            "PATCH",
            "/agents/AGT-TEST/price",
            "USR-003",
        ],

        [
            "CreateOrderAndEscrow rejects incomplete request",
            "POST",
            "/orders",
            "USR-001",
        ],

        [
            "SubmitEvidence rejects incomplete request",
            "POST",
            "/orders/ORD-TEST/evidence",
            "SVC-ORG2",
        ],

        [
            "RecordFailure rejects incomplete request",
            "POST",
            "/orders/ORD-TEST/failure",
            "SVC-ORG2",
        ],

        [
            "StartReview rejects incomplete request",
            "POST",
            "/orders/ORD-TEST/reviews",
            "SVC-PLATFORM",
        ],

        [
            "SubmitVote rejects incomplete request",
            "POST",
            "/reviews/REV-TEST/votes",
            "USR-005",
        ],

        [
            "VerifyEvidence rejects incomplete request",
            "POST",
            "/evidence/verify",
            "USR-001",
        ],
    ];

    for (
        const [name, method, endpoint, actor]
        of invalid
    ) {

        await expectStatus(

            name,

            method,

            endpoint,

            actor,

            {},

            400
        );
    }


    console.log(
        "\n===== RESOURCE ACCESS RESTRICTIONS ====="
    );

    await expectStatus(

        "Buyer cannot query another buyer wallet",

        "GET",

        "/wallets/USR-002",

        "USR-001",

        undefined,

        403
    );

    await expectStatus(

        "Provider cannot query another organization wallet",

        "GET",

        "/wallets/ORG-003",

        "USR-003",

        undefined,

        403
    );


    console.log(
        "\n===== BUSINESS ROUTE TEST SUMMARY ====="
    );

    assert.equal(passed, 35);

    console.log(
        `Business route tests: ${passed}/35`
    );

    console.log(
        "ALL BUSINESS ROUTE TESTS PASSED"
    );
}


main().catch(error => {

    // Do not print request headers or credentials.

    console.error(

        "BUSINESS ROUTE TEST FAILED:",

        error.message
    );

    process.exitCode = 1;
});