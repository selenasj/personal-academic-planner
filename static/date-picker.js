// English calendar owned by the application, independent of browser locale.
(() => {
 const months=['January','February','March','April','May','June','July','August','September','October','November','December'];
 const pad=n=>String(n).padStart(2,'0');
 function install(input){
  const timed=input.type==='datetime-local';
  input.type='text'; input.removeAttribute('min'); input.removeAttribute('max');
  input.placeholder=timed?'YYYY-MM-DDTHH:mm':'YYYY-MM-DD';
  const validate=()=>{
   const m=input.value.match(timed?/^(2026)-(\d{2})-(\d{2})T([01]\d|2[0-3]):([0-5]\d)$/:/^(2026)-(\d{2})-(\d{2})$/);
   const date=m&&new Date(2026,Number(m[2])-1,Number(m[3]));
   input.setCustomValidity(!input.value||m&&date.getMonth()===Number(m[2])-1&&date.getDate()===Number(m[3])?'':'Enter a valid 2026 date'+(timed?' and 24-hour time (YYYY-MM-DDTHH:mm).': ' (YYYY-MM-DD).'));
  };
  input.addEventListener('input',validate); input.addEventListener('change',validate);
  if(input.readOnly)return;
  const host=document.createElement('div');host.className='english-date-picker';
  const toggle=document.createElement('button');toggle.type='button';toggle.className='button small';toggle.textContent='Choose date';toggle.setAttribute('aria-expanded','false');
  const panel=document.createElement('div');panel.className='english-calendar';panel.hidden=true;
  host.append(toggle,panel);input.after(host);
  const help=document.createElement('small');help.textContent='January–December 2026 · Singapore time. Sample availability covers Oct 15–30; add availability for other dates. Dates before the simulated clock cannot be newly scheduled.';host.after(help);
  let month=9;
  function draw(){
   panel.replaceChildren();
   const select=document.createElement('select'); select.setAttribute('aria-label','Calendar month');
   months.forEach((name,i)=>select.add(new Option(name+' 2026',i,false,i===month)));
   select.onchange=()=>{month=Number(select.value);draw();}; panel.append(select);
   const grid=document.createElement('div');grid.className='english-calendar-grid';
   ['Sun','Mon','Tue','Wed','Thu','Fri','Sat'].forEach(day=>{const el=document.createElement('span');el.textContent=day;grid.append(el);});
   for(let i=0;i<new Date(2026,month,1).getDay();i++)grid.append(document.createElement('span'));
   for(let day=1;day<=new Date(2026,month+1,0).getDate();day++){
    const b=document.createElement('button');b.type='button';b.textContent=day;b.setAttribute('aria-label',`${months[month]} ${day}, 2026`);
    b.onclick=()=>{input.value=`2026-${pad(month+1)}-${pad(day)}`+(timed?'T'+(panel.querySelector('input')?.value||input.value.split('T')[1]||'17:00'):'');input.dispatchEvent(new Event('change',{bubbles:true}));panel.hidden=true;toggle.setAttribute('aria-expanded','false');input.focus();};grid.append(b);
   }panel.append(grid);
   if(timed){const label=document.createElement('label');label.textContent='Time (24-hour, HH:mm)';const time=document.createElement('input');time.type='text';time.placeholder='17:00';time.value=input.value.split('T')[1]||'17:00';time.oninput=()=>{if(input.value.includes('T')){input.value=input.value.split('T')[0]+'T'+time.value;validate();}};label.append(time);panel.append(label);}
  }
  toggle.onclick=()=>{panel.hidden=!panel.hidden;toggle.setAttribute('aria-expanded',String(!panel.hidden));if(!panel.hidden){month=Number(input.value.slice(5,7))-1;if(!(month>=0&&month<12))month=9;draw();}};
  host.addEventListener('keydown',e=>{if(e.key==='Escape'){panel.hidden=true;toggle.setAttribute('aria-expanded','false');toggle.focus();e.stopPropagation();}});
 }
 const scan=()=>document.querySelectorAll('input[type="date"],input[type="datetime-local"]').forEach(install);
 new MutationObserver(scan).observe(document.body,{childList:true,subtree:true});scan();
})();
