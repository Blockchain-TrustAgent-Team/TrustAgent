/**
 * Gateway Router 真实端到端验证。
 *
 * Windows 宿主机 -> Router -> Signer -> Fabric。
 *
 * 不创建订单，不修改账本，不输出认证 Token。
 */

const assert = require("node:assert/strict");

const fs = require("node:fs");

const path = require("node:path");

const { execFileSync } = require("node:child_process");

const { randomBytes } = require("node:crypto");


const PROJECT_ROOT = path.resolve(
    __dirname,
    "../../..",
);

const BASE_URL = "http://127.0.0.1:3000";

const CONTAINER = "trustagent-gateway";

const ACTOR_FILE = path.join(

    PROJECT_ROOT,

    "runtime/gateway/config/actors.env",
);

const ROUTER_FILE = path.join(

    PROJECT_ROOT,

    "runtime/signers/config/router.env",
);

const ACTOR_IDS = [

    "USR-001",

    "USR-002",

    "SVC-PLATFORM",

    "USR-003",

    "SVC-ORG2",

    "USR-004",

    "SVC-ORG3",

    "SVC-AI-REVIEWER",

    "USR-005",
];


let passed = 0;


async function test(name, action) {

    await action();

    passed++;

    console.log(`[PASS] ${name}`);
}


function docker(args) {

    return execFileSync(

        "docker",

        args,

        {

            encoding: "utf8",

            timeout: 60_000,

            maxBuffer: 4 * 1024 * 1024,

            windowsHide: true,
        },
    ).trim();
}


function readEnvJson(file, variable) {

    const content = fs.readFileSync(
        file,
        "utf8",
    ).trim();

    const prefix = `${variable}='`;

    if (
        !content.startsWith(prefix) ||
        !content.endsWith("'")
    ) {

        throw new Error(
            `Invalid configuration format: ${variable}`,
        );
    }

    try {

        return JSON.parse(
            content.slice(prefix.length, -1),
        );

    } catch {

        throw new Error(
            `Invalid configuration JSON: ${variable}`,
        );
    }
}


function inspectRouter() {

    return JSON.parse(

        docker([
            "inspect",
            CONTAINER,
        ]),

    )[0];
}


async function call(

    pathname,

    token = null,

    options = {},

) {

    const headers = {

        ...(options.headers ?? {}),
    };

    if (token !== null) {

        headers.Authorization = `Bearer ${token}`;
    }

    const response = await fetch(

        `${BASE_URL}${pathname}`,

        {

            ...options,

            headers,

            signal: AbortSignal.timeout(15_000),
        },
    );

    const body = await response.json();

    return {

        status: response.status,

        headers: response.headers,

        body,
    };
}


function requireSuccess(result) {

    assert.equal(result.status, 200);

    assert.equal(result.body.code, 0);

    assert.ok(
        typeof result.body.request_id === "string",
    );

    return result.body.data;
}


