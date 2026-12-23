// Keep the current title and device pairing uninterrupted while a release switches.
(function(){
  const bundled='2.8.2';
  let initial=bundled;
  function idle(){
    if(document.hidden||document.querySelector('dialog[open]'))return false;
    if(document.activeElement&&/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName))return false;
    const player=document.getElementById('player'),overlay=document.getElementById('overlay');
    if(player&&(player.open||(!('open' in player)&&!player.hidden)))return false;
    if(overlay&&!overlay.hidden)return false;
    const pairing=document.getElementById('qr-pair');if(pairing&&!pairing.hidden)return false;
    return !Array.from(document.querySelectorAll('video,audio')).some(media=>!media.paused&&!media.ended);
  }
  async function check(status){try{
    const data=status ? await status : await fetch('/api/status',{cache:'no-store'}).then(r=>r.ok?r.json():null);
    if(!data?.version)return;
    if(!initial)initial=data.version;
    else if(data.version!==initial&&idle()){
      const key='reel-reloaded-for-version';
      if(sessionStorage.getItem(key)===data.version)return;
      sessionStorage.setItem(key,data.version);location.reload();
    }else if(data.version===initial){sessionStorage.removeItem('reel-reloaded-for-version');}
  }catch(e){}}
  check(window.ReelBootStatus);
  setInterval(check,20000);
  window.addEventListener('pageshow',event=>{if(event.persisted)check();});
})();
