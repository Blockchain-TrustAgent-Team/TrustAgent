"use strict";

const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { randomUUID } = require("node:crypto");
const { resolve } = require("node:path");
const { setTimeout: delay } = require("node:timers/promises");
const {
    computeArtifactManifestHash,
    computePlanHash,
    computeRequirementsHash,
    hashArtifactBytes
} = require("../../gateway/dist/business/hashes.js");

const root = process.env.TRUSTAGENT_PROJECT_ROOT || resolve(__dirname, "../../..");
const baseUrl = process.env.TRUSTAGENT_GATEWAY_URL || "http://127.0.0.1:3000/api/v1";
const buyer = "USR-001";
const unknownLiveCase = process.argv.includes("--unknown-live");
const buyerV1Case = unknownLiveCase || process.argv.includes("--buyer-v1");
const caseId = unknownLiveCase ? "I9-UNKNOWN-LIVE-V1" : buyerV1Case ? "I9-BUYER-V1" : "I9-NORMAL-V1";
const orderId = "ORD-" + caseId;
const readProjectFile = (path) => readFileSync(resolve(root, path), "utf8");

const match = /^GATEWAY_ACTOR_TOKENS='(.+)'$/.exec(
    readProjectFile("runtime/gateway/config/actors.env").trim()
);
assert.ok(match, "Invalid Gateway actor configuration");

const actors = JSON.parse(match[1]);
const sample = JSON.parse(readProjectFile("docs/examples/plan.json"));

async function request(actor, path, { body, key, allowMissing = false, expectedStatus } = {}) {
    assert.ok(actors[actor], `Missing credential for ${actor}`);

    const headers = {
        Authorization: `Bearer ${actors[actor]}`,
        "X-Request-ID": randomUUID()
    };

    if (key) {
        headers["Content-Type"] = "application/json";
        headers["Idempotency-Key"] = key;
    }

    const response = await fetch(baseUrl + path, {
        method: key ? "POST" : "GET",
        headers,
        body: key ? JSON.stringify(body) : undefined,
        signal: AbortSignal.timeout(key ? 120000 : 15000)
    });
    const result = await response.json();

    if (allowMissing && response.status === 404) {
        return null;
    }

    console.log(JSON.stringify({ path, http_status: response.status, ...result }));
    if (expectedStatus !== undefined) {
        assert.equal(response.status, expectedStatus, `Unexpected HTTP status for ${path}`);
        assert.ok(Number.isInteger(result.code) && result.code !== 0);
        return result;
    }
    assert.ok(
        response.status === 200 || (key && response.status === 202),
        `Unexpected HTTP ${response.status} for ${path}`
    );
    assert.equal(result.code, 0);
    return result.data;
}

async function confirmTransaction(actor, txId) {
    assert.match(txId, /^[a-f0-9]{64}$/);
    const path = `/ledger/transactions/${txId}`;

    for (let attempt = 0; attempt < 20; attempt++) {
        const state = await request(actor, path);
        assert.equal(state.tx_id, txId);

        if (state.validation_status === "VALID") {
            assert.match(String(state.block_number), /^[0-9]+$/);
            return state;
        }

        assert.ok(
            ["PENDING", "UNKNOWN"].includes(state.validation_status),
            `Transaction ${txId} returned ${state.validation_status}`
        );

        if (attempt < 19) {
            await delay(2000);
        }
    }

    throw new Error(`Transaction ${txId} is still unconfirmed. Query it before continuing.`);
}

async function submit(actor, path, body, key) {
    const result = await request(actor, path, { body, key });
    const txId = result.original_receipt
        ? result.original_receipt.original_tx_id
        : result.tx_id;
    return confirmTransaction(actor, txId);
}

async function ensureAgent(item) {
    const provider = item.org_id === "ORG-002" ? "USR-003" : "USR-004";
    const path = `/agents/${item.agent_id}`;
    let agent = await request(provider, path, { allowMissing: true });

    if (agent === null) {
        await submit(provider, "/agents", {
            agent_id: item.agent_id,
            name: item.agent_id,
            capabilities: [item.capability],
            price: item.price
        }, `i9-register-${item.agent_id}`);

        agent = await request(provider, path);
    }

    assert.equal(agent.agent_id, item.agent_id);
    assert.equal(agent.org_id, item.org_id);
    assert.equal(agent.price, item.price);
    assert.equal(agent.status, "AVAILABLE");
    assert.ok(agent.capabilities.includes(item.capability));
}

