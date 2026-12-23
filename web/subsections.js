'use strict';

// Choices come from the server so future subsections need no navigation rewrite.
let subsections=[];
const selectedSubsections={movies:'',shows:''};
function subsectionName(id){return subsections.find(section=>section.id===id)?.name||id;}
function currentSubsection(){return selectedSubsections[view]||'';}
function hasSubsections(){return view==='movies'||view==='shows';}
function subsectionTabs(){
 if(!hasSubsections())return '';
 return `<nav class="subsection-tabs" aria-label="${view==='movies'?'Movie':'TV show'} subsections">${[{id:'',name:'All'},...subsections].map(section=>`<button class="secondary" data-subsection="${E(section.id)}" aria-pressed="${currentSubsection()===section.id}">${E(section.name)}</button>`).join('')}</nav>`;
}
function subsectionHelp(){return hasSubsections()&&me?.admin&&!currentSeries&&!search?'<p class="subsection-help">Choose Kids or Non-kids in a title’s details, or set a whole library’s default in Settings. Titles start in Non-kids.</p>':'';}
const compactSearch=window.matchMedia?.('(max-width: 520px)');
compactSearch?.addEventListener?.('change',syncSearchScope);
function syncSearchScope(){
 const scope=hasSubsections()?[subsectionName(currentSubsection()),view==='movies'?'movies':'TV shows'].filter(Boolean).join(' '):'your collection';
 $('#search').placeholder=compactSearch?.matches?'Search':`Search ${scope}…`;
 $('#search').setAttribute('aria-label',`Search ${scope}`);
}
function subsectionOptions(selected,defaultName){
 return (defaultName?`<option value="" ${!selected?'selected':''}>Use library default (${E(defaultName)})</option>`:'')+subsections.map(section=>`<option value="${E(section.id)}" ${section.id===selected?'selected':''}>${E(section.name)}</option>`).join('');
}
window.ReelSubsections={
 decorate(item){
  if(!['movies','tv'].includes(item.kind)||!item.subsection)return;
  const host=$('#detail-body .reel-detail-content')||$('#detail-body .detail-copy');
  if(!host||host.querySelector('.subsection-editor'))return;
  const section=document.createElement('section');section.className='subsection-editor';
  if(!me?.admin){section.innerHTML=`<span class="tag">${E(subsectionName(item.subsection))}</span>`;host.append(section);return;}
  section.innerHTML=`<form><label>${item.kind==='tv'?'Series subsection':'Movie subsection'}<select name="subsection">${subsectionOptions(item.subsection_override,subsectionName(item.subsection_default))}</select></label><button class="secondary" type="submit">Save subsection</button></form><p class="small muted">${item.kind==='tv'?'Applies to every episode, including new episodes.':'Organize this movie for everyone on your server.'}</p><p class="small" role="status"></p>`;
  section.querySelector('form').onsubmit=async event=>{
   event.preventDefault();const select=section.querySelector('select'),button=section.querySelector('button'),status=section.querySelector('[role="status"]');
   select.disabled=button.disabled=true;status.textContent='Saving…';
   try{
    await api('/api/admin/items/'+encodeURIComponent(item.id)+'/subsection','POST',{subsection:select.value||null});
    status.textContent='Saved. '+(item.kind==='tv'?'This series':'This movie')+' is in '+subsectionName(select.value||item.subsection_default)+'.';
    await loadView();
   }catch(error){status.textContent=error.message;}finally{select.disabled=button.disabled=false;}
  };
  host.append(section);
 },
 libraries(libraries){
  if(!me?.admin)return;
  for(const library of libraries.filter(l=>['movies','tv'].includes(l.kind))){
   const host=document.querySelector(`[data-library-row="${library.id}"]`);if(!host)continue;
   const form=document.createElement('form');form.className='library-subsection';
   form.innerHTML=`<label>Default subsection for ${E(library.name)}<select>${subsectionOptions(library.subsection)}</select></label><button class="secondary small" type="submit">Save default</button><p class="small" role="status"></p>`;
   form.onsubmit=async event=>{
    event.preventDefault();const select=form.querySelector('select'),button=form.querySelector('button'),status=form.querySelector('[role="status"]');
    select.disabled=button.disabled=true;status.textContent='Saving…';
    try{await api('/api/admin/libraries/'+library.id+'/subsection','POST',{subsection:select.value});status.textContent='Default saved. Individual labels are kept.';}
    catch(error){status.textContent=error.message;}finally{select.disabled=button.disabled=false;}
   };
   host.append(form);
  }
  const form=$('#library-form');if(!form)return;
  const label=document.createElement('label');label.innerHTML=`Default subsection<select name="subsection">${subsectionOptions('non-kids')}</select>`;
  const note=document.createElement('p');note.className='small muted';note.textContent='Unlabeled titles use the library default. You can label a movie or an entire TV series from its details.';
  form.querySelector('button').before(label,note);
  const sync=()=>{label.hidden=note.hidden=!['movies','tv'].includes(form.elements.kind.value);label.querySelector('select').disabled=label.hidden;};
  form.elements.kind.addEventListener('change',sync);sync();
 }
};
document.querySelector('#main').addEventListener('click',event=>{
 const target=event.target.closest('[data-subsection]');if(!target||!hasSubsections())return;
 clearTimeout(searchTimer);search=$('#search').value.trim();selectedSubsections[view]=target.dataset.subsection;currentSeries='';pageOffset=0;loadView();
});
