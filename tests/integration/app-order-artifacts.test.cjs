"use strict";

const assert = require("node:assert/strict");
const { createHash } = require("node:crypto");
const { readFileSync, readdirSync } = require("node:fs");
const { join } = require("node:path");
const { test } = require("node:test");

const evidencePath = process.env.TRUSTAGENT_ORDER_EVIDENCE;
const artifactDir = process.env.TRUSTAGENT_ARTIFACT_DIR;

function parseJson(bytes) {
    return JSON.parse(bytes.toString("utf8").replace(/^\uFEFF/, ""));
}

test("downloaded order artifacts", { skip: !evidencePath && !artifactDir }, async (t) => {
    assert.ok(evidencePath && artifactDir, "Set both evidence and artifact paths");
    const { order, review } = parseJson(readFileSync(evidencePath));
    assert.equal(order.status, "SETTLED");
    assert.equal(review.order_id, order.order_id);

    const files = readdirSync(artifactDir, { withFileTypes: true })
        .filter(entry => entry.isFile())
        .map(entry => ({ name: entry.name, bytes: readFileSync(join(artifactDir, entry.name)) }));

    await t.test("five original files match the on-chain manifest", () => {
        assert.equal(files.length, 5, "Use a directory containing only the five original files");
        assert.equal(review.manifest.length, 5);
        const actual = files.map(file => createHash("sha256").update(file.bytes).digest("hex"));
        const expected = review.manifest.map(item => item.sha256);
        assert.deepEqual(actual.sort(), expected.sort());
    });

    await t.test("sales analysis has four rows and CNY 450.00", () => {
        const candidates = files
            .filter(file => file.name.toLowerCase().endsWith(".json"))
            .map(file => parseJson(file.bytes))
            .filter(value => value && Object.hasOwn(value, "total_fen"));
        assert.equal(candidates.length, 1, "Expected one sales analysis JSON file");
        assert.equal(candidates[0].valid_rows, 4);
        assert.equal(candidates[0].total_fen, 45000);
    });
});