async function verifySettlement(readWallets) {
    const orderPath = "/orders/" + orderId;
    const reviewId = "REV-" + caseId;
    const reviewPath = "/reviews/" + reviewId;
    const platform = "SVC-PLATFORM";
    const kinds = {
        data_cleaning: ["cleaned_table", "change_log"],
        data_analysis: ["analysis"],
        visualization: ["chart"],
        insight: ["insight"],
        report: ["report"]
    };
    const services = { "ORG-002": "SVC-ORG2", "ORG-003": "SVC-ORG3" };

    let order = await request(buyer, orderPath);
    assert.equal(order.user_id, buyer);
    assert.equal(order.current_round, 1);
    assert.equal(order.total_amount, 900);
    assert.ok(["ESCROWED", "REVIEWING", "SETTLED"].includes(order.status), "Unexpected order state");
    assert.equal(order.escrow_amount, order.status === "SETTLED" ? 0 : 900);
    const before = order.status === "SETTLED" ? null : await readWallets();
    const manifest = [];
    const evidenceTransactions = [];

    for (const item of order.items) {
        const actor = services[item.org_id];
        assert.ok(actor && kinds[item.capability], "Unexpected capability or organization");
        for (const kind of kinds[item.capability]) {
            const artifact_id = (unknownLiveCase ? "ART-I9-UNKNOWN-LIVE-" : buyerV1Case ? "ART-I9-BUYER-" : "ART-I9-NORMAL-") + item.subtask_id + "-" + kind;
            const version = 1;
            const sha256 = hashArtifactBytes(Buffer.from(orderId + "/" + artifact_id + "/1\n", "utf8"));
            const body = {
                order_id: orderId, round: 1, subtask_id: item.subtask_id,
                agent_id: item.agent_id, artifact_id, version, sha256, kind
            };
            const evidencePath = orderPath + "/evidence/" + artifact_id + "/" + version;
            let evidence = await request(actor, evidencePath, { allowMissing: true });
            let tx;
            if (evidence === null) {
                assert.equal(order.status, "ESCROWED", "Missing evidence after the review started");
                tx = await submit(actor, orderPath + "/evidence", body, "i9-evidence-" + artifact_id + "-v1");
                evidence = await request(actor, evidencePath);
            } else {
                tx = await confirmTransaction(actor, evidence.tx_id);
            }
            for (const [field, expected] of Object.entries(body)) {
                assert.equal(evidence[field], expected, "Evidence mismatch: " + artifact_id + "/" + field);
            }
            assert.equal(evidence.tx_id, tx.tx_id);
            evidenceTransactions.push({ artifact_id, tx_id: tx.tx_id, block_number: tx.block_number });
            manifest.push({ artifact_id, version, sha256 });
        }
    }

    assert.equal(manifest.length, 6);
    const artifact_manifest_hash = computeArtifactManifestHash(manifest);
    let review = await request(buyer, reviewPath, { allowMissing: true });
    let start;
    if (review === null) {
        assert.equal(order.status, "ESCROWED", "Expected an existing review for this order");
        start = await submit(platform, orderPath + "/reviews", {
            order_id: orderId, review_id: reviewId, round: 1, manifest, artifact_manifest_hash
        }, unknownLiveCase ? "i9-live-unknown-review-v1" : buyerV1Case ? "i9-buyer-review-v1" : "i9-normal-review-v1");
        review = await request(buyer, reviewPath);
    } else {
        start = await confirmTransaction(platform, review.start_tx_id);
    }

    assert.equal(review.order_id, orderId);
    assert.equal(review.round, 1);
    const policy = review.review_policy ?? "MULTI_V1";
    if (buyerV1Case) {
        assert.equal(review.review_policy, "BUYER_V1", "New order did not start with BUYER_V1; no approval was submitted.");
    }
    const legacy = policy === "MULTI_V1" && process.argv.includes("--legacy-review");
    assert.ok(policy === "BUYER_V1" || legacy, "Unexpected review policy. Approval was not submitted.");
    assert.equal(review.artifact_manifest_hash, artifact_manifest_hash);
    assert.equal(review.start_tx_id, start.tx_id);
    assert.equal(review.authorized_voters.CLIENT.voter_id, buyer);

    const votePath = reviewPath + "/votes";
    const voteBody = { review_id: reviewId, round: 1, artifact_manifest_hash, decision: "APPROVE" };
    const voteKey = unknownLiveCase ? "i9-live-unknown-approve-v1" : buyerV1Case ? "i9-buyer-approve-v1" : "i9-normal-buyer-approve-v1";
    const closingActor = legacy ? "SVC-AI-REVIEWER" : buyer;
    const closingKey = legacy ? "i9-normal-ai-approve-v1" : voteKey;
    const closingBody = legacy ? {
        ...voteBody,
        score: 95,
        report_hash: hashArtifactBytes(Buffer.from(
            "Issue #9 synthetic AI approval: " + artifact_manifest_hash, "utf8"
        ))
    } : voteBody;

    if (legacy) {
        assert.equal(review.authorized_voters.AI_REVIEWER.voter_id, closingActor);
        if (review.status === "OPEN" && review.votes.length === 0) {
            const firstVote = await submit(buyer, votePath, voteBody, voteKey);
            review = await request(buyer, reviewPath);
            assert.equal(review.status, "OPEN");
            assert.equal(review.votes.length, 1);
            assert.equal(review.votes[0].tx_id, firstVote.tx_id);
            assert.deepEqual(await readWallets(), before, "The first vote changed wallet balances");
        }
    }

    let approval;
    if (review.status === "OPEN") {
        assert.equal(review.votes.length, legacy ? 1 : 0);
        if (legacy) {
            assert.equal(review.votes[0].voter_id, buyer);
            assert.equal(review.votes[0].decision, "APPROVE");
        }
        approval = await submit(closingActor, votePath, closingBody, closingKey);
    } else {
        assert.equal(review.status, "APPROVED");
        const lastVote = review.votes.at(-1);
        assert.equal(lastVote?.voter_id, closingActor);
        approval = await confirmTransaction(closingActor, lastVote.tx_id);
    }

    review = await request(buyer, reviewPath);
    order = await request(buyer, orderPath);
    const settlement = await request(buyer, orderPath + "/settlement");
    assert.equal(review.status, "APPROVED");
    assert.deepEqual(review.votes.map(vote => vote.voter_id), legacy ? [buyer, closingActor] : [buyer]);
    assert.ok(review.votes.every(vote => vote.decision === "APPROVE"));
    assert.equal(review.votes.at(-1).tx_id, approval.tx_id);
    assert.equal(order.status, "SETTLED");
    assert.equal(order.escrow_amount, 0);
    assert.equal(order.settlement_tx_id, approval.tx_id);
    assert.equal(settlement.status, "SETTLED");
    assert.equal(settlement.order_id, orderId);
    assert.equal(settlement.review_id, reviewId);
    assert.equal(settlement.total_amount, 900);
    assert.equal(settlement.settlement_tx_id, approval.tx_id);
    assert.deepEqual(settlement.distributions, [
        { org_id: "ORG-002", amount: 300 },
        { org_id: "ORG-003", amount: 600 }
    ]);

    const after = await readWallets();
    if (before !== null) {
        const expected = structuredClone(before);
        expected[buyer].frozen_balance -= 900;
        expected["ORG-002"].available_balance += 300;
        expected["ORG-003"].available_balance += 600;
        assert.deepEqual(after, expected, "Unexpected wallet changes after settlement");
    }

    let replay;
    if (unknownLiveCase) {
        const result = await request(closingActor, votePath, { body: closingBody, key: closingKey });
        const receipt = result.original_receipt;
        assert.equal(receipt?.recovery_status, "CONFIRMED");
        assert.equal(receipt.original_tx_id, approval.tx_id);
        assert.equal(receipt.validation_status, "VALID");
        assert.equal(String(receipt.block_number), String(approval.block_number));
        assert.equal(receipt.automatic_resubmit_allowed, false);
        replay = await confirmTransaction(closingActor, receipt.original_tx_id);
    } else {
        replay = await submit(closingActor, votePath, closingBody, closingKey);
    }
    assert.equal(replay.tx_id, approval.tx_id);
    assert.deepEqual(await readWallets(), after, "Approval replay changed wallet balances");

    console.log(JSON.stringify({
        scenario: buyerV1Case ? "BUYER_V1_VERIFIED" : "SETTLEMENT_VERIFIED",
        order_id: orderId, review_id: reviewId, review_policy: policy,
        vote_roles: review.votes.map(vote => vote.role),
        settlement_id: settlement.settlement_id, tx_id: approval.tx_id,
        block_number: approval.block_number, validation_status: approval.validation_status,
        start_tx_id: start.tx_id, evidence_transactions: evidenceTransactions, before, after,
        replay_tx_id: replay.tx_id
    }));
}

