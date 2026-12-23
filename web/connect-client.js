/* The server owns the group clock. Each screen applies at most one command per poll. */
window.ReelScreen = function (player) {
  const client = 'screen-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2);
  window.ReelStreamOptions = body => Object.assign({client},body);
  let preparingSince=0, leadSeconds=3;
  let owner, ack, pending, busy = false, id, enabled = true, visibility = 0;
  document.addEventListener('visibilitychange', () => { ++visibility; });
  async function poll() {
    if (document.hidden || busy || !player.user() || !enabled) return;
    const epoch = visibility;
    const current = () => !document.hidden && visibility === epoch && owner === player.user();
    busy = true;
    try {
      if (owner !== player.user()) { owner = player.user(); ack = pending = id = null; }
      const state = player.state();
      if (preparingSince && ['paused','playing'].includes(state.state)) {
        leadSeconds=Math.min(12,Math.max(1,(Date.now()-preparingSince)/1000));
        preparingSince=0;
      }
      if (pending && (state.item === pending.item && ['paused','playing'].includes(state.state))) {
        if (pending.paused && state.state === 'playing') player.pause();
        else if (!pending.paused && state.state === 'paused') await player.play().catch(()=>{});
        else { ack = pending.id; pending = null; }
      }
      if (!current()) return;
      const reply = await player.api('/api/connect/poll','POST',Object.assign({client:client, name:player.name, ack:ack},state));
      if (!current()) return;
      id = reply.id;
      const c = reply.command;
      if (!c) pending = null;
      if (c && c.id !== ack && (!pending || pending.id !== c.id)) {
        if (c.action === 'open') {
          pending = c; preparingSince=Date.now();
          try { await player.open(c.item,c.position); } catch (error) { pending = null; throw error; }
        } else {
          if (state.state==='loading' && c.action!=='stop') return;
          if (state.item === c.item) {
            if (c.action === 'stop') { pending = null; await player.stop(); }
            else if (c.action === 'play') await player.play();
            else if (c.action === 'pause') player.pause();
            else if (c.action === 'seek') await player.seek(c.value);
            else if (c.action === 'next') await player.next();
            else await player.track(c.action,c.value);
          }
          ack = c.id;
        }
      } else if (!c && reply.sync && state.state !== 'loading') {
        const clock = reply.sync;
        const drift=clock.position-state.position;
        if (state.item !== clock.item) {
          preparingSince=Date.now();await player.open(clock.item,clock.position);
        } else {
          const playing = clock.state === 'playing';
          // Pause before seeking so an unbuffered seek also preserves the group state.
          if (clock.state === 'paused' && state.state !== 'paused') player.pause();
          if (Math.abs(drift)>1.5) {
            const media=player.video, target=media.currentTime+drift;
            let buffered=false;
            for(let i=0;i<media.buffered.length;i++) {
              if(target>=media.buffered.start(i)&&target<media.buffered.end(i))buffered=true;
            }
            if(buffered)media.currentTime=target;
            else if(playing && drift<0 && drift>=-leadSeconds-2) {
              player.pause(); // Wait for the group to catch up.
              return;
            } else {
              preparingSince=Date.now();
              await player.seek(clock.position+(playing?leadSeconds:0), playing);
              return;
            }
          }
          if (playing && state.state !== 'playing') await player.play();
        }
      }
    } catch (error) { if (current() && error.status===404) enabled=false; }
    finally { busy=false; }
  }
  setInterval(poll,2000);
  return {id:()=>id, poll:poll};
};
