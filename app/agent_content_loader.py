"""Read a validated, process-stable snapshot of external agent content."""
from copy import deepcopy
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import tomllib


from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parents[1] / '.env')


@lru_cache(maxsize=1)
def content_snapshot():
    configured = os.environ.get('BESINGULARITY_AGENT_FILE')
    if not configured:
        raise ValueError('Set BESINGULARITY_AGENT_FILE to the shared besingularity.toml file')
    path = Path(configured).expanduser().resolve()
    try:
        raw = path.read_bytes()
        if len(raw) > 512_000:
            raise ValueError('file exceeds 512 KB')
        data = tomllib.loads(raw.decode('utf-8'))
        if type(data.get('schema_version')) is not int or data['schema_version'] != 1 or not isinstance(data.get('content_version'), str) or not data['content_version'].strip():
            raise ValueError('schema_version=1 and a content_version string are required')
        for section, key in [('system','instructions'), ('conversation','instructions'),
                             ('conversation','greeting'), ('conversation','objective'),
                             ('analysis','instructions'),
                             ('interpretation','instructions'), ('tools','state_description'), ('tools','end_description')]:
            value = data[section][key]
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f'{section}.{key} must be nonempty text')
        if len(data['conversation']['instructions'].strip()) > 12000:
            raise ValueError('conversation.instructions exceeds the 12000-character assistant API limit')
        if len(data['analysis']['instructions']) > 4000:
            raise ValueError('analysis.instructions exceeds the 4000-character assistant API limit')
        review = data['analysis'].get('recognition_review')
        if review is not None and (not isinstance(review,dict) or set(review) != {'am','en'}
                or any(not isinstance(v,str) or not v.strip() or len(v)>1000 for v in review.values())):
            raise ValueError('analysis.recognition_review requires bounded Amharic and English wording')
        summaries=data['analysis'].get('summaries')
        if summaries is not None:
            from string import Formatter
            counts={'contacts','attempted_contacts','attempts','connected','answer_unknown','confirmed','interested',
                    'invitation_complete','invitation_partial','invitation_unknown','callbacks','opted_out',
                    'unknown_interest','pending','needs_review','validated','reviewed','technical_failures'}
            for name in ('aggregate','coverage','empty','candidate'):
                text=summaries[name]
                if not isinstance(text,str) or not text.strip() or len(text)>2000:
                    raise ValueError('analysis summary templates must be nonempty bounded text')
                allowed={'attempt_count','outcome','invitation_delivery','next_action'} if name=='candidate' else counts
                for _,field,spec,conversion in Formatter().parse(text):
                    if field is not None and (field not in allowed or spec or conversion):
                        raise ValueError('Unsupported analysis summary placeholder')
            actions=summaries['actions']
            if set(actions)!={'do_not_contact','callback','verify_contact','review','orientation_details','none'} or any(
                    not isinstance(v,str) or not v.strip() or len(v)>500 for v in actions.values()):
                raise ValueError('analysis summary actions must retain bounded text for supported actions')
        endpoint = data['voice'].get('turn_end_silence_ms', 650)
        recognition = data.get('recognition', {})
        if recognition:
            if recognition.get('live_model') not in {'gemini-transcribe-live-1', 'gemini-3.5-transcribe-live'}:
                raise ValueError('recognition.live_model must be a dedicated Gemini live transcription model')
            vocabulary = recognition.get('vocabulary', [])
            if (not isinstance(vocabulary, list) or len(vocabulary) > 64 or
                    any(not isinstance(v, str) or not v.strip() or len(v) > 100 for v in vocabulary)):
                raise ValueError('recognition.vocabulary must contain at most 64 bounded terms')
        if type(endpoint) is not int or not 500 <= endpoint <= 1500:
            raise ValueError('voice.turn_end_silence_ms must be between 500 and 1500')
        blocks = data['conversation'].get('opportunity_blocks', [])
        statement=data['conversation'].get('source_statement','')
        sources=data['conversation'].get('source_statement_sources',[])
        if (not isinstance(statement,str) or len(statement)>1000 or not isinstance(sources,list)
                or len(sources)>12 or any(not isinstance(v,str) or not v.strip() or len(v)>200 for v in sources)
                or (sources and not statement.strip())):
            raise ValueError('Source recovery requires a bounded statement and explicit configured source names')
        if not isinstance(blocks, list) or len(blocks) > 4 or any(not isinstance(b, str) or not b.strip() or len(b) > 2000 for b in blocks):
            raise ValueError('Approved opportunity blocks must be bounded nonempty text')
        if type(data['conversation'].get('chunk_invitations', False)) is not bool:
            raise ValueError('chunk_invitations must be a boolean')
        if data['conversation'].get('opening_mode', 'legacy') not in {'legacy', 'combined_identity'}:
            raise ValueError('Unsupported conversation opening_mode')
        identity_text = data['interpretation'].get('identity_instructions')
        if not isinstance(identity_text, str) or not identity_text.strip() or len(identity_text) > 4000:
            raise ValueError('interpretation.identity_instructions must be bounded nonempty text')
        identity_timeout = data['interpretation'].get('identity_timeout_seconds', 4.0)
        if type(identity_timeout) not in (int, float) or not .5 <= identity_timeout <= 6:
            raise ValueError('identity_timeout_seconds must be between 0.5 and 6')
        identity_total = data['interpretation'].get('identity_total_timeout_seconds', 6.0)
        if type(identity_total) not in (int, float) or not identity_timeout <= identity_total <= 8:
            raise ValueError('identity_total_timeout_seconds must cover the attempt deadline and be at most 8')
        rate = data['voice']['playback_rate']
        if type(rate) not in (int, float) or not .75 <= rate <= 1.05:
            raise ValueError('voice.playback_rate must be between 0.75 and 1.05')
        required = {'identity_confirmed','identity_denied','permission_granted','permission_declined','interest_yes','interest_no','no_more_questions','callback_requested','do_not_contact','stop','busy','goodbye'}
        if set(data['interpretation']['rules']) != required:
            raise ValueError('interpretation.rules must retain the supported decision keys')
        controls = {'privacy_order','silence_farewell','question_silence_check','decision_silence_check','invitation_failed_farewell','retained_no_questions_farewell','repair_then_farewell','repair_then_wait','repair_closing_suffix','media_restored','invitation_repair_prefix','repeated_question_prefix'}
        if (set(data['runtime_controls']) - {'identity_accepted_source', 'identity_check_unavailable', 'source_delivered', 'ai_disclosure_sentence', 'approved_pitch', 'invitation_next_chunk', 'invitation_style', 'invitation_questions'} != controls
                or any(not isinstance(v,str) or not v.strip() for v in data['runtime_controls'].values())):
            raise ValueError('runtime_controls must retain all nonempty control messages')
        for value in data['interpretation']['rules'].values():
            if not isinstance(value, str) or not value.strip():
                raise ValueError('interpretation rules must be nonempty text')
        for key in ('formal_clothing', 'identification', 'notebook'):
            if type(data['facts']['preparation'][key]) is not bool:
                raise ValueError(f'facts.preparation.{key} must be a boolean')
        companions = data['facts']['companions']
        if (type(companions['invited']) is not bool or (companions['invited'] and
                (type(companions.get('age_under')) is not int or companions['age_under'] != 35))):
            raise ValueError('invalid companion guidance')
        faq = data['facts']['verified_faq']
        allowed_faq = {'daily_duties','salary_amount','commission_rate','training_fee','training_duration','experience_required','student_suitability','work_location_arrangement','contract','benefits','job_guarantee'}
        if not isinstance(faq,dict) or set(faq)-allowed_faq or any(not isinstance(v,str) or not v.strip() or len(v)>2000 for v in faq.values()):
            raise ValueError('verified_faq requires supported keys and nonempty text values of at most 2000 characters')
        for key in ('purpose', 'full_time_compensation', 'part_time_compensation'):
            if not isinstance(data['facts']['opportunity'][key], str) or not data['facts']['opportunity'][key].strip():
                raise ValueError(f'facts.opportunity.{key} must be nonempty text')
        if blocks and 'approved_pitch' not in data['runtime_controls']:
            raise ValueError('Approved opportunity blocks require their delivery instructions')
        if data['conversation'].get('chunk_invitations') and not {'invitation_style','invitation_next_chunk','invitation_questions'} <= set(data['runtime_controls']):
            raise ValueError('Chunked invitations require all continuation instructions')
        if 'company_knowledge' in data:
            knowledge = data['company_knowledge']
            for key in ('routing_instructions','campaign_question_guidance','clarification_guidance','question_route_guidance',
                        'clarification_am','clarification_en','training_overview_am','training_overview_en',
                        'training_details_am','training_details_en','already_answered_guidance'):
                if key in knowledge and (not isinstance(knowledge[key],str) or not knowledge[key].strip() or len(knowledge[key])>6000):
                    raise ValueError('Company question routing instructions must be bounded nonempty text')
            aliases = knowledge.get('name_aliases', [])
            if not isinstance(aliases, list) or len(aliases) > 12 or any(not isinstance(a, str) or not 3 <= len(a) <= 80 or '://' in a for a in aliases):
                raise ValueError('Company name aliases must be bounded names, not URLs')
            from datetime import date
            from urllib.parse import urlsplit
            topics = {'company_overview','services','founder','official_website','public_contact','partnerships','registration'}
            for key in ('enabled','web_enabled'):
                if type(knowledge[key]) is not bool:
                    raise ValueError('company_knowledge flags must be booleans')
            for key,lo,hi in [('timeout_seconds',1,6),('cache_seconds',1,86400),('max_lookups_per_call',1,10)]:
                if type(knowledge[key]) is not int or not lo <= knowledge[key] <= hi:
                    raise ValueError('company_knowledge limits are invalid')
            for key in ('instructions','tool_description','result_guidance','web_guidance','rejected_guidance'):
                if not isinstance(knowledge[key],str) or not knowledge[key].strip():
                    raise ValueError('company_knowledge instructions must be nonempty text')
            sources = knowledge['sources']
            if not isinstance(sources,list) or not 1 <= len(sources) <= 8:
                raise ValueError('company_knowledge requires 1-8 approved sources')
            source_ids = set()
            approved_urls = {}
            for source in sources:
                if (not isinstance(source['id'],str) or not source['id'] or source['id'] in source_ids
                        or source['source_type'] not in {'official_website','partner_profile','public_registry','independent_publication'}
                        or not isinstance(source['identity_evidence'],str) or not source['identity_evidence'].strip()
                        or not isinstance(source['domain'],str) or not source['domain']
                        or not isinstance(source['urls'],list) or not 1 <= len(source['urls']) <= 12):
                    raise ValueError('company_knowledge source manifest is invalid')
                source_ids.add(source['id'])
                for url in source['urls']:
                    parsed = urlsplit(url)
                    if (parsed.scheme != 'https' or parsed.hostname != source['domain'] or parsed.username or parsed.password
                            or parsed.query or parsed.fragment or parsed.port not in (None,443)):
                        raise ValueError('company_knowledge requires exact approved HTTPS URLs')
                    approved_urls[url] = source['id']
            if not isinstance(knowledge['entries'],list) or len(knowledge['entries']) > 100:
                raise ValueError('company_knowledge entries must be a bounded list')
            for entry in knowledge['entries']:
                if (entry['topic'] not in topics or approved_urls.get(entry['url']) != entry['source_id']
                        or date.fromisoformat(entry['expires_on']) < date.fromisoformat(entry['verified_on'])
                        or any(not isinstance(entry[key],str) or not entry[key].strip() or len(entry[key])>2000
                               for key in ('answer_am','answer_en','evidence'))):
                    raise ValueError('company_knowledge entry requires valid dates, text and approved evidence source')
        else:
            # Older pinned content can be restored without enabling a new tool.
            data['company_knowledge'] = {'enabled':False}
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise ValueError(f'Invalid BeSingularity content file {path}: {error}') from error
    return data, {'version': data['content_version'], 'sha256': hashlib.sha256(raw).hexdigest()}


def agent_section(section):
    value = content_snapshot()[0]
    for part in section.split('.'):
        value = value[part]
    return deepcopy(value)


def agent_text(section, key):
    value = agent_section(section)[key]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'Agent content {section}.{key} must be nonempty text')
    return value


def content_identity():
    return dict(content_snapshot()[1])
