"use strict";

const assert = require("node:assert/strict");
const { mkdtemp, rm } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const { test } = require("node:test");

const { RUNTIME_PRINCIPALS } = require("../dist/auth/principal.js");
const { recoverOriginalTransaction } = require("../dist/business/original-recovery.js");
const receiptModule = require("../dist/business/original-receipt.js");
const { confirmCommit } = require("../dist/fabric/commit-status.js");
const { submitFabricTransaction } = require("../dist/fabric/submit.js");
const { TransactionStore } = require("../dist/storage/transaction-store.js");

const principal = RUNTIME_PRINCIPALS.find(actor => actor.actor_id === "USR-001");
const txId = "a".repeat(64);
const request = {
    operation: "CreateOrderAndEscrow",
    idempotency_key: "i9-unknown-escrow",
    payload: {
        order_id: "ORD-I9-UNKNOWN",
        task_id: "TSK-I9-UNKNOWN",
        plan_id: "PLN-I9-UNKNOWN",
        task_revision: 1,
        total_amount: 900
    }
};

function commitUpdate(state) {
    return {
        phase: "COMMIT_STATUS",
        validation_status: state.validation_status,
        validation_code: state.validation_code,
        block_number: state.block_number
    };
}

test("commit timeout keeps the original transaction and later recovers VALID", async (t) => {
    const directory = await mkdtemp(join(tmpdir(), "trustagent-unknown-"));
    t.after(() => rm(directory, { recursive: true, force: true }));

    const store = new TransactionStore(directory, principal);
    await store.initialize();

    const timeout = new Error("injected commit status timeout");
    const getInitialStatus = t.mock.fn(async () => { throw timeout; });
    const sdkSubmit = t.mock.fn(async () => {
        const checkpoint = await store.find(request.operation, request.idempotency_key);
        assert.equal(checkpoint.tx_id, txId);
        assert.equal(checkpoint.phase, "SUBMIT");
        return { getTransactionId: () => txId, getStatus: getInitialStatus };
    });
    const connection = {
        info: { principal },
        getContract: () => ({
            newProposal: (operation, options) => {
                assert.equal(operation, request.operation);
                assert.deepEqual(JSON.parse(options.arguments[0]), request.payload);
                assert.equal(options.arguments[1], request.idempotency_key);
                return {
                    getTransactionId: () => txId,
                    endorse: async () => ({
                        getTransactionId: () => txId,
                        getResult: () => Buffer.from("{}"),
                        submit: sdkSubmit
                    })
                };
            }
        })
    };

    const reserveInput = { ...request, business_id: request.payload.order_id, tx_id: txId };
    let recorded;
    const submission = await submitFabricTransaction(connection, request, async checkpoint => {
        assert.equal(checkpoint.tx_id, txId);
        assert.equal(checkpoint.idempotency_key, request.idempotency_key);
        const reservation = await store.reserve(reserveInput);
        assert.equal(reservation.created, true);
        recorded = await store.update(reservation.record.record_id, txId, {
            ...commitUpdate({ validation_status: "PENDING", validation_code: null, block_number: null }),
            phase: "SUBMIT"
        });
    });

    assert.equal(submission.submission_acknowledged, true);
    assert.equal(submission.state.validation_status, "PENDING");

    const [unknown, repeatedWait] = await Promise.all([
        submission.waitForCommit(), submission.waitForCommit()
    ]);
    assert.equal(unknown.validation_status, "UNKNOWN");
    assert.equal(unknown.tx_id, txId);
    assert.equal(unknown.block_number, null);
    assert.equal(unknown.cause, timeout);
    assert.equal(repeatedWait, unknown);
    assert.equal(getInitialStatus.mock.callCount(), 1);
    await store.update(recorded.record_id, txId, commitUpdate(unknown));

    const reopened = new TransactionStore(directory, principal);
    await reopened.initialize();
    const replay = await reopened.reserve({ ...reserveInput, tx_id: "b".repeat(64) });
    assert.equal(replay.created, false);
    assert.equal(replay.record.tx_id, txId);
    assert.equal(replay.record.validation_status, "UNKNOWN");
    assert.deepEqual((await reopened.listUnresolved()).map(record => record.tx_id), [txId]);

    const expected = { business_id: request.payload.order_id };
    const receipt = { tx_id: txId };
    t.mock.method(receiptModule, "validateOriginalReceipt", (input, raw) => {
        assert.equal(input, expected);
        assert.equal(raw, receipt);
        return receipt;
    });

    const queried = [];
    let status = unknown;
    const lookup = async originalTxId => {
        queried.push(originalTxId);
        return status;
    };

    const unconfirmed = await recoverOriginalTransaction(expected, async () => receipt, lookup);
    assert.equal(unconfirmed.recovery_status, "UNCONFIRMED");
    assert.equal(unconfirmed.original_tx_id, txId);
    assert.equal(unconfirmed.validation_status, "UNKNOWN");
    assert.equal(unconfirmed.automatic_resubmit_allowed, false);

    status = await confirmCommit({
        getTransactionId: () => txId,
        getStatus: async () => ({
            transactionId: txId, blockNumber: 91n, code: 0, successful: true
        })
    });
    const confirmed = await recoverOriginalTransaction(expected, async () => receipt, lookup);
    assert.deepEqual(confirmed, {
        recovery_status: "CONFIRMED",
        business_id: request.payload.order_id,
        original_tx_id: txId,
        validation_status: "VALID",
        block_number: "91",
        automatic_resubmit_allowed: false
    });

    await reopened.update(replay.record.record_id, txId, commitUpdate(status));
    assert.deepEqual(await reopened.listUnresolved(), []);
    const final = await reopened.find(request.operation, request.idempotency_key);
    assert.equal(final.tx_id, txId);
    assert.equal(final.validation_status, "VALID");
    assert.deepEqual(queried, [txId, txId]);
    assert.equal(sdkSubmit.mock.callCount(), 1);
});

test("an unavailable original receipt leaves recovery unconfirmed", async () => {
    const businessId = request.payload.order_id;
    const result = await recoverOriginalTransaction(
        { business_id: businessId },
        async () => { throw new Error("receipt lookup is temporarily unavailable"); },
        async () => { assert.fail("No transaction lookup is possible without a receipt"); }
    );

    assert.deepEqual(result, {
        recovery_status: "UNCONFIRMED",
        business_id: businessId,
        original_tx_id: null,
        validation_status: "UNKNOWN",
        block_number: null,
        automatic_resubmit_allowed: false
    });
});