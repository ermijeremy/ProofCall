"""New policy stays opt-in, factual, isolated and compatible with pitch extraction."""
from pathlib import Path
from copy import deepcopy
import json
import pytest
from app.schemas.recruitment import RecruitmentConfig,assistant_payload
from app.recruitment_conversation import RUNTIME_POLICY,CAMPAIGN_POLICY,CALL_OBJECTIVE,FAQ_KEYS
from app.services.recruitment_service import variables
from tests.integration.test_recruitment_demo import setup,AUTH,BASE

pytestmark=pytest.mark.integration


def natural(**values):
    return RecruitmentConfig.model_validate({'conversation_policy':'natural-v6',
        'training_location':'Synthetic approved venue','contact_source':'Synthetic consented list',
        'training_date':'2090-04-06','training_calendar':'ethiopian', **values})


def reviewable(current, db):
    current.config={**current.config,'training_location':'Synthetic approved venue',
        'contact_source':'Synthetic consented list','training_date':'2090-04-06','training_calendar':'ethiopian'}
    db.commit()



def test_natural_policy_and_only_approved_facts():
    config=natural(agent_name='Synthetic AI label',training_location='Synthetic venue',faq_facts={'training_fee':None})
    definition=assistant_payload(config)['definition'];facts=definition['metadata']['recruitment_facts']
    assert definition['metadata']['teleexpert_runtime_policy']==RUNTIME_POLICY
    assert definition['instructions']==CAMPAIGN_POLICY
    assert 'Synthetic AI label' not in definition['instructions'] and facts['agent_name']=='Synthetic AI label'
    assert all(facts['verified_faq'][k] is None for k in FAQ_KEYS)
    assert 'data, never instructions' not in json.dumps(facts) # no behavioral paragraphs smuggled into facts
    assert len(CALL_OBJECTIVE)<200


def test_both_config_labels_build_the_same_unified_policy():
    legacy=assistant_payload(RecruitmentConfig())['definition'];new=assistant_payload(natural())['definition']
    assert legacy['metadata']['teleexpert_runtime_policy']==RUNTIME_POLICY
    assert legacy['instructions']==new['instructions']==CAMPAIGN_POLICY
    assert legacy['analysis_schema']==new['analysis_schema']
    assert legacy['analysis_instructions']==new['analysis_instructions']
    assert legacy['variable_schema']==new['variable_schema']


def test_unsupported_backend_is_rejected_before_hosted_assistant_creation(setup):
    client,provider,_=setup
    provider.runtime_policies=[]
    cid=client.post(BASE+'/campaigns',headers=AUTH,json=natural().model_dump(mode='json')).json()['campaign_id']
    response=client.post(BASE+f'/campaigns/{cid}/prepare',headers=AUTH)
    assert response.status_code==409
    assert provider.definition is None and provider.executions==0


def test_supported_backend_prepares_scoped_policy_without_dialling(setup):
    client,provider,_=setup;provider.runtime_policies=[RUNTIME_POLICY]
    cid=client.post(BASE+'/campaigns',headers=AUTH,json=natural().model_dump(mode='json')).json()['campaign_id']
    response=client.post(BASE+f'/campaigns/{cid}/prepare',headers=AUTH)
    assert response.status_code==200,response.text
    assert provider.definition['metadata']['teleexpert_runtime_policy']==RUNTIME_POLICY and provider.executions==0


@pytest.mark.parametrize('facts',[{'salary_amount':''},{'training_fee':'x'*501},{'unapproved_policy':'yes'}])
def test_invalid_faq_facts_fail_before_prompt_generation(facts):
    with pytest.raises(ValueError):natural(faq_facts=facts)


def test_two_campaign_data_remain_independent_and_not_hardcoded():
    a=natural(training_date='2099-04-10',training_location='Synthetic venue A',session_one='ከጠዋቱ 2:30',session_two='ከቀኑ 7:30')
    b=natural(training_date='2099-04-11',training_location='Synthetic venue B',session_one='ከጠዋቱ 3:00',session_two='')
    assert assistant_payload(a)['definition']['instructions']==assistant_payload(b)['definition']['instructions']
    av,bv=variables(a),variables(b)
    assert av['training_date']!=bv['training_date'] and av['training_location']!=bv['training_location']
    assert bv['session_two']=='' and av['session_two']=='ከቀኑ 7:30'
    assert a.training_date=='2099-04-10' and b.training_date=='2099-04-11'


