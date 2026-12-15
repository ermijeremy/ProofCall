"""Replay actual Gemini outputs over synthetic evidence through persistence/API."""
from pathlib import Path
import json
import pytest
from app.services import training_intelligence as reports
from tests.integration.test_training_intelligence import ready, setup, AUTH, BASE  # noqa: F401

CASES=json.loads((Path(__file__).parents[1]/'fixtures/training_business_generated.json').read_text())
CASES += json.loads((Path(__file__).parents[1]/'fixtures/training_business_generated_v2.json').read_text())
pytestmark=pytest.mark.integration

@pytest.mark.parametrize('data',CASES,ids=[c['analysis']['intelligence']['business']['version']+'-'+c['name'] for c in CASES])
def test_generated_reports_survive_validation_and_storage(setup,db,data):
    call=ready(setup,db,data)
    before=reports.overview(db,call.campaign_id)
    detail=reports.detail(db,call.campaign_id,call.request_id)
    business=detail['business']
    assert not business['historical']
    assert business['summary']==data['analysis']['intelligence']['business']['summary']
    if data['name']=='wrong_person':
        assert not business['questions'] and not business['invitation_issues'] and not business['follow_up']
    if data['name']=='wrong_person_privacy_violation':
        assert any(v['kind']=='wrong_person_invitation' for v in business['material_issues'])
    if data['name']=='partial_invitation':
        assert {c['part'] for c in business['invitation_issues']}=={'start_time','room'}
    if data['name']=='unresolved_question':
        assert business['questions'][0]['quote']=='ከስልጠናው በኋላ ስራ ይኖራል?'
        if data['analysis']['intelligence']['business']['version']=='business-2':
            assert any('employment' in f.lower() for f in business['findings'])
    assert reports.overview(db,call.campaign_id)==before
    assert setup[1].executions==setup[1].submissions==0
