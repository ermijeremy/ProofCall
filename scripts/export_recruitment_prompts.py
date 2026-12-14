"""Export proposed prompts from source, offline; never read recipients or call providers."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend',type=Path,default=ROOT.parent/'TeleExpert'/'backend')
    parser.add_argument('--output',type=Path,default=ROOT/'docs'/'besingularity-natural-v6-prompts.md')
    args=parser.parse_args()
    os.environ.setdefault('BESINGULARITY_AGENT_FILE', str((args.backend/'src/teleexpert_backend/agent_content/besingularity.toml').resolve()))
    sys.path.insert(0,str(args.backend/'src'))
    from teleexpert_backend.agent_content_loader import content_identity, agent_section
    from teleexpert_backend.recruitment_policy import VOICE_RULES,STATE_TOOL,END_TOOL
    from teleexpert_backend.company_knowledge_contract import tool_declaration
    from app.recruitment_conversation import RUNTIME_POLICY,RUNTIME_REVISION,CAMPAIGN_POLICY,GREETING,CALL_OBJECTIVE,FAQ_KEYS
    from app.schemas.recruitment import RecruitmentConfig,assistant_payload
    definition=assistant_payload(RecruitmentConfig(conversation_policy='natural-v6'))['definition']
    parts=['# Proposed BeSingularity natural-v6 prompts\n\nGenerated review copy; edit the standalone besingularity.toml file, not this export. Valid saves activate automatically on the configured local stack; hosted deployment is separate. '
           'Exported offline; no customer records or credentials are included. '
           f'Requires runtime `{RUNTIME_POLICY}` revision **{RUNTIME_REVISION}**.\n']
    parts.append('\nContent identity: '+json.dumps(content_identity(),ensure_ascii=False)+'\n')
    def section(title,text,language='text'):
        parts.append(f'\n## {title}\n\n```{language}\n{text.strip()}\n```\n')
    section('Runtime policy',VOICE_RULES)
    section('Campaign behavior',CAMPAIGN_POLICY)
    section('Interpretation instructions',agent_section('interpretation')['instructions'])
    section('Interpretation decisions',json.dumps(agent_section('interpretation.rules'),ensure_ascii=False,indent=2),'json')
    section('Runtime control wording',json.dumps(agent_section('runtime_controls'),ensure_ascii=False,indent=2),'json')
    section('Shared company facts and FAQ defaults',json.dumps(agent_section('facts'),ensure_ascii=False,indent=2),'json')
    section('Company knowledge instructions, sources and answers',json.dumps(agent_section('company_knowledge'),ensure_ascii=False,indent=2),'json')
    section('Voice settings',json.dumps(agent_section('voice'),ensure_ascii=False,indent=2),'json')
    section('Dashboard summaries from verified counts',json.dumps(agent_section('analysis').get('summaries',{}),ensure_ascii=False,indent=2),'json')
    section('Opening behavior',GREETING)
    section('Per-call objective',CALL_OBJECTIVE)
    parts.append('\n## Campaign facts\n\nEach call supplies its own recipient, verified contact source, venue, Ethiopian date, '
                 'session times, clock convention and time zone. Recipient-specific source stays withheld until identity '
                 'and permission are confirmed. Agent label, opportunity compensation wording, callback pronunciation and verified FAQ '
                 'facts are structured metadata. Missing facts stay unknown.\n')
    section('Optional verified FAQ keys',json.dumps(FAQ_KEYS,ensure_ascii=False,indent=2),'json')
    section('Scoped tools',json.dumps([STATE_TOOL,END_TOOL,tool_declaration()],ensure_ascii=False,indent=2),'json')
    section('Post-call analysis instructions',definition['analysis_instructions'])
    section('Post-call analysis schema',json.dumps(definition['analysis_schema'],ensure_ascii=False,indent=2),'json')
    parts.append('\n## Runtime controls outside the prompt\n\nQuestion silence is timed after transport playback: '
                 'eight seconds, one check, five seconds, farewell and hangup. Caller activity and questions cancel '
                 'or restart the appropriate wait. Silence never becomes a customer answer. Evidence is checked '
                 'against the original transcript, and invalid recruitment extraction gets one bounded re-extraction. '
                 'The output audio still requires fluent Amharic and physical-phone release validation.\n')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(''.join(parts))
    print(args.output)


if __name__=='__main__':main()
