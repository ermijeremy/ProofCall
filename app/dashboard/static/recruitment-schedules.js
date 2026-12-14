/* Scheduled calling controls. Credentials and dispatch stay in the server. */
window.createRecruitmentSchedules = function ({api, context, action, notice, openCall, confirm, showSchedules}) {
  const $ = id => document.getElementById(id);
  const PAGE_SIZE=6;
  const stateLabel={pending:'Waiting',retry_wait:'Retry scheduled',accepted:'In progress',preparing:'Preparing',processing:'Processing',completed:'Completed',failed:'Failed',cancelled:'Cancelled',suppressed:'Skipped',expired:'Expired',needs_review:'Needs review'};
  let runs = [], worker = {}, offset = 0, total = 0, preview = null, selection = null;
  let callbackTask = null;
  let editing = null, selectedRun = null, jobOffset = 0, jobTotal = 0, rendered = '';
  function text(parent, tag, value, cls='') {
    const node = document.createElement(tag); node.textContent = value ?? '';
    node.className = cls; parent.append(node); return node;
  }
  function button(parent, title, work) {
    const node = text(parent, 'button', title, 'secondary-button'); node.type='button';
    node.onclick=()=>action(work); return node;
  }
  function displayTime(value, timezone) {
    return new Intl.DateTimeFormat(undefined,{timeZone:timezone,dateStyle:'medium',timeStyle:'short'}).format(new Date(value));
  }
  function wallTime(instant, timezone) {
    return new Intl.DateTimeFormat('sv-SE', {timeZone:timezone, year:'numeric',month:'2-digit',day:'2-digit',
      hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(instant).replace(' ','T');
  }
  const form=$('schedule-form');
  ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].forEach((day, index)=>{
    const label=text($('schedule-weekdays'),'label','', 'check-label');
    const checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.name='weekdays';
    checkbox.value=String(index);checkbox.defaultChecked=index<5;checkbox.checked=index<5;label.append(checkbox,document.createTextNode(day));
  });
  function resetPreview() {
    preview=null;$('schedule-preview').hidden=true;
    $('schedule-save').textContent=editing?'Save draft changes':'Preview schedule';
  }
  form.addEventListener('input',resetPreview);
  form.addEventListener('change',resetPreview);
  function controls(busy=false) {
    $('jobs-prev').disabled=busy||jobOffset===0;$('jobs-next').disabled=busy||jobOffset+50>=jobTotal;
    $('runs-prev').disabled=busy||offset===0;$('runs-next').disabled=busy||offset+PAGE_SIZE>=total;
    const state=context();
    $('schedule-create').disabled=busy||!state.campaign?.assistant_id||state.dirty;
    $('schedule-all').disabled=busy||!state.campaign?.assistant_id||state.dirty;
    $('schedule-contact').disabled=busy||!state.campaign?.assistant_id||state.dirty||!state.lead||state.lead.do_not_contact||!state.lead.contact_permission;
    for(const node of document.querySelectorAll('#scheduled-runs button')) node.disabled=busy||node.dataset.unavailable==='true';
  }
  function open(all, task=null) {
    callbackTask=task;
    const state=context();
    if(task) state.lead={lead_id:task.lead_id,name:task.name}; if(!state.campaign?.assistant_id||state.dirty) return notice('Save and prepare the campaign first.',true);
    if(!all&&!state.lead) return notice('Select a contact first.',true);
    selection={campaignId:state.campaign.campaign_id, all_eligible:all, lead_ids:all?[]:[state.lead.lead_id],
      gateway_group_id:state.pool||'',gateway_id:state.device||''};
    editing=null;form.reset();form.elements.timezone.value='Africa/Addis_Ababa';
    form.elements.start_at.value=wallTime(new Date(Date.now()+10*60000),form.elements.timezone.value);
    form.elements.expires_at.value=wallTime(new Date(Date.now()+7*86400000),form.elements.timezone.value);
    $('schedule-title').textContent=all?'Schedule campaign contacts':'Schedule this contact';
    $('schedule-selection').textContent=(all?'All eligible contacts in this campaign':state.lead.name)+' · Caller: '+(state.deviceLabel||'Automatic');
    resetPreview();const error=$('schedule-dialog').querySelector('.dialog-notice');if(error)error.hidden=true;$('schedule-dialog').showModal();
  }
  $('schedule-create').onclick=()=>open(true);
  $('schedule-all').onclick=()=>open(true);$('schedule-contact').onclick=()=>open(false);
  form.onsubmit=event=>{event.preventDefault();
    const values=Object.fromEntries(new FormData(form));
    const body={...selection,...values,weekdays:[...form.querySelectorAll('[name=weekdays]:checked')].map(n=>Number(n.value)),
      max_concurrent:Number(values.max_concurrent),max_attempts:Number(values.max_attempts),retry_minutes:Number(values.retry_minutes)};
    delete body.campaignId;
    action(async()=>{
    if(editing) {
      await api('/schedule-runs/'+editing.id+'?expected_revision='+editing.revision,'PUT',body);
      $('schedule-dialog').close();await refresh();notice('Draft schedule updated. No calls placed.');return;
    }
    if(!preview) {
      const result=await api('/campaigns/'+selection.campaignId+'/schedule-runs/preview','POST',body);
      preview={body:{...body,lead_ids:result.lead_ids,all_eligible:false,gateway_group_id:result.gateway_group_id}};
      $('schedule-preview').textContent=`${result.eligible_count} eligible contacts; ${result.skipped_count} skipped. First permitted call ${displayTime(result.first_call_at,result.timezone)}; expiry ${displayTime(result.expires_at,result.timezone)}. Time zone: ${result.timezone}. Save a draft, then approve it separately.`;
      $('schedule-preview').hidden=false;$('schedule-save').textContent='Save draft for '+result.eligible_count+' contacts';return;
    }
    if(callbackTask) await api('/campaigns/'+selection.campaignId+'/intelligence/follow-ups/'+callbackTask.id+'/schedule-draft','POST',{expected_version:callbackTask.version,schedule:preview.body});
    else await api('/campaigns/'+selection.campaignId+'/schedule-runs','POST',preview.body);
    $('schedule-dialog').close();$('scheduled-panel').open=true;showSchedules();offset=0;await refresh();notice('Draft saved. Approve the schedule separately to enable automatic dispatch.');
  });};
  async function mutate(run, kind) {
    const approved=kind==='activate';
    const title=approved?(run.status==='paused'?'Resume this schedule?':'Approve this schedule?'):
      kind==='pause'?'Pause this schedule?':'Cancel pending calls?';
    const message=approved?`${run.total} contact${run.total===1?'':'s'} are included. Calls start when due, within the calling window, and when an authorized phone is available.`:
      kind==='pause'?'New calls will wait until you resume. Calls already being submitted or connected continue.':
      'Contacts that have not been submitted will be cancelled. Calls already being submitted or connected continue.';
    if(!(await confirm({title,message,confirmLabel:approved?(run.status==='paused'?'Resume schedule':'Approve schedule'):
      kind==='pause'?'Pause schedule':'Cancel pending calls',danger:kind==='cancel',details:approved?[
        ['First allowed call',displayTime(run.first_call_at||run.start_at,run.options.timezone)],['Calling window',run.options.window_start+' – '+run.options.window_end],
        ['Time zone',run.options.timezone],['Concurrency',String(run.options.max_concurrent)+(run.options.max_concurrent===1?' call at a time':' calls at a time')],
        ['Caller',run.options.gateway_id?'Selected phone · '+run.options.gateway_id.slice(-8):'Any available phone in the saved pool']
      ]:[]}))) return;
    await api('/schedule-runs/'+run.id+'/action','POST',{action:kind,expected_revision:run.revision,confirmed:true});
    await refresh();
    notice(approved?'Schedule approved. Calls will start when due and within the calling window.':
      kind==='pause'?'Schedule paused. New calls will wait until you resume.':'Pending calls cancelled.');
  }

  function edit(run) {
    callbackTask=null;editing=run;selection={...run.options,all_eligible:true,lead_ids:[]};
    $('schedule-title').textContent='Edit draft schedule';$('schedule-selection').textContent='Contacts and caller route stay fixed. No calls have been submitted.';
    for(const name of ['timezone','window_start','window_end','max_concurrent','max_attempts','retry_minutes'])form.elements[name].value=run.options[name];
    form.elements.start_at.value=wallTime(new Date(run.start_at),run.options.timezone);
    form.elements.expires_at.value=wallTime(new Date(run.expires_at),run.options.timezone);
    for(const box of form.querySelectorAll('[name=weekdays]'))box.checked=run.options.weekdays.includes(Number(box.value));
    // Only schema fields, never the run's internal identity/metadata.
    delete selection.start_at;delete selection.expires_at;
    resetPreview();const error=$('schedule-dialog').querySelector('.dialog-notice');if(error)error.hidden=true;$('schedule-dialog').showModal();
  }
  async function jobs() {
    const result=await api('/schedule-runs/'+selectedRun.id+'/jobs?offset='+jobOffset+'&limit=50');
    jobTotal=result.total;const target=$('schedule-jobs');target.replaceChildren();
    $('schedule-jobs-count').textContent=`${jobOffset+1}–${Math.min(jobOffset+result.jobs.length,result.total)} of ${result.total}`;
    for(const job of result.jobs) {
      const row=text(target,'article','', 'scheduled-job');
      text(row,'strong',job.name+' · '+job.phone_number);text(row,'p',(stateLabel[job.status]||job.status)+' · due '+displayTime(job.due_at,selectedRun.options.timezone)+' · '+selectedRun.options.timezone);
      if(job.last_error)text(row,'p',job.last_error,'small muted');
      for(const attempt of job.attempts)button(row,'Attempt '+attempt.number+' · '+attempt.status,async()=>{
        $('schedule-jobs-dialog').close();await openCall(selectedRun.campaign_id,attempt.request_id);
      });
    }
    $('jobs-prev').disabled=jobOffset===0;$('jobs-next').disabled=jobOffset+50>=result.total;
  }
  $('jobs-prev').onclick=()=>action(async()=>{jobOffset=Math.max(0,jobOffset-50);await jobs();});
  $('jobs-next').onclick=()=>action(async()=>{jobOffset+=50;await jobs();});
  async function refresh() {
    const result=await api('/schedule-runs?offset='+offset+'&limit='+PAGE_SIZE);runs=result.runs;worker=result.worker;total=result.total??runs.length;
    $('schedule-worker-status').textContent=!worker.enabled?'Automatic calling is disabled. You can prepare drafts; an administrator must enable the dedicated worker after pilot acceptance.':
      worker.last_error?'Scheduler error: '+worker.last_error:worker.online?'Scheduler worker online. Approved schedules run without keeping this page open.':'Scheduler worker offline. Due calls wait; check the worker service.';
    $('schedule-worker-status').dataset.state=!worker.enabled?'disabled':worker.last_error||!worker.online?'error':'ready';
    $('runs-page').textContent=`${total} schedule${total===1?'':'s'} · Page ${Math.floor(offset/PAGE_SIZE)+1} of ${Math.max(1,Math.ceil(total/PAGE_SIZE))}`;
    if($('schedule-jobs-dialog').open) await jobs();
    const signature=JSON.stringify({runs,enabled:worker.enabled,online:worker.online});
    if(signature===rendered){controls();return;}rendered=signature;
    const target=$('scheduled-runs');target.replaceChildren();
    if(!runs.length)text(target,'p','No schedules yet. Schedule one contact or the campaign from the call desk.','muted');
    for(const run of runs) {
      const card=text(target,'article','', 'schedule-run');card.dataset.runId=run.id;
      card.dataset.status=run.status;
      const failures=(run.counts.failed||0)+(run.counts.needs_review||0);
      const finished=run.status==='completed';
      const status=finished&&failures?'Finished with issues':{draft:'Draft',active:'Active',paused:'Paused',completed:'Completed',cancelled:'Cancelled'}[run.status]||run.status;
      const heading=text(card,'div','', 'schedule-card-heading');
      text(heading,'strong',run.title||'Scheduled calls');
      const badge=text(heading,'span',status,'schedule-status');
      badge.dataset.tone=failures&&finished?'error':run.status;
      const timing=text(card,'div','', 'schedule-timing');
      text(timing,'span','FIRST ALLOWED CALL','eyebrow');text(timing,'p',displayTime(run.first_call_at||run.start_at,run.options.timezone));
      text(timing,'small',`Until ${displayTime(run.expires_at,run.options.timezone)} · ${run.options.timezone}`,'muted');
      const facts=text(card,'div','', 'schedule-facts');
      text(facts,'span',`${run.total} contact${run.total===1?'':'s'}`);
      text(facts,'span',`${run.options.window_start}–${run.options.window_end}`);
      text(facts,'span',`up to ${run.options.max_concurrent} concurrent`);
      text(facts,'span',`${run.options.max_attempts} attempt${run.options.max_attempts===1?'':'s'} per contact`);
      const done=Object.entries(run.counts).filter(([key])=>['completed','failed','cancelled','suppressed','expired','needs_review'].includes(key)).reduce((n,[,count])=>n+count,0);
      const progress=document.createElement('progress');progress.max=Math.max(1,run.total);progress.value=done;
      progress.setAttribute('aria-label',`${done} of ${run.total} contacts finished`);card.append(progress);
      const counts=text(card,'div','', 'schedule-counts');
      for(const [key,count] of Object.entries(run.counts)) text(counts,'span',`${stateLabel[key]||key}: ${count}`);
      if(run.last_error)text(card,'p',finished&&failures?`${failures} call${failures===1?'':'s'} need review. Open contacts and attempts to inspect the results.`:run.last_error,'callout');
      const actions=text(card,'div','', 'button-row');
      if(['draft','paused'].includes(run.status)) {
        const activate=button(actions,run.status==='paused'?'Resume':'Approve schedule',()=>mutate(run,'activate'));
        activate.className='primary-button';activate.dataset.unavailable=String(!worker.enabled);activate.disabled=!worker.enabled;
      }
      if(run.status==='active')button(actions,'Pause new calls',()=>mutate(run,'pause'));
      if(run.status==='draft')button(actions,'Edit draft',async()=>edit(run));
      if(!['completed','cancelled'].includes(run.status)){const cancel=button(actions,'Cancel unsubmitted',()=>mutate(run,'cancel'));cancel.classList.add('text-danger');}
      text(card,'small','Schedule '+run.id.slice(-8),'schedule-reference');
      button(actions,'Contacts and attempts',async()=>{selectedRun=run;jobOffset=0;await jobs();$('schedule-jobs-dialog').showModal();});
    }
    $('runs-prev').disabled=offset===0;$('runs-next').disabled=offset+PAGE_SIZE>=total;
    controls();
  }
  $('runs-prev').onclick=()=>action(async()=>{offset=Math.max(0,offset-PAGE_SIZE);await refresh();});
  $('runs-next').onclick=()=>action(async()=>{offset+=PAGE_SIZE;await refresh();});
  return {refresh,controls,openCallback:task=>open(false,task)};
};
