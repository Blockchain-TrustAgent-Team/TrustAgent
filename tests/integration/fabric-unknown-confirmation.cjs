"use strict";

const submitModule = require("/app/dist/fabric/submit.js");
const { confirmCommit } = require("/app/dist/fabric/commit-status.js");
const { TransactionStore } = require("/app/dist/storage/transaction-store.js");

const submit = submitModule.submitFabricTransaction;
const update = TransactionStore.prototype.update;
let voteTxId;
let loggedUnknown = false;

submitModule.submitFabricTransaction = async function (connection, request, beforeSubmit) {
    const targeted =
        request.operation === "SubmitVote" &&
        request.payload.review_id === "REV-I9-UNKNOWN-LIVE-V1" &&
        request.idempotency_key === "i9-live-unknown-approve-v1";

    if (!targeted) return submit(connection, request, beforeSubmit);

    console.log("I9_TARGET_VOTE_SUBMIT");
    const submission = await submit(connection, request, beforeSubmit);
    if (!submission.submission_acknowledged) return submission;

    voteTxId = submission.tx_id;
    return Object.freeze({
        ...submission,
        waitForCommit: () => confirmCommit({
            getTransactionId: () => submission.tx_id,
            getStatus: async () => {
                throw new Error("Issue 9 test: first commit confirmation unavailable");
            }
        })
    });
};

TransactionStore.prototype.update = async function (recordId, txId, state) {
    const record = await update.call(this, recordId, txId, state);
    if (txId === voteTxId && record.validation_status === "UNKNOWN" && !loggedUnknown) {
        loggedUnknown = true;
        console.log(`I9_UNKNOWN_SAVED ${txId}`);
    }
    return record;
};