"""Anonymized transcript retrieval regressions. No external calls or DB writes."""
from types import SimpleNamespace as NS
from unittest.mock import Mock
import pytest
from app.integrations.teleexpert_client import TeleExpertHTTPError
from app.services.recruitment_review import transcript


def client(status, detail=None):
    return NS(get_transcript=Mock(side_effect=TeleExpertHTTPError('fixture',status)),
              get_call=Mock(return_value=detail or {}))


@pytest.mark.parametrize('status,state,reason',[
    (404,'unavailable','provider_not_found_cause_unknown'),
    (409,'pending','provider_not_ready'),(410,'unavailable','provider_reports_gone')])
def test_G_http_statuses_preserve_different_meanings(status,state,reason):
    result=transcript(NS(provider_call_id='synthetic-call'),client(status))
    assert result['state']==state and result['reason']==reason
    assert result['turns']==[] and result['http_status']==status


def test_G_not_found_can_recover_original_embedded_transcript_without_inventing_turns():
    original={'caller_transcript_source':'mixed','turns':[
        {'role':'assistant','text':'Synthetic greeting','offset_seconds':0},
        {'role':'caller','text':'Synthetic reply','offset_seconds':1}]}
    result=transcript(NS(provider_call_id='synthetic-call'),client(404,{'id':'synthetic-call','result':{'transcript':original}}))
    assert result['retrieval_method']=='embedded_call_result'
    assert result['state']=='available' and result['turns'][1]['text']=='Synthetic reply'
    assert result['warning'] and result['source']=='mixed'


def test_G_mismatched_record_never_supplies_another_calls_transcript():
    result=transcript(NS(provider_call_id='synthetic-call'),client(404,{'id':'another-call','result':{'transcript':{'turns':[]}}}))
    assert result['state']=='unavailable' and 'retrieval_method' not in result


def test_G_processing_metadata_does_not_become_missing_or_empty_transcript():
    result=transcript(NS(provider_call_id='synthetic-call'),client(404,{
        'id':'synthetic-call','artifact_availability':{'transcript':{'state':'pending'}}}))
    assert result['state']=='pending' and result['turns']==[]


@pytest.mark.parametrize('status',[401,403,500])
def test_G_authentication_and_provider_failure_are_not_transcript_absence(status):
    with pytest.raises(TeleExpertHTTPError):transcript(NS(provider_call_id='synthetic-call'),client(status))


def test_E_assistant_only_transcript_is_insufficient_not_evidence_of_no_interest():
    provider=NS(get_transcript=Mock(return_value={'turns':[{'role':'assistant','text':'Synthetic greeting'}]}))
    result=transcript(NS(provider_call_id='synthetic-call'),provider)
    assert result['state']=='insufficient' and result['caller_turns']==0
    assert 'does not establish silence' in result['message']


def test_independent_live_segments_conflicts_and_provisional_status_are_preserved():
    original=[{'role':'caller','text':'No not me','offset_seconds':1.0},
              {'role':'caller','text':'fragment','offset_seconds':1.2}]
    conflict={'turn_index':0,'role':'caller','kind':'decision_disagreement','review_required':True,
              'original_live_text':'No not me','postcall_text':'Yes I am','resolution':'unreviewed'}
    provider=NS(get_transcript=Mock(return_value={'turns':[{'role':'caller','text':'Yes I am','offset_seconds':1}],
        'original_live_turns':original,'recognition_conflicts':[conflict],'processing_state':'provisional'}))
    result=transcript(NS(provider_call_id='synthetic-call'),provider)
    assert result['original_live_turns']==original
    assert result['review_required'] is True
    assert result['processing_state']=='provisional'
    assert result['recognition_conflicts'][0]['original_live_text']=='No not me'


def test_original_live_caption_and_recognition_method_are_preserved_for_review():
    provider=NS(get_transcript=Mock(return_value={'turns':[{'role':'caller','text':'Reprocessed',
        'original_live_text':'Original uncertain caption','text_source':'gemini_transcribe_postcall'}]}))
    turn=transcript(NS(provider_call_id='synthetic-call'),provider)['turns'][0]
    assert turn['original_live_text']=='Original uncertain caption'
    assert turn['text_source']=='gemini_transcribe_postcall'


def test_dedicated_recognition_metadata_and_alignment_review_survive_dashboard():
    data={'caller_transcript_source':'gemini_transcribe_live',
          'caller_recognition':{'model':'gemini-transcribe-live-1','status':'ready','ignored':'private'},
          'turns':[{'role':'caller','text':'አዎ።','offset_seconds':2,'end_offset_seconds':2.4,
                    'utterance_id':'reply-1','text_source':'gemini_transcribe_live','status':'final',
                    'received_offset_seconds':3,'alignment_method':'local_vad','evidence_eligible':False}],
          'original_live_turns':[]}
    backend=NS(get_transcript=Mock(return_value=data))
    result=transcript(NS(provider_call_id='fixture'),backend)
    assert result['turns'][0]['utterance_id']=='reply-1'
    assert result['turns'][0]['received_offset_seconds']==3
    assert result['review_required'] is True
    assert result['caller_recognition']=={'model':'gemini-transcribe-live-1','status':'ready'}
