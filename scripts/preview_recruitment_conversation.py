"""Offline v6 preview using the local TeleExpert backend; never creates an assistant/call.

Use --config for synthetic JSON, --campaign-id for one saved campaign, or --all-active.
Outputs contain campaign facts, never contact records. No hosted requests are made.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.schemas.recruitment import RecruitmentConfig,assistant_payload
from app.services.recruitment_service import variables

BACKEND_CODE='''import json,sys
from teleexpert_backend.assistants import AssistantDefinition
from teleexpert_backend.conversations import GeminiLiveConversationFactory
from teleexpert_backend.gemini_live import GeminiLiveConfig
x=json.load(sys.stdin)
p=AssistantDefinition.from_payload(x['definition']).profile(x['variables'],task=x['task'])
async def audio(_): pass
async def clear(): pass
f=GeminiLiveConversationFactory(GeminiLiveConfig(api_key='offline-preview-no-credential'))
c=f.create(audio,clear,p)
live=c.config.live_config()
from dataclasses import asdict
json.dump({'profile':p.public_preview(),'live_config':live},sys.stdout,ensure_ascii=False)
'''


def preview(config,backend):
    from app.recruitment_conversation import CALL_OBJECTIVE
    config=RecruitmentConfig.model_validate({**config,'conversation_policy':'natural-v6'})
    definition=assistant_payload(config)['definition']
    values=variables(config);values.update(recipient_name='[Evaluation recipient]',contact_source='[Verified evaluation source]')
    request={'definition':definition,'variables':values,'task':CALL_OBJECTIVE}
    import os
    response=subprocess.run([str(backend/'.venv/bin/python'),'-c',BACKEND_CODE],input=json.dumps(request,ensure_ascii=False),
        capture_output=True,text=True,check=True,cwd=backend,env=os.environ|{'PYTHONPATH':str(backend/'src')})
    return {'verification':'Local code reconstruction, not a captured hosted provider request',**request,**json.loads(response.stdout)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--config',type=Path);group.add_argument('--campaign-id');group.add_argument('--all-active',action='store_true')
    parser.add_argument('--backend',type=Path,default=Path(__file__).resolve().parents[2]/'TeleExpert/backend')
    parser.add_argument('--company-id')
    parser.add_argument('--output-dir',type=Path,required=True)
    args=parser.parse_args();configs=[]
    if args.config:configs=[('synthetic',json.loads(args.config.read_text()))]
    else:
        from app.db.session import SessionLocal
        from app.models.recruitment import RecruitmentCampaign
        from sqlalchemy import select
        with SessionLocal() as db:
            query=select(RecruitmentCampaign).where(RecruitmentCampaign.archived.is_(False))
            if args.campaign_id:query=query.where(RecruitmentCampaign.campaign_id==args.campaign_id)
            elif args.company_id:
                query=query.where(RecruitmentCampaign.company_id==args.company_id)
            else:
                from app.models.employer import Employer
                query=query.join(Employer,Employer.company_id==RecruitmentCampaign.company_id).where(Employer.name.ilike('besingularity'))
            configs=[(c.campaign_id,c.config) for c in db.scalars(query).all() if c.config.get('purpose','recruitment')=='recruitment']
        if not configs:raise SystemExit('No matching recruitment campaigns')
    args.output_dir.mkdir(parents=True,exist_ok=True)
    args.output_dir.chmod(0o700)
    for identifier,config in configs:
        result=preview(config,args.backend.resolve())
        import os
        output=args.output_dir/(identifier+'.json')
        descriptor=os.open(output,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|getattr(os,'O_NOFOLLOW',0),0o600)
        os.fchmod(descriptor,0o600)
        with os.fdopen(descriptor,'w') as stream:
            stream.write(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        names=[f['name'] for t in result['live_config']['tools'] for f in t.get('function_declarations',[])]
        assert set(names)=={'update_recruitment_state','end_call'}
        assert '{{' not in result['live_config']['system_instruction']
        assert result['profile']['runtime_policy']=='besingularity-recruitment-v1'
        print(identifier+': local scoped preview valid; tools='+','.join(names)+'; '+str(output))


if __name__=='__main__':main()
