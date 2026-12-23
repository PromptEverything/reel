'use strict';

// The home response groups *recent* shows and books, but a resume entry always
// identifies the actual episode or part that owns the saved position.
function homeTarget(item) {
 if (item.shelf_type==='series') return `data-series="${E(item.series)}"`;
 if (item.shelf_type==='book') return `data-book="${E(item.book_key)}"`;
 return `${isAudio(item)?'data-book-item':'data-item'}="${E(item.id)}"`;
}
function shelfCard(item) {
 const series=item.shelf_type==='series';
 if (!series && item.shelf_type!=='book') return card(item);
 const title=series?item.series:item.title;
 const unit=series?'episode':'part';
 const credit=series?'TV show':item.author||'Audiobook';
 return `<button class="card${series?'':' book-card'}" ${homeTarget(item)} aria-label="Open ${E(title)}">
   ${poster(item)}<h3>${E(title)}</h3>
   <div class="meta"><span>${E(credit)} · ${E(item.count)} ${unit}${item.count===1?'':'s'}</span></div>
 </button>`;
}
function homeTitle(item) {
 return item.kind==='tv' && item.series || item.kind==='audiobooks' && item.book || item.title;
}
function homeSubtitle(item) {
 if (item.shelf_type==='series') return `${item.count} episode${item.count===1?'':'s'}`;
 if (item.shelf_type==='book') return item.author || 'Audiobook';
 if (item.kind==='tv') {
  const episode=item.episode?`S${item.season||0} E${item.episode}`:null;
  return [episode,item.title!==item.series?item.title:null].filter(Boolean).join(' · ');
 }
 if (item.kind==='music') return [item.artist,item.album].filter(Boolean).join(' · ');
 if (item.kind==='audiobooks') return [item.author,item.title!==item.book?item.title:null].filter(Boolean).join(' · ');
 return [item.year,item.duration?runtime(item.duration):null,item.height>=2160?'4K':null].filter(Boolean).join(' · ');
}
function remaining(item) {
 const left=item.duration-item.position;
 if (!(left>0)) return '';
 return (left<60 || item.kind==='music'?duration(left):runtime(left))+' left';
}
function spotlight(item,resuming) {
 const audio=isAudio(item);
 const title=homeTitle(item), subtitle=homeSubtitle(item);
 const group=item.shelf_type==='series'?'View episodes':item.shelf_type==='book'?'View book':'';
 const action=resuming?'Resume':audio?'Listen':'Play';
 const label=resuming?(audio?'Continue listening':'Continue watching'):'Recently added';
 const cover=!item.backdrop && item.image;
 const art=item.backdrop || item.image;
 return `<section class="spotlight${cover?' has-cover':''}${audio?' is-audio':''}" aria-labelledby="featured-title">
   ${art?`<img class="hero-image" src="${E(art)}" fetchpriority="high" alt="">`:''}
   ${cover?`<img class="feature-cover" src="${E(cover)}" alt="">`:''}
   <div class="feature-copy">
     <p class="eyebrow">${label}</p>
     <h1 id="featured-title" title="${E(title)}">${E(title)}</h1>
     ${subtitle?`<p class="feature-meta">${E(subtitle)}</p>`:''}
     ${resuming && item.duration?`<div class="feature-progress">${watchProgress(item)}<span>${remaining(item)}</span></div>`:''}
     <div class="actions">
       ${group?`<button class="primary" ${homeTarget(item)}>${group}</button>`:`
       <button class="primary" ${audio?'data-play-audio':'data-play'}="${E(item.id)}" aria-label="${action} ${E(title)}">
         <svg width="19" height="19" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M6 4.1c0-.9.9-1.4 1.7-1l13 8a1 1 0 0 1 0 1.8l-13 8c-.8.4-1.7-.1-1.7-1Z"/></svg>${action}
       </button>
       <button class="secondary" ${homeTarget(item)} aria-label="Details for ${E(title)}">Details</button>`}
     </div>
   </div>
 </section>`;
}
function resumeCard(item) {
 const title=homeTitle(item), subtitle=homeSubtitle(item);
 return `<button class="resume-card" ${homeTarget(item)}>
   ${poster(item,false)}
   <span class="resume-info">
     <strong>${E(title)}</strong><span>${E(subtitle)}</span>
     <span class="resume-time">${remaining(item)}</span>${watchProgress(item)}
   </span>
 </button>`;
}
function homeShelf(id,title,items,render) {
 if (!items.length) return '';
 return `<section class="home-section" aria-labelledby="${id}-heading">
    <div class="section-heading">
      <h2 id="${id}-heading">${E(title)}</h2>
      <div class="shelf-controls" hidden>
        <button class="icon" data-shelf="${id}" data-direction="-1" aria-label="Scroll ${E(title)} left"></button>
        <button class="icon" data-shelf="${id}" data-direction="1" aria-label="Scroll ${E(title)} right"></button>
      </div>
    </div>
    <div id="${id}" class="home-shelf" role="region" aria-label="${E(title)}">${items.map(render).join('')}</div>
  </section>`;
}
function syncShelf(row) {
 const controls=row.previousElementSibling.querySelector('.shelf-controls');
 const end=row.scrollWidth-row.clientWidth;
 controls.hidden=end<=1;
 controls.firstElementChild.disabled=row.scrollLeft<=1;
 controls.lastElementChild.disabled=row.scrollLeft>=end-1;
}
function renderHome(home) {
 const {resume,recent,counts}=home;
 const featured=resume[0]||recent[0];
 const categories=[['movies','Movies'],['shows','TV shows'],['audiobooks','Audiobooks'],['music','Music'],['favorites','Favorites']];
 const browse=`<nav class="home-categories" aria-label="Browse your collection">
   ${categories.map(([key,title])=>`<button data-browse="${key}"><strong>${E(counts[key]||0)}</strong>${title}</button>`).join('')}
 </nav>`;
 if (!featured) {
  return empty('Your library is empty.',me.admin?'Add a folder to start building your library.':'Titles will appear here when a library is added.',
   me.admin?'<button class="primary" data-settings>Add a library</button>':'')+browse;
 }
 // A grouped show or book still opens the full series rather than one part.
 const additions=resume.length
  ? recent.filter(item=>item.id!==featured.id || (item.shelf_type && item.count>1))
  : recent.slice(1);
 return spotlight(featured,!!resume.length)
   + homeShelf('home-continue','In progress',resume.slice(1),resumeCard)
   + homeShelf('home-recent','Recently added',additions,shelfCard)
   + browse;
}
function moveShelfFocus(event) {
 if (event.altKey || event.ctrlKey || event.shiftKey || event.metaKey) return;
 if (event.key!=='ArrowLeft' && event.key!=='ArrowRight') return;
 const card=event.target.closest('button');
 if (!card) return;
 event.preventDefault();
 const next=event.key==='ArrowLeft'?card.previousElementSibling:card.nextElementSibling;
 next?.focus();
}
function restoreHomeFocus(main,active,rowId,keyboard) {
 const action=['item','bookItem','play','playAudio'].find(key=>active.dataset[key]);
 if (!action) return;
 const id=active.dataset[action];
 const buttons=Array.from(main.querySelectorAll('.spotlight button, .home-shelf button'));
 const matches=buttons.filter(button=>button.dataset[action]===id);
 // A different title may now lead the queue, changing both region and action.
 const next=matches.find(button=>button.closest('.home-shelf')?.id===rowId)
  || matches[0] || buttons.find(button=>button.dataset.item===id || button.dataset.bookItem===id);
 if (!next) return;
 next.focus({preventScroll:true});
 // Older phone players restore the previous page offset after loadView resolves.
 if (keyboard) requestAnimationFrame(()=>{
  if (document.activeElement===next) next.scrollIntoView({block:'nearest',inline:'nearest'});
 });
}
// Only restore a button that still held focus when this refresh replaced it.
function showHome(main,home) {
 const active=main.contains(document.activeElement)?document.activeElement:null;
 const rowId=active?.closest('.home-shelf')?.id;
 const keyboard=active?.matches(':focus-visible');
 const offsets=new Map(Array.from(main.querySelectorAll('.home-shelf'),row=>[row.id,row.scrollLeft]));
 main.innerHTML=renderHome(home);
 main.querySelectorAll('.home-shelf').forEach(row=>{
  row.scrollLeft=offsets.get(row.id)||0;
  syncShelf(row);
  row.addEventListener('scroll',()=>syncShelf(row),{passive:true});
  row.addEventListener('keydown',moveShelfFocus);
 });
 if (active) restoreHomeFocus(main,active,rowId,keyboard);
}
window.addEventListener('resize',()=>document.querySelectorAll('.home-shelf').forEach(syncShelf));
