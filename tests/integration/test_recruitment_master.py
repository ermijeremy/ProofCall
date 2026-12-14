"""Master audit: operational validation and opt-out independent of extraction."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import pytest
from app.recruitment_preflight import validate_activation,session_minutes
from app.schemas.recruitment import RecruitmentConfig
from tests.integration.test_recruitment_demo import setup,BASE,AUTH,campaign_and_lead,dial

pytestmark=pytest.mark.integration


def valid(**changes):
    return {'conversation_policy':'natural-v6','training_location':'Synthetic approved venue',
            'contact_source':'Synthetic consented list','training_calendar':'ethiopian',
            'training_date':'2090-04-06',**changes}


MATRIX=json.loads((Path(__file__).resolve().parents[3]/'TeleExpert/backend/tests/fixtures/besingularity_master_matrix.json').read_text())


@pytest.mark.parametrize('case',[c for c in MATRIX if c['runner']=='application'],ids=lambda c:c['name'])
def test_six_application_matrix_cases_reject_invalid_invitation_before_any_call(case):
    changes={'missing_session':{'session_one':''},'invalid_date':{'training_date':'2090-13-30'},
             'stale_date':{'training_date':'2000-01-01'},'invalid_session':{'session_one':'ከጠዋቱ 25:90'},
             'missing_location':{'training_location':''},'invalid_callback':{'callback_number':'not-a-number'}}
    with pytest.raises(ValueError):
        validate_activation(RecruitmentConfig.model_validate(valid(**changes[case['name']])))


@pytest.mark.parametrize('changes',[
    {'session_two':'ከጠዋቱ ሁለት ሰዓት ከሰላሳ ደቂቃ'},
    {'session_one':'ከጠዋቱ 11:30'},
    {'training_location':'Training room (sample)'},
    {'contact_source':'Unknown sample; replace truthfully'},
    {'session_one':'ከቀኑ 7:30','session_two':'ከጠዋቱ 2:30'}])
def test_duplicates_period_conflicts_placeholders_and_reverse_session_order_rejected(changes):
    with pytest.raises(ValueError):validate_activation(RecruitmentConfig.model_validate(valid(**changes)))


def test_single_session_valid_and_legacy_history_not_revalidated_as_live_schedule():
    validate_activation(RecruitmentConfig.model_validate(valid(session_two='')))
    validate_activation(RecruitmentConfig())  # legacy read/rollback compatibility
    assert session_minutes('ከጠዋቱ 2:30','ethiopian')==8*60+30
    assert session_minutes('ከቀኑ 7:30','ethiopian')==13*60+30
    assert session_minutes('08:30 morning','24h')==8*60+30


def test_any_same_day_expired_session_requires_review():
    from app.ethiopian_schedule import ethiopian_date
    today=datetime(2026,12,11,14,0,tzinfo=ZoneInfo('Africa/Addis_Ababa'))
    date='-'.join([f'{n:04}' if i==0 else f'{n:02}' for i,n in enumerate(ethiopian_date(today.date()))])
    config=RecruitmentConfig.model_validate(valid(training_date=date))
    with pytest.raises(ValueError):validate_activation(config,now=today)
    with pytest.raises(ValueError):validate_activation(config,now=today.replace(hour=9))
    validate_activation(config,now=today.replace(hour=7))


def test_runtime_optout_suppresses_even_when_analysis_provider_fails(setup,db):
    from app.models.recruitment import RecruitmentLead,RecruitmentCall
    client,provider,_=setup
    cid,lead=campaign_and_lead(client)
    _,request=dial(client,cid,lead)
    record=provider.complete(request,None)
    record['result']={'analysis_error':'analysis provider request failed','transcript_quality':{
        'recruitment_runtime':{'active':True,'do_not_contact':True,'opt_out_caller_turn':2}}}
    response=client.post(BASE+f'/calls/{request}/sync',headers=AUTH)
    assert response.status_code==200
    db.expire_all()
    assert db.get(RecruitmentLead,lead).do_not_contact
    assert db.get(RecruitmentCall,request).result_state=='needs_review'
    response,_=dial(client,cid,lead)
    assert response.status_code in {400,409} and provider.executions==1


def test_untrusted_webhook_cannot_apply_runtime_suppression_without_authoritative_lookup(setup,db):
    from app.models.recruitment import RecruitmentLead,RecruitmentCall
    from app.services.recruitment_service import apply_status
    client,provider,_=setup
    cid,lead=campaign_and_lead(client);_,request=dial(client,cid,lead)
    record=provider.complete(request,None)
    record['result']={'transcript_quality':{'recruitment_runtime':{'active':True,'do_not_contact':True}}}
    apply_status(db,db.get(RecruitmentCall,request),record,authoritative=False)
    db.expire_all();assert not db.get(RecruitmentLead,lead).do_not_contact


def test_partial_invitation_offer_cannot_be_counted_as_complete_delivery():
    from app.services.recruitment_intelligence import validate_findings,invitation_delivery
    from tests.integration.test_recruitment_intelligence import findings,transcript
    doc=transcript();doc['source']=doc.pop('caller_transcript_source')
    doc['turns']=[{**turn,'index':index} for index,turn in enumerate(doc['turns'])]
    doc['recruitment_runtime']={'active':True,'required_parts':['session_one','session_two'],
                               'invitation_parts':['session_one']}
    _,accepted,_,issues=validate_findings(findings(),doc)
    # A cited offer is distinct from delivery of every required detail.
    assert accepted['invitation_status']=='offered'
    assert invitation_delivery(doc)=='partial'
    assert invitation_delivery(doc)!='complete'


def test_runtime_optout_is_scoped_to_the_same_company(setup,db):
    from app.models.employer import Employer
    from app.models.recruitment import RecruitmentCampaign,RecruitmentLead
    client,provider,_=setup
    cid,lead=campaign_and_lead(client)
    db.add_all([Employer(company_id='owner-a',name='Synthetic A'),Employer(company_id='owner-b',name='Synthetic B')]);db.flush()
    campaign=db.get(RecruitmentCampaign,cid);campaign.company_id='owner-a'
    other=RecruitmentCampaign(campaign_id='other-company-campaign',company_id='owner-b',config=deepcopy(campaign.config))
    db.add(other);db.flush()
    phone=db.get(RecruitmentLead,lead).phone_number
    db.add(RecruitmentLead(lead_id='other-company-lead',campaign_id=other.campaign_id,name='Synthetic',
        phone_number=phone,contact_source='Synthetic consented list',contact_permission=True));db.commit()
    _,request=dial(client,cid,lead)
    record=provider.complete(request,None)
    record['result']={'analysis_error':'analysis provider request failed','transcript_quality':{
        'recruitment_runtime':{'active':True,'do_not_contact':True}}}
    assert client.post(BASE+f'/calls/{request}/sync',headers=AUTH).status_code==200
    db.expire_all()
    assert db.get(RecruitmentLead,lead).do_not_contact
    assert not db.get(RecruitmentLead,'other-company-lead').do_not_contact


def test_runtime_optout_is_visible_before_postcall_and_does_not_release_live_slot(setup,db):
    from app.models.recruitment import RecruitmentCall,RecruitmentLead
    client,provider,_=setup
    cid,lead=campaign_and_lead(client);_,request=dial(client,cid,lead)
    original_slot=db.get(RecruitmentCall,request).active_lead_id
    assert original_slot is not None
    record=provider.calls['proofcall-recruitment:'+request]
    record.update(status='in_progress',runtime_recruitment={'active':True,'do_not_contact':True})
    assert client.post(BASE+f'/calls/{request}/sync',headers=AUTH).status_code==200
    db.expire_all()
    assert db.get(RecruitmentLead,lead).do_not_contact
    assert db.get(RecruitmentCall,request).active_lead_id==original_slot
