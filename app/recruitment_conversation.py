"""BeSingularity conversation policy. Operational facts belong to each campaign.

This module builds definitions only. It never updates a hosted assistant itself.
"""
from app.agent_content_loader import agent_text, agent_section, content_identity
RUNTIME_POLICY='besingularity-recruitment-v1'
RUNTIME_REVISION=11
CONTRACT='recruitment-amharic-v6'
CALL_OBJECTIVE = agent_text('conversation', 'objective')
GREETING = agent_text('conversation', 'greeting')

CAMPAIGN_POLICY = agent_text('conversation', 'instructions')

FAQ_KEYS=('daily_duties','salary_amount','commission_rate','training_fee','training_duration',
          'experience_required','student_suitability','work_location_arrangement','contract','benefits','job_guarantee')


def campaign_metadata(config, pronunciation):
    from app.ethiopian_schedule import spoken_schedule
    from app.recruitment_preflight import session_minutes
    return {
        'teleexpert_runtime_policy':RUNTIME_POLICY,
        'recruitment_runtime_revision':RUNTIME_REVISION,
        'recruitment_opening_mode':agent_section('conversation').get('opening_mode','legacy'),
        'prompt_contract':CONTRACT,
        'agent_content':content_identity(),
        'recruitment_company_knowledge':bool(agent_section('company_knowledge')['enabled'] and config.company_name.casefold().replace(' ','')=='besingularity'),
        'use_case':'besingularity_recruitment',
        'analysis_contract':'recruitment-analysis-v6-focused',
        'recruitment_facts':{
            'company_name':config.company_name,'agent_name':config.agent_name,
            'schedule':{'date':config.training_date,'calendar':config.training_calendar,'timezone':config.timezone,
                        'spoken':spoken_schedule(config),
                        'session_minutes':[session_minutes(v,config.clock_convention) for v in (config.session_one,config.session_two) if v]},
            'opportunity':agent_section('facts.opportunity'),
            'preparation':agent_section('facts.preparation'),
            'companions':agent_section('facts.companions'),
            'callback_pronunciation':pronunciation,
            'verified_faq':{key:config.faq_facts.get(key, agent_section('facts.verified_faq').get(key)) for key in FAQ_KEYS}},
    }


def supports_runtime(capabilities):
    for provider in capabilities.get('providers', []):
        revision = provider.get('runtime_policy_revisions', {}).get(RUNTIME_POLICY, 0)
        if (provider.get('id') == 'gemini_live'
                and RUNTIME_POLICY in provider.get('supported_runtime_policies', [])
                and type(revision) is int and revision >= RUNTIME_REVISION):
            return True
    return False


def profile_ready(profile):
    return (isinstance(profile,dict) and profile.get('runtime_policy')==RUNTIME_POLICY
            and profile.get('recruitment_source_permission_required') is True
            and profile.get('recruitment_opening_mode') == agent_section('conversation').get('opening_mode','legacy')
            and isinstance(profile.get('recruitment_schedule'),dict)
            and bool(profile['recruitment_schedule']))
