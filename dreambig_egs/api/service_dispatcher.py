# Copyright (c) 2026, Dream Big and contributors
# For license information, please see license.txt

import frappe
from frappe.utils import get_url, now_datetime
from dreambig_egs.api.utils import check_rate_limit, mask_phone, portal_api, require_bot_hmac
from dreambig_egs.dreambig_egs.doctype.egs_student_participant.egs_student_participant import (
    STAGE_BADGES,
    advance_to_deliver,
    advance_to_develop,
    get_all_career_pathways,
    get_cohort_whatsapp_link,
    get_effective_5ds_stage,
    register_specific_session,
    revert_5ds_stage,
    save_narrowed_goals,
    step_back_stage,
    submit_decide_stage,
    submit_success_framework_eval,
)


def _get_portal_pathway_hierarchy():
    """
    Build the exact 3-level hierarchy used on the Web Portal:
      Category (Employer / Employee) -> Sub-Category (career_group) -> Goals (career_pathway)
    """
    all_paths = get_all_career_pathways()
    categories = {
        "EMP": {"id": "EMP", "title": "Employer Category", "icon": "🏢", "groups": {}},
        "IND": {"id": "IND", "title": "Employee Category", "icon": "👔", "groups": {}},
    }
    for p in all_paths:
        cat_str = p.get("career_category") or ""
        cat_code = "EMP" if "Employer" in cat_str else "IND"
        grp_name = p.get("career_group") or "Other"
        categories[cat_code]["groups"].setdefault(grp_name, []).append(p.get("name"))

    result = {}
    for code, cat_info in categories.items():
        grp_list = []
        for g_idx, (g_name, items) in enumerate(cat_info["groups"].items()):
            grp_list.append({
                "idx": g_idx,
                "name": g_name,
                "pathways": items,
            })
        result[code] = {
            "id": code,
            "title": cat_info["title"],
            "icon": cat_info["icon"],
            "groups": grp_list,
            "all_pathways": [item for g in grp_list for item in g["pathways"]],
        }
    return result

# 7 Thematic Clusters mapping all 42 official Dream Big brochure career pathways
CAREER_CLUSTERS = [
    {
        "id": "GOVT",
        "title": "Civil Services & Govt",
        "icon": "🏛️",
        "pathways": [
            "Honest & effective-IAS/IPS/IFS/Central Civil Services",
            "Indian Forest/Economic/Engg./Statistical Service",
            "Judges in Supreme Court & High Court/Attorney General of India",
            "Chief of Defence Staff/Army Staff/Air Staff/Naval Staff",
            "Political Leadership: Honest Politicians",
            "All India Council for Technical Education (AICTE)",
            "University Grants Commission (UGC)",
            "National Medical Commission (NMC)",
            "Indian Council of Medical Research (ICMR)",
            "Indian Council of Agricultural Research (ICAR)",
            "Chairman, ISRO/DRDO",
            "Director General, CSIR-Council of Scientific and Industrial Research",
        ],
    },
    {
        "id": "BIZ_TECH",
        "title": "Startups & Big Tech",
        "icon": "🚀",
        "pathways": [
            "AI, Data Science, Quantum Tech, Biotech, Bioengineering, Robotics",
            "Foundation Model & Generative Biology Startups",
            "Unicorn Companies",
            "Deep-tech Manufacturing/ Big Tech like company",
            "E-commerce portals & Supply Chain Management",
        ],
    },
    {
        "id": "FINANCE",
        "title": "Banking, Finance & PE",
        "icon": "📈",
        "pathways": [
            "Governor, Reserve Bank of India",
            "Chairman/Heads of All India Financial Institutions-NABARD, SIDBI, etc.",
            "CMDs of Public Sector/Private Banks",
            "Global Investment Banks/Asset Management",
            "Private Equity & Venture Capital Firms",
            "Chief Finance Officers of Top Global Companies",
        ],
    },
    {
        "id": "LAW_CORP",
        "title": "Law & Consulting",
        "icon": "⚖️",
        "pathways": [
            "Top firms of India - Law / Chartered Accountancy",
            "Global CEOs/CTOs/COOs of Top Companies of the World",
            "Honest Top Doctors/Engineers/Architects/Lawyers in leadership roles",
            "Strategy & Management Consulting Firms",
            "Policy Think Tanks",
            "Legal Clinics / Legal Aid/Human Rights programmes",
        ],
    },
    {
        "id": "ACAD_RES",
        "title": "Academia & Science",
        "icon": "🔬",
        "pathways": [
            "Nobel Laureates",
            "World's Top Scientists & Vigyan Ratna Awardees",
            "Professors in Top Ranking Global Universities",
            "Vice-Chancellors of Central, State & Private Universities",
        ],
    },
    {
        "id": "INST_SOC",
        "title": "Healthcare & Social",
        "icon": "🏥",
        "pathways": [
            "Opening of World-Class Hospitals/Healthcare",
            "Opening of World-class Schools, Colleges, Universities",
            "State/National level Civil Society/NGO for Education, Health, Women's Rights",
            "Organisation to channelize Zakat at District and State level",
            "Global Islamic scholarship with modern education/science",
        ],
    },
    {
        "id": "ARTS_GLOBAL",
        "title": "Media, Sports & UN",
        "icon": "🌐",
        "pathways": [
            "Opening of World-Class Media outlets",
            "Top Creative Artists / Authors / Futurists",
            "Nationally/Internationally Acclaimed Sports persons",
            "Heads of World Bank, IMF, UNICEF, UNESCO, WHO",
        ],
    },
]

# Quick lookup dicts
CLUSTER_BY_ID = {c["id"]: c for c in CAREER_CLUSTERS}
KEY_TO_PATHWAY = {}
PATHWAY_TO_KEY = {}
for cluster in CAREER_CLUSTERS:
    cid = cluster["id"]
    for pidx, p_name in enumerate(cluster["pathways"]):
        pkey = f"{cid}_{pidx}"
        KEY_TO_PATHWAY[pkey] = p_name
        PATHWAY_TO_KEY[p_name] = pkey



def _format_coordinator_details(coord_name: str, fallback: str = "Auto-matching in progress") -> str:
    """Return a concise, human-readable DB Coordinator summary for bot messages."""
    if not coord_name:
        return fallback
    doc = frappe.db.get_value(
        "EGS Coordinator",
        coord_name,
        ["coordinator_name", "designation", "institution", "contact_number", "career_domain"],
        as_dict=True,
    )
    if not doc:
        return coord_name
    parts = [doc.get("coordinator_name") or coord_name]
    meta = [x for x in (doc.get("designation"), doc.get("institution")) if x]
    if meta:
        parts.append(" / ".join(meta))
    if doc.get("contact_number"):
        parts.append(f"📞 {mask_phone(doc.get('contact_number'))}")
    return " — ".join(parts)


STAGE_ORDER = {
    "DREAM": 1,
    "DISCOVER": 2,
    "DECIDE": 3,
    "DEVELOP": 4,
    "DEVELOP/PREPARE": 4,
    "DELIVER": 5,
}


def _readonly_stage_response(target_stage_label: str, current_stage_label: str, revisit_action: str, webapp_url: str) -> dict:
    """Return a read-only lock message when a student attempts to edit an earlier stage without moving back."""
    return {
        "title": f"{target_stage_label} (Read-Only)",
        "prompt": (
            f"🔒 *{target_stage_label} is Read-Only*\n"
            f"🏷️ *Active Stage:* {current_stage_label}\n\n"
            f"You are currently in **{current_stage_label}**. Changes to earlier stages are only permitted if you explicitly move back to that stage."
        ),
        "sso_url": webapp_url,
        "options": [
            {"label": "👁️ View Read-Only", "desc": f"Browse {target_stage_label}", "value": revisit_action},
            {"label": "📚 Revisit Stages", "desc": "Browse previous stages", "value": "revisit_stages"},
            {"label": "🔙 Back to Main Menu", "value": "menu"},
        ],
    }


def _complete_sf_eval(student: dict, stu_id: str, eval_state: dict, skill_learning: str, webapp_url: str) -> dict:
    """Persist the 5-question Monthly Self-Evaluation via submit_success_framework_eval and return bot summary."""
    res = submit_success_framework_eval(
        student_id=stu_id,
        access_key=student.get("access_token"),
        daily_newspaper=eval_state.get("daily_newspaper", 0),
        routine_discipline=eval_state.get("routine_discipline", 3),
        skill_learning=skill_learning,
        pyq_syllabus_reviewed=eval_state.get("pyq_syllabus_reviewed", 0),
        peer_forum_active=eval_state.get("peer_forum_active", 0),
    )
    frappe.cache().delete_value(f"egs_bot_sf_eval:{stu_id}")
    frappe.cache().delete_value(f"egs_bot_input_state:{stu_id}")

    score = res.get("score", 0)
    routine_labels = {
        2: "Irregular (1-2 days/wk)",
        3: "Steady (3-4 days/wk)",
        4: "Disciplined (5-6 days/wk)",
        5: "Exceptional (Daily)",
    }
    r_txt = routine_labels.get(int(eval_state.get("routine_discipline", 3)), "Steady")
    yn = lambda v: "Yes ✅" if int(v or 0) else "No ❌"

    return {
        "title": "Monthly Self-Evaluation Saved",
        "prompt": (
            f"🌟 *Monthly Self-Evaluation Complete!*\n\n"
            f"📊 *Success Framework Score:* **{score}%**\n\n"
            f"• 📰 Daily Newspaper: {yn(eval_state.get('daily_newspaper'))}\n"
            f"• 🔍 PYQ & Syllabus Reviewed: {yn(eval_state.get('pyq_syllabus_reviewed'))}\n"
            f"• 👥 Peer Forum Active: {yn(eval_state.get('peer_forum_active'))}\n"
            f"• ⏰ Routine Discipline: {r_txt}\n"
            f"• 💡 Skill / AI Tool: _{skill_learning or 'None'}_\n\n"
            f"Synced with your Web Portal dashboard!"
        ),
        "sso_url": webapp_url,
        "options": [
            {"label": "🔄 Retake Evaluation", "desc": "Update your 5 answers", "value": "monthly_self_eval"},
            {"label": "📱 View on WebApp", "value": "open_webapp", "url": webapp_url},
            {"label": "🔙 Back to Main Menu", "value": "menu"},
        ],
    }


