import hashlib,io,os,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
import cloud_tunnel as c
class Tests(unittest.TestCase):
 def test_default_off(self):
  self.assertIsNone(c.configuration({}))
 def test_requires_key_and_separate_loopback(self):
  with self.assertRaises(ValueError): c.configuration({"CLOUD_TUNNEL_ENABLED":"approved"})
 def test_only_official_version_and_host(self):
  with patch.object(c.platform,"machine",return_value="x86_64"):
   good="https://github.com/openai/tunnel-client/releases/download/v0.0.23/tunnel-client-v0.0.23-linux-amd64.zip"
   self.assertTrue(c.official_url(good))
   for bad in (good.replace("github.com","evil.example"),good.replace("0.0.23","0.0.22"),good+"?key=1",good.replace("https:","http:")):
    self.assertFalse(c.official_url(bad))
 def test_pinned_platform_configuration(self):
  base={"CLOUD_TUNNEL_ENABLED":"approved","CLOUD_PRIVATE_LOOPBACK":"enabled","CLOUD_CONTROL_PLANE_TUNNEL_ID":"tunnel_"+"a"*32,"CLOUD_CONTROL_PLANE_API_KEY":"test-only"}
  for machine,(arch,sha) in c.RELEASE_HASHES.items():
   with patch.object(c.platform,"machine",return_value=machine):
    cfg=c.configuration(base)
    self.assertTrue(cfg[2].endswith("linux-"+arch+".zip"))
    self.assertEqual(cfg[3],sha)
    with self.assertRaises(ValueError):
     c.configuration(dict(base,CLOUD_TUNNEL_ARCHIVE_SHA256="0"*64))
 def test_hash_and_path(self):
  stream=io.BytesIO()
  with zipfile.ZipFile(stream,"w") as z:z.writestr("../../tunnel-client",b"test-only")
  data=stream.getvalue()
  with tempfile.TemporaryDirectory() as d:
   with self.assertRaises(ValueError):c.unpack_binary(data,"0"*64,Path(d))
   path=c.unpack_binary(data,hashlib.sha256(data).hexdigest(),Path(d))
   self.assertEqual(path.parent,Path(d));self.assertEqual(path.read_bytes(),b"test-only")
 def test_secret_minimization(self):
  with patch.dict(os.environ,{"ANTHROPIC_API_KEY":"never-child","OPENAI_ADMIN_KEY":"never-child"}):
   e=c.child_env("test","test")
   self.assertNotIn("ANTHROPIC_API_KEY",e);self.assertNotIn("OPENAI_ADMIN_KEY",e)
   self.assertEqual(e["MCP_SERVER_URL"],"http://127.0.0.1:18765/mcp")
if __name__=="__main__": unittest.main()
