"""Cloud connectivity and synthetic-only analytics preview."""
import os, json, html, secrets, hmac, time, threading, base64, urllib.request, urllib.error, csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs
from cloud_tools import VERSION, MAX_BODY, analyze_csv, extract_upload, rpc
from shared_v6 import report as shared_report, scope as shared_scope
import cloud_private
import cloud_tunnel
import cloud_files
import cloud_report

PROMPT = "Explain in Arabic, in two sentences, why cloud hosting can work when a personal computer is off."
LOCK = threading.Lock()
PENDING = {}
CSV_PENDING = {}
FILE_UPLOAD_SLOT = threading.BoundedSemaphore(1)
LAST_CALL = 0
PASSWORD = os.getenv("DEMO_PASSWORD", "")
KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
MODEL = os.getenv("CLAUDE_MODEL", "").strip()
READY = len(PASSWORD) >= 24 and bool(KEY and MODEL)

def answer():
    payload = json.dumps({"model": MODEL, "max_tokens": 256,
                          "messages": [{"role": "user", "content": PROMPT}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=payload,
        headers={"x-api-key": KEY, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=25) as response:
        data = json.loads(response.read(1048576))
    return "\n".join(x.get("text", "") for x in data.get("content", []) if x.get("type") == "text")

class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def log_message(self, *args):
        pass

    def send_page(self, status, content, content_type="text/html; charset=utf-8", auth=False):
        body = content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        if auth:
            self.send_header("WWW-Authenticate", 'Basic realm="Cloud preview", charset="UTF-8"')
        self.end_headers()
        self.wfile.write(body)

    def authorized(self):
        if not READY:
            self.send_page(503, "Preview not configured.", "text/plain")
            return False
        expected = "Basic " + base64.b64encode(("demo:" + PASSWORD).encode()).decode()
        supplied = self.headers.get("Authorization", "")
        if not hmac.compare_digest(supplied.encode(), expected.encode()):
            self.send_page(401, "Authentication required.", "text/plain", auth=True)
            return False
        return True

    def page(self, body):
        return '<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Ask Claude Cloud Preview 6</title><style>body{font-family:system-ui;max-width:640px;margin:40px auto;padding:16px;line-height:1.8}button{padding:12px}pre{white-space:pre-wrap}</style><h1>اختبار الاتصال السحابي</h1>' + body + '</html>'

    def private_review(self, submit=False):
        if os.getenv("CLOUD_PRIVATE_LOOPBACK") != "enabled":
            self.send_page(404, "Not found", "text/plain"); return
        if not self.authorized(): return
        ref = self.path.removeprefix("/private-review/")
        if not ref or "/" in ref:
            self.send_page(404, "Not found", "text/plain"); return
        try:
            if submit:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 1024 or self.headers.get_content_type() != "application/x-www-form-urlencoded": raise ValueError()
                fields = parse_qs(self.rfile.read(length).decode(), strict_parsing=True, max_num_fields=4)
                if set(fields) != {"sha", "csrf", "consent"} or any(len(v)!=1 for v in fields.values()) or fields["consent"] != ["yes"]: raise ValueError()
                result = cloud_private.approve(ref,fields["csrf"][0],fields["sha"][0])
                self.send_page(200,self.page("<h2>حالة الموافقة</h2><pre>"+html.escape(json.dumps(result,ensure_ascii=False))+"</pre>"));return
            task = cloud_private.approval_page(ref)
            body = "<h2>معاينة المراجعة الخاصة</h2><p>لا ترسل ملفات العمل أو بيانات المرضى. راجع النص بالكامل. الاستدعاء الخارجي قد يستهلك الرصيد.</p><pre dir='ltr'>"+html.escape(task["prompt"])+"</pre><p>الحالة: "+html.escape(task["status"])+"</p>"
            if task["status"] == "pending":
                if cloud_private.LIVE and cloud_private.MODEL and cloud_private.KEY:
                    body += '<form method="post"><input type="hidden" name="csrf" value="'+task["csrf"]+'"><input type="hidden" name="sha" value="'+task["sha"]+'"><label><input type="checkbox" name="consent" value="yes" required> أؤكد عدم وجود بيانات خاصة وأوافق على إرسال النص الظاهر فقط باستخدام رصيد API الحالي.</label><p><button>إرسال إلى Claude مرة واحدة</button></p></form>'
                else:
                    body += "<p>الاتصال الخارجي معطل حتى يتم التحقق من الرصيد الحالي وعدم الشحن التلقائي.</p>"
            self.send_page(200,self.page(body))
        except (UnicodeError,ValueError,KeyError):
            self.send_page(400,"Invalid or expired approval","text/plain")
    def file_upload(self,submit=False):
        if os.getenv("CLOUD_PRIVATE_LOOPBACK")!="enabled" or not cloud_private.file_enabled():
            self.send_page(404,"Not found","text/plain");return
        if not self.authorized():return
        ref=self.path.removeprefix("/file-upload/")
        if not ref or "/" in ref: self.send_page(404,"Not found","text/plain");return
        try:
            csrf=cloud_files.pending(ref)
            scope=cloud_files.upload_scope(ref)
            if submit:
                length=int(self.headers.get("Content-Length","0"))
                if not 0<length<=cloud_files.upload_limit()+8192:raise ValueError()
                if not FILE_UPLOAD_SLOT.acquire(blocking=False):
                    self.send_page(429,"Upload busy","text/plain");return
                try:result=cloud_files.upload(ref,csrf,self.headers.get("Content-Type",""),self.rfile.read(length))
                finally:FILE_UPLOAD_SLOT.release()
                self.send_page(200,self.page(("<h2>الملف قيد المعالجة</h2>" if result["status"]=="processing" else "<h2>تم تحليل الملف</h2>")+"<pre>"+html.escape(json.dumps(result))+"</pre><p>ارجع إلى ChatGPT لاسترجاع النتائج. لم يُرسل الملف إلى Claude.</p>"));return
            suffixes=",".join("."+x for x in cloud_files.formats())
            field="synthetic" if scope=="synthetic" else "public_data"
            label="أؤكد أن الملف اصطناعي بالكامل ولا يحتوي على بيانات خاصة." if scope=="synthetic" else "أؤكد أن الملف عام وغير سري ولا يحتوي أي بيانات شخصية أو سجلات مرضى أو موظفين أو معلومات عمل سرية."
            body='<h2>تحليل ملف '+("اصطناعي" if scope=="synthetic" else "عام غير سري")+'</h2><p>الحد الأقصى '+str(cloud_files.upload_limit()//(1024*1024))+' MiB. يمنع رفع البيانات الخاصة. لن يرسل الملف إلى Claude.</p><form method="post" enctype="multipart/form-data"><input type="hidden" name="csrf" value="'+csrf+'"><input type="file" name="file" accept="'+suffixes+'" required><p><label><input type="checkbox" name="'+field+'" value="yes" required> '+label+'</label></p><button>تحليل الملف</button></form>'
            self.send_page(200,self.page(body))
        except (ValueError,UnicodeError,KeyError,TypeError):
            self.send_page(400,"Invalid, expired, or unsupported synthetic file","text/plain")
    def private_report(self):
        if os.getenv("CLOUD_PRIVATE_LOOPBACK")!="enabled" or not cloud_private.parity_enabled():
            self.send_page(404,"Not found","text/plain");return
        if not self.authorized():return
        parts=self.path.removeprefix("/private-report/").split("/")
        if not 1<=len(parts)<=2 or not parts[0]:
            self.send_page(404,"Not found","text/plain");return
        try:
            report=cloud_private.export_report(parts[0])
            if len(parts)==1:
                body="<h2>تنزيل المقارنة الاصطناعية</h2><p>التقرير مؤقت ولا يحتوي ملفات أصلية. القيم غير المتحققة ليست مؤكدة. PDF باللغة الإنجليزية فقط.</p><ul>"
                for fmt in cloud_report.FORMATS:
                    body+='<li><a href="/private-report/'+html.escape(parts[0],quote=True)+'/'+fmt+'">'+fmt.upper()+'</a></li>'
                self.send_page(200,self.page(body+"</ul>"));return
            fmt=parts[1]
            if fmt not in cloud_report.FORMATS:raise ValueError()
            data=cloud_report.render(report,fmt)
            if len(data)>1024*1024:raise ValueError()
            self.send_response(200)
            self.send_header("Content-Type",cloud_report.FORMATS[fmt])
            self.send_header("Content-Disposition",'attachment; filename="AskClaude_Synthetic_Report.'+fmt+'"')
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("X-Frame-Options","DENY")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
            self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)
        except (KeyError,ValueError,TypeError,UnicodeError):
            self.send_page(400,"Invalid or expired report","text/plain")
    def _strip_query(self):
        """Route on the path alone. No GET route here reads a query parameter, and a
        client that renders the approval link may append its own: ChatGPT adds
        utm_source, which the ref checks below used to reject as a 404."""
        self.path = self.path.split("?", 1)[0]

    def do_GET(self):
        self._strip_query()
        if self.path.startswith("/private-report/"):
            self.private_report();return
        if self.path.startswith("/file-upload/"):
            self.file_upload();return
        if self.path.startswith("/private-review/"):
            self.private_review();return
        if self.path == "/v6-demo":
            if not self.authorized():
                return
            self.send_page(200, self.page('<h2>لوحة الإصدار السادس</h2><p>حسابات اصطناعية فقط، دون إرسال إلى Claude أو تخزين بيانات.</p><pre dir="ltr">' + html.escape(json.dumps(shared_report(), ensure_ascii=False, indent=2)) + '</pre><p><a href="/">العودة</a></p>'))
            return
        if self.path == "/mcp":
            self.send_page(405, "POST JSON-RPC only", "text/plain")
            return
        if self.path == "/csv":
            self.csv_form()
            return
        if self.path == "/cloud-tunnel-status":
            self.send_page(200, json.dumps({"status":cloud_tunnel.status()}), "application/json")
            return
        if self.path == "/healthz":
            self.send_page(200, '{"status":"up"}', "application/json")
            return
        if self.path != "/":
            self.send_page(404, "Not found", "text/plain")
            return
        if not self.authorized():
            return
        if not cloud_private.LIVE:
            self.send_page(200, self.page('<p>استدعاء Claude معطل حتى التحقق من الرصيد وإعادة الشحن.</p><p><a href="/csv">تحليل CSV اصطناعي</a> | <a href="/v6-demo">لوحة الإصدار السادس</a></p>'))
            return
        now = time.monotonic()
        token = secrets.token_urlsafe(32)
        with LOCK:
            for k in list(PENDING):
                if PENDING[k] < now:
                    del PENDING[k]
            if len(PENDING) >= 100:
                self.send_page(429, "Too many pending previews", "text/plain")
                return
            PENDING[token] = now + 300
        self.send_page(200, self.page('<p>معاينة سحابية تجريبية. لا تستخدم بيانات المرضى أو بيانات العمل. <a href="/csv">تحليل CSV رقمي اصطناعي</a> | <a href="/v6-demo">لوحة الإصدار السادس</a></p><p>النص الوحيد المسموح بإرساله إلى Claude:</p><pre dir="ltr">' + html.escape(PROMPT) + '</pre><form method="post" action="/confirm"><input type="hidden" name="token" value="' + token + '"><button name="approve" value="yes">أوافق على إرسال النص المحدد (قد تُحتسب تكلفة API)</button></form>'))

    def csv_form(self):
        if not self.authorized():
            return
        now = time.monotonic()
        token = secrets.token_urlsafe(32)
        with LOCK:
            for k in list(CSV_PENDING):
                if CSV_PENDING[k] < now:
                    del CSV_PENDING[k]
            if len(CSV_PENDING) >= 100:
                self.send_page(429, "Too many pending uploads", "text/plain")
                return
            CSV_PENDING[token] = now + 300
        self.send_page(200, self.page('<h2>تحليل CSV اصطناعي</h2><p>ملف UTF-8 بعمودين فقط، amount,rejected، وأرقام غير سالبة. الحد 64 KB و1000 سطر. لا ترفع سجلات حقيقية أو بيانات مرضى. التحليل بالحساب المباشر على Render، وليس بواسطة Claude. لا يتم حفظ الملف أو إرساله إلى Claude.</p><pre dir="ltr">amount,rejected\n100,10\n200,20\n300,0</pre><form action="/csv" method="post" enctype="multipart/form-data"><input type="hidden" name="token" value="' + token + '"><input type="file" name="file" accept=".csv" required><p><label><input type="checkbox" name="synthetic" value="yes" required> أؤكد أن البيانات اصطناعية فقط وأوافق على معالجتها على الخادم السحابي.</label></p><button>تحليل الملف</button></form><a href="/">العودة</a>'))

    def csv_submit(self):
        if not self.authorized():
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= MAX_BODY:
                raise ValueError("size")
            token, raw = extract_upload(self.headers.get("Content-Type", ""), self.rfile.read(size))
            with LOCK:
                if CSV_PENDING.pop(token, 0) <= time.monotonic():
                    self.send_page(403, "Expired or used confirmation", "text/plain")
                    return
            result = analyze_csv(raw)
        except (ValueError, TypeError, UnicodeError, csv.Error):
            self.send_page(400, self.page('<p>ملف غير صالح. استخدم عمودين رقميين فقط وفق المثال.</p><a href="/csv">معاينة جديدة</a>'))
            return
        self.send_page(200, self.page('<h2>نتائج الحساب</h2><pre dir="ltr">' + html.escape(json.dumps(result, indent=2)) + '</pre><a href="/csv">ملف جديد</a>'))

    def mcp_post(self):
        origin = self.headers.get("Origin")
        if origin and origin not in ("https://chatgpt.com", "https://chat.openai.com", "https://ask-claude-cloud-preview-2026.onrender.com"):
            self.send_page(403, "Origin rejected", "text/plain")
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if self.headers.get_content_type() != "application/json" or not 0 < size <= 8192:
                raise ValueError("request")
            response = rpc(json.loads(self.rfile.read(size)))
        except (ValueError, UnicodeError, RecursionError):
            self.send_page(400, "Invalid request", "text/plain")
            return
        if response is None:
            self.send_page(202, "", "application/json")
        else:
            self.send_page(200, json.dumps(response), "application/json")

    def do_POST(self):
        global LAST_CALL
        self._strip_query()
        if self.path.startswith("/file-upload/"):
            self.file_upload(submit=True);return
        if self.path.startswith("/private-review/"):
            self.private_review(submit=True);return
        if self.path == "/mcp":
            self.mcp_post()
            return
        if self.path == "/csv":
            self.csv_submit()
            return
        if self.path != "/confirm":
            self.send_page(404, "Not found", "text/plain")
            return
        if not self.authorized():
            return
        if not cloud_private.LIVE:
            self.send_page(403, "Live provider disabled", "text/plain")
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if self.headers.get_content_type() != "application/x-www-form-urlencoded" or not 0 < size <= 1024:
                raise ValueError()
            fields = parse_qs(self.rfile.read(size).decode(), strict_parsing=True, max_num_fields=2)
            if set(fields) != {"token", "approve"} or fields["approve"] != ["yes"] or len(fields["token"]) != 1:
                raise ValueError()
        except (ValueError, UnicodeError):
            self.send_page(400, "Invalid confirmation", "text/plain")
            return
        now = time.monotonic()
        with LOCK:
            expiry = PENDING.pop(fields["token"][0], 0)
            if expiry <= now:
                self.send_page(403, "Expired or used confirmation", "text/plain")
                return
            if now - LAST_CALL < 30:
                self.send_page(429, "Rate limit; open a new preview", "text/plain")
                return
            LAST_CALL = now
        try:
            result = answer()
        except urllib.error.HTTPError as exc:
            code = int(exc.code)
            # Never log credentials, provider error bodies, or user content.
            print(f"claude_preview provider_http_status={code}", flush=True)
            hints = {
                400: "رفضت الخدمة الطلب. تحقق من إعدادات النموذج ورصيد API وحدود الإنفاق.",
                401: "مفتاح API غير صالح أو منتهي أو ملغى.",
                403: "لا يملك المفتاح صلاحية الوصول المطلوبة.",
                404: "تحقق من معرف النموذج وإتاحته للمفتاح.",
                429: "تم بلوغ حد الاستخدام أو الإنفاق.",
                500: "خطأ داخلي لدى Claude.",
                503: "الخدمة الخارجية غير متاحة مؤقتًا.",
                529: "الخدمة الخارجية مثقلة بالطلبات."
            }
            hint = hints.get(code, "راجع حالة الخدمة وإعدادات API.")
            # Classify only known phrases. Do not disclose the raw response or secrets.
            if code == 400:
                category = "other_invalid_request"
                try:
                    error_data = json.loads(exc.read(16384))
                    msg = str(error_data.get("error", {}).get("message", "")).lower()
                    if "credit balance" in msg or "insufficient credits" in msg:
                        category = "insufficient_credit"
                        hint = "رصيد Claude API غير كافٍ. راجع صفحة الفوترة قبل أي دفع."
                    elif "spend limit" in msg or "spending limit" in msg or "usage limit" in msg:
                        category = "spend_limit"
                        hint = "تم بلوغ حد الإنفاق أو الاستخدام. راجع حدود مساحة العمل."
                    elif "model" in msg and any(x in msg for x in ("invalid", "not found", "not supported", "not available", "access")):
                        category = "model_configuration"
                        hint = "تحقق من معرف النموذج والصلاحيات المرتبطة به."
                except (ValueError, TypeError, AttributeError, OSError):
                    category = "unclassified_error"
                print(f"claude_preview provider_error_category={category}", flush=True)
            exc.close()
            self.send_page(502, self.page(f"<p>رمز استجابة Claude: {code}</p><p>{html.escape(hint)}</p><p>لم تُعد المحاولة تلقائيًا.</p><a href='/'>معاينة جديدة</a>"))
            return
        except (urllib.error.URLError, TimeoutError):
            print("claude_preview transport_error", flush=True)
            self.send_page(502, self.page("<p>تعذر الاتصال الشبكي أو انتهت مهلة الاستجابة. لم تُعد المحاولة تلقائيًا.</p><a href='/'>معاينة جديدة</a>"))
            return
        except Exception:
            print("claude_preview unexpected_error", flush=True)
            self.send_page(502, self.page("<p>حدث خطأ داخلي غير متوقع. لم تُعد المحاولة تلقائيًا.</p><a href='/'>معاينة جديدة</a>"))
            return
        print("claude_preview provider_response_received", flush=True)
        self.send_page(200, self.page("<pre>" + html.escape(result) + "</pre><a href='/'>اختبار جديد</a>"))

if __name__ == "__main__":
    if os.getenv("CLOUD_PRIVATE_LOOPBACK") == "enabled":
        cloud_private.start()
        cloud_tunnel.start()
    import atexit
    atexit.register(cloud_tunnel.stop)
    ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "10000"))), Handler).serve_forever()

