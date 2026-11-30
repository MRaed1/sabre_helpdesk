import struct
import time
import requests
import frappe
from frappe.utils import add_days, now_datetime


def _read_wav_talk_seconds(url):
    """Read only the first 64 bytes of the 3CX WAV file to compute exact talk duration."""
    with requests.get(url, stream=True, timeout=10) as resp:
        if resp.status_code == 429:
            return "RATE_LIMITED"
        if resp.status_code != 200:
            return None

        total_size = int(resp.headers.get("Content-Length") or 0)
        raw = next(resp.iter_content(64), b"")

        if len(raw) >= 32 and raw[:4] == b"RIFF":
            byte_rate = struct.unpack("<I", raw[28:32])[0]
        else:
            byte_rate = 16000

        if byte_rate > 0 and total_size > 44:
            return int(round((total_size - 44) / byte_rate))
    return None


def fetch_single_call_duration(call_log_name):
    """Background job: runs AFTER Call Log is committed so webhooks never block or fail."""
    call = frappe.db.get_value(
        "Call Log",
        call_log_name,
        ["status", "duration", "custom_recording_url", "custom_talk_duration"],
        as_dict=True,
    )
    if not call or call.status != "Completed" or not call.custom_recording_url or call.custom_talk_duration is not None:
        return

    try:
        talk_sec = _read_wav_talk_seconds(call.custom_recording_url)
        if isinstance(talk_sec, int):
            total_dur = int(round(float(call.duration or 0)))
            ring_sec = max(0, total_dur - talk_sec)
            frappe.db.set_value(
                "Call Log",
                call_log_name,
                {
                    "custom_talk_duration": talk_sec,
                    "custom_ring_duration": ring_sec,
                },
                update_modified=False,
            )
            frappe.db.commit()
    except Exception as e:
        frappe.log_error(title=f"3CX Duration Calc Error ({call_log_name})", message=str(e))


def enqueue_call_duration(doc, method=None):
    """Hooked to Call Log after_insert; schedules instant background calculation."""
    if doc.status == "Completed" and doc.custom_recording_url and doc.custom_talk_duration is None:
        frappe.enqueue(
            "sabre_helpdesk.call_duration.fetch_single_call_duration",
            call_log_name=doc.name,
            queue="short",
            enqueue_after_commit=True,
        )


def sync_missing_call_durations():
    """Cron safety net: fills any calls missed due to 3CX 429 rate limits or delays."""
    since = add_days(now_datetime(), -7)
    pending = frappe.db.sql(
    """
    SELECT name, duration, custom_recording_url
    FROM `tabCall Log`
    WHERE status = 'Completed'
      AND COALESCE(custom_recording_url, '') != ''
      AND custom_talk_duration IS NULL
      AND creation >= %s
    ORDER BY creation DESC
    LIMIT 10
    """,
    (since,),
    as_dict=True,
    )

    for call in pending:
        if not call.custom_recording_url:
            continue
        try:
            talk_sec = _read_wav_talk_seconds(call.custom_recording_url)
            if talk_sec == "RATE_LIMITED":
                break
            if isinstance(talk_sec, int):
                total_dur = int(round(float(call.duration or 0)))
                ring_sec = max(0, total_dur - talk_sec)
                frappe.db.set_value(
                    "Call Log",
                    call.name,
                    {
                        "custom_talk_duration": talk_sec,
                        "custom_ring_duration": ring_sec,
                    },
                    update_modified=False,
                )
                frappe.db.commit()
        except Exception as e:
            frappe.log_error(title=f"3CX Duration Sync Error ({call.name})", message=str(e))
        time.sleep(2)
