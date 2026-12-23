window.ReelMarkers = function (player) {
  const button = document.querySelector('#skip-marker'), frame = document.querySelector('#seek-frame');
  const slider = document.querySelector('#seek');
  let previous, advanced = false, timer;
  function update() {
    const item = player.item(), at = player.position();
    if (item !== previous) { previous = item; advanced = false; frame.hidden = true; }
    const m = item && item.markers || {};
    const intro = m.intro && at >= m.intro[0] && at < m.intro[1];
    const credits = m.credits && at >= m.credits[0];
    button.hidden = !(intro || credits);
    button.textContent = intro ? 'Skip intro' : 'Skip credits';
    button.onclick = () => intro ? player.seek(m.intro[1]) : player.finish(false);
    if (!credits) advanced = false;
    if (credits && !advanced && player.auto() && player.ready()) {
      advanced = true; player.finish(true);
    }
  }
  slider.addEventListener('input', () => {
    const item = player.item(), m = item && item.markers;
    if (!m || !m.frames) return;
    const index = Math.min(m.frames-1,Math.floor(Number(slider.value)*item.duration/1000/m.step));
    const url='/api/items/'+item.id+'/preview/'+(m.columns?'sheet':index);
    if(frame.getAttribute('src')!==url)frame.src=url;
    frame.style.objectFit=m.columns?'none':'contain';
    frame.style.objectPosition=m.columns?(-160*(index%m.columns))+'px '+(-90*Math.floor(index/m.columns))+'px':'center';
    frame.hidden=false;
    clearTimeout(timer); timer = setTimeout(() => frame.hidden = true, 1800);
  });
  slider.addEventListener('change', () => frame.hidden = true);
  player.video.addEventListener('timeupdate',update);
  player.video.addEventListener('emptied',update);
};
