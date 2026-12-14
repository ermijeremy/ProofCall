"""Read-only call evidence and safe exports for the recruitment console."""
import csv
import io
import json
import math

from app.integrations.teleexpert_client import TeleExpertError, TeleExpertHTTPError
from app.services import recruitment_service as service


def transcript(current, client):
    if not current.provider_call_id:
        return {"state": "unavailable", "message": "The call has no provider record yet.", "turns": []}
    retrieval_method='artifact_endpoint'
    try:
        data = client.get_transcript(current.provider_call_id)
    except TeleExpertHTTPError as error:
        if error.status_code == 409:
            return {"state":"pending","reason":"provider_not_ready","http_status":409,
                    "message":"Transcript processing is not finished. Refresh later; do not infer an outcome.","turns":[]}
        if error.status_code == 410:
            return {"state":"unavailable","reason":"provider_reports_gone","http_status":410,
                    "message":"The provider reports that this transcript is no longer retained.","turns":[]}
        if error.status_code == 404:
            # A hidden/unknown record, retention, non-generation and delayed
            # finalization can all produce 404. Never invent the cause.
            provider={}
            get_call=getattr(client,'get_call',None)
            if callable(get_call):
                try:provider=get_call(current.provider_call_id)
                except TeleExpertHTTPError as detail_error:
                    if detail_error.status_code!=404:raise
            if not isinstance(provider,dict) or provider.get('id')!=current.provider_call_id:provider={}
            embedded=provider.get('result',{}).get('transcript') if isinstance(provider.get('result'),dict) else None
            if isinstance(embedded,dict):
                data=embedded;retrieval_method='embedded_call_result'
            else:
                availability=provider.get('artifact_availability',{})
                metadata=availability.get('transcript',{}) if isinstance(availability,dict) else {}
                if isinstance(metadata,dict) and metadata.get('state')=='pending':
                    return {'state':'pending','reason':'call_or_postcall_processing','http_status':404,
                            'message':'The call or transcript is still processing. Refresh later.','turns':[]}
                return {"state":"unavailable","reason":"provider_not_found_cause_unknown","http_status":404,
                        "message":"No transcript was retrieved. A not-found response does not establish whether a conversation occurred.","turns":[]}
        else:raise
    turns = data.get("turns")
    if not isinstance(turns, list) or len(turns) > 10000 or len(json.dumps(turns, ensure_ascii=False).encode()) > 2 * 1024 * 1024:
        raise ValueError("The provider returned an invalid transcript")
    clean = []
    for index, turn in enumerate(turns):
        if not isinstance(turn, dict) or turn.get("role") not in {"caller", "assistant"} or not isinstance(turn.get("text"), str):
            raise ValueError("The provider returned an invalid transcript turn")
        if len(turn["text"]) > 20000:
            raise ValueError("A transcript turn exceeds the review limit")
        offset = turn.get("offset_seconds")
        if not isinstance(offset, (float, int)) or isinstance(offset, bool) or not math.isfinite(offset) or offset < 0:
            offset = None
        clean.append({"index": index, "role": turn["role"], "text": turn["text"], "offset_seconds": offset})
        for key in ('original_live_text','text_source','timestamp_source','utterance_id','response_id','model','status','alignment_method'):
            value=turn.get(key)
            if isinstance(value,str) and len(value)<=20000:clean[-1][key]=value
        for key in ('end_offset_seconds','received_offset_seconds','audio_lag_ms'):
            value=turn.get(key)
            if type(value) in (int,float) and math.isfinite(value) and value>=0:
                clean[-1][key]=value
        if type(turn.get('evidence_eligible')) is bool:
            clean[-1]['evidence_eligible']=turn['evidence_eligible']
    caller = sum(t["role"] == "caller" and bool(t["text"].strip()) for t in clean)
    original=data.get('original_live_turns',[])
    conflicts=data.get('recognition_conflicts',[])
    if (not isinstance(original,list) or len(original)>10000 or
            len(json.dumps(original,ensure_ascii=False).encode())>2*1024*1024 or
            any(not isinstance(t,dict) or t.get('role') not in {'caller','assistant'}
                or not isinstance(t.get('text'),str) or len(t['text'])>20000 for t in original)):
        raise ValueError('Invalid original live caption evidence')
    if not isinstance(conflicts,list) or len(conflicts)>10000:
        raise ValueError('Invalid recognition conflict evidence')
    safe_conflicts=[]
    for conflict in conflicts:
        if not isinstance(conflict,dict):raise ValueError('Invalid recognition conflict')
        safe_conflicts.append({k:conflict[k] for k in ('turn_index','role','kind','review_required',
            'original_live_text','postcall_text','resolution','method') if k in conflict})
    if len(json.dumps(safe_conflicts,ensure_ascii=False).encode())>2*1024*1024:
        raise ValueError('Recognition conflicts exceed review limits')
    source = data.get("caller_transcript_source", "unknown")
    source = source if source in {"conversation_fallback", "gemini_transcribe_live", "gemini_transcribe_postcall", "mixed", "unavailable"} else "unknown"
    warning = ("Caller captions include conversational-model recognition and may contain incorrect words or languages. Compare important findings with the recording."
               if source in {"conversation_fallback", "mixed"} else "")
    detected=data.get('detected_languages',[])
    if not isinstance(detected,list):detected=[]
    recognition=data.get('caller_recognition',{})
    recognition=({k:v for k,v in recognition.items() if k in {'model','status'}
                  and isinstance(v,str) and len(v)<=100} if isinstance(recognition,dict) else {})
    return {"state": "available" if caller else "insufficient", "turns": clean,
            'original_live_turns':original,'recognition_conflicts':safe_conflicts,
            'review_required':any(c.get('review_required') is True for c in safe_conflicts)
                or any(t.get('evidence_eligible') is False for t in clean + original),
            'caller_recognition':recognition,
            'processing_state':'provisional' if data.get('processing_state')=='provisional' else 'final',
            'approved_schedule':data.get('approved_schedule',{}),
            "retrieval_method":retrieval_method,
            "detected_languages":[v for v in detected if isinstance(v,str) and len(v)<=32],
            "recruitment_runtime": data.get("recruitment_runtime", {}),
            "source": source, "warning": warning,
            "review_note": ("Captions were reprocessed from saved audio. This remains machine recognition, not a verbatim human verification."
                            if data.get("reprocessed_from_saved_audio") is True else ""),
            "caller_turns": caller,
            "message": "" if caller else "No caller speech was transcribed. This does not establish silence or lack of interest. Review the audio."}