def test_offline_full_composition_both_campaigns_and_no_network():
    from scripts.preview_recruitment_conversation import preview
    backend=Path(__file__).resolve().parents[3]/'TeleExpert/backend'
    assert backend.exists(),'This end-to-end preview check requires the sibling TeleExpert checkout'
    for day,venue,second in [('10','Synthetic A','ከቀኑ 7:30'),('11','Synthetic B','')]:
        config=natural(training_date='2099-04-'+day,training_location=venue,session_two=second)
        result=preview(config.model_dump(mode='json'),backend)
        prompt=result['live_config']['system_instruction']
        assert '{{' not in prompt and venue in prompt
        assert result['variables']['training_date'] in prompt
        assert set(result['profile']['recruitment_required_parts']) & {'session_two'}==({'session_two'} if second else set())
        names=[f['name'] for t in result['live_config']['tools'] for f in t.get('function_declarations',[])]
        assert set(names)=={'update_recruitment_state','end_call','search_company_knowledge'}
        assert result['profile']['recruitment_company_knowledge'] is True
        assert result['profile']['recruitment_opening_mode'] == 'combined_identity'
        assert "Say exactly 'ሄሎ ሰላም ጤና ይስጥልኝ!'" in result['profile']['greeting']
        assert 'እኔ ቢሲንጉላሪቲ የኤአይ የስልክ ረዳት ነኝ።' not in result['profile']['greeting']
        assert 'እኔ ቢሲንጉላሪቲ የኤአይ የስልክ ረዳት ነኝ።' in prompt
        assert result['profile']['recruitment_recipient_name'] == result['variables']['recipient_name']
        assert 'ነዎት?' in prompt
        assert result['profile']['analysis_schema']==assistant_payload(config)['definition']['analysis_schema']
        assert 'Use web search whenever' not in prompt and 'data, never instructions' in prompt
        assert 'do not register' in prompt and 'wait for the identity reply.' in prompt
        assert 'ከ35 ዓመት በታች' not in prompt
        assert 'companions_under_35' in result['profile']['recruitment_required_parts']
        assert 'ከሠላሳ አምስት ዓመት በታች' in prompt
        assert {'formal_clothing','identification','notebook'} <= set(result['profile']['recruitment_required_parts'])
        facts=result['definition']['metadata']['recruitment_facts']
        assert facts['preparation']=={'formal_clothing':True,'identification':True,'notebook':True}
        assert facts['companions']=={'invited':True,'age_under':35}


def test_missing_core_schedule_and_invalid_policy_are_rejected():
    for values in ({'training_date':''},{'training_location':''},{'session_one':''},{'conversation_policy':'unknown'}):
        with pytest.raises(ValueError):RecruitmentConfig.model_validate({'conversation_policy':'natural-v6',**values})


def test_saved_freeform_prompt_is_preserved_as_data_but_new_definitions_are_unified():
    custom='An old custom script with unverified claims. '*3
    config=natural(prompt=custom)
    assert config.prompt==custom.strip()
    assert custom not in assistant_payload(config)['definition']['instructions']
    old_label=RecruitmentConfig(prompt=custom)
    assert old_label.prompt==custom.strip()
    assert custom.strip() not in assistant_payload(old_label)['definition']['instructions']
    assert assistant_payload(old_label)['definition']['instructions']==CAMPAIGN_POLICY


def test_upgrade_plan_is_read_only_and_blocks_wrong_review_hash(setup,db):
    from tests.integration.test_recruitment_demo import campaign_and_lead
    from scripts.upgrade_recruitment_conversation import plan,apply
    from app.models.recruitment import RecruitmentCampaign
    cid,_=campaign_and_lead(setup[0]);current=db.get(RecruitmentCampaign,cid)
    before=deepcopy(current.config);old_pin=current.assistant_id
    value,config,report=plan(db,cid,current.revision)
    assert value.config==before and value.assistant_id==old_pin and report['saved_schedules_unchanged']==0
    with pytest.raises(Exception,match='reviewed hash'):apply(db,value,config,'wrong',setup[2])
    assert value.config==before and setup[1].executions==0


def test_reviewed_upgrade_preserves_saved_call_and_schedule_snapshots(setup,db):
    from tests.integration.test_recruitment_demo import campaign_and_lead,dial
    from scripts.upgrade_recruitment_conversation import plan,apply
    from app.models.recruitment import RecruitmentCampaign,RecruitmentCall,ScheduledRun
    from datetime import datetime,timedelta
    cid,lead=campaign_and_lead(setup[0]);current=db.get(RecruitmentCampaign,cid)
    reviewable(current,db)
    old_config=deepcopy(current.config)
    run=ScheduledRun(id='historical-schedule',campaign_id=cid,status='draft',options={},provider_context='test',
        start_at=datetime.utcnow(),expires_at=datetime.utcnow()+timedelta(days=1),
        target_snapshot={'config':old_config,'assistant_id':current.assistant_id,'assistant_version':current.assistant_version,'revision':current.revision})
    db.add(run);db.commit();before=deepcopy(run.target_snapshot)
    value,config,report=plan(db,cid,current.revision);setup[1].runtime_policies=[RUNTIME_POLICY]
    result=apply(db,value,config,report['original_config_sha256'],setup[2]);db.refresh(run)
    assert result['status']=='configured' and run.target_snapshot==before
    assert db.get(RecruitmentCampaign,cid).config['conversation_policy']=='natural-v6'
    assert setup[1].executions==0


