#!/usr/bin/env python3
"""Isolated #9 preview operator. MacBook only; no credentials are written locally."""
import argparse, json, os, re, secrets, select, shutil, ssl, subprocess, sys, threading, time
from pathlib import Path
import urllib.error, urllib.parse, urllib.request

PIN="7a534f0274d3bb4ad81431912f2593cec23af22d"
FILES=("worker/notifications-entry.mjs","worker/alert-cycle.mjs","worker/alerts.mjs","worker/pushover.mjs","worker/scheduler.mjs","worker/notifications-entry.test.mjs","worker/index.mjs","worker/schema.mjs","worker/status-storage.mjs","worker/d1-status.mjs","worker/test-support/cloudflare-workers-loader.mjs","worker/wrangler.notifications.example.toml")
MIN={"workers_requests":500,"do_requests":500,"do_gb_seconds":1000,"sqlite_rows_read":10000,"sqlite_rows_written":2000,"kv_reads":500,"kv_writes":20,"kv_deletes":5,"kv_lists":5}
TOKEN=re.compile(r"^[a-f0-9]{64}$")

class Hold(RuntimeError): pass
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        raise urllib.error.HTTPError(req.full_url,code,"Redirect refused",headers,fp)
def tls_context():
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); ctx.load_default_certs()
    return ctx
def opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPSHandler(context=tls_context()),NoRedirect())
def valid_url(worker,value):
    u=urllib.parse.urlsplit(value)
    if u.scheme!="https" or not u.hostname or u.username or u.password or u.port or not u.hostname.startswith(worker+".") or not u.hostname.endswith(".workers.dev") or u.path not in ("","/") or u.query or u.fragment: raise Hold("Expected this run's exact HTTPS workers.dev hostname, without path/query.")
    return "https://"+u.hostname

def no_cf_env():
    names=("CLOUDFLARE_API_TOKEN","CLOUDFLARE_ACCOUNT_ID","CLOUDFLARE_API_KEY","CLOUDFLARE_EMAIL")
    if any(os.environ.get(k) for k in names): raise Hold("Unset Cloudflare API/account environment overrides; use Wrangler's local OAuth profile.")
def quotas_ok(values): return all(values.get(k,-1)>=v for k,v in MIN.items())

def bounded_input(prompt,deadline):
    print(prompt,end="",flush=True)
    remaining=deadline-time.monotonic()
    if remaining<=0 or not select.select([sys.stdin],[],[],remaining)[0]: raise Hold("Operator prompt deadline expired; safe stop only.")
    line=sys.stdin.readline()
    if line=="": raise Hold("Operator input closed; safe stop only.")
    if time.monotonic()>deadline: raise Hold("Operator response arrived after deadline; safe stop only.")
    return line.strip()
def kv_list_args(config): return ["kv","namespace","list","--config",str(config)]
def inventory_rows(raw):
    data=json.loads(raw)
    if isinstance(data,dict): data=data.get("result",data.get("namespaces"))
    if not isinstance(data,list) or not all(isinstance(x,dict) for x in data): raise Hold("KV namespace inventory is not the expected JSON list.")
    return data
def validate_base_config(c):
    keys={"name","main","compatibility_date","account_id","workers_dev","preview_urls","vars","kv_namespaces","durable_objects","migrations","triggers","observability"}
    if not isinstance(c,dict) or set(c)!=keys: raise Hold("Base config contains missing or unexpected fields.")
    if c["main"]!="notifications-entry.mjs" or c["compatibility_date"]!="2026-01-01" or c["workers_dev"] is not False or c["preview_urls"] is not False: raise Hold("Base config entrypoint/date/private shape mismatch.")
    if c["vars"]!={"DNS_HOSTS":"[]","ALERTS_ENABLED":"false","ALERT_DIAGNOSTICS":"true"}: raise Hold("Base config vars mismatch.")
    if not re.fullmatch(r"hs9-[a-f0-9]{16}",c["name"]) or not re.fullmatch(r"[a-f0-9]{32}",c["account_id"]): raise Hold("Base Worker/account identity mismatch.")
    b=c["kv_namespaces"]
    if not isinstance(b,list) or len(b)!=1 or not isinstance(b[0],dict) or set(b[0])!={"binding","id"} or b[0]["binding"]!="STATUS_KV" or not isinstance(b[0]["id"],str) or not re.fullmatch(r"[a-f0-9]{32}",b[0]["id"]): raise Hold("Base config must have exactly one STATUS_KV.")
    if c["durable_objects"]!={"bindings":[{"name":"ALERT_COORDINATOR","class_name":"AlertCoordinator"}]} or c["migrations"]!=[{"tag":"alerts-v1","new_sqlite_classes":["AlertCoordinator"]}]: raise Hold("Base DO/migration shape mismatch.")
    if c["triggers"]!={"crons":[]} or c["observability"]!={"enabled":True,"head_sampling_rate":1}: raise Hold("Base Cron/observability shape mismatch.")
    return True
