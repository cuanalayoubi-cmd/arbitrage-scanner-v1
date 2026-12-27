import os, json, time, math, requests, streamlit as st
from dotenv import load_dotenv
from datetime import datetime, timezone
from pathlib import Path
from streamlit_autorefresh import st_autorefresh

APP_DIR = Path(__file__).parent
load_dotenv(APP_DIR / ".env")
API_BASE = "https://api.the-odds-api.com/v4"
API_KEY = os.getenv("ODDS_API_KEY", "").strip()
REGION = os.getenv("ODDS_REGION", "eu").strip()
POLL_SECONDS = int(os.getenv("API_POLL_SECONDS", "1800"))  # provider polling; NOT the UI refresh
UI_REFRESH_MS = 30_000
MIN_ARB = float(os.getenv("MIN_ARB_PERCENT", "1.0"))
MAX_UPDATE_GAP = int(os.getenv("MAX_BOOKMAKER_UPDATE_GAP_SECONDS", "30"))
MAX_ODDS_AGE = int(os.getenv("MAX_ODDS_AGE_SECONDS", "180"))

st.set_page_config(page_title="Arbitrage Scanner v1", page_icon="📊", layout="wide")
st_autorefresh(interval=UI_REFRESH_MS, key="ui_refresh")

def load_allowlist():
    p = APP_DIR / "operator_allowlist.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {"allowed_bookmakers": [], "eligibility_verified": [], "settlement_verified": []}

ALLOW = load_allowlist()
ALLOWED = {x.lower() for x in ALLOW.get("allowed_bookmakers", [])}
ELIGIBILITY_VERIFIED = {x.lower() for x in ALLOW.get("eligibility_verified", [])}
SETTLEMENT_VERIFIED = {x.lower() for x in ALLOW.get("settlement_verified", [])}
PRECHECKED_BOOKMAKERS = ALLOWED & ELIGIBILITY_VERIFIED & SETTLEMENT_VERIFIED

@st.cache_data(ttl=12*60*60, show_spinner=False)
def fetch_sports(api_key):
    r = requests.get(f"{API_BASE}/sports", params={"apiKey": api_key}, timeout=20)
    r.raise_for_status()
    return r.json()

@st.cache_data(ttl=POLL_SECONDS, show_spinner=False)
def fetch_odds(api_key, sport_key, region):
    r = requests.get(
        f"{API_BASE}/sports/{sport_key}/odds",
        params={"apiKey": api_key, "regions": region, "markets": "h2h",
                "oddsFormat": "decimal", "dateFormat": "iso"},
        timeout=25
    )
    remaining = r.headers.get("x-requests-remaining", "unknown")
    used = r.headers.get("x-requests-used", "unknown")
    r.raise_for_status()
    return {"events": r.json(), "remaining": remaining, "used": used,
            "retrieved_at": datetime.now(timezone.utc).isoformat()}

def arb_return(o1, o2):
    s = (1.0/o1) + (1.0/o2)
    return (1.0/s - 1.0) * 100.0

