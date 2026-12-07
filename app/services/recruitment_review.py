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
    try:
        data = client.get_transcript(current.provider_call_id)
    except TeleExpertHTTPError as error:
        if error.status_code in {404, 409, 410}:
            return {"state": "unavailable", "message": "The saved transcript is not available yet or has expired.", "turns": []}
        raise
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
    caller = sum(t["role"] == "caller" and bool(t["text"].strip()) for t in clean)
    source = data.get("caller_transcript_source", "unknown")
    source = source if source in {"conversation_fallback", "gemini_transcribe_live", "gemini_transcribe_postcall", "mixed", "unavailable"} else "unknown"
    warning = ("Caller captions include conversational-model recognition and may contain incorrect words or languages. Compare important findings with the recording."
               if source in {"conversation_fallback", "mixed"} else "")
    return {"state": "available" if caller else "insufficient", "turns": clean,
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
        verified = bool(turn and turn["role"] == "caller" and valid_quote and quote in turn["text"])
        # Repair only a unique exact caller match, never a paraphrase or a
        # repeated acknowledgement that could belong to several turns.
        if not verified and valid_quote:
            matches = [candidate for candidate in text["turns"]
                       if candidate["role"] == "caller" and quote in candidate["text"]]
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
    return {"call": service.call_view(current), "timing": timing, "transcript": text, "evidence": evidence, "conversation_checks": checks,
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
    writer.writerow(["Contact", "Phone", "Called at (UTC)", "Call status", "Analysis status", "Outcome", "Interest",
                     "Attendance intent", "Callback requested", "Do not contact", "Summary"])
    for call in workspace["calls"]:
        contact = contacts[call["lead_id"]]; result = call["result"] or {}
        writer.writerow([safe_cell(x) for x in (call["contact_name"], call["phone_number"], call["created_at"],
            call["status"], call["result_state"], result.get("outcome"), result.get("interest"),
            result.get("attendance_intent"), result.get("callback_request"), contact["do_not_contact"], result.get("summary"))])
    return output.getvalue()
