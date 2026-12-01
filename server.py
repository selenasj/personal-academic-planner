#!/usr/bin/env python3
"""Local-only server. Run with Python 3.11+; no third-party packages needed."""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from secrets import token_urlsafe, compare_digest
from threading import Lock
from urllib.parse import urlsplit

from planner.core import ROOT, Store, Problem, digest, recommend_course
from planner import agent
from planner.baseline import baseline_chat
from planner.intent import interpret_intent
from planner._session_lock import session_lock, SessionBusy


class Server(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, port, runtime):
        self.runtime = Path(runtime)
        self.store = Store(runtime); self.stores = {}; self.lock = Lock(); self.token = token_urlsafe(32)
        self.study_path = Path(runtime)/'study-records.json'
        self.ai_busy = False
        super().__init__(('127.0.0.1',port),Handler)
        self.origin = f'http://127.0.0.1:{self.server_port}'

    def store_for(self, session_id):
        if not session_id:
            return self.store
        if not re.fullmatch(r'[A-Za-z0-9_-]{16,64}', session_id):
            raise Problem('Invalid planner session. Refresh the page.', 400)
        if session_id not in self.stores:
            self.stores[session_id] = Store(self.runtime/'sessions'/session_id)
        return self.stores[session_id]

    def snapshot(self, store=None):
        data = (store or self.store).view(); data['model'] = agent.status(); data['ai_busy'] = self.ai_busy
        return data


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup(); self.connection.settimeout(15)

    def log_message(self, *_): pass

    @property
    def planner_store(self):
        return self.server.store_for(self.headers.get('X-Planner-Session'))

    def send(self, code, body, mime='application/json; charset=utf-8', attachment=False):
        if isinstance(body, dict): body = json.dumps(body,ensure_ascii=False).encode()
        elif isinstance(body,str): body=body.encode()
        self.send_response(code); self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(body))); self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'self'; object-src 'none'; base-uri 'none'")
        self.end_headers()
        try: self.wfile.write(body)
        except (BrokenPipeError,ConnectionResetError): pass

    def allowed(self, api=False):
        if self.headers.get('Host') != self.server.origin.removeprefix('http://'):
            self.send(403,{'error':'Use the local address shown in the terminal.'}); return False
        if self.headers.get('Origin') not in [None,self.server.origin]:
            self.send(403,{'error':'Cross-origin requests are not allowed.'}); return False
        if api and not compare_digest(self.headers.get('X-Planner-Token',''),self.server.token):
            self.send(403,{'error':'Refresh the page to reconnect.'}); return False
        return True

    def do_GET(self):
        if not self.allowed(api=self.path.startswith('/api/')): return
        if self.path=='/api/state':
            with self.server.lock: self.send(200,self.server.snapshot(self.planner_store))
            return
        if self.path=='/api/study_records':
            with self.server.lock:
                records=json.loads(self.server.study_path.read_text()) if self.server.study_path.exists() else []
                self.send(200,{'records':records})
            return
        assets={'/i18n.js':('i18n.js','text/javascript; charset=utf-8'),'/i18n.css':('i18n.css','text/css; charset=utf-8'),'/date-picker.js':('date-picker.js','text/javascript; charset=utf-8'),'/':('index.html','text/html; charset=utf-8'),'/app.js':('app.js','text/javascript; charset=utf-8'),'/style.css':('style.css','text/css; charset=utf-8'),
                '/baseline':('baseline.html','text/html; charset=utf-8'),'/baseline.js':('baseline.js','text/javascript; charset=utf-8'),'/baseline.css':('baseline.css','text/css; charset=utf-8')}
        assets.update({'/study-recorder':('study-recorder.html','text/html; charset=utf-8'),
                       '/study-recorder.js':('study-recorder.js','text/javascript; charset=utf-8'),
                       '/study-recorder.css':('study-recorder.css','text/css; charset=utf-8')})
        if self.path not in assets: self.send(404,{'error':'Not found.'}); return
        file,mime=assets[self.path]; text=(ROOT/'static'/file).read_text()
        if file in ('index.html','baseline.html','study-recorder.html'):
            text=text.replace('PLANNER_TOKEN',self.server.token)
        if file=='baseline.html':
            text=text.replace('BASELINE_CONFIGURED','true' if agent.status()['configured'] else 'false')
        self.send(200,text,mime)

    def do_POST(self):
        if not self.allowed(api=True):return
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=250000 or self.headers.get_content_type()!='application/json' or self.headers.get('Transfer-Encoding'):raise Problem('Invalid request format.')
            data=json.loads(self.rfile.read(length))
            if not isinstance(data,dict):raise Problem('Invalid request format.')
            action=self.path.removeprefix('/api/')
            if action=='study_records':
                allowed={'participant_id','condition','task','interface_language','completion','control_rating',
                         'assumption_rating','corrections','model_failures','approval_boundary','memory_result',
                         'observer_notes','consent_confirmed'}
                if set(data)!=allowed:raise Problem('The study record has missing or unexpected fields.')
                participant=str(data['participant_id']).strip()
                notes=str(data['observer_notes']).strip()
                if not participant or len(participant)>20 or len(notes)>2000:raise Problem('Use an anonymous participant code and notes of at most 2,000 characters.')
                if data['condition'] not in ('interactive','baseline') or data['task'] not in ('A','B','C') or data['interface_language'] not in ('en','zh') or data['completion'] not in ('met','partial','not_met'):
                    raise Problem('Choose valid study conditions and outcomes.')
                if data['approval_boundary'] not in ('yes','no','na') or data['memory_result'] not in ('correct','incorrect','na') or data['consent_confirmed'] is not True:
                    raise Problem('Confirm consent and choose the applicable checks.')
                for key in ('control_rating','assumption_rating'):
                    if not isinstance(data[key],int) or not 1<=data[key]<=5:raise Problem('Ratings must be between 1 and 5.')
                for key in ('corrections','model_failures'):
                    if not isinstance(data[key],int) or not 0<=data[key]<=20:raise Problem('Counts must be between 0 and 20.')
                record={**data,'record_id':'REC_'+token_urlsafe(6),'created_at':datetime.now(timezone.utc).isoformat(timespec='seconds')}
                with self.server.lock:
                    records=json.loads(self.server.study_path.read_text()) if self.server.study_path.exists() else []
                    records.append(record);temp=self.server.study_path.with_suffix('.tmp')
                    temp.write_text(json.dumps(records,ensure_ascii=False,indent=2)+'\n');temp.replace(self.server.study_path)
                self.send(200,{'record':record,'count':len(records)})
            elif action=='baseline_chat':
                with self.server.lock:
                    if self.server.ai_busy:raise Problem('Another model request is running. Please wait.',409)
                    self.server.ai_busy=True
                try: result=baseline_chat(data.get('messages'), language=data.get('language','en'))
                finally:
                    with self.server.lock:self.server.ai_busy=False
                self.send(200,result)
            elif action=='interpret_intent':
                with self.server.lock:
                    store=self.planner_store; s=store.state
                    if data.get('state_version')!=s['state_version']:raise Problem('The data changed. Refresh and try again.',409)
                    interpreted=interpret_intent(data.get('message'),s['inputs'],s['memory'],data.get('answers'))
                    result={'intent':interpreted}
                    if interpreted['status']=='memory_proposal':
                        store.mutate('propose_memory',{'state_version':s['state_version'],
                            'candidate':interpreted['candidate'],'request_text':data['message']})
                    elif interpreted['status']=='delete_memory':
                        store.mutate('delete_memory',{'state_version':s['state_version'],
                            'preference_id':interpreted['preference_id']})
                    elif interpreted['status']=='recommendation':
                        result['recommendation']=recommend_course(s['inputs'],s['memory'],interpreted['course_id'])
                    result['state']=self.server.snapshot(store)
                    self.send(200,result)
            elif action=='request_change':
                with self.server.lock:
                    store=self.planner_store; s=store.state
                    if data.get('state_version')!=s['state_version']:raise Problem('The data changed. Refresh and try again.',409)
                    if self.server.ai_busy:raise Problem('A model request is already running. Please wait.',409)
                    version=s['state_version']; self.server.ai_busy=True
                try: interpreted=agent.interpret_change(data.get('message'), language=data.get('language','en'))
                finally:
                    with self.server.lock:self.server.ai_busy=False
                with self.server.lock:
                    s=store.state
                    if s['state_version']!=version:raise Problem('The plan changed while the request was interpreted. Refresh and retry.',409)
                    if interpreted['status']!='ready':
                        self.send(200,{'clarification':interpreted,'state':self.server.snapshot(store)})
                    else:
                        store.mutate('propose_change',{'state_version':version,'request_text':data['message'],
                                                                   'change':interpreted['change'],'source':interpreted['source']})
                        self.send(200,{'interpretation':interpreted,'state':self.server.snapshot(store)})
            elif action=='explain_change':
                with self.server.lock:
                    store=self.planner_store; s=store.state
                    if data.get('state_version')!=s['state_version']:raise Problem('The data changed. Refresh and try again.',409)
                    if not s.get('change_proposal'):raise Problem('Request a change proposal first.')
                    if self.server.ai_busy:raise Problem('A model request is already running. Please wait.',409)
                    proposal=deepcopy(s['change_proposal']); version=s['state_version']; self.server.ai_busy=True
                try: result=agent.explain_change(proposal, language=data.get('language','en'))
                finally:
                    with self.server.lock:self.server.ai_busy=False
                with self.server.lock:
                    s=store.state
                    if s['state_version']!=version:raise Problem('The proposal changed while the explanation was generated. Retry on the current version.',409)
                    s['change_proposal']['explanation']=result
                    store.event('Change explained',f'{result["model"]} · The change still awaits user approval.')
                    s['state_version']+=1; store.save();self.send(200,self.server.snapshot(store))
            elif action=='explain':
                with self.server.lock:
                    store=self.planner_store; s=store.state
                    if data.get('state_version')!=s['state_version']:raise Problem('The data changed. Please try again.',409)
                    if not s['draft']:raise Problem('Generate a draft first.')
                    if self.server.ai_busy:raise Problem('The model is generating an explanation. Please wait.',409)
                    inputs,draft=deepcopy(s['inputs']),deepcopy(s['draft'])
                    version=s['state_version']; self.server.ai_busy=True
                try: result=agent.explain(inputs,draft, language=data.get('language','en'))
                finally:
                    with self.server.lock:self.server.ai_busy=False
                with self.server.lock:
                    s=store.state
                    if s['state_version']!=version:raise Problem('The draft changed while the explanation was generated. Request an explanation for the new version.',409)
                    s['draft']['explanation']=result
                    store.event('AI explanation generated',f'{result["model"]} · Explanation applies only to the current draft; no approval was performed.')
                    s['state_version']+=1; store.save();self.send(200,self.server.snapshot(store))
            else:
                if action=='propose_change':raise Problem('Use the change-request flow to interpret and review a change.',404)
                with self.server.lock:
                    store=self.planner_store; store.mutate(action,data); self.send(200,self.server.snapshot(store))
        except Problem as exc:self.send(exc.status,{'error':str(exc)})
        except (ValueError,KeyError,TypeError,UnicodeError):self.send(400,{'error':'Invalid input data. Please check it and try again.'})
        except Exception:self.send(500,{'error':'The operation did not complete. Check the local files or terminal; do not assume the plan was saved.'})


def main():
    p=argparse.ArgumentParser();p.add_argument('--port',type=int,default=8765);p.add_argument('--runtime',type=Path,default=ROOT/'runtime');args=p.parse_args()
    args.runtime.mkdir(parents=True,exist_ok=True)
    try:
        with session_lock(args.runtime/'server.lock'):
            with Server(args.port,args.runtime) as server:
                print(f'Personal Academic Planner\nLocal: {server.origin}\nData: {args.runtime}\nCtrl+C to stop.',flush=True)
                try:server.serve_forever()
                except KeyboardInterrupt:pass
    except SessionBusy:
        p.exit(1,'This workspace is already running. Use its existing browser tab or stop the other server first.\n')


if __name__=='__main__':main()
