'use strict';
const token=document.querySelector('meta[name="planner-token"]').content;
const $=selector=>document.querySelector(selector);
let records=[];
async function request(path,data){const response=await fetch('/api/'+path,{method:data?'POST':'GET',headers:{'Content-Type':'application/json','X-Planner-Token':token},body:data?JSON.stringify(data):undefined});const result=await response.json();if(!response.ok)throw Error(result.error||'The request did not complete.');return result;}
function escapeText(value){return String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));}
function render(){
 $('#record-count').textContent=records.length?`${records.length} local records. Export after each study session.`:'No records yet.';
 $('#records').innerHTML=records.length?records.map(record=>`<tr><td>${escapeText(record.participant_id)}</td><td>${record.condition==='interactive'?'Interactive':'Baseline'}</td><td>${escapeText(record.task)}</td><td>${record.interface_language==='zh'?'中文':'English'}</td><td>${escapeText(record.completion)}</td><td>${record.control_rating}/5</td><td>${record.assumption_rating}/5</td><td>${record.corrections}</td><td>${record.model_failures}</td><td>${escapeText(record.created_at.slice(0,19).replace('T',' '))}</td></tr>`).join(''):'<tr><td colspan="10">No records saved in this runtime.</td></tr>';
}
function download(name,content,type){const url=URL.createObjectURL(new Blob([content],{type}));const link=document.createElement('a');link.href=url;link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(url),500);}
function csv(){const fields=['record_id','created_at','participant_id','condition','task','interface_language','completion','control_rating','assumption_rating','corrections','model_failures','approval_boundary','memory_result','observer_notes'];const cell=value=>'"'+String(value??'').replaceAll('"','""')+'"';return [fields.join(','),...records.map(record=>fields.map(field=>cell(record[field])).join(','))].join('\n');}
$('#record-form').addEventListener('submit',async event=>{
 event.preventDefault();const values=Object.fromEntries(new FormData(event.target));
 const data={participant_id:values.participant_id,condition:values.condition,task:values.task,interface_language:values.interface_language,completion:values.completion,control_rating:Number(values.control_rating),assumption_rating:Number(values.assumption_rating),corrections:Number(values.corrections),model_failures:Number(values.model_failures),approval_boundary:values.approval_boundary,memory_result:values.memory_result,observer_notes:values.observer_notes||'',consent_confirmed:values.consent_confirmed==='on'};
 try{const result=await request('study_records',data);records.push(result.record);render();$('#save-status').textContent='Record saved locally.';event.target.reset();event.target.elements.control_rating.value=3;event.target.elements.assumption_rating.value=3;event.target.elements.corrections.value=0;event.target.elements.model_failures.value=0;}catch(error){$('#save-status').textContent=error.message;}
});
$('#export-json').addEventListener('click',()=>download('academic-planner-study-records.json',JSON.stringify({exported_at:new Date().toISOString(),records},null,2),'application/json'));
$('#export-csv').addEventListener('click',()=>download('academic-planner-study-records.csv',csv(),'text/csv'));
request('study_records').then(result=>{records=result.records;render();}).catch(error=>{$('#save-status').textContent=error.message;});
