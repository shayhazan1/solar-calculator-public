# app13.py
# מחשבון פרויקט סולארי למערכות ביתיות – עם Supabase, מנויים, ודו"ח PDF

import os
import io
import base64
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple, Dict, Any, List

from pathlib import Path

import streamlit as st
import pandas as pd
import matplotlib.pyplot as plt
from weasyprint import HTML

from supabase import create_client, Client
from zoneinfo import ZoneInfo
from dotenv import load_dotenv

# ==========================
# הגדרות בסיסיות לאפליקציה
# ==========================

st.set_page_config(
    page_title="☀️ מחשבון פרויקט סולארי – מערכות ביתיות",
    page_icon="☀️",
    layout="wide",
)

# RTL ל־Streamlit
st.markdown(
    """
    <style>
      .stApp { direction: rtl; text-align: right; }
      h1, h2, h3, h4, h5, h6, p, label { text-align: right !important; }
      .stTextInput label, .stNumberInput label, .stSelectbox label,
      .stFileUploader label {
        text-align: right !important; display: block;
      }
      table { direction: rtl; text-align: right; }
    </style>
    """,
    unsafe_allow_html=True,
)

# ==========================
# טעינת .env
# ==========================
env_path = Path(__file__).with_name(".env")
load_dotenv(dotenv_path=env_path, override=False)


def _secret_get(key: str, default=None):
    """גישה בטוחה ל־st.secrets (אם קיים)."""
    try:
        return st.secrets.get(key, default)  # type: ignore[attr-defined]
    except Exception:
        return default


SUPABASE_URL = (
    os.getenv("SUPABASE_URL")
    or _secret_get("SUPABASE_URL")
    or os.getenv("SUPABASE_URI")
)
SUPABASE_KEY = os.getenv("SUPABASE_ANON_KEY") or _secret_get("SUPABASE_ANON_KEY")
BUCKET_LOGOS = os.getenv("BUCKET_LOGOS") or _secret_get("BUCKET_LOGOS") or "logos"

if not SUPABASE_URL or not SUPABASE_KEY:
    st.warning(
        "⚠️ לא הוגדרו מפתחות Supabase (SUPABASE_URL, SUPABASE_ANON_KEY). "
        "ודא/י שקובץ .env או secrets.toml מוגדרים כראוי."
    )

# ==========================
# Supabase client יחיד
# ==========================

_SB: Optional[Client] = None


def _attach_session_tokens(c: Client):
    """מצמיד access token של המשתמש הנוכחי ל־postgrest / storage לצורך RLS."""
    sess = st.session_state.get("session")
    if not sess:
        return

    access = getattr(sess, "access_token", None) or (
        sess.get("access_token") if isinstance(sess, dict) else None
    )
    refresh = getattr(sess, "refresh_token", None) or (
        sess.get("refresh_token") if isinstance(sess, dict) else None
    )

    if not access:
        return

    try:
        c.postgrest.auth(access)
    except Exception:
        pass

    try:
        c.storage.auth(access)
    except Exception:
        pass

    try:
        c.auth.set_session(access, refresh)  # type: ignore
    except Exception:
        pass


def sb_client() -> Optional[Client]:
    global _SB
    if not SUPABASE_URL or not SUPABASE_KEY:
        return None
    if _SB is None:
        _SB = create_client(SUPABASE_URL, SUPABASE_KEY)
    try:
        _attach_session_tokens(_SB)
    except Exception:
        pass
    return _SB


# ==========================
# AUTH & פרופילים
# ==========================

def sign_up(email: str, password: str):
    sb = sb_client()
    if not sb:
        return None, "אין חיבור ל־Supabase"
    try:
        res = sb.auth.sign_up({"email": email, "password": password})
        return res.user, None
    except Exception as e:
        return None, str(e)


def sign_in(email: str, password: str):
    sb = sb_client()
    if not sb:
        return None, "אין חיבור ל־Supabase"
    try:
        res = sb.auth.sign_in_with_password({"email": email, "password": password})
        return res.session, None
    except Exception as e:
        return None, str(e)


def sign_out():
    sb = sb_client()
    if not sb:
        return
    try:
        sb.auth.sign_out()
    except Exception:
        pass


def get_profile(user_id: str) -> Dict[str, Any]:
    sb = sb_client()
    if not sb:
        return {}
    try:
        res = (
            sb.table("profiles")
            .select(
                "id,email,role,subscription_status,is_admin,"
                "logo_url,company_name,contact_phone,contact_email,created_at"
            )
            .eq("id", user_id)
            .maybe_single()
            .execute()
        )
        return res.data or {}
    except Exception:
        return {}


def upsert_profile(uid: str, email: str) -> None:
    sb = sb_client()
    if not sb:
        return
    try:
        sb.table("profiles").upsert({"id": uid, "email": email}).execute()
    except Exception:
        pass


def ensure_profile(session) -> Dict[str, Any]:
    """מבטיח קיום רשומת פרופיל למשתמש המחובר."""
    try:
        if not session or not getattr(session, "user", None):
            return {}
        uid = session.user.id
        email = getattr(session.user, "email", None)
        prof = get_profile(uid)
        if not prof and email:
            upsert_profile(uid, email)
            prof = get_profile(uid)
        return prof or {}
    except Exception:
        return {}


# ==========================
# Pricing & מנויים
# ==========================

def get_pricing() -> Dict[str, float]:
    sb = sb_client()
    if not sb:
        return {"free": 0, "pro": 49, "pro_logo": 69}
    try:
        rows = sb.table("pricing").select("plan, monthly_ils").execute().data or []
    except Exception:
        rows = []
    out: Dict[str, float] = {}
    for r in rows:
        if isinstance(r, dict):
            out[r.get("plan")] = float(r.get("monthly_ils", 0))
    out.setdefault("free", 0)
    out.setdefault("pro", 49)
    out.setdefault("pro_logo", 69)
    return out


