'use strict';
const connectedScreen = ReelScreen({
  name: /Android/.test(navigator.userAgent) ? 'Android phone' : 'Web · '+(/Windows/.test(navigator.userAgent)?'Windows':navigator.platform),
  video, api, user:()=>me && me.id,
  state:()=>({item:active?.id || '',duration:active?.duration || 0,position:position(),
    state:!active?'idle':pendingPlay||playbackFailed||video.readyState<2?'loading':video.paused?'paused':'playing',
    audio:$('#audio').value,subtitles:$('#subtitles').value}),
  open:openPlayer,stop:()=>closePlayer(false),play:()=>video.play(),pause:()=>video.pause(),seek,
  next:()=>queue.advance(false),
  track:async (kind,value)=>{const el=$(kind==='audio'?'#audio':'#subtitles');
    if (![...el.options].some(o=>o.value===value)) return;
    el.value=value;if(kind==='audio') await startPlayback(position());else addSubtitle();}
});
const toolsDialog=$('#library-tools'), toolsBody=$('#library-tools-body');
let refreshScreen=null, panelVersion=0, metadata=new Map();
function node(tag,text) { const el=document.createElement(tag); if(text!=null)el.textContent=text; return el; }
function action(text,fn) { const b=node('button',text);b.className='secondary';b.onclick=()=>Promise.resolve().then(fn).catch(e=>toast(e.message));return b; }
function options(choices,current,onChange) {
  const s=node('select');for(const [value,label] of choices) s.add(new Option(label,value));
  s.value=String(current);s.onchange=()=>onChange(s.value).catch(e=>toast(e.message));return s;
}
function beginPanel(title) {
  window.ReelBooks?.cancelSelection?.();
  ++panelVersion;clearInterval(refreshScreen);$('#tools-heading').textContent=title;toolsBody.replaceChildren();
  if(!toolsDialog.open)toolsDialog.showModal();
}
toolsDialog.addEventListener('close',()=>{++panelVersion;clearInterval(refreshScreen);});
$('#tools-close').onclick=()=>toolsDialog.close();
$('#open-connect').onclick=async()=>{
  beginPanel('Reel Connect');const version=panelVersion;
  let loading=false;
  async function render(force=false){
    if(loading||(!force&&toolsBody.contains(document.activeElement)&&['INPUT','SELECT'].includes(document.activeElement.tagName)))return;
    const focusIndex=[...toolsBody.querySelectorAll('button')].indexOf(document.activeElement);
    loading=true;
    try {
      await connectedScreen.poll();
      const rows=await api('/api/connect/screens');
      const blocks=await Promise.all(rows.map(async row=>{
        const section=node('section');section.append(node('h3',row.name+(row.id===connectedScreen.id()?' (this screen)':'')));
        if(!row.item){section.append(node('p','Ready to receive playback'));return section;}
        if(!metadata.has(row.item))metadata.set(row.item,await api('/api/items/'+row.item));
        const item=metadata.get(row.item);
        if(item.image){const art=node('img');art.src=item.image;art.alt='';art.width=64;section.append(art);}
        section.append(node('strong',[item.series,item.title].filter(Boolean).join(' · ')),node('p',row.state+' · '+duration(row.position)+' / '+duration(row.duration)));
        const send=async(which,more={})=>{await api('/api/connect/control','POST',{screen:row.id,action:which,...more});};
        const seekBar=node('input');seekBar.type='range';seekBar.min=0;seekBar.max=row.duration;seekBar.value=row.position;seekBar.setAttribute('aria-label','Playback position');
        seekBar.onchange=()=>send('seek',{value:Number(seekBar.value)}).catch(e=>toast(e.message));section.append(seekBar);
        section.append(action(row.state==='playing'?'Pause':'Play',()=>send(row.state==='playing'?'pause':'play')),action('Next',()=>send('next')));
        for(const [kind,tracks] of [['audio',item.audioTracks.map(x=>[x.index,x.label])],['subtitles',[['','Off'],...item.subtitles.map(x=>[x.id,x.label])]]]){
          if(tracks.length){const label=node('label',kind==='audio'?'Audio ':'Subtitles ');label.append(options(tracks,row[kind],value=>send(kind,{value})));section.append(label);}
        }
        if(row.leader)section.append(action('Leave watch together',()=>send('leave')));
        for(const dest of rows.filter(x=>x.id!==row.id)){
          const here=dest.id===connectedScreen.id();
          section.append(action(here?'Continue here':'Move to '+dest.name,async()=>{await send('move',{to:dest.id});if(here)toolsDialog.close();}),
            action('Watch together on '+(here?'this screen':dest.name),async()=>{await send('join',{to:dest.id});if(here)toolsDialog.close();}));
        }
        return section;
      }));
      if(version===panelVersion){
        toolsBody.replaceChildren(...blocks);
        if(focusIndex>=0)toolsBody.querySelectorAll('button')[focusIndex]?.focus({preventScroll:true});
      }
    }catch(e){if(version===panelVersion)toolsBody.textContent=e.message;}finally{loading=false;}
  }
  await render(true);if(version===panelVersion)refreshScreen=setInterval(render,3000);
};
$('#player-connect').onclick=()=>$('#open-connect').onclick();
let lastQuote='', matchItem='';
window.ReelSession=(()=>{
  // The order belongs to this signed-in tab. Keep only player identifiers and labels.
  const items=[];
  let playing=false;
  const button=action('',show);
  button.id='open-queue';button.hidden=true;
  $('#library-actions').append(button);
  function update(){
    button.hidden=!items.length;
    button.textContent='☷ '+items.length;
    button.setAttribute('aria-label','Session queue, '+items.length+' of 5');
  }
  function show(){
    beginPanel('Session queue · '+items.length+'/5');
    if(!items.length){toolsBody.append(node('p','Add a title from its details to start a queue.'));return;}
    for(const item of items){
      const row=node('section');
      row.append(node('strong',item.title),action('Remove',()=>{
        items.splice(items.indexOf(item),1);update();show();
      }));
      toolsBody.append(row);
    }
    toolsBody.append(action('Play queue',()=>{
      const first=items[0];toolsDialog.close();
      return isAudio(first)?window.ReelBooks.open(first.id,undefined,false,true):openPlayer(first.id,undefined,false,true);
    }),node('p','Next follows this order, then stops. Closing this tab or signing out clears the list.'));
  }
  function decorate(item,host){
    if(!host)return;
    const listed=()=>items.some(value=>value.id===item.id);
    const label=()=>listed()?'Remove from queue':'Add to queue';
    const toggle=action(label(),()=>{
      if(listed())items.splice(items.findIndex(v=>v.id===item.id),1);
      else if(items.length>=5){toast('Queue full. Remove a title to add another.');return;}
      else items.push({id:item.id,kind:item.kind,series:item.series,title:[item.series,item.title].filter(Boolean).join(' · ')});
      update();toggle.textContent=label();viewQueue.textContent='Queue ('+items.length+'/5)';
    });
    const viewQueue=action('Queue ('+items.length+'/5)',()=>{host.closest('dialog').close();show();});
    host.append(toggle,viewQueue);
    if(matchItem===item.id&&lastQuote)host.append(action('Back to dialogue',()=>{
      host.closest('dialog').close();$('#open-dialogue').click();
    }));
  }
  return {decorate,select(enabled){playing=enabled;},
    find:id=>playing&&items.find(item=>item.id===id),
    next(id){const i=playing?items.findIndex(item=>item.id===id):-1;return i<0?null:{item:items[i+1]||null};},
    clear(){playing=false;items.length=0;lastQuote='';matchItem='';update();toolsDialog.close();toolsBody.replaceChildren();}
  };
})();
$('#open-dialogue').onclick=()=>{
  beginPanel('Search dialogue'); const input=node('input');input.type='search';input.placeholder='Enter a quote';input.setAttribute('aria-label','Quote');
  const list=node('div'),form=node('form'),submit=node('button','Search');submit.className='primary';
  list.setAttribute('aria-live','polite');form.append(input,submit);toolsBody.append(form,list);input.focus();
  let query=0;
  input.value=lastQuote;
  form.onsubmit=async event=>{event.preventDefault();const mine=++query;try{
    lastQuote=input.value.trim();
    const result=await api('/api/dialogue?q='+encodeURIComponent(lastQuote));if(query!==mine)return;
    list.replaceChildren(...result.map(hit=>action([hit.series,hit.title].filter(Boolean).join(' · ')+' · '+duration(hit.start)+' — '+hit.line,async()=>{matchItem=hit.item;toolsDialog.close();await openPlayer(hit.item,Math.max(0,hit.start-5));})));
    if(!result.length)list.textContent='No matches in indexed dialogue.';
  }catch(e){if(query===mine)list.textContent=e.message;}};
  if(lastQuote)submit.click();
};
ReelMarkers({item:()=>active,position,seek,video,auto:autoplayEnabled,ready:()=>!pendingPlay&&!video.paused&&!!active?.series&&nextItem?.series===active.series,
  finish:async()=>{if(!active)return;window.ReelCreditsFinished=active;
    try {if(active.series&&nextItem?.series===active.series)await queue.advance(false);else await closePlayer();}
    finally {window.ReelCreditsFinished=null;}}});
window.ReelOfflineDetail=item=>{
  window.ReelSession.decorate(item,$('#detail-body .actions, #detail-body .reel-detail-actions'));
  if(!navigator.userAgent.includes('ReelOffline/')||!['tv','movies'].includes(item.kind))return;
  $('#detail-body .actions, #detail-body .reel-detail-actions').append(action('Download to phone',()=>{location.href='/phone-download/'+item.id;}));
};
const analysisButton=action('Library analysis',async()=>{
  beginPanel('Library analysis');const version=panelVersion,status=await api('/api/admin/analysis');
  if(version!==panelVersion)return;
  toolsBody.append(node('p',status.indexed+' titles analyzed · '+status.message),
    node('p',status.whisper?'Local speech transcription is available.':'For speech transcription, install the local Whisper model on the server.'),
    action('Analyze now',async()=>{await api('/api/admin/analysis','POST',{});toast('Library analysis requested.');toolsDialog.close();}));
});
new MutationObserver(()=>{
  if(view==='settings'&&me?.admin&&!analysisButton.isConnected)$('#main').append(analysisButton);
}).observe($('#main'),{childList:true});
