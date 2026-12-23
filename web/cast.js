/* Server-owned casting UI, also loaded by existing Android installations. */
(() => {
  'use strict';
  let picker, current, discovery, pending = false, returnFocus, wrappedPlayer;
  const castIcon = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 8V5h18v14h-8M3 12a9 9 0 0 1 9 9M3 16a5 5 0 0 1 5 5"/><circle cx="3" cy="21" r=".8" fill="currentColor" stroke="none"/></svg>';
  const text = value => String(value ?? '');
  const escape = value => text(value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const time = value => { const n=Math.floor(Math.max(0,Number(value)||0));return n>=3600 ? `${Math.floor(n/3600)}:${String(Math.floor(n%3600/60)).padStart(2,'0')}:${String(n%60).padStart(2,'0')}` : `${Math.floor(n/60)}:${String(n%60).padStart(2,'0')}`; };
  const resumable = item => !item.watched && Number(item.position)>5;
  const pause = ms => new Promise(resolve=>setTimeout(resolve,ms));
  // Opening Reel on a TV can include pairing it once (a code typed here), so allow a few minutes.
  const LAUNCH_LIMIT = 330000;
  function handleBack() {
    if (!picker?.open) return false;
    picker.close();return true;
  }
  function installBackHook() {
    const player=window.ReelPlayerUi;
    if (!player || player===wrappedPlayer) return;
    // Older APKs call this public hook before checking other dialogs.
    wrappedPlayer=Object.freeze({...player,handleBack:()=>handleBack() || player.handleBack()});
    window.ReelPlayerUi=wrappedPlayer;
  }
  // Window capture runs before the player's document-level Escape handler.
  window.addEventListener('keydown',event=>{
    if (event.key==='Escape' && picker?.open) {
      event.preventDefault();event.stopImmediatePropagation();handleBack();
    }
  },true);
  function decorate(item) {
    if (!['movies','tv'].includes(item.kind)) return;
    installBackHook();
    const host=document.querySelector('#detail-body .reel-detail-actions') || document.querySelector('#detail-body .actions');
    if (!host || host.querySelector('.reel-cast-button')) return;
    const button=document.createElement('button');button.type='button';button.className='secondary reel-cast-button';
    button.innerHTML=castIcon+'<span>Cast to TV</span>';button.onclick=()=>open(item,button);
    const play=host.querySelector('#detail-play');if(play)play.after(button);else host.append(button);
  }
  function createPicker() {
    if(picker)return;
    picker=document.createElement('dialog');picker.id='reel-cast-picker';
    picker.setAttribute('aria-labelledby','reel-cast-title');document.body.append(picker);
    picker.addEventListener('cancel',event=>{event.preventDefault();event.stopImmediatePropagation();picker.close();});
    picker.addEventListener('close',()=>{
      discovery?.abort();discovery=null;
      if(returnFocus?.isConnected && (!returnFocus.closest('dialog') || returnFocus.closest('dialog').open))returnFocus.focus({preventScroll:true});
    });
  }
  function syncControls() {
    if(!current || !picker)return;
    for(const button of picker.querySelectorAll('[data-cast-device]'))button.disabled=pending || current.completed || button.dataset.unavailable==='true';
    for(const button of picker.querySelectorAll('[data-cast-position]'))button.disabled=pending || current.completed;
    const parts=picker.querySelector('#reel-cast-part');if(parts)parts.disabled=pending || current.completed;
    for(const field of picker.querySelectorAll('#reel-cast-code input,#reel-cast-code button'))field.disabled=!current.codeWanted;
    picker.querySelector('#reel-cast-refresh').disabled=pending || current.loading || current.completed;
    picker.querySelector('#reel-cast-close').textContent=current.completed?'Done':'Close';
    picker.setAttribute('aria-busy',String(pending || current.loading));
  }
  function showPosition() {
    const host=picker.querySelector('#reel-cast-position'),part=current.part;
    current.position=resumable(part)?Math.max(0,Number(part.position)||0):0;
    host.innerHTML=resumable(part)?`<p class="reel-cast-label">Start watching</p><div class="reel-cast-position-options"><button class="secondary" type="button" data-cast-position="resume" aria-pressed="true">Resume at ${escape(time(part.position))}</button><button class="secondary" type="button" data-cast-position="start" aria-pressed="false">Start from beginning</button></div>`:'<p class="small muted">Starts from the beginning.</p>';
    for(const button of host.querySelectorAll('button'))button.onclick=()=>{
      if(pending || current.completed)return;
      current.position=button.dataset.castPosition==='resume'?Math.max(0,Number(current.part.position)||0):0;
      for(const other of host.querySelectorAll('button'))other.setAttribute('aria-pressed',String(button===other));
    };
    syncControls();
  }
  function renderDevices(value) {
    const host=picker.querySelector('#reel-cast-devices');host.replaceChildren();
    const devices=Array.isArray(value.devices)?value.devices.filter(device=>device && typeof device.id==='string' && device.id):[];
    picker.querySelector('#reel-cast-status').textContent=value.message || (devices.length?'Choose a TV to start watching.':'No TVs found. To add a TV, open Reel on it and sign in with your account, then refresh.');
    for(const device of devices){
      const button=document.createElement('button');button.type='button';button.className='reel-cast-device';
      button.dataset.castDevice=device.id;button.dataset.unavailable=String(device.available===false);
      button.innerHTML=castIcon+'<span><strong></strong><small></small></span><span class="reel-cast-device-state"></span>';
      button.querySelector('strong').textContent=device.name || 'TV';
      button.querySelector('small').textContent=device.detail || (device.available===false?'Open Reel on the TV and check that it is signed in, then refresh.':device.kind || 'Ready to cast');
      // A TV that is on but showing something else gets Reel opened on it first.
      button.querySelector('.reel-cast-device-state').textContent=device.available===false?'Unavailable':device.launch===true?'Open & play':'Play';
      button.onclick=()=>send(device);host.append(button);
    }
    syncControls();
  }
  async function refresh() {
    if(pending || current.completed)return;
    discovery?.abort();const request=new AbortController();discovery=request;const state=current;
    state.loading=true;picker.querySelector('#reel-cast-status').textContent='Looking for your TVs…';
    picker.querySelector('#reel-cast-error').textContent='';picker.querySelector('#reel-cast-devices').replaceChildren();syncControls();
    let timedOut=false;const timer=setTimeout(()=>{timedOut=true;request.abort();},20000);
    try{
      const value=await api('/api/cast/devices','GET',undefined,request.signal);
      if(current!==state || discovery!==request || !picker.open)return;
      renderDevices(value);
    }catch(error){
      if(current!==state || discovery!==request || !picker.open)return;
      picker.querySelector('#reel-cast-status').textContent='TV list unavailable.';
      picker.querySelector('#reel-cast-error').textContent=timedOut?'The search took too long. Check your server connection and refresh.':error.message || 'Unable to find your TVs. Try Refresh TVs.';
    }finally{
      clearTimeout(timer);state.loading=false;
      if(current===state && discovery===request){discovery=null;syncControls();}
    }
  }
  function showLaunch(state,value) {
    if(current!==state)return;
    picker.querySelector('#reel-cast-status').textContent=text(value?.message) || 'Opening Reel on the TV…';
    const form=picker.querySelector('#reel-cast-code'),asking=value?.state==='code';
    if(asking && !state.codeWanted){
      form.hidden=false;state.codeWanted=true;syncControls();
      const input=form.querySelector('input');input.value='';input.focus();
    }else if(!asking){form.hidden=true;state.codeWanted=false;syncControls();}
  }
  // Follow a TV that is opening Reel until it starts the title, fails, or gives up.
  async function follow(state,commandId) {
    const url='/api/cast/launch/'+encodeURIComponent(commandId),started=Date.now();let failures=0;
    while(current===state){
      await pause(1500);
      if(current!==state)return;
      let value;
      try{value=await api(url,'GET');failures=0;}
      catch(error){
        if(error.status===404 || ++failures>=5){finishLaunch(state,'failed',error.status===404?'This cast is no longer available.':'Lost contact with the Reel server.');return;}
        continue;
      }
      if(['delivered','failed','expired'].includes(value?.state)){finishLaunch(state,value.state,value.message);return;}
      showLaunch(state,value);
      if(Date.now()-started>LAUNCH_LIMIT){finishLaunch(state,'expired','The TV took too long to open Reel.');return;}
    }
  }
  function finishLaunch(state,result,message) {
    if(current!==state)return;
    picker.querySelector('#reel-cast-code').hidden=true;state.codeWanted=false;state.launch=null;
    if(result==='delivered'){
      state.completed=true;picker.querySelector('#reel-cast-status').textContent=text(message) || 'Playing on your TV.';
    }else{
      picker.querySelector('#reel-cast-status').textContent='Unable to start playback on the TV.';
      picker.querySelector('#reel-cast-error').textContent=(text(message) || 'Reel did not open on the TV.')+' Check the TV before trying again.';
    }
  }
  async function submitCode(event) {
    event.preventDefault();
    const state=current;if(!state?.launch || !state.codeWanted)return;
    const input=picker.querySelector('#reel-cast-code-input'),code=input.value.trim().toUpperCase();
    if(!/^[0-9A-F]{6}$/.test(code)){picker.querySelector('#reel-cast-error').textContent='Enter the 6 letters and numbers shown on the TV.';input.focus();return;}
    picker.querySelector('#reel-cast-error').textContent='';state.codeWanted=false;syncControls();
    try{
      const value=await api('/api/cast/launch/'+encodeURIComponent(state.launch.id)+'/code','POST',{code});
      showLaunch(state,value);
    }catch(error){
      if(current!==state || !state.launch)return;
      picker.querySelector('#reel-cast-error').textContent=error.message || 'The code could not be sent. Try again.';
      state.codeWanted=true;syncControls();input.focus();
    }
  }
  async function send(device) {
    if(pending || current.completed || device.available===false)return;
    const state=current;pending=true;discovery?.abort();discovery=null;state.loading=false;
    picker.querySelector('#reel-cast-error').textContent='';
    picker.querySelector('#reel-cast-status').textContent=device.launch===true?`Opening Reel on ${device.name || 'your TV'}…`:`Sending to ${device.name || 'your TV'}…`;
    syncControls();
    const request=new AbortController();let timedOut=false;
    const timer=setTimeout(()=>{timedOut=true;request.abort();},20000);
    try{
      const value=await api('/api/cast/play','POST',{deviceId:device.id,itemId:state.part.id,position:state.position},request.signal);
      clearTimeout(timer);
      if(value?.ok!==true)throw new Error(value?.message || 'The TV did not confirm the cast request.');
      if(value.launching===true && typeof value.commandId==='string' && value.commandId){
        state.launch={id:value.commandId};
        picker.querySelector('#reel-cast-status').textContent=text(value.message) || `Opening Reel on ${device.name || 'your TV'}…`;
        await follow(state,value.commandId);
        return;
      }
      state.completed=true;
      picker.querySelector('#reel-cast-status').textContent=value.message || `Request sent to ${device.name || 'your TV'}. Check the TV for playback.`;
    }catch(error){
      picker.querySelector('#reel-cast-status').textContent='Unable to confirm playback.';
      picker.querySelector('#reel-cast-error').textContent=(timedOut?'The cast request timed out.':error.message || 'The cast request failed.')+' Check the TV before trying again.';
    }finally{
      clearTimeout(timer);pending=false;state.launch=null;syncControls();if(state.completed && picker.open)picker.querySelector('#reel-cast-close').focus();
    }
  }
  function open(item,trigger) {
    installBackHook();createPicker();returnFocus=trigger || document.activeElement;
    // A dismissed request may still be reaching the TV: reopen its status rather
    // than allowing another command until the first has returned.
    if(pending){if(!picker.open)picker.showModal();return;}
    discovery?.abort();
    const parts=Array.isArray(item.movieParts)&&item.movieParts.length>1?item.movieParts:[item];
    current={item,parts,part:parts.find(part=>part.id===item.id)||parts[0],position:0,completed:false,loading:false,launch:null,codeWanted:false};
    picker.innerHTML=`<header><div><p class="eyebrow">WATCH ON THE BIG SCREEN</p><h2 id="reel-cast-title">Cast to TV</h2></div><button type="button" class="icon" id="reel-cast-dismiss" aria-label="Close TV selection">×</button></header><p id="reel-cast-item"></p><div id="reel-cast-parts"></div><section id="reel-cast-position" aria-label="Playback start position"></section><p id="reel-cast-status" role="status" aria-live="polite"></p><p class="error" id="reel-cast-error" role="alert"></p><form id="reel-cast-code" hidden><label for="reel-cast-code-input">Code shown on the TV</label><div><input id="reel-cast-code-input" maxlength="6" autocomplete="off" autocapitalize="characters" spellcheck="false" enterkeyhint="done"><button class="primary" type="submit">Pair</button></div></form><div id="reel-cast-devices"></div><p class="reel-cast-help">Choose Open &amp; play to open Reel on a TV that is showing another app. If a TV is unavailable, open Reel on it and refresh the list.</p><footer><button class="secondary" type="button" id="reel-cast-refresh">Refresh TVs</button><button class="secondary" type="button" id="reel-cast-close">Close</button></footer>`;
    picker.querySelector('#reel-cast-item').textContent=item.movieTitle || [item.series,item.title].filter(Boolean).join(' · ');
    if(parts.length>1){
      const host=picker.querySelector('#reel-cast-parts');
      host.innerHTML='<label for="reel-cast-part">DVD title to cast</label><select id="reel-cast-part"></select>';
      const select=host.querySelector('select');
      for(const part of parts){const option=document.createElement('option');option.value=part.id;option.textContent=[part.dvdDisc,part.dvdTitle?'Title '+part.dvdTitle:part.title].filter(Boolean).join(' · ');option.selected=part.id===current.part.id;select.append(option);}
      select.onchange=()=>{current.part=parts.find(part=>part.id===select.value)||parts[0];showPosition();};
    }
    picker.querySelector('#reel-cast-dismiss').onclick=()=>picker.close();
    picker.querySelector('#reel-cast-close').onclick=()=>picker.close();
    picker.querySelector('#reel-cast-refresh').onclick=refresh;
    picker.querySelector('#reel-cast-code').onsubmit=submitCode;
    showPosition();if(!picker.open)picker.showModal();picker.querySelector('#reel-cast-dismiss').focus();refresh();
  }
  window.ReelCast=Object.freeze({decorate,open,handleBack});
})();
