/**
 * Docker 签名实例部署验证。
 *
 * 在 Windows 宿主机运行。
 *
 * 不输出 Token、证书内容或私钥内容。
 * 不产生真实业务写交易。
 */

const assert = require("node:assert/strict");

const {
    execFileSync,
} = require("node:child_process");

const {
    randomUUID,
} = require("node:crypto");


const identities = [

    ["buyer1", "USR-001", "Org1MSP"],

    ["buyer2", "USR-002", "Org1MSP"],

    ["platform-service", "SVC-PLATFORM", "Org1MSP"],

    ["provider2", "USR-003", "Org2MSP"],

    ["org2-service", "SVC-ORG2", "Org2MSP"],

    ["provider3", "USR-004", "Org3MSP"],

    ["org3-service", "SVC-ORG3", "Org3MSP"],

    ["ai-reviewer", "SVC-AI-REVIEWER", "Org4MSP"],

    ["supervisor", "USR-005", "Org4MSP"],
];


function docker(args) {

    try {

        return execFileSync(

            "docker",

            args,

            {

                encoding: "utf8",

                timeout: 60000,

                maxBuffer: 4 * 1024 * 1024,

                stdio: ["ignore", "pipe", "pipe"],
            },

        ).trim();

    } catch {

        throw new Error(

            `Docker operation failed: ${args[0]}`,
        );
    }
}


function containerName(id) {

    return `trustagent-signer-${id}`;
}


function runInContainer(id, code, args = []) {

    return docker([

        "exec",

        containerName(id),

        "node",

        "-e",

        code,

        ...args,
    ]);
}


function inspect(id) {

    return JSON.parse(

        docker([

            "inspect",

            containerName(id),
        ]),

    )[0];
}


const probeCode = String.raw`

const assert = require("node:assert/strict");

const fs = require("node:fs");

const {

    randomUUID,

    X509Certificate,

} = require("node:crypto");


async function main() {

    const id = process.env.SIGNER_ID;

    const actor = process.env.FABRIC_ACTOR_ID;

    const msp = process.env.FABRIC_MSP_ID;

    const token = process.env.SIGNER_INTERNAL_TOKEN;

    const headers = {

        Authorization: "Bearer " + token,

        "Content-Type": "application/json",
    };

    const health = await fetch(

        "http://127.0.0.1:3100/internal/health",

        {

            headers,

            signal: AbortSignal.timeout(10000),
        },
    );

    assert.equal(health.status, 200);

    const healthBody = await health.json();

    assert.equal(healthBody.data.signer_id, id);

    assert.equal(healthBody.data.actor_id, actor);

    const response = await fetch(

        "http://127.0.0.1:3100/internal/execute",

        {

            method: "POST",

            headers,

            body: JSON.stringify({

                protocol_version: 1,

                request_id: randomUUID(),

                actor_id: actor,

                kind: "EVALUATE",

                operation: "GetCallerMSP",

                payload: {},
            }),

            signal: AbortSignal.timeout(10000),
        },
    );

    assert.equal(response.status, 200);

    const body = await response.json();

    assert.equal(body.ok, true);

    assert.equal(body.data.msp_id, msp);

    const certificates = fs.readdirSync(

        "/identity/signcerts",
    );

    const privateKeys = fs.readdirSync(

        "/identity/keystore",
    );

    assert.equal(certificates.length, 1);

    assert.equal(privateKeys.length, 1);

    const certificate = new X509Certificate(

        fs.readFileSync(

            "/identity/signcerts/" + certificates[0],
        ),
    );

    assert.equal(

        fs.existsSync("/var/run/docker.sock"),

        false,
    );

    assert.equal(

        fs.existsSync("/workspace"),

        false,
    );

    assert.equal(

        fs.existsSync("/app/.env"),

        false,
    );

    assert.equal(

        process.env.GATEWAY_SIGNER_ROUTES,

        undefined,
    );

    const probe = "/data/.deployment-probe-" + randomUUID();

    try {

        fs.writeFileSync(probe, "probe", {

            flag: "wx",

            mode: 0o600,
        });

        assert.equal(

            fs.readFileSync(probe, "utf8"),

            "probe",
        );

    } finally {

        fs.rmSync(probe, { force: true });
    }

    console.log(JSON.stringify({

        signer_id: id,

        actor_id: actor,

        msp_id: msp,

        certificate_fingerprint:

            certificate.fingerprint256,
    }));
}


main().catch(() => {

    console.error("Signer runtime probe failed");

    process.exitCode = 1;
});

`;


const crossTokenCode = String.raw`

const assert = require("node:assert/strict");

async function main() {

    const targets = JSON.parse(process.argv[1]);

    const ownId = process.env.SIGNER_ID;

    const token = process.env.SIGNER_INTERNAL_TOKEN;

    let checked = 0;

    for (const target of targets) {

        const response = await fetch(

            "http://signer-" + target + ":3100/internal/health",

            {

                headers: {

                    Authorization: "Bearer " + token,
                },

                signal: AbortSignal.timeout(10000),
            },
        );

        assert.equal(

            response.status,

            target === ownId ? 200 : 401,
        );

        await response.arrayBuffer();

        checked++;
    }

    console.log(checked);
}


main().catch(() => {

    console.error("Cross-signer token test failed");

    process.exitCode = 1;
});

`;


