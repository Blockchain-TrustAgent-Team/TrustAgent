/**
 * Gateway 跨模块故障隔离及恢复验证。
 *
 * 测试对象：
 * 1. 单个签名容器故障。
 * 2. 其他身份的服务可用性。
 * 3. 签名容器恢复。
 * 4. Router 停止及恢复。
 * 5. Fabric 账本完整性。
 *
 * 不提交链上交易，不输出认证凭证。
 */

const assert = require("node:assert/strict");

const fs = require("node:fs");

const path = require("node:path");

const {
    execFileSync,
} = require("node:child_process");

const {
    performance,
} = require("node:perf_hooks");


const PROJECT_ROOT = path.resolve(
    __dirname,
    "../../..",
);

const BASE_URL = "http://127.0.0.1:3000";

const ROUTER = "trustagent-gateway";

const TARGET_SIGNER =
    "trustagent-signer-buyer1";

const SIGNER_IDS = [

    "buyer1",

    "buyer2",

    "platform-service",

    "provider2",

    "org2-service",

    "provider3",

    "org3-service",

    "ai-reviewer",

    "supervisor",
];

const OTHER_ACTORS = [

    "USR-002",

    "SVC-PLATFORM",

    "USR-003",

    "SVC-ORG2",

    "USR-004",

    "SVC-ORG3",

    "SVC-AI-REVIEWER",

    "USR-005",
];

const FABRIC_CONTAINERS = [

    "trustagent-orderer",

    "trustagent-peer0-org1",

    "trustagent-peer0-org2",

    "trustagent-peer0-org3",

    "trustagent-peer0-org4",
];

const ACTOR_FILE = path.join(

    PROJECT_ROOT,

    "runtime/gateway/config/actors.env",
);


let passed = 0;

let signerNeedsRecovery = false;

let routerNeedsRecovery = false;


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


function sleep(ms) {

    return new Promise(

        resolve => setTimeout(resolve, ms),
    );
}


async function test(name, action) {

    await action();

    passed++;

    console.log(`[PASS] ${name}`);
}


function readActorTokens() {

    const content = fs.readFileSync(

        ACTOR_FILE,

        "utf8",

    ).trim();

    const prefix = "GATEWAY_ACTOR_TOKENS='";

    if (
        !content.startsWith(prefix) ||
        !content.endsWith("'")
    ) {

        throw new Error(
            "Invalid actor configuration format",
        );
    }

    let tokens;

    try {

        tokens = JSON.parse(

            content.slice(prefix.length, -1),
        );

    } catch {

        throw new Error(
            "Invalid actor configuration JSON",
        );
    }

    const expected = [

        "USR-001",

        ...OTHER_ACTORS,
    ];

    for (const actorId of expected) {

        if (
            typeof tokens[actorId] !== "string" ||
            !/^[a-f0-9]{64}$/.test(tokens[actorId])
        ) {

            throw new Error(

                `Missing or invalid actor: ${actorId}`,
            );
        }
    }

    return tokens;
}


function containerState(name) {

    const result = docker([

        "inspect",

        "--format",

        "{{.Id}}|{{.State.Running}}|" +
        "{{.State.StartedAt}}|{{.RestartCount}}",

        name,
    ]);

    const [
        id,
        running,
        startedAt,
        restartCount,
    ] = result.split("|");

    return {

        id,

        running: running === "true",

        started_at: startedAt,

        restart_count: Number(restartCount),
    };
}


function containerHealth(name) {

    return docker([

        "inspect",

        "--format",

        "{{if .State.Health}}" +
        "{{.State.Health.Status}}" +
        "{{else}}none{{end}}",

        name,
    ]);
}


async function waitHealthy(
    name,
    timeoutMs = 90_000,
) {

    const deadline =
        performance.now() + timeoutMs;

    while (performance.now() < deadline) {

        const state = containerState(name);

        if (
            state.running &&
            containerHealth(name) === "healthy"
        ) {

            return;
        }

        await sleep(1000);
    }

    throw new Error(

        `Container did not become healthy: ${name}`,
    );
}


async function call(
    pathname,
    token = null,
) {

    const headers = {};

    if (token !== null) {

        headers.Authorization =
            `Bearer ${token}`;
    }

    const start = performance.now();

    const response = await fetch(

        `${BASE_URL}${pathname}`,

        {

            headers,

            signal: AbortSignal.timeout(15_000),
        },
    );

    const body = await response.json();

    return {

        status: response.status,

        body,

        duration_ms:
            performance.now() - start,
    };
}


async function queryOverview(token) {

    return call(

        "/api/v1/ledger/overview",

        token,
    );
}


function requireOverview(result) {

    assert.equal(result.status, 200);

    assert.equal(result.body.code, 0);

    const data = result.body.data;

    assert.equal(

        data.channel,

        "trustagent-channel",
    );

    assert.match(

        data.height,

        /^[1-9][0-9]*$/,
    );

    assert.equal(

        typeof data.current_block_hash,

        "string",
    );

    return data;
}


