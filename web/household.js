(function () {
  const dialog=document.createElement('dialog');
  dialog.className='household-dialog';
  document.body.appendChild(dialog);
  let panel=0;
  function el(tag,text) { const n=document.createElement(tag); if(text!=null)n.textContent=text; return n; }
  function button(parent,label,fn) {
    const b=el('button',label);b.type='button';b.className='secondary';parent.append(b);
    b.onclick=async()=>{b.disabled=true;try{await fn();}catch(e){toast(e.message);}finally{b.disabled=false;}};
    return b;
  }
  function open(title) {
    window.ReelBooks?.cancelSelection?.();
    ++panel;dialog.replaceChildren();
    const close=button(dialog,'Close',()=>dialog.close());close.className='secondary household-close';
    dialog.append(el('h2',title));const body=el('div');dialog.append(body);
    if(!dialog.open)dialog.showModal();return body;
  }
  function field(parent,title,type='text',value='') {
    const label=el('label',title),input=el('input');input.type=type;input.value=value??'';label.append(input);parent.append(label);return input;
  }
  function line(parent,title,value) { const p=el('p');p.append(el('strong',title+' '),document.createTextNode(String(value)));parent.append(p); }
  const post=(route,data)=>api('/api/'+route,'POST',data);
  async function pair(code='') {
    const body=open('Sign a TV in');
    const input=field(body,'Code on the TV','text',code);input.maxLength=9;input.autocomplete='off';
    const detail=el('div');body.append(detail);
    async function review(){
      const r=await post('pair/review',{code:input.value});detail.replaceChildren();
      detail.append(el('p','Confirm that '+r.device+' shows '+r.code+'. Choose the account to use on that screen.'));
      const select=el('select');select.setAttribute('aria-label','Reel account');
      for(const a of r.accounts){const o=el('option',a.name);o.value=a.id;o.selected=a.id===me.id;select.append(o);}
      detail.append(select);
      button(detail,'Approve TV sign-in',async()=>{await post('pair/approve',{code:r.code,account:select.value});dialog.close();toast('TV sign-in approved');});
    }
    button(body,'Find TV',review);
    if(code)try{await review();}catch(e){detail.textContent=e.message;}
  }
  async function doctor(after='') {
    const body=open('Library Doctor');const token=panel;
    const result=await api('/api/admin/doctor?after='+encodeURIComponent(after));if(token!==panel)return;
    if(!result.items.length){body.append(el('p','No entries need review.'));return;}
    const rows=[];
    const describe=entry=>[entry.title,entry.season==null?'':'S'+entry.season+' E'+entry.episode].filter(Boolean).join(' · ');
    function preview(selected){
      if(!selected.length)throw Error('Select at least one correction.');
      const changes=selected.map(row=>row.change());
      const panel=el('section');panel.className='household-card';
      panel.append(el('h3','Review '+changes.length+(changes.length===1?' correction':' corrections')));
      selected.forEach((row,i)=>panel.append(el('p',describe(row.item)+' → '+describe(changes[i])+(changes[i].match?' · TMDB match':''))));
      button(panel,'Apply corrections',async()=>{await post('admin/doctor/apply',{changes});await doctor(after);});
      button(panel,'Keep editing',()=>{panel.remove();body.hidden=false;});
      body.hidden=true;dialog.append(panel);panel.querySelector('button').focus();
    }
    for(const item of result.items){
      const card=el('details');card.className='household-card';const heading=el('summary',[item.series,item.title].filter(Boolean).join(' · ')+' — '+item.reasons.join(', '));
      card.append(heading);body.append(card);
      const chk=field(card,'Select for bulk correction','checkbox');chk.checked=false;
      const title=field(card,'Title','text',item.title);
      const season=item.kind==='tv'?field(card,'Season','number',item.season??1):null;
      const episode=season?field(card,'Episode','number',item.episode||''):null;
      let match;
      const change=()=>({id:item.id,match,revision:item.revision,title:title.value,season:season?Number(season.value):null,episode:episode?Number(episode.value):null});
      const options=el('div');card.append(options);
      button(card,'Find TMDB suggestions',async()=>{
        const out=await api('/api/admin/doctor/suggest?id='+encodeURIComponent(item.id)+(season?'&season='+encodeURIComponent(season.value):''));
        options.replaceChildren();if(!out.options.length)options.append(el('p',out.message||'No matching suggestion. Enter a correction below.'));
        for(const opt of out.options)button(options,(episode?'S'+opt.season+' E'+opt.episode+' · ':'')+opt.title+' · '+opt.reason,()=>{
          match=opt.match;title.value=opt.title;if(season){season.value=opt.season;episode.value=opt.episode;}chk.checked=true;
        });
      });
      const row={chk,change,item};
      button(card,'Save this correction',()=>preview([row]));
      rows.push(row);
    }
    button(body,'Apply selected corrections',()=>preview(rows.filter(row=>row.chk.checked)));
    if(result.after)button(body,'Next 40 entries',()=>doctor(result.after));
    if(after)button(body,'Back to first entries',()=>doctor());
  }
  async function health(){
    const body=open('Server health');const token=panel;body.append(el('p','Checking devices and libraries…'));
    const r=await api('/api/admin/health');if(token!==panel)return;body.replaceChildren();
    function section(title){const s=el('section');s.className='household-card';s.append(el('h3',title));body.append(s);return s;}
    function fix(area,label,action){button(area,label,async()=>{const done=await post('admin/health/fix',{action});toast(done.message);await health();});}
    const updates=section('Updates');
    line(updates,'Maintenance',r.maintenance?'Installed':'Install the Windows household tasks to enable automatic updates and home phone approvals.');
    line(updates,'Release',r.updates.message||'No release staged');
    const storage=section('Libraries and storage');
    for(const lib of r.libraries)line(storage,lib.name,lib.reachable==null?'Check timed out':lib.reachable?'Reachable':'Unavailable');
    fix(storage,'Rescan libraries','rescan');
    line(storage,'Free cache space',(r.cacheFree/1073741824).toFixed(1)+' GiB');fix(storage,'Clear expired downloads','cache');
    line(storage,'Latest backup',r.lastBackup?new Date(r.lastBackup*1000).toLocaleString():'None found');fix(storage,'Back up catalogue','backup');
    line(storage,'TMDB',r.tmdb?'Key configured':'Set up the key in poster settings');fix(storage,'Check TMDB key','tmdb');
    line(storage,'Video encoder',r.encoder);fix(storage,'Test encoder','encoder');
    const devices=section('TVs and companion');line(devices,'Companion',r.companion?'Reachable':'Unavailable');
    if(!r.companion)fix(devices,'Recover TV companion','companion');
    for(const d of r.tvs){
      line(devices,d.name,[d.address,d.state||'unknown',d.paired==null?'':d.paired?'paired':'pairing needed',d.mac?'tracked by '+d.mac:'',d.control?'control '+d.control:''].filter(Boolean).join(' · '));
      if(!d.mac&&r.maintenance&&['roku','lg','googletv'].includes(d.kind)){
        const mac=field(devices,'Hardware address from '+d.name);
        button(devices,'Track this TV',async()=>{const out=await post('admin/health/pin',{kind:d.kind,address:d.address,mac:mac.value});toast(out.message);});
      }
      if(['limited','disabled'].includes((d.control||'').toLowerCase()))devices.append(el('p','On the Roku, open Settings → System → Advanced system settings → Control by mobile apps → Network access and select Default.'));
    }
    if(!r.tvs.length)devices.append(el('p','No TVs registered yet. Open Reel on a TV to register it.'));
    fix(devices,'Rediscover TVs','rediscover');if(r.network)devices.append(el('p',r.network));
    const phones=section('Household phones');
    if(r.maintenance)phones.append(el('p','On the new phone’s home Wi-Fi, open http://'+location.hostname+':8101 and request access. Enter the code it displays here.'));
    for(const ip of r.phones)line(phones,'Allowed',ip);
    for(const req of r.requests){
      const box=el('div');phones.append(box);line(box,req.name,req.ip+' · '+req.state);
      if(req.state==='waiting'){
        const code=field(box,'Code on new phone');code.inputMode='numeric';
        for(const allow of [true,false])button(box,allow?'Approve this phone':'Deny',async()=>{await post('admin/health/phone',{id:req.id,allow,code:code.value});await health();});
      }
    }
    button(body,'Refresh health',health);
  }
  window.ReelHousehold={
    settings:function(parent){button(parent,'Sign a TV in',()=>pair());if(me.admin){button(parent,'Server health',health);button(parent,'Library Doctor',()=>doctor());}},
    signedIn:function(){const match=/^#pair=([A-F0-9]{8})$/i.exec(location.hash);if(match){history.replaceState(null,'',location.pathname);pair(match[1].toUpperCase());}}
  };
  window.addEventListener('hashchange',()=>{if(me)window.ReelHousehold.signedIn();});
  if(me)window.ReelHousehold.signedIn();
})();
