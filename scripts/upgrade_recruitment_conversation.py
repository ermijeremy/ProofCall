"""Reviewed, explicit opt-in for ONE campaign. Default is a read-only plan.

Never run --apply without approved source/backend release and reviewed preview.
Creates a new assistant ID/version; pins only this campaign's future calls.
Existing assistant versions, call records and saved schedule snapshots are untouched.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select,update
from app.db.session import SessionLocal
from app.models.recruitment import RecruitmentCampaign,RecruitmentCall,ScheduledRun
from app.recruitment_preflight import validate_activation
from app.schemas.recruitment import RecruitmentConfig,assistant_payload
from app.services.recruitment_service import variables,RecruitmentConflict
from app.recruitment_conversation import RUNTIME_POLICY,supports_runtime,profile_ready
from app.integrations.teleexpert_client import TeleExpertClient


def fingerprint(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def plan(db,campaign_id,expected_revision):
    current=db.get(RecruitmentCampaign,campaign_id)
    if not current or current.archived:raise ValueError('Active campaign not found')
    if current.revision!=expected_revision:raise RecruitmentConflict('Campaign revision changed; review again')
    if current.config.get('purpose','recruitment')!='recruitment':raise ValueError('Not a recruitment campaign')
    config=RecruitmentConfig.model_validate({**current.config,'conversation_policy':'natural-v6'})
    return current,config,{'campaign_id':campaign_id,'revision':current.revision,'original_config_sha256':fingerprint(current.config),
        'target_config_sha256':fingerprint(config.model_dump(mode='json')),'current_assistant_id':current.assistant_id,
        'current_assistant_version':current.assistant_version,'target_runtime_policy':RUNTIME_POLICY,
        'saved_schedules_unchanged':len(db.scalars(select(ScheduledRun).where(ScheduledRun.campaign_id==campaign_id)).all())}


def apply(db,current,config,reviewed_hash,client):
    if fingerprint(current.config)!=reviewed_hash:raise RecruitmentConflict('Configuration differs from the reviewed hash')
    if db.scalar(select(RecruitmentCall.request_id).where(RecruitmentCall.campaign_id==current.campaign_id,
        RecruitmentCall.active_lead_id.is_not(None))):raise RecruitmentConflict('Wait for outstanding calls before upgrading')
    validate_activation(config)
    capabilities=client.provider_capabilities()
    if not supports_runtime(capabilities):
        raise RecruitmentConflict('Backend does not advertise the required scoped runtime; no assistant was created')
    if current.config.get('conversation_policy')=='natural-v6':
        preview=client.preview_assistant(current.assistant_id,current.assistant_version,variables(config))
        if preview.get('profile',{}).get('runtime_policy')!=RUNTIME_POLICY:raise RecruitmentConflict('Pinned version does not apply the scoped runtime')
        if profile_ready(preview.get('profile',{})):
            return {'status':'already_configured','assistant_id':current.assistant_id,'version':current.assistant_version}
    revision=current.revision
    created=client.create_assistant(assistant_payload(config))
    assistant_id,version=created.get('id'),created.get('version')
    if not isinstance(assistant_id,str) or not re.fullmatch(r'asst_[0-9a-f]{32}',assistant_id) or type(version) is not int or version<1:
        raise ValueError('Provider did not return a valid assistant/version')
    preview=client.preview_assistant(assistant_id,version,variables(config))
    profile=preview.get('profile',{})
    if not profile_ready(profile):raise RecruitmentConflict('Required privacy/schedule runtime not applied; original campaign remains pinned')
    if profile.get('analysis_schema') is not None and profile['analysis_schema']!=assistant_payload(config)['definition']['analysis_schema']:
        raise RecruitmentConflict('Backend preview changed the extraction schema; original campaign remains pinned')
    changed=db.execute(update(RecruitmentCampaign).where(RecruitmentCampaign.campaign_id==current.campaign_id,
        RecruitmentCampaign.revision==revision,RecruitmentCampaign.assistant_id==current.assistant_id).values(
        config=config.model_dump(mode='json'),assistant_id=assistant_id,assistant_version=version,revision=revision+1))
    if changed.rowcount!=1:db.rollback();raise RecruitmentConflict('Campaign changed during preparation; new assistant is unpinned, original records remain intact')
    db.commit()
    return {'status':'configured','assistant_id':assistant_id,'version':version,'campaign_revision':revision+1}



def rollback(db,campaign_id,expected_revision,snapshot,client):
    current=db.get(RecruitmentCampaign,campaign_id)
    if not current or current.revision!=expected_revision:raise RecruitmentConflict('Campaign changed; review rollback again')
    if snapshot.get('campaign_id')!=campaign_id or fingerprint(snapshot.get('config',{}))!=snapshot.get('original_config_sha256'):
        raise ValueError('Rollback snapshot identity or configuration hash is invalid')
    if db.scalar(select(RecruitmentCall.request_id).where(RecruitmentCall.campaign_id==campaign_id,RecruitmentCall.active_lead_id.is_not(None))):
        raise RecruitmentConflict('Wait for outstanding calls before rollback')
    config=RecruitmentConfig.model_validate(snapshot['config'])
    assistant_id,version=snapshot['assistant_id'],snapshot['assistant_version']
    client.preview_assistant(assistant_id,version,variables(config,include_callback='callback_number' in snapshot['config']))
    changed=db.execute(update(RecruitmentCampaign).where(RecruitmentCampaign.campaign_id==campaign_id,
        RecruitmentCampaign.revision==expected_revision).values(config=snapshot['config'],assistant_id=assistant_id,
        assistant_version=version,revision=expected_revision+1))
    if changed.rowcount!=1:db.rollback();raise RecruitmentConflict('Concurrent campaign update blocked rollback')
    db.commit();return {'status':'rolled_back_future_calls_only','campaign_revision':expected_revision+1}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--campaign-id',required=True);parser.add_argument('--expected-revision',type=int,required=True)
    actions=parser.add_mutually_exclusive_group()
    actions.add_argument('--apply',action='store_true');actions.add_argument('--rollback-from',type=Path)
    parser.add_argument('--reviewed-config-sha256')
    parser.add_argument('--confirm-reviewed',action='store_true')
    args=parser.parse_args()
    if args.rollback_from and not args.confirm_reviewed:parser.error('--rollback-from requires --confirm-reviewed')
    if args.apply and (not args.confirm_reviewed or not args.reviewed_config_sha256):
        parser.error('--apply requires --confirm-reviewed and --reviewed-config-sha256 from the reviewed dry run')
    with SessionLocal() as db:
        if args.rollback_from:
            client=TeleExpertClient()
            try:result=rollback(db,args.campaign_id,args.expected_revision,json.loads(args.rollback_from.read_text()),client)
            finally:client.http_client.close()
            print(json.dumps(result,indent=2));return
        current,config,report=plan(db,args.campaign_id,args.expected_revision)
        if args.apply:
            backup=Path(__file__).resolve().parents[1]/'.campaign-backups'/('conversation-'+current.campaign_id+'-revision-'+str(current.revision)+'.json')
            backup.parent.mkdir(mode=0o700,exist_ok=True)
            snapshot={'campaign_id':current.campaign_id,'config':current.config,'assistant_id':current.assistant_id,
                      'assistant_version':current.assistant_version,'original_config_sha256':fingerprint(current.config)}
            if backup.exists():
                if json.loads(backup.read_text())!=snapshot:raise RecruitmentConflict('Existing rollback snapshot differs; inspect it before retrying')
            else:
                fd=os.open(backup,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                with os.fdopen(fd,'w') as handle:json.dump(snapshot,handle,ensure_ascii=False,indent=2)
            report['rollback_file']=str(backup)
            client=TeleExpertClient()
            try:report['applied']=apply(db,current,config,args.reviewed_config_sha256,client)
            finally:client.http_client.close()
        else:report['mode']='read-only plan; no hosted requests or writes'
        print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