def artifact_call(db, request_id, client):
    current = service.call(db, request_id)
    service.connection_ready(client)
    if current.context_hash != service.context_hash(client):
        raise service.RecruitmentConflict("Restore the original provider configuration before accessing call artifacts")
    return current


def review(db, request_id, client):
    current = artifact_call(db, request_id, client)
    try:
        text = transcript(current, client)
    except TeleExpertError:
        text = {"state": "error", "turns": [], "message": "The transcript provider is unreachable. Try refreshing the review."}
    timing = {"connected_seconds": None, "request_lifecycle_seconds": None, "processing_seconds": None}
    provider={}
    try:
        provider = client.get_call(current.provider_call_id) if current.provider_call_id else {}
        for target, source in (("connected_seconds", "duration_seconds"), ("request_lifecycle_seconds", "request_lifecycle_seconds"), ("processing_seconds", "processing_seconds")):
            value = provider.get(source)
            if (type(value) in {float, int} and math.isfinite(value) and value >= 0
                    and (target != "connected_seconds" or provider.get("duration_measurement") == "measured")):
                timing[target] = value
    except TeleExpertError:
        pass
    outcome = current.result or {}
    evidence = []
    for entry in outcome.get("evidence", []):
        original_index = entry.get("turn_index")
        index = original_index
        turn = text["turns"][index] if type(index) is int and 0 <= index < len(text["turns"]) else None
        quote = entry.get("quote", "")
        valid_quote = isinstance(quote, str) and bool(quote.strip())
        role = entry.get('speaker') if current.campaign_snapshot.get('purpose') == 'post_orientation_sales_training' else ('assistant' if entry.get('field')=='invitation_status' else 'caller')
        verified = bool(turn and turn["role"] == role and valid_quote and quote in turn["text"])
        # Repair only a unique exact caller match, never a paraphrase or a
        # repeated acknowledgement that could belong to several turns.
        if not verified and valid_quote:
            matches = [candidate for candidate in text["turns"]
                       if candidate["role"] == role and quote in candidate["text"]]
            if len(matches) == 1:
                turn = matches[0]
                index = turn["index"]
                verified = True
        evidence.append({"field": entry.get("field"), "verified": verified,
                         "quote": quote if verified else "", "turn_index": index if verified else None,
                         "anchor_repaired": verified and index != original_index,
                         "offset_seconds": turn["offset_seconds"] if verified else None})
    greetings = sum(t["role"] == "assistant" and "ሄሎ ሰላም ጤና ይስጥልኝ" in t["text"] for t in text["turns"])
    checks = {"caller_turns": sum(t["role"] == "caller" for t in text["turns"]),
              "assistant_turns": sum(t["role"] == "assistant" for t in text["turns"]),
              "greeting_occurrences": greetings,
              "repeated_greeting": greetings > 1,
              "interruption_timing": "Unavailable in this review. A transcript cannot establish audible-stop latency."}
    from app.models.recruitment_intelligence import RecruitmentAnalysisHead
    head=db.get(RecruitmentAnalysisHead,current.request_id)
    from app.services.recruitment_intelligence import focused_findings,call_delivery
    from app.schemas.recruitment_intelligence import pitch_outcome
    verified=focused_findings(head.effective) if head else None
    return {'lifecycle':{'dial_outcome_unknown':provider.get('dial_outcome_unknown') is True,
                        'failure_category':provider.get('failure_category',''),
                        'preparation_stage':provider.get('preparation_stage',''),
                        'carrier_resolution':provider.get('carrier_resolution','')},
            "verified_findings":verified,"verified_outcome":pitch_outcome(verified) if verified else None,
            "invitation_delivery":({"completed":"complete"}.get(outcome.get("training_invitation_status"),outcome.get("training_invitation_status","unknown")) if current.campaign_snapshot.get("purpose") == "post_orientation_sales_training" else call_delivery(db,current.request_id)),
            "intelligence_state":head.state if head else 'pending',"call": service.call_view(current), "timing": timing, "transcript": text, "evidence": evidence, "conversation_checks": checks,
            "analysis_notice": text["message"] if text["state"] == "insufficient" else " ".join(filter(None, [text.get("warning", ""), text.get("review_note", "")])),
            "timestamp_note": "Transcript offsets locate turns approximately; they are not word alignment or receiving-side latency measurements."}


