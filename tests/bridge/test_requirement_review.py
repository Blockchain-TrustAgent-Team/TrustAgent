from pathlib import Path
import pytest
from ai.reviewer import audit
from ai.org2_agents.sales import cleaned_csv
from ai.org3_agents.data import canonical, sha256
from ai.org3_agents.model import ModelUnavailable


def delivery():
    original=Path('datasets/sales/sales.csv').read_bytes()
    valid,log=audit.recalculate(original,'sales.csv')
    clean=cleaned_csv(valid)
    change=canonical(log)
    return original,[audit.Artifact('ART-clean','cleaned_table',1,'cleaned.csv',sha256(clean),clean),
                     audit.Artifact('ART-log','change_log',1,'changes.json',sha256(change),change)]


def grade(verdict='PASS',score=95,index=0,ids=None):
    return audit.RequirementGrade(score=score,comment='测试评语',items=[audit.RequirementReview(
        index=index,verdict=verdict,explanation='依据清洗表及变更记录',artifact_ids=ids or ['ART-clean'])]),{'model':'test-only'}


def test_model_reviews_actual_user_requirement_and_receives_objective_evidence(monkeypatch):
    original,files=delivery()
    def review(requirements,deliveries,verified):
        assert requirements==dict(description='销售表清洗',items=['交付去重销售表和变更记录'])
        assert len(deliveries)==2 and all('content' in f for f in deliveries)
        assert verified['problems']=={} and verified['valid_rows']==4
        return grade()
    monkeypatch.setattr(audit,'grade_requirements',review)
    result=audit.inspect(original,'sales.csv',['data_cleaning'],files,
                         {'description':'销售表清洗','requirements':['交付去重销售表和变更记录']})
    assert result['decision']=='APPROVE'
    assert result['requirement_reviews'][0]['requirement']=='交付去重销售表和变更记录'
    assert 'scores' not in result and 'acceptance' not in result


@pytest.mark.parametrize('reply',[grade('UNKNOWN'),grade(index=1),grade(ids=['ART-foreign']),grade('FAIL',95)])
def test_uncertain_incomplete_or_conflicting_model_output_cannot_vote(monkeypatch,reply):
    original,files=delivery()
    monkeypatch.setattr(audit,'grade_requirements',lambda *args:reply)
    with pytest.raises(ModelUnavailable):
        audit.inspect(original,'sales.csv',['data_cleaning'],files,{'description':'清洗','requirements':['去重']})


def test_program_confirmed_error_cannot_be_overruled_by_model(monkeypatch):
    original,files=delivery()
    old=files[0]
    files[0]=audit.Artifact(old.artifact_id,old.kind,old.version,old.filename,old.digest,old.content+b'changed')
    monkeypatch.setattr(audit,'grade_requirements',lambda *args:grade())
    with pytest.raises(ModelUnavailable):
        audit.inspect(original,'sales.csv',['data_cleaning'],files,{'description':'清洗','requirements':['去重']})
    monkeypatch.setattr(audit,'grade_requirements',lambda *args:grade('FAIL',40))
    report=audit.inspect(original,'sales.csv',['data_cleaning'],files,{'description':'清洗','requirements':['去重']})
    assert report['decision']=='REJECT' and 'ART-clean' in report['rejected_artifact_ids']
