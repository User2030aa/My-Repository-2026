import unittest,json
from unittest.mock import patch
import cloud_private as p
class PrivateTests(unittest.TestCase):
 def setUp(self):
  p.STATE.clear()
 def task(self):
  return p.blind_inputs(["amount,vat\n100,15\n200,30","amount,vat\n110,16.5\n195,29.25"],True)
 def preview(self):
  r=self.task()
  return p.prepare_round(r["report_ref"],json.dumps({"P1_amount":{"net":"5","absolute":"15","unequal":2},"P1_vat":{"net":"0.75","absolute":"2.25","unequal":2}}))
 def test_count(self):
  self.assertEqual(len(p.TOOLS),16)
  from cloud_tools import rpc
  self.assertEqual(len(rpc({"jsonrpc":"2.0","id":1,"method":"tools/list"})["result"]["tools"]),9)
 def test_blind(self):
  r=self.task(); self.assertEqual(r["targets"]["P1_amount"],{"up":"10.00","down":"-5.00","pairs":2,"equal":0})
 def test_reject_non_numeric(self):
  with self.assertRaises(ValueError):p.blind_inputs(["amount,vat\npatient,0","amount,vat\n2,0"],True)
  with self.assertRaises(ValueError):p.blind_inputs(["amount,vat\n1,0","amount,vat\n2,0"],False)
 def test_consent_and_no_provider(self):
  r=self.preview(); ref=r["report_ref"]; task=p.approval_page(ref)
  with patch.object(p,"LIVE",False),patch("urllib.request.urlopen") as send:
   self.assertEqual(p.confirm(ref,r["preview_sha256"])["status"],"pending")
   with self.assertRaises(ValueError):p.approve(ref,"wrong",r["preview_sha256"])
   self.assertEqual(p.approve(ref,task["csrf"],r["preview_sha256"])["status"],"blocked")
   send.assert_not_called()
 def test_mock_approval_single_use(self):
  r=self.preview();ref=r["report_ref"];task=p.approval_page(ref)
  reply=json.dumps({"content":[{"type":"text","text":json.dumps(p.STATE[ref]["reference"])}]}).encode()
  with patch.multiple(p,LIVE=True,KEY="test-only",MODEL="mock"),patch("urllib.request.urlopen") as send:
   send.return_value.__enter__.return_value.read.return_value=reply
   self.assertEqual(p.approve(ref,task["csrf"],task["sha"])["status"],"completed")
   self.assertEqual(p.confirm(ref,task["sha"])["metrics"]["P1_amount"]["net"]["state"],"triple_match")
   with self.assertRaises(ValueError):p.approve(ref,task["csrf"],task["sha"])
   send.assert_called_once()
 def test_export(self):
  r=self.task(); self.assertIn("P1_amount,5.00,15.00,2",p.export_report(r["report_ref"])["csv"])
 def test_no_public_private_tools(self):
  import cloud_preview as app
  from test_cloud_preview import PreviewTests
  with patch.dict("os.environ",{},clear=True):
   with patch.object(app,"READY",True):
    t=PreviewTests("test_health_and_fail_closed");t.setUp()
    try:
     self.assertEqual(t.request("GET","/private-review/test")[0],404)
     self.assertEqual(t.request("POST","/private-review/test","sha=x")[0],404)
    finally:t.doCleanups()
 def test_loopback(self):
  s=p.start(0)
  try:self.assertEqual(s.server_address[0],"127.0.0.1")
  finally:s.shutdown();s.server_close()
if __name__=="__main__": unittest.main()
