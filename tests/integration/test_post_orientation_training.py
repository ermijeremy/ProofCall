from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
import pytest
from app.schemas.recruitment import RecruitmentConfig,assistant_payload,validate_campaign_result
from app.schemas.training import POLICY, CAMPAIGN_ID, supports, validate_training_activation
from app.services.recruitment_service import variables
from tests.integration.test_recruitment_demo import setup,AUTH,BASE

pytestmark=pytest.mark.integration


def training(**kwargs):
    return RecruitmentConfig(purpose=CAMPAIGN_ID,name='Synthetic training campaign',training_start_date_iso=(datetime.now(ZoneInfo('Africa/Addis_Ababa')).date()+timedelta(days=1)).isoformat(),training_day_period_confirmed=True,**kwargs)


def test_separate_campaign_builds_no_sales_prompt_or_facts():
    config=training();definition=assistant_payload(config)['definition']
    assert definition['metadata']['teleexpert_runtime_policy']==POLICY
    assert definition['metadata']['campaign_id']==CAMPAIGN_ID
    assert 'recruitment_facts' not in definition['metadata']
    assert 'interest' not in definition['instructions']
    assert variables(config)=={'recipient_name':'Sandbox preview recipient'}
    assert set(definition['variable_schema']['properties'])=={'recipient_name'}
    assert not definition['end_when_task_complete']


@pytest.mark.parametrize('field,value',[('training_start_date_iso',''),('training_start_date_iso','2000-01-01'),('training_day_period_confirmed',False),('callback_number','+251900000000')])
def test_required_inputs_prevent_activation(field,value):
    config=training().model_copy(update={field:value})
    with pytest.raises(ValueError):validate_training_activation(config)


def test_old_and_new_schemas_cannot_be_mixed():
    with pytest.raises(ValueError):validate_campaign_result(training(),{'identity_status':'confirmed','interest':'yes'})
    assert assistant_payload(RecruitmentConfig())['definition']['metadata']['teleexpert_runtime_policy']!=POLICY


def test_capability_list_and_mapping():
    provider={'id':'gemini_live','supported_runtime_policies':[POLICY],'runtime_policy_revisions':{POLICY:1}}
    assert supports({'providers':[provider]})
    assert supports({'providers':{'gemini_live':provider}})
    assert not supports({'providers':[]})


def test_agent_led_selection_requires_explicit_backend_support():
    definition=assistant_payload(training(training_execution_mode='agent_led'))['definition']
    assert definition['metadata']['training_execution_mode']=='agent_led'
    provider={'id':'gemini_live','supported_runtime_policies':[POLICY],'runtime_policy_revisions':{POLICY:1}}
    assert not supports({'providers':[provider]},execution_mode='agent_led')
    provider['training_execution_modes']=['baseline','agent_led']
    assert supports({'providers':[provider]},execution_mode='agent_led')
    assert not supports({'providers':[provider]},execution_mode='classifier_free')
    assert 'training_execution_mode' not in assistant_payload(training())['definition']['metadata']


def test_recruitment_campaign_cannot_enable_training_runtime():
    with pytest.raises(ValueError):
        RecruitmentConfig(training_execution_mode='agent_led')


def test_new_campaign_can_be_saved_without_changing_old(setup):
    client,provider,db=setup
    old=client.post(BASE+'/campaigns',headers=AUTH,json=RecruitmentConfig().model_dump(mode='json')).json()
    new=client.post(BASE+'/campaigns',headers=AUTH,json=training().model_dump(mode='json'))
    assert new.status_code==201,new.text
    assert new.json()['campaign_id']!=old['campaign_id']
    assert new.json()['config']['purpose']==CAMPAIGN_ID
    updated=client.put(BASE+'/campaigns/'+old['campaign_id'],headers=AUTH,json={**training().model_dump(mode='json'),'expected_revision':old['revision']})
    assert updated.status_code in {400,422},updated.text
    assert provider.executions==0


def test_unsupported_training_backend_never_dials(setup):
    client,provider,db=setup
    cid=client.post(BASE+'/campaigns',headers=AUTH,json=training().model_dump(mode='json')).json()['campaign_id']
    response=client.post(BASE+f'/campaigns/{cid}/prepare',headers=AUTH)
    assert response.status_code==409,response.text
    assert provider.executions==0


def test_prepares_and_submits_only_selected_training_campaign(setup,monkeypatch):
    import json
    import httpx
    from tests.integration.test_recruitment_demo import ASSISTANT,dial
    client,provider,wire=setup
    provider.runtime_policies.append(POLICY)
    original=provider.handle
    def handle(request):
        if request.url.path == '/v1/assistants':
            body=json.loads(request.content)
            if body['definition'].get('metadata',{}).get('teleexpert_runtime_policy')==POLICY:
                provider.definition=body['definition']
                return httpx.Response(201,json={'id':ASSISTANT,'version':1,'definition':provider.definition})
        return original(request)
    wire.http_client=httpx.Client(headers=dict(wire.http_client.headers),transport=httpx.MockTransport(handle))
    # The route's client is resolved from the same fixture, so its actual HTTP
    # payload goes through this simulated backend. No telephony is contacted.
    cid=client.post(BASE+'/campaigns',headers=AUTH,json=training().model_dump(mode='json')).json()['campaign_id']
    response=client.post(BASE+f'/campaigns/{cid}/prepare',headers=AUTH)
    assert response.status_code==200,response.text
    assert provider.executions==0
    lead=client.post(BASE+f'/campaigns/{cid}/leads',headers=AUTH,json={'name':'Synthetic Recipient','phone_number':'+251900000001','contact_source':'Synthetic consent record','contact_permission':True}).json()['lead_id']
    called,rid=dial(client,cid,lead)
    assert called.status_code==202,called.text
    submitted=next(iter(provider.bodies.values()))
    assert submitted['variables']=={'recipient_name':'Synthetic Recipient'}
    assert submitted['task']==''
    assert provider.executions==1