def stop_config(c):
    out=json.loads(json.dumps(c)); out["vars"]["ALERTS_ENABLED"]="false"; out["triggers"]={"crons":[]}; out["workers_dev"]=False
    return out
def valid_run_config(run,base):
    validate_base_config(base)
    if not isinstance(run,dict) or set(run)!=set(base): return False
    expected=json.loads(json.dumps(base)); expected["workers_dev"]=run.get("workers_dev"); expected["vars"]["ALERTS_ENABLED"]=run.get("vars",{}).get("ALERTS_ENABLED"); expected["triggers"]=run.get("triggers")
    expected["observability"]={"logs":{"enabled":True,"head_sampling_rate":1,"invocation_logs":True,"persist":True}}
    return run.get("workers_dev") in (True,False) and run==expected and run["vars"]["ALERTS_ENABLED"] in ("true","false") and run["triggers"] in ({"crons":[]},{"crons":["* * * * *"]})

class Operator:
    def __init__(self,root,config_path):
        self.root=root; self.wd=root/"worker"; self.run=secrets.token_hex(6)
        self.base_cfg=Path(config_path).expanduser().resolve()
        if self.base_cfg.parent!=self.wd.resolve() or self.base_cfg.name!="wrangler.hs9.local.json": raise Hold("Pass existing worker/wrangler.hs9.local.json only.")
        self.base=json.loads(self.base_cfg.read_text()); self.worker=self.base.get("name",""); self.account=self.base.get("account_id","")
        b=self.base.get("kv_namespaces",[])
        if not re.fullmatch(r"hs9-[a-f0-9]{16}",self.worker) or not re.fullmatch(r"[a-f0-9]{32}",self.account) or len(b)!=1 or b[0].get("binding")!="STATUS_KV" or not re.fullmatch(r"[a-f0-9]{32}",b[0].get("id","")): raise Hold("Existing HS9 Worker/account/KV shape mismatch.")
        validate_base_config(self.base)
        self.kv_id=b[0]["id"]; self.kvslug=self.worker+"-kv"; self.cfg=self.wd/f".wrangler.hs9-run-{self.run}.json"
        self.evidence=self.wd/".wrangler"/f"notification-evidence-{self.run}.json"
        self.url=self.read=None; self.writes={}; self.started=self.stopped=None
        self.stop_requested=threading.Event(); self.stop_done=threading.Event(); self.stop_error=None
        self.lock=threading.Lock(); self.evlock=threading.Lock(); self.timer=None; self.records=[]
        self.worker_created=False; self.kv_created=False; self.cleanup_attempted=False
    def cmd(self,args,stdin=None,interactive=False,timeout=180,allow_fail=False,show=False):
        env=os.environ.copy()
        for k in ("HTTP_PROXY","HTTPS_PROXY","ALL_PROXY","http_proxy","https_proxy","all_proxy","SSLKEYLOGFILE"): env.pop(k,None)
        full=["npx","--yes","wrangler@4.172.1",*map(str,args)]
        if interactive: p=subprocess.run(full,cwd=self.wd,env=env,timeout=timeout)
        else: p=subprocess.run(full,cwd=self.wd,env=env,stdin=None if stdin is not None else subprocess.DEVNULL,input=stdin,capture_output=True,text=False,timeout=timeout)
        if p.returncode and not allow_fail: raise Hold(f"Wrangler failed ({p.returncode}); output withheld. Stop safely.")
        if show and not interactive: print((p.stdout or b"").decode(errors="replace")+(p.stderr or b"").decode(errors="replace"))
        return p
    def record(self,stage,**data):
        with self.evlock:
            self.records.append({"utc":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()),"stage":stage,**data})
            self.evidence.parent.mkdir(parents=True,exist_ok=True); tmp=self.evidence.with_suffix(".tmp")
            tmp.write_text(json.dumps({"runtime_pin":PIN,"run_id":self.run,"worker":self.worker,"kv_id":self.kv_id,"operator_confirmed":self.records},indent=2)+"\n")
            os.chmod(tmp,0o600); tmp.replace(self.evidence)
    def config(self,alerts=False,cron=False,workers_dev=True):
        c=json.loads(json.dumps(self.base)); c["workers_dev"]=workers_dev; c["preview_urls"]=False
        c.setdefault("vars",{}).update({"DNS_HOSTS":"[]","ALERTS_ENABLED":"true" if alerts else "false","ALERT_DIAGNOSTICS":"true"})
        c["observability"]={"logs":{"enabled":True,"head_sampling_rate":1,"invocation_logs":True,"persist":True}}
        c["triggers"]={"crons":["* * * * *"] if cron else []}
        self.cfg.parent.mkdir(parents=True,exist_ok=True)
        self.cfg.write_text(json.dumps(c,indent=2)+"\n"); os.chmod(self.cfg,0o600)
    def deploy(self):
        self.worker_created=True  # A failed deploy can still have created a script; inventory before cleanup.
        p=self.cmd(["deploy","--config",self.cfg],timeout=240)
        return (p.stdout+p.stderr).decode(errors="replace")
    def present_worker(self):
        p=self.cmd(["deployments","list","--name",self.worker,"--json","--config",self.cfg],timeout=60,allow_fail=True)
        if p.returncode:
            e=(p.stdout+p.stderr).decode(errors="replace").lower()
            if any(x in e for x in ("not found","10007","404")): return False
            raise Hold("Worker deployment inventory ambiguous; refusing.")
        try: data=json.loads(p.stdout)
        except Exception: raise Hold("Worker deployment inventory not JSON; refusing.")
        if isinstance(data,dict): data=data.get("deployments")
        if not isinstance(data,list): raise Hold("Worker deployment inventory shape unknown; refusing.")
        return bool(data)
    def present_kv(self):
        rows=inventory_rows(self.cmd(kv_list_args(self.cfg),timeout=60).stdout)
        matches=[x for x in rows if x.get("id")==self.kv_id and x.get("title")==self.kvslug]
        if len(matches)>1: raise Hold("Duplicate exact KV identity; refusing deletion.")
        return len(matches)==1

    def pin(self):
        def git(*a): return subprocess.check_output(["git",*a],cwd=self.root,text=True).strip()
        if Path(git("rev-parse","--show-toplevel")).resolve()!=self.root.resolve() or git("rev-parse","HEAD")!=PIN: raise Hold("Repository must remain detached at exact runtime pin 7a534f0.")
        tracked=git("ls-tree","-r","--name-only",PIN,"--","worker").splitlines()
        if not tracked or git("status","--porcelain","--untracked-files=all","--","worker"): raise Hold("Complete Worker runtime tree has changes or untracked content.")
        for path in tracked:
            if git("rev-parse",f"{PIN}:{path}")!=git("hash-object",path): raise Hold(f"Complete Worker-tree drift: {path}")
        if git("status","--porcelain","--untracked-files=all","--",".gitignore"): raise Hold("Runtime checkout .gitignore must remain unchanged.")
        if git("status","--porcelain","--untracked-files=all","--","tools/notification-preview.py")!="?? tools/notification-preview.py": raise Hold("Runner must be the sole untracked file copied from reviewed PR commit.")
        if self.cfg.exists() or self.evidence.exists(): raise Hold("Local run-ID collision.")
    def quota_gate(self,label):
        print(label)
        vals={k:int(x) if (x:=input(f"  remaining {k} (min {v}): ").strip()).isdigit() else -1 for k,v in MIN.items()}
        if not quotas_ok(vals): raise Hold("Quota reserve missing/below threshold.")
        if input("Confirm separate production buffer remains (BUFFER): ").strip()!="BUFFER": raise Hold("Production buffer not confirmed.")
    def preflight(self):
        no_cf_env(); self.pin()
        ver=self.cmd(["--version"],timeout=60).stdout.decode()
        if "4.172.1" not in ver: raise Hold("Expected npx Wrangler 4.172.1.")
        if self.cmd(["whoami","--account",self.account,"--json"],timeout=60).returncode: raise Hold("Local Wrangler OAuth is not authenticated for configured account.")
        validate_base_config(self.base)
        if input("Confirm Workers Free plan (FREE): ").strip()!="FREE": raise Hold("Free plan not confirmed.")
        if input("Confirm Workers Logs quota/retention (LOGS): ").strip()!="LOGS": raise Hold("Logs reserve not confirmed.")
        listed=self.cmd(["secret","list","--format","json","--config",str(self.base_cfg)],timeout=60)
        try: secret_names={x.get("name") for x in json.loads(listed.stdout)}
        except Exception: raise Hold("Cannot verify existing Pushover secret names.")
        if not {"PUSHOVER_APP_TOKEN","PUSHOVER_USER_KEY"}.issubset(secret_names): raise Hold("Existing Pushover test secrets missing; do not re-enter them here.")
        self.quota_gate("Pre-run account-wide quota gate")
        if input("Confirm production buffer (BUFFER): ").strip()!="BUFFER": raise Hold("Production buffer not confirmed.")
        print("Adoption target:",self.worker,"KV:",self.kvslug,"ID:",self.kv_id,"Account:",self.account)
    def create(self):
        self.config(alerts=False,cron=False,workers_dev=False)
        if not self.present_worker(): raise Hold("Existing Worker not found; runner never creates it.")
        p=self.cmd(kv_list_args(self.cfg),timeout=60); rows=inventory_rows(p.stdout)
        found=[x for x in rows if x.get("id")==self.kv_id and x.get("title")==self.kvslug]
        if len(found)!=1: raise Hold("Exact existing KV title+ID not found; no changes.")
        if input(f"Explicitly adopt existing Worker and KV (ADOPT {self.worker}): ").strip()!=f"ADOPT {self.worker}": raise Hold("Adoption not authorized; no secret changes.")
        self.worker_created=True; self.kv_created=True
        self.record("adopted_inventory",worker=self.worker,kv_title=self.kvslug,kv_id_confirmed=True)
        print("Adopted existing resources only. No creation.")
    def secret(self,key,value):
        raw=bytearray(value.encode())
        try: self.cmd(["secret","put",key,"--config",self.cfg],stdin=bytes(raw)+b"\n",timeout=90)
        finally: raw[:]=b"\0"*len(raw)
    def secrets(self):
        self.read=secrets.token_hex(32); a=secrets.token_hex(32); b=secrets.token_hex(32)
        if len({self.read,a,b})!=3: raise Hold("Token collision.")
        self.writes={"node-a":a,"node-b":b}
        for k,v in (("READ_TOKEN",self.read),("WRITE_TOKENS",json.dumps(self.writes,separators=(",",":")))): self.secret(k,v)
        a=b=None
    def request(self,path,method="GET",body=None,token=None):
        headers={"Accept":"application/json"}
        if token: headers["Authorization"]="Bearer "+token
        if body is not None: headers["Content-Type"]="application/json"
        req=urllib.request.Request(self.url+path,data=body,headers=headers,method=method)
        try:
            with opener().open(req,timeout=15) as r: return r.status,r.read(65536)
        except urllib.error.HTTPError as e: return e.code,e.read(4096)
    def snapshot(self):
        return {"schema_version":1,"agent_version":"0.1.0-alpha.2","host":"node-a","generated_at":int(time.time()),
                "metrics":{"cpu_pct":0,"ram_pct":0,"disk_pct":0,"ram_total_bytes":100,"disk_free_bytes":100,"uptime_seconds":1},
                "history":{"cpu":[],"ram":[]},"containers":{"synthetic-private-container":True},"targets":{"docker":True},"infrastructure":{}}
    def upload(self):
        with self.lock:
            if self.stop_requested.is_set(): raise Hold("Stop requested; no more writes.")
            body=json.dumps(self.snapshot(),separators=(",",":")).encode()
            code,_=self.request("/v1/status/node-a","POST",body,self.writes["node-a"])
            if code!=204: raise Hold(f"Synthetic node-a upload HTTP {code}; HOLD.")
        print("Synthetic fixture accepted (HTTP 204 only; not a product PASS). node-b not uploaded.")
    def status(self):
        code,body=self.request("/v1/status","GET",None,self.read)
        if code!=200: raise Hold(f"Status read HTTP {code}.")
        return json.loads(body)
    def wait(self,host,state,deadline):
        while time.monotonic()<deadline and not self.stop_done.is_set():
            if self.status().get("hosts",{}).get(host,{}).get("state")==state:
                self.record("status",host=host,state=state); return
            time.sleep(20)
        raise Hold(f"Did not observe {host}={state} before deadline/stop.")
    def deploy_state(self,alerts,cron=True):
        with self.lock:
            if self.stop_requested.is_set(): raise Hold("Stop requested; no further phase.")
            self.config(alerts=alerts,cron=cron); self.deploy()
    def stop(self,automatic=False):
        self.stop_requested.set()
        with self.lock:
            if self.stop_done.is_set(): return
            try:
                self.config(alerts=False,cron=False,workers_dev=False); self.deploy()
                self.stopped=time.monotonic(); self.record("stop_deployed",alerts_false=True,cron_empty=True)
                print("STOP deployed: ALERTS_ENABLED=false; Cron list empty.")
            except Exception as e: self.stop_error=str(e)
            finally: self.stop_done.set()
    def wait_healthy(self):
        deadline=self.started+15*60; last=time.monotonic(); self.upload()
        while time.monotonic()<deadline and not self.stop_done.is_set():
            ans=bounded_input(f"Inspect Logs: healthy cycle processed node-a=fresh/node-b=unknown, no push? HEALTHY {self.run} or WAIT {self.run}: ",min(deadline,time.monotonic()+120))
            if self.stop_requested.is_set() or time.monotonic()>=deadline: raise Hold("Healthy-cycle window ended.")
            if ans==f"HEALTHY {self.run}": self.record("healthy_cycle",processed=True,node_a_fresh=True,node_b_unknown=True,no_push=True); return
            if ans!=f"WAIT {self.run}": raise Hold("Healthy cycle not confirmed.")
            if time.monotonic()-last>=120: self.upload(); self.wait("node-a","fresh",time.monotonic()+90); last=time.monotonic()
            time.sleep(60)
        raise Hold("No healthy Cron cycle in 15 minutes.")
    def accept(self):
        self.started=time.monotonic(); self.deploy_state(False,True)
        self.timer=threading.Timer(max(0,55*60-(time.monotonic()-self.started)),self.stop,kwargs={"automatic":True}); self.timer.daemon=True; self.timer.start()
        print("Check the first Cron probe: constructed + state_read/probe_state_invalid before persistence, no write/send. Use NOT-OBSERVED only for missing visibility; FAIL for any observed contradiction.")
        unavailable=f"NOT-OBSERVED {self.run}"
        pre=input(f"PRE-PERSIST {self.run}, {unavailable}, or FAIL {self.run}: ").strip()
        if pre not in (f"PRE-PERSIST {self.run}",unavailable): raise Hold("Pre-persistence probe failed or response invalid.")
        baseline=pre!=unavailable
        self.record("constructor_before_persistence",status="PASS" if baseline else "NOT-OBSERVED",operator_confirmed=baseline)
        self.deploy_state(True,True)
        self.wait_healthy(); self.wait("node-a","stale",self.started+30*60)
        if input(f"Confirm exactly one real Pushover ALERT | node-a | Heartbeat (PUSH-ALERT {self.run}): ").strip()!=f"PUSH-ALERT {self.run}": raise Hold("Real alert push not confirmed.")
        self.record("alert_push",actual_device_push=True,count=1); time.sleep(125)
        if self.stop_requested.is_set(): raise Hold("Automatic T+55 stop.")
        if input(f"Confirm two further stale cycles, no duplicate alert (NO-DUP-ALERT {self.run}): ").strip()!=f"NO-DUP-ALERT {self.run}": raise Hold("Alert dedup not confirmed.")
        self.record("alert_dedup",two_cycles=True,no_duplicate=True)
        self.deploy_state(False,True)
        if self.stop_requested.is_set(): raise Hold("Automatic T+55 stop.")
        print("Dashboard Logs: compare constructor before persistence and later constructor. Same $workers.durableObjectId, distinct $metadata.requestId; second request correlates state_read -> probe_state_active. Count every constructor. No state_write/delivery_start and no Pushover push during probe. Never copy IDs/raw logs.")
        proof=input(f"DO-EVIDENCE {self.run} for complete evidence, {unavailable} only for missing visibility, FAIL {self.run} for any observed contradiction: ").strip()
        if proof==unavailable:
            self.record("provider_identity",status="NOT-OBSERVED")
        elif proof==f"DO-EVIDENCE {self.run}" and baseline:
            count=input("Total constructor events observed (count every event): ").strip()
            if not count.isascii() or not count.isdigit() or int(count)<2: raise Hold("Constructor evidence incomplete.")
            self.record("provider_identity",status="PASS",constructor_count=int(count),same_do_id=True,distinct_request_ids=True,active_probe_correlated=True,no_probe_write=True,no_probe_send=True)
        else: raise Hold("Provider probe failed, baseline missing, or response invalid.")
        self.deploy_state(True,True)
        if self.stop_requested.is_set(): raise Hold("Automatic T+55 stop.")
        if bounded_input(f"Delete only sentinel:v1:node-a in this KV namespace (DELETE-KV {self.run}): ",self.started+55*60)!=f"DELETE-KV {self.run}": raise Hold("KV deletion not authorized.")
        with self.lock:
            if self.stop_requested.is_set() or time.monotonic()>=self.started+55*60: raise Hold("Automatic T+55 stop; KV deletion prohibited.")
            self.cmd(["kv","key","delete","sentinel:v1:node-a","--namespace-id",self.kv_id,"--remote","--config",self.cfg],interactive=True)
        self.wait("node-a","unknown",time.monotonic()+8*60); time.sleep(125)
        if self.stop_requested.is_set(): raise Hold("Automatic T+55 stop.")
        if input(f"Confirm incident remains active, no recovery/duplicate during unknown cycles (UNKNOWN-QUIET {self.run}): ").strip()!=f"UNKNOWN-QUIET {self.run}": raise Hold("Unknown-state dedup not confirmed.")
        self.record("kv_unknown",node_a_unknown=True,incident_active=True,no_recovery=True)
        self.upload(); self.wait("node-a","fresh",time.monotonic()+3*60)
        if input(f"Confirm exactly one real Pushover RECOVERY | node-a | Heartbeat (PUSH-RECOVERY {self.run}): ").strip()!=f"PUSH-RECOVERY {self.run}": raise Hold("Real recovery push not confirmed.")
        self.record("recovery_push",actual_device_push=True,count=1); time.sleep(125)
        if self.stop_requested.is_set(): raise Hold("Automatic T+55 stop.")
        if input(f"Confirm two further healthy cycles, no extra recovery push (NO-DUP-RECOVERY {self.run}): ").strip()!=f"NO-DUP-RECOVERY {self.run}": raise Hold("Recovery dedup not confirmed.")
        self.record("recovery_dedup",two_cycles=True,no_extra_push=True)
    def cleanup(self):
        self.cleanup_attempted=True
        if self.started is not None and not self.stop_done.is_set(): self.stop()
        if self.stop_error: raise Hold("Stop deployment failed; do not delete resources. Use emergency/Dashboard Not-Aus.")
        if self.timer: self.timer.cancel()
        deadline=self.started+90*60 if self.started is not None else None
        wait=max(0,900-(time.monotonic()-self.stopped)) if self.stopped is not None else 0
        if wait:
            if deadline is not None and time.monotonic()+wait>=deadline: raise Hold("Propagation window exceeds 90-minute deadline; leave disabled.")
            print(f"Waiting {int(wait)}s for Cron stop propagation."); time.sleep(wait)
        if deadline is not None and time.monotonic()>=deadline: raise Hold("90-minute deadline passed; no deletion permitted.")
        if deadline is not None and bounded_input(f"Confirm no scheduled invocations/delivery attempts after propagation (PROPAGATED {self.run}): ",deadline)!=f"PROPAGATED {self.run}": raise Hold("Propagation not confirmed; leave resources disabled.")
        if deadline is not None and deadline-time.monotonic()<12*60: raise Hold("Less than 12 minutes remain; leave resources disabled.")
        print("Exact cleanup inventory:",self.worker,self.kvslug,self.kv_id)
        has_worker=self.present_worker() if self.worker_created else False
        if has_worker: self.cmd(["delete","--dry-run","--name",self.worker,"--config",self.cfg],timeout=60,show=True)
        if deadline is not None and bounded_input(f"Delete ONLY this adopted preview Worker and its exact KV namespace (DELETE {self.run}): ",deadline)!=f"DELETE {self.run}": raise Hold("Cleanup not authorized; resources remain disabled.")
        if deadline is not None and time.monotonic()>=deadline: raise Hold("90-minute deadline passed; no deletion permitted.")
        if has_worker:
            self.cmd(["delete","--name",self.worker,"--config",self.cfg],interactive=True)
            if deadline is not None and time.monotonic()>=deadline: raise Hold("90-minute deadline passed; KV deletion prohibited.")
            if self.present_worker(): raise Hold("Worker still in deployment inventory; cleanup HOLD.")
        if self.kv_created and self.present_kv():
            if deadline is not None and time.monotonic()>=deadline: raise Hold("90-minute deadline passed; KV deletion prohibited.")
            self.cmd(["kv","namespace","delete","--namespace-id",self.kv_id,"--config",self.cfg],interactive=True)
            if self.present_kv(): raise Hold("KV namespace still present; cleanup HOLD.")
        self.record("rollback",worker_absent=True,kv_absent=True,commands_succeeded=True)
        try: self.cfg.unlink()
        except OSError: print("Remove the non-secret local Wrangler config manually after checking rollback.")
        print("Operator-confirmed sanitized evidence retained (not a release/production PASS):",self.evidence)
    def run_all(self):
        self.preflight(); self.create(); self.secrets()
        if input(f"Temporarily enable this Worker's authenticated workers.dev endpoint (ENABLE-WORKERSDEV {self.run}): ").strip()!=f"ENABLE-WORKERSDEV {self.run}": raise Hold("workers.dev exposure not authorized.")
        self.config(alerts=False,cron=False,workers_dev=True); output=self.deploy()
        urls=re.findall(r"https://[A-Za-z0-9.-]+\.workers\.dev",output)
        candidate=urls[0] if len(set(urls))==1 else input("Paste exact workers.dev URL printed by Wrangler: ").strip()
        self.url=valid_url(self.worker,candidate)
        self.upload(); self.wait("node-a","fresh",time.monotonic()+180)
        if self.status().get("hosts",{}).get("node-b",{}).get("state")!="unknown": raise Hold("node-b must remain unknown; never upload it.")
        self.record("prestart",node_a_fresh=True,node_b_unknown=True,synthetic_fixture=True)
        if input("Reconfirm Workers Free (FREE): ").strip()!="FREE": raise Hold("Free plan not reconfirmed.")
        if input("Reconfirm Logs quota/retention (LOGS): ").strip()!="LOGS": raise Hold("Logs reserve not reconfirmed.")
        self.quota_gate("Immediate pre-Cron quota gate")
        if input(f"Start bounded #9 live test (START {self.run}): ").strip()!=f"START {self.run}": raise Hold("Live start not authorized.")
        self.accept(); self.stop(); self.cleanup()