def find_candidates(events, sport_key):
    rows = []
    for ev in events:
        outcomes = {}
        for bm in ev.get("bookmakers", []):
            bm_key = str(bm.get("key", "")).lower()
            if not bm_key or bm_key not in PRECHECKED_BOOKMAKERS:
                continue
            bm_title = bm.get("title", bm_key)
            for market in bm.get("markets", []):
                if market.get("key") != "h2h":
                    continue
                outs = market.get("outcomes", [])
                # Only true two-way moneyline markets. Draw/3-way markets are excluded.
                if len(outs) != 2:
                    continue
                m_updated = market.get("last_update") or bm.get("last_update")
                for out in outs:
                    try:
                        price = float(out["price"])
                    except Exception:
                        continue
                    if price <= 1.0:
                        continue
                    outcomes.setdefault(out.get("name", ""), []).append({
                        "price": price, "bookmaker": bm_title, "bookmaker_key": bm_key,
                        "last_update": m_updated
                    })
        names = list(outcomes.keys())
        if len(names) != 2:
            continue
        a, b = names
        best_a = max(outcomes[a], key=lambda x: x["price"])
        best_b = max(outcomes[b], key=lambda x: x["price"])
        if best_a["bookmaker_key"] == best_b["bookmaker_key"]:
            # Try next-best distinct bookmaker pair.
            pairs = []
            for oa in outcomes[a]:
                for ob in outcomes[b]:
                    if oa["bookmaker_key"] != ob["bookmaker_key"]:
                        pairs.append((oa, ob))
            if not pairs:
                continue
            best_a, best_b = max(pairs, key=lambda p: arb_return(p[0]["price"], p[1]["price"]))
        if best_a["bookmaker_key"] == best_b["bookmaker_key"]:
            continue
        ret = arb_return(best_a["price"], best_b["price"])
        if ret < MIN_ARB:
            continue
        ta, tb = best_a.get("last_update"), best_b.get("last_update")
        gap = None
        if ta and tb:
            try:
                da = datetime.fromisoformat(ta.replace("Z", "+00:00"))
                db = datetime.fromisoformat(tb.replace("Z", "+00:00"))
                gap = abs((da-db).total_seconds())
            except Exception:
                pass
        now_utc = datetime.now(timezone.utc)
        ages = []
        for stamp in (ta, tb):
            try:
                dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                ages.append(max(0.0, (now_utc - dt).total_seconds()))
            except Exception:
                ages.append(float("inf"))
        fresh_pair = (gap is not None and gap <= MAX_UPDATE_GAP
                      and all(age <= MAX_ODDS_AGE for age in ages))
        both_prechecked = (best_a["bookmaker_key"] in PRECHECKED_BOOKMAKERS
                           and best_b["bookmaker_key"] in PRECHECKED_BOOKMAKERS)
        verified = fresh_pair and both_prechecked
        if not verified:
            continue
        rows.append({
            "sport_key": sport_key, "event": f'{ev.get("home_team","")} vs {ev.get("away_team","")}',
            "commence_time": ev.get("commence_time", ""),
            "outcome_a": a, "odd_a": best_a["price"], "book_a": best_a["bookmaker"],
            "key_a": best_a["bookmaker_key"], "time_a": ta or "missing",
            "outcome_b": b, "odd_b": best_b["price"], "book_b": best_b["bookmaker"],
            "key_b": best_b["bookmaker_key"], "time_b": tb or "missing",
            "update_gap": gap, "return": ret, "verified": verified,
            "status": "PRECHECKS PASSED — PAPER ONLY, NOT ACTIONABLE"
        })
    return rows

st.title("📊 Arbitrage Scanner v1")
st.caption("Paper-only • Moneyline (h2h) • 4 sport categories • UI refresh 30 sec")
c1, c2, c3 = st.columns(3)
c1.metric("Minimum theoretical return", f"{MIN_ARB:.2f}%")
c2.metric("UI refresh", "30 seconds")
c3.metric("Provider polling", f"{POLL_SECONDS//60} minutes")

st.warning("This is a research prototype, not a betting service. It never places bets. A displayed price difference is not proof of legal availability or guaranteed execution.")

if not API_KEY:
    st.error("API key not configured.")
    st.markdown("1. Create a key at [The Odds API](https://the-odds-api.com/).  2. Copy `.env.example` to `.env`.  3. Put your key in `ODDS_API_KEY`.  4. Restart the app.")
    st.stop()

try:
    sports = fetch_sports(API_KEY)
except Exception as e:
    st.error(f"Could not load sports catalogue: {e}")
    st.stop()

basketball = [s for s in sports if s.get("active") and s.get("group","").lower() == "basketball" and not s.get("has_outrights")]
tennis = [s for s in sports if s.get("active") and s.get("group","").lower() == "tennis" and not s.get("has_outrights")]
darts = [s for s in sports if s.get("active") and "darts" in " ".join([s.get("group",""),s.get("title",""),s.get("key","")]).lower() and not s.get("has_outrights")]
table_tennis = [s for s in sports if s.get("active") and ("table tennis" in " ".join([s.get("group",""),s.get("title",""),s.get("key","")]).lower() or "table_tennis" in s.get("key","").lower()) and not s.get("has_outrights")]
categories = {
    "Basketball": basketball,
    "Tennis": tennis,
    "Darts": darts,
    "Table tennis": table_tennis
}

with st.sidebar:
    st.header("Tarama ayarları")
    selected_categories = st.multiselect("Spor kategorileri", list(categories.keys()),
                                         default=["Basketball", "Tennis", "Darts", "Table tennis"])
    selected_keys = []
    for cat in selected_categories:
        options = categories[cat]
        if options:
            chosen = st.multiselect(f"{cat} ligleri", options,
                                    default=options, format_func=lambda x: x.get("title", x["key"]),
                                    key=f"select_{cat}")
            selected_keys.extend([x["key"] for x in chosen])
        else:
            st.caption(f"{cat}: Bu sağlayıcının mevcut resmî spor kataloğunda listelenmiyor.")
    st.caption(f"API veri bölgesi: {REGION.upper()} • Market: h2h")
    st.caption("Veri bölgesi, Hollanda'da lisans veya fiziksel konum uygunluğunu kanıtlamaz.")
    st.caption(f"Yalnızca üç manuel izin listesindeki operatörler taranır. Azami oran yaşı: {MAX_ODDS_AGE} saniye.")
    if st.button("Oranları şimdi yenile"):
        fetch_odds.clear()
        st.rerun()

