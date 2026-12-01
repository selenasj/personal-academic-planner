const root=document.body, token=root.dataset.token, configured=root.dataset.configured==='true';
const messages=[], events=[];
const $=selector=>document.querySelector(selector);
const status=$('#model-status');
status.textContent=configured?'Model key detected. Send a message to verify a live response in this session.':'Model not configured. Add OPENROUTER_API_KEY to this project’s .env file and restart the server before the participant study.';
status.classList.toggle('ready',configured);
$('#send').disabled=!configured;
$('#message').disabled=!configured;

function render(){
  const area=$('#messages');area.replaceChildren();
  if(!messages.length){const empty=document.createElement('p');empty.className='empty';empty.textContent='Ask about the sample study plan or paste a task from the study sheet.';area.append(empty);return;}
  for(const message of messages){
    const bubble=document.createElement('div');bubble.className=`bubble ${message.role}`;
    const label=document.createElement('small');label.textContent=message.role==='user'?'Student':'Chat planner';
    const text=document.createElement('div');text.textContent=message.content;
    bubble.append(label,text);area.append(bubble);
  }
  area.scrollTop=area.scrollHeight;
}

$('#chat-form').addEventListener('submit',async event=>{
  event.preventDefault();if(!configured)return;
  const text=$('#message').value.trim();if(!text)return;
  const conversation=[...messages,{role:'user',content:text}];
  $('#send').disabled=true;$('#error').textContent='';
  const started=new Date().toISOString();
  try{
    const response=await fetch('/api/baseline_chat',{method:'POST',headers:{'Content-Type':'application/json','X-Planner-Token':token},body:JSON.stringify({messages:conversation,language:window.plannerLanguage?.()||'en'})});
    const result=await response.json();
    if(!response.ok)throw Error(result.error||'The model request failed.');
    messages.push({role:'user',content:text},{role:'assistant',content:result.reply});
    events.push({started_at:started,finished_at:new Date().toISOString(),kind:'live_model_reply',model:result.model,usage:result.usage||{}});
    $('#message').value='';status.textContent=`Live response received from ${result.model}. No planner state was saved.`;
    render();
  }catch(error){
    $('#error').textContent=error.message;
    events.push({started_at:started,finished_at:new Date().toISOString(),kind:'error',message:error.message});
  }finally{$('#send').disabled=false;}
});

$('#reset').addEventListener('click',()=>{
  messages.length=0;events.length=0;$('#message').value='';$('#error').textContent='';
  status.textContent=configured?'Model key detected. Send a message to verify a live response in this session.':'Model not configured. Add OPENROUTER_API_KEY to this project’s .env file and restart the server before the participant study.';
  render();
});
$('#export').addEventListener('click',()=>{
  const record={condition:'basic_chat_planner',interface_language:window.plannerLanguage?.()||'en',exported_at:new Date().toISOString(),simulation_time:'2026-10-14T20:00:00+08:00',model_configured:configured,messages,events};
  const object=URL.createObjectURL(new Blob([JSON.stringify(record,null,2)],{type:'application/json'}));
  const link=document.createElement('a');link.href=object;link.download='basic-chat-transcript.json';document.body.append(link);link.click();
  setTimeout(()=>{URL.revokeObjectURL(object);link.remove();},60000);
});

document.addEventListener("planner-language-change",e=>events.push({kind:"interface_language_changed",language:e.detail.language,at:new Date().toISOString()}));
