"""Read-only relevance projection, historical compatibility and evidence integrity."""
from copy import deepcopy
from pathlib import Path
import json
import pytest
from app.services.training_business import business_view, BASIS

@pytest.fixture
def case():
    data=json.loads((Path(__file__).parents[1]/'fixtures/training_intelligence_success.json').read_text())
    return data['analysis'],data['transcript']['training_report'],data['transcript']


def test_historical_projection_does_not_modify_internal_records(case):
    a,r,t=case;original=deepcopy(case)
    business_view(a,r,t)
    assert case==original


def test_wrong_person_has_no_irrelevant_components_but_keeps_privacy_violation(case):
    a,r,t=case;a['outcome']='wrong_person';a['identity_status']='wrong_person'
    r['invitation_status']='unknown'
    for c in r['components']:c['status']='uncertain'
    got=business_view(a,r,t)
    assert got['invitation_issues']==[]
    agent=next((i,x) for i,x in enumerate(t['turns']) if x['role']=='assistant')
    a['intelligence']['critical_violations']=[{'kind':'wrong_person_invitation','quote':agent[1]['text'],'turn_index':agent[0]}]
    got=business_view(a,r,t)
    assert len(got['material_issues'])==1
    assert got['follow_up']==[]  # No backend-authored advisory prose.


def test_fabricated_and_wrong_speaker_quotes_never_render(case):
    a,r,t=case
    a['intelligence']['statements']=[{'quote':'invented','turn_index':0,'english_meaning':'fake'}, {'quote':t['turns'][0]['text'],'turn_index':0,'english_meaning':'fake'}]
    # Force the indexed source role to assistant; caller claims must fail.
    t['turns'][0]['role']='assistant'
    assert business_view(a,r,t)['important_statements']==[]


def test_business_basis_conflict_does_not_publish_generated_narrative(case):
    a,r,t=case
    a['intelligence']['business']={'version':'business-1','summary':'Unsupported attendance confirmed.','basis':{'outcome':'wrong_person'},'answers':[],'follow_up':[]}
    got=business_view(a,r,t)
    assert got['historical']
    assert 'Unsupported' not in got['summary']


def test_empty_optional_sections_and_routine_quotes_remain_empty(case):
    a,r,t=case
    a['intelligence']['questions']=[];a['intelligence']['statements']=[];a['intelligence']['critical_violations']=[]
    assert not business_view(a,r,t)['questions']
    assert not business_view(a,r,t)['follow_up']


def test_only_missing_or_uncertain_components_relevant_to_partial_invitation(case):
    a,r,t=case
    a.update(identity_status='confirmed',permission_status='granted',orientation_attendance='yes')
    r['invitation_status']='partial'
    for c in r['components']:c['status']='correct'
    r['components'][0]['status']='missing';r['components'][1]['status']='uncertain'
    got=business_view(a,r,t)
    assert [c['status'] for c in got['invitation_issues']]==['missing','uncertain']


def test_valid_business_answers_preserve_original_quotes_and_do_not_duplicate(case):
    a,r,t=case
    questions=a['intelligence']['questions']
    a['intelligence']['business']={'version':'business-1','basis':{k:a[k] for k in BASIS},'summary':'The training invitation was delivered.','answers':[{'question_id':q['id'],'summary':'The agent confirmed that the training is free.','status':q['status']} for q in questions],'follow_up':[]}
    got=business_view(a,r,t)
    assert got['summary']=='The training invitation was delivered.'
    assert [q['quote'] for q in got['questions']]==[q['quote'] for q in questions]


def test_ai_authored_prose_is_returned_verbatim_without_fallback_recommendations(case):
    a,r,t=case
    a['intelligence']['business']={'version':'business-2','basis':{k:a[k] for k in BASIS},'summary':'The recipient received the training invitation.','answers':[], 'findings':[], 'follow_up':[]}
    got=business_view(a,r,t)
    assert got['summary']=='The recipient received the training invitation.'
    assert got['findings']==[] and got['follow_up']==[]
    assert got['requires_ai_report'] is False


def test_report_without_ai_origin_is_not_presented_as_ai_summary(case):
    a,r,t=case
    a['intelligence'].pop('business',None)
    a['intelligence']['short_summary']='Backend-generated narrative.'
    got=business_view(a,r,t)
    assert not got['summary']
    assert got['requires_ai_report']