function assertSameLedger(
    current,
    baseline,
) {

    assert.equal(

        current.channel,

        baseline.channel,
    );

    assert.equal(

        current.height,

        baseline.height,
    );

    assert.equal(

        current.current_block_hash,

        baseline.current_block_hash,
    );
}


async function waitForOverview(
    token,
    timeoutMs = 30_000,
) {

    const deadline =
        performance.now() + timeoutMs;

    while (performance.now() < deadline) {

        try {

            const result =
                await queryOverview(token);

            if (
                result.status === 200 &&
                result.body.code === 0
            ) {

                return result;
            }

        } catch {

            // 恢复期间允许短暂连接失败。
        }

        await sleep(1000);
    }

    throw new Error(

        "Ledger query did not recover in time",
    );
}


async function main() {

    const tokens = readActorTokens();

    const buyerToken = tokens["USR-001"];

    const routerBefore = containerState(ROUTER);

    const signerBefore = containerState(
        TARGET_SIGNER,
    );

    const otherSignerStates = new Map();

    const fabricStates = new Map();

    let baseline;

    let signerRecoveryMs = 0;

    let routerRecoveryMs = 0;

    let faultResponseMs = 0;


    console.log("===== RECOVERY TEST BASELINE =====");

    await test(
        "Required containers available",
        () => {

            assert.equal(
                routerBefore.running,
                true,
            );

            assert.equal(

                containerHealth(ROUTER),

                "healthy",
            );

            for (const id of SIGNER_IDS) {

                const name =
                    `trustagent-signer-${id}`;

                const state =
                    containerState(name);

                assert.equal(state.running, true);

                assert.equal(

                    containerHealth(name),

                    "healthy",
                );

                if (name !== TARGET_SIGNER) {

                    otherSignerStates.set(

                        name,

                        state,
                    );
                }
            }

            for (const name of FABRIC_CONTAINERS) {

                const state =
                    containerState(name);

                assert.equal(state.running, true);

                fabricStates.set(name, state);
            }
        },
    );

    await test(
        "Baseline ledger snapshot captured",
        async () => {

            baseline = requireOverview(

                await queryOverview(buyerToken),
            );

            console.log(

                `  Ledger height: ${baseline.height}`,
            );

            console.log(

                `  Current block hash: ` +
                baseline.current_block_hash,
            );
        },
    );


    console.log("");
    console.log("===== SINGLE SIGNER FAILURE =====");

    await test(
        "buyer1 signer stopped",
        () => {

            signerNeedsRecovery = true;

            docker([

                "stop",

                TARGET_SIGNER,
            ]);

            assert.equal(

                containerState(
                    TARGET_SIGNER,
                ).running,

                false,
            );
        },
    );

    await test(
        "Router health remains available",
        async () => {

            const result = await call("/health");

            assert.equal(result.status, 200);

            assert.equal(result.body.status, "ok");
        },
    );

    await test(
        "Affected actor receives HTTP 503",
        async () => {

            const result = await queryOverview(
                buyerToken,
            );

            assert.equal(result.status, 503);

            assert.notEqual(result.body.code, 0);

            faultResponseMs = result.duration_ms;

            console.log(

                `  Fault response: ` +
                `${faultResponseMs.toFixed(2)} ms`,
            );
        },
    );

    await test(
        "Failure is not misclassified as INVALID",
        async () => {

            const result = await queryOverview(
                buyerToken,
            );

            assert.equal(result.status, 503);

            assert.notEqual(

                result.body.data?.validation_status,

                "INVALID",
            );

            assert.equal(

                result.body.data?.tx_id,

                undefined,
            );
        },
    );

    await test(
        "Other eight actors remain available",
        async () => {

            for (const actorId of OTHER_ACTORS) {

                const result = requireOverview(

                    await queryOverview(
                        tokens[actorId],
                    ),
                );

                assertSameLedger(
                    result,
                    baseline,
                );

                console.log(
                    `  [PASS] ${actorId}`,
                );
            }
        },
    );

    await test(
        "Other signer processes remain unchanged",
        () => {

            for (
                const [name, before]
                of otherSignerStates
            ) {

                assert.deepEqual(

                    containerState(name),

                    before,
                );
            }
        },
    );

    await test(
        "Router instance remains unchanged",
        () => {

            assert.deepEqual(

                containerState(ROUTER),

                routerBefore,
            );
        },
    );


    console.log("");
    console.log("===== SIGNER RECOVERY =====");

    await test(
        "buyer1 signer restarted and healthy",
        async () => {

            const start = performance.now();

            docker([

                "start",

                TARGET_SIGNER,
            ]);

            await waitHealthy(TARGET_SIGNER);

            const result = await waitForOverview(
                buyerToken,
            );

            assertSameLedger(

                requireOverview(result),

                baseline,
            );

            signerRecoveryMs =
                performance.now() - start;

            signerNeedsRecovery = false;

            console.log(

                `  Signer recovery: ` +
                `${signerRecoveryMs.toFixed(2)} ms`,
            );
        },
    );

    await test(
        "Original signer container reused",
        () => {

            const after = containerState(
                TARGET_SIGNER,
            );

            assert.equal(

                after.id,

                signerBefore.id,
            );

            assert.equal(after.running, true);

            assert.notEqual(

                after.started_at,

                signerBefore.started_at,
            );
        },
    );

    await test(
        "Original actor token works after recovery",
        async () => {

            const result = requireOverview(

                await queryOverview(buyerToken),
            );

            assertSameLedger(result, baseline);
        },
    );

    await test(
        "Signer recovery requires no Router restart",
        () => {

            assert.deepEqual(

                containerState(ROUTER),

                routerBefore,
            );
        },
    );


    console.log("");
    console.log("===== ROUTER FAILURE AND RECOVERY =====");

    const signersBeforeRouterStop = new Map();

    for (const id of SIGNER_IDS) {

        const name =
            `trustagent-signer-${id}`;

        signersBeforeRouterStop.set(

            name,

            containerState(name),
        );
    }

    await test(
        "Router stopped independently",
        () => {

            routerNeedsRecovery = true;

            docker([

                "stop",

                ROUTER,
            ]);

            assert.equal(

                containerState(ROUTER).running,

                false,
            );
        },
    );

    await test(
        "Public endpoint unavailable while Router stopped",
        async () => {

            await assert.rejects(

                () => call("/health"),
            );
        },
    );

    await test(
        "All nine signers remain running and healthy",
        () => {

            for (
                const [name, before]
                of signersBeforeRouterStop
            ) {

                assert.deepEqual(

                    containerState(name),

                    before,
                );

                assert.equal(

                    containerHealth(name),

                    "healthy",
                );
            }
        },
    );

    await test(
        "Router restarted and public query recovered",
        async () => {

            const start = performance.now();

            docker([

                "start",

                ROUTER,
            ]);

            await waitHealthy(ROUTER);

            const result = await waitForOverview(
                buyerToken,
            );

            assertSameLedger(

                requireOverview(result),

                baseline,
            );

            routerRecoveryMs =
                performance.now() - start;

            routerNeedsRecovery = false;

            console.log(

                `  Router recovery: ` +
                `${routerRecoveryMs.toFixed(2)} ms`,
            );
        },
    );

    await test(
        "Original Router container reused",
        () => {

            const after = containerState(ROUTER);

            assert.equal(

                after.id,

                routerBefore.id,
            );

            assert.equal(after.running, true);

            assert.notEqual(

                after.started_at,

                routerBefore.started_at,
            );
        },
    );

    await test(
        "All original actor tokens remain valid",
        async () => {

            for (
                const actorId
                of ["USR-001", ...OTHER_ACTORS]
            ) {

                const result = requireOverview(

                    await queryOverview(
                        tokens[actorId],
                    ),
                );

                assertSameLedger(
                    result,
                    baseline,
                );
            }
        },
    );

    await test(
        "Router recovery requires no signer restart",
        () => {

            for (
                const [name, before]
                of signersBeforeRouterStop
            ) {

                assert.deepEqual(

                    containerState(name),

                    before,
                );
            }
        },
    );


    console.log("");
    console.log("===== FINAL INTEGRITY CHECK =====");

    await test(
        "Fabric orderer and peers were not restarted",
        () => {

            for (
                const [name, before]
                of fabricStates
            ) {

                assert.deepEqual(

                    containerState(name),

                    before,
                );
            }
        },
    );

    await test(
        "Ledger height and block hash unchanged",
        async () => {

            const final = requireOverview(

                await queryOverview(buyerToken),
            );

            assertSameLedger(final, baseline);

            console.log(

                `  Final ledger height: ${final.height}`,
            );
        },
    );

    assert.equal(passed, 22);

    console.log("");
    console.log("===== RECOVERY MEASUREMENTS =====");

    console.log(

        `Signer fault response: ` +
        `${faultResponseMs.toFixed(2)} ms`,
    );

    console.log(

        `Signer recovery: ` +
        `${signerRecoveryMs.toFixed(2)} ms`,
    );

    console.log(

        `Router recovery: ` +
        `${routerRecoveryMs.toFixed(2)} ms`,
    );

    console.log("");
    console.log(`Gateway recovery tests: ${passed}/22`);

    console.log("ALL GATEWAY RECOVERY TESTS PASSED");
}


async function restoreContainers() {

    // 测试失败时尽可能恢复被主动停止的容器。

    let failed = false;

    if (signerNeedsRecovery) {

        try {

            console.log(
                "[RECOVERY] Restoring buyer1 signer",
            );

            docker([

                "start",

                TARGET_SIGNER,
            ]);

            await waitHealthy(TARGET_SIGNER);

        } catch {

            failed = true;

            console.error(
                "Automatic signer recovery failed",
            );
        }
    }

    if (routerNeedsRecovery) {

        try {

            console.log(
                "[RECOVERY] Restoring Gateway Router",
            );

            docker([

                "start",

                ROUTER,
            ]);

            await waitHealthy(ROUTER);

        } catch {

            failed = true;

            console.error(
                "Automatic Router recovery failed",
            );
        }
    }

    if (failed) {

        process.exitCode = 1;
    }
}


main()

    .catch(error => {

        console.error(

            "Gateway recovery test failed:",

            error.name,

            error.message,
        );

        process.exitCode = 1;
    })

    .finally(restoreContainers);