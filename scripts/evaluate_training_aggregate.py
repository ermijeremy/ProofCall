"""Opt-in Gemini evaluation of eight synthetic aggregate scenarios; never dials.
Run from this repository with PYTHONPATH=. and GEMINI_API_KEY configured.
Only checked-in synthetic analyses enter the model. No live database is opened.
"""
import argparse
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app import models  # noqa: F401
from app.db.base import Base
from app.integrations.teleexpert_client import TeleExpertClient
from app.intelligence.providers.gemini import GeminiProvider
from app.models.training_intelligence import TrainingAnalyticsSnapshot as Snapshot, utcnow
from app.services import training_intelligence as reports
from tests.integration.test_recruitment_demo import Provider
from tests.integration.test_training_intelligence import make_call, attach, queue

SCENARIOS = {
    'A_success': ['complete_invitation'] * 4,
    'B_wrong_person': ['wrong_person'] * 4 + ['complete_invitation'],
    'C_unresolved_employment': ['unresolved_question'] * 4,
    'D_missing_components': ['partial_invitation'] * 4,
    'E_rare_privacy': ['complete_invitation'] * 4 + ['wrong_person_privacy_violation'],
    'F_low_coverage': ['complete_invitation'] + ['unprocessed'] * 7,
    'G_repeat_recipient': ['complete_invitation'] * 3,
    'H_no_findings': ['complete_invitation'],
}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);parser.add_argument('--case',action='append');args=parser.parse_args()
    fixtures={x['name']:x for x in json.loads(Path('tests/fixtures/training_business_generated_v2.json').read_text())}
    provider=GeminiProvider()
    results=json.loads(Path(args.output).read_text()) if args.case and Path(args.output).exists() else []
    with tempfile.TemporaryDirectory(prefix='training-aggregate-eval-') as scratch:
        engine=create_engine('sqlite:///'+scratch+'/synthetic.sqlite');Base.metadata.create_all(engine)
        with sessionmaker(engine)() as db:
            for name, cases in SCENARIOS.items():
                if args.case and name not in args.case: continue
                fake=Provider();remote=TeleExpertClient(base_url='https://teleexpert.test',api_key='FAKE_PROVIDER',http_client=httpx.Client(transport=httpx.MockTransport(fake.handle),headers={'Authorization':'Bearer FAKE_PROVIDER'}))
                for index, case in enumerate(cases):
                    fixture=deepcopy(fixtures['complete_invitation' if case=='unprocessed' else case])
                    call=make_call(db,remote,fixture,cid=name,lead=name+('-same-person' if name=='G_repeat_recipient' else '-'+str(index)))
                    if case!='unprocessed':attach(fake,call,fixture);queue(db,call,fixture)
                reports.process_jobs(db,remote,limit=100)
                overview=reports.overview(db,name)
                snapshot=reports.summary(db,name,refresh=True)
                class AuditedProvider:
                    name=provider.name
                    model=provider.model
                    def complete_json(self, **kwargs):
                        value=provider.complete_json(**kwargs)
                        try: reports.validate_narrative(value,db.get(Snapshot,snapshot['id']).payload)
                        except ValueError as exc:
                            print(name, 'validation:',str(exc),json.dumps(value),flush=True)
                        return value
                for attempt in range(3):
                    reports.process_summaries(db,AuditedProvider(),limit=1,now=utcnow()+timedelta(minutes=10*attempt))
                    db.expire_all();item=db.get(Snapshot,snapshot['id'])
                    if item.state=='ready':break
                result={'scenario':name,'state':item.state,'model':provider.model,'prompt_version':reports.narrative_prompt()['version'],'prompt_sha256':reports.narrative_prompt()['sha256'],'metrics':overview['metrics'],'topics':[{k:v for k,v in t.items() if k not in {'examples','call_ids','trends'}} for t in overview['topics']], 'critical_violations':overview['critical_violations'],'narrative':item.payload.get('narrative'),'completion_invocations':item.payload.get('usage',{}).get('completion_invocations'),'validation_error':item.payload.get('validation_error')}
                results=[r for r in results if r['scenario']!=name];results.append(result);Path(args.output).write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n')
                print(name,item.state,flush=True)

    if any(x['state']!='ready' for x in results):raise SystemExit(1)


if __name__=='__main__':main()