function main() {

    const fingerprints = new Set();

    const identitySources = new Set();

    const volumeNames = new Set();

    let runtimePassed = 0;

    let mountPassed = 0;

    let combinations = 0;

    console.log("===== CONTAINER ISOLATION =====");

    for (const [id, actor, msp] of identities) {

        const info = inspect(id);

        assert.equal(info.State.Running, true);

        assert.equal(

            info.State.Health.Status,

            "healthy",
        );

        assert.equal(

            info.HostConfig.ReadonlyRootfs,

            true,
        );

        assert.equal(

            info.HostConfig.Privileged,

            false,
        );

        assert.ok(

            info.HostConfig.CapDrop.includes("ALL"),
        );

        assert.equal(

            info.HostConfig.PidMode === "host",

            false,
        );

        assert.equal(

            info.HostConfig.NetworkMode === "host",

            false,
        );

        const bindings =

            info.HostConfig.PortBindings ?? {};

        assert.equal(

            Object.keys(bindings).length,

            0,
        );

        const mounts = info.Mounts.filter(

            mount => mount.Type !== "tmpfs",
        );

        assert.equal(mounts.length, 3);

        const identity = mounts.find(

            mount => mount.Destination === "/identity",
        );

        const tls = mounts.find(

            mount => mount.Destination === "/tls/ca.crt",
        );

        const data = mounts.find(

            mount => mount.Destination === "/data",
        );

        assert.ok(identity);

        assert.ok(tls);

        assert.ok(data);

        assert.equal(identity.RW, false);

        assert.equal(tls.RW, false);

        assert.equal(data.RW, true);

        assert.equal(identity.Type, "bind");

        assert.equal(tls.Type, "bind");

        assert.equal(data.Type, "volume");

        const source = identity.Source.replace(

            /\\/g,

            "/",
        );

        const org = msp.match(/^Org([1-4])MSP$/)[1];

        const expectedSuffix =

            `/org${org}.trustagent/users/` +

            `${id}@org${org}.trustagent/msp`;

        assert.ok(

            source.endsWith(expectedSuffix),
        );

        assert.ok(

            !identitySources.has(source),
        );

        assert.ok(

            !volumeNames.has(data.Name),
        );

        identitySources.add(source);

        volumeNames.add(data.Name);

        const networks = Object.keys(

            info.NetworkSettings.Networks,
        ).sort();

        assert.deepEqual(

            networks,

            [

                "trustagent-fabric-net",

                "trustagent-signer-net",
            ],
        );

        mountPassed++;

        console.log(

            `[PASS] ${id}: isolated mounts and security settings`,
        );
    }

    console.log("");
    console.log("===== REAL FABRIC THROUGH CONTAINERS =====");

    for (const [id, actor, msp] of identities) {

        const result = JSON.parse(

            runInContainer(id, probeCode),
        );

        assert.equal(result.signer_id, id);

        assert.equal(result.actor_id, actor);

        assert.equal(result.msp_id, msp);

        assert.ok(

            !fingerprints.has(

                result.certificate_fingerprint,
            ),
        );

        fingerprints.add(

            result.certificate_fingerprint,
        );

        runtimePassed++;

        console.log(

            `[PASS] ${id}: ${msp}, real Fabric query`,
        );
    }

    console.log("");
    console.log("===== CROSS-CONTAINER AUTHENTICATION =====");

    const targets = JSON.stringify(

        identities.map(item => item[0]),
    );

    for (const [id] of identities) {

        const count = Number(

            runInContainer(

                id,

                crossTokenCode,

                [targets],
            ),
        );

        assert.equal(count, 9);

        combinations += count;

        console.log(

            `[PASS] ${id}: 1 accepted, 8 rejected`,
        );
    }

    assert.equal(mountPassed, 9);

    assert.equal(runtimePassed, 9);

    assert.equal(fingerprints.size, 9);

    assert.equal(identitySources.size, 9);

    assert.equal(volumeNames.size, 9);

    assert.equal(combinations, 81);

    const initializer = docker([

        "ps",

        "--filter",

        "name=trustagent-signer-initializer",

        "--format",

        "{{.Names}}",
    ]);

    assert.equal(initializer, "");

    console.log("");
    console.log(`Container isolation: ${mountPassed}/9`);
    console.log(`Real Fabric queries: ${runtimePassed}/9`);
    console.log(`Unique certificates: ${fingerprints.size}/9`);
    console.log(`Independent identity mounts: ${identitySources.size}/9`);
    console.log(`Independent data volumes: ${volumeNames.size}/9`);
    console.log(`Token combinations: ${combinations}/81`);
    console.log("Initializer deployed: false");
    console.log("ALL SIGNER DEPLOYMENT TESTS PASSED");
}


main();