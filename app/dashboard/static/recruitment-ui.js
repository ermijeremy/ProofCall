/* Shared accessible confirmations and notifications for the recruitment console. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const dialog = $('action-dialog');
  let pending = null, timer, lastTrigger;
  document.addEventListener('click', event => {
    if (!dialog.contains(event.target)) lastTrigger = event.target.closest('button,a,input');
  }, true);
  function finish(accepted) {
    if (!pending) return;
    const {resolve, trigger} = pending; pending = null;
    dialog.close(); resolve(accepted);
    setTimeout(() => { if(trigger?.isConnected && !trigger.disabled) trigger.focus(); }, 0);
  }
  $('action-confirm').onclick = () => finish(true);
  $('action-cancel').onclick = () => finish(false);
  $('action-close').onclick = () => finish(false);
  dialog.addEventListener('cancel', event => {event.preventDefault(); finish(false);});
  dialog.addEventListener('close', () => {if(pending && !dialog.open) finish(false);});
  function confirm(options) {
    if (pending) return Promise.resolve(false);
    const {title, message, confirmLabel='Continue', danger=false, details=[]} = options;
    $('action-title').textContent = title;
    $('action-message').textContent = message;
    $('action-confirm').textContent = confirmLabel;
    $('action-confirm').className = danger ? 'danger-button' : 'primary-button';
    $('action-symbol').textContent = danger ? '!' : '?';
    dialog.dataset.danger = String(danger);
    const list=$('action-details'); list.replaceChildren(); list.hidden=!details.length;
    for(const [name,value] of details) {
      const dt=document.createElement('dt'), dd=document.createElement('dd');
      dt.textContent=name;dd.textContent=value;list.append(dt,dd);
    }
    for(const node of dialog.querySelectorAll('button')) node.disabled=false;
    const trigger=lastTrigger || document.activeElement;
    $('demo-notice').hidden=true; clearTimeout(timer);
    return new Promise(resolve => {
      pending={resolve,trigger};dialog.showModal();$('action-cancel').focus();
    });
  }
  function notify(message, {error=false}={}) {
    const toast=$('demo-notice'); clearTimeout(timer);
    $('notice-title').textContent=error?'Action needed':'Success';
    $('notice-message').textContent=message;
    $('notice-symbol').textContent=error?'!':'✓';
    toast.dataset.error=String(error);
    toast.setAttribute('role',error?'alert':'status');
    toast.setAttribute('aria-live',error?'assertive':'polite');
    toast.hidden=false;
    if(!error) timer=setTimeout(()=>toast.hidden=true,7000);
  }
  $('notice-dismiss').onclick=()=>{$('demo-notice').hidden=true;clearTimeout(timer);};
  window.RecruitmentUI={confirm,notify};
})();
