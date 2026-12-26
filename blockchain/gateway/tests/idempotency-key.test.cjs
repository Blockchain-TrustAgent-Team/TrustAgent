
"use strict";

const assert = require("node:assert/strict");
const { test } = require("node:test");
const { mkdtemp, rm } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { join } = require("node:path");

const { readIdempotencyKey } = require("../dist/http/request.js");
const { HttpRequestContext } = require("../dist/http/context.js");
const { parseSignerRequest } = require("../dist/signer/protocol.js");
const { RUNTIME_PRINCIPALS } = require("../dist/auth/principal.js");
const { TransactionStore } = require("../dist/storage/transaction-store.js");

const principal = RUNTIME_PRINCIPALS.find(
    p => p.actor_id === "USR-001"
);

const operation = "CreateOrderAndEscrow";

const payload = {
    order_id: "ORD-TEST",
    task_id: "TSK-TEST",
    plan_id: "PLN-TEST",
    task_revision: 1,
    total_amount: 900,
};

function header(key) {
    return {
        rawHeaders: key === undefined
            ? []
            : ["Idempotency-Key", key],
    };
}

function signerRequest(key, requestId = "REQ-TEST") {
    return {
        protocol_version: 1,
        kind: "SUBMIT",
        actor_id: principal.actor_id,
        operation,
        request_id: requestId,
        idempotency_key: key,
        payload,
    };
}

// 1. 合法值及边界长度
test("合法幂等键在 HTTP 与 Signer 两层原样保留", () => {
    for (const key of ["1", "Order.A_1-2", "a".repeat(128)]) {
        assert.equal(readIdempotencyKey(header(key)), key);

        assert.equal(
            parseSignerRequest(signerRequest(key)).idempotency_key,
            key
        );
    }
});

// 2. 非法值及超长限制
test("非法和越界幂等键在两层均被拒绝", () => {
    const invalid = [
        undefined,
        "",
        "order:1",
        "_bad",
        "-bad",
        ".bad",
        "a b",
        "a\n",
        "中文",
        "a".repeat(129),
    ];

    for (const key of invalid) {
        assert.throws(
            () => readIdempotencyKey(header(key)),
            { kind: "INVALID_ARGUMENT" }
        );

        assert.throws(
            () => parseSignerRequest(signerRequest(key)),
            { code: "INVALID_SIGNER_REQUEST" }
        );
    }
});

// 3. 重复请求头
test("拒绝重复 Idempotency-Key header", () => {
    assert.throws(
        () => readIdempotencyKey({
            rawHeaders: [
                "Idempotency-Key", "key-1",
                "idempotency-key", "key-1",
            ],
        }),
        { kind: "INVALID_ARGUMENT" }
    );
});

// 4. 请求追踪 ID 与业务幂等键分离
test("不同的 X-Request-ID 不改变传给 Signer 的业务幂等键", async () => {
    const key = "Order.A_1-2";

    const client = {
        execute: async (_principal, req) => parseSignerRequest(req),
    };

    for (const request_id of ["REQ-1", "REQ-2"]) {
        const context = new HttpRequestContext(
            header(key),
            {
                method: "POST",
                pathname: "/api/v1/orders",
                query: new URLSearchParams(),
                request_id,
            },
            principal,
            {},
            client,
            operation
        );

        const result = await context.submit(operation, payload);

        assert.equal(result.idempotency_key, key);
        assert.equal(result.request_id, request_id);
        assert.equal(result.actor_id, principal.actor_id);
    }
});

// 5. 持久化幂等记录及重放冲突
test("重启后同键同参复用记录，同键不同参冲突", async () => {
    const dir = await mkdtemp(
        join(tmpdir(), "trustagent-idempotency-")
    );

    try {
        const store = new TransactionStore(dir, principal);
        await store.initialize();

        // 合成交易号仅用于本地存储测试，
        // 不代表真实链上交易。
        const input = {
            operation,
            payload,
            idempotency_key: "order-1",
            business_id: payload.order_id,
            tx_id: "a".repeat(64),
        };

        const first = await store.reserve(input);
        assert.equal(first.created, true);

        // 重新创建存储实例，模拟进程重启后读取记录。
        const restartedStore = new TransactionStore(dir, principal);
        await restartedStore.initialize();

        const replay = await restartedStore.reserve({
            ...input,
            tx_id: "b".repeat(64),
        });

        assert.equal(replay.created, false);
        assert.equal(replay.record.tx_id, first.record.tx_id);

        await assert.rejects(
            restartedStore.reserve({
                ...input,
                payload: {
                    ...payload,
                    total_amount: 901,
                },
            }),
            { code: "CONFLICT" }
        );
    } finally {
        await rm(dir, { recursive: true, force: true });
    }
});