st.subheader("Dört spor dalı")
scope_cols = st.columns(4)
sport_notes = {
    "Basketball": "The Odds API kataloğunda aktif ligler",
    "Tennis": "The Odds API kataloğunda aktif ligler",
    "Darts": "Ek veri sağlayıcısı gerekli",
    "Table tennis": "Ek veri sağlayıcısı gerekli"
}
for col, cat in zip(scope_cols, categories):
    supported = len(categories[cat])
    col.metric(cat, f"{supported} aktif lig" if supported else "Şu an veri yok")
    col.caption(sport_notes[cat])

if not selected_keys:
    st.warning("Basketbol ve tenis için seçili aktif lig bulunamadı. Dart ve masa tenisi için mevcut veri sağlayıcısı destek sunmuyor; bu iki dalı eklemek için ayrı bir odds API bağlantısı ve anahtarı gerekiyor.")
    st.stop()

all_rows, errors, quota = [], [], []
progress = st.progress(0)
for i, key in enumerate(dict.fromkeys(selected_keys)):
    try:
        result = fetch_odds(API_KEY, key, REGION)
        quota.append((key, result["remaining"], result["used"], result["retrieved_at"]))
        all_rows.extend(find_candidates(result["events"], key))
    except Exception as e:
        errors.append(f"{key}: {e}")
    progress.progress((i+1)/len(set(selected_keys)))
progress.empty()

if errors:
    with st.expander("Veri alma hataları"):
        for err in errors: st.write(err)

st.subheader("Arbitraj tarama sonuçları")
if not all_rows:
    st.info("Şu an seçilen liglerde %1 veya üzeri teorik eşleşme bulunamadı. Bu, tüm piyasada fırsat olmadığı anlamına gelmez; yalnızca bu veri kapsamındaki sonuçtur.")
else:
    all_rows.sort(key=lambda x: x["return"], reverse=True)
    st.metric("Teorik eşleşme", len(all_rows))
    for row in all_rows:
        with st.container(border=True):
            st.markdown(f"**{row['event']}**  ·  `{row['sport_key']}`")
            st.write(f"{row['outcome_a']}: **{row['odd_a']:.3f}** — {row['book_a']}  |  güncelleme: {row['time_a']}")
            st.write(f"{row['outcome_b']}: **{row['odd_b']:.3f}** — {row['book_b']}  |  güncelleme: {row['time_b']}")
            st.write(f"Teorik getiri: **{row['return']:.2f}%**  |  iki fiyat arası güncelleme farkı: {row['update_gap'] if row['update_gap'] is not None else 'bilinmiyor'} sn")
            st.warning(row["status"])
            st.caption("Bu yalnızca ön kontrolleri geçen kâğıt üstü bir eşleşmedir. API zaman damgaları aynı anda fiyat kabul edildiğini kanıtlamaz; canlı hesap erişimi, konum uygunluğu ve kurallar ayrıca doğrulanmalıdır. Bahis için kullanmayın.")

with st.expander("API kota bilgisi"):
    for q in quota:
        st.write(f"{q[0]} — kalan: {q[1]}, kullanılan: {q[2]}, veri çekim zamanı: {q[3]}")

with st.expander("Operatör uygunluğu — güvenlik kapısı"):
    st.write("Allowlist varsayılan olarak boştur. Bir operatör ancak operator_allowlist.json içindeki allowed_bookmakers, eligibility_verified ve settlement_verified listelerinin üçünde de bulunuyorsa taranır. Fiziksel bulunduğun ülkedeki güncel lisansı, kendi hesabının uygunluğunu ve aynı h2h sonuçlandırma kurallarını ayrıca doğrulamadan operatör ekleme. Hollanda'da ikamet etmek, Belçika'dayken otomatik uygunluk sağlamaz.")

st.caption("Veri kaynağı: The Odds API v4. API verisi bookmaker fiyatlarının kaynakta güncellendiği zamanı verir; tek başına aynı anda bahis kabul edildiğini kanıtlamaz.")
