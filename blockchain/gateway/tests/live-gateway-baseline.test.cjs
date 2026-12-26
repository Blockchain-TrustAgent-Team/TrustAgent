"use strict";

const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { readFileSync } = require("node:fs");
const { test } = require("node:test");

const baseUrl = process.env.TRUSTAGENT_LIVE_GATEWAY_URL;

test("live gateway baseline", { skip: !baseUrl }, async (t) => {
    const actorFile = process.env.TRUSTAGENT_ACTORS_FILE;
    assert.ok(actorFile, "Set TRUSTAGENT_ACTORS_FILE");
    const config = readFileSync(actorFile, "utf8").trim();
    const match = /^GATEWAY_ACTOR_TOKENS='(.+)'$/.exec(config);
    assert.ok(match, "Invalid gateway actor configuration");
    const actors = JSON.parse(match[1]);

    async function get(path, actor) {
        const headers = { Accept: "application/json", "X-Request-ID": randomUUID() };
        if (actor) {
            assert.ok(typeof actors[actor] === "string" && actors[actor], `Missing actor ${actor}`);
            headers.Authorization = `Bearer ${actors[actor]}`;
        }
        const response = await fetch(new URL(path, baseUrl), {
            headers,
            signal: AbortSignal.timeout(15000)
        });
        return { status: response.status, body: await response.json() };
    }

    await t.test("gateway health", async () => {
        const result = await get("/health");
        assert.equal(result.status, 200);
    });

    for (const [actor, own, other] of [
        ["USR-001", "USR-001", "USR-002"],
        ["USR-003", "ORG-002", "ORG-003"]
    ]) {
        await t.test(`${actor} can read its assigned wallet`, async () => {
            const result = await get(`/api/v1/wallets/${own}`, actor);
            assert.equal(result.status, 200);
            assert.equal(result.body.data.wallet_id, own);
        });

        await t.test(`${actor} is denied access to another wallet`, async () => {
            const result = await get(`/api/v1/wallets/${other}`, actor);
            assert.equal(result.status, 403);
        });
    }

    await t.test("missing order returns 404", async () => {
        const id = `ORD-05-MISSING-${randomUUID()}`;
        const result = await get(`/api/v1/orders/${id}`, "USR-001");
        assert.equal(result.status, 404);
    });

    const txId = process.env.TRUSTAGENT_KNOWN_TX_ID;
    await t.test("known escrow transaction is VALID and has a block", { skip: !txId }, async () => {
        const result = await get(`/api/v1/ledger/transactions/${txId}`, "USR-001");
        assert.equal(result.status, 200);
        assert.equal(result.body.data.tx_id, txId);
        assert.equal(result.body.data.validation_status, "VALID");
        assert.match(String(result.body.data.block_number), /^\d+$/);
    });
});
