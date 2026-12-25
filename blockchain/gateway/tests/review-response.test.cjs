
"use strict";

const assert = require("node:assert/strict");
const { test } = require("node:test");

const {
    normalizeReviewResponse,
} = require("../dist/business/review-response.js");

const {
    computeArtifactManifestHash,
} = require("../dist/business/hashes.js");

function fixture() {
    const manifest = [
        {
            artifact_id: "ART-001",
            version: 1,
            sha256: "a".repeat(64),
        },
    ];

    return {
        review_id: "REV-001",
        order_id: "ORD-001",
        round: 1,
        status: "OPEN",
        manifest,
        artifact_manifest_hash:
            computeArtifactManifestHash(manifest),
        start_tx_id: "c".repeat(64),
        authorized_voters: {
            CLIENT: {
                voter_id: "USR-001",
                owner_msp: "Org1MSP",
            },
            AI_REVIEWER: {
                voter_id: "SVC-AI-REVIEWER",
                owner_msp: "Org4MSP",
            },
            SUPERVISOR: {
                voter_id: "USR-005",
                owner_msp: "Org4MSP",
            },
        },
        votes: [
            {
                round: 1,
                role: "CLIENT",
                voter_id: "USR-001",
                decision: "APPROVE",
                tx_id: "b".repeat(64),
            },
        ],
    };
}

function normalize(review) {
    return normalizeReviewResponse(review.review_id, review);
}

function aiVote() {
    return {
        round: 1,
        role: "AI_REVIEWER",
        voter_id: "SVC-AI-REVIEWER",
        decision: "REJECT",
        tx_id: "d".repeat(64),
        comment: "",
        score: 0,
        report_hash: "e".repeat(64),
        rejected_artifact_ids: ["ART-001"],
    };
}

test("完整验收响应应保留授权投票人及投票记录", () => {
    const review = fixture();
    const result = normalize(review);

    assert.deepEqual(result.authorized_voters, review.authorized_voters);
    assert.deepEqual(result.votes, review.votes);
    assert.equal(result.start_tx_id, review.start_tx_id);
});

test("新开启验收允许真实空投票数组", () => {
    const review = fixture();
    review.votes = [];

    const result = normalize(review);

    assert.deepEqual(result.votes, []);
    assert.deepEqual(result.authorized_voters, review.authorized_voters);
});

test("保留 AI 分数、报告摘要、反对清单和末票交易号，不改变顺序", () => {
    const review = fixture();
    review.status = "APPROVED";

    review.votes.push(aiVote(), {
        round: 1,
        role: "SUPERVISOR",
        voter_id: "USR-005",
        decision: "APPROVE",
        tx_id: "f".repeat(64),
    });

    const result = normalize(review);

    assert.deepEqual(result.votes, review.votes);
    assert.equal(result.status, "APPROVED");
    assert.equal(result.start_tx_id, review.start_tx_id);
});

test("缺失关键字段不能冒充完整验收", () => {
    for (const key of ["authorized_voters", "votes", "manifest"]) {
        const review = fixture();
        delete review[key];

        assert.throws(
            () => normalize(review),
            { status: 503 },
            key
        );
    }
});

test("拒绝不匹配的 MSP、投票者及轮次、重复票与错误交易号", () => {
    const mutations = [
        r => { r.authorized_voters.CLIENT.owner_msp = "Org4MSP"; },
        r => { delete r.authorized_voters.SUPERVISOR; },
        r => { r.votes[0].voter_id = "USR-002"; },
        r => { r.votes[0].round = 2; },
        r => { r.votes[0].role = "PROVIDER"; },
        r => { r.votes.push({ ...r.votes[0] }); },
        r => { r.votes[0].tx_id = "invalid"; },
        r => { r.votes[0].decision = "UNKNOWN"; },
        r => { r.votes[0].score = 50; },
        r => { r.votes[0].rejected_artifact_ids = ["ART-001"]; },
    ];

    mutations.forEach((mutate, index) => {
        const review = fixture();
        mutate(review);

        assert.throws(
            () => normalize(review),
            { status: 503 },
            String(index)
        );
    });
});

test("拒绝 AI 票缺少必要字段、分数越界及无效拒绝项", () => {
    const mutations = [
        v => { delete v.score; },
        v => { delete v.report_hash; },
        v => { v.score = 101; },
        v => { v.score = -1; },
        v => { v.report_hash = "invalid"; },
        v => { v.rejected_artifact_ids = ["ART-UNKNOWN"]; },
        v => { v.rejected_artifact_ids = ["ART-001", "ART-001"]; },
    ];

    mutations.forEach((mutate, index) => {
        const review = fixture();
        const vote = aiVote();

        mutate(vote);
        review.votes.push(vote);

        assert.throws(
            () => normalize(review),
            { status: 503 },
            String(index)
        );
    });
});

test("keeps supported on-chain review policies", () => {
    for (const policy of ["BUYER_V1", "MULTI_V1"]) {
        const review = { ...fixture(), review_policy: policy, votes: [] };
        const result = normalize(review);
        assert.equal(result.review_policy, policy);
        assert.deepEqual(result.votes, []);
    }
});

test("rejects unrecognized review policies", () => {
    const review = { ...fixture(), review_policy: "untrusted-rule" };
    assert.throws(() => normalize(review), { status: 503 });
});

test("keeps the AI and buyer votes in ledger order", () => {
    const review = fixture();
    review.votes = [aiVote(), { ...review.votes[0], comment: "" }];
    assert.deepEqual(normalize(review).votes, review.votes);
});
