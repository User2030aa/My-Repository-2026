"""Shared v6 read-only synthetic analysis; no files, identifiers, input text or model calls."""
from decimal import Decimal
from hashlib import sha256
import json
# The single V6 version. cloud_tools and cloud_private import this rather than each
# keeping their own: they had drifted to 6.0.0-cloud-preview.3 and 6.0.0-cloud-preview.6.3
# against this module's 6.0.0-preview.3, three strings for one generation.
VERSION="6.0.0-cloud-preview.6.3"
def money(x): return str(Decimal(x).quantize(Decimal(".01")))
def pct(a,b): return money(Decimal(a)*100/Decimal(b))
def reconciliation():
    a=[100,200,300]; b=[110,185,300]
    d=[Decimal(y)-Decimal(x) for x,y in zip(a,b)]
    return {"data":"synthetic","direction":"B minus A","pairs":len(d),"net":money(sum(d)),"absolute":money(sum(map(abs,d))),"unequal":sum(x!=0 for x in d)}
def blind():
    return {"data":"synthetic","task":"Calculate differences using signed subtotals (B minus A)","up":"10.00","down":"-15.00","pairs":3,"equal":1,"reference_not_included":True}
def rcm():
    return {"data":"synthetic","submitted":"1500.00","denied":"200.00","paid":"1050.00","visits":15,"denial_pct":pct(200,1500),"collection_pct":pct(1050,1500),"per_visit":money(1500/15),"note":"visits, not unique patients"}
def scenarios():
    return {"data":"synthetic","submitted":"1500.00","scenarios":[{"denial_pct":p,"denied":money(Decimal(1500)*p/100)} for p in (10,15,20)]}
def score():
    return {"data":"synthetic","reference":reconciliation(),"review_state":"not_run","model_answers":{},"external_calls":0,"note":"No model response was fabricated or scored."}
def report():
    obj={"data":"synthetic","reconciliation":reconciliation(),"rcm":rcm(),"scenario":scenarios(),"review":score(),"version":VERSION}
    return {"report":obj,"sha256":sha256(json.dumps(obj,sort_keys=True,separators=(",",":")).encode()).hexdigest(),"export_format":"JSON","external_calls":0}
def scope():
    return {"version":VERSION,"data":"synthetic only","shared_tools":7,"external_calls":0,"real_file_upload":False,"claude_review":False,"note":"For live Claude use existing authenticated consent flow; local tools remain separate."}
HANDLERS={"v6_reconciliation_demo":reconciliation,"v6_blind_demo":blind,"v6_rcm_demo":rcm,"v6_scenario_demo":scenarios,"v6_review_state":score,"v6_report_demo":report,"v6_scope":scope}
DESCRIPTIONS=["Reconcile fixed synthetic amounts","Get blind signed subtotals from fixed synthetic dataset","Calculate synthetic RCM KPIs","Calculate fixed synthetic denial scenarios","Inspect unexecuted synthetic model review state; does not fabricate answers","Generate a reproducible synthetic JSON report","Check common v6 scope and limitations"]
TOOLS=[{"name":n,"description":d+"; accepts no input, no Claude call.","inputSchema":{"type":"object","properties":{},"additionalProperties":False},"annotations":{"readOnlyHint":True,"destructiveHint":False,"openWorldHint":False}} for n,d in zip(HANDLERS,DESCRIPTIONS)]
def call(name,args):
    if name not in HANDLERS or args!={}: raise ValueError("Invalid synthetic demo input")
    return HANDLERS[name]()