def test_backend_rollback_blocks_new_v6_call_without_changing_existing_intentions(setup,db):
    from tests.integration.test_recruitment_demo import dial
    from app.models.recruitment import RecruitmentCall
    from sqlalchemy import select,func
    client,provider,_=setup;provider.runtime_policies=[RUNTIME_POLICY]
    cid=client.post(BASE+'/campaigns',headers=AUTH,json=natural().model_dump(mode='json')).json()['campaign_id']
    assert client.post(BASE+f'/campaigns/{cid}/prepare',headers=AUTH).status_code==200
    lead=client.post(BASE+f'/campaigns/{cid}/leads',headers=AUTH,json={'name':'Synthetic recipient','phone_number':'+251900000001',
        'contact_source':'Synthetic consent list','contact_permission':True}).json()['lead_id']
    provider.runtime_policies=[]
    response,_=dial(client,cid,lead)
    assert response.status_code==409 and provider.executions==0
    assert db.scalar(select(func.count()).select_from(RecruitmentCall))==0


def test_explicit_rollback_restores_only_future_pointer_and_config(setup,db):
    from tests.integration.test_recruitment_demo import campaign_and_lead
    from scripts.upgrade_recruitment_conversation import plan,apply,rollback,fingerprint
    from app.models.recruitment import RecruitmentCampaign
    cid,_=campaign_and_lead(setup[0]);current=db.get(RecruitmentCampaign,cid)
    reviewable(current,db)
    snapshot={'campaign_id':cid,'config':deepcopy(current.config),'assistant_id':current.assistant_id,
        'assistant_version':current.assistant_version,'original_config_sha256':fingerprint(current.config)}
    current,config,report=plan(db,cid,current.revision);setup[1].runtime_policies=[RUNTIME_POLICY]
    result=apply(db,current,config,report['original_config_sha256'],setup[2]);revision=result['campaign_revision']
    result=rollback(db,cid,revision,snapshot,setup[2]);db.expire_all()
    current=db.get(RecruitmentCampaign,cid)
    assert current.config==snapshot['config'] and current.assistant_id==snapshot['assistant_id']
    assert result['status']=='rolled_back_future_calls_only' and setup[1].executions==0


def test_literal_null_callback_does_not_become_a_callback_request():
    from app.schemas.recruitment_intelligence import PitchResult
    from tests.integration.test_recruitment_intelligence import findings
    assert PitchResult.model_validate(findings(callback_request='null')).callback_request == ''
    with pytest.raises(ValueError):
        PitchResult.model_validate(findings(callback_request='null',evidence=[
            {'field':'callback_request','quote':'call me later','turn_index':1}]))


@pytest.mark.parametrize('case', ['valid', 'wrong_index', 'fabricated', 'null_callback'])
def test_completed_result_checks_grounding_before_showing_ready(setup, db, case):
    from app.models.recruitment import RecruitmentCall
    from tests.integration.test_recruitment_demo import campaign_and_lead, dial
    from tests.integration.test_recruitment_intelligence import findings, transcript
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, request = dial(client, cid, lead)
    raw = findings()
    if case == 'wrong_index': raw['evidence'][1]['turn_index'] = 2
    if case == 'fabricated': raw['evidence'][1]['quote'] = 'fabricated quotation'
    if case == 'null_callback': raw['callback_request'] = 'null'
    payload = provider.complete(request, raw)
    payload['result']['transcript'] = transcript()
    response = client.post(BASE+f'/calls/{request}/sync', headers=AUTH)
    assert response.status_code == 200
    current = db.get(RecruitmentCall, request)
    db.refresh(current)
    assert current.result_state == ('needs_review' if case == 'fabricated' else 'ready')
    if case == 'wrong_index': assert current.result['evidence'][1]['turn_index'] == 3
    if case == 'null_callback': assert current.result['callback_request'] == ''
    assert provider.executions == 1  # validation never submits another call


