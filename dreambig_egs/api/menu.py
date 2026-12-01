# Copyright (c) 2026, Dream Big and contributors
# For license information, please see license.txt

import frappe
from frappe.utils import get_url
from dreambig_egs.api.utils import portal_api
from dreambig_egs.dreambig_egs.doctype.egs_student_participant.egs_student_participant import (
    STAGE_BADGES,
    get_effective_5ds_stage,
)


@frappe.whitelist(allow_guest=True)
@portal_api
def get_student_menu(for_user: str = None, channel: str = None) -> dict:
    """
    Returns the dynamically tailored menu for the student participant based on their
    active 5Ds stage (DREAM, DISCOVER, DECIDE, DEVELOP, DELIVER), event attendance,
    and Follow-Up Check-In status.

    :param for_user: Student email or student ID
    :param channel: Optional channel type ('whatsapp', 'telegram')
    """
    user_key = (for_user or "").strip()
    channel_key = (channel or "").strip().lower()

    # Unauthenticated / Guest state (Layer 1: Register in the room)
    if not user_key or user_key.lower() in ("guest", "none", "null", "undefined"):
        reg_url = f"{get_url()}/egs-student-participant/new"

        if channel_key in ("whatsapp", "wa"):
            welcome_msg = (
                "🎓 *Welcome to Dream Big Early Goal Setting (EGS)!*\n\n"
                "🌟 _No student should be left unguided and be left behind._\n\n"
                "Your mobile number is not registered with EGS. Please tap *📝 Register for EGS* below to join the first-year cohort:"
            )
            options = [
                {
                    "id": "register",
                    "label": "📝 Register for EGS",
                    "desc": "Join First-Year Cohort",
                    "action": "register",
                    "url": reg_url,
                }
            ]
        else:
            welcome_msg = (
                "🎓 *Welcome to Dream Big Early Goal Setting (EGS)!*\n\n"
                "🌟 _No student should be left unguided and be left behind._\n\n"
                "Please tap *📱 Share Contact to Login* below to link your student profile, "
                "or register if you are new:"
            )
            options = [
                {
                    "id": "share_contact",
                    "label": "📱 Share Contact to Login",
                    "desc": "1-Click Verify Mobile Number",
                    "action": "share_contact",
                    "request_contact": True,
                },
                {
                    "id": "register",
                    "label": "📝 Register for EGS",
                    "desc": "Join First-Year Cohort",
                    "action": "register",
                    "url": reg_url,
                },
            ]

        return {
            "authenticated": False,
            "welcome_message": welcome_msg,
            "options": options,
            "count": len(options),
        }

    # Locate student participant
    student = frappe.db.get_value(
        "EGS Student Participant",
        {"name": user_key},
        [
            "name",
            "student_name",
            "student_email",
            "phone_number",
            "current_5ds_stage",
            "event_status",
            "access_token",
            "city",
            "course",
            "university_college",
            "final_chosen_career_goal",
        ],
        as_dict=True,
    )
    if not student:
        student = frappe.db.get_value(
            "EGS Student Participant",
            {"student_email": user_key},
            [
                "name",
                "student_name",
                "student_email",
                "phone_number",
                "current_5ds_stage",
                "event_status",
                "access_token",
                "city",
                "course",
                "university_college",
                "final_chosen_career_goal",
            ],
            as_dict=True,
        )

    if not student:
        return {
            "authenticated": False,
            "welcome_message": "⚠️ Could not locate your student participant record. Please register or tap below to re-verify:",
            "options": [
                {
                    "id": "share_contact",
                    "label": "📱 Share Contact to Login",
                    "desc": "1-Click Verify Mobile Number",
                    "action": "share_contact",
                    "request_contact": True,
                }
            ],
            "count": 1,
        }

    event_status = student.get("event_status") or "Registered"
    token = student.get("access_token") or ""
    stu_id = student.get("name")
    student_name = student.get("student_name") or "Student"

    # Fetch student's shortlisted goals count
    saved_goals_count = frappe.db.count(
        "EGS Student Career Choice",
        {"parent": stu_id, "parenttype": "EGS Student Participant"}
    )

    # Use shared single source of truth matching the Web Portal
    stage = get_effective_5ds_stage(student, saved_goals_count)
    badge = STAGE_BADGES.get(stage, f"Stage: {stage}")

    welcome = (
        f"🎓 *Welcome, {student_name}!*\n"
        f"🆔 `{stu_id}` | 🏷️ *{badge}*\n\n"
        f"Select an option below to manage your Dream Big journey:"
    )

    options = []

    # RULE 1: If NOT Checked-In, ONLY Event Check-In is visible (along with WebApp & Logout)
    if event_status != "Checked-In":
        welcome = (
            f"🎓 *Welcome, {student_name}!*\n"
            f"🆔 `{stu_id}` | 🏷️ *{badge}*\n\n"
            f"📍 *Event Attendance Required*\n"
            f"You have registered for the Dream Big EGS Orientation. Please check in on the day of the event using the QR code at the venue to unlock Stage 1 (DREAM) & your Food Coupon."
        )
        options.append({
            "id": "event_checkin",
            "label": "🎟️ Event Check-In",
            "desc": "Check in using event QR / passcode",
            "action": "event_checkin",
        })
        options.append({
            "id": "open_webapp",
            "label": "📱 Open WebApp",
            "desc": "View Event Details & Registration",
            "action": "open_webapp",
            "url": f"{get_url()}/my-dream-big?id={stu_id}&key={token}",
        })
        options.append({
            "id": "logout",
            "label": "🚪 Logout",
            "desc": "Unlink this chat account",
            "action": "logout",
        })
        return {
            "authenticated": True,
            "student_id": stu_id,
            "student_name": student_name,
            "stage": stage,
            "event_status": event_status,
            "welcome_message": welcome,
            "options": options,
            "count": len(options),
        }

    # RULE 2: Stage 1: DREAM - On-the-spot selection of 5 career goals
    if stage == "DREAM":
        welcome = (
            f"🎓 *Welcome, {student_name}!*\n"
            f"🆔 `{stu_id}` | 🏷️ *{badge}*\n\n"
            f"🎉 *Checked in to Event!*\n"
            f"You have selected *{saved_goals_count}/5* Dream Big career goals.\n"
            f"Complete your on-the-spot selection of 5 goals to advance to Stage 2: DISCOVER."
        )
        options.append({
            "id": "select_5_goals",
            "label": "💭 Select 5 Goals",
            "desc": f"{saved_goals_count}/5 selected",
            "action": "select_5_goals",
        })
        options.append({
            "id": "student_profile",
            "label": "👤 Profile & Meal",
            "desc": "Registration info & food coupon",
            "action": "student_profile",
        })
        options.append({
            "id": "open_webapp",
            "label": "📱 Open WebApp",
            "desc": "Interactive 5Ds Dashboard",
            "action": "open_webapp",
            "url": f"{get_url()}/my-dream-big?id={stu_id}&key={token}",
        })
        options.append({
            "id": "logout",
            "label": "🚪 Logout",
            "desc": "Unlink this chat account",
            "action": "logout",
        })
        return {
            "authenticated": True,
            "student_id": stu_id,
            "student_name": student_name,
            "stage": "DREAM",
            "event_status": event_status,
            "welcome_message": welcome,
            "options": options,
            "count": len(options),
        }

    # RULE 3: Stage 2 to Stage 5
    if stage == "DISCOVER":
        options.append({
            "id": "view_shortlist",
            "label": "📋 View Shortlist",
            "desc": "Inspect top 5 choices",
            "action": "view_shortlist",
        })
        options.append({
            "id": "narrow_goals",
            "label": "🎯 Narrow 1-2 Goals",
            "desc": "Pick 1-2 front-runners & match mentor",
            "action": "narrow_goals",
        })
        options.append({
            "id": "peer_forums",
            "label": "🤝 Peer Forums",
            "desc": "Domain groups & study circles",
            "action": "peer_forums",
        })
        options.append({
            "id": "online_sessions",
            "label": "📡 Online Sessions",
            "desc": "APSWB Sunday sessions & links",
            "action": "online_sessions",
        })
        options.append({
            "id": "advance_decide",
            "label": "🎯 Move to Stage 3",
            "desc": "Finalize goal & advance to DECIDE",
            "action": "advance_decide",
        })
        options.append({
            "id": "revisit_stages",
            "label": "📚 Revisit Stages",
            "desc": "View Stage 1: DREAM (read-only)",
            "action": "revisit_stages",
        })
        options.append({
            "id": "followup_checkin",
            "label": "📋 Follow-Up Check",
            "desc": "Self-assessment & progress check",
            "action": "followup_checkin",
        })
    elif stage == "DECIDE":
        options.append({
            "id": "view_commitment",
            "label": "🎯 Chosen Career",
            "desc": "Inspect goal, vision & promise",
            "action": "view_commitment",
        })
        options.append({
            "id": "edit_vision_promise",
            "label": "✍️ Vision & Promise",
            "desc": "Update Vision & Promise to Self",
            "action": "edit_vision_promise",
        })
        options.append({
            "id": "advance_develop",
            "label": "🚀 Move to Stage 4",
            "desc": "Advance to Stage 4: DEVELOP",
            "action": "advance_develop",
        })
        options.append({
            "id": "revert_discover",
            "label": "🔄 Back to Stage 2",
            "desc": "Re-evaluate goal in DISCOVER",
            "action": "revert_discover",
        })
        options.append({
            "id": "revisit_stages",
            "label": "📚 Revisit Stages",
            "desc": "View previous stages (no stage change)",
            "action": "revisit_stages",
        })
        options.append({
            "id": "monthly_self_eval",
            "label": "📝 Monthly Self-Eval",
            "desc": "5-question Success Framework test",
            "action": "monthly_self_eval",
        })
    elif stage in ("DEVELOP", "DEVELOP/PREPARE"):
        options.append({
            "id": "mentorship",
            "label": "🤝 Mentorship",
            "desc": "Domain DB coordinator & mentor match",
            "action": "mentorship",
        })
        options.append({
            "id": "advance_deliver",
            "label": "🚀 Move to Stage 5",
            "desc": "Advance to Stage 5: DELIVER",
            "action": "advance_deliver",
        })
        options.append({
            "id": "step_back_decide",
            "label": "🔄 Back to Stage 3",
            "desc": "Revise goal back in DECIDE",
            "action": "step_back_decide",
        })
        options.append({
            "id": "revisit_stages",
            "label": "📚 Revisit Stages",
            "desc": "View previous stages (no stage change)",
            "action": "revisit_stages",
        })
        options.append({
            "id": "followup_checkin",
            "label": "📋 Follow-Up Check",
            "desc": "Quarterly progress check",
            "action": "followup_checkin",
        })
    elif stage == "DELIVER":
        options.append({
            "id": "certificates",
            "label": "🏆 Accomplishments",
            "desc": "Exam success & flywheel mentoring",
            "action": "certificates",
        })
        options.append({
            "id": "step_back_develop",
            "label": "🔄 Back to Stage 4",
            "desc": "Return to Stage 4: DEVELOP",
            "action": "step_back_develop",
        })
        options.append({
            "id": "revisit_stages",
            "label": "📚 Revisit Stages",
            "desc": "View previous stages (no stage change)",
            "action": "revisit_stages",
        })
        options.append({
            "id": "followup_checkin",
            "label": "📋 Follow-Up Check",
            "desc": "Alumni giving back log",
            "action": "followup_checkin",
        })

    # Universal Options
    options.append({
        "id": "student_profile",
        "label": "👤 Student Profile",
        "desc": "Academic & guardian info",
        "action": "student_profile",
    })
    options.append({
        "id": "coordinator_help",
        "label": "🆘 Teacher Help",
        "desc": "Raise ticket with institution anchor",
        "action": "coordinator_help",
    })
    options.append({
        "id": "open_webapp",
        "label": "📱 Open WebApp",
        "desc": "Interactive PWA Dashboard",
        "action": "open_webapp",
        "url": f"{get_url()}/my-dream-big?id={stu_id}&key={token}",
    })
    options.append({
        "id": "logout",
        "label": "🚪 Logout",
        "desc": "Unlink this chat account",
        "action": "logout",
    })

    return {
        "authenticated": True,
        "student_id": stu_id,
        "student_name": student_name,
        "stage": stage,
        "event_status": event_status,
        "welcome_message": welcome,
        "options": options,
        "count": len(options),
    }
