/* Original quotes stay original; English findings, server-owned counts. No dial API. */
window.createTrainingIntelligence = function({api,action,notice,download,request,confirm,context,openCall}) {
  const $=id=>document.getElementById(id), form=$('training-report-filters');
  const names={wrong_person_invitation:'Disclosure after identity denial',unauthorized_disclosure:'Unauthorized disclosure',identity_confirmed:'Identity confirmed',permission_granted:'Permission granted',orientation_attended:'Previous orientation confirmed',eligible_for_invitation:'Eligible invitation opportunities',training_invitation_delivered:'Invitation delivered',training_invitation_partial:'Invitation partially delivered',wrong_person:'Wrong person',permission_declined:'Permission declined',orientation_not_attended:'Did not attend orientation',training_declined:'Not interested',unavailable_for_training:'Unavailable for training',callback_requested:'Callback requested',stop_requested:'Asked to stop',do_not_contact:'Do not contact',incomplete:'Incomplete',not_queued:'Not analyzed',pending:'Pending',processing:'Processing',done:'Ready',failed:'Failed',completed:'Complete',not_offered:'Not offered',unknown:'Unknown',unique_recipients:'Contacts',meaningful_conversations:'Conversations',analyzed:'Analyzed',eligible:'Eligible for invitation',invitation_started:'Invitation started',invitation_completed:'Invitation delivered',connected:'Answered',attempts:'Call attempts',recipients:'Contacts',true:'Yes',false:'No'};
  const label=v=>names[v]||String(v??'Unknown').replaceAll('_',' ').replace(/^./,c=>c.toUpperCase());
  function selector(title,name,values){const wrap=document.createElement('label');wrap.textContent=title;const select=document.createElement('select');select.name=name;for(const value of ['',...values]){const option=document.createElement('option');option.value=value;option.textContent=value?label(value):'All';select.append(option);}wrap.append(select);form.insertBefore(wrap,form.querySelector('.training-filter-buttons'));}
  for(const [title,name,values]of [
    ['Invitation','invitation',['completed','partial','not_offered','unknown']],
    ['Connection','connection',['connected','unanswered','unknown']],
    ['Callback requested','has_callback',['true','false']],
    ['Previous orientation','orientation',['yes','no','unknown']],
    ['Identity','identity',['confirmed','wrong_person','unknown']],
    ['Question topic','question_topic',['company','location','start_date','start_time','duration','fees','identification','curriculum','employment','other']]])selector(title,name,values);
  const unit=document.createElement('input');unit.type='hidden';unit.name='count_unit';unit.value='attempts';form.append(unit);
  const stageInput=document.createElement('input');stageInput.type='hidden';stageInput.name='stage';form.append(stageInput);
  for(const option of form.querySelectorAll('option')){if(option.value){const value=option.value;option.value=value;option.textContent=label(value);}}
  const advanced=document.createElement('details');advanced.className='training-advanced';const summaryLabel=document.createElement('summary');summaryLabel.textContent='More filters';advanced.append(summaryLabel);const advancedGrid=document.createElement('div');advancedGrid.className='training-advanced-grid';advanced.append(advancedGrid);
  const primaryFields=new Set(['start','end','outcome','processing']);
  for(const item of [...form.children]){if(item.tagName==='LABEL'&&!primaryFields.has(item.querySelector('input,select')?.name)){if(item.querySelector('input[type="checkbox"]'))item.classList.add('training-check');advancedGrid.append(item);}}
  form.insertBefore(advanced,form.querySelector('.training-filter-buttons'));
  let summaryTimer=null;
  let offset=0, epoch=0, last='', previousCampaign='', loadedAt=0;
  function node(parent,tag,value='',cls=''){const n=document.createElement(tag);n.textContent=value;n.className=cls;parent.append(n);return n;}
  function button(parent,title,work){const n=node(parent,'button',title,'secondary-button');n.type='button';n.onclick=()=>action(work);return n;}
  function table(parent,columns,rows){if(!rows.length){node(parent,'p','No data in this selection.','muted');return;}
    const wrap=node(parent,'div','','table-scroll'),t=node(wrap,'table','','contact-table');const head=node(node(t,'thead'),'tr');columns.forEach(c=>node(head,'th',c));const body=node(t,'tbody');rows.forEach(values=>{const tr=node(body,'tr');values.forEach(v=>{const td=node(tr,'td');typeof v==='function'?v(td):td.textContent=String(v??'—');});});}
  function filters(){const q=new URLSearchParams();for(const [key,value]of new FormData(form)){if(!value)continue;q.set(key,['start','end'].includes(key)?value+'T00:00:00+03:00':['needs_review','critical_violation'].includes(key)?'true':value);}return q;}
  const path=()=>'/campaigns/'+context().campaign.campaign_id+'/training';
  function target(id){const n=$('training-report-'+id);n.replaceChildren();return n;}
  function percentage(value){return value==null?'—':new Intl.NumberFormat('en-GB',{style:'percent',maximumFractionDigits:1}).format(value);}
  async function selectFilter(key,value){form.elements.namedItem(key).value=value;if(key==='identity'&&value==='confirmed')form.elements.namedItem('connection').value='connected';offset=0;await refresh(true);$('training-report-calls').scrollIntoView({behavior:'smooth',block:'start'});}
  function bars(id,data,denominator){const box=target(id),rows=Object.entries(data).filter(([,value])=>id!=='outcomes'||value>0);if(!rows.some(([,v])=>v>0)){empty(box,'No results yet','Call results will appear here once your campaign has activity.');return;}let previous=denominator;for(const [key,value]of rows){const row=node(box,'div','','training-bar');const control=button(row,label(key),()=>selectFilter(id==='funnel'?'stage':'outcome',key));control.title='Inspect matching calls and statistics';const meter=node(row,'progress');meter.max=Math.max(1,denominator);meter.value=value;meter.setAttribute('aria-label',label(key));const total=node(row,'strong',value);total.title=id==='funnel'?percentage(previous?value/previous:null)+' from previous stage':percentage(denominator?value/denominator:null)+' of selected attempts';node(row,'small',id==='funnel'?percentage(previous?value/previous:null)+' progressed':percentage(denominator?value/denominator:null)+' of calls');previous=value;}}
  function empty(box,title,message){const wrap=node(box,'div','','training-empty');node(wrap,'strong',title);node(wrap,'p',message);}
  function status(value){return td=>{const pill=node(td,'span',label(value),'training-status');pill.dataset.tone=['done','completed','training_invitation_delivered'].includes(value)?'positive':['failed','do_not_contact'].includes(value)?'negative':['pending','processing','partial','training_invitation_partial'].includes(value)?'warning':'neutral';};}
  function callDate(value){if(!value)return '—';const text=String(value),date=new Date(/(?:Z|[+-]\d{2}:\d{2})$/.test(text)?text:text+'Z');return Number.isNaN(date.getTime())?'—':new Intl.DateTimeFormat('en-GB',{timeZone:'Africa/Addis_Ababa',dateStyle:'medium',timeStyle:'short'}).format(date);}
  let detailEpoch=0, audioUrl='', activeAudio=null, reportRefreshTimer=null;
  function releaseAudio(){if(activeAudio){activeAudio.pause();activeAudio.removeAttribute('src');activeAudio.load();activeAudio=null;}if(audioUrl)URL.revokeObjectURL(audioUrl);audioUrl='';}
  $('intelligence-dialog').addEventListener('close',()=>{detailEpoch++;clearTimeout(reportRefreshTimer);releaseAudio();});
  function section(parent,title,cls=''){const s=node(parent,'section','',cls);node(s,'h3',title);return s;}
  function formatTime(seconds){return Math.floor(seconds/60)+':'+String(Math.floor(seconds%60)).padStart(2,'0');}
  async function callDetail(requestId){
    const campaign=context().campaign.campaign_id,token=++detailEpoch;
    const data=await api(path()+'/calls/'+encodeURIComponent(requestId));if(token!==detailEpoch||campaign!==context().campaign?.campaign_id)return;
    releaseAudio();const d=$('intelligence-dialog');d.replaceChildren();d.classList.add('training-call-dialog');d.setAttribute('aria-label','Individual call analysis');
    const heading=node(d,'header','','dialog-heading');const title=node(heading,'div');node(title,'p','CALL ANALYSIS','eyebrow');node(title,'h2',data.recipient||'Call analysis');button(heading,'Close',async()=>d.close());
    node(d,'p',callDate(data.created_at)+(data.duration_seconds!=null?' · '+formatTime(data.duration_seconds):''),'training-call-meta');status(data.outcome)(d);
    if(data.processing!=='done')node(d,'p',data.business?'Showing the last saved analysis. '+(['pending','processing'].includes(data.processing)?'An update is being prepared.':'The latest update could not be completed.'):(['pending','processing'].includes(data.processing)?'Analysis is being prepared.':'Analysis is not available yet.'),'training-processing');
    const business=data.business;
    if(business?.summary){node(d,'h3','Summary');node(d,'p',business.summary,'training-call-summary');}
    const findings=business?.findings||[];
    if(findings.length){const report=section(d,'Analysis');for(const text of findings)node(report,'p',text);}
    if(business?.follow_up?.length){const next=section(d,'Recommended follow-up'),list=node(next,'ul');business.follow_up.forEach(text=>node(list,'li',text));}
    const aiState=node(d,'p','','training-processing');aiState.setAttribute('role','status');
    const needsAIReport=business?.requires_ai_report||(!business&&data.transcript?.turns?.some(turn=>turn.role==='caller'&&turn.text?.trim()));
    if(!business?.summary&&!needsAIReport)aiState.textContent='No caller transcript is available for an AI-written analysis.';
    let updatedAIReportReady=false, upgradeQueued=false;
    const footer=node(d,'footer','','training-call-footer');
    const toggle=button(footer,'Transcript and recording',async()=>{content.hidden=!content.hidden;toggle.setAttribute('aria-expanded',String(!content.hidden));if(content.hidden&&activeAudio)activeAudio.pause();if(content.hidden&&updatedAIReportReady){await callDetail(requestId);return;}if(!content.hidden)await loadConversation();});
    toggle.className='secondary-button';toggle.setAttribute('aria-expanded','false');toggle.setAttribute('aria-controls','training-call-conversation');
    const content=node(footer,'div');content.id='training-call-conversation';content.hidden=true;let conversationPromise=null;
      async function loadConversation(){if(conversationPromise)return conversationPromise;conversationPromise=(async()=>{
        const audio=node(content,'audio');audio.controls=true;audio.preload='none';audio.setAttribute('aria-label','Call recording');activeAudio=audio;const state=node(content,'p','Loading saved recording…','muted');
        const turns=data.transcript?.turns||[];
        if(data.transcript?.warning)node(content,'p',data.transcript.warning,'muted');
        if(!turns.length)node(content,'p','Transcript unavailable.');
        turns.forEach((turn,index)=>{const row=node(content,'article','','training-transcript-turn');row.dataset.turn=index;row.tabIndex=-1;node(row,'strong',turn.role==='caller'?'Caller':'Agent');const seconds=turn.offset_seconds??turn.start_seconds;
          if(Number.isFinite(seconds)&&seconds>=0){if(turn.evidence_eligible!==false&&turn.alignment_status!=='unaligned')button(row,formatTime(seconds),async()=>{if(audio.readyState)audio.currentTime=seconds;else audio.addEventListener('loadedmetadata',()=>{audio.currentTime=seconds;},{once:true});});else node(row,'small',formatTime(seconds));}
          node(row,'p',turn.text);if(turn.evidence_eligible===false)node(row,'small','Recognition or alignment is uncertain. Verify against the recording.','muted');
        });
        try{const response=await request('/calls/'+encodeURIComponent(requestId)+'/audio');const blob=await response.blob();if(token!==detailEpoch||!d.open)return;audioUrl=URL.createObjectURL(blob);audio.src=audioUrl;audio.preload='metadata';state.textContent='';audio.onerror=()=>state.textContent='Saved recording is unavailable.';}catch(_){if(token===detailEpoch)state.textContent='Saved recording is unavailable. The transcript is still accessible.';}
      })();return conversationPromise;}
    if(!d.open)d.showModal();
    if(needsAIReport&&data.can_reprocess){
      aiState.textContent=business?.summary?'Updating the AI-written report. The previous AI summary remains visible.':'Preparing the AI-written summary and analysis…';
      async function pollAIReport(attempt=0){
        if(token!==detailEpoch||!d.open||campaign!==context().campaign?.campaign_id)return;
        try{
          const next=await api(path()+'/calls/'+encodeURIComponent(requestId));
          if(token!==detailEpoch||!d.open)return;
          if(next.business&&!next.business.requires_ai_report){
            updatedAIReportReady=true;
            if(content.hidden)await callDetail(requestId);else aiState.textContent='The AI report is ready. Collapse the transcript to display it.';
            return;
          }
          if(next.processing==='failed'){aiState.textContent='The AI report could not be updated. The previous saved report is preserved.';return;}
          if(next.processing==='done'&&next.business?.requires_ai_report&&!upgradeQueued){
            const upgrade=await api(path()+'/calls/'+encodeURIComponent(requestId)+'/ai-report','POST',{});
            upgradeQueued=upgrade.queued;
            if(upgrade.status==='failed'){aiState.textContent='The AI report could not be updated. The previous saved report is preserved.';return;}
          }
          if(attempt<40)reportRefreshTimer=setTimeout(()=>pollAIReport(attempt+1),3000);
          else aiState.textContent='AI analysis is still processing. Reopen this call to check its progress.';
        }catch(_){if(token===detailEpoch)aiState.textContent='AI analysis progress could not be loaded. Reopen this call to check again.';}
      }
      api(path()+'/calls/'+encodeURIComponent(requestId)+'/ai-report','POST',{}).then(result=>{
        if(token!==detailEpoch||!d.open)return;
        upgradeQueued=result.queued;
        if(result.status==='failed'){aiState.textContent='The AI report could not be updated. The previous saved report is preserved.';return;}
        reportRefreshTimer=setTimeout(()=>pollAIReport(),1500);
      }).catch(()=>{if(token===detailEpoch)aiState.textContent='The AI report could not be requested. The saved conversation remains available.';});
    }
  }
  function evidenceButtons(parent,item,data){const seen=new Set();for(const ref of item.evidence_refs||[]){const source=data.evidence_lookup?.[ref];if(source&&!seen.has(source.request_id)){seen.add(source.request_id);button(parent,'View supporting call',()=>callDetail(source.request_id));}}}
  function metricLabel(key){const parts=key.split('.');return parts.length===1?label(key):parts.slice(1).map(label).join(' · ');}
  function trustedMetrics(parent,item,data){const rows=(item.metric_refs||[]).map(key=>{const v=data.metric_catalog?.[key]??data.metrics?.[key];return v==null?null:metricLabel(key)+': '+(typeof v==='object'?`${v.numerator} / ${v.denominator} (${percentage(v.value)})`:v);}).filter(Boolean);if(rows.length)node(parent,'small',rows.join(' · '),'training-metric-note');}
  function renderSummary(data){
    const box=target('summary'),findings=target('findings'),busy=['pending','processing'].includes(data.state),refresh=$('training-summary-refresh');refresh.disabled=busy||!data.metrics.analyzed;refresh.textContent=busy?'Generating…':data.narrative?'Update summary':'Generate summary';
    $('training-findings-panel').hidden=!data.narrative?.findings.length;
    if(!data.narrative){empty(box,busy?'Your summary is being prepared':data.state==='failed'?'Summary could not be generated':!data.metrics.analyzed?'Awaiting validated analyses':'No summary yet',busy?'Statistics remain available while the summary is prepared.':data.state==='failed'?'Try again. Your call statistics remain available.':!data.metrics.analyzed?'No conclusions can be drawn from unanalyzed conversations.':'Generate an AI summary of the selected calls.');return;}
    node(box,'span',data.stale?'Earlier summary · newer call data available':busy?'Updating summary':'AI campaign summary','training-summary-status');
    if(data.generated_at)node(box,'small',`Updated ${callDate(data.generated_at)} · ${data.summary_metrics.analyzed} analyzed / ${data.summary_metrics.attempts} calls`,'training-metric-note');
    if(data.stale)node(box,'p',`This summary covers ${data.summary_metrics.attempts} earlier calls. The statistics and charts show the current selection.`,'training-processing');
    node(box,'p',data.narrative.executive_summary,'training-summary-lead');
    for(const item of data.narrative.findings){const card=node(findings,'section','','training-finding');node(card,'h3',item.topic);node(card,'p',item.observation);trustedMetrics(card,item,data);evidenceButtons(card,item,data);}
  }
  function renderQuestions(report){const box=target('questions');$('training-question-panel').hidden=!report.topics.length;const visible=report.topics.slice(0,7),remaining=report.topics.slice(7);function renderTopic(parent,t){const d=node(parent,'details','','training-topic'),head=node(d,'summary',`${label(t.topic)} · ${t.questions} questions · ${t.unresolved} unresolved`);head.title=`${t.calls} calls · ${t.unique_recipients} recipients · ${percentage(t.resolution_rate.value)} resolved`;node(d,'p',`${t.calls} calls · ${t.unique_recipients} recipients · ${percentage(t.resolution_rate.value)} adequately answered`,'muted');button(d,'Inspect topic calls',()=>selectFilter('question_topic',t.topic));const shownQuotes=new Set();for(const e of t.examples){const exampleKey=e.quote+'|'+e.answer_status;if(shownQuotes.has(exampleKey))continue;shownQuotes.add(exampleKey);const quote=node(d,'blockquote',e.quote,'training-quote');quote.lang='am';node(d,'p',`${label(e.answer_status)} · ${e.english_meaning}`);if(e.answer_summary)node(d,'p','Answer: '+e.answer_summary);else if(e.answer_quote){const answer=node(d,'blockquote',e.answer_quote,'training-quote');answer.lang='am';}button(d,'View call',()=>callDetail(e.request_id));}}visible.forEach(t=>renderTopic(box,t));if(remaining.length){const more=node(box,'details');node(more,'summary','More topics');remaining.forEach(t=>renderTopic(more,t));}}
  function renderOperations(report,summary){const material=target('material'),actions=target('followup'),advancedBox=target('advanced');const issues=Object.entries(report.critical_violations).filter(([,n])=>n);$('training-material-panel').hidden=!issues.length;for(const [kind,count]of issues){node(material,'h3',label(kind)+' · '+count+' recorded incidents');for(const e of report.critical_evidence[kind]||[])button(material,'Review incident',()=>callDetail(e.request_id));}
    const recommendations=summary.narrative?.recommendations||[];if(summary.stale&&recommendations.length)node(actions,'p','AI recommendations below belong to the earlier summary scope.','training-processing');$('training-followup-panel').hidden=!report.follow_up.length&&!recommendations.length;
    function renderTask(parent,task){const row=node(parent,'div','','training-followup');node(row,'strong',label(task.kind));node(row,'span',task.kind==='callback_requested'?'Requested · no linked schedule':label(task.status)+' · contact suppression');button(row,'View call',()=>callDetail(task.request_id));}
    report.follow_up.slice(0,5).forEach(task=>renderTask(actions,task));
    if(report.follow_up.length>5){const more=node(actions,'details');node(more,'summary',`${report.follow_up.length-5} more requested actions`);more.addEventListener('toggle',()=>{if(more.open&&!more.dataset.loaded){more.dataset.loaded='true';report.follow_up.slice(5).forEach(task=>renderTask(more,task));}});}
    for(const item of recommendations){const row=node(actions,'section','','training-finding');node(row,'h3',item.action);node(row,'p',item.reason);trustedMetrics(row,item,summary);evidenceButtons(row,item,summary);}
    node(advancedBox,'p',`${report.metrics.analyzed} / ${report.metrics.attempts} selected calls analyzed (${percentage(report.metrics.analysis_coverage.value)}). Unprocessed calls remain in totals.`);table(advancedBox,['Invitation component','Correct','Partial','Missing','Incorrect','Uncertain'],Object.entries(report.components).map(([part,v])=>[label(part),v.correct||0,v.partial||0,v.missing||0,v.incorrect||0,v.uncertain||0]));node(advancedBox,'p','Components include eligible invitation opportunities only. Unknown delivery is not confirmed omission. Invitation delivery does not establish attendance.');for(const [key,text]of Object.entries(report.definitions)){if(key!=='quality')node(advancedBox,'p',label(key)+': '+text);}table(advancedBox,['Connection outcome','Calls'],Object.entries(report.telephony_outcomes).map(([k,v])=>[label(k),v]));
  }
  async function refresh(force=false){const state=context();if(state.view!=='training-intelligence'||state.campaign?.config.purpose!=='post_orientation_sales_training')return;
    if(previousCampaign!==state.campaign.campaign_id){previousCampaign=state.campaign.campaign_id;offset=0;form.reset();stageInput.value='';form.elements.namedItem('count_unit').value='attempts';last='';}
    const q=filters(),signature=previousCampaign+q+offset;if(!force&&last===signature&&Date.now()-loadedAt<5000)return;last=signature;loadedAt=Date.now();const generation=++epoch;$('view-training-intelligence').setAttribute('aria-busy','true');$('training-report-state').dataset.error='false';$('training-report-state').textContent='Loading results…';
    try{const base=path();const results=await Promise.allSettled([api(base+'/overview?'+q),api(base+'/calls?'+q+'&offset='+offset+'&limit=25'),api(base+'/summary?'+q)]);if(results[0].status==='rejected')throw results[0].reason;const report=results[0].value,page=results[1].status==='fulfilled'?results[1].value:{items:[],total:0,unavailable:true},summary=results[2].status==='fulfilled'?results[2].value:{state:'failed',metrics:report.metrics,narrative:null};if(generation!==epoch||previousCampaign!==context().campaign?.campaign_id)return;
      $('training-campaign-scope').textContent=state.campaign.config.name||state.campaign.name||'Selected campaign';
      const m=target('metrics');for(const [key,title,note,filterKey,filterValue] of [['attempts','Call attempts','Selected immutable call requests','stage','attempts'],['connected','Connected calls',percentage(report.metrics.connection_rate.value)+' connection rate','stage','connected'],['unique_recipients_reached','Recipients reached','Distinct intended recipients · identity confirmed','identity','confirmed'],['orientation_confirmed','Orientation confirmed','Calls with permission and previous orientation','stage','orientation_attended'],['complete_invitations','Complete invitations','Correct content and matching delivery evidence','stage','invitation_completed'],['invitation_completion_rate','Invitation completion',`${report.metrics.complete_invitations} / ${report.metrics.eligible_invitation_opportunities} eligible calls`,'stage','eligible_for_invitation']]){const card=node(m,'article','','card');node(card,'p',title,'training-metric-label');const value=report.metrics[key];const metric=button(card,key==='invitation_completion_rate'?percentage(value.value):new Intl.NumberFormat('en-GB').format(value??0),()=>selectFilter(filterKey,filterValue));metric.className='training-metric training-kpi-button';metric.title=note;metric.setAttribute('aria-label',title+': '+metric.textContent+'. Inspect matching calls.');node(card,'small',note,'training-metric-note');}
      bars('funnel',report.funnel,report.metrics.attempts);bars('outcomes',report.conversation_outcomes,report.metrics.connected);const contactIssues=Object.entries(report.telephony_outcomes);if(contactIssues.length)node($('training-report-outcomes'),'p','Unconnected attempts: '+contactIssues.map(([kind,count])=>label(kind)+' '+count).join(' · '),'training-metric-note');
      table(target('trends'),['Date · Addis Ababa','Call attempts','Connected','Complete invitations'],report.trends.map(d=>[d.date,d.attempts,d.connected||0,d.completed_invitations||0]));renderSummary(summary);renderQuestions(report);renderOperations(report,summary);
      if(summaryTimer)clearTimeout(summaryTimer);if(['pending','processing'].includes(summary.state))summaryTimer=setTimeout(()=>action(()=>refresh(true)),5000);
      const calls=target('calls');if(page.items.length)table(calls,['Contact','Called at · UTC+3','Outcome','Invitation','Analysis',''],page.items.map(c=>[c.recipient,callDate(c.created_at),status(c.outcome),status(c.invitation),status(c.processing),td=>button(td,'View call',()=>callDetail(c.request_id))]));else empty(calls,page.unavailable?'Call records temporarily unavailable':'No calls in this selection',page.unavailable?'Your campaign statistics remain available. Refresh to retry loading individual calls.':'Try changing your filters or choose a different date range.');
      const pager=target('pagination');pager.hidden=Boolean(page.unavailable);node(pager,'span',`${page.total?offset+1:0}–${Math.min(offset+25,page.total)} of ${page.total}`);button(pager,'Previous',async()=>{offset=Math.max(0,offset-25);await refresh(true);}).disabled=!offset;button(pager,'Next',async()=>{offset+=25;await refresh(true);}).disabled=offset+25>=page.total;
      $('training-report-state').textContent=`${report.metrics.attempts} attempts · ${report.metrics.analyzed} analyzed (${percentage(report.metrics.analysis_coverage.value)}) · Updated ${callDate(new Date().toISOString())}${form.elements.namedItem("stage").value?" · Stage: "+label(form.elements.namedItem("stage").value):""}`;
    }catch(error){last='';$('training-report-state').dataset.error='true';$('training-report-state').textContent='Results could not be loaded. Use Refresh to try again. '+error.message;}finally{if(generation===epoch)$('view-training-intelligence').setAttribute('aria-busy','false');}
  }
  form.onsubmit=event=>{event.preventDefault();offset=0;action(()=>refresh(true));};
  $('training-report-refresh').onclick=()=>action(()=>refresh(true));
  $('training-filters-reset').onclick=()=>action(async()=>{form.reset();stageInput.value='';form.elements.namedItem('count_unit').value='attempts';advanced.open=false;offset=0;last='';await refresh(true);});
  $('training-export-print').onclick=()=>{$('training-export-menu').open=false;window.print();};
  for(const format of ['csv','xlsx'])$('training-export-'+format).onclick=()=>{$('training-export-menu').open=false;download(path()+'/export?'+filters()+'&format='+format,'training-analysis.'+format);};
  $('training-summary-refresh').onclick=()=>action(async()=>{await api(path()+'/summary?'+filters(),'POST',{});notice('Your campaign summary is being prepared.');await refresh(true);});
  return {refresh,openCall:callDetail};
};