def emergency(path,w):
    p=Path(path).expanduser().resolve()
    if sys.platform!="darwin" or sys.version_info<(3,9) or p.parent.name!="worker" or not re.fullmatch(r"\.wrangler\.hs9-run-[a-f0-9]{12}\.json",p.name):
        raise Hold("MacBook-only; exact generated HS9 run config required.")
    no_cf_env()
    c=json.loads(p.read_text())
    base_path=p.parent/"wrangler.hs9.local.json"
    if not base_path.is_file(): raise Hold("Exact HS9 base config missing; use Dashboard Not-Aus.")
    base=json.loads(base_path.read_text()); validate_base_config(base)
    if not valid_run_config(c,base) or c["name"]!=base["name"] or c["account_id"]!=base["account_id"] or c["kv_namespaces"]!=base["kv_namespaces"]:
        raise Hold("Emergency config differs from exact adopted HS9 identity/shape.")
    env=os.environ.copy()
    for k in ("HTTP_PROXY","HTTPS_PROXY","ALL_PROXY","http_proxy","https_proxy","all_proxy","SSLKEYLOGFILE"): env.pop(k,None)
    def run(args):
        r=subprocess.run(["npx","--yes","wrangler@4.172.1",*args],cwd=p.parent,env=env,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=180)
        if r.returncode: raise Hold("Emergency Wrangler command failed; use Dashboard Not-Aus.")
        return r.stdout
    run(["whoami","--account",base["account_id"],"--json"])
    d=json.loads(run(["deployments","list","--name",base["name"],"--json","--config",str(p)]))
    if isinstance(d,dict): d=d.get("deployments")
    if not isinstance(d,list) or not d: raise Hold("Existing Worker deployment not confirmed; use Dashboard Not-Aus.")
    rows=inventory_rows(run(kv_list_args(p)))
    exact=[x for x in rows if x.get("id")==base["kv_namespaces"][0]["id"] and x.get("title")==base["name"]+"-kv"]
    if len(exact)!=1: raise Hold("Exact adopted KV inventory not confirmed; use Dashboard Not-Aus.")
    stopped=stop_config(c)
    p.write_text(json.dumps(stopped,indent=2)+"\n"); os.chmod(p,0o600)
    run(["deploy","--config",str(p)])
    print("Emergency stop deployed: ALERTS_ENABLED=false, Cron empty, workers_dev=false. Verify in Dashboard. No resources deleted.")