async function verifyFailureRefund(readWallets, template) {
    const refundOrderId = "ORD-I9-FAILURE-V1";
    const orderPath = "/orders/" + refundOrderId;
    const plan = {
        ...template,
        task_id: "TSK-I9-FAILURE-V1",
        plan_id: "PLN-I9-FAILURE-V1"
    };
    const planHash = computePlanHash(plan);
    assert.equal(plan.total_amount, 900);
    const item = plan.items.find(value =>
        value.org_id === "ORG-002" && value.capability === "data_cleaning" && value.dependencies.length === 0
    );
    assert.ok(item, "Missing Org2 cleaning subtask");
    const actor = "SVC-ORG2";

    let order = await request(buyer, orderPath, { allowMissing: true });
    let beforeEscrow = null;
    let escrow;
    if (order === null) {
        beforeEscrow = await readWallets();
        assert.ok(beforeEscrow[buyer].available_balance >= 900, "Insufficient buyer balance");
        escrow = await submit(buyer, "/orders", {
            order_id: refundOrderId, ...plan, plan_hash: planHash
        }, "i9-failure-escrow-v1");
        order = await request(buyer, orderPath);
    } else {
        escrow = await confirmTransaction(buyer, order.escrow_tx_id);
    }

    assert.equal(order.plan_hash, planHash);
    assert.equal(order.user_id, buyer);
    assert.equal(order.current_round, 1);
    assert.equal(order.total_amount, 900);
    assert.equal(order.escrow_tx_id, escrow.tx_id);
    assert.ok(["ESCROWED", "REFUNDED"].includes(order.status), "Unexpected refund test order state");
    const alreadyRefunded = order.status === "REFUNDED";
    assert.equal(order.escrow_amount, alreadyRefunded ? 0 : 900);

    const beforeFailures = await readWallets();
    if (beforeEscrow !== null) {
        const expected = structuredClone(beforeEscrow);
        expected[buyer].available_balance -= 900;
        expected[buyer].frozen_balance += 900;
        assert.deepEqual(beforeFailures, expected, "Unexpected escrow balance change");
    }

    function recordFailure(attempt) {
        return submit(actor, orderPath + "/failure", {
            order_id: refundOrderId,
            round: 1,
            subtask_id: item.subtask_id,
            attempt,
            execution_id: "EXEC-I9-FAILURE-V1-" + attempt,
            error_code: "EXECUTION_FAILED"
        }, "i9-failure-v1-attempt-" + attempt);
    }

    const first = await recordFailure(1);
    const afterFirst = await request(buyer, orderPath);
    assert.equal(afterFirst.status, alreadyRefunded ? "REFUNDED" : "ESCROWED");
    assert.equal(afterFirst.escrow_amount, alreadyRefunded ? 0 : 900);
    assert.deepEqual(await readWallets(), beforeFailures, "Attempt 1 changed wallet balances");

    const second = await recordFailure(2);
    assert.notEqual(first.tx_id, second.tx_id);
    const result = await request(buyer, orderPath);
    assert.equal(result.status, "REFUNDED");
    assert.equal(result.escrow_amount, 0);
    assert.equal(result.refund_reason, "EXECUTION_FAILED");
    assert.equal(result.refund_tx_id, second.tx_id);

    const after = await readWallets();
    const expected = structuredClone(beforeFailures);
    if (!alreadyRefunded) {
        expected[buyer].available_balance += 900;
        expected[buyer].frozen_balance -= 900;
    }
    assert.deepEqual(after, expected, "Unexpected refund balance change");
    if (beforeEscrow !== null) assert.deepEqual(after, beforeEscrow);

    const replayFirst = await recordFailure(1);
    const replaySecond = await recordFailure(2);
    assert.equal(replayFirst.tx_id, first.tx_id);
    assert.equal(replaySecond.tx_id, second.tx_id);
    assert.deepEqual(await readWallets(), after, "Failure replay changed wallet balances");

    console.log(JSON.stringify({
        scenario: "FAILURE_REFUND_VERIFIED",
        order_id: refundOrderId,
        subtask_id: item.subtask_id,
        escrow_tx_id: escrow.tx_id,
        first_failure_tx_id: first.tx_id,
        first_failure_block: first.block_number,
        refund_tx_id: second.tx_id,
        refund_block: second.block_number,
        validation_status: second.validation_status,
        before_escrow: beforeEscrow,
        before_failures: beforeFailures,
        after,
        replay_tx_id: replaySecond.tx_id
    }));
}

