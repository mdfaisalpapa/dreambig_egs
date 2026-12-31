import frappe
from frappe import _
from dreambig_egs.api.utils import check_rate_limit, get_client_ip


def get_context(context):
	context.no_cache = 1
	context.show_sidebar = False
	context.title = _("Event Check-In | DREAM BIG")

	student_id = (frappe.form_dict.get("id") or "").strip()
	token = (frappe.form_dict.get("key") or "").strip()

	context.student_id = student_id
	context.token = token
	context.has_credentials = bool(student_id and token)
	context.auto_checkin = False
	context.error_message = None

	# Never mutate state or send email on GET (CSRF / link-prefetch protection).
	# Also avoid confirming whether a student ID exists (enumeration protection).
	if context.has_credentials:
		try:
			check_rate_limit(f"event_checkin_page:{get_client_ip()}", limit=30, window_sec=60)
		except Exception:
			context.has_credentials = False
			context.error_message = _("Too many requests. Please try again later.")
			return

		from dreambig_egs.api.utils import verify_access_token
		stored_token = frappe.db.get_value("EGS Student Participant", student_id, "access_token")
		if not stored_token or not verify_access_token(stored_token, token):
			context.has_credentials = False
			context.error_message = _("This link is invalid or has expired.")
