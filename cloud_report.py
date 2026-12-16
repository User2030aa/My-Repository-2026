"""Bounded download rendering from synthetic aggregate report only. No persistence or networking."""
import io, json, zipfile, html
from xml.sax.saxutils import escape
from decimal import Decimal, InvalidOperation

FORMATS={"json":"application/json","csv":"text/csv; charset=utf-8","html":"text/html; charset=utf-8","xlsx":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet","docx":"application/vnd.openxmlformats-officedocument.wordprocessingml.document","pdf":"application/pdf"}
HEAD=["Target / البند","Metric / المقياس","Python","ChatGPT","Claude","State / الحالة"]
def rows(report):
    r=report["report"];out=[]
    for target,metrics in r["python_reference"].items():
        for metric,value in metrics.items():
            pred=r.get("chatgpt_predictions",{}).get(target,{}).get(metric)
            review=r.get("review",{}).get("metrics",{}).get(target,{}).get(metric,{})
            out.append([target,metric,str(value),str(pred) if pred is not None else "-",str(review["claude"]) if review.get("claude") is not None else "-",review.get("state","unverified" if pred is None or str(pred)==str(value) else "disagreement")])
    return out
def xml(s):return escape(str(s))
def zip_parts(parts):
    f=io.BytesIO()
    with zipfile.ZipFile(f,"w",zipfile.ZIP_DEFLATED) as z:
        for name,content in parts.items():z.writestr(name,content)
    return f.getvalue()
CT='http://schemas.openxmlformats.org/package/2006/content-types'
REL='http://schemas.openxmlformats.org/package/2006/relationships'
OFF='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
SS='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
W='http://schemas.openxmlformats.org/wordprocessingml/2006/main'
def content_types(overrides):
    return f'<Types xmlns="{CT}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'+''.join(f'<Override PartName="/{p}" ContentType="{t}"/>' for p,t in overrides)+'</Types>'
def rels(items):
    return f'<Relationships xmlns="{REL}">'+''.join(f'<Relationship Id="rId{i}" Type="{OFF}/{kind}" Target="{target}"/>' for i,(kind,target) in enumerate(items,1))+'</Relationships>'
def worksheet(data):
    def cell(i,j,v):
        address=f"{chr(65+j)}{i}"
        if i>1 and j in (2,3,4) and v!="-":
            try:
                n=Decimal(v)
                if n.is_finite():return f'<c r="{address}"><v>{n}</v></c>'
            except InvalidOperation:pass
        return f'<c r="{address}" t="inlineStr"><is><t>{xml(v)}</t></is></c>'
    return f'<worksheet xmlns="{SS}"><cols><col min="1" max="2" width="24" customWidth="1"/><col min="3" max="5" width="18" customWidth="1"/><col min="6" max="6" width="22" customWidth="1"/></cols><sheetData>'+''.join('<row r="%s">'%i+''.join(cell(i,j,v) for j,v in enumerate(row))+'</row>' for i,row in enumerate([HEAD]+data,1))+'</sheetData></worksheet>'
def xlsx(data):
    types=[("xl/workbook.xml","application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml")]+[(f"xl/worksheets/sheet{i}.xml","application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml") for i in (1,2)]
    return zip_parts({"[Content_Types].xml":content_types(types),"_rels/.rels":rels([("officeDocument","xl/workbook.xml")]),"xl/workbook.xml":f'<workbook xmlns="{SS}" xmlns:r="{OFF}"><sheets><sheet name="Results" sheetId="1" r:id="rId1"/><sheet name="Exceptions" sheetId="2" r:id="rId2"/></sheets></workbook>',"xl/_rels/workbook.xml.rels":rels([("worksheet","worksheets/sheet1.xml"),("worksheet","worksheets/sheet2.xml")]),"xl/worksheets/sheet1.xml":worksheet(data),"xl/worksheets/sheet2.xml":worksheet([r for r in data if r[-1]!="triple_match"])})
def docx(data):
    def para(v):return f'<w:p><w:r><w:t>{xml(v)}</w:t></w:r></w:p>'
    tbl='<w:tbl>'+''.join('<w:tr>'+''.join('<w:tc>'+para(v)+'</w:tc>' for v in row)+'</w:tr>' for row in [HEAD]+data)+'</w:tbl>'
    return zip_parts({"[Content_Types].xml":content_types([("word/document.xml","application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml")]),"_rels/.rels":rels([("officeDocument","word/document.xml")]),"word/document.xml":f'<w:document xmlns:w="{W}"><w:body>'+para("Synthetic comparison / مقارنة اصطناعية")+para("No source files; unverified values are not confirmed.")+tbl+'<w:sectPr/></w:body></w:document>'})
def pdf(data):
    # Portable ASCII PDF; Arabic requires separate reviewed font/shaping support.
    def esc(v):return str(v).replace("\\","\\\\").replace("(","\\(").replace(")","\\)")
    lines=["Synthetic comparison - no source files","Target | Metric | Python | ChatGPT | Claude | State"]+[" | ".join(row) for row in data]
    stream=("BT /F1 9 Tf 40 790 Td 16 TL "+" ".join("("+esc(line)+") Tj T*" for line in lines)+" ET").encode("ascii")
    objects=[b"<< /Type /Catalog /Pages 2 0 R >>",b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",b"<< /Length "+str(len(stream)).encode()+b" >>\nstream\n"+stream+b"\nendstream"]
    output=b"%PDF-1.4\n";offsets=[0]
    for i,obj in enumerate(objects,1):
        offsets.append(len(output));output+=f"{i} 0 obj\n".encode()+obj+b"\nendobj\n"
    n=len(output)
    return output+b"xref\n0 6\n0000000000 65535 f \n"+b"".join(f"{v:010} 00000 n \n".encode() for v in offsets[1:])+f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{n}\n%%EOF\n".encode()
def render(report,fmt):
    data=rows(report)
    if fmt=="json":return json.dumps(report["report"],ensure_ascii=False,indent=2).encode()
    if fmt=="csv":return report["csv"].encode()
    if fmt=="xlsx":return xlsx(data)
    if fmt=="docx":return docx(data)
    if fmt=="pdf":return pdf(data)
    if fmt=="html":
        table="<table><thead><tr>"+''.join("<th>"+html.escape(v)+"</th>" for v in HEAD)+"</tr></thead><tbody>"+''.join("<tr>"+''.join("<td>"+html.escape(v)+"</td>" for v in row)+"</tr>" for row in data)+"</tbody></table>"
        return ('<!doctype html><html lang="ar"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Synthetic comparison</title><style>body{font-family:system-ui;margin:24px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccc;padding:8px;text-align:left}th{background:#edf3f9}</style><h1>مقارنة اصطناعية | Synthetic comparison</h1><p>لا تتضمن ملفات أصلية. القيم غير المتحققة ليست مؤكدة.</p>'+table+'</html>').encode()
    raise ValueError("Unsupported format")