async function verifyReviewRefund(readWallets, template) {
    const caseName = buyerV1Case ? "I9-BUYER-RF-V1" : "I9-REVIEW-REFUND-V1";
    const refundOrderId = "ORD-" + caseName;
    const keyPrefix = buyerV1Case ? "i9-buyer-rf" : "i9-rf";
    const orderPath = "/orders/" + refundOrderId;
    const plan = { ...template, task_id: "TSK-" + caseName, plan_id: "PLN-" + caseName };
    const planHash = computePlanHash(plan);
    const kinds = {
        data_cleaning: ["cleaned_table", "change_log"],
        data_analysis: ["analysis"],
        visualization: ["chart"],
        insight: ["insight"],
        report: ["report"]
    };
    const services = { "ORG-002": "SVC-ORG2", "ORG-003": "SVC-ORG3" };

    let order = await request(buyer, orderPath, { allowMissing: true });
    let beforeEscrow = null;
    if (order === null) {
        beforeEscrow = await readWallets();
        assert.ok(beforeEscrow[buyer].available_balance >= 900);
        const escrow = await submit(buyer, "/orders", {
            order_id: refundOrderId, ...plan, plan_hash: planHash
        }, buyerV1Case ? "i9-buyer-rf-escrow-v1" : "i9-review-refund-escrow-v1");
        order = await request(buyer, orderPath);
        assert.equal(order.escrow_tx_id, escrow.tx_id);
    }

    assert.equal(order.user_id, buyer);
    assert.equal(order.plan_hash, planHash);
    assert.equal(order.total_amount, 900);
    assert.ok(["ESCROWED", "REVIEWING", "REVISING", "REFUNDED"].includes(order.status));
    const wasRefunded = order.status === "REFUNDED";
    assert.equal(order.escrow_amount, wasRefunded ? 0 : 900);
    const held = await readWallets();
    if (beforeEscrow !== null) {
        const expected = structuredClone(beforeEscrow);
        expected[buyer].available_balance -= 900;
        expected[buyer].frozen_balance += 900;
        assert.deepEqual(held, expected);
    }

    const slots = order.items.flatMap(item => {
        assert.ok(kinds[item.capability] && services[item.org_id]);
        return kinds[item.capability].map(kind => ({
            item, kind, artifact_id: (buyerV1Case ? "ART-I9-BUYER-RF-" : "ART-I9-RF-") + item.subtask_id + "-" + kind
        }));
    });
    assert.equal(slots.length, 6);
    const report = slots.find(slot => slot.kind === "report");
    assert.ok(report);
    assert.equal(report.item.subtask_id, "SUB-005");

    async function getEvidence(slot, version) {
        const { item, kind, artifact_id } = slot;
        const actor = services[item.org_id];
        const sha256 = hashArtifactBytes(Buffer.from(refundOrderId + "/" + artifact_id + "/" + version + "\n", "utf8"));
        const body = {
            order_id: refundOrderId, round: version, subtask_id: item.subtask_id,
            agent_id: item.agent_id, artifact_id, version, sha256, kind
        };
        const path = orderPath + "/evidence/" + artifact_id + "/" + version;
        let evidence = await request(actor, path, { allowMissing: true });
        if (evidence === null) {
            assert.ok(!wasRefunded, "Expected evidence on the refunded order");
            const tx = await submit(actor, orderPath + "/evidence", body, keyPrefix + "-evidence-" + artifact_id + "-v" + version);
            evidence = await request(actor, path);
            assert.equal(evidence.tx_id, tx.tx_id);
        } else {
            await confirmTransaction(actor, evidence.tx_id);
        }
        for (const [field, expected] of Object.entries(body)) {
            assert.equal(evidence[field], expected, "Evidence mismatch: " + artifact_id + "/" + field);
        }
        return { artifact_id, version, sha256 };
    }

    async function rejectRound(round, manifest) {
        const reviewId = (buyerV1Case ? "REV-I9-BUYER-RF-R" : "REV-I9-REFUND-R") + round;
        const reviewPath = "/reviews/" + reviewId;
        const votePath = reviewPath + "/votes";
        const hash = computeArtifactManifestHash(manifest);
        let review = await request(buyer, reviewPath, { allowMissing: true });
        if (review === null) {
            assert.ok(!wasRefunded, "Expected an existing review on the refunded order");
            const started = await submit("SVC-PLATFORM", orderPath + "/reviews", {
                order_id: refundOrderId, review_id: reviewId, round, manifest, artifact_manifest_hash: hash
            }, keyPrefix + "-start-r" + round);
            review = await request(buyer, reviewPath);
            assert.equal(review.start_tx_id, started.tx_id);
        }
        assert.equal(review.order_id, refundOrderId);
        assert.equal(review.round, round);
        assert.equal(review.artifact_manifest_hash, hash);
        const policy = review.review_policy ?? "MULTI_V1";
        if (buyerV1Case) {
            assert.equal(review.review_policy, "BUYER_V1", "Expected BUYER_V1 for the new refund order.");
        }
        assert.ok(["MULTI_V1", "BUYER_V1"].includes(policy), "Unexpected on-chain review policy");

        const body = {
            review_id: reviewId, round, artifact_manifest_hash: hash,
            decision: "REJECT", rejected_artifact_ids: [report.artifact_id]
        };
        if (buyerV1Case && round === 2) {
            const stale = await request(buyer, votePath, {
                body: { ...body, round: 1 },
                key: keyPrefix + "-stale-r1",
                expectedStatus: 409
            });
            assert.equal(stale.data?.tx_id ?? null, null, "Stale vote returned a transaction ID");
            const afterStale = await request(buyer, reviewPath);
            assert.equal(afterStale.status, review.status);
            assert.deepEqual(afterStale.votes, review.votes);
            assert.deepEqual(await readWallets(), held, "Stale vote changed wallet balances");
        }
        const buyerKey = keyPrefix + "-r" + round + "-buyer";
        const previousBuyer = review.votes.find(vote => vote.voter_id === buyer);
        const buyerTx = previousBuyer
            ? await confirmTransaction(buyer, previousBuyer.tx_id)
            : await submit(buyer, votePath, body, buyerKey);

        let finalActor = buyer;
        let finalBody = body;
        let finalKey = buyerKey;
        let finalTx = buyerTx;

        if (policy === "MULTI_V1" || round === 2) {
            const multi = policy === "MULTI_V1";
            finalActor = multi ? "SVC-AI-REVIEWER" : "USR-005";
            finalKey = keyPrefix + "-r" + round + (multi ? "-ai" : "-supervisor");
            if (multi) {
                finalBody = {
                    ...body, score: 25,
                    report_hash: hashArtifactBytes(Buffer.from("Issue #9 synthetic rejection: " + hash, "utf8"))
                };
            }
            review = await request(buyer, reviewPath);
            const previousFinal = review.votes.find(vote => vote.voter_id === finalActor);
            if (previousFinal) {
                finalTx = await confirmTransaction(finalActor, previousFinal.tx_id);
            } else {
                assert.equal(review.status, multi ? "OPEN" : "DISPUTED");
                const waiting = await request(buyer, orderPath);
                assert.equal(waiting.status, "REVIEWING");
                assert.equal(waiting.escrow_amount, 900);
                assert.deepEqual(await readWallets(), held, "A non-final vote changed wallet balances");
                finalTx = await submit(finalActor, votePath, finalBody, finalKey);
            }
        }

        review = await request(buyer, reviewPath);
        assert.equal(review.status, "REJECTED");
        const voters = finalActor === buyer ? [buyer] : [buyer, finalActor];
        assert.deepEqual(review.votes.map(vote => vote.voter_id), voters);
        assert.ok(review.votes.every(vote => vote.decision === "REJECT"));
        assert.equal(review.votes.at(-1).tx_id, finalTx.tx_id);
        return {
            reviewId, policy, finalTx, finalActor, voteRoles: review.votes.map(vote => vote.role),
            replay: () => submit(finalActor, votePath, finalBody, finalKey)
        };
    }

    const manifest1 = [];
    for (const slot of slots) manifest1.push(await getEvidence(slot, 1));
    const first = await rejectRound(1, manifest1);
    const afterRound1 = await request(buyer, orderPath);
    assert.equal(afterRound1.current_round, 2);
    assert.deepEqual(afterRound1.redo_subtask_ids, [report.item.subtask_id]);
    assert.ok(["REVISING", "REVIEWING", "REFUNDED"].includes(afterRound1.status));
    assert.equal(afterRound1.escrow_amount, wasRefunded ? 0 : 900);
    assert.deepEqual(await readWallets(), held, "Round 1 rejection changed wallet balances");

    const reportV2 = await getEvidence(report, 2);
    const manifest2 = manifest1.map(entry => entry.artifact_id === report.artifact_id ? reportV2 : entry);
    const second = await rejectRound(2, manifest2);

    const result = await request(buyer, orderPath);
    assert.equal(result.status, "REFUNDED");
    assert.equal(result.escrow_amount, 0);
    assert.equal(result.refund_reason, "REVIEW_REJECTED");
    assert.equal(result.refund_tx_id, second.finalTx.tx_id);
    const after = await readWallets();
    const expected = structuredClone(held);
    if (!wasRefunded) {
        expected[buyer].available_balance += 900;
        expected[buyer].frozen_balance -= 900;
    }
    assert.deepEqual(after, expected);
    if (beforeEscrow !== null) assert.deepEqual(after, beforeEscrow);

    const oldRoundReplay = await first.replay();
    const refundReplay = await second.replay();
    assert.equal(oldRoundReplay.tx_id, first.finalTx.tx_id);
    assert.equal(refundReplay.tx_id, second.finalTx.tx_id);
    assert.deepEqual(await readWallets(), after, "Vote replay changed wallet balances");

    console.log(JSON.stringify({
        scenario: buyerV1Case ? "BUYER_V1_REFUND_VERIFIED" : "REVIEW_REFUND_VERIFIED", order_id: refundOrderId,
        round1_review_id: first.reviewId, round2_review_id: second.reviewId,
        round1_policy: first.policy, round2_policy: second.policy, refund_signer: second.finalActor, round2_vote_roles: second.voteRoles, stale_round_rejected: buyerV1Case,
        round1_rejection_tx_id: first.finalTx.tx_id, redone_artifact_id: reportV2.artifact_id,
        redone_version: reportV2.version, refund_tx_id: second.finalTx.tx_id,
        refund_block: second.finalTx.block_number, validation_status: second.finalTx.validation_status,
        before_escrow: beforeEscrow, before_review: held, after,
        old_round_replay_tx_id: oldRoundReplay.tx_id, replay_tx_id: refundReplay.tx_id
    }));
}

