const {test}=require('node:test');
const assert=require('node:assert/strict');
const {normalizeReviewResponse}=require('../dist/business/review-response');
const {computeArtifactManifestHash}=require('../dist/business/hashes');
const manifest=[{artifact_id:'ART-1',version:1,sha256:'a'.repeat(64)}];
const review={review_id:'REV-1',order_id:'ORD-1',round:1,status:'OPEN',manifest,
    artifact_manifest_hash:computeArtifactManifestHash(manifest),start_tx_id:'b'.repeat(64)};
const ai={round:1,role:'AI_REVIEWER',voter_id:'SVC-AI-REVIEWER',decision:'APPROVE',
    tx_id:'c'.repeat(64),score:95,report_hash:'d'.repeat(64)};
test('preserves an empty on-chain vote list',()=>{
    assert.deepEqual(normalizeReviewResponse('REV-1',{...review,votes:[]}).votes,[]);
});

test('preserves buyer review policy and rejects unknown policies',()=>{
    assert.equal(normalizeReviewResponse('REV-1',{...review,review_policy:'BUYER_V1',votes:[]}).review_policy,'BUYER_V1');
    assert.throws(()=>normalizeReviewResponse('REV-1',{...review,review_policy:'untrusted-rule',votes:[]}));
});
test('preserves AI report hash and buyer vote fields',()=>{
    const buyer={round:1,role:'CLIENT',voter_id:'USR-001',decision:'APPROVE',tx_id:'e'.repeat(64),comment:''};
    assert.deepEqual(normalizeReviewResponse('REV-1',{...review,votes:[ai,buyer]}).votes,[ai,buyer]);
});
test('rejects invalid vote lists and identities',()=>{
    for(const votes of [null,[{...ai,round:2}],[ai,ai],[{...ai,tx_id:'invalid'}],[{...ai,report_hash:'invalid'}]]){
        assert.throws(()=>normalizeReviewResponse('REV-1',{...review,votes}));
    }
});