def self_test():
    assert TOKEN.fullmatch("a"*64) and not TOKEN.fullmatch("a"*63)
    ts=[secrets.token_hex(32) for _ in range(3)]; assert len(set(ts))==3 and all(TOKEN.fullmatch(x) for x in ts)
    assert quotas_ok({k:v for k,v in MIN.items()}) and not quotas_ok({k:v-1 for k,v in MIN.items()})
    h=opener(); assert not any(isinstance(x,urllib.request.ProxyHandler) and x.proxies for x in h.handlers)
    assert tls_context().verify_mode==ssl.CERT_REQUIRED
    try: NoRedirect().redirect_request(urllib.request.Request("https://example.workers.dev"),None,302,"Found",{},"https://other.example")
    except urllib.error.HTTPError: pass
    else: raise AssertionError("Redirect accepted")
    fixture=Operator.snapshot(Operator.__new__(Operator))
    code="import {validSnapshot} from './worker/schema.mjs';let s='';for await(const c of process.stdin)s+=c;const x=JSON.parse(s);if(!validSnapshot(x,'node-a'))process.exit(9);"
    r=subprocess.run(["node","--input-type=module","-e",code],cwd=Path(__file__).resolve().parents[1],input=json.dumps(fixture),text=True,capture_output=True)
    assert r.returncode==0,"Pinned schema.mjs rejected fixture"
    bad=json.loads(json.dumps(fixture));bad["metrics"]["memory_pct"]=0
    r=subprocess.run(["node","--input-type=module","-e",code],cwd=Path(__file__).resolve().parents[1],input=json.dumps(bad),text=True,capture_output=True)
    assert r.returncode!=0,"Invalid fixture unexpectedly accepted"
    assert kv_list_args(Path("cfg"))==["kv","namespace","list","--config","cfg"] and "--json" not in kv_list_args(Path("cfg"))
    base={"name":"hs9-0123456789abcdef","main":"notifications-entry.mjs","compatibility_date":"2026-01-01","account_id":"a"*32,"workers_dev":False,"preview_urls":False,"vars":{"DNS_HOSTS":"[]","ALERTS_ENABLED":"false","ALERT_DIAGNOSTICS":"true"},"kv_namespaces":[{"binding":"STATUS_KV","id":"b"*32}],"durable_objects":{"bindings":[{"name":"ALERT_COORDINATOR","class_name":"AlertCoordinator"}]},"migrations":[{"tag":"alerts-v1","new_sqlite_classes":["AlertCoordinator"]}],"triggers":{"crons":[]},"observability":{"enabled":True,"head_sampling_rate":1}}
    assert validate_base_config(base)
    for dev in (True,False):
        active=json.loads(json.dumps(base)); active["workers_dev"]=dev; active["vars"]["ALERTS_ENABLED"]="true"; active["triggers"]={"crons":["* * * * *"]}
        active["observability"]={"logs":{"enabled":True,"head_sampling_rate":1,"invocation_logs":True,"persist":True}}
        assert valid_run_config(active,base)
        invalid=json.loads(json.dumps(active)); invalid["observability"]["logs"]["persist"]=False
        assert not valid_run_config(invalid,base),"Unexpected run observability field/value accepted"
        invalid=json.loads(json.dumps(active)); invalid["extra_binding"]=True
        assert not valid_run_config(invalid,base),"Unexpected run config field accepted"
        stopped=stop_config(active); assert stopped["workers_dev"] is False and stopped["vars"]["ALERTS_ENABLED"]=="false" and stopped["triggers"]=={"crons":[]} and stopped["observability"]==active["observability"]
    class StopProbe:
        def __init__(self): self.stop_requested=threading.Event(); self.stop_done=threading.Event(); self.stop_error=None; self.lock=threading.Lock(); self.stopped=None
        def config(self,**kwargs): self.config_args=kwargs
        def deploy(self): raise RuntimeError("synthetic stop deploy failure")
        def record(self,*a,**k): raise AssertionError("failed stop must not record success")
    probe=StopProbe(); Operator.stop(probe)
    assert probe.stop_error=="synthetic stop deploy failure" and probe.stop_done.is_set() and probe.config_args=={"alerts":False,"cron":False,"workers_dev":False}
    prompt_code="import runpy,time; m=runpy.run_path("+repr(str(Path(__file__).resolve()))+"); print(m['bounded_input']('PROMPT_VISIBLE ',time.monotonic()+3))"
    prompt_test=subprocess.run([sys.executable,"-c",prompt_code],input="operator-ok\n",text=True,capture_output=True,timeout=5)
    assert prompt_test.returncode==0 and prompt_test.stdout.startswith("PROMPT_VISIBLE ") and prompt_test.stdout.rstrip().endswith("operator-ok"),"Prompt must be visible before bounded stdin read"
    print("SELF-TEST PASS: actual snapshot() accepted/rejected by pinned validSnapshot; exact observed base config; exact generated run observability transform; workers_dev true/false stop; visible bounded prompt; stop-deploy failure HOLD; TLS/no-proxy/no-redirect; no Cloudflare network.")

