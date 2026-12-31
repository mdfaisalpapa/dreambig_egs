import frappe

PWA_HEAD_HTML = """
<link rel="manifest" href="/manifest.json">
<meta name="theme-color" content="#1e3a8a">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="DREAM BIG">
<link rel="apple-touch-icon" href="/assets/dreambig_egs/icons/icon-192.png">
<link rel="apple-touch-icon" sizes="512x512" href="/assets/dreambig_egs/icons/icon-512.png">
<script src="https://telegram.org/js/telegram-web-app.js"></script>
"""

def update_website_context(context):
	"""
	Injects PWA metadata, manifest link, and touch icons into website context head_html.
	"""
	existing = context.get("head_html") or ""
	if "manifest.json" not in existing:
		context["head_html"] = existing + "\n" + PWA_HEAD_HTML
	return context


def add_security_headers(response=None):
	"""
	Adds security headers (CSP, Permissions-Policy), removes deprecated X-XSS-Protection,
	and enforces the Secure attribute on Set-Cookie headers over HTTPS.
	"""
	if response is None:
		return

	headers = response.headers

	# Content-Security-Policy (allows Frappe inline assets and Telegram WebApp SDK)
	if "Content-Security-Policy" not in headers:
		headers["Content-Security-Policy"] = (
			"default-src 'self'; "
			"script-src 'self' 'unsafe-inline' 'unsafe-eval' https://telegram.org; "
			"style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
			"font-src 'self' https://fonts.gstatic.com data:; "
			"img-src 'self' data: https:; "
			"connect-src 'self' https:; "
			"frame-ancestors 'self' https://web.telegram.org https://*.telegram.org;"
		)

	headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
	headers.pop("X-XSS-Protection", None)

	# Ensure cookies carry Secure when served over HTTPS (direct or via Cloudflare/proxy)
	req = getattr(frappe.local, "request", None)
	is_https = False
	if req:
		xf_proto = (frappe.get_request_header("X-Forwarded-Proto") or "").lower()
		is_https = req.scheme == "https" or xf_proto == "https"

	if is_https:
		cookies = headers.getlist("Set-Cookie")
		if cookies:
			updated = []
			for c in cookies:
				if "secure" not in c.lower():
					c = f"{c}; Secure"
				updated.append(c)
			del headers["Set-Cookie"]
			for c in updated:
				headers.add("Set-Cookie", c)
