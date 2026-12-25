"use strict";

const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { test } = require("node:test");

const evidencePath = process.env.TRUSTAGENT_ORDER_ACCESS_EVIDENCE;

test("settled order access is scoped to the buyer", { skip: !evidencePath }, async (t) => {
    const evidence = JSON.parse(readFileSync(evidencePath, "utf8").replace(/^\uFEFF/, ""));
    const config = readFileSync("runtime/gateway/config/actors.env", "utf8").trim();
    const match = /^GATEWAY_ACTOR_TOKENS='(.+)'$/.exec(config);
    assert.ok(match, "Invalid gateway actor configuration");
    const actors = JSON.parse(match[1]);
    assert.ok(actors["USR-001"] && actors["USR-002"], "Both buyer credentials are required");

    const orderId = evidence.order.order_id;
    const reviewId = evidence.review.review_id;
    const orderPath = `/orders/${encodeURIComponent(orderId)}`;

    async function get(path, actor) {
        const headers = { Accept: "application/json" };
        if (actor) headers.Authorization = `Bearer ${actors[actor]}`;
        const response = await fetch(`http://127.0.0.1:3000/api/v1${path}`, {
            headers,
            signal: AbortSignal.timeout(15000)
        });
        return { status: response.status, body: await response.json() };
    }

    for (const [name, path, idKey, id] of [
        ["order", orderPath, "order_id", orderId],
        ["review", `/reviews/${encodeURIComponent(reviewId)}`, "review_id", reviewId],
        ["settlement", `${orderPath}/settlement`, "order_id", orderId]
    ]) {
        await t.test(`buyer1 can read its ${name}`, async () => {
            const result = await get(path, "USR-001");
            assert.equal(result.status, 200);
            assert.equal(result.body.data[idKey], id);
        });

        await t.test(`buyer2 cannot read buyer1's ${name}`, async () => {
            const result = await get(path, "USR-002");
            assert.ok([403, 404].includes(result.status), `Expected access denial, got HTTP ${result.status}`);
            assert.equal(result.body.data ?? null, null, "Denied response exposed business data");
        });
    }

    await t.test("anonymous caller cannot read the order", async () => {
        const result = await get(orderPath);
        assert.ok([401, 403].includes(result.status), `Expected authentication denial, got HTTP ${result.status}`);
        assert.equal(result.body.data ?? null, null);
    });
});