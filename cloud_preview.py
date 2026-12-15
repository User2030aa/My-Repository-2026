"""Independent cloud connectivity preview. No uploads, no patient data."""
import os, json, html, secrets, hmac, time, threading, base64, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

PROMPT = "Explain in Arabic, in two sentences, why cloud hosting can work when a personal computer is off."
LOCK = threading.Lock()
PENDING = {}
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
        return '<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Cloud connectivity preview</title><style>body{font-family:system-ui;max-width:640px;margin:40px auto;padding:16px;line-height:1.8}button{padding:12px}pre{white-space:pre-wrap}</style><h1>اختبار الاتصال السحابي</h1>' + body + '</html>'

    def do_GET(self):
        if self.path == "/healthz":
            self.send_page(200, '{"status":"up"}', "application/json")
            return
        if self.path != "/":
            self.send_page(404, "Not found", "text/plain")
            return
        if not self.authorized():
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
        self.send_page(200, self.page('<p>معاينة تجريبية مستقلة؛ لا تدعم رفع الملفات أو بيانات المرضى أو الربط داخل ChatGPT.</p><p>النص الوحيد المسموح بإرساله إلى Claude:</p><pre dir="ltr">' + html.escape(PROMPT) + '</pre><form method="post" action="/confirm"><input type="hidden" name="token" value="' + token + '"><button name="approve" value="yes">أوافق على إرسال النص المحدد (قد تُحتسب تكلفة API)</button></form>'))

    def do_POST(self):
        global LAST_CALL
        if self.path != "/confirm":
            self.send_page(404, "Not found", "text/plain")
            return
        if not self.authorized():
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
    ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "10000"))), Handler).serve_forever()