async function main() {
    const items = sample.subtasks.map((item, index) => ({
        subtask_id: item.subtask_id,
        agent_id: `AGT-I9-${index + 1}`,
        org_id: item.org_id,
        capability: item.capability,
        price: item.price,
        dependencies: item.dependencies
    }));
    assert.equal(items.reduce((sum, item) => sum + item.price, 0), 900);

    const plan = {
        task_id: "TSK-" + caseId,
        task_revision: 1,
        plan_id: "PLN-" + caseId,
        requirements_hash: computeRequirementsHash({
            description: "Issue 9 integration fixture",
            requirements: items.map(item => item.capability)
        }),
        input_hashes: [
            hashArtifactBytes(Buffer.from("region,sales\nNorth,100\n"))
        ],
        items,
        total_amount: 900
    };

    const planHash = computePlanHash(plan);
    const orderPath = `/orders/${orderId}`;
    const key = unknownLiveCase ? "i9-live-unknown-escrow-v1" : buyerV1Case ? "i9-buyer-escrow-v1" : "i9-normal-escrow-v1";
    const body = { order_id: orderId, ...plan, plan_hash: planHash };
    const walletActors = [
        [buyer, buyer],
        ["USR-002", "USR-002"],
        ["USR-003", "ORG-002"],
        ["USR-004", "ORG-003"]
    ];

    async function readWallets() {
        const entries = await Promise.all(walletActors.map(async ([actor, walletId]) => {
            const wallet = await request(actor, `/wallets/${walletId}`);
            assert.equal(wallet.wallet_id, walletId);
            return [walletId, {
                available_balance: wallet.available_balance,
                frozen_balance: wallet.frozen_balance
            }];
        }));
        return Object.fromEntries(entries);
    }

    if (process.argv[2] === "--review-refund") {
        await verifyReviewRefund(readWallets, plan);
        return;
    }

    if (process.argv[2] === "--failure-refund") {
        await verifyFailureRefund(readWallets, plan);
        return;
    }

    if (process.argv[2] === "--settle") {
        await verifySettlement(readWallets);
        return;
    }

    let order = await request(buyer, orderPath, { allowMissing: true });
    if (buyerV1Case && order && ["REVIEWING", "SETTLED"].includes(order.status)) {
        await verifySettlement(readWallets);
        return;
    }
    let before = null;
    let escrow;
    if (order === null) {
        for (const item of items) {
            await ensureAgent(item);
        }
        before = await readWallets();
        assert.ok(before[buyer].available_balance >= plan.total_amount, "Insufficient buyer balance");
        escrow = await submit(buyer, "/orders", body, key);
        order = await request(buyer, orderPath);
    } else {
        escrow = await confirmTransaction(buyer, order.escrow_tx_id);
    }

    assert.equal(order.order_id, orderId);
    assert.equal(order.user_id, buyer);
    assert.equal(order.plan_hash, planHash);
    assert.equal(order.status, "ESCROWED");
    assert.equal(order.escrow_amount, plan.total_amount);
    assert.equal(order.escrow_tx_id, escrow.tx_id);

    const after = await readWallets();
    if (before !== null) {
        for (const [, walletId] of walletActors) {
            const expected = walletId === buyer ? {
                available_balance: before[buyer].available_balance - plan.total_amount,
                frozen_balance: before[buyer].frozen_balance + plan.total_amount
            } : before[walletId];
            assert.deepEqual(after[walletId], expected, `Unexpected balance change for ${walletId}`);
        }
    }

    const replay = await submit(buyer, "/orders", body, key);
    assert.equal(replay.tx_id, escrow.tx_id, "Replay must refer to the original escrow transaction");
    assert.deepEqual(await readWallets(), after, "Replay must preserve all wallet balances");

    console.log(JSON.stringify({
        scenario: "ESCROW_VERIFIED",
        order_id: orderId,
        tx_id: escrow.tx_id,
        block_number: escrow.block_number,
        validation_status: escrow.validation_status,
        before,
        after,
        replay_tx_id: replay.tx_id
    }));

    if (buyerV1Case) await verifySettlement(readWallets);
}

main().catch(error => {
    console.error(error.message);
    process.exitCode = 1;
});