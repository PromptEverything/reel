/* Server-owned artwork settings and administrator-only correction flow. */
(() => {
  'use strict';
  let picker, selection, searchRequest, pickerEpoch=0, settingsTimer;
  const logo = document.documentElement.dataset.tmdbLogo ? '<img src="/vendor/tmdb-logo.svg" alt="TMDB">' : '';
  const credits = `<div class="artwork-credit">${logo}<p>This product uses the TMDB API but is not endorsed or certified by TMDB.</p></div>`;
  function statusText(status) {
    const r=status.refresh;
    return r.running ? `Refreshing posters · ${r.done} of ${r.total}` : r.message;
  }
  async function renderSettings(version) {
    clearTimeout(settingsTimer);
    if(me){const about=document.createElement('section');about.className='panel';about.innerHTML='<h2>Artwork credits</h2>'+credits;(document.querySelector('.settings-grid>div:last-child')||document.querySelector('#main')).append(about);}
    if(!me?.admin)return;
    const host=document.querySelector('.settings-grid>div');
    if(!host)return;
    const section=document.createElement('section');section.className='panel';section.id='artwork-settings';
    section.innerHTML='<h2>Movie & TV posters</h2><p>Loading poster settings…</p>';host.prepend(section);
    try{
      const state=await api('/api/admin/artwork');
      if(version!==renderVersion||!section.isConnected)return;
      section.innerHTML=`<h2>Movie & TV posters</h2><p>Use cover art from TMDB, matched by title and release year. Uncertain matches keep a title card until you choose a poster.</p><form id="artwork-form"><label class="artwork-check"><input name="enabled" type="checkbox" ${state.enabled?'checked':''}>Look up movie and TV posters online</label><label>TMDB API Read Access Token<input name="token" type="password" autocomplete="off" spellcheck="false" maxlength="4096" placeholder="${state.configured?'Token saved — leave blank to keep it':'Paste your API Read Access Token'}"></label><p class="artwork-token-note">Get your token from <a href="https://www.themoviedb.org/settings/api" target="_blank" rel="noreferrer">TMDB → Account settings → API</a> in your browser. Use the long <b>API Read Access Token</b>.<br>Only title/year searches and artwork requests leave your Windows server. Your movie files, NAS paths and viewing history are not uploaded.</p><button class="primary">Save poster settings</button><p class="error" id="artwork-error" role="alert"></p></form><div class="artwork-actions"><button class="secondary" id="refresh-posters" ${state.refresh.running?'disabled':''}>Refresh all posters</button></div><p class="artwork-status small" id="artwork-status" role="status">${E(statusText(state))}</p><p class="artwork-token-note" style="margin-top:16px">To fix one title, open it and choose <b>Change poster</b>. Your choice stays in place during future scans. For offline artwork, use <b>Movie Name (Year)-poster.jpg</b> beside the matching movie, then refresh posters.</p>${credits}`;
      const form=section.querySelector('form');
      form.addEventListener('submit',async event=>{
        event.preventDefault();const submit=form.querySelector('button');submit.disabled=true;$('#artwork-error').textContent='';
        try{
          const enabled=form.elements.enabled.checked;
          await api('/api/admin/artwork','POST',{enabled,token:form.elements.token.value.trim()});
          form.elements.token.value='';form.elements.token.placeholder='Token saved — leave blank to keep it';
          if(enabled)await api('/api/admin/artwork/refresh','POST',{});
          toast(enabled?'Poster settings saved. Refreshing your collection…':'Online lookup disabled. Saved posters remain available.');
          poll();
        }catch(error){$('#artwork-error').textContent=error.message;}finally{submit.disabled=false;}
      });
      $('#refresh-posters').onclick=async event=>{
        event.currentTarget.disabled=true;
        try{await api('/api/admin/artwork/refresh','POST',{});poll();}catch(error){toast(error.message);event.currentTarget.disabled=false;}
      };
      async function poll(){
        clearTimeout(settingsTimer);
        if(!section.isConnected||version!==renderVersion||!me?.admin)return;
        try{
          const value=await api('/api/admin/artwork');
          if(!section.isConnected||version!==renderVersion)return;
          section.querySelector('#artwork-status').textContent=statusText(value);
          section.querySelector('#refresh-posters').disabled=value.refresh.running;
          if(value.refresh.running)settingsTimer=setTimeout(poll,1200);
        }catch(error){if(section.isConnected)section.querySelector('#artwork-status').textContent=error.message;}
      }
      if(state.refresh.running)poll();
    }catch(error){if(section.isConnected)section.innerHTML=`<h2>Movie & TV posters</h2><p>${E(error.message)}</p>`;}
  }
  function decorate(item){
    window.ReelCast?.decorate(item);
    window.ReelSubsections?.decorate(item);
    if(!me?.admin||item.kind==='audiobooks')return;
    const host=document.querySelector('#detail-body .reel-detail-content')||document.querySelector('#detail-body .detail-copy');
    if(!host||host.querySelector('.reel-change-poster'))return;
    const button=document.createElement('button');button.className='secondary reel-change-poster';button.textContent='Change poster';
    button.onclick=()=>openPicker(item);host.append(button);
  }
  async function openPicker(item, seriesCard=false){
    selection=item;const epoch=++pickerEpoch;searchRequest?.abort();
    if(!picker){
      picker=document.createElement('dialog');picker.id='poster-picker';picker.setAttribute('aria-labelledby','poster-picker-title');document.body.append(picker);
      picker.addEventListener('close',()=>{++pickerEpoch;searchRequest?.abort();});
    }
    picker.innerHTML=`<button class="icon close" id="close-poster-picker" aria-label="Close poster selection">×</button><h2 id="poster-picker-title">Choose the right poster</h2><p>Search for the correct title and year, then select its cover.${item.kind==='tv'?' This changes the series cover for every episode.':''}</p><form id="poster-search"><label>Title<input name="query" value="${E(item.kind==='tv'?item.series:(item.movieTitle||item.title))}" maxlength="300" required></label><label>Year<input name="year" inputmode="numeric" pattern="(19|20)[0-9]{2}" maxlength="4" value="${E(item.kind==='tv'?'':item.movieYear||item.year||'')}" placeholder="Any"></label><button class="primary">Search</button></form><p id="poster-message" role="status">Loading poster search…</p><div id="poster-results"></div>${credits}`;
    if(!picker.open)picker.showModal();picker.querySelector('#close-poster-picker').onclick=()=>picker.close();
    const form=picker.querySelector('form');form.addEventListener('submit',event=>{event.preventDefault();search();});
    async function search(){
      searchRequest?.abort();searchRequest=new AbortController();const request=searchRequest;
      const message=picker.querySelector('#poster-message'),results=picker.querySelector('#poster-results'),submit=form.querySelector('button');
      submit.disabled=true;results.innerHTML='';message.textContent='Searching TMDB…';
      try{
        const params=new URLSearchParams({item:item.id,query:form.elements.query.value,year:form.elements.year.value});
        const value=await api('/api/admin/artwork/search?'+params,'GET',undefined,request.signal);
        if(epoch!==pickerEpoch||!picker.open||request!==searchRequest)return;
        message.textContent=value.results.length?(value.more?'Several results. Add the release year to narrow the search.':'Choose the matching title. Your selection is kept during future scans.'):'No posters found. Try a shorter title or remove the year.';
        results.innerHTML=value.results.map(candidate=>`<button class="poster-choice" data-tmdb="${Number(candidate.id)}" data-media-type="${E(candidate.mediaType)}" aria-label="Use poster for ${E(candidate.title)} ${E(candidate.year)}"><img src="${E(candidate.image)}" alt="${E(candidate.title)} poster" loading="lazy"><strong>${E(candidate.title)}</strong><span>${E(candidate.year||'Year unknown')} · ${candidate.mediaType==='tv'?'TV':'Movie'}</span></button>`).join('');
        for(const button of results.querySelectorAll('button'))button.onclick=async()=>{
          for(const other of results.querySelectorAll('button'))other.disabled=true;
          message.textContent='Saving this poster…';
          try{
            await api('/api/admin/artwork/match','POST',{item:item.id,tmdbId:Number(button.dataset.tmdb),mediaType:button.dataset.mediaType});
            if(epoch!==pickerEpoch||!picker.open)return;
            picker.close();if(!seriesCard)await details(item.id);loadView();toast('Poster updated. Your watch progress is unchanged.');
          }catch(error){if(epoch===pickerEpoch&&picker.open){message.textContent=error.message;for(const other of results.querySelectorAll('button'))other.disabled=false;}}
        };
      }catch(error){if(error.name!=='AbortError'&&epoch===pickerEpoch)message.textContent=error.message;}
      finally{if(epoch===pickerEpoch&&request===searchRequest)submit.disabled=false;}
    }
    try{
      const status=await api('/api/admin/artwork');
      if(epoch!==pickerEpoch||!picker.open)return;
      if(!status.enabled){
        picker.querySelector('#poster-message').textContent='Enable online posters in Server settings first. You can also add a local poster beside the movie and refresh posters.';
        const button=document.createElement('button');button.className='secondary';button.textContent='Open poster settings';button.onclick=()=>{picker.close();$('#detail').close();navigate('settings');};picker.querySelector('#poster-results').append(button);
      }else search();
    }catch(error){if(epoch===pickerEpoch)picker.querySelector('#poster-message').textContent=error.message;}
  }
  window.ReelArtwork={settings:renderSettings,decorate,open:openPicker};
})();