def safe_cell(value):
    value = str(value if value is not None else "")
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")) else value


def export_csv(db, campaign_id):
    workspace = service.workspace(db, campaign_id)
    contacts = {x["lead_id"]: x for x in workspace["leads"]}
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    if workspace['campaign']['config'].get('purpose') == 'post_orientation_sales_training':
        fields = ['identity_status','permission_status','orientation_attendance','training_invitation_status','attendance_availability','training_declined','callback_request','do_not_contact','outcome','summary']
        writer.writerow(['Contact','Phone','Called at (UTC)','Call status','Analysis status'] + fields)
        for item in workspace['calls']:
            result = item['result'] or {}
            writer.writerow([safe_cell(x) for x in [item['contact_name'],item['phone_number'],item['created_at'],item['status'],item['result_state']] + [result.get(k,'unknown') for k in fields]])
        return output.getvalue()
    writer.writerow(["Contact", "Phone", "Called at (UTC)", "Call status", "Analysis status", "Outcome", "Interest",
                     "Invitation mentioned", "Callback requested", "Do not contact", "Summary"])
    for call in workspace["calls"]:
        contact = contacts[call["lead_id"]]; result = call["result"] or {}
        writer.writerow([safe_cell(x) for x in (call["contact_name"], call["phone_number"], call["created_at"],
            call["status"], call["result_state"], result.get("outcome"), result.get("interest"),
            result.get("invitation_status"), result.get("callback_request"), contact["do_not_contact"], result.get("summary"))])
    return output.getvalue()
