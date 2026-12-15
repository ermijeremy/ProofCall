"""Read-only business projection. Does not mutate revisions or drive aggregate metrics."""
import re

BASIS = ('identity_status','permission_status','orientation_attendance','training_invitation_status','outcome')


def business_view(analysis, report, transcript):
    info = analysis.get('intelligence') or {}
    generated = info.get('business') or {}
    valid = (generated.get('version') in {'business-1','business-2'} and generated.get('basis') == {k: analysis.get(k) for k in BASIS})
    # Historical revisions are never rewritten; prose with no AI-report origin
    # is not replaced by a template. Opening that call can request an AI report.
    summary = generated.get('summary','') if valid else ''
    legacy_verbose = not valid and (len(summary.split()) > 65 or any(x in summary.lower() for x in ('validated evidence','prior orientation remains','some findings require review','not established','no caller questions')))
    if legacy_verbose:
        summary = ''
    def anchored(item, role):
        index = item.get('turn_index', -1)
        turns = transcript.get('turns') or []
        return (type(index) is int and 0 <= index < len(turns) and turns[index].get('role') == role
                and turns[index].get('evidence_eligible') is not False and bool(item.get('quote'))
                and item['quote'] in turns[index].get('text',''))
    answers = {a['question_id']:a for a in generated.get('answers',[])} if valid else {}
    questions = []
    for q in info.get('questions',[]):
        if not anchored(q,'caller'): continue
        answer = answers.get(q['id'],{})
        questions.append({**q, 'answer_summary': answer.get('summary','') if answer.get('status') == q['status'] else '',
                          'answer_unavailable': q['status'] in {'unanswered','information_unavailable','cannot_evaluate'}})
    statements = [s for s in info.get('statements',[]) if anchored(s,'caller') and len(re.sub(r'[^\w]','',s['quote'])) > 8]
    issues = [{**v, 'type':'violation'} for v in info.get('critical_violations',[]) if anchored(v,'assistant')]
    eligible = analysis.get('identity_status') == 'confirmed' and analysis.get('permission_status') == 'granted' and analysis.get('orientation_attendance') == 'yes'
    components = report.get('components',[])
    invitation_issues = [c for c in components if c.get('status') == 'incorrect' or eligible and report.get('invitation_status') == 'partial' and c.get('status') in {'missing','partial','uncertain'}]
    # Visible prose is authored by the analyst, never constructed from templates.
    findings = []
    if valid and generated['version'] == 'business-2':
        for finding in generated.get('findings') or []:
            source, index = finding['source'], finding['source_index']
            supported = (
                source == 'statement' and 0 <= index < len(info.get('statements',[])) and anchored(info['statements'][index],'caller')
                or source == 'question' and 0 <= index < len(info.get('questions',[])) and anchored(info['questions'][index],'caller')
                or source == 'violation' and 0 <= index < len(info.get('critical_violations',[])) and anchored(info['critical_violations'][index],'assistant')
                or source == 'component' and 0 <= index < len(components) and components[index]['status'] in {'incorrect','missing','partial','uncertain'} and (eligible or components[index]['status']=='incorrect')
                or source == 'callback' and index == -1 and bool(analysis.get('callback_request'))
                or source == 'recognition' and 0 <= index < len(analysis.get('recognition_uncertainties',[]))
                or source == 'contact_preference' and index == -1 and analysis.get('do_not_contact') is True
            )
            if supported: findings.append(finding['text'])
    elif valid:
        # Original AI-authored prose can remain visible during a version upgrade.
        findings = [s['english_meaning'] for s in statements if s.get('english_meaning')]
        findings += [q['answer_summary'] for q in questions if q.get('answer_summary')]
    follow_up = []
    if valid:
        for item in generated.get('follow_up',[]):
            action, index = item['action'], item['source_index']
            supported = (action == 'review_callback' and bool(analysis.get('callback_request')) and index == -1
                or action == 'verify_answer' and 0 <= index < len(info.get('questions',[])) and info['questions'][index]['status'] in {'partial','incorrect','unanswered','information_unavailable'}
                or action == 'review_invitation' and eligible and bool(invitation_issues) and index == -1
                or action == 'review_violation' and 0 <= index < len(issues)
                or action == 'review_recognition' and analysis.get('outcome') == 'incomplete' and bool(analysis.get('recognition_uncertainties')) and index == -1)
            if supported and item.get('text'): follow_up.append(item['text'])
    early_exit = (analysis.get('identity_status') == 'wrong_person' or analysis.get('permission_status') == 'declined' or analysis.get('orientation_attendance') == 'no')
    applicability = {
        'identity':'established' if analysis.get('identity_status') != 'unknown' else 'unknown',
        'permission':'not_applicable' if analysis.get('identity_status') == 'wrong_person' else 'established' if analysis.get('permission_status') != 'unknown' else 'unknown',
        'orientation':'not_applicable' if analysis.get('identity_status') == 'wrong_person' or analysis.get('permission_status') == 'declined' else 'established' if analysis.get('orientation_attendance') != 'unknown' else 'unknown',
        'invitation':'not_applicable' if early_exit else 'established' if report.get('invitation_status') in {'completed','partial'} else 'not_performed' if report.get('invitation_status') == 'not_offered' and transcript.get('recruitment_runtime',{}).get('lifecycle_complete') else 'unknown',
    }
    return {'version':'business-1', 'applicability':applicability, 'summary':summary, 'historical':not valid,
            'summary_available':bool(summary), 'findings':list(dict.fromkeys(findings)), 'requires_ai_report':not valid or generated.get('version')!='business-2', 'questions':questions, 'important_statements':statements,
            'material_issues':issues, 'invitation_issues':invitation_issues, 'follow_up':follow_up,
            'callback_request':analysis.get('callback_request','')}
