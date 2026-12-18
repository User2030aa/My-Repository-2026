import io, json, os, struct, unittest, wave, zipfile, base64
from unittest.mock import patch
import cloud_files as f
import cloud_private as p

def zfile(parts):
    b=io.BytesIO()
    with zipfile.ZipFile(b,"w",zipfile.ZIP_DEFLATED) as z:
        for k,v in parts.items():z.writestr(k,v)
    return b.getvalue()
def image(fmt):
    from PIL import Image
    b=io.BytesIO(); Image.new("RGB",(4,3),(10,20,30)).save(b,format=fmt);return b.getvalue()
def pdf():
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject,NameObject,DecodedStreamObject
    b=io.BytesIO(); w=PdfWriter(); page=w.add_blank_page(width=200,height=200)
    font=DictionaryObject({NameObject("/Type"):NameObject("/Font"),NameObject("/Subtype"):NameObject("/Type1"),NameObject("/BaseFont"):NameObject("/Helvetica")})
    page[NameObject("/Resources")]=DictionaryObject({NameObject("/Font"):DictionaryObject({NameObject("/F1"):font})})
    stream=DecodedStreamObject();stream.set_data(b"BT /F1 12 Tf 10 100 Td (Synthetic PDF) Tj ET")
    page[NameObject("/Contents")]=w._add_object(stream);w.write(b);return b.getvalue()
def fixture(ext):
    if ext in ("csv","tsv"):return b"label,amount\nTEST,12\nTEST,8" if ext=="csv" else b"label\tamount\nTEST\t12\nTEST\t8"
    if ext in ("txt","md"):return b"Synthetic test\nSecond line"
    if ext=="json":return b'{"sample":[1,2]}'
    if ext=="xml":return b"<root><a>Synthetic</a></root>"
    if ext=="xlsx":return zfile({"xl/workbook.xml":"<workbook/>","xl/worksheets/sheet1.xml":'<worksheet><sheetData><row><c r="A1" t="inlineStr"><is><t>amount</t></is></c></row><row><c r="A2"><v>10</v></c></row><row><c r="A3"><f>5+5</f><v>10</v></c></row></sheetData></worksheet>'})
    if ext=="docx":return zfile({"word/document.xml":"<document><body><p><r><t>Synthetic word</t></r></p></body></document>"})
    if ext=="pptx":return zfile({"ppt/presentation.xml":"<presentation/>","ppt/slides/slide1.xml":"<slide><p><r><t>Synthetic slide</t></r></p></slide>"})
    if ext in ("odt","ods","odp"):
        suffix={"odt":"text","ods":"spreadsheet","odp":"presentation"}[ext]
        return zfile({"mimetype":"application/vnd.oasis.opendocument."+suffix,"content.xml":"<document><table><table-row><table-cell><p>Synthetic</p></table-cell></table-row></table><page><p>Test</p></page></document>"})
    if ext=="xls":
        rec=lambda c,v:struct.pack("<HH",c,len(v))+v
        return rec(9,struct.pack("<HH",2,0x10))+rec(2,struct.pack("<HH",0,0)+b"\0"*3+struct.pack("<H",5))+rec(10,b"")
    if ext=="pdf":return pdf()
    if ext=="wav":
        b=io.BytesIO()
        with wave.open(b,"wb") as w:w.setparams((1,2,8000,8,"NONE","not compressed"));w.writeframes(b"\0"*16)
        return b.getvalue()
    return image({"png":"PNG","jpg":"JPEG","jpeg":"JPEG","webp":"WEBP","gif":"GIF","bmp":"BMP","tif":"TIFF","tiff":"TIFF"}[ext])
