"""Reconciled summaries from accepted findings and measured call facts only.

No model sees the cohort's raw transcripts. Templates live in canonical content;
caller text is never interpreted as a template or an instruction.
"""
from datetime import datetime, UTC
from app.agent_content_loader import agent_section


def render(name, values):
    template=agent_section('analysis').get('summaries',{}).get(name,'')
    return template.format_map(values)


def candidate_summary(profile):
    actions=agent_section('analysis').get('summaries',{}).get('actions',{})
    findings=profile['findings']
    if findings['do_not_contact']: action='do_not_contact'
    elif any(t['kind']=='callback' for t in profile['outstanding_actions']): action='callback'
    elif findings['identity_status']=='wrong_person': action='verify_contact'
    elif profile['review_count']: action='review'
    elif findings['interest']=='yes' and profile['invitation_delivery']!='complete': action='orientation_details'
    else: action='none'
    return render('candidate',dict(attempt_count=profile['attempt_count'],outcome=profile['outcome'].replace('_',' '),
        invitation_delivery=profile['invitation_delivery'].replace('_',' '),next_action=actions.get(action,'')))


def campaign_summary(report,profiles,records):
    values=dict(contacts=report['candidate_count'],attempted_contacts=len({c.lead_id for c in records}),
        attempts=report['call_requests'],connected=report['answered'],answer_unknown=report['answer_rate']['unknown'],
        confirmed=report['funnel']['identity_confirmed'],interested=report['funnel']['interested'],
        invitation_complete=report['funnel']['invitation_delivered'],
        invitation_partial=sum(p['invitation_delivery']=='partial' for p in profiles),
        invitation_unknown=sum(p['invitation_delivery']=='unknown' for p in profiles),
        callbacks=sum(any(t['kind']=='callback' for t in p['outstanding_actions']) for p in profiles),
        opted_out=sum(p['findings']['do_not_contact'] for p in profiles),
        unknown_interest=sum(p['findings']['interest']=='unknown' for p in profiles),
        pending=report['quality']['pending'],needs_review=report['quality']['needs_review'],
        validated=report['quality']['validated'],reviewed=report['quality']['reviewed'],
        technical_failures=report['quality']['technical_failures'])
    return dict(report_summary=[render('aggregate' if records else 'empty',values),render('coverage',values)],
                summary_counts=values,generated_at=datetime.now(UTC).isoformat())