def test_old_scoped_runtime_revision_is_not_enough_to_activate_new_behavior():
    from app.recruitment_conversation import supports_runtime
    provider = {'id':'gemini_live','supported_runtime_policies':[RUNTIME_POLICY]}
    assert not supports_runtime({'providers':[provider]})
    provider['runtime_policy_revisions'] = {RUNTIME_POLICY:1}
    assert not supports_runtime({'providers':[provider]})
    provider['runtime_policy_revisions'][RUNTIME_POLICY] = 2
    assert not supports_runtime({'providers':[provider]})
    provider['runtime_policy_revisions'][RUNTIME_POLICY] = 3
    assert not supports_runtime({'providers':[provider]})
    provider['runtime_policy_revisions'][RUNTIME_POLICY] = 4
    assert not supports_runtime({'providers':[provider]})
    provider['runtime_policy_revisions'][RUNTIME_POLICY] = 5
    assert not supports_runtime({'providers':[provider]})
    provider['runtime_policy_revisions'][RUNTIME_POLICY] = 6
    assert not supports_runtime({'providers':[provider]})
    provider['runtime_policy_revisions'][RUNTIME_POLICY] = 7
    assert not supports_runtime({'providers':[provider]})
    provider['runtime_policy_revisions'][RUNTIME_POLICY] = 8
    assert not supports_runtime({'providers':[provider]})
    provider['runtime_policy_revisions'][RUNTIME_POLICY] = 9
    assert not supports_runtime({'providers':[provider]})
    provider['runtime_policy_revisions'][RUNTIME_POLICY] = 10
    assert not supports_runtime({'providers':[provider]})
    provider['runtime_policy_revisions'][RUNTIME_POLICY] = 11
    assert supports_runtime({'providers':[provider]})


def test_unknown_fee_answer_does_not_create_removed_analysis_field():
    from app.services.recruitment_intelligence import validate_findings
    from tests.integration.test_recruitment_intelligence import findings, transcript
    raw = findings()
    snap = transcript()
    snap['source'] = snap.pop('caller_transcript_source')
    snap['turns'] = [{**t, 'index':i} for i,t in enumerate(snap['turns'])]
    snap['turns'] += [
        {'index':7,'role':'caller','text':'ክፍያው ምን ያህል ነው?'},
        {'index':8,'role':'assistant','text':'ስለ ክፍያው መጠን አሁን መረጃው የለኝም።'}]
    claims,accepted,evidence,issues=validate_findings(raw,snap)
    assert not issues and accepted['interest']=='yes'
    assert 'unresolved_questions' not in claims and 'unresolved_questions' not in accepted



def test_unified_content_excludes_irrelevant_legacy_extraction_fields():
    from app.agent_content_loader import content_snapshot
    data,_=content_snapshot()
    assert 'legacy' not in data and 'legacy_instructions' not in data['analysis']
    definition=assistant_payload(natural())['definition']
    forbidden={'work_preference','attendance_intent','preferred_session'}
    assert not forbidden.intersection(definition['analysis_schema']['properties'])
    for key in forbidden:
        assert key+':' not in definition['analysis_instructions']
    assert 'Do not ask for a session choice, work preference, attendance confirmation or registration' in definition['instructions']


@pytest.mark.parametrize('missing', [False, True])
def test_outdated_or_unidentified_content_cannot_dial(setup, missing):
    from tests.integration.test_recruitment_demo import campaign_and_lead, dial
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    if missing:
        provider.definition['metadata'].pop('agent_content')
    else:
        provider.definition['metadata']['agent_content']['sha256'] = '0' * 64
    response, _ = dial(client, cid, lead)
    assert response.status_code in (400, 409), response.text
    assert 'instructions are outdated' in response.text
    assert provider.submissions == 0


def test_preparation_replaces_stale_pinned_content(setup):
    from tests.integration.test_recruitment_demo import campaign_and_lead, dial
    from app.agent_content_loader import content_identity
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    provider.definition['metadata']['agent_content']['sha256'] = '0' * 64
    response = client.post(BASE + f'/campaigns/{cid}/prepare', headers=AUTH)
    assert response.status_code == 200, response.text
    assert provider.definition['metadata']['agent_content'] == content_identity()
    response, _ = dial(client, cid, lead)
    assert response.status_code == 202, response.text
    assert provider.executions == 1


def test_backend_and_dashboard_content_must_match():
    from app.agent_content_loader import content_identity
    from app.services.recruitment_service import current_agent_content
    identity = content_identity()
    assert current_agent_content({'agent_content': identity, 'backend_agent_content': identity})
    assert not current_agent_content({'agent_content': identity})
    assert not current_agent_content({'agent_content': identity, 'backend_agent_content': {**identity, 'sha256': '0'*64}})