class FileTests(unittest.TestCase):
    def setUp(self):
        f.STATE.clear()
        legacy=patch.dict(os.environ,{'CLOUD_V7_EXCHANGE':'disabled'})
        legacy.start();self.addCleanup(legacy.stop)
    def test_all_formats(self):
        for ext in f.KINDS:
            with self.subTest(ext=ext):
                r=f.bounded_analyze(ext,fixture(ext))
                self.assertEqual(r["format"],ext);self.assertEqual(r["external_calls"],0)
                if ext=="pdf":self.assertIn("Synthetic PDF",r["analysis"]["excerpt"])
                if ext=="xlsx":self.assertEqual(r["analysis"]["sheets"][0]["numeric_columns"][0]["sum"],"20")
                if ext=="csv":self.assertEqual(r["analysis"]["numeric_columns"][0]["sum"],"20")
    def test_malformed_and_active(self):
        for ext,raw in (("xml",b'<!DOCTYPE x [<!ENTITY y "foo">]><x>&y;</x>'),("docx",zfile({"../bad":"x"})),("xlsx",zfile({"xl/workbook.xml":"<workbook/>","xl/vbaProject.bin":b"bad"})),("docx",zfile({"word/document.xml":"<document/>","word/_rels/document.xml.rels":'<Relationships><Relationship TargetMode="External" Target="https://example.com"/></Relationships>'})),("pdf",b"not PDF"),("png",b"bad"),("exe",b"abc")):
            with self.subTest(ext=ext),self.assertRaises(ValueError):f.bounded_analyze(ext,raw)
    def test_inline_synthetic_only(self):
        with self.assertRaises(ValueError):f.inline("csv",base64.b64encode(fixture("csv")).decode(),False)
        self.assertEqual(f.inline("csv",base64.b64encode(fixture("csv")).decode(),True)["analysis"]["rows"],3)
    def test_upload_once_and_summary_only(self):
        ref=f.start_upload(True)["file_ref"];csrf=f.pending(ref)
        body=(b"--xyz\r\nContent-Disposition: form-data; name=\"csrf\"\r\n\r\n"+csrf.encode()+b"\r\n--xyz\r\nContent-Disposition: form-data; name=\"synthetic\"\r\n\r\nyes\r\n--xyz\r\nContent-Disposition: form-data; name=\"file\"; filename=\"synthetic.txt\"\r\nContent-Type: text/plain\r\n\r\nSYNTHETIC ONLY\r\n--xyz--\r\n")
        self.assertEqual(f.upload(ref,csrf,"multipart/form-data; boundary=xyz",body)["status"],"completed")
        self.assertEqual(f.result(ref)["result"]["analysis"]["excerpt"],"SYNTHETIC ONLY")
        with self.assertRaises(ValueError):f.upload(ref,csrf,"multipart/form-data; boundary=xyz",body)
        with patch.object(p,"stage_question",return_value={"external_sent":False}) as ask:
            p.file_preview_claude(ref)
            prompt,flag=ask.call_args.args;self.assertTrue(flag);self.assertNotIn("SYNTHETIC ONLY",prompt);self.assertNotIn("excerpt",prompt);self.assertNotIn("sha256",prompt)
        self.assertNotIn("raw",f.STATE[ref])
    def test_public_scope_separate_attestation_and_no_claude(self):
        data=base64.b64encode(b"Public domain fixture, no private information").decode()
        with patch.dict(os.environ,{"CLOUD_MEDIA_PREVIEW":"approved","CLOUD_PUBLIC_FILE_PREVIEW":"disabled"}):
            with self.assertRaises(ValueError):f.inline("txt",data,False,True)
        with patch.dict(os.environ,{"CLOUD_MEDIA_PREVIEW":"approved","CLOUD_PUBLIC_FILE_PREVIEW":"approved"}),patch.object(p,"stage_question") as send:
            for synthetic,public in [(False,False),(True,True)]:
                with self.assertRaises(ValueError):f.inline("txt",data,synthetic,public)
            r=f.inline("txt",data,False,True);self.assertEqual(r["data_scope"],"public_nonconfidential");self.assertFalse(r["synthetic_only"])
            ref=f.start_upload(False,True)["file_ref"];csrf=f.pending(ref)
            prefix=(b"--xyz\r\nContent-Disposition: form-data; name=\"csrf\"\r\n\r\n"+csrf.encode()+b"\r\n--xyz\r\n")
            suffix=b"\r\n--xyz\r\nContent-Disposition: form-data; name=\"file\"; filename=\"public.txt\"\r\nContent-Type: text/plain\r\n\r\nPUBLIC TEST\r\n--xyz--\r\n"
            bad=prefix+b'Content-Disposition: form-data; name="synthetic"\r\n\r\nyes'+suffix
            with self.assertRaises(ValueError):f.upload(ref,csrf,"multipart/form-data; boundary=xyz",bad)
            good=prefix+b'Content-Disposition: form-data; name="public_data"\r\n\r\nyes'+suffix
            self.assertEqual(f.upload(ref,csrf,"multipart/form-data; boundary=xyz",good)["status"],"completed")
            self.assertFalse(f.result(ref)["result"]["synthetic_only"])
            with self.assertRaises(ValueError):p.file_preview_claude(ref)
            send.assert_not_called()
    def test_private_feature_gate(self):
        req={"jsonrpc":"2.0","id":1,"method":"tools/list"}
        call={"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"file_capabilities","arguments":{}}}
        with patch.dict(os.environ,{"CLOUD_FILE_PREVIEW":"disabled"}):
            # 15, not 16: ask_claude needs V8_STANDALONE_QUESTIONS; see test_v8_core.
            self.assertEqual(len(p.rpc(req)["result"]["tools"]),15);self.assertTrue(p.rpc(call)["result"]["isError"])
        with patch.dict(os.environ,{"CLOUD_FILE_PREVIEW":"approved"}):
            self.assertEqual(len(p.rpc(req)["result"]["tools"]),20);self.assertFalse(p.rpc(call)["result"]["isError"])
        from cloud_tools import rpc
        self.assertEqual(len(rpc(req)["result"]["tools"]),9);self.assertIn("error",rpc(call))
    def test_upload_browser_auth_and_flag(self):
        from test_cloud_preview import PreviewTests
        import cloud_preview as app
        t=PreviewTests("test_health_and_fail_closed");t.setUp()
        ref=f.start_upload(True)["file_ref"]
        try:
            with patch.dict(os.environ,{"CLOUD_PRIVATE_LOOPBACK":"enabled","CLOUD_FILE_PREVIEW":"disabled"}):
                self.assertEqual(t.request("GET","/file-upload/"+ref)[0],404)
            with patch.dict(os.environ,{"CLOUD_PRIVATE_LOOPBACK":"enabled","CLOUD_FILE_PREVIEW":"approved"}),patch.object(app,"READY",True),patch.object(app,"PASSWORD",t.password):
                self.assertEqual(t.request("GET","/file-upload/"+ref)[0],401)
                self.assertEqual(t.request("GET","/file-upload/"+ref,auth=t.auth)[0],200)
        finally:t.doCleanups()
if __name__=="__main__":unittest.main()
