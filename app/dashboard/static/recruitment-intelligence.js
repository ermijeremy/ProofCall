/* Evidence-backed recruitment views. No call submission from this module. */
window.createRecruitmentIntelligence = function({api,action,notice,context,openCall,openCallback,download}) {
  const $=id=>document.getElementById(id), UI=window.RecruitmentUI;
  let offset=0,queueOffset=0,taskOffset=0,epoch=0,campaign='',signature='',tab='candidates',funnel='';
  const label=value=>String(value??'Unknown').replaceAll('_',' ').replace(/^./,s=>s.toUpperCase());
  const time=v=>v?new Date(v).toLocaleString():'—';
  function node(parent,tag,value='',cls=''){const n=document.createElement(tag);n.textContent=value;n.className=cls;parent.append(n);return n;}
  function button(parent,title,work){const n=node(parent,'button',title,'secondary-button');n.type='button';n.onclick=()=>action(work);return n;}
  function field(form,title,name,type='text',value=''){
    const wrap=node(form,'label',title),input=document.createElement('input');input.name=name;input.type=type;
    if(type==='checkbox')input.checked=Boolean(value);else input.value=value;wrap.append(input);return input;
  }
  function select(form,title,name,values,value){const wrap=node(form,'label',title),input=node(wrap,'select');input.name=name;
    for(const v of values){const option=node(input,'option',label(v));option.value=v;}input.value=value;return input;}
  function textarea(form,title,name,value,max=1000){const wrap=node(form,'label',title),input=node(wrap,'textarea');input.name=name;input.value=value||'';input.maxLength=max;input.rows=3;return input;}
  function dialog(title){const d=$('intelligence-dialog');d.replaceChildren();const h=node(d,'div','','dialog-heading');node(h,'h2',title);button(h,'Close',async()=>d.close());return d;}
  function show(d){d.showModal();}
  function route(){return '/campaigns/'+context().campaign.campaign_id+'/intelligence';}
  function filters(){const q=new URLSearchParams();
    for(const [key,id] of [['source','intelligence-source'],['device','intelligence-device']])if($(id).value)q.set(key,$(id).value);
    for(const [key,id] of [['start','intelligence-start'],['end','intelligence-end']])if($(id).value)q.set(key,$(id).value+'T00:00:00+03:00');
    return q;
  }
  function pager(parent,total,start,limit,work){const box=node(parent,'div','','pagination');node(box,'span',`${total?start+1:0}–${Math.min(start+limit,total)} of ${total}`,'small muted');
    const back=button(box,'Previous',()=>work(Math.max(0,start-limit)));back.disabled=start===0;
    const next=button(box,'Next',()=>work(start+limit));next.disabled=start+limit>=total;}
  function table(parent,columns){const scroll=node(parent,'div','','table-scroll'),t=node(scroll,'table','','contact-table'),tr=node(node(t,'thead'),'tr');columns.forEach(c=>node(tr,'th',c));return node(t,'tbody');}
  function empty(parent,message){node(parent,'p',message,'intelligence-empty muted');}
  function findingList(parent,value,sources={}){
    const dl=node(parent,'dl','','confirmation-facts');
    for(const key of ['identity_status','interest','invitation_status','conversation_status','callback_request','do_not_contact']){
      node(dl,'dt',label(key));const dd=node(dl,'dd',typeof value[key]==='boolean'?(value[key]?'Yes':'No explicit opt-out'):label(value[key]||'Not recorded'));
      if(sources[key])button(dd,'Source call',async()=>{$('intelligence-dialog').close();await openCall(sources[key]);});
    }
  }
  function profile(p){const d=dialog(p.name||'Candidate');node(d,'p',p.phone_number+' · '+p.contact_source,'muted');
    node(d,'h3','Contact summary');node(d,'p',p.summary);node(d,'p','Invitation delivery: '+label(p.invitation_delivery));
    node(d,'h3','Established findings');findingList(d,p.findings,p.field_sources);
    node(d,'p','Outcome: '+label(p.outcome));node(d,'h3','Last call attempt');
    node(d,'p',p.last_attempt?label(p.last_attempt.status)+' · '+time(p.last_attempt.created_at):'No call attempts');
    if(p.last_attempt)button(d,'Open last attempt',async()=>{d.close();await openCall(p.last_attempt.request_id);});
    if(p.outstanding_actions?.length){node(d,'h3','Outstanding actions');p.outstanding_actions.forEach(t=>node(d,'p',label(t.kind)+' · '+label(t.status)+' · '+(t.owner||'Unassigned')));button(d,'Open follow-ups',async()=>{d.close();context().navigate('followups');});}
    if(p.review_count)node(d,'p',`${p.review_count} call(s) need review. Unknown answers do not erase earlier findings.`,'callout');
    if(p.possible_duplicates.length){node(d,'h3','Possible shared-number contacts');
      node(d,'p','Matching telephone numbers do not establish that two contacts are the same person. Link only after verifying identity.','muted');
      p.possible_duplicates.forEach(id=>{node(d,'p',id,'small muted');button(d,'Link to this verified candidate',async()=>{
        d.close();const formDialog=dialog('Verify candidate link'),form=node(formDialog,'form');
        node(form,'p','This links campaign membership; historical calls stay unchanged.');const reason=textarea(form,'Reason for linking','reason','');reason.required=true;reason.minLength=10;
        const submit=node(form,'button','Link candidate','primary-button');submit.type='submit';form.onsubmit=e=>{e.preventDefault();const body={target_candidate_id:id,reason:reason.value};action(async()=>{await api(route()+'/candidates/'+p.lead_id+'/link','POST',body);formDialog.close();signature='';await refresh();notice('Candidate membership linked.');});};show(formDialog);
      });});}
    show(d);
  }
  async function review(requestId){const expectedCampaign=context().campaign?.campaign_id;const data=await api('/calls/'+requestId+'/intelligence');if(expectedCampaign!==context().campaign?.campaign_id)return;
    const d=dialog('Review recruitment findings');node(d,'p',`Version ${data.version||'pending'} · ${label(data.state)}`,'muted');
    const current=data.revisions[0];
    if(data.processing_error)node(d,'p',data.processing_error,'callout');
    button(d,'Refresh saved evidence',async()=>{await api('/calls/'+requestId+'/intelligence/refresh','POST',{});notice('Saved evidence queued for refresh. No call placed.');});
    if(current?.transcript?.message)node(d,'p',current.transcript.message,'callout');
    button(d,'Listen to the saved call',async()=>{d.close();await openCall(requestId);});
    if(current){current.issues.forEach(issue=>node(d,'p',issue,'callout'));
      node(d,'h3','Proposed findings (unverified)');findingList(d,current.claims);
      node(d,'h3','Transcript evidence');
      if(!current.evidence.length)node(d,'p','No verified evidence references. Listen to the recording.','muted');
      current.evidence.forEach(e=>node(d,'blockquote',`${label(e.field)} · ${e.role} · turn ${e.turn_index+1}: “${e.quote}”`));
      const transcript=node(d,'details');node(transcript,'summary','Saved transcript snapshot');
      current.transcript.turns?.forEach(t=>node(transcript,'p',`${t.index+1}. ${label(t.role)}: ${t.text}`));
      const provenance=node(d,'details');node(provenance,'summary','Analysis history and provenance');
      data.revisions.forEach(r=>node(provenance,'p',`${time(r.created_at)} · ${r.provenance.contract} · ${r.provenance.source} · ${r.id}`,'small muted'));
      data.decisions.forEach(r=>node(provenance,'p',`${time(r.created_at)} · ${r.actor}: ${r.reason}`));
    }
    if(!data.version){node(d,'p','Analysis is queued. Refresh when processing finishes.','callout');show(d);return;}
    node(d,'h3','Accept or correct after listening');const f=node(d,'form'),v=data.effective;
    select(f,'Recipient identity','identity_status',['unknown','confirmed','wrong_person'],v.identity_status);
    select(f,'Interest in sales','interest',['unknown','yes','no'],v.interest);
    select(f,'Invitation mentioned in conversation','invitation_status',['unknown','offered','not_offered'],v.invitation_status);
    textarea(f,'Explicit callback request (original wording)','callback_request',v.callback_request,500);
    field(f,'Explicit permanent opt-out','do_not_contact','checkbox',v.do_not_contact);
    select(f,'Conversation ending','conversation_status',['unknown','busy','permission_declined','stop_requested'],v.conversation_status||'unknown');
    textarea(f,'Factual summary','summary',v.summary);
    const reason=textarea(f,'Reason for accepting or correcting these findings','reason','');reason.required=true;reason.minLength=10;
    const attested=field(f,'I listened to the saved recording and verified these findings.','recording_reviewed','checkbox');attested.required=true;
    const save=node(f,'button','Save reviewed findings','primary-button');save.type='submit';
    f.onsubmit=e=>{e.preventDefault();const values=Object.fromEntries(new FormData(f));const findings={identity_status:values.identity_status,interest:values.interest,
      invitation_status:values.invitation_status,callback_request:values.callback_request,do_not_contact:attested.form.elements.do_not_contact.checked,
      conversation_status:values.conversation_status,summary:values.summary};
      const body={expected_version:data.version,findings,reason:values.reason,recording_reviewed:attested.checked};
      action(async()=>{await api('/calls/'+requestId+'/intelligence/review','POST',body);d.close();signature='';await refresh();notice('Reviewed findings saved with audit history.');});};show(d);
  }
  function editTask(task){const d=dialog('Update follow-up'),f=node(d,'form');node(f,'p',task.name+' · '+label(task.kind));node(f,'p',task.description);
    select(f,'Status','status',['open','in_progress','completed','cancelled'],['open','in_progress','completed','cancelled'].includes(task.status)?task.status:'open');
    field(f,'Owner','owner','text',task.owner).maxLength=80;
    const due=field(f,'Due time (UTC; 24-hour Gregorian date)','due','datetime-local',task.due_at?task.due_at.slice(0,16):'');
    const reason=textarea(f,'Reason for this update','reason','');reason.required=true;reason.minLength=5;
    const save=node(f,'button','Save follow-up','primary-button');save.type='submit';
    f.onsubmit=e=>{e.preventDefault();const values=Object.fromEntries(new FormData(f));const body={expected_version:task.version,status:values.status,owner:values.owner,due_at:values.due?values.due+':00Z':null,reason:values.reason};
      action(async()=>{await api(route()+'/follow-ups/'+task.id,'PUT',body);d.close();signature='';await refresh();notice('Follow-up updated.');});};show(d);
  }
  function renderOverview(data){const root=$('intelligence-overview');root.replaceChildren();
    const grid=node(root,'div','','stat-grid');
    for(const [title,value] of [['Candidates',data.candidate_count],['Call requests',data.call_requests],['Dialled (verified)',data.dialled],['Answered (verified)',data.answered]]){
      const card=node(grid,'div','','stat-card');node(card,'p',title,'muted');node(card,'strong',value);}
    const summary=node(root,'section','','panel');node(summary,'h2','Campaign summary');
    (data.report_summary||[]).filter(Boolean).forEach(line=>node(summary,'p',line));
    button(summary,'Download summary',async()=>download(route()+'/summary?'+filters(),'campaign-summary.txt'));
    if(data.generated_at)node(summary,'p','Updated '+time(data.generated_at),'small muted');
    node(root,'p',data.worker?.last_error|| (data.worker?.online?'Analysis worker online. Findings update after calls finish.':'Analysis worker is offline or starting. Saved findings remain available; new analyses wait.'),data.worker?.online?'small muted':'callout');
    const panel=node(root,'section','','panel');node(panel,'h2','Candidate funnel');node(panel,'p','Established findings within the selected campaign and filters. Invitation does not mean attendance.','muted');
    const stages=node(panel,'div','','intelligence-funnel');
    for(const [title,key] of [['Identity confirmed','identity_confirmed'],['Interested in sales','interested'],['Complete invitation (transport verified)','invitation_delivered']]){
      const stage=node(stages,'div');node(stage,'strong',data.funnel[key]);node(stage,'span',title);button(stage,'View candidates',async()=>{funnel=key;tab='candidates';offset=0;$('candidate-outcome').value='';context().navigate('candidates');await refresh(true);});}
    const rate=r=>r.denominator?`${(100*r.numerator/r.denominator).toFixed(1)}% (${r.numerator}/${r.denominator}; ${r.unknown} unknown)`:`Not established (${r.unknown} unknown)`;
    node(panel,'p',`Invitations outside the established-interest funnel: ${data.invited_without_established_interest}`,'small muted');
    node(panel,'p','Answer rate among known answer dispositions: '+rate(data.answer_rate));
    node(panel,'p','Interest among identity-confirmed candidates with a known answer: '+rate(data.interest_rate));
    node(panel,'p',`Mean measured connected duration: ${data.mean_connected_seconds==null?'Unavailable':data.mean_connected_seconds.toFixed(1)+' s'} · ${data.measured_duration_count} measurements`);
    const outcomes=node(root,'section','','panel');node(outcomes,'h2','Established candidate outcomes');
    const distribution=node(outcomes,'div','','intelligence-outcomes');
    Object.entries(data.outcomes).forEach(([key,count])=>{const row=node(distribution,'div');node(row,'span',label(key));button(row,String(count)+' · View candidates',async()=>{funnel='';tab='candidates';offset=0;$('candidate-outcome').value=key;context().navigate('candidates');await refresh(true);});});
    const quality=node(root,'section','','panel');node(quality,'h2','Analysis quality');
    const badges=node(quality,'div','','schedule-counts');Object.entries(data.quality).forEach(([k,v])=>node(badges,'span',label(k)+': '+v));
    button(quality,'Open review queue',async()=>{tab='reviews';context().navigate('candidates');await refresh(true);});
    node(root,'p',data.definitions,'small muted');
    for(const [id,values] of [['intelligence-source',data.sources],['intelligence-device',data.devices]]){
      const chosen=$(id).value;$(id).replaceChildren();const opt=node($(id),'option','All '+(id.endsWith('source')?'sources':'devices'));opt.value='';
      const all=new Set([...values,...(chosen?[chosen]:[])]);for(const v of all){const title=id.endsWith('device')?context().devices?.find(d=>d.id===v)?.label||'Phone · '+v.slice(-8):v;const opt=node($(id),'option',title);opt.value=v;}$(id).value=chosen;
    }
  }
  function renderCandidates(data){const root=$('intelligence-candidates');root.replaceChildren();
    if(funnel){node(root,'p','Funnel stage: '+label(funnel),'callout');button(root,'Clear funnel filter',async()=>{funnel='';offset=0;await refresh(true);});}
    if(!data.items.length)empty(root,'No candidates match this selection.');
    else{const body=table(root,['Candidate','Established outcome','Identity / interest','Last attempt','Review']);
      data.items.forEach(p=>{const tr=node(body,'tr'),name=node(tr,'td');button(name,p.name||p.phone_number,async()=>profile(p));node(name,'small',p.phone_number,'muted');
        node(tr,'td',label(p.outcome));node(tr,'td',label(p.findings.identity_status)+' / '+label(p.findings.interest));
        node(tr,'td',p.last_attempt?label(p.last_attempt.status)+' · '+time(p.last_attempt.created_at):'Not called');node(tr,'td',p.review_count?`${p.review_count} need review`:'—');});}
    pager(root,data.total,offset,50,async n=>{offset=n;await refresh(true);});
  }
  function renderQueue(data){const root=$('intelligence-review-queue');root.replaceChildren();
    if(!data.items.length)empty(root,'No calls awaiting review.');
    else{const body=table(root,['Candidate','Call','Analysis','Action']);data.items.forEach(p=>{const tr=node(body,'tr');node(tr,'td',p.name);node(tr,'td',time(p.created_at)+' · '+label(p.status));node(tr,'td',label(p.state));button(node(tr,'td'),'Review findings',()=>review(p.request_id));});}
    pager(root,data.total,queueOffset,50,async n=>{queueOffset=n;await refresh(true);});
  }
  function renderTasks(data){const root=$('intelligence-follow-ups');root.replaceChildren();
    if(!data.items.length)empty(root,'No follow-ups match this selection. Requested callbacks, incomplete invitations and contact verification appear here.');
    else{const body=table(root,['Candidate / follow-up','Status','Owner / due','Actions']);data.items.forEach(t=>{const tr=node(body,'tr'),who=node(tr,'td');node(who,'strong',t.name);node(who,'p',label(t.kind));node(who,'p',t.description,'small muted');
      node(tr,'td',label(t.status));node(tr,'td',(t.owner||'Unassigned')+' · '+time(t.due_at));const actions=node(tr,'td');
      button(actions,'Source call',async()=>openCall(t.source_call_id));button(actions,'Update',async()=>editTask(t));
      button(actions,'History',async()=>{const data=await api(route()+'/follow-ups/'+t.id+'/history');const d=dialog('Follow-up history');node(d,'p',t.name+' · '+label(t.kind),'muted');
        if(!data.items.length)node(d,'p','No recorded changes yet.');data.items.forEach(r=>{const item=node(d,'article','','scheduled-job');node(item,'strong',time(r.created_at)+' · '+r.actor);node(item,'p',r.reason);node(item,'p',label(r.before.status||'Created')+' → '+label(r.after.status||'Recorded'));node(item,'p','Owner: '+(r.after.owner||'Unassigned')+' · Due: '+time(r.after.due_at));});show(d);});
      if(t.kind==='callback'&&['open','in_progress'].includes(t.status)&&!t.schedule_run_id)button(actions,'Create schedule draft',async()=>openCallback(t));
      if(t.schedule_run_id)button(actions,'View schedule',async()=>context().navigate('schedules'));});}
    pager(root,data.total,taskOffset,50,async n=>{taskOffset=n;await refresh(true);});
  }
  async function refresh(force=false){const state=context();if(!state.campaign||!['overview','candidates','followups'].includes(state.view))return;
    if(campaign!==state.campaign.campaign_id){campaign=state.campaign.campaign_id;offset=queueOffset=taskOffset=0;signature='';funnel='';epoch++;}
    const sequence=++epoch,view=state.view,base=route();let endpoint;
    if(view==='overview')endpoint=base+'/overview?'+filters();
    else if(view==='followups'){const q=new URLSearchParams({offset:taskOffset,limit:50,status:$('followup-status').value,owner:$('followup-owner').value});endpoint=base+'/follow-ups?'+q;}
    else if(tab==='reviews')endpoint=base+'/review-queue?offset='+queueOffset+'&limit=50';
    else{const q=filters();q.set('offset',offset);q.set('limit',50);q.set('search',$('candidate-search').value);q.set('outcome',$('candidate-outcome').value);if(funnel)q.set('funnel',funnel);endpoint=base+'/candidates?'+q;}
    try{const data=await api(endpoint);if(sequence!==epoch||context().view!==view)return;
      const next=JSON.stringify([view,tab,data]);if(!force&&signature===next)return;signature=next;
      if(view==='overview')renderOverview(data);else if(view==='followups')renderTasks(data);else{ $('intelligence-candidates').hidden=tab!=='candidates';$('intelligence-review-queue').hidden=tab!=='reviews';
        document.querySelectorAll('[data-intelligence-tab]').forEach(n=>{n.classList.toggle('active',n.dataset.intelligenceTab===tab);n.setAttribute('aria-selected',String(n.dataset.intelligenceTab===tab));});
        tab==='reviews'?renderQueue(data):renderCandidates(data);}
      $('intelligence-error').hidden=true;
    }catch(e){if(sequence===epoch){$('intelligence-error').hidden=false;$('intelligence-error').textContent=e.message;}}
  }
  for(const id of ['candidate-outcome','intelligence-source','intelligence-device','intelligence-start','intelligence-end','followup-status'])$(id).onchange=()=>{offset=taskOffset=0;action(()=>refresh(true));};
  let timer;for(const id of ['candidate-search','followup-owner'])$(id).oninput=()=>{clearTimeout(timer);timer=setTimeout(()=>{offset=taskOffset=0;action(()=>refresh(true));},300);};
  document.querySelectorAll('[data-intelligence-tab]').forEach(n=>n.onclick=()=>{tab=n.dataset.intelligenceTab;action(()=>refresh(true));});
  $('intelligence-refresh').onclick=()=>action(()=>refresh(true));
  $('intelligence-export').onclick=()=>download(route()+'/export?'+filters(),'recruitment-intelligence.csv');
  return {refresh,review};
};