@frappe.whitelist(allow_guest=True)
@portal_api
def get_student_service_details(action_id: str, for_user: str = None) -> dict:
    """
    Service dispatcher aligned with the Dream Big EGS 5Ds Web Portal and the
    Follow-up Mechanism Framework (Register -> Check-ins -> 3-Route Escalation).

    :param action_id: Action identifier
    :param for_user: Student ID or email
    """
    require_bot_hmac()

    if not action_id:
        frappe.throw("Parameter 'action_id' is required")

    student_fields = [
        "name",
        "student_name",
        "student_email",
        "phone_number",
        "guardian_phone_number",
        "current_5ds_stage",
        "event_status",
        "access_token",
        "city",
        "course",
        "university_college",
        "event",
        "final_chosen_career_goal",
        "personal_vision_statement",
        "a_promise_to_self",
        "food_coupon_code",
        "food_coupon_issued",
        "date_of_decision",
        "narrow_goal_1",
        "narrow_goal_2",
        "chosen_career_domain",
        "assigned_career_coordinator",
        "chosen_career_domain_2",
        "assigned_career_coordinator_2",
        "success_framework_score",
        "sf_last_evaluated_date",
        "sf_skill_learning",
    ]
    user_key = (for_user or "").strip()
    if user_key:
        check_rate_limit(f"dispatcher:{user_key}", limit=60, window_sec=60)
    student = None
    if user_key:
        student = frappe.db.get_value(
            "EGS Student Participant",
            {"name": user_key},
            student_fields,
            as_dict=True,
        )
        if not student:
            student = frappe.db.get_value(
                "EGS Student Participant",
                {"student_email": user_key},
                student_fields,
                as_dict=True,
            )

    stu_id = student.get("name") if student else ""
    webapp_url = f"{get_url()}/my-dream-big"

    # --- Pending Free-Text Input Handler (Vision Statement / Promise to Self) ---
    if stu_id:
        input_state_key = f"egs_bot_input_state:{stu_id}"
        pending_input_state = frappe.cache().get_value(input_state_key)
        known_prefixes = (
            "menu", "hi", "hello", "start", "hey", "register", "student_profile",
            "event_checkin", "check_in", "followup_checkin", "view_", "checkin_",
            "explore_", "select_5_goals", "cat_", "grp_", "goal_", "cluster_",
            "toggle_", "save_", "narrow_", "advance_", "choose_", "decide_",
            "revert_", "confirm_", "step_back_", "mentorship", "certificates",
            "coordinator_help", "peer_", "online_", "reg_", "edit_", "cancel_", "open_",
            "revisit_", "db_coordinators", "monthly_self_eval", "sf_",
        )
        act_low = action_id.strip().lower()
        is_known_action = any(act_low == p or act_low.startswith(p) for p in known_prefixes)

        if pending_input_state and is_known_action:
            frappe.cache().delete_value(input_state_key)
            if action_id == "cancel_vision_promise":
                action_id = "edit_vision_promise"
        elif pending_input_state == "AWAITING_SF_SKILL" and not is_known_action:
            eval_state = frappe.cache().get_value(f"egs_bot_sf_eval:{stu_id}") or {}
            return _complete_sf_eval(student, stu_id, eval_state, action_id.strip(), webapp_url)
        elif pending_input_state in ("AWAITING_VISION", "AWAITING_PROMISE") and not is_known_action:
            text_val = action_id.strip()
            frappe.cache().delete_value(input_state_key)
            if len(text_val) < 3:
                return {
                    "title": "Input Too Short",
                    "prompt": "⚠️ Please enter at least a few words.",
                    "options": [
                        {"label": "🔄 Try Again", "value": "edit_vision" if pending_input_state == "AWAITING_VISION" else "edit_promise"},
                        {"label": "🔙 Back to Stage 3", "value": "view_commitment"},
                        {"label": "🔙 Back to Main Menu", "value": "menu"},
                    ],
                }

            field_name = "personal_vision_statement" if pending_input_state == "AWAITING_VISION" else "a_promise_to_self"
            field_title = "Personal Vision Statement" if pending_input_state == "AWAITING_VISION" else "Promise to Self"
            frappe.db.set_value("EGS Student Participant", stu_id, field_name, text_val)

            # Sync to EGS Career Goal if one exists
            for cg in frappe.get_all("EGS Career Goal", filters={"student_reference": stu_id}, pluck="name"):
                frappe.db.set_value("EGS Career Goal", cg, field_name, text_val)

            frappe.clear_document_cache("EGS Student Participant", stu_id)
            frappe.clear_cache(user="Guest")
            frappe.db.commit()

            next_btn = (
                {"label": "🤝 Edit Promise", "desc": "Update A Promise to Self", "value": "edit_promise"}
                if pending_input_state == "AWAITING_VISION"
                else {"label": "🌟 Edit Vision", "desc": "Update Personal Vision Statement", "value": "edit_vision"}
            )
            return {
                "title": f"{field_title} Saved",
                "prompt": (
                    f"✅ *{field_title} Updated!*\n\n"
                    f"_{text_val}_\n\n"
                    f"This has been saved to your profile and synced with the Web Portal."
                ),
                "sso_url": webapp_url,
                "options": [
                    next_btn,
                    {"label": "🎯 View Stage 3", "desc": "Inspect chosen goal, vision & promise", "value": "view_commitment"},
                    {"label": "🚀 Move to Stage 4", "desc": "Proceed to DEVELOP / PREPARE", "value": "advance_develop"},
                    {"label": "🔙 Back to Main Menu", "value": "menu"},
                ],
            }

    # --- 0. Registration Form Link ---
    if action_id == "register":
        reg_url = f"{get_url()}/egs-student-participant/new"
        return {
            "title": "Register for EGS",
            "prompt": (
                "📝 *Join the Dream Big Early Goal Setting (EGS) Cohort!*\n\n"
                "First-Year undergraduate students can register online using the link below:\n\n"
                f"🔗 [Click here to Open Registration Form]({reg_url})\n\n"
                "After registering, return here and tap *📱 Share Contact to Login*."
            ),
            "sso_url": reg_url,
            "options": [
                {"label": "📝 Open Registration Form", "value": "open_reg", "url": reg_url},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    # --- 1. Student Profile & Register Status (Layer 1: Register) ---
    if action_id == "student_profile":
        if not student:
            return {"title": "Student Profile", "prompt": "⚠️ No student profile found.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        guardian_str = f"\n• *Guardian Phone:* `{student.get('guardian_phone_number')}`" if student.get("guardian_phone_number") else "\n• *Guardian Phone:* _(Missing - needed for safeguarding)_"
        eff_stage = get_effective_5ds_stage(student)
        stage_label = STAGE_BADGES.get(eff_stage, eff_stage)

        prompt = (
            f"👤 *Student Profile & Register Status*\n\n"
            f"• *Name:* **{student.get('student_name')}**\n"
            f"• *ID:* `{student.get('name')}`\n"
            f"• *Institution:* {student.get('university_college') or 'Not specified'}\n"
            f"• *Course:* {student.get('course') or 'Not specified'}\n"
            f"• *City:* {student.get('city') or 'Not specified'}\n"
            f"• *Student Mobile:* `{student.get('phone_number')}`{guardian_str}\n"
            f"• *Active 5Ds Stage:* *{stage_label}*\n"
            f"• *Orientation Attendance:* {'✅ Checked-In' if student.get('event_status') == 'Checked-In' else '⏳ Registered'}\n"
        )
        return {
            "title": "Student Profile",
            "prompt": prompt,
            "sso_url": webapp_url,
            "options": [
                {"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }



    # --- 2. Orientation Event Check-In & Meal Coupon ---
    elif action_id == "event_checkin":
        if not student:
            return {"title": "Event Check-In", "prompt": "⚠️ Please verify your account first.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        if student.get("event_status") == "Checked-In":
            coupon_info = f"\n🎟️ *Food Coupon:* `{student.get('food_coupon_code')}`" if student.get("food_coupon_code") else ""
            prompt = (
                f"✅ *Already Checked-In!*\n\n"
                f"You have confirmed your presence at the physical event.{coupon_info}\n\n"
                f"Please proceed with *Stage 1: DREAM* by shortlisting your 5 career goals."
            )
            return {
                "title": "Event Check-In",
                "prompt": prompt,
                "options": [
                    {"label": "💭 Select 5 Dream Goals", "value": "select_5_goals"},
                    {"label": "🔙 Back to Main Menu", "value": "menu"},
                ],
            }

        # Check event date validation
        event_doc = None
        if student.get("event"):
            event_doc = frappe.db.get_value("EGS Event", student.get("event"), ["name", "event_name", "event_date", "allow_digital_checkins", "allow_digital_food_coupons"], as_dict=True)

        today_str = str(frappe.utils.today())
        if event_doc and event_doc.get("event_date"):
            evt_date_str = str(event_doc.get("event_date"))[:10]
            if today_str != evt_date_str:
                return {
                    "title": "Event Check-In",
                    "prompt": (
                        f"📅 *Event Check-In Not Yet Open*\n\n"
                        f"Event: **{event_doc.get('event_name') or event_doc.get('name')}**\n"
                        f"Date: **{evt_date_str}**\n\n"
                        f"Check-in is permitted **only on the day of the event** after scanning the QR code pasted at the venue.\n"
                        f"Today's date is `{today_str}`."
                    ),
                    "options": [{"label": "🔙 Back to Main Menu", "value": "menu"}],
                }

        try:
            frappe.db.set_value("EGS Student Participant", student["name"], "event_status", "Checked-In")
            frappe.db.set_value("EGS Student Participant", student["name"], "physical_attendance", 1)
            # Student enters Stage 1: DREAM
            frappe.db.set_value("EGS Student Participant", student["name"], "current_5ds_stage", "DREAM")

            coupon = student.get("food_coupon_code")
            if not coupon:
                coupon = f"MEAL-{frappe.generate_hash(length=6).upper()}"
                frappe.db.set_value("EGS Student Participant", student["name"], "food_coupon_code", coupon)
                frappe.db.set_value("EGS Student Participant", student["name"], "food_coupon_issued", 1)
            frappe.db.commit()

            prompt = (
                f"🎉 *Event Check-In Successful!*\n\n"
                f"Welcome to Dream Big EGS, **{student.get('student_name')}**!\n"
                f"🎟️ *Your Digital Food Coupon:* `{coupon}`\n\n"
                f"Your attendance is verified. You are now in **Stage 1: DREAM**.\n"
                f"Next step: On-the-spot career selection exercise — shortlist **5 goals** from the 40+ career pathways."
            )
        except Exception as e:
            prompt = f"⚠️ Check-in encountered an issue: {e}"

        return {
            "title": "Event Check-In",
            "prompt": prompt,
            "options": [
                {"label": "💭 Select 5 Dream Goals", "value": "select_5_goals"},
                {"label": "📱 Open Dashboard WebApp", "value": "open_webapp", "url": webapp_url},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    # --- 2b. View Top 5 Career Shortlist (Stage 2: DISCOVER) ---
    elif action_id == "view_shortlist":
        if not student:
            return {"title": "Career Shortlist", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        choices = frappe.get_all(
            "EGS Student Career Choice",
            filters={"parent": student["name"], "parenttype": "EGS Student Participant"},
            fields=["career_pathway"],
            order_by="idx asc",
        )
        shortlist_str = "\n".join([f"  {idx+1}. {c['career_pathway']}" for idx, c in enumerate(choices)]) if choices else "  _(No careers shortlisted yet)_"
        eff_stage = get_effective_5ds_stage(student, len(choices))
        stage_label = STAGE_BADGES.get(eff_stage, eff_stage)

        narrow_str = ""
        if student.get("narrow_goal_1"):
            c1_str = _format_coordinator_details(student.get("assigned_career_coordinator"))
            n_list = [f"  ⭐ Choice 1: **{student.get('narrow_goal_1')}**\n     👨‍🏫 DB Coordinator: _{c1_str}_"]
            if student.get("narrow_goal_2"):
                c2_str = _format_coordinator_details(student.get("assigned_career_coordinator_2"))
                n_list.append(f"  🌟 Choice 2: **{student.get('narrow_goal_2')}**\n     👨‍🏫 DB Coordinator: _{c2_str}_")
            narrow_str = "\n\n*Front-Runners (1–2) & DB Coordinators:*\n" + "\n".join(n_list)

        prompt = (
            f"📋 *Stage 2: DISCOVER — Career Shortlist*\n"
            f"🏷️ *Current Stage:* {stage_label}\n\n"
            f"*Your Top {len(choices)} Career Pathways:*\n{shortlist_str}{narrow_str}\n\n"
            f"Narrow down to **1–2 front-runners** to auto-match DB Career Coordinators, or finalize your Stage 3 goal."
        )
        return {
            "title": "Career Shortlist",
            "prompt": prompt,
            "sso_url": webapp_url,
            "options": [
                {"label": "🎯 Narrow 1-2 Goals", "desc": "Pick 1-2 front-runners & match mentor", "value": "narrow_goals"},
                {"label": "👨‍🏫 DB Coordinators", "desc": "View assigned DB Career Coordinators", "value": "db_coordinators"},
                {"label": "🤝 Peer Forums", "desc": "Domain groups & study circles", "value": "peer_forums"},
                {"label": "📡 Online Sessions", "desc": "APSWB Sunday sessions & links", "value": "online_sessions"},
                {"label": "🎯 Move to Stage 3", "desc": "Finalize goal -> DECIDE", "value": "advance_decide"},
                {"label": "✏️ Edit 5 Goals", "desc": "Modify top 5 goals (Stage 1)", "value": "select_5_goals"},
                {"label": "📋 Follow-Up Check", "desc": "Log self-assessment check-in", "value": "followup_checkin"},
                {"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }



    # --- 2c. Narrow 5 Goals to 1-2 Front-Runners & Auto-Match Coordinators (Stage 2: DISCOVER) ---
    elif action_id in ("narrow_goals", "save_narrow_bot") or action_id.startswith("toggle_narrow_"):
        if not student:
            return {"title": "Narrow 1-2 Goals", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        eff_stage = get_effective_5ds_stage(student)
        if STAGE_ORDER.get(eff_stage, 1) > 2:
            return _readonly_stage_response(
                "Stage 2: DISCOVER",
                STAGE_BADGES.get(eff_stage, eff_stage),
                "revisit_stage_discover",
                webapp_url,
            )

        choices = frappe.get_all(
            "EGS Student Career Choice",
            filters={"parent": student["name"], "parenttype": "EGS Student Participant"},
            fields=["career_pathway"],
            order_by="idx asc",
        )
        shortlisted = [c["career_pathway"] for c in choices if c.get("career_pathway")]
        if not shortlisted:
            return {
                "title": "Narrow 1-2 Goals",
                "prompt": "⚠️ Please select your 5 career goals in **Stage 1: DREAM** first.",
                "options": [
                    {"label": "💭 Select 5 Goals", "value": "select_5_goals"},
                    {"label": "🔙 Back to Main Menu", "value": "menu"},
                ],
            }

        front_runners = []
        if student.get("narrow_goal_1"):
            front_runners.append(student["narrow_goal_1"])
        if student.get("narrow_goal_2") and student["narrow_goal_2"] not in front_runners:
            front_runners.append(student["narrow_goal_2"])

        if action_id.startswith("toggle_narrow_"):
            try:
                idx = int(action_id[len("toggle_narrow_"):].strip())
                target = shortlisted[idx]
            except Exception:
                target = None

            if target:
                if target in front_runners:
                    front_runners.remove(target)
                else:
                    if len(front_runners) >= 2:
                        return {
                            "title": "Narrow 1-2 Goals",
                            "prompt": (
                                f"⚠️ *Maximum 2 Front-Runners Selected (2/2)*\n\n"
                                f"1. ⭐ {front_runners[0]}\n"
                                f"2. 🌟 {front_runners[1]}\n\n"
                                f"Remove one below or tap **Save & Match Mentors**."
                            ),
                            "options": [
                                {"label": "💾 Save & Match Mentors", "desc": "Auto-pair Career Coordinators", "value": "save_narrow_bot"},
                                {"label": "🔙 Back to Choices", "desc": "Edit 1-2 front-runners", "value": "narrow_goals"},
                                {"label": "🔙 Back to Main Menu", "value": "menu"},
                            ],
                        }
                    front_runners.append(target)

                # Sync front_runners immediately to DB so Bot & Web Portal match
                g1 = front_runners[0] if len(front_runners) >= 1 else None
                g2 = front_runners[1] if len(front_runners) >= 2 else None
                if g1:
                    res = save_narrowed_goals(student["name"], student.get("access_token"), g1, g2)
                    student["narrow_goal_1"] = res.get("narrow_goal_1")
                    student["narrow_goal_2"] = res.get("narrow_goal_2")
                    student["assigned_career_coordinator"] = res.get("coordinator_1")
                    student["assigned_career_coordinator_2"] = res.get("coordinator_2")
                else:
                    frappe.db.set_value(
                        "EGS Student Participant",
                        student["name"],
                        {
                            "narrow_goal_1": None,
                            "narrow_goal_2": None,
                            "chosen_career_domain": None,
                            "assigned_career_coordinator": None,
                            "registered_coordinator_goal": None,
                            "chosen_career_domain_2": None,
                            "assigned_career_coordinator_2": None,
                            "registered_coordinator_goal_2": None,
                        },
                    )
                    frappe.db.commit()
                    student["narrow_goal_1"] = None
                    student["narrow_goal_2"] = None
                    student["assigned_career_coordinator"] = None
                    student["assigned_career_coordinator_2"] = None

        if action_id == "save_narrow_bot":
            if not front_runners:
                return {
                    "title": "Narrow 1-2 Goals",
                    "prompt": "⚠️ Please select at least **1** (up to **2**) front-runner goals before saving.",
                    "options": [
                        {"label": "🎯 Pick 1-2 Goals", "value": "narrow_goals"},
                        {"label": "🔙 Back to Main Menu", "value": "menu"},
                    ],
                }
            res = save_narrowed_goals(
                student["name"],
                student.get("access_token"),
                front_runners[0],
                front_runners[1] if len(front_runners) > 1 else None,
            )
            c1 = _format_coordinator_details(res.get("coordinator_1"))
            c2 = _format_coordinator_details(res.get("coordinator_2"))
            coord_lines = f"• *Choice 1:* **{res.get('narrow_goal_1')}**\n  👨‍🏫 DB Coordinator: _{c1}_"
            if res.get("narrow_goal_2"):
                coord_lines += f"\n• *Choice 2:* **{res.get('narrow_goal_2')}**\n  👨‍🏫 DB Coordinator: _{c2}_"

            return {
                "title": "Front-Runners Saved",
                "prompt": (
                    f"✅ *Front-Runner Goals Saved & Matched!*\n\n"
                    f"{coord_lines}\n\n"
                    f"When you're ready to commit to your final goal, move to **Stage 3: DECIDE**."
                ),
                "sso_url": webapp_url,
                "options": [
                    {"label": "🎯 Move to Stage 3", "desc": "Finalize 1 goal -> DECIDE", "value": "advance_decide"},
                    {"label": "✏️ Edit 1-2 Goals", "desc": "Adjust front-runner choices", "value": "narrow_goals"},
                    {"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url},
                    {"label": "🔙 Back to Main Menu", "value": "menu"},
                ],
            }

        # Ensure DB Coordinators are auto-matched whenever front-runners exist
        if front_runners and (
            not student.get("assigned_career_coordinator")
            or (len(front_runners) >= 2 and not student.get("assigned_career_coordinator_2"))
        ):
            res = save_narrowed_goals(
                student["name"],
                student.get("access_token"),
                front_runners[0],
                front_runners[1] if len(front_runners) > 1 else None,
            )
            student["assigned_career_coordinator"] = res.get("coordinator_1")
            student["assigned_career_coordinator_2"] = res.get("coordinator_2")

        sel_lines = []
        if len(front_runners) >= 1:
            c1_str = _format_coordinator_details(student.get("assigned_career_coordinator"))
            sel_lines.append(f"  ⭐ Choice 1: {front_runners[0]}\n     👨‍🏫 DB Coordinator: _{c1_str}_")
        if len(front_runners) >= 2:
            c2_str = _format_coordinator_details(student.get("assigned_career_coordinator_2"))
            sel_lines.append(f"  🌟 Choice 2: {front_runners[1]}\n     👨‍🏫 DB Coordinator: _{c2_str}_")
        sel_display = "\n".join(sel_lines) if sel_lines else "  _(None selected yet — pick 1 or 2 below)_"

        prompt = (
            f"🎯 *Stage 2: DISCOVER — Narrow to 1–2 Front-Runners*\n\n"
            f"Select **1 or 2 primary goals** from your 5 choices to auto-match DB Career Coordinators:\n\n"
            f"*Selected ({len(front_runners)}/2):*\n{sel_display}"
        )
        options = []
        if front_runners:
            options.append({"label": "💾 Save & Match", "desc": "Confirm 1-2 goals & pair mentors", "value": "save_narrow_bot"})

        for idx, g in enumerate(shortlisted[:5]):
            is_sel = g in front_runners
            prefix = "✅ " if is_sel else "➕ "
            short_lbl = g[:19] + ".." if len(g) > 21 else g
            options.append({
                "label": f"{prefix}{short_lbl}",
                "desc": ("Shortlisted (Tap to Remove)" if is_sel else "Tap to Select as Front-Runner") + f" • {g[:35]}",
                "value": f"toggle_narrow_{idx}",
            })

        options.append({"label": "🎯 Move to Stage 3", "desc": "Finalize 1 goal -> DECIDE", "value": "advance_decide"})
        options.append({"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url})
        options.append({"label": "🔙 Back to Main Menu", "value": "menu"})

        return {
            "title": "Narrow 1-2 Goals",
            "prompt": prompt,
            "sso_url": webapp_url,
            "options": options[:10],
        }

    # --- 2c-ii. Assigned DB Career Coordinators (Stage 2: DISCOVER) ---
    elif action_id == "db_coordinators":
        if not student:
            return {"title": "DB Coordinators", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        g1 = student.get("narrow_goal_1")
        g2 = student.get("narrow_goal_2")
        if g1 and (
            not student.get("assigned_career_coordinator")
            or (g2 and not student.get("assigned_career_coordinator_2"))
        ):
            res = save_narrowed_goals(student["name"], student.get("access_token"), g1, g2)
            student["assigned_career_coordinator"] = res.get("coordinator_1")
            student["assigned_career_coordinator_2"] = res.get("coordinator_2")

        if not g1:
            prompt = (
                "👨‍🏫 *DB Career Coordinators*\n\n"
                "You haven't selected your **1–2 front-runner goals** yet.\n"
                "Tap **Narrow 1-2 Goals** below to pick up to 2 front-runners and auto-match your DB Career Coordinators!"
            )
        else:
            c1_str = _format_coordinator_details(student.get("assigned_career_coordinator"))
            lines = [f"• *Choice 1:* **{g1}**\n  👨‍🏫 Coordinator: _{c1_str}_"]
            if g2:
                c2_str = _format_coordinator_details(student.get("assigned_career_coordinator_2"))
                lines.append(f"• *Choice 2:* **{g2}**\n  👨‍🏫 Coordinator: _{c2_str}_")
            prompt = (
                "👨‍🏫 *Assigned DB Career Coordinators*\n\n"
                + "\n\n".join(lines)
                + "\n\nReach out to your domain coordinators for guidance on your front-runner pathways."
            )

        eff_stage = get_effective_5ds_stage(student)
        is_readonly_revisit = STAGE_ORDER.get(eff_stage, 1) > 2
        coord_options = (
            [
                {"label": "🔍 Back to Stage 2", "desc": "Return to DISCOVER (read-only)", "value": "revisit_stage_discover"},
                {"label": "🤝 Peer Forums", "desc": "Domain groups & study circles", "value": "peer_forums"},
                {"label": "📡 Online Sessions", "desc": "APSWB Sunday sessions & links", "value": "online_sessions"},
                {"label": "📚 Revisit Stages", "desc": "Browse previous stages", "value": "revisit_stages"},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ]
            if is_readonly_revisit
            else [
                {"label": "🎯 Narrow 1-2 Goals", "desc": "Edit front-runners & re-match", "value": "narrow_goals"},
                {"label": "📋 View Shortlist", "desc": "Return to Stage 2 shortlist", "value": "view_shortlist"},
                {"label": "🤝 Peer Forums", "desc": "Domain groups & study circles", "value": "peer_forums"},
                {"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ]
        )

        return {
            "title": "DB Career Coordinators",
            "prompt": prompt,
            "sso_url": webapp_url,
            "options": coord_options,
        }

    # --- 2c-iii. Revisit Previous Stages (Read / Browse without Changing Active Stage) ---
    elif action_id == "revisit_stages":
        if not student:
            return {"title": "Revisit Stages", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        eff_stage = get_effective_5ds_stage(student)
        stage_label = STAGE_BADGES.get(eff_stage, eff_stage)
        stage_order = {
            "DREAM": 1,
            "DISCOVER": 2,
            "DECIDE": 3,
            "DEVELOP": 4,
            "DEVELOP/PREPARE": 4,
            "DELIVER": 5,
        }
        cur_num = stage_order.get(eff_stage, 1)

        options = []
        if cur_num >= 2:
            options.append({"label": "💭 Stage 1: DREAM", "desc": "View/edit your 5 career goals", "value": "revisit_stage_dream"})
        if cur_num >= 3:
            options.append({"label": "🔍 Stage 2: DISCOVER", "desc": "Shortlist, coordinators, forums & sessions", "value": "revisit_stage_discover"})
        if cur_num >= 4:
            options.append({"label": "🎯 Stage 3: DECIDE", "desc": "Chosen goal, vision & promise to self", "value": "revisit_stage_decide"})
        if cur_num >= 5:
            options.append({"label": "🚀 Stage 4: DEVELOP", "desc": "Mentorship & action plan", "value": "revisit_stage_develop"})

        options.append({"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url})
        options.append({"label": "🔙 Back to Main Menu", "value": "menu"})

        return {
            "title": "Revisit Previous Stages",
            "prompt": (
                f"📚 *Revisit Previous 5Ds Stages*\n"
                f"🏷️ *Your Active Stage:* {stage_label}\n\n"
                f"Select any earlier stage below to view or review its details **without moving out of your current stage**:"
            ),
            "sso_url": webapp_url,
            "options": options,
        }

    elif action_id == "revisit_stage_dream":
        if not student:
            return {"title": "Stage 1: DREAM", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        choices = frappe.get_all(
            "EGS Student Career Choice",
            filters={"parent": student["name"], "parenttype": "EGS Student Participant"},
            fields=["career_pathway"],
            order_by="idx asc",
        )
        eff_stage = get_effective_5ds_stage(student, len(choices))
        stage_label = STAGE_BADGES.get(eff_stage, eff_stage)
        goal_list = "\n".join([f"  {idx+1}. {c['career_pathway']}" for idx, c in enumerate(choices)]) if choices else "  _(No career goals selected yet)_"

        return {
            "title": "Revisit Stage 1: DREAM",
            "prompt": (
                f"💭 *Stage 1: DREAM (Read-Only Revisit)*\n"
                f"🏷️ *Active Stage (Unchanged):* {stage_label}\n\n"
                f"*Your 5 DREAM BIG Career Goals ({len(choices)}/5):*\n{goal_list}\n\n"
                f"🔒 _Read-only mode: Move back to Stage 1 only if you need to modify your goals._"
            ),
            "sso_url": webapp_url,
            "options": [
                {"label": "📚 Revisit Stages", "desc": "Pick another stage to view", "value": "revisit_stages"},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    elif action_id == "revisit_stage_discover":
        if not student:
            return {"title": "Stage 2: DISCOVER", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        choices = frappe.get_all(
            "EGS Student Career Choice",
            filters={"parent": student["name"], "parenttype": "EGS Student Participant"},
            fields=["career_pathway"],
            order_by="idx asc",
        )
        eff_stage = get_effective_5ds_stage(student, len(choices))
        stage_label = STAGE_BADGES.get(eff_stage, eff_stage)
        shortlist_str = "\n".join([f"  {idx+1}. {c['career_pathway']}" for idx, c in enumerate(choices)]) if choices else "  _(None shortlisted)_"

        narrow_str = ""
        if student.get("narrow_goal_1"):
            c1_str = _format_coordinator_details(student.get("assigned_career_coordinator"))
            n_list = [f"  ⭐ Choice 1: **{student.get('narrow_goal_1')}**\n     👨‍🏫 DB Coordinator: _{c1_str}_"]
            if student.get("narrow_goal_2"):
                c2_str = _format_coordinator_details(student.get("assigned_career_coordinator_2"))
                n_list.append(f"  🌟 Choice 2: **{student.get('narrow_goal_2')}**\n     👨‍🏫 DB Coordinator: _{c2_str}_")
            narrow_str = "\n\n*Front-Runners & DB Coordinators:*\n" + "\n".join(n_list)

        return {
            "title": "Revisit Stage 2: DISCOVER",
            "prompt": (
                f"🔍 *Stage 2: DISCOVER (Read-Only Revisit)*\n"
                f"🏷️ *Active Stage (Unchanged):* {stage_label}\n\n"
                f"*Top {len(choices)} Shortlist:*\n{shortlist_str}{narrow_str}\n\n"
                f"🔒 _Read-only mode: Browse DB Coordinators, Peer Forums, or Online Sessions below._"
            ),
            "sso_url": webapp_url,
            "options": [
                {"label": "👨‍🏫 DB Coordinators", "desc": "View assigned DB Coordinators", "value": "db_coordinators"},
                {"label": "🤝 Peer Forums", "desc": "Domain groups & study circles", "value": "peer_forums"},
                {"label": "📡 Online Sessions", "desc": "APSWB Sunday sessions & links", "value": "online_sessions"},
                {"label": "📚 Revisit Stages", "desc": "Pick another stage to view", "value": "revisit_stages"},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    elif action_id == "revisit_stage_decide":
        if not student:
            return {"title": "Stage 3: DECIDE", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        chosen = student.get("final_chosen_career_goal") or "None locked in yet"
        vision = student.get("personal_vision_statement") or "None written yet"
        promise = student.get("a_promise_to_self") or "None recorded yet"
        date_dec = student.get("date_of_decision") or "Pending"
        eff_stage = get_effective_5ds_stage(student)
        stage_label = STAGE_BADGES.get(eff_stage, eff_stage)

        return {
            "title": "Revisit Stage 3: DECIDE",
            "prompt": (
                f"🎯 *Stage 3: DECIDE (Read-Only Revisit)*\n"
                f"🏷️ *Active Stage (Unchanged):* {stage_label}\n\n"
                f"• *Target Career Pathway:* **{chosen}**\n"
                f"• *Decision Date:* {date_dec}\n"
                f"• *Personal Vision Statement:*\n  _{vision}_\n"
                f"• *Promise to Self:*\n  _{promise}_\n\n"
                f"🔒 _Read-only mode: Explicitly move back to Stage 3 if you wish to edit your goal, Vision, or Promise._"
            ),
            "sso_url": webapp_url,
            "options": [
                {"label": "📚 Revisit Stages", "desc": "Pick another stage to view", "value": "revisit_stages"},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    elif action_id == "revisit_stage_develop":
        if not student:
            return {"title": "Stage 4: DEVELOP", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        eff_stage = get_effective_5ds_stage(student)
        stage_label = STAGE_BADGES.get(eff_stage, eff_stage)
        chosen = student.get("final_chosen_career_goal") or "Your Career Goal"
        c1_str = _format_coordinator_details(student.get("assigned_career_coordinator"))

        matches = frappe.get_all(
            "EGS Mentorship Match",
            filters={"student_reference": student["name"]},
            fields=["name", "mentor_reference", "match_status", "start_date"],
            limit=1,
        )
        mentor_line = "• *Mentor:* _Matching in progress_"
        if matches:
            m = matches[0]
            mentor_doc = frappe.db.get_value(
                "EGS Mentor Profile",
                m["mentor_reference"],
                ["mentor_name", "organization", "designation"],
                as_dict=True,
            )
            if mentor_doc:
                mentor_line = (
                    f"• *Mentor:* **{mentor_doc.get('mentor_name')}** "
                    f"({mentor_doc.get('designation') or 'Expert'}, {mentor_doc.get('organization') or 'Industry Leader'})"
                )

        return {
            "title": "Revisit Stage 4: DEVELOP",
            "prompt": (
                f"🚀 *Stage 4: DEVELOP (Read-Only Revisit)*\n"
                f"🏷️ *Active Stage (Unchanged):* {stage_label}\n\n"
                f"• *Target Career Pathway:* **{chosen}**\n"
                f"• *DB Coordinator:* _{c1_str}_\n"
                f"{mentor_line}\n\n"
                f"🔒 _Read-only mode: Explicitly move back to Stage 4 if you wish to update mentorship items._"
            ),
            "sso_url": webapp_url,
            "options": [
                {"label": "📚 Revisit Stages", "desc": "Pick another stage to view", "value": "revisit_stages"},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    # --- 2d. Peer Forums & Circles (Stage 2: DISCOVER) ---
    elif action_id in ("peer_forums", "peer_forums_other"):
        if not student:
            return {"title": "Peer Forums", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        choices = frappe.get_all(
            "EGS Student Career Choice",
            filters={"parent": student["name"], "parenttype": "EGS Student Participant"},
            fields=["career_pathway"],
            order_by="idx asc",
        )
        shortlisted_texts = [c["career_pathway"].lower() for c in choices if c.get("career_pathway")]
        for fld in ("narrow_goal_1", "narrow_goal_2", "chosen_career_domain", "chosen_career_domain_2"):
            if student.get(fld):
                shortlisted_texts.append(student.get(fld).lower())

        peer_forums = frappe.get_all(
            "EGS Peer Forum",
            filters={"is_active": 1},
            fields=["name", "forum_name", "career_domain", "platform", "invite_link", "student_ambassador", "ambassador_contact", "forum_description"],
            order_by="career_domain asc",
        )

        relevant_forums = []
        other_forums = []
        for pf in peer_forums:
            d_low = (pf.get("career_domain") or "").lower()
            fn_low = (pf.get("forum_name") or "").lower()
            is_match = any(
                (txt in d_low or d_low in txt or any(w in fn_low for w in txt.split() if len(w) > 4))
                for txt in shortlisted_texts
            )
            if is_match:
                relevant_forums.append(pf)
            else:
                other_forums.append(pf)

        if not relevant_forums:
            relevant_forums = peer_forums
            other_forums = []

        show_other = action_id == "peer_forums_other" and other_forums
        forums_to_show = other_forums if show_other else relevant_forums
        section_title = "Other Domain Groups & Circles" if show_other else "Recommended Peer Forums"

        cohort_res = get_cohort_whatsapp_link(student["name"])
        cohort_link = cohort_res.get("link") if cohort_res and cohort_res.get("status") == "success" else None

        if forums_to_show:
            forum_blocks = []
            for pf in forums_to_show[:6]:
                amb = f"\n   👤 Ambassador: {pf.get('student_ambassador')}" if pf.get("student_ambassador") else ""
                if pf.get("ambassador_contact"):
                    amb += f" ({pf.get('ambassador_contact')})"
                link_str = f"\n   🔗 Join ({pf.get('platform') or 'Group'}): {pf.get('invite_link')}" if pf.get("invite_link") else ""
                forum_blocks.append(
                    f"• *{pf.get('forum_name')}* ({pf.get('platform') or 'Group'})\n"
                    f"   🎯 Domain: {pf.get('career_domain') or 'General'}{amb}{link_str}"
                )
            forums_text = "\n\n".join(forum_blocks)
        else:
            forums_text = "_(No active career peer forums are published yet. Your domain coordinator will share your group link soon!)_"

        cohort_str = f"\n\n👥 *Cohort WhatsApp Group:*\n{cohort_link}" if cohort_link else ""

        prompt = (
            f"🤝 *Stage 2: DISCOVER — {section_title}*\n\n"
            f"Connect with fellow aspirants & Student DB Ambassadors in your target career domains:\n\n"
            f"{forums_text}{cohort_str}"
        )

        options = []
        if other_forums and not show_other:
            options.append({"label": f"👁️ Other Groups ({len(other_forums)})", "desc": "Browse other domain peer circles", "value": "peer_forums_other"})
        elif show_other:
            options.append({"label": "⭐ Recommended Groups", "desc": "Back to matched peer forums", "value": "peer_forums"})

        eff_stage = get_effective_5ds_stage(student)
        is_readonly_revisit = STAGE_ORDER.get(eff_stage, 1) > 2
        options.append({"label": "📡 Online Sessions", "desc": "Upcoming APSWB Sunday sessions", "value": "online_sessions"})
        if is_readonly_revisit:
            options.append({"label": "🔍 Back to Stage 2", "desc": "Return to DISCOVER (read-only)", "value": "revisit_stage_discover"})
            options.append({"label": "📚 Revisit Stages", "desc": "Browse previous stages", "value": "revisit_stages"})
        else:
            options.append({"label": "🔙 Back to Stage 2", "desc": "Return to DISCOVER shortlist", "value": "view_shortlist"})
        options.append({"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url})
        options.append({"label": "🔙 Back to Main Menu", "value": "menu"})

        return {
            "title": "Peer Forums & Circles",
            "prompt": prompt,
            "sso_url": webapp_url,
            "options": options[:10],
        }

    # --- 2e. Online APSWB Sessions & 1-Tap Registration (Stage 2: DISCOVER) ---
    elif action_id == "online_sessions" or action_id.startswith("reg_session_"):
        if not student:
            return {"title": "Online Sessions", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        sessions = frappe.get_all(
            "EGS Online Session",
            fields=["name", "session_title", "organizer", "career_domain", "session_datetime", "meeting_platform", "meeting_link", "status", "speakers_summary"],
            order_by="session_datetime asc",
        )

        eff_stage = get_effective_5ds_stage(student)
        is_readonly_revisit = STAGE_ORDER.get(eff_stage, 1) > 2

        reg_banner = ""
        if action_id.startswith("reg_session_"):
            if is_readonly_revisit:
                reg_banner = "🔒 _Read-only revisit mode: Move back to Stage 2 to register for new sessions._\n\n"
            else:
                try:
                    s_idx = int(action_id[len("reg_session_"):].strip())
                    target_sess = sessions[s_idx]
                    reg_res = register_specific_session(student["name"], student.get("access_token"), target_sess["name"])
                    reg_banner = f"✅ *{reg_res.get('message')}*\n"
                    if reg_res.get("meeting_link"):
                        reg_banner += f"🔗 *Join Link:* {reg_res.get('meeting_link')}\n"
                    reg_banner += "\n"
                except Exception as e:
                    reg_banner = f"⚠️ *Could not register:* {e}\n\n"

        regs = frappe.get_all("EGS Session Registration", filters={"student": student["name"]}, pluck="session")
        reg_set = set(regs)

        if sessions:
            sess_blocks = []
            for idx, s in enumerate(sessions[:6]):
                is_reg = s["name"] in reg_set
                status_tag = "✅ Registered" if is_reg else "⏳ Open"
                spk = f"\n   🎙️ Speakers: {s.get('speakers_summary')}" if s.get("speakers_summary") else ""
                join_str = f"\n   🔗 Join ({s.get('meeting_platform') or 'Live'}): {s.get('meeting_link')}" if (is_reg and s.get("meeting_link")) else ""
                sess_blocks.append(
                    f"{idx+1}. *{s.get('session_title')}* [{status_tag}]\n"
                    f"   🏷️ {s.get('organizer') or 'APSWB'} • {s.get('career_domain') or 'General'}\n"
                    f"   📅 {s.get('session_datetime') or 'TBA'} ({s.get('meeting_platform') or 'Online'}){spk}{join_str}"
                )
            sess_text = "\n\n".join(sess_blocks)
        else:
            sess_text = "_(No upcoming APSWB / Dream Big online sessions scheduled yet. Check back soon!)_"

        prompt = (
            f"📡 *Stage 2: DISCOVER — Online APSWB Sessions*\n"
            f"_Alternate Sundays (11:00 AM – 1:00 PM IST) with star mentors_\n\n"
            f"{reg_banner}{sess_text}"
        )

        options = []
        if not is_readonly_revisit:
            for idx, s in enumerate(sessions[:5]):
                if s["name"] not in reg_set:
                    t = s.get("session_title") or "Session"
                    short_t = t[:15] + ".." if len(t) > 17 else t
                    options.append({
                        "label": f"📝 Reg: {short_t}",
                        "desc": f"Register for {t[:50]}",
                        "value": f"reg_session_{idx}",
                    })

        options.append({"label": "🤝 Peer Forums", "desc": "View domain study groups", "value": "peer_forums"})
        if is_readonly_revisit:
            options.append({"label": "🔍 Back to Stage 2", "desc": "Return to DISCOVER (read-only)", "value": "revisit_stage_discover"})
            options.append({"label": "📚 Revisit Stages", "desc": "Browse previous stages", "value": "revisit_stages"})
        else:
            options.append({"label": "🔙 Back to Stage 2", "desc": "Return to DISCOVER shortlist", "value": "view_shortlist"})
        options.append({"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url})
        options.append({"label": "🔙 Back to Main Menu", "value": "menu"})

        return {
            "title": "Online APSWB Sessions",
            "prompt": prompt,
            "sso_url": webapp_url,
            "options": options[:10],
        }

    # --- 2f. Monthly Self-Evaluation Test (5-Question Success Framework Check) ---
    elif action_id == "monthly_self_eval" or action_id.startswith("sf_q"):
        if not student:
            return {"title": "Monthly Self-Evaluation", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        sf_cache_key = f"egs_bot_sf_eval:{student['name']}"
        eval_state = frappe.cache().get_value(sf_cache_key) or {}

        if action_id == "monthly_self_eval":
            eval_state = {}
            frappe.cache().set_value(sf_cache_key, eval_state, expires_in_sec=1800)
            cur_score = student.get("success_framework_score") or 0
            last_eval = student.get("sf_last_evaluated_date") or "Not taken yet"
            return {
                "title": "Monthly Self-Evaluation (1/5)",
                "prompt": (
                    f"🌟 *Monthly Habit & Success Self-Evaluation*\n"
                    f"📊 *Current Score:* {cur_score}% | *Last Taken:* {last_eval}\n\n"
                    f"*Question 1 of 5 — Factor 2: Awareness*\n"
                    f"📰 **Did you read the newspaper or editorial daily this month?**"
                ),
                "sso_url": webapp_url,
                "options": [
                    {"label": "✅ Yes", "desc": "Read newspaper/editorial daily", "value": "sf_q1_1"},
                    {"label": "❌ No", "desc": "Skipped daily newspaper reading", "value": "sf_q1_0"},
                    {"label": "🔙 Back to Main Menu", "value": "menu"},
                ],
            }

        if action_id in ("sf_q1_0", "sf_q1_1"):
            eval_state["daily_newspaper"] = 1 if action_id.endswith("_1") else 0
            frappe.cache().set_value(sf_cache_key, eval_state, expires_in_sec=1800)
            return {
                "title": "Monthly Self-Evaluation (2/5)",
                "prompt": (
                    f"*Question 2 of 5 — Factor 4: Syllabus & Aptitude*\n"
                    f"🔍 **Did you review syllabus & past question papers (PYQs) for your target goals?**"
                ),
                "sso_url": webapp_url,
                "options": [
                    {"label": "✅ Yes", "desc": "Reviewed syllabus & PYQs", "value": "sf_q2_1"},
                    {"label": "❌ No", "desc": "Not reviewed yet", "value": "sf_q2_0"},
                    {"label": "🔙 Back to Main Menu", "value": "menu"},
                ],
            }

        if action_id in ("sf_q2_0", "sf_q2_1"):
            eval_state["pyq_syllabus_reviewed"] = 1 if action_id.endswith("_1") else 0
            frappe.cache().set_value(sf_cache_key, eval_state, expires_in_sec=1800)
            return {
                "title": "Monthly Self-Evaluation (3/5)",
                "prompt": (
                    f"*Question 3 of 5 — Factor 2 & 5: Peer Forums*\n"
                    f"👥 **Are you actively participating in your career peer forum?**"
                ),
                "sso_url": webapp_url,
                "options": [
                    {"label": "✅ Yes", "desc": "Active in peer forum", "value": "sf_q3_1"},
                    {"label": "❌ No", "desc": "Not active yet", "value": "sf_q3_0"},
                    {"label": "🔙 Back to Main Menu", "value": "menu"},
                ],
            }

        if action_id in ("sf_q3_0", "sf_q3_1"):
            eval_state["peer_forum_active"] = 1 if action_id.endswith("_1") else 0
            frappe.cache().set_value(sf_cache_key, eval_state, expires_in_sec=1800)
            return {
                "title": "Monthly Self-Evaluation (4/5)",
                "prompt": (
                    f"*Question 4 of 5 — Factor 5: Routine & Discipline*\n"
                    f"⏰ **How consistently did you follow a fixed daily study routine?**"
                ),
                "sso_url": webapp_url,
                "options": [
                    {"label": "🔴 Irregular (1-2d)", "desc": "Studied 1-2 days/week", "value": "sf_q4_2"},
                    {"label": "🟡 Steady (3-4d)", "desc": "Fixed routine 3-4 days/week", "value": "sf_q4_3"},
                    {"label": "🟢 Disciplined (5-6d)", "desc": "Consistent 5-6 days/week", "value": "sf_q4_4"},
                    {"label": "🌟 Exceptional (Daily)", "desc": "Daily time-blocking & routine", "value": "sf_q4_5"},
                    {"label": "🔙 Back to Main Menu", "value": "menu"},
                ],
            }

        if action_id in ("sf_q4_2", "sf_q4_3", "sf_q4_4", "sf_q4_5"):
            eval_state["routine_discipline"] = int(action_id.rsplit("_", 1)[-1])
            frappe.cache().set_value(sf_cache_key, eval_state, expires_in_sec=1800)
            frappe.cache().set_value(f"egs_bot_input_state:{student['name']}", "AWAITING_SF_SKILL", expires_in_sec=900)
            prev_skill = student.get("sf_skill_learning") or "None"
            return {
                "title": "Monthly Self-Evaluation (5/5)",
                "prompt": (
                    f"*Question 5 of 5 — Factor 3: Skills & Mindset*\n"
                    f"💡 **Which specific new skill or AI tool did you learn this month?**\n\n"
                    f"_(Last recorded: {prev_skill})_\n\n"
                    f"✍️ Type and send the skill name (e.g., _Python, Prompt Engineering, Public Speaking_), or tap **Skip / None** below:"
                ),
                "sso_url": webapp_url,
                "options": [
                    {"label": "⏭️ Skip / None", "desc": "Submit evaluation without new skill", "value": "sf_q5_none"},
                    {"label": "🔙 Back to Main Menu", "value": "menu"},
                ],
            }

        if action_id == "sf_q5_none":
            return _complete_sf_eval(student, student["name"], eval_state, "None", webapp_url)

    # --- 3. Follow-Up Check-In Flow (Layer 2: Nudge & Self-Assessment) ---
    elif action_id in ("check_in", "followup_checkin"):
        if not student:
            return {"title": "Periodic Check-In", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        # Fetch shortlisted career choices
        choices = frappe.get_all(
            "EGS Student Career Choice",
            filters={"parent": student["name"], "parenttype": "EGS Student Participant"},
            fields=["career_pathway", "notes"],
            order_by="idx asc",
        )
        shortlist_str = "\n".join([f"  {idx+1}. {c['career_pathway']}" for idx, c in enumerate(choices)]) if choices else "  _(No careers shortlisted yet)_"

        # Check latest Check-in log
        last_log = frappe.db.get_value(
            "EGS Check-in Log",
            {"student_reference": student["name"]},
            ["check_in_round", "triage_route", "student_response", "next_dated_action"],
            as_dict=True,
            order_by="creation desc",
        )
        round_num = (last_log.get("check_in_round") or 0) + 1 if last_log else 1

        prompt = (
            f"📋 *Round {round_num} Follow-Up Check-In*\n\n"
            f"Your current shortlisted pathways:\n{shortlist_str}\n\n"
            f"*Self-Assessment Question:*\n"
            f"_Have you narrowed your shortlist and made progress towards your goal?_\n\n"
            f"Select one of the 3 assessment options below:"
        )
        return {
            "title": "Periodic Check-In",
            "prompt": prompt,
            "options": [
                {"label": "① Yes, on track & decided", "value": "checkin_yes"},
                {"label": "② Still deciding / researching", "value": "checkin_still"},
                {"label": "③ I need help (Stuck)", "value": "checkin_help"},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    # --- 3b. Handle Check-In Responses (Layer 3: Triage & Escalation) ---
    elif action_id == "checkin_yes":
        if not student:
            return {"title": "Check-In", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        # Log Route 1: On Track
        try:
            log_doc = frappe.get_doc({
                "doctype": "EGS Check-in Log",
                "student_reference": student["name"],
                "student_response": "Yes decided",
                "triage_route": "On track",
                "next_dated_action": f"Decided goal: {student.get('final_chosen_career_goal') or 'Self-affirmed'}",
            })
            log_doc.insert(ignore_permissions=True)
            frappe.db.commit()
        except Exception:
            pass

        prompt = (
            f"🌟 *Route 1: On Track!*\n\n"
            f"Excellent work, **{student.get('student_name')}**! Your progress has been recorded in the central register.\n\n"
            f"Because you are on track, you are eligible for **Stage 4 Mentorship Matching** in your chosen field:\n"
            f"🎯 *Target Pathway:* **{student.get('final_chosen_career_goal') or 'Selected Career'}**\n\n"
            f"Tap below to review your commitments or explore mentor matching in the WebApp:"
        )
        return {
            "title": "On Track - Route 1",
            "prompt": prompt,
            "sso_url": webapp_url,
            "options": [
                {"label": "🤝 View Mentorship & Milestones", "value": "mentorship"},
                {"label": "📱 Open Dashboard WebApp", "value": "open_webapp", "url": webapp_url},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    elif action_id == "checkin_still":
        if not student:
            return {"title": "Check-In", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        try:
            log_doc = frappe.get_doc({
                "doctype": "EGS Check-in Log",
                "student_reference": student["name"],
                "student_response": "Still deciding",
                "triage_route": "On track",
                "next_dated_action": "Exploring top 5 shortlisted career brochures",
            })
            log_doc.insert(ignore_permissions=True)
            frappe.db.commit()
        except Exception:
            pass

        prompt = (
            f"🔍 *Exploring & Deciding*\n\n"
            f"Take your time, **{student.get('student_name')}**! Review the curriculum requirements, exam timelines, and day-in-the-life profiles of your top choices.\n\n"
            f"💡 *Remember:* Implementation research shows that narrowing to 1 specific goal with a dated deadline gives the highest success rate."
        )
        return {
            "title": "Still Deciding",
            "prompt": prompt,
            "options": [
                {"label": "💭 Explore Career Pathways", "value": "explore_careers"},
                {"label": "📱 Open Career Explorer WebApp", "value": "open_webapp", "url": webapp_url},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    elif action_id == "checkin_help":
        if not student:
            return {"title": "Check-In", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        # Log Route 2: Stuck -> Triggers Escalation Ticket to Teacher-Mentor Anchor
        ticket_id = "LOGGED"
        try:
            log_doc = frappe.get_doc({
                "doctype": "EGS Check-in Log",
                "student_reference": student["name"],
                "student_response": "I need help",
                "triage_route": "Stuck",
                "next_dated_action": "Awaiting conversation with Teacher-Mentor",
            })
            log_doc.insert(ignore_permissions=True)
            frappe.db.commit()

            # Find generated escalation ticket
            t_doc = frappe.get_all(
                "EGS Escalation Ticket",
                filters={"triggering_check_in": log_doc.name},
                fields=["name", "assigned_coordinator"],
                limit=1,
            )
            if t_doc:
                ticket_id = t_doc[0].name
        except Exception:
            ticket_id = "ESC-STUCK"

        prompt = (
            f"🆘 *Route 2: Escalation to Teacher-Mentor Anchor*\n\n"
            f"We hear you, **{student.get('student_name')}**! You don't have to navigate this alone.\n\n"
            f"🎫 *Escalation Ticket:* `{ticket_id}`\n"
            f"🏫 *Institution:* {student.get('university_college') or 'College Anchor'}\n\n"
            f"An amber flag has been raised on your institution anchor's triage board. Your designated **Teacher-Mentor** has been notified and will schedule a 1-on-1 counseling check-in."
        )
        return {
            "title": "Teacher-Mentor Escalation",
            "prompt": prompt,
            "options": [
                {"label": "📱 Open Dashboard WebApp", "value": "open_webapp", "url": webapp_url},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    # --- 4. Career Pathways & Explorer (Stage 1 & 2) ---
    elif action_id == "explore_careers":
        hierarchy = _get_portal_pathway_hierarchy()
        emp_count = len(hierarchy["EMP"]["all_pathways"])
        ind_count = len(hierarchy["IND"]["all_pathways"])
        prompt = (
            f"💭 *Explore DREAM BIG Career Pathways*\n\n"
            f"All 42 official pathways are organized into 2 categories (matching the Web Portal):\n\n"
            f"🏢 *Employer Category* ({len(hierarchy['EMP']['groups'])} sub-categories, {emp_count} goals)\n"
            f"👔 *Employee Category* ({len(hierarchy['IND']['groups'])} sub-categories, {ind_count} goals)\n\n"
            f"Choose a category below to browse sub-categories and goals:"
        )
        return {
            "title": "Explore Careers",
            "prompt": prompt,
            "sso_url": webapp_url,
            "options": [
                {"label": "🏢 Employer Category", "desc": f"{len(hierarchy['EMP']['groups'])} sub-categories • {emp_count} goals", "value": "cat_EMP"},
                {"label": "👔 Employee Category", "desc": f"{len(hierarchy['IND']['groups'])} sub-categories • {ind_count} goals", "value": "cat_IND"},
                {"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }



    # --- 4b. Stage 1 / Stage 2 Goal Selection (3-Level Drill-Down matching Web Portal) ---
    # Level 1: Employer / Employee Category
    # Level 2: Sub-Categories (career_group) under chosen Category
    # Level 3: Goals (career_pathway) under chosen Sub-Category
    elif (
        action_id.startswith("select_5_goals")
        or action_id.startswith("cat_")
        or action_id.startswith("grp_")
        or action_id.startswith("goal_")
        or action_id.startswith("cluster_")
        or action_id.startswith("toggle_goal_")
        or action_id == "save_5_goals"
    ):
        if not student:
            return {"title": "Select 5 Goals", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        eff_stage = get_effective_5ds_stage(student)
        if STAGE_ORDER.get(eff_stage, 1) > 1:
            return _readonly_stage_response(
                "Stage 1: DREAM",
                STAGE_BADGES.get(eff_stage, eff_stage),
                "revisit_stage_dream",
                webapp_url,
            )

        hierarchy = _get_portal_pathway_hierarchy()

        # Current shortlisted goals
        current_choices = frappe.get_all(
            "EGS Student Career Choice",
            filters={"parent": student["name"], "parenttype": "EGS Student Participant"},
            fields=["career_pathway"],
            order_by="idx asc",
        )
        selected_goals = [c["career_pathway"] for c in current_choices]

        active_cat_code = None
        active_grp_idx = None
        active_cluster_id = None

        # 4.1 Handle goal toggle (new 3-level format `goal_<EMP|IND>_<grp_idx>_<item_idx>` or legacy `toggle_goal_`)
        if action_id.startswith("goal_") or action_id.startswith("toggle_goal_"):
            target_goal = None
            if action_id.startswith("goal_"):
                parts = action_id[len("goal_"):].strip().split("_")
                if len(parts) == 3:
                    c_code, g_idx_str, i_idx_str = parts
                    cat_obj = hierarchy.get(c_code)
                    try:
                        g_idx = int(g_idx_str)
                        i_idx = int(i_idx_str)
                        if cat_obj and 0 <= g_idx < len(cat_obj["groups"]):
                            active_cat_code = c_code
                            active_grp_idx = g_idx
                            target_goal = cat_obj["groups"][g_idx]["pathways"][i_idx]
                    except Exception:
                        target_goal = None
            else:
                goal_key = action_id[len("toggle_goal_"):].strip()
                if "_" in goal_key:
                    potential_cid = goal_key.split("_")[0]
                    if potential_cid in CLUSTER_BY_ID:
                        active_cluster_id = potential_cid
                target_goal = KEY_TO_PATHWAY.get(goal_key)
                if not target_goal:
                    matching = frappe.get_all("EGS Career Pathway", filters={"name": ["like", f"%{goal_key}%"]}, limit=1)
                    target_goal = matching[0].name if matching else goal_key

            if target_goal:
                if target_goal in selected_goals:
                    selected_goals.remove(target_goal)
                else:
                    if len(selected_goals) >= 5:
                        shortlist_display = "\n".join([f"  ✅ {idx+1}. {g}" for idx, g in enumerate(selected_goals)])
                        if active_cat_code is not None and active_grp_idx is not None:
                            back_val = f"grp_{active_cat_code}_{active_grp_idx}"
                        elif active_cluster_id:
                            back_val = f"cluster_{active_cluster_id}"
                        else:
                            back_val = "select_5_goals"
                        return {
                            "title": "Goal Limit (5/5)",
                            "prompt": (
                                f"⚠️ *Goal Limit Reached (5/5)*\n\n"
                                f"You have already shortlisted 5 career goals:\n{shortlist_display}\n\n"
                                f"Tap *Save 5 Goals* below or remove an existing goal before adding another."
                            ),
                            "options": [
                                {"label": "💾 Save 5 Goals", "desc": "Lock 5 goals & continue", "value": "save_5_goals"},
                                {"label": "🔙 Back to Goals", "desc": "Return to sub-category goals", "value": back_val},
                                {"label": "🔙 Back to Categories", "desc": "Employer / Employee categories", "value": "select_5_goals"},
                                {"label": "🔙 Back to Main Menu", "value": "menu"},
                            ],
                        }
                    selected_goals.append(target_goal)

                # Update in DB
                frappe.db.delete("EGS Student Career Choice", {"parent": student["name"], "parenttype": "EGS Student Participant"})
                for idx, g in enumerate(selected_goals):
                    frappe.get_doc({
                        "doctype": "EGS Student Career Choice",
                        "parent": student["name"],
                        "parenttype": "EGS Student Participant",
                        "parentfield": "top_5_career_goals",
                        "career_pathway": g,
                        "idx": idx + 1,
                    }).insert(ignore_permissions=True)
                frappe.db.commit()

        # 4.2 Handle Save 5 Goals finalization
        if action_id == "save_5_goals":
            if len(selected_goals) < 5:
                shortlist_display = "\n".join([f"  ✅ {idx+1}. {g}" for idx, g in enumerate(selected_goals)]) if selected_goals else "  _(None selected yet)_"
                return {
                    "title": "Stage 1: DREAM",
                    "prompt": (
                        f"⚠️ *Incomplete Shortlist ({len(selected_goals)}/5)*\n\n"
                        f"Please select exactly 5 goals before saving.\n\n"
                        f"*Current selections:*\n{shortlist_display}\n\n"
                        f"Choose your remaining {5 - len(selected_goals)} goal(s) below:"
                    ),
                    "options": [
                        {"label": "📂 Browse Categories", "value": "select_5_goals"},
                        {"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url},
                        {"label": "🔙 Back to Main Menu", "value": "menu"},
                    ],
                }

            # Advance to Stage 2: DISCOVER only if not already in a later stage
            eff_stage_now = get_effective_5ds_stage(student, len(selected_goals))
            if eff_stage_now in ("DREAM", "EVENT_CHECKED_IN", None, ""):
                frappe.db.set_value("EGS Student Participant", student["name"], "current_5ds_stage", "DISCOVER")
                frappe.db.commit()

            return {
                "title": "Stage 1 Complete: DREAM",
                "prompt": (
                    f"🎉 *Stage 1: DREAM Complete!*\n\n"
                    f"Congratulations, **{student.get('student_name')}**! Your 5 DREAM BIG Career Goals have been locked:\n"
                    + "\n".join([f"  {idx+1}. {g}" for idx, g in enumerate(selected_goals)])
                    + "\n\n🌟 *You are now in Stage 2: DISCOVER!*\n"
                    f"Next, narrow down to 1–2 front-runners to match with Career Coordinators, or move to Stage 3: DECIDE."
                ),
                "options": [
                    {"label": "🎯 Narrow 1-2 Goals", "desc": "Pick 1-2 front-runners & match mentor", "value": "narrow_goals"},
                    {"label": "🎯 Move to Stage 3", "desc": "Finalize 1 goal -> DECIDE", "value": "advance_decide"},
                    {"label": "📋 View Shortlist", "desc": "Inspect top 5 goals (Stage 2)", "value": "view_shortlist"},
                    {"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url},
                    {"label": "🔙 Back to Main Menu", "value": "menu"},
                ],
            }

        # 4.3 Level 3: Goals under a selected Sub-Category (`grp_<EMP|IND>_<grp_idx>`)
        if action_id.startswith("grp_") or (active_cat_code is not None and active_grp_idx is not None):
            if active_cat_code is None:
                parts = action_id[len("grp_"):].strip().split("_")
                if len(parts) >= 2:
                    active_cat_code = parts[0]
                    try:
                        active_grp_idx = int(parts[1])
                    except Exception:
                        active_grp_idx = None

            cat_obj = hierarchy.get(active_cat_code)
            if cat_obj and active_grp_idx is not None and 0 <= active_grp_idx < len(cat_obj["groups"]):
                grp_obj = cat_obj["groups"][active_grp_idx]
                grp_pathways = grp_obj["pathways"]
                sel_in_grp = [p for p in grp_pathways if p in selected_goals]

                prompt = (
                    f"{cat_obj['icon']} *{cat_obj['title']}* &rarr; *{grp_obj['name']}*\n\n"
                    f"Selected in Sub-Category: **{len(sel_in_grp)}** | Overall Shortlist: **{len(selected_goals)}/5**\n\n"
                    f"Tap any goal below to **✅ Add** or **❌ Remove**:"
                )

                options = []
                if len(selected_goals) == 5:
                    options.append({"label": "💾 Save 5 Goals", "desc": "Save shortlist & continue", "value": "save_5_goals"})

                for i_idx, p_name in enumerate(grp_pathways):
                    is_sel = p_name in selected_goals
                    prefix = "✅ " if is_sel else "➕ "
                    status_desc = "Shortlisted (Tap to Remove)" if is_sel else "Tap to Add to Shortlist"
                    options.append({
                        "label": f"{prefix}{p_name}",
                        "desc": f"{status_desc} • {p_name[:40]}",
                        "value": f"goal_{active_cat_code}_{active_grp_idx}_{i_idx}",
                    })

                options.append({
                    "label": "🔙 Sub-Categories",
                    "desc": f"Back to {cat_obj['title']} sub-categories",
                    "value": f"cat_{active_cat_code}",
                })
                options.append({
                    "label": "🔙 Back to Categories",
                    "desc": "Back to Employer / Employee",
                    "value": "select_5_goals",
                })
                options.append({
                    "label": "🔙 Back to Main Menu",
                    "desc": "Return to bot main menu",
                    "value": "menu",
                })
                options.append({
                    "label": "📱 Open WebApp",
                    "desc": "Open 1-click checklist in browser",
                    "value": "open_webapp",
                    "url": webapp_url,
                })

                return {
                    "title": grp_obj["name"][:40],
                    "prompt": prompt,
                    "sso_url": webapp_url,
                    "options": options[:10],
                }

        # 4.4 Level 2: Sub-Categories under Employer or Employee (`cat_<EMP|IND>` or `cat_<EMP|IND>_p<page>`)
        if action_id.startswith("cat_"):
            raw_cat = action_id[len("cat_"):].strip()
            page = 1
            if "_p" in raw_cat:
                c_parts = raw_cat.split("_p")
                raw_cat = c_parts[0]
                try:
                    page = int(c_parts[1])
                except Exception:
                    page = 1

            cat_obj = hierarchy.get(raw_cat)
            if cat_obj:
                groups = cat_obj["groups"]
                per_page = 5
                total_pages = (len(groups) + per_page - 1) // per_page
                start_idx = (page - 1) * per_page
                page_groups = groups[start_idx : start_idx + per_page]

                sel_in_cat = sum(1 for p in cat_obj["all_pathways"] if p in selected_goals)
                page_indicator = f" (Page {page}/{total_pages})" if total_pages > 1 else ""
                prompt = (
                    f"{cat_obj['icon']} *{cat_obj['title']}*{page_indicator}\n\n"
                    f"Selected in Category: **{sel_in_cat}** | Overall Shortlist: **{len(selected_goals)}/5**\n\n"
                    f"Choose a sub-category below to view its career goals:"
                )

                options = []
                if len(selected_goals) == 5:
                    options.append({"label": "💾 Save 5 Goals", "desc": "Save shortlist & continue", "value": "save_5_goals"})

                for g in page_groups:
                    g_sel = sum(1 for p in g["pathways"] if p in selected_goals)
                    g_name = g["name"]
                    short_g = g_name[:22] + ".." if len(g_name) > 24 else g_name
                    options.append({
                        "label": short_g,
                        "desc": f"{g_name} ({len(g['pathways'])} goals • {g_sel} sel)",
                        "value": f"grp_{raw_cat}_{g['idx']}",
                    })

                if total_pages > 1:
                    next_page = 1 if page >= total_pages else page + 1
                    options.append({
                        "label": f"➡️ Next Page ({next_page}/{total_pages})",
                        "desc": f"More sub-categories ({next_page} of {total_pages})",
                        "value": f"cat_{raw_cat}_p{next_page}",
                    })

                options.append({
                    "label": "🔙 Back to Categories",
                    "desc": "Back to Employer / Employee",
                    "value": "select_5_goals",
                })
                options.append({
                    "label": "🔙 Back to Main Menu",
                    "desc": "Return to bot main menu",
                    "value": "menu",
                })
                options.append({
                    "label": "📱 Open WebApp",
                    "desc": "Select via 1-click web checklist",
                    "value": "open_webapp",
                    "url": webapp_url,
                })

                return {
                    "title": cat_obj["title"],
                    "prompt": prompt,
                    "sso_url": webapp_url,
                    "options": options[:10],
                }

        # 4.5 Legacy fallback if an old `cluster_` callback is pressed
        if action_id.startswith("cluster_") or active_cluster_id:
            cid = active_cluster_id or action_id[len("cluster_"):].strip().split("_p")[0]
            cluster = CLUSTER_BY_ID.get(cid)
            if cluster:
                options = []
                for p_name in cluster["pathways"][:5]:
                    pkey = PATHWAY_TO_KEY.get(p_name, p_name[:15].strip())
                    is_sel = p_name in selected_goals
                    prefix = "✅ " if is_sel else "➕ "
                    options.append({"label": f"{prefix}{p_name}", "value": f"toggle_goal_{pkey}"})
                options.append({"label": "🔙 Back to Categories", "value": "select_5_goals"})
                options.append({"label": "🔙 Back to Main Menu", "value": "menu"})
                return {"title": cluster["title"], "prompt": f"{cluster['icon']} *{cluster['title']}*", "options": options[:10]}

        # 4.6 Level 1: Top-Level Category Selection (Employer Category vs Employee Category)
        shortlist_display = "\n".join([f"  ✅ {idx+1}. {g}" for idx, g in enumerate(selected_goals)]) if selected_goals else "  _(No goals shortlisted yet)_"
        emp_obj = hierarchy["EMP"]
        ind_obj = hierarchy["IND"]
        emp_sel = sum(1 for p in emp_obj["all_pathways"] if p in selected_goals)
        ind_sel = sum(1 for p in ind_obj["all_pathways"] if p in selected_goals)

        prompt = (
            f"💭 *Select 5 Career Goals*\n\n"
            f"Choose a category below (matching the Web Portal) to browse sub-categories and select **5 Career Goals**:\n\n"
            f"*Current Shortlist ({len(selected_goals)}/5):*\n{shortlist_display}"
        )

        options = []
        if len(selected_goals) == 5:
            options.append({"label": "💾 Save 5 Goals", "desc": "Save shortlist & move to Stage 2", "value": "save_5_goals"})

        options.append({
            "label": "🏢 Employer Category",
            "desc": f"{len(emp_obj['groups'])} sub-categories • {len(emp_obj['all_pathways'])} goals • {emp_sel} selected",
            "value": "cat_EMP",
        })
        options.append({
            "label": "👔 Employee Category",
            "desc": f"{len(ind_obj['groups'])} sub-categories • {len(ind_obj['all_pathways'])} goals • {ind_sel} selected",
            "value": "cat_IND",
        })
        options.append({
            "label": "📱 Open WebApp",
            "desc": "Select via 1-click web checklist",
            "value": "open_webapp",
            "url": webapp_url,
        })
        options.append({
            "label": "🔙 Back to Main Menu",
            "desc": "Return to bot main menu",
            "value": "menu",
        })

        return {
            "title": "Select 5 Goals",
            "prompt": prompt,
            "sso_url": webapp_url,
            "options": options[:10],
        }

    # --- 5. Stage 2 -> Stage 3 (DECIDE): Choose Final Goal & View Commitment ---
    elif action_id in ("advance_decide", "choose_decide_goal") or action_id.startswith("decide_pick_"):
        if not student:
            return {"title": "Stage 3: DECIDE", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        eff_stage_check = get_effective_5ds_stage(student)
        if (action_id == "choose_decide_goal" or action_id.startswith("decide_pick_")) and STAGE_ORDER.get(eff_stage_check, 1) > 3:
            return _readonly_stage_response(
                "Stage 3: DECIDE",
                STAGE_BADGES.get(eff_stage_check, eff_stage_check),
                "revisit_stage_decide",
                webapp_url,
            )

        choices = frappe.get_all(
            "EGS Student Career Choice",
            filters={"parent": student["name"], "parenttype": "EGS Student Participant"},
            fields=["career_pathway"],
            order_by="idx asc",
        )
        shortlisted = [c["career_pathway"] for c in choices if c.get("career_pathway")]

        if action_id.startswith("decide_pick_"):
            try:
                pick_idx = int(action_id[len("decide_pick_"):].strip())
                chosen_pathway = shortlisted[pick_idx]
            except Exception:
                return {
                    "title": "Stage 3: DECIDE",
                    "prompt": "⚠️ Invalid career choice selected. Please try again.",
                    "options": [
                        {"label": "🎯 Choose Final Goal", "value": "choose_decide_goal"},
                        {"label": "🔙 Back to Main Menu", "value": "menu"},
                    ],
                }

            vision = (student.get("personal_vision_statement") or "").strip() or (
                f"I commit to pursuing {chosen_pathway} with discipline, integrity, and excellence."
            )
            promise = (student.get("a_promise_to_self") or "").strip() or vision
            try:
                submit_decide_stage(
                    student_id=student["name"],
                    token=student.get("access_token"),
                    final_chosen_career_goal=chosen_pathway,
                    personal_vision_statement=vision,
                    a_promise_to_self=promise,
                    date_of_decision=frappe.utils.today(),
                )
            except Exception as e:
                return {
                    "title": "Stage 3: DECIDE",
                    "prompt": f"⚠️ Could not save decision: {e}",
                    "options": [{"label": "🔙 Back to Main Menu", "value": "menu"}],
                }

            return {
                "title": "Stage 3: DECIDE",
                "prompt": (
                    f"🎯 *Welcome to Stage 3: DECIDE!*\n\n"
                    f"Congratulations, **{student.get('student_name')}**! You have locked in your target career pathway:\n\n"
                    f"• *Final Chosen Goal:* **{chosen_pathway}**\n"
                    f"• *Promise to Self:* _{vision}_\n\n"
                    f"You can refine your Vision Statement & Promise to Self right here or in the WebApp, or proceed to **Stage 4: DEVELOP**."
                ),
                "sso_url": webapp_url,
                "options": [
                    {"label": "✍️ Vision & Promise", "desc": "Update Vision & Promise in bot", "value": "edit_vision_promise"},
                    {"label": "🚀 Move to Stage 4", "desc": "Advance to Stage 4: DEVELOP", "value": "advance_develop"},
                    {"label": "🔄 Back to Stage 2", "desc": "Re-evaluate goal in DISCOVER", "value": "revert_discover"},
                    {"label": "📱 Edit Vision WebApp", "value": "open_webapp", "url": webapp_url},
                    {"label": "🔙 Back to Main Menu", "value": "menu"},
                ],
            }

        eff_stage = get_effective_5ds_stage(student, len(shortlisted))
        if action_id == "advance_decide" and student.get("final_chosen_career_goal") and eff_stage in ("DECIDE", "DEVELOP", "DEVELOP/PREPARE", "DELIVER"):
            action_id = "view_commitment"
        else:
            if not shortlisted:
                return {
                    "title": "Stage 3: DECIDE",
                    "prompt": "⚠️ *Shortlist Required*\n\nPlease select your 5 career goals in **Stage 1: DREAM** first before finalizing your Stage 3 decision.",
                    "options": [
                        {"label": "💭 Select 5 Goals", "value": "select_5_goals"},
                        {"label": "🔙 Back to Main Menu", "value": "menu"},
                    ],
                }

            n1 = student.get("narrow_goal_1")
            n2 = student.get("narrow_goal_2")
            options = []

            if n1 and action_id != "choose_decide_goal":
                front_list = [g for g in [n1, n2] if g]
                front_banner = f"*Your Stage 2 Front-Runner(s):*\n  ⭐ 1. {n1}"
                if n2:
                    front_banner += f"\n  🌟 2. {n2}"
                prompt = (
                    f"🎯 *Move to Stage 3: DECIDE*\n\n"
                    f"{front_banner}\n\n"
                    f"Just like on the Web Portal, **Stage 3: DECIDE** commits to **1 single highest aspiration** "
                    f"from your narrowed front-runners (your 2nd choice remains saved as an alternative).\n\n"
                    f"Tap your final #1 goal below to advance to **Stage 3: DECIDE**:"
                )
                for g in front_list:
                    idx_in_shortlist = shortlisted.index(g) if g in shortlisted else -1
                    if idx_in_shortlist >= 0:
                        star = "⭐ " if g == n1 else "🌟 "
                        short_lbl = g[:17] + ".." if len(g) > 19 else g
                        options.append({
                            "label": f"{star}{short_lbl}",
                            "desc": f"Commit to this goal • {g[:50]}",
                            "value": f"decide_pick_{idx_in_shortlist}",
                        })
                options.append({"label": "📋 Show All 5 Goals", "desc": "Pick from all 5 shortlisted goals", "value": "choose_decide_goal"})
                options.append({"label": "🎯 Edit 1-2 Goals", "desc": "Change Stage 2 front-runners", "value": "narrow_goals"})
                options.append({"label": "🔙 Back to Stage 2", "desc": "Return to DISCOVER shortlist", "value": "view_shortlist"})
                options.append({"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url})
                options.append({"label": "🔙 Back to Main Menu", "value": "menu"})
            else:
                goal_lines = "\n".join([f"  {idx+1}. {g}" for idx, g in enumerate(shortlisted)])
                prompt = (
                    f"🎯 *Move to Stage 3: DECIDE*\n\n"
                    f"Just like on the Web Portal, **Stage 3: DECIDE** locks in **1 single primary career goal**.\n\n"
                    f"*Your Shortlist:*\n{goal_lines}\n\n"
                    f"Tap 1 goal below to commit (or tap *Narrow 1-2 Goals* to pick 2 front-runners in Stage 2 first):"
                )
                for idx, g in enumerate(shortlisted[:5]):
                    star = "⭐ " if g == n1 else ("🌟 " if g == n2 else f"{idx+1}. ")
                    short_lbl = g[:17] + ".." if len(g) > 19 else g
                    options.append({
                        "label": f"{star}{short_lbl}",
                        "desc": g[:72],
                        "value": f"decide_pick_{idx}",
                    })
                options.append({"label": "🎯 Narrow 1-2 Goals", "desc": "Pick 1-2 front-runners first", "value": "narrow_goals"})
                options.append({"label": "🔙 Back to Stage 2", "desc": "Return to DISCOVER shortlist", "value": "view_shortlist"})
                options.append({"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url})
                options.append({"label": "🔙 Back to Main Menu", "value": "menu"})

            return {
                "title": "Stage 3: DECIDE",
                "prompt": prompt,
                "sso_url": webapp_url,
                "options": options[:10],
            }

    # --- 5b. Chosen Career & Commitment (Stage 3: DECIDE View) ---
    if action_id == "view_commitment":
        if not student:
            return {"title": "Career Commitments", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        chosen = student.get("final_chosen_career_goal") or "None locked in yet"
        vision = student.get("personal_vision_statement") or "None written yet"
        promise = student.get("a_promise_to_self") or "None recorded yet"
        date_dec = student.get("date_of_decision") or "Pending"
        eff_stage = get_effective_5ds_stage(student)
        stage_label = STAGE_BADGES.get(eff_stage, eff_stage)

        prompt = (
            f"🎯 *Stage 3: DECIDE — A Promise to Self*\n"
            f"🏷️ *Current Stage:* {stage_label}\n\n"
            f"• *Target Career Pathway:* **{chosen}**\n"
            f"• *Decision Date:* {date_dec}\n"
            f"• *Personal Vision Statement:*\n  _{vision}_\n"
            f"• *Promise to Self:*\n  _{promise}_\n\n"
            f"Locking in your single path unlocks personalized mentor matching in Stage 4."
        )
        return {
            "title": "Stage 3: DECIDE",
            "prompt": prompt,
            "sso_url": webapp_url,
            "options": [
                {"label": "✍️ Vision & Promise", "desc": "Update Vision & Promise to Self", "value": "edit_vision_promise"},
                {"label": "🚀 Move to Stage 4", "desc": "Proceed to DEVELOP / PREPARE", "value": "advance_develop"},
                {"label": "🔄 Back to Stage 2", "desc": "Re-evaluate goal -> DISCOVER", "value": "revert_discover"},
                {"label": "✏️ Change Goal", "desc": "Pick another goal from shortlist", "value": "choose_decide_goal"},
                {"label": "📱 Refine in WebApp", "value": "open_webapp", "url": webapp_url},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    # --- 5b-ii. Vision Statement & Promise to Self Editor (Bot Free-Text Flow) ---
    if action_id in ("edit_vision_promise", "cancel_vision_promise"):
        if not student:
            return {"title": "Vision & Promise", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        eff_stage = get_effective_5ds_stage(student)
        if STAGE_ORDER.get(eff_stage, 1) > 3:
            return _readonly_stage_response(
                "Stage 3: DECIDE",
                STAGE_BADGES.get(eff_stage, eff_stage),
                "revisit_stage_decide",
                webapp_url,
            )

        frappe.cache().delete_value(f"egs_bot_input_state:{student.get('name')}")
        vision = student.get("personal_vision_statement") or "None written yet"
        promise = student.get("a_promise_to_self") or "None recorded yet"
        chosen = student.get("final_chosen_career_goal") or "Not locked in yet"

        return {
            "title": "Vision & Promise to Self",
            "prompt": (
                f"✍️ *Vision Statement & Promise to Self*\n"
                f"🎯 *Target Pathway:* {chosen}\n\n"
                f"🌟 *Personal Vision Statement:*\n_{vision}_\n\n"
                f"🤝 *Promise to Self:*\n_{promise}_\n\n"
                f"Choose which statement you would like to update below:"
            ),
            "sso_url": webapp_url,
            "options": [
                {"label": "🌟 Edit Vision", "desc": "Update Personal Vision Statement", "value": "edit_vision"},
                {"label": "🤝 Edit Promise", "desc": "Update Promise to Self", "value": "edit_promise"},
                {"label": "🎯 View Commitments", "desc": "Return to Stage 3 overview", "value": "view_commitment"},
                {"label": "📱 Edit in WebApp", "value": "open_webapp", "url": webapp_url},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    if action_id == "edit_vision":
        if not student:
            return {"title": "Edit Vision Statement", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        eff_stage = get_effective_5ds_stage(student)
        if STAGE_ORDER.get(eff_stage, 1) > 3:
            return _readonly_stage_response(
                "Stage 3: DECIDE",
                STAGE_BADGES.get(eff_stage, eff_stage),
                "revisit_stage_decide",
                webapp_url,
            )

        frappe.cache().set_value(f"egs_bot_input_state:{student.get('name')}", "AWAITING_VISION", expires_in_sec=900)
        current_vision = student.get("personal_vision_statement") or "None written yet"
        return {
            "title": "Edit Vision Statement",
            "prompt": (
                f"🌟 *Update Personal Vision Statement*\n\n"
                f"*Current Vision Statement:*\n_{current_vision}_\n\n"
                f"✍️ Please **type and send your new Personal Vision Statement** as a message below (e.g., where you see yourself in the next 3-5 years and the impact you want to create).\n\n"
                f"Tap *Cancel* if you don't want to change it."
            ),
            "sso_url": webapp_url,
            "options": [
                {"label": "❌ Cancel", "desc": "Keep existing Vision Statement", "value": "cancel_vision_promise"},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    if action_id == "edit_promise":
        if not student:
            return {"title": "Edit Promise to Self", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        eff_stage = get_effective_5ds_stage(student)
        if STAGE_ORDER.get(eff_stage, 1) > 3:
            return _readonly_stage_response(
                "Stage 3: DECIDE",
                STAGE_BADGES.get(eff_stage, eff_stage),
                "revisit_stage_decide",
                webapp_url,
            )

        frappe.cache().set_value(f"egs_bot_input_state:{student.get('name')}", "AWAITING_PROMISE", expires_in_sec=900)
        current_promise = student.get("a_promise_to_self") or "None recorded yet"
        return {
            "title": "Edit Promise to Self",
            "prompt": (
                f"🤝 *Update Promise to Self*\n\n"
                f"*Current Promise to Self:*\n_{current_promise}_\n\n"
                f"✍️ Please **type and send your new Promise to Self** as a message below (your personal commitment to stay dedicated to your chosen goal).\n\n"
                f"Tap *Cancel* if you don't want to change it."
            ),
            "sso_url": webapp_url,
            "options": [
                {"label": "❌ Cancel", "desc": "Keep existing Promise to Self", "value": "cancel_vision_promise"},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    # --- 5c. Return from Stage 3 (DECIDE) to Stage 2 (DISCOVER) ---
    elif action_id == "revert_discover" or action_id.startswith("confirm_revert_discover_"):
        if not student:
            return {"title": "Return to DISCOVER", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        reasons = [
            "Want to explore other shortlisted goals",
            "Need more research and coordinator guidance",
            "Changed career interest after reflection",
        ]
        if action_id.startswith("confirm_revert_discover_"):
            try:
                r_idx = int(action_id[len("confirm_revert_discover_"):].strip())
                reason = reasons[r_idx]
            except Exception:
                reason = reasons[0]

            try:
                revert_5ds_stage(student["name"], reason, student.get("access_token"))
            except Exception as e:
                return {
                    "title": "Return to DISCOVER",
                    "prompt": f"⚠️ Could not return to Stage 2: {e}",
                    "options": [{"label": "🔙 Back to Main Menu", "value": "menu"}],
                }

            return {
                "title": "Returned to Stage 2",
                "prompt": (
                    f"🔄 *Returned to Stage 2: DISCOVER*\n\n"
                    f"Your finalized goal lock has been cleared (`{reason}`).\n"
                    f"You are now back in **Stage 2: DISCOVER** to explore your 5 shortlisted goals and consult coordinators."
                ),
                "sso_url": webapp_url,
                "options": [
                    {"label": "📋 View Shortlist", "desc": "Inspect your 5 career goals", "value": "view_shortlist"},
                    {"label": "🎯 Move to Stage 3", "desc": "Finalize a goal when ready", "value": "advance_decide"},
                    {"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url},
                    {"label": "🔙 Back to Main Menu", "value": "menu"},
                ],
            }

        return {
            "title": "Return to Stage 2",
            "prompt": (
                f"🔄 *Re-evaluate Goal (Return to Stage 2: DISCOVER)*\n\n"
                f"Returning to **Stage 2: DISCOVER** clears your current locked goal (`{student.get('final_chosen_career_goal') or 'None'}`) so you can re-evaluate your options.\n\n"
                f"Select a reason to confirm:"
            ),
            "options": [
                {"label": "🔍 Explore Other Goals", "desc": reasons[0], "value": "confirm_revert_discover_0"},
                {"label": "📚 Need More Research", "desc": reasons[1], "value": "confirm_revert_discover_1"},
                {"label": "🔄 Changed Interest", "desc": reasons[2], "value": "confirm_revert_discover_2"},
                {"label": "❌ Cancel", "desc": "Stay in Stage 3: DECIDE", "value": "view_commitment"},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    # --- 6. Advance Stage to DEVELOP (Stage 4) ---
    elif action_id == "advance_develop":
        if not student:
            return {"title": "Advance Stage", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        if not student.get("final_chosen_career_goal"):
            return {
                "title": "Advance Stage",
                "prompt": (
                    "⚠️ *Cannot advance to Stage 4: DEVELOP yet!*\n\n"
                    "You must first finalize your single target career goal in **Stage 3: DECIDE** before unlocking DEVELOP mentorship."
                ),
                "options": [
                    {"label": "🎯 Move to Stage 3", "desc": "Choose final goal now", "value": "advance_decide"},
                    {"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url},
                    {"label": "🔙 Back to Main Menu", "value": "menu"},
                ],
            }

        try:
            advance_to_develop(student["name"], student.get("access_token"))
            prompt = (
                f"🚀 *Welcome to Stage 4: DEVELOP / PREPARE!*\n\n"
                f"Congratulations, **{student.get('student_name')}**! Your profile is now marked as **Mentor-Ready**.\n\n"
                f"Our coordinators are pairing you with an accomplished industry mentor in:\n"
                f"🎯 **{student.get('final_chosen_career_goal')}**"
            )
        except Exception as e:
            prompt = f"⚠️ Could not advance stage: {e}"

        return {
            "title": "Stage 4: DEVELOP",
            "prompt": prompt,
            "sso_url": webapp_url,
            "options": [
                {"label": "🤝 View Mentorship", "desc": "Check mentor match & milestones", "value": "mentorship"},
                {"label": "🚀 Move to Stage 5", "desc": "Advance to Stage 5: DELIVER", "value": "advance_deliver"},
                {"label": "🔄 Back to Stage 3", "desc": "Return to DECIDE stage", "value": "step_back_decide"},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    # --- 7. Mentorship & Milestones (Stage 4) ---
    elif action_id == "mentorship":
        if not student:
            return {"title": "Mentorship", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        eff_stage = get_effective_5ds_stage(student)
        stage_label = STAGE_BADGES.get(eff_stage, eff_stage)

        # Query active mentorship match
        matches = frappe.get_all(
            "EGS Mentorship Match",
            filters={"student_reference": student["name"]},
            fields=["name", "mentor_reference", "match_status", "start_date"],
            limit=1,
        )

        if matches:
            m = matches[0]
            mentor_doc = frappe.get_doc("EGS Mentor Profile", m["mentor_reference"])
            prompt = (
                f"🤝 *Stage 4: DEVELOP — Active Mentorship*\n"
                f"🏷️ *Current Stage:* {stage_label}\n\n"
                f"• *Mentor:* **{mentor_doc.mentor_name}**\n"
                f"• *Organization:* {mentor_doc.organization or 'Industry Leader'}\n"
                f"• *Designation:* {mentor_doc.designation or 'Expert'}\n"
                f"• *Status:* {m.get('match_status') or 'Active'}\n"
                f"• *Start Date:* {m.get('start_date') or 'Recently matched'}\n\n"
                f"🔒 *Safeguarding Protocol:* All sessions are supervised with your institution anchor."
            )
        else:
            prompt = (
                f"🤝 *Stage 4: DEVELOP — Mentorship Matching*\n"
                f"🏷️ *Current Stage:* {stage_label}\n\n"
                f"• *Field of Interest:* **{student.get('final_chosen_career_goal') or 'Under Evaluation'}**\n"
                f"• *Match Criteria:* Rigorous interest-aligned pairing\n\n"
                f"Our regional coordinator is matching you with an accredited mentor. You will receive an invitation once scheduled."
            )

        return {
            "title": "Mentorship Matching",
            "prompt": prompt,
            "sso_url": webapp_url,
            "options": [
                {"label": "🚀 Move to Stage 5", "desc": "Advance to Stage 5: DELIVER", "value": "advance_deliver"},
                {"label": "🔄 Back to Stage 3", "desc": "Revise goal -> Stage 3 DECIDE", "value": "step_back_decide"},
                {"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }



    # --- 7b. Return from Stage 4 (DEVELOP) to Stage 3 (DECIDE) ---
    elif action_id in ("step_back_decide", "confirm_step_back_decide"):
        if not student:
            return {"title": "Return to DECIDE", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        if action_id == "confirm_step_back_decide":
            try:
                step_back_stage(student["name"], student.get("access_token"), "DECIDE")
            except Exception as e:
                return {
                    "title": "Return to DECIDE",
                    "prompt": f"⚠️ Could not return to Stage 3: {e}",
                    "options": [{"label": "🔙 Back to Main Menu", "value": "menu"}],
                }

            return {
                "title": "Returned to Stage 3",
                "prompt": (
                    f"🔄 *Returned to Stage 3: DECIDE*\n\n"
                    f"Your active stage is now **Stage 3: DECIDE**. You can review or revise your finalized career goal (`{student.get('final_chosen_career_goal') or 'None'}`), or proceed back to DEVELOP anytime."
                ),
                "sso_url": webapp_url,
                "options": [
                    {"label": "🎯 View Stage 3 Goal", "desc": "Inspect or edit Stage 3 decision", "value": "view_commitment"},
                    {"label": "🔄 Back to Stage 2", "desc": "Return further to DISCOVER", "value": "revert_discover"},
                    {"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url},
                    {"label": "🔙 Back to Main Menu", "value": "menu"},
                ],
            }

        return {
            "title": "Return to Stage 3",
            "prompt": (
                f"🔄 *Return to Stage 3: DECIDE?*\n\n"
                f"Stepping back from **Stage 4: DEVELOP** to **Stage 3: DECIDE** lets you revise your finalized career goal and clears Stage 4 preparation commitments.\n\n"
                f"Tap confirm below to proceed:"
            ),
            "options": [
                {"label": "✅ Yes, Back to 3", "desc": "Confirm return to Stage 3: DECIDE", "value": "confirm_step_back_decide"},
                {"label": "❌ Cancel", "desc": "Stay in Stage 4: DEVELOP", "value": "mentorship"},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    # --- 7c. Advance from Stage 4 (DEVELOP) to Stage 5 (DELIVER) ---
    elif action_id == "advance_deliver":
        if not student:
            return {"title": "Stage 5: DELIVER", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        if not student.get("final_chosen_career_goal"):
            return {
                "title": "Stage 5: DELIVER",
                "prompt": "⚠️ *Cannot advance to Stage 5: DELIVER yet!*\n\nPlease finalize your career goal in **Stage 3: DECIDE** first.",
                "options": [
                    {"label": "🎯 Move to Stage 3", "value": "advance_decide"},
                    {"label": "🔙 Back to Main Menu", "value": "menu"},
                ],
            }

        try:
            advance_to_deliver(student["name"], student.get("access_token"))
            prompt = (
                f"🏆 *Welcome to Stage 5: DELIVER!*\n\n"
                f"Congratulations, **{student.get('student_name')}**! You have reached the **DELIVER & Flywheel** stage for:\n"
                f"🎯 **{student.get('final_chosen_career_goal')}**\n\n"
                f"Log your benchmark exam accomplishments and mentor junior cohorts to pay it forward!"
            )
        except Exception as e:
            prompt = f"⚠️ Could not advance to Stage 5: {e}"

        return {
            "title": "Stage 5: DELIVER",
            "prompt": prompt,
            "sso_url": webapp_url,
            "options": [
                {"label": "🏆 Accomplishments", "desc": "View Stage 5 milestones", "value": "certificates"},
                {"label": "🔄 Back to Stage 4", "desc": "Return to Stage 4: DEVELOP", "value": "step_back_develop"},
                {"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }



    # --- 7d. Stage 5 Accomplishments & Flywheel (DELIVER View) ---
    elif action_id == "certificates":
        if not student:
            return {"title": "Stage 5: DELIVER", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        eff_stage = get_effective_5ds_stage(student)
        stage_label = STAGE_BADGES.get(eff_stage, eff_stage)
        accomplishments = frappe.get_all(
            "EGS Accomplishment",
            filters={"student_reference": student["name"]},
            fields=["accomplishment_title", "date_achieved", "category"],
            order_by="date_achieved desc",
            limit=5,
        )
        if accomplishments:
            acc_lines = "\n".join(
                [f"  🏅 {a.get('accomplishment_title')} ({a.get('category') or 'Milestone'})" for a in accomplishments]
            )
        else:
            acc_lines = "  _(No accomplishments logged yet — add yours in the WebApp!)_"

        prompt = (
            f"🏆 *Stage 5: DELIVER — Accomplishments & Flywheel*\n"
            f"🏷️ *Current Stage:* {stage_label}\n\n"
            f"• *Target Pathway:* **{student.get('final_chosen_career_goal') or 'Not set'}**\n\n"
            f"*Logged Accomplishments:*\n{acc_lines}\n\n"
            f"🔄 *Flywheel Effect:* Help guide junior batches entering Stages 1–3."
        )
        return {
            "title": "Stage 5: DELIVER",
            "prompt": prompt,
            "sso_url": webapp_url,
            "options": [
                {"label": "🔄 Back to Stage 4", "desc": "Step back to DEVELOP stage", "value": "step_back_develop"},
                {"label": "📱 Log in WebApp", "value": "open_webapp", "url": webapp_url},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    # --- 7e. Return from Stage 5 (DELIVER) to Stage 4 (DEVELOP) ---
    elif action_id in ("step_back_develop", "confirm_step_back_develop"):
        if not student:
            return {"title": "Return to DEVELOP", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        if action_id == "confirm_step_back_develop":
            try:
                step_back_stage(student["name"], student.get("access_token"), "DEVELOP/PREPARE")
            except Exception as e:
                return {
                    "title": "Return to DEVELOP",
                    "prompt": f"⚠️ Could not return to Stage 4: {e}",
                    "options": [{"label": "🔙 Back to Main Menu", "value": "menu"}],
                }

            return {
                "title": "Returned to Stage 4",
                "prompt": (
                    f"🔄 *Returned to Stage 4: DEVELOP / PREPARE*\n\n"
                    f"Your active stage is now **Stage 4: DEVELOP / PREPARE**. Continue your mentoring, milestones, and preparation."
                ),
                "sso_url": webapp_url,
                "options": [
                    {"label": "🤝 View Mentorship", "desc": "Stage 4 mentor & action plan", "value": "mentorship"},
                    {"label": "🔄 Back to Stage 3", "desc": "Return further to DECIDE", "value": "step_back_decide"},
                    {"label": "📱 Open WebApp", "value": "open_webapp", "url": webapp_url},
                    {"label": "🔙 Back to Main Menu", "value": "menu"},
                ],
            }

        return {
            "title": "Return to Stage 4",
            "prompt": (
                f"🔄 *Return to Stage 4: DEVELOP?*\n\n"
                f"Stepping back from **Stage 5: DELIVER** to **Stage 4: DEVELOP / PREPARE** will clear Stage 5 accomplishment records.\n\n"
                f"Tap confirm below to proceed:"
            ),
            "options": [
                {"label": "✅ Yes, Back to 4", "desc": "Confirm return to Stage 4: DEVELOP", "value": "confirm_step_back_develop"},
                {"label": "❌ Cancel", "desc": "Stay in Stage 5: DELIVER", "value": "certificates"},
                {"label": "🔙 Back to Main Menu", "value": "menu"},
            ],
        }

    # --- 8. Coordinator Help (Manual Escalation) ---
    elif action_id == "coordinator_help":
        if not student:
            return {"title": "Coordinator Help", "prompt": "⚠️ Student record required.", "options": [{"label": "🔙 Back", "value": "menu"}]}

        ticket_name = "TKT-LOGGED"
        try:
            ticket = frappe.get_doc({
                "doctype": "EGS Escalation Ticket",
                "student_reference": student["name"],
                "escalation_route": "Stuck",
                "status": "Open",
                "resolution_notes": f"Manual student support request raised via Telegram Bot by {student['student_name']} ({student['name']}).",
            })
            ticket.insert(ignore_permissions=True)
            frappe.db.commit()
            ticket_name = ticket.name
        except Exception:
            pass

        prompt = (
            f"🆘 *Support Request Logged*\n\n"
            f"🎫 *Ticket ID:* `{ticket_name}`\n"
            f"🏫 *Institution:* {student.get('university_college') or 'Institution Lead'}\n\n"
            f"Your cohort captain and designated teacher-mentor have been flagged. They will reach out to you directly."
        )
        return {
            "title": "Coordinator Support",
            "prompt": prompt,
            "options": [{"label": "🔙 Back to Main Menu", "value": "menu"}],
        }

    # Fallback
    return {
        "title": "Student Service",
        "prompt": f"ℹ️ Service details for `{action_id}`.",
        "options": [{"label": "🔙 Back to Main Menu", "value": "menu"}],
    }