async function main() {

    const actorTokens = readEnvJson(

        ACTOR_FILE,

        "GATEWAY_ACTOR_TOKENS",
    );

    const signerRoutes = readEnvJson(

        ROUTER_FILE,

        "GATEWAY_SIGNER_ROUTES",
    );

    const buyerToken = actorTokens["USR-001"];

    const internalToken =
        signerRoutes.buyer1.internal_token;

    let overview;

    let block;

    let transactionId;

    console.log("===== ROUTER CONTAINER SECURITY =====");

    const container = inspectRouter();

    await test("Router container running and healthy", () => {

        assert.equal(container.State.Running, true);

        assert.equal(
            container.State.Health.Status,
            "healthy",
        );
    });

    await test("Router uses restricted container settings", () => {

        const config = container.HostConfig;

        assert.equal(config.ReadonlyRootfs, true);

        assert.equal(config.Privileged, false);

        assert.ok(config.CapDrop.includes("ALL"));

        assert.ok(

            config.SecurityOpt.some(

                value => value.includes(
                    "no-new-privileges",
                ),
            ),
        );

        assert.notEqual(config.PidMode, "host");

        assert.notEqual(config.NetworkMode, "host");
    });

    await test("Router has no identity or transaction volume mounts", () => {

        const mounts = container.Mounts.filter(

            mount => mount.Type !== "tmpfs",
        );

        assert.equal(mounts.length, 0);
    });

    await test("Router is isolated from Fabric network", () => {

        const networks = Object.keys(

            container.NetworkSettings.Networks,

        ).sort();

        assert.deepEqual(networks, [

            "trustagent-gateway-ingress-net",

            "trustagent-signer-net",
        ]);
    });

    await test("Public port is restricted to host loopback", () => {

        const ports =
            container.HostConfig.PortBindings;

        assert.deepEqual(

            Object.keys(ports),

            ["3000/tcp"],
        );

        assert.equal(
            ports["3000/tcp"].length,
            1,
        );

        assert.equal(

            ports["3000/tcp"][0].HostIp,

            "127.0.0.1",
        );

        assert.equal(

            ports["3000/tcp"][0].HostPort,

            "3000",
        );
    });

    await test("Router contains no mounted private identity", () => {

        const probe = [

            "const fs=require('node:fs');",

            "const paths=['/identity/signcerts',",

            "'/identity/keystore',",

            "'/var/run/docker.sock',",

            "'/workspace','/app/.env'];",

            "const bad=paths.some(p=>fs.existsSync(p));",

            "const env=Object.keys(process.env)",

            ".some(k=>k.startsWith('FABRIC_'));",

            "process.stdout.write(String(!bad&&!env));",

        ].join("");

        const result = docker([

            "exec",

            CONTAINER,

            "node",

            "-e",

            probe,
        ]);

        assert.equal(result, "true");
    });

    console.log("");
    console.log("===== PUBLIC AUTHENTICATION =====");

    await test("Health endpoint remains compatible", async () => {

        const result = await call("/health");

        assert.equal(result.status, 200);

        assert.deepEqual(result.body, {

            service: "blockchain-gateway",

            status: "ok",
        });
    });

    await test("Ledger API rejects missing token", async () => {

        const result = await call(
            "/api/v1/ledger/overview",
        );

        assert.equal(result.status, 401);
    });

    await test("Ledger API rejects unknown token", async () => {

        const result = await call(

            "/api/v1/ledger/overview",

            randomBytes(32).toString("hex"),
        );

        assert.equal(result.status, 401);
    });

    await test("Internal signer token cannot authenticate externally", async () => {

        const result = await call(

            "/api/v1/ledger/overview",

            internalToken,
        );

        assert.equal(result.status, 401);
    });

    await test("External actor token cannot authenticate to signer", () => {

        // 通过容器内部读取凭证，
        // 不将 Token 放入宿主机命令行参数。

        const probe = [

            "const a=JSON.parse(process.env.GATEWAY_ACTOR_TOKENS);",

            "fetch('http://signer-buyer1:3100/internal/health',",

            "{headers:{Authorization:'Bearer '+a['USR-001']}})",

            ".then(r=>process.stdout.write(String(r.status)))",

            ".catch(()=>process.exit(1));",

        ].join("");

        const result = docker([

            "exec",

            CONTAINER,

            "node",

            "-e",

            probe,
        ]);

        assert.equal(result, "401");
    });

    console.log("");
    console.log("===== REAL FABRIC END-TO-END QUERIES =====");

    await test("Real ledger overview returned", async () => {

        overview = requireSuccess(

            await call(

                "/api/v1/ledger/overview",

                buyerToken,
            ),
        );

        assert.equal(

            overview.channel,

            "trustagent-channel",
        );

        assert.match(

            overview.height,

            /^[1-9][0-9]*$/,
        );

        assert.equal(

            BigInt(overview.latest_block_number),

            BigInt(overview.height) - 1n,
        );

        console.log(
            `  Ledger height: ${overview.height}`,
        );

        console.log(
            `  Latest block: ${overview.latest_block_number}`,
        );
    });

    await test("All nine actors can query real Fabric ledger", async () => {

        for (const actorId of ACTOR_IDS) {

            const result = requireSuccess(

                await call(

                    "/api/v1/ledger/overview",

                    actorTokens[actorId],
                ),
            );

            assert.equal(

                result.channel,

                overview.channel,
            );

            assert.equal(

                result.height,

                overview.height,
            );

            assert.equal(

                result.current_block_hash,

                overview.current_block_hash,
            );

            console.log(
                `  [PASS] ${actorId}`,
            );
        }
    });

    await test("Real latest block returned", async () => {

        block = requireSuccess(

            await call(

                `/api/v1/ledger/blocks/${overview.latest_block_number}`,

                buyerToken,
            ),
        );

        assert.equal(

            block.block_number,

            overview.latest_block_number,
        );

        assert.ok(Array.isArray(block.transactions));

        assert.equal(

            block.transaction_count,

            block.transactions.length,
        );

        assert.ok(block.transaction_count > 0);

        console.log(

            `  Block transactions: ${block.transaction_count}`,
        );
    });

    await test("Historical transaction VALID status verified", async () => {

        const transaction = block.transactions.find(

            item =>

                typeof item.tx_id === "string" &&

                /^[a-f0-9]{64}$/.test(item.tx_id) &&

                item.validation_status === "VALID",
        );

        assert.ok(
            transaction,
            "Latest block has no suitable VALID transaction",
        );

        transactionId = transaction.tx_id;

        const result = requireSuccess(

            await call(

                `/api/v1/ledger/transactions/${transactionId}`,

                buyerToken,
            ),
        );

        assert.equal(result.tx_id, transactionId);

        assert.equal(result.validation_status, "VALID");

        assert.equal(

            result.block_number,

            block.block_number,
        );

        console.log(`  Transaction ID: ${transactionId}`);

        console.log("  Validation status: VALID");
    });

    await test("Unknown transaction is not misclassified as INVALID", async () => {

        const unknownId = "0".repeat(64);

        const result = requireSuccess(

            await call(

                `/api/v1/ledger/transactions/${unknownId}`,

                buyerToken,
            ),
        );

        assert.equal(result.tx_id, unknownId);

        assert.equal(result.validation_status, "UNKNOWN");

        assert.equal(result.block_number, null);
    });

    await test("Request correlation ID preserved", async () => {

        const result = await call(

            "/api/v1/ledger/overview",

            buyerToken,

            {

                headers: {

                    "X-Request-ID": "REQ-GATEWAY-E2E-001",
                },
            },
        );

        requireSuccess(result);

        assert.equal(

            result.body.request_id,

            "REQ-GATEWAY-E2E-001",
        );

        assert.equal(

            result.headers.get("x-request-id"),

            "REQ-GATEWAY-E2E-001",
        );
    });

    console.log("");
    console.log("===== PUBLIC API BOUNDARIES =====");

    await test("Malformed transaction ID rejected", async () => {

        const result = await call(

            "/api/v1/ledger/transactions/not-a-tx-id",

            buyerToken,
        );

        assert.equal(result.status, 400);
    });

    await test("Malformed block number rejected", async () => {

        const result = await call(

            "/api/v1/ledger/blocks/-1",

            buyerToken,
        );

        assert.equal(result.status, 400);
    });

    await test("Unsupported HTTP method rejected", async () => {

        const result = await call(

            "/api/v1/ledger/overview",

            buyerToken,

            { method: "POST" },
        );

        assert.equal(result.status, 405);
    });

    await test("Internal signer API is not publicly exposed", async () => {

        const result = await call(

            "/internal/execute",

            buyerToken,

            { method: "POST" },
        );

        assert.equal(result.status, 404);
    });

    await test("Undeployed business interface remains unavailable", async () => {

        const result = await call(

            "/api/v1/orders/ORD-TEST",

            buyerToken,
        );

        assert.equal(result.status, 404);
    });

    await test("Ledger remains unchanged after read-only tests", async () => {

        const result = requireSuccess(

            await call(

                "/api/v1/ledger/overview",

                buyerToken,
            ),
        );

        assert.equal(

            result.height,

            overview.height,
        );

        assert.equal(

            result.current_block_hash,

            overview.current_block_hash,
        );
    });

    assert.equal(passed, 23);

    console.log("");

    console.log(`Gateway E2E tests: ${passed}/23`);

    console.log("ALL GATEWAY E2E TESTS PASSED");
}


main().catch(error => {

    // 不输出可能包含凭证的完整配置或异常对象。

    console.error(

        "Gateway E2E test failed:",

        error.name,

        error.message,
    );

    process.exitCode = 1;
});