def update_pricing(new_values: Dict[str, float]):
    sb = sb_client()
    if not sb:
        return
    for plan, price in new_values.items():
        try:
            sb.table("pricing").upsert(
                {"plan": plan, "monthly_ils": price}
            ).execute()
        except Exception:
            pass


# ==========================
# הגבלת חישובים + לוג חישובים
# ==========================

def today_calc_count(user_id: str) -> int:
    """כמות חישובים מאז חצות (זמן ישראל)."""
    sb = sb_client()
    if not sb or not user_id:
        return 0
    try:
        now_local = datetime.now(ZoneInfo("Asia/Jerusalem"))
        start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        since_iso = (
            start_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        )
    except Exception:
        since_iso = (datetime.utcnow() - timedelta(days=1)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    try:
        res = (
            sb.table("calculations")
            .select("id", count="exact")
            .eq("user_id", user_id)
            .gte("created_at", since_iso)
            .execute()
        )
        return int(res.count or 0)
    except Exception:
        return 0


def can_calc(profile: Dict[str, Any]) -> Tuple[bool, str]:
    role = (profile or {}).get("role", "free")
    status = (profile or {}).get("subscription_status", "inactive")
    user_obj = st.session_state.get("user")
    user_id = (profile or {}).get("id") or (
        getattr(user_obj, "id", None) if user_obj else None
    )

    if role == "free":
        if not user_id:
            return False, "יש להתחבר כדי לבצע חישוב."
        cnt = today_calc_count(user_id)
        if cnt >= 3:
            return False, "הגעת למכסה של 3 חישובים היום. שדרג/י לתוכנית בתשלום כדי להמשיך."
        return True, ""

    if role in ("pro", "pro_logo"):
        if status != "active":
            return False, "נדרש מנוי פעיל (subscription_status='active')."
        return True, ""

    return True, ""


def log_calc(
    user_id: str,
    input_payload: Dict[str, Any],
    outputs: Dict[str, Any],
    pdf_bytes: Optional[bytes],
):
    sb = sb_client()
    if not sb:
        return
    row: Dict[str, Any] = {
        "user_id": user_id,
        "inputs": input_payload,
        "outputs": outputs,
    }
    if pdf_bytes:
        filename = f"reports/{user_id}/{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.pdf"
        try:
            sb.storage.from_("reports").upload(
                filename, pdf_bytes, {"content-type": "application/pdf"}
            )
            url = sb.storage.from_("reports").get_public_url(filename)
            row["report_url"] = url
        except Exception:
            pass
    try:
        sb.table("calculations").insert(row).execute()
    except Exception:
        pass


def user_history(user_id: str) -> List[Dict[str, Any]]:
    sb = sb_client()
    if not sb:
        return []
    cutoff = (datetime.utcnow() - timedelta(days=14)).isoformat()
    try:
        res = (
            sb.table("calculations")
            .select("id, created_at, outputs, report_url")
            .eq("user_id", user_id)
            .gte("created_at", cutoff)
            .order("created_at", desc=True)
            .limit(100)
            .execute()
        )
        return res.data or []
    except Exception:
        return []


# ==========================
# לוגו חברה
# ==========================

def company_logo_html() -> str:
    url = os.getenv("DEFAULT_LOGO_URL") or _secret_get("DEFAULT_LOGO_URL")
    if url:
        return f"<div><img src='{url}' style='width:200px;'></div>"
    try:
        p = Path(__file__).with_name("company_logo.png")
        if p.exists():
            with open(p, "rb") as f:
                b64 = base64.b64encode(f.read()).decode()
            return f"<div><img src='data:image/png;base64,{b64}' style='width:200px;'></div>"
    except Exception:
        pass
    return ""


def save_logo(user_id: str, file_bytes: bytes, filename: str) -> Optional[str]:
    sb = sb_client()
    if not sb:
        return None
    try:
        key = f"{user_id}/{filename}"
        sb.storage.from_(BUCKET_LOGOS).upload(
            key, file_bytes, {"content-type": "image/png"}
        )
        return sb.storage.from_(BUCKET_LOGOS).get_public_url(key)
    except Exception:
        return None


def get_logo_url(user_id: str) -> Optional[str]:
    sb = sb_client()
    if not sb:
        return None
    try:
        row = (
            sb.table("profiles")
            .select("logo_url")
            .eq("id", user_id)
            .maybe_single()
            .execute()
        )
        return (row.data or {}).get("logo_url") if row and row.data else None
    except Exception:
        return None


# ==========================
# פונקציות פיננסיות / עזר
# ==========================

def format_number(x: Any) -> str:
    try:
        return f"{int(round(float(x), 0)):,}"
    except Exception:
        return str(x)


def fig_to_base64(fig) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    buf.seek(0)
    encoded = base64.b64encode(buf.read()).decode()
    plt.close(fig)
    return f"data:image/png;base64,{encoded}"


def export_pdf_from_html(html_content: str) -> io.BytesIO:
    pdf_buffer = io.BytesIO()
    HTML(string=html_content, base_url=".").write_pdf(pdf_buffer)
    pdf_buffer.seek(0)
    return pdf_buffer


# CSS ל־PDF – עם מניעת שבירת טבלאות
PDF_HTML_STYLE = """
<style>
body { font-family: Arial; direction: rtl; text-align: right; }
table {
  border-collapse: collapse;
  width: 100%;
  table-layout: fixed;
  border: 1px solid #2E86AB;
  page-break-inside: avoid;
  break-inside: avoid;
}
thead, tbody, tfoot, tr, th, td {
  page-break-inside: avoid;
  break-inside: avoid;
}
thead { display: table-header-group; }
tfoot { display: table-footer-group; }
th, td {
  border: 1px solid #2E86AB;
  padding: 4px;
  text-align: center;
  white-space: normal;
  min-width: 70px;
}
tr { page-break-after: auto; }
.summary-box {
  border: 1px solid #2E86AB;
  padding: 8px;
  margin-top: 10px;
  border-radius: 6px;
  page-break-inside: avoid;
  break-inside: avoid;
}
.section-block {
  page-break-inside: avoid;
  break-inside: avoid;
}
.section-title {
  background-color: #2E86AB;
  color: white;
  padding: 6px;
  font-size: 16px;
  margin-top: 15px;
  page-break-inside: avoid;
}
</style>
"""


# ==========================
# ממשק: Auth
# ==========================

def auth_panel():
    st.sidebar.header("🔑 כניסה / הרשמה")

    if "session" not in st.session_state:
        st.session_state.session = None
        st.session_state.user = None
        st.session_state.profile = None

    tab_login, tab_signup = st.sidebar.tabs(["כניסה", "הרשמה"])

    with tab_login:
        email = st.text_input("אימייל", key="login_email")
        password = st.text_input("סיסמה", type="password", key="login_password")
        if st.button("כניסה"):
            session, err = sign_in(email, password)
            if err:
                st.error(err)
            elif session:
                st.session_state.session = session
                st.session_state.user = session.user
                st.session_state.profile = ensure_profile(session)
                st.success("התחברת בהצלחה ✅")
                st.rerun()

    with tab_signup:
        email_s = st.text_input("אימייל להרשמה", key="signup_email")
        password_s = st.text_input("בחר/י סיסמה", type="password", key="signup_password")
        if st.button("הרשמה", key="signup_btn"):
            if not email_s or not password_s:
                st.warning("נא למלא אימייל וסיסמה.")
            else:
                user, err = sign_up(email_s, password_s)
                if err:
                    st.error(f"שגיאת הרשמה: {err}")
                else:
                    session2, _ = sign_in(email_s, password_s)
                    if session2:
                        st.session_state.session = session2
                        st.session_state.user = session2.user
                        st.session_state.profile = ensure_profile(session2)
                        st.success("נרשמת והתחברת בהצלחה ✅")
                        st.rerun()
                    else:
                        st.success(
                            "נרשמת בהצלחה ✅. אם נדרש אימות מייל – בדוק/י את הדוא\"ל ולאחר מכן התחבר/י."
                        )

    if st.session_state.session:
        prof = st.session_state.profile or {}
        st.sidebar.markdown(
            f"""
            **משתמש:** {st.session_state.user.email}<br>
            **תוכנית:** {prof.get('role', 'free')} ({prof.get('subscription_status', 'inactive')})
            """,
            unsafe_allow_html=True,
        )
        if st.sidebar.button("התנתקות"):
            sign_out()
            st.session_state.clear()
            st.rerun()


def pricing_box():
    prices = get_pricing()
    st.sidebar.header("💳 תוכניות וחבילות")
    st.sidebar.info(
        "חינמי: 0 ₪/חודש – עד 3 חישובים ביום\n\n"
        f"Pro: {prices.get('pro', 49)} ₪/חודש – ללא הגבלה\n\n"
        f"Pro+Logo: {prices.get('pro_logo', 69)} ₪/חודש – ללא הגבלה + לוגו אישי בדו\"ח"
    )


def logo_uploader_if_allowed():
    prof = st.session_state.get("profile") or {}
    if prof.get("role") != "pro_logo" or prof.get("subscription_status") != "active":
        return

    st.subheader("🏢 לוגו ופרטי חברה (Pro+Logo)")

    company_name = st.text_input(
        "שם החברה שיופיע בדו\"ח",
        value=prof.get("company_name", "") or "",
    )
    contact_phone = st.text_input(
        "טלפון ליצירת קשר",
        value=prof.get("contact_phone", "") or "",
    )
    contact_email = st.text_input(
        "אימייל ליצירת קשר",
        value=prof.get("contact_email", "") or "",
    )

    file = st.file_uploader(
        "לוגו החברה (PNG/JPG)", type=["png", "jpg", "jpeg"]
    )

    if st.button("💾 שמור הגדרות החברה והלוגו"):
        sb = sb_client()
        if not sb:
            st.error("אין חיבור ל־Supabase")
            return

        updates: Dict[str, Any] = {
            "company_name": company_name,
            "contact_phone": contact_phone,
            "contact_email": contact_email,
        }

        if file is not None:
            content = file.read()
            url = save_logo(
                prof["id"], content, f"logo_{int(datetime.utcnow().timestamp())}.png"
            )
            if url:
                updates["logo_url"] = url

        try:
            sb.table("profiles").update(updates).eq("id", prof["id"]).execute()
            st.session_state.profile = get_profile(prof["id"])
            st.success("ההגדרות נשמרו בהצלחה ✅")
        except Exception as e:
            st.error(f"שגיאה בשמירת ההגדרות: {e}")


# ==========================
# מחשבון – UI וחישוב
# ==========================

def calculator_ui():
    st.markdown("<h1>☀️ מחשבון פרויקט סולארי</h1>", unsafe_allow_html=True)

    # פרטי לקוח
    st.subheader("📝 פרטי הלקוח")
    client_name = st.text_input("שם הלקוח")
    client_address = st.text_input("כתובת")
    client_phone = st.text_input("טלפון")

    # מערכת
    st.subheader("🔌 נתוני מערכת סולארית")
    system_kw = st.number_input("גודל המערכת (KW DC)", min_value=0.0, step=0.1)
    cost_per_kw = st.number_input("עלות הקמה ל-KW (₪)", value=0)
    annual_hours = st.number_input("שעות שמש שנתיות", value=0)
    yield_drop_percent = st.number_input("פחת תפוקה שנתי (%)", value=0.0, format="%.2f")

    # השקעה נוספת
    st.subheader("💸 השקעות / עלויות נוספות")
    fee_pv = st.number_input("אגרת PV", value=0)
    fee_connection = st.number_input("אגרת הגדלת חיבור", value=0)
    fee_infra = st.number_input("הגדלת חיבור תשתיות", value=0)
    fee_misc = st.number_input("בלתי צפוי / שונות", value=0)

    total_system_cost = system_kw * cost_per_kw
    extra_costs = fee_pv + fee_connection + fee_infra + fee_misc
    full_cost = total_system_cost + extra_costs
    st.markdown(
        f"<h4 style='color:#2E86AB;'>💰 סך עלות פרויקט: {format_number(full_cost)} ₪</h4>",
        unsafe_allow_html=True,
    )

    equity = st.number_input("הון עצמי (₪)", value=0)
    loan_amount = full_cost - equity
    st.markdown(
        f"<h5 style='color:#C0392B;'>💵 הלוואה דרושה: {format_number(loan_amount)} ₪</h5>",
        unsafe_allow_html=True,
    )

    loan_years = st.number_input("תקופת הלוואה (שנים)", value=0)
    loan_rate_percent = st.number_input("ריבית הלוואה (% לשנה)", value=0.0, format="%.2f")
    inflation_percent = st.number_input("אינפלציה שנתית (% בשנה)", value=0.0, format="%.2f")

    st.subheader("🛠️ הוצאות שנתיות")
    insurance_percent = st.number_input(
        "ביטוח שנתי (% מעלות ההקמה)", value=0.0, format="%.2f"
    )
    maintenance = st.number_input("תחזוקה לקילו-וואט (₪ לשנה)", value=0)

    # רמת פירוט לטבלת הפירוט
    st.subheader("📆 רמת פירוט הדו\"ח")
    view_mode = st.radio(
        "בחר רמת פירוט להצגת הטבלה:",
        ["שנים נבחרות", "פריסה מלאה"],
    )

    if st.button("💡 חשב / הפק דו\"ח"):
        prof = st.session_state.get("profile") or {}
        allowed, reason = can_calc(prof)
        if not allowed:
            st.error(reason)
            return

        # חישוב
        loan_rate = loan_rate_percent / 100
        inflation = inflation_percent / 100
        yield_drop = yield_drop_percent / 100
        insurance_amount = insurance_percent / 100 * total_system_cost
        maintenance_amount = maintenance * system_kw
        tariff_regular = 0.48
        tariff_indexed = 0.387

        if loan_amount > 0 and loan_years > 0 and loan_rate > 0:
            annual_loan_payment = (
                loan_amount
                * (loan_rate * (1 + loan_rate) ** loan_years)
                / ((1 + loan_rate) ** loan_years - 1)
            )
        else:
            annual_loan_payment = 0

        years = list(range(1, 26))
        years_count = len(years)

        gross_yields = [
            system_kw * annual_hours * ((1 - yield_drop) ** (year - 1))
            for year in years
        ]

        incomes_regular = [tariff_regular * gy for gy in gross_yields]
        incomes_gradual = [
            (0.6 * gy if year <= 5 else 0.39 * gy)
            for year, gy in zip(years, gross_yields)
        ]
        incomes_indexed = [
            tariff_indexed * ((1 + inflation) ** (year - 1)) * gy
            for year, gy in zip(years, gross_yields)
        ]

        net_regular = [
            inc - insurance_amount - maintenance_amount for inc in incomes_regular
        ]
        net_gradual = [
            inc - insurance_amount - maintenance_amount for inc in incomes_gradual
        ]
        net_indexed = [
            inc - insurance_amount - maintenance_amount for inc in incomes_indexed
        ]

        cashflow_regular: List[float] = []
        cashflow_gradual: List[float] = []
        cashflow_indexed: List[float] = []
        moneys: List[float] = []

        cum_r = cum_g = cum_i = 0.0
        for yr in range(25):
            m_payment = annual_loan_payment if yr < loan_years else 0
            moneys.append(m_payment)
            n_r = net_regular[yr] - m_payment
            n_g = net_gradual[yr] - m_payment
            n_i = net_indexed[yr] - m_payment
            cum_r += n_r
            cum_g += n_g
            cum_i += n_i
            cashflow_regular.append(cum_r)
            cashflow_gradual.append(cum_g)
            cashflow_indexed.append(cum_i)

        # טבלת פירוט מספרית
        detail_df_numeric = pd.DataFrame(
            {
                "שנה": years,
                "הכנסה צמוד מדד": incomes_indexed,
                "הכנסה מדורג": incomes_gradual,
                "הכנסה רגיל": incomes_regular,
                "תחזוקה": [maintenance_amount] * 25,
                "ביטוח": [insurance_amount] * 25,
                "מימון": moneys,
            }
        )

        totals_numeric = detail_df_numeric.drop(columns=["שנה"]).sum()
        totals_row = pd.DataFrame(
            [["סה\"כ"] + totals_numeric.tolist()],
            columns=detail_df_numeric.columns,
        )
        detail_df_numeric = pd.concat(
            [detail_df_numeric, totals_row], ignore_index=True
        )

        if view_mode == "שנים נבחרות":
            display_years = list(range(1, int(loan_years) + 1))
            for y in [10, 15, 20, 25]:
                if y > loan_years:
                    display_years.append(y)
        else:
            display_years = years

        mask = detail_df_numeric["שנה"].isin(display_years) | (
            detail_df_numeric["שנה"] == 'סה"כ'
        )
        detail_df_numeric_short = detail_df_numeric[mask].copy()

        detail_df_display = detail_df_numeric_short.copy()
        for col in detail_df_display.columns:
            if col != "שנה":
                detail_df_display[col] = detail_df_display[col].apply(format_number)

        st.subheader("📋 טבלת פירוט שנתית")
        st.dataframe(detail_df_display, use_container_width=True)

        # טבלת סיכום + תשואה שנתית ממוצעת
        total_income_regular = sum(incomes_regular)
        total_income_gradual = sum(incomes_gradual)
        total_income_indexed = sum(incomes_indexed)
        total_energy = sum(gross_yields)

        if total_energy > 0:
            avg_tariff_regular = total_income_regular / total_energy
            avg_tariff_gradual = total_income_gradual / total_energy
            avg_tariff_indexed = total_income_indexed / total_energy
        else:
            avg_tariff_regular = avg_tariff_gradual = avg_tariff_indexed = 0.0

        avg_free_annual_regular = (
            cashflow_regular[-1] / years_count if years_count else 0
        )
        avg_free_annual_gradual = (
            cashflow_gradual[-1] / years_count if years_count else 0
        )
        avg_free_annual_indexed = (
            cashflow_indexed[-1] / years_count if years_count else 0
        )

        if equity > 0:
            roe_regular = cashflow_regular[-1] / equity
            roe_gradual = cashflow_gradual[-1] / equity
            roe_indexed = cashflow_indexed[-1] / equity
        else:
            roe_regular = roe_gradual = roe_indexed = 0.0

        # תשואה שנתית ממוצעת: (1+תשואה מצטברת)^(1/25) - 1
        if equity > 0:
            annual_regular = (1 + roe_regular) ** (1 / years_count) - 1 if roe_regular > -1 else 0
            annual_gradual = (1 + roe_gradual) ** (1 / years_count) - 1 if roe_gradual > -1 else 0
            annual_indexed = (1 + roe_indexed) ** (1 / years_count) - 1 if roe_indexed > -1 else 0
        else:
            annual_regular = annual_gradual = annual_indexed = 0.0

        summary_df = pd.DataFrame(
            {
                "מסלול": ["רגיל", "מדורג", "צמוד מדד"],
                'תעריף ממוצע (₪/קוט"ש)': [
                    avg_tariff_regular,
                    avg_tariff_gradual,
                    avg_tariff_indexed,
                ],
                "הכנסה שנתית פנויה (ממוצע)": [
                    avg_free_annual_regular,
                    avg_free_annual_gradual,
                    avg_free_annual_indexed,
                ],
                "סה\"כ הכנסה ל-25 שנים": [
                    total_income_regular,
                    total_income_gradual,
                    total_income_indexed,
                ],
                "סה\"כ תזרים פנוי נטו ל-25 שנה": [
                    cashflow_regular[-1],
                    cashflow_gradual[-1],
                    cashflow_indexed[-1],
                ],
                "תשואה מצטברת על ההון העצמי": [
                    roe_regular,
                    roe_gradual,
                    roe_indexed,
                ],
                "תשואה שנתית ממוצעת": [
                    annual_regular,
                    annual_gradual,
                    annual_indexed,
                ],
            }
        )

        summary_df_display = summary_df.copy()
        summary_df_display['תעריף ממוצע (₪/קוט"ש)'] = summary_df_display[
            'תעריף ממוצע (₪/קוט"ש)'
        ].apply(lambda x: f"{x:.3f}")
        summary_df_display["תשואה מצטברת על ההון העצמי"] = summary_df_display[
            "תשואה מצטברת על ההון העצמי"
        ].apply(lambda x: f"{x*100:.1f}%" if isinstance(x, (int, float)) else x)
        summary_df_display["תשואה שנתית ממוצעת"] = summary_df_display[
            "תשואה שנתית ממוצעת"
        ].apply(lambda x: f"{x*100:.1f}%" if isinstance(x, (int, float)) else x)

        for col in [
            "הכנסה שנתית פנויה (ממוצע)",
            "סה\"כ הכנסה ל-25 שנים",
            "סה\"כ תזרים פנוי נטו ל-25 שנה",
        ]:
            summary_df_display[col] = summary_df_display[col].apply(format_number)

        st.subheader("📊 טבלת סיכום")
        st.table(summary_df_display)

        # טקסטים מילוליים
        regular_net = cashflow_regular[-1]
        gradual_net = cashflow_gradual[-1]
        indexed_net = cashflow_indexed[-1]

        regular_sentence_md = (
            f"במסלול הרגיל מתקבל תזרים נטו פנוי של כ- {format_number(regular_net)} ₪ "
            f"לאורך 25 שנים, בתעריף **קבוע** של 0.48 ₪ לקוט\"ש."
        )
        gradual_sentence_md = (
            f"במסלול המדורג מתקבל תזרים נטו של כ- {format_number(gradual_net)} ₪ "
            f"לאורך 25 שנים. ב-6 השנים הראשונות התעריף הוא 0.60 ₪ לקוט\"ש, "
            f"ובהמשך 0.39 ₪ לקוט\"ש, והתעריף הממוצע הכולל על פני כל התקופה הוא כ- {avg_tariff_gradual:.3f} ₪ לקוט\"ש."
        )
        indexed_sentence_md = (
            f"במסלול צמוד המדד מתקבל תזרים נטו של כ- {format_number(indexed_net)} ₪ "
            f"לאורך 25 שנים. מסלול זה מושפע מאינפלציה – ייתכנו בו תנודות, "
            f"ולא ניתן להבטיח את התעריף הצפוי על פי הנחת האינפלציה במועד החישוב. "
            f"מסלול זה שומר על ערכו הריאלי של הכסף. "
            f"התעריף ההתחלתי הוא {tariff_indexed:.3f} ₪ לקוט\"ש, "
            f"והתעריף הממוצע על פי הנחת האינפלציה הוא כ- {avg_tariff_indexed:.3f} ₪ לקוט\"ש."
        )

        tracks_info = [
            {
                "name": "המסלול הרגיל",
                "net": regular_net,
                "avg_tariff": avg_tariff_regular,
            },
            {
                "name": "המסלול המדורג",
                "net": gradual_net,
                "avg_tariff": avg_tariff_gradual,
            },
            {
                "name": "המסלול הצמוד למדד",
                "net": indexed_net,
                "avg_tariff": avg_tariff_indexed,
            },
        ]
        best_track = sorted(
            tracks_info, key=lambda t: (-t["net"], -t["avg_tariff"])
        )[0]

        recommended_text = (
            f"בבחינה פיננסית נטו, המסלול המומלץ הוא **{best_track['name']}**, "
            f"משום שהוא מציג תזרים פנוי נטו גבוה יותר ותעריף ממוצע גבוה יותר "
            f"ביחס למסלולים האחרים."
        )

        alt_text_md = ""
        if equity > 0 and best_track["net"] > 0 and years_count > 0:
            total_roe_best = best_track["net"] / equity
            approx_annual_best = (1 + total_roe_best) ** (1 / years_count) - 1
            alt_text_md = (
                f"תזרים נטו מצטבר של כ- {format_number(best_track['net'])} ₪ "
                f"על הון עצמי של כ- {format_number(equity)} ₪ משקף תשואה מצטברת של כ- {total_roe_best*100:.1f}%. "
                f"זה שקול בקירוב לתשואה שנתית ממוצעת של כ- {approx_annual_best*100:.1f}% לאורך {years_count} שנים, "
                f"בהשוואה לאלטרנטיבות סולידיות כגון פיקדון או אג\"ח."
            )

        st.markdown("### ✅ המלצת מסלול")
        st.markdown(recommended_text)

        st.markdown("#### פירוט המסלולים")
        bullets_md = (
            f"- {regular_sentence_md}\n\n"
            f"- {gradual_sentence_md}\n\n"
            f"- {indexed_sentence_md}"
        )
        st.markdown(bullets_md)

        if alt_text_md:
            st.markdown("#### השוואה לאלטרנטיבה סולידית")
            st.markdown(alt_text_md)

        # ניתוח רגישות לאינפלציה (מסלול צמוד מדד)
        scenarios: List[Dict[str, Any]] = []
        base_inflation = inflation
        inflations = [
            max(base_inflation - 0.005, 0),
            base_inflation,
            base_inflation + 0.005,
        ]
        labels = [
            "אינפלציה נמוכה (בסיס - 0.5%)",
            "אינפלציה בסיסית (כפי שנקבע בקלט)",
            "אינפלציה גבוהה (בסיס + 0.5%)",
        ]

        for lbl, inf_scn in zip(labels, inflations):
            incomes_idx_scn = [
                tariff_indexed * ((1 + inf_scn) ** (year - 1)) * gy
                for year, gy in zip(years, gross_yields)
            ]
            net_idx_scn = [
                inc - insurance_amount - maintenance_amount
                for inc in incomes_idx_scn
            ]
            cum = 0.0
            cash_idx_scn: List[float] = []
            for yr in range(25):
                m_payment = annual_loan_payment if yr < loan_years else 0
                n_i = net_idx_scn[yr] - m_payment
                cum += n_i
                cash_idx_scn.append(cum)

            total_inc_scn = sum(incomes_idx_scn)
            avg_tariff_scn = (
                total_inc_scn / total_energy if total_energy > 0 else 0
            )

            scenarios.append(
                {
                    "תרחיש": lbl,
                    "אינפלציה שנתית": f"{inf_scn*100:.2f}%",
                    "תעריף ממוצע (צמוד מדד)": avg_tariff_scn,
                    "סה\"כ תזרים נטו ל-25 שנה (צמוד מדד)": cash_idx_scn[-1],
                }
            )

        sensitivity_df = pd.DataFrame(scenarios)
        sens_display = sensitivity_df.copy()
        sens_display["תעריף ממוצע (צמוד מדד)"] = sens_display[
            "תעריף ממוצע (צמוד מדד)"
        ].apply(lambda x: f"{x:.3f}")
        sens_display["סה\"כ תזרים נטו ל-25 שנה (צמוד מדד)"] = sens_display[
            "סה\"כ תזרים נטו ל-25 שנה (צמוד מדד)"
        ].apply(format_number)

        st.subheader("🔍 ניתוח רגישות לאינפלציה (מסלול צמוד מדד)")
        st.table(sens_display)

        # גרפים למסך
        fig1, ax1 = plt.subplots()
        ax1.plot(years, cashflow_regular, label="ליגר")
        ax1.plot(years, cashflow_gradual, label="גרודמ")
        ax1.plot(years, cashflow_indexed, label="דדמ דומצ")
        ax1.set_xlabel("הנש")
        ax1.set_ylabel("רבטצמ םירזת (₪)")
        ax1.set_title("םילולסמ ןיב רבטצמ םירזת תאוושה")
        ax1.legend()
        st.pyplot(fig1)

        fig2, ax2 = plt.subplots()
        ax2.bar(years, incomes_regular, label="ליגר")
        ax2.bar(years, incomes_gradual, label="גרודמ", alpha=0.7)
        ax2.bar(years, incomes_indexed, label="דדמ דומצ", alpha=0.7)
        ax2.set_xlabel("הנש")
        ax2.set_ylabel("תיתנש הסנכה (₪)")
        ax2.set_title("םילולמ ןיב תיתנש הסנכה תאוושה")
        ax2.legend()
        st.pyplot(fig2)

        # לוגו בדו"ח
        logo_html = company_logo_html()
        if prof.get("role") == "pro_logo" and prof.get("subscription_status") == "active":
            ulogo = get_logo_url(prof.get("id"))
            if ulogo:
                logo_html = f"<div><img src='{ulogo}' style='width:200px;'></div>"

        # פרטי התקשרות ברירת מחדל + אפשרות override
        default_company_name = "המרכז הישראלי לאנרגיה סולארית"
        default_email = "noamconsult@gmail.com"
        default_phone = "052-6013126"
        default_title = "M.Sc Financial Math"

        company_name_text = prof.get("company_name") or default_company_name
        contact_email = prof.get("contact_email") or default_email
        contact_phone = prof.get("contact_phone") or default_phone

        contact_html = f"""
        <div class='section-title'>📞 פרטי התקשרות</div>
        <p>
        👤 {company_name_text}<br>
        ✉️ {contact_email}<br>
        📞 {contact_phone}<br>
        🎓 {default_title}
        </p>
        """

        # טקסטים לדו"ח (HTML)
        regular_sentence_html = (
            f"במסלול הרגיל מתקבל תזרים נטו פנוי של כ- {format_number(regular_net)} ₪ "
            f"לאורך 25 שנים, בתעריף <strong>קבוע</strong> של 0.48 ₪ לקוט\"ש."
        )
        gradual_sentence_html = (
            f"במסלול המדורג מתקבל תזרים נטו של כ- {format_number(gradual_net)} ₪ "
            f"לאורך 25 שנים. ב-6 השנים הראשונות התעריף הוא 0.60 ₪ לקוט\"ש, "
            f"ובהמשך 0.39 ₪ לקוט\"ש, והתעריף הממוצע הכולל על פני כל התקופה הוא כ- {avg_tariff_gradual:.3f} ₪ לקוט\"ש."
        )
        indexed_sentence_html = (
            f"במסלול צמוד המדד מתקבל תזרים נטו של כ- {format_number(indexed_net)} ₪ "
            f"לאורך 25 שנים. מסלול זה מושפע מאינפלציה – ייתכנו בו תנודות, "
            f"ולא ניתן להבטיח את התעריף הצפוי על פי הנחת האינפלציה במועד החישוב. "
            f"מסלול זה שומר על ערכו הריאלי של הכסף. "
            f"התעריף ההתחלתי הוא {tariff_indexed:.3f} ₪ לקוט\"ש, "
            f"והתעריף הממוצע על פי הנחת האינפלציה הוא כ- {avg_tariff_indexed:.3f} ₪ לקוט\"ש."
        )

        alt_text_html = ""
        if alt_text_md:
            alt_text_html = alt_text_md  # כבר כולל טקסט עשיר

        recommended_text_html = f"""
        <div class='section-title'>✅ המלצת מסלול</div>
        <p>{recommended_text}</p>
        <div><strong>פירוט המסלולים:</strong></div>
        <p>1. {regular_sentence_html}</p>
        <p>2. {gradual_sentence_html}</p>
        <p>3. {indexed_sentence_html}</p>
        """
        if alt_text_html:
            recommended_text_html += f"""
            <div class='section-title'>🔄 השוואה לאלטרנטיבה סולידית</div>
            <p>{alt_text_html}</p>
            """

        sensitivity_html = sens_display.to_html(index=False, escape=False)
        detail_html = detail_df_display.to_html(index=False, escape=False)
        report_date = datetime.now().strftime("%d/%m/%Y")

        disclaimer_html = """
        <div class='section-title'>❗ הערות והסתייגויות</div>
        <p>
        החישובים בדו\"ח זה מבוססים על נתונים ותעריפים במועד החישוב.
        אין לראות בהם הבטחה לתשואה עתידית אלא הערכה כלכלית בלבד.
        התוצאות בפועל עשויות להשתנות עקב שינויי רגולציה, תעריפי חשמל,
        אינפלציה, ריבית ותנאי מימון.
        האינפלציה אינה ניתנת לחיזוי, והתחזיות הרשמית של בנק ישראל עשויות להשתנות.
        </p>
        """

        pdf_html = f"""<html dir='rtl'>
        <head>
            <meta charset='UTF-8'>
            {PDF_HTML_STYLE}
        </head>
        <body>

        <div style='width:100%; overflow:auto;'>
          <div style='float:left; text-align:left; font-size:12px;'>
            תאריך הפקת הדו\"ח: {report_date}
          </div>
        </div>

        {logo_html}
        <h1>☀️ דוח פרויקט סולארי</h1>

        <div class='section-title'>📝 פרטי הלקוח</div>
        <p>שם הלקוח: {client_name}</p>
        <p>כתובת: {client_address}</p>
        <p>טלפון: {client_phone}</p>

        <div class='section-title'>🔌 נתוני מערכת סולארית</div>
        <p>גודל המערכת: {system_kw} קילוואט</p>
        <p>עלות הקמה ל-KW: {format_number(cost_per_kw)} ₪</p>
        <p>שעות שמש: {format_number(annual_hours)}</p>
        <p>פחת תפוקה שנתי: {yield_drop_percent}%</p>

        <div class='section-title'>💸 השקעות / עלויות נוספות</div>
        <p>אגרת PV: {format_number(fee_pv)} ₪</p>
        <p>אגרת הגדלת חיבור: {format_number(fee_connection)} ₪</p>
        <p>הגדלת חיבור תשתיות: {format_number(fee_infra)} ₪</p>
        <p>בלתי צפוי/שונות: {format_number(fee_misc)} ₪</p>

        <div class='section-title'>💰 סך עלות פרויקט</div>
        <p>{format_number(full_cost)} ₪</p>
        <p>הון עצמי: {format_number(equity)} ₪</p>
        <p>הלוואה דרושה: {format_number(loan_amount)} ₪</p>

        <div class='section-title'>💰 נתונים פיננסיים</div>
        <p>תקופת הלוואה: {loan_years} שנים</p>
        <p>ריבית הלוואה: {loan_rate_percent}%</p>
        <p>אינפלציה: {inflation_percent}%</p>

        <div class='section-title'>🛠️ הוצאות שנתיות</div>
        <p>ביטוח שנתי: {insurance_percent}%</p>
        <p>תחזוקה לקילו וואט: {format_number(maintenance)} ₪</p>

        <div class='summary-box'>
          <div class='section-title'>📊 טבלת סיכום</div>
          {summary_df_display.to_html(index=False, escape=False)}
          {recommended_text_html}
        </div>

        <style>
        .no-break {{
          page-break-inside: avoid;
          break-inside: avoid;
          display: table;
          width: 100%;
        }}
        </style>

        <div class='no-break'>
          <div class='section-title'>🔍 ניתוח רגישות לאינפלציה (מסלול צמוד מדד)</div>
          <div class='section-block'>
            {sensitivity_html}
          </div>
        </div>

        <div class='section-title'>📋 טבלת פירוט שנתית (לפי רמת הפירוט שנבחרה)</div>
        <div class='section-block'>
          {detail_html}
        </div>

        <div class='section-title'>📈 גרפים</div>
        <img src="{fig_to_base64(fig1)}" style="width:48%; margin:5px;">
        <img src="{fig_to_base64(fig2)}" style="width:48%; margin:5px;">

        {disclaimer_html}
        {contact_html}
        </body></html>
        """

        pdf_buffer = export_pdf_from_html(pdf_html)
        pdf_bytes = pdf_buffer.getvalue()
        st.download_button(
            "📄 הורד דו\"ח PDF",
            pdf_buffer,
            f"solar_report_{client_name}_{datetime.now().strftime('%Y%m%d')}.pdf",
            mime="application/pdf",
        )

        # לוג חישוב
        user = st.session_state.get("user")
        user_id = getattr(user, "id", None) if user else None
        if user_id:
            inputs_payload = {
                "client_name": client_name,
                "system_kw": system_kw,
                "cost_per_kw": cost_per_kw,
                "annual_hours": annual_hours,
                "yield_drop_percent": yield_drop_percent,
                "equity": equity,
                "loan_years": loan_years,
                "loan_rate_percent": loan_rate_percent,
                "inflation_percent": inflation_percent,
                "insurance_percent": insurance_percent,
                "maintenance": maintenance,
                "fees": {
                    "pv": fee_pv,
                    "conn": fee_connection,
                    "infra": fee_infra,
                    "misc": fee_misc,
                },
            }
            outputs_payload = {
                "full_cost": full_cost,
                "loan_amount": loan_amount,
                "cashflow_regular_end": cashflow_regular[-1],
                "cashflow_gradual_end": cashflow_gradual[-1],
                "cashflow_indexed_end": cashflow_indexed[-1],
            }
            log_calc(user_id, inputs_payload, outputs_payload, pdf_bytes)


def history_ui():
    st.subheader("🗂️ החישובים שלי (14 ימים אחרונים)")
    user = st.session_state.get("user")
    if not user:
        st.info("יש להתחבר כדי לראות היסטוריה.")
        return
    rows = user_history(user.id)
    if not rows:
        st.write("אין חישובים להצגה.")
        return
    for r in rows:
        cols = st.columns([2, 2, 3])
        with cols[0]:
            st.write(pd.to_datetime(r["created_at"]).tz_convert("Asia/Jerusalem"))
        with cols[1]:
            outs = r.get("outputs", {})
            st.write(
                f"תזרים נטו (רגיל, 25 שנים): {format_number(outs.get('cashflow_regular_end', 0))} ₪"
            )
        with cols[2]:
            url = r.get("report_url")
            if url:
                st.markdown(f"[הורדת הדו\"ח]({url})")


def admin_ui():
    st.header("👑 אזור מנהל")
    prof = st.session_state.get("profile") or {}
    if not prof.get("is_admin", False):
        st.error("אין הרשאה לאזור זה.")
        return
    sb = sb_client()
    if not sb:
        st.error("אין חיבור ל־Supabase")
        return

    st.subheader("💾 כל החישובים")
    try:
        res = (
            sb.table("calculations")
            .select("created_at, user_id, outputs, report_url")
            .order("created_at", desc=True)
            .limit(500)
            .execute()
        )
        df = pd.DataFrame(res.data or [])
        st.dataframe(df)
    except Exception:
        st.info("אין נתונים להצגה.")

    st.subheader("💲 מחירים")
    prices = get_pricing()
    p_free = st.number_input("Free (₪)", value=int(prices.get("free", 0)))
    p_pro = st.number_input("Pro (₪)", value=int(prices.get("pro", 49)))
    p_prol = st.number_input("Pro+Logo (₪)", value=int(prices.get("pro_logo", 69)))
    if st.button("עדכן מחירים"):
        update_pricing({"free": p_free, "pro": p_pro, "pro_logo": p_prol})
        st.success("המחירים עודכנו.")

    st.subheader("👥 ניהול משתמשים")
    email = st.text_input("אימייל משתמש")
    role = st.selectbox("תוכנית", ["free", "pro", "pro_logo"])
    status = st.selectbox("סטטוס מנוי", ["inactive", "active", "past_due", "canceled"])
    if st.button("שמור למשתמש") and email:
        try:
            sb.table("profiles").update(
                {"role": role, "subscription_status": status}
            ).eq("email", email).execute()
            st.success("נשמר.")
        except Exception as e:
            st.error(str(e))


# ==========================
# MAIN
# ==========================

def main():
    auth_panel()
    pricing_box()

    tabs = st.tabs(["מחשבון", "היסטוריה", "מנהל", "מידע על תשלומים"])
    with tabs[0]:
        logo_uploader_if_allowed()
        calculator_ui()
    with tabs[1]:
        history_ui()
    with tabs[2]:
        admin_ui()
    with tabs[3]:
        st.markdown(
            """
            ### 🧾 אינטגרציית גבייה חודשית (סקירה קצרה)
            מומלץ לחבר ספק תשלומים (Stripe / Paddle / PayPal).
            ה-webhook שלהם יעדכן את השדות role ו-subscription_status בטבלת profiles.
            """
        )


if __name__ == "__main__":
    main()