def main():
    a=argparse.ArgumentParser(); a.add_argument("--config"); a.add_argument("--self-test",action="store_true"); a.add_argument("--dry-run",action="store_true"); a.add_argument("--execute",action="store_true"); a.add_argument("--emergency-config")
    x=a.parse_args(); w="npx"
    if x.self_test: self_test(); return 0
    if x.dry_run: print("NO NETWORK: adopt existing HS9 Worker/KV; npx Wrangler 4.172.1 OAuth; no resource creation; 3 RAM tokens; preserve existing Pushover secrets; explicit workers.dev consent; actual schema fixture + HTTP GET; T+55 stop; 15m propagation."); return 0
    if x.emergency_config:
        emergency(x.emergency_config,w); return 0
    if not x.execute: a.print_help(); return 0
    if sys.platform!="darwin" or sys.version_info<(3,9) or not sys.stdin.isatty() or not sys.stderr.isatty(): raise Hold("Execute only on interactive macOS with Python 3.9+; Linux/test01 is refused.")
    if not x.config: raise Hold("Pass --config worker/wrangler.hs9.local.json")
    op=Operator(Path(__file__).resolve().parents[1],x.config)
    try: op.run_all()
    except KeyboardInterrupt:
        print("INTERRUPTED: stopping alerts/Cron.",file=sys.stderr)
        if op.worker_created and op.cfg.exists(): op.stop()
        if op.worker_created and op.cfg.exists(): print("Emergency command: python3 tools/notification-preview.py --emergency-config",op.cfg,file=sys.stderr)
        return 2
    except Exception as e:
        print("HOLD:",e,file=sys.stderr)
        if op.worker_created and op.cfg.exists() and not op.stop_done.is_set(): op.stop()
        if op.worker_created and op.cfg.exists(): print("Emergency command: python3 tools/notification-preview.py --emergency-config",op.cfg,file=sys.stderr)
        if op.kvslug and not op.kv_created: print("Existing HS9 KV was not adopted; no resource was created or deleted. Verify only the exact configured KV ID/title in Dashboard:",op.kvslug,file=sys.stderr)
        return 2
    return 0

if __name__=="__main__": sys.exit(main())
