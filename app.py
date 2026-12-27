import os, json, time, requests, streamlit as st
from datetime import datetime, timezone, timedelta
from pathlib import Path
from dotenv import load_dotenv
from streamlit_autorefresh import st_autorefresh

APP_DIR = Path(__file__).parent
load_dotenv(APP_DIR / ".env")
BASE = "https://api.oddspapi.io/v4"
POLL_MINUTES = int(os.getenv("ODDSPAPI_CACHE_MINUTES", "15"))
MAX_ODDS_AGE = int(os.getenv("MAX_ODDS_AGE_SECONDS", "180"))
MAX_UPDATE_GAP = int(os.getenv("MAX_BOOKMAKER_UPDATE_GAP_SECONDS", "30"))
MIN_ARB = float(os.getenv("MIN_ARB_PERCENT", "1.0"))
MAX_FIXTURES = int(os.getenv("MAX_FIXTURES_PER_SCAN", "30"))

st.set_page_config(page_title="Arbitrage Scanner", page_icon="📊", layout="wide")

def get_secret(name, default=""):
    try:
        value = st.secrets.get(name, default)
        if value:
            return str(value).strip()
    except Exception:
        pass
    return os.getenv(name, default).strip()

API_KEY = get_secret("ODDSPAPI_API_KEY") or get_secret("ODDSPAPI_KEY")
if not API_KEY:
    st.title("📊 Arbitrage Scanner")
    st.error("OddsPapi API anahtarı henüz Streamlit Secrets'e eklenmemiş.")
    st.markdown("Streamlit Cloud → uygulaman → **Settings → Secrets** bölümüne şu satırı ekle:")
    st.code('ODDSPAPI_API_KEY = "BURAYA_KENDİ_API_ANAHTARIN"')
    st.info("Anahtarı GitHub'a, koda veya sohbet mesajına yazma. Kaydettikten sonra uygulama otomatik yeniden başlar.")
    st.stop()

def load_allowlist():
    try:
        return json.loads((APP_DIR / "operator_allowlist.json").read_text(encoding="utf-8"))
    except Exception:
        return {"allowed_bookmakers": [], "eligibility_verified": [], "settlement_verified": []}

ALLOW = load_allowlist()
ALLOWED = {str(x).lower() for x in ALLOW.get("allowed_bookmakers", [])}
ELIGIBLE = {str(x).lower() for x in ALLOW.get("eligibility_verified", [])}
SETTLED = {str(x).lower() for x in ALLOW.get("settlement_verified", [])}
APPROVED = ALLOWED & ELIGIBLE & SETTLED

def api_get(path, params=None):
    query = dict(params or {})
    query["apiKey"] = API_KEY
    response = requests.get(f"{BASE}/{path.lstrip('/')}", params=query, timeout=35)
    if response.status_code == 429:
        try:
            err = response.json().get("error", {})
            raise RuntimeError(f"OddsPapi istek sınırı/kota: {err}")
        except ValueError:
            raise RuntimeError("OddsPapi istek sınırı/kota (429).")
    response.raise_for_status()
    return response.json()

@st.cache_data(ttl=24*60*60, show_spinner=False)
def fetch_sports(_key):
    return api_get("sports", {"language": "en"})

@st.cache_data(ttl=24*60*60, show_spinner=False)
def fetch_markets(_key, sport_id):
    return api_get("markets", {"sportId": int(sport_id), "language": "en"})

@st.cache_data(ttl=10*60, show_spinner=False)
def fetch_fixtures(_key, sport_id, start_iso, end_iso, status_id):
    return api_get("fixtures", {"sportId": int(sport_id), "from": start_iso,
                                "to": end_iso, "statusId": int(status_id),
                                "language": "en"})

@st.cache_data(ttl=POLL_MINUTES*60, show_spinner=False)
def fetch_fixture_odds(_key, fixture_id):
    return api_get("odds", {"fixtureId": fixture_id, "language": "en", "verbosity": 3})

def arb_return(a, b):
    inv = (1.0 / a) + (1.0 / b)
    return (1.0 / inv - 1.0) * 100.0

def parse_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None

def candidate_rows(fixture, markets_catalogue):
    rows = []
    market_map = {str(m.get("marketId")): m for m in markets_catalogue}
    odds = fixture.get("bookmakerOdds") or {}
    event = f'{fixture.get("participant1Name","")} vs {fixture.get("participant2Name","")}'
    for market_id, meta in market_map.items():
        mtype = str(meta.get("marketType", "")).lower()
        period = str(meta.get("period", "")).lower()
        # Only full-match two-way winner markets. Excludes 1X2 draws and props.
        if mtype not in ("moneyline", "matchwinner", "winner", "1x2"):
            continue
        if period not in ("result", "fulltime"):
            continue
        if meta.get("playerProp") is True:
            continue
        outcomes_meta = meta.get("outcomes") or []
        if len(outcomes_meta) != 2:
            continue
        outcome_ids = [str(x.get("outcomeId")) for x in outcomes_meta]
        if len(set(outcome_ids)) != 2:
            continue
        prices = {oid: [] for oid in outcome_ids}
        for book_key, book in odds.items():
            bk = str(book_key).lower()
            if bk not in APPROVED or not book.get("bookmakerIsActive", False) or book.get("suspended", False):
                continue
            market = (book.get("markets") or {}).get(market_id)
            if not market or not market.get("marketActive", False):
                continue
            out_map = market.get("outcomes") or {}
            for oid in outcome_ids:
                outcome = out_map.get(oid) or {}
                player = (outcome.get("players") or {}).get("0") or {}
                if not player.get("active", False):
                    continue
                try:
                    price = float(player.get("price", 0))
                except (TypeError, ValueError):
                    continue
                if price <= 1:
                    continue
                stamp = player.get("bookmakerChangedAt") or player.get("changedAt")
                prices[oid].append({"price": price, "book": book_key, "stamp": stamp,
                                    "observed": player.get("changedAt")})
        a_id, b_id = outcome_ids
        pairs = []
        for a in prices[a_id]:
            for b in prices[b_id]:
                if a["book"].lower() == b["book"].lower():
                    continue
                ta, tb = parse_dt(a["stamp"]), parse_dt(b["stamp"])
                oa, ob = parse_dt(a["observed"]), parse_dt(b["observed"])
                if not ta or not tb or not oa or not ob:
                    continue
                now = datetime.now(timezone.utc)
                age_a = (now - oa).total_seconds()
                age_b = (now - ob).total_seconds()
                gap = abs((ta - tb).total_seconds())
                if age_a < 0 or age_b < 0 or age_a > MAX_ODDS_AGE or age_b > MAX_ODDS_AGE:
                    continue
                if gap > MAX_UPDATE_GAP:
                    continue
                pairs.append((a, b, gap))
        if not pairs:
            continue
        best = max(pairs, key=lambda p: arb_return(p[0]["price"], p[1]["price"]))
        ret = arb_return(best[0]["price"], best[1]["price"])
        if ret < MIN_ARB:
            continue
        names = {str(x.get("outcomeId")): x.get("outcomeName", str(x.get("outcomeId"))) for x in outcomes_meta}
        rows.append({
            "sport": fixture.get("sportName", ""), "tournament": fixture.get("tournamentName", ""),
            "event": event, "start": fixture.get("startTime", ""),
            "market": meta.get("marketName", mtype), "period": period,
            "a_name": names.get(a_id, a_id), "a_price": best[0]["price"], "a_book": best[0]["book"],
            "a_time": best[0]["stamp"], "b_name": names.get(b_id, b_id),
            "b_price": best[1]["price"], "b_book": best[1]["book"], "b_time": best[1]["stamp"],
            "gap": best[2], "return": ret
        })
    return rows

st.title("📊 Arbitrage Scanner")
st.caption("OddsPapi v4 • Paper-only • Maç kazananı (iki sonuçlu) • Otomatik spor kataloğu")

# Telegram setup helper: user starts the bot, then this button discovers their private chat ID.
with st.sidebar.expander("📲 Telegram bildirim kurulumu", expanded=False):
    tg_token = get_secret("TELEGRAM_BOT_TOKEN")
    tg_chat = get_secret("TELEGRAM_CHAT_ID")
    if not tg_token:
        st.info("Önce Streamlit Secrets bölümüne TELEGRAM_BOT_TOKEN ekle.")
    else:
        st.caption("Telegram botunda Start'a basıp /start mesajı gönderdiysen sohbetini bulabiliriz.")
        if st.button("Telegram sohbet numaramı bul"):
            try:
                tg_response = requests.get(
                    f"https://api.telegram.org/bot{tg_token}/getUpdates", timeout=15
                )
                tg_response.raise_for_status()
                updates = tg_response.json()
                chats = {}
                for update in updates.get("result", []):
                    msg = update.get("message") or update.get("edited_message")
                    if msg and msg.get("chat", {}).get("type") == "private":
                        chat = msg["chat"]
                        chats[str(chat["id"])] = chat.get("first_name", "Telegram kullanıcısı")
                if chats:
                    found_chat_id = list(chats.keys())[-1]
                    st.success("Sohbet bulundu. Bu numarayı Streamlit Secrets'e ekle:")
                    st.code(f'TELEGRAM_CHAT_ID = "{found_chat_id}"')
                else:
                    st.warning("Henüz sohbet bulunamadı. Telegram'da botuna gir, Start'a bas ve /start gönder; sonra tekrar dene.")
            except Exception as exc:
                st.error(f"Telegram bağlantısı kontrol edilemedi: {exc}")
    if tg_chat:
        st.success("Telegram sohbet numarası kayıtlı.")

st.warning("Bu araç yalnızca araştırma prototipidir. Bahis yapmaz. Oran akışı, operatörün bulunduğun ülkede yasal olduğunu veya fiyatın hesabında kabul edileceğini kanıtlamaz.")
if not APPROVED:
    st.info("Operatör güvenlik listeleri şu anda boş. Bu nedenle oranlar alınsa bile arbitraj adayı gösterilmeyecek. Yalnızca gerçek konum ve hesap uygunluğu ile aynı sonuçlandırma kuralları doğrulanmış operatörler eklenebilir.")

try:
    sports = fetch_sports(API_KEY)
except Exception as exc:
    st.error(f"OddsPapi spor kataloğu alınamadı: {exc}")
    st.stop()

sports = sorted(sports, key=lambda x: x.get("sportName", ""))
sport_by_name = {f'{s.get("sportName")} (ID {s.get("sportId")})': s for s in sports}
preferred = ["Soccer", "Basketball", "Tennis", "Table Tennis", "Darts", "Ice Hockey", "Baseball", "Esports", "Volleyball", "Handball", "MMA", "Boxing", "American Football", "Cricket", "Rugby"]
defaults = [label for label, item in sport_by_name.items() if item.get("sportName") in preferred]
with st.sidebar:
    st.header("Tarama ayarları")
    selected_labels = st.multiselect("Sporlar", list(sport_by_name.keys()), default=defaults)
    st.caption("İstek kotasını korumak için seçili spor başına maçlar sınırlanır.")
    max_per_sport = st.slider("Spor başına en fazla maç", 1, 10, 3)
    hours_ahead = st.selectbox("Maç aralığı", [12, 24, 36, 47], index=2, format_func=lambda x: f"Önümüzdeki {x} saat")
    st.caption(f"Minimum teorik getiri: %{MIN_ARB:.2f} • Oran azami yaşı: {MAX_ODDS_AGE} sn")
    if st.button("Verileri şimdi yenile"):
        fetch_fixtures.clear()
        fetch_fixture_odds.clear()
        st.rerun()

st.metric("API kataloğundaki spor", len(sports))
st.write("Seçili spor:", len(selected_labels), "• İstek başına maç sınırı:", max_per_sport)
if not selected_labels:
    st.info("Tarama için en az bir spor seç.")
    st.stop()

now = datetime.now(timezone.utc)
start_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
end_iso = (now + timedelta(hours=hours_ahead)).strftime("%Y-%m-%dT%H:%M:%SZ")
live_from = (now - timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
live_to = (now + timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
upcoming_fixtures, live_fixtures = [], []
errors = []
with st.spinner("Seçilen sporların canlı ve yaklaşan maçları alınıyor..."):
    for idx, label in enumerate(selected_labels):
        sport = sport_by_name[label]
        try:
            upcoming = fetch_fixtures(API_KEY, sport["sportId"], start_iso, end_iso, 0)
            if isinstance(upcoming, dict):
                upcoming = upcoming.get("fixtures", [])
            time.sleep(0.55)
            live = fetch_fixtures(API_KEY, sport["sportId"], live_from, live_to, 1)
            if isinstance(live, dict):
                live = live.get("fixtures", [])
            for f in upcoming or []:
                f["sportName"] = sport.get("sportName", "")
                upcoming_fixtures.append(f)
            for f in live or []:
                f["sportName"] = sport.get("sportName", "")
                live_fixtures.append(f)
        except Exception as exc:
            errors.append(f'{sport.get("sportName")}: {exc}')
        if idx < len(selected_labels) - 1:
            time.sleep(0.55)

# Only upcoming fixtures with odds are eligible for the paper-only odds scan.
fixtures_to_check = [f for f in upcoming_fixtures if f.get("hasOdds")]
fixtures_to_check.sort(key=lambda f: f.get("startTime", ""))
limited = []
counts = {}
for f in fixtures_to_check:
    sid = f.get("sportId")
    if counts.get(sid, 0) < max_per_sport and len(limited) < MAX_FIXTURES:
        limited.append(f)
        counts[sid] = counts.get(sid, 0) + 1

st.caption(f"Canlı maç: {len(live_fixtures)} • Yaklaşan maç: {len(upcoming_fixtures)} • Oran kontrolü yapılacak maç: {len(limited)} (üst sınır {MAX_FIXTURES})")
rows = []
progress = st.progress(0) if limited else None
for i, fixture in enumerate(limited):
    try:
        catalogue = fetch_markets(API_KEY, fixture["sportId"])
        odds_fixture = fetch_fixture_odds(API_KEY, fixture["fixtureId"])
        if isinstance(odds_fixture, list):
            odds_fixture = odds_fixture[0] if odds_fixture else {}
        # API odds response includes the event metadata and bookmakerOdds.
        rows.extend(candidate_rows(odds_fixture, catalogue or []))
    except Exception as exc:
        errors.append(f'{fixture.get("fixtureId")}: {exc}')
    if progress:
        progress.progress((i + 1) / len(limited))
if progress:
    progress.empty()

if errors:
    with st.expander("Veri alma hataları"):
        for err in errors:
            st.write(err)

def send_telegram_alerts(found_rows):
    """Send each qualifying paper-only opportunity once per Streamlit session."""
    token = get_secret("TELEGRAM_BOT_TOKEN")
    chat_id = get_secret("TELEGRAM_CHAT_ID")
    if not token or not chat_id or not found_rows:
        return
    if "telegram_sent_keys" not in st.session_state:
        st.session_state.telegram_sent_keys = set()
    for row in found_rows:
        key = "|".join([
            str(row.get("event", "")), str(row.get("market", "")),
            str(row.get("a_book", "")), str(row.get("a_price", "")),
            str(row.get("b_book", "")), str(row.get("b_price", "")),
            str(row.get("a_time", "")), str(row.get("b_time", ""))
        ])
        if key in st.session_state.telegram_sent_keys:
            continue
        message = (
            "📊 PAPER-ONLY ARBITRAJ UYARISI\\n"
            f'{row["event"]} · {row["sport"]}\\n'
            f'{row["a_name"]}: {row["a_price"]:.3f} — {row["a_book"]}\\n'
            f'{row["b_name"]}: {row["b_price"]:.3f} — {row["b_book"]}\\n'
            f'Teorik getiri: %{row["return"]:.2f}\\n'
            f'Fiyat güncelleme farkı: {row["gap"]:.1f} sn\\n'
            "Yalnızca kâğıt üstü sinyal; fiyatların hesabında kabul edileceği garanti değildir."
        )
        try:
            response = requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat_id, "text": message},
                timeout=15
            )
            response.raise_for_status()
            payload = response.json()
            if payload.get("ok"):
                st.session_state.telegram_sent_keys.add(key)
            else:
                st.warning("Telegram bildirimi gönderilemedi: Telegram API yanıtı başarısız.")
        except Exception as exc:
            st.warning(f"Telegram bildirimi gönderilemedi: {exc}")

# Telegram bildirimleri yalnızca operatör ve piyasa güvenlik kontrollerini geçen
# kâğıt üstü adaylar bulunduğunda gönderilir.
send_telegram_alerts(rows)

def show_fixture_list(items, empty_message):
    if not items:
        st.info(empty_message)
        return
    sorted_items = sorted(items, key=lambda x: x.get("startTime", ""))
    for fixture in sorted_items[:100]:
        home = fixture.get("participant1Name", "TBD")
        away = fixture.get("participant2Name", "TBD")
        when = fixture.get("startTime", "")
        try:
            parsed = parse_dt(when)
            local_time = parsed.astimezone().strftime("%d.%m.%Y %H:%M") if parsed else when
        except Exception:
            local_time = when
        status = fixture.get("statusName", "Canlı" if int(fixture.get("statusId", 0)) == 1 else "Yaklaşan")
        odds_tag = " • Oran mevcut" if fixture.get("hasOdds") else " • Oran verisi yok"
        with st.container(border=True):
            st.markdown(f'**{home} – {away}**')
            st.caption(f'{fixture.get("sportName", "Spor")} · {fixture.get("tournamentName", "")}')
            st.write(f'{status} · {local_time}{odds_tag}')

st.subheader("Ana sayfa")
home_tab, live_tab, upcoming_tab, arb_tab = st.tabs(["Genel Bakış", "🔴 Canlı Maçlar", "📅 Yaklaşan Maçlar", "📊 Arbitraj"])
with home_tab:
    m1, m2, m3 = st.columns(3)
    m1.metric("Canlı maç", len(live_fixtures))
    m2.metric("Yaklaşan maç", len(upcoming_fixtures))
    m3.metric("Spor", len(selected_labels))
    st.markdown("#### Şu anda canlı")
    show_fixture_list(live_fixtures[:8], "Seçili sporlarda şu anda canlı maç bulunamadı.")
    st.markdown("#### Sıradaki maçlar")
    show_fixture_list(upcoming_fixtures[:8], "Seçili sporlarda yaklaşan maç bulunamadı.")
with live_tab:
    show_fixture_list(live_fixtures, "Şu anda seçili sporlarda canlı maç bulunamadı.")
with upcoming_tab:
    show_fixture_list(upcoming_fixtures, "Seçili sporlarda yaklaşan maç bulunamadı.")
with arb_tab:
    st.caption("Yalnızca kâğıt üstü; yasal uygunluk ve sonuçlandırma kontrolleri olmadan işlem yapılmaz.")
    st.subheader("Arbitraj tarama sonuçları")
    if not rows:
        st.info("Bu taramada %1 veya üzeri, taze ve iki taraflı piyasa koşullarını karşılayan bir eşleşme bulunamadı. Operatör listesi boşsa sonuçlar bilerek gösterilmez.")
    else:
        rows.sort(key=lambda x: x["return"], reverse=True)
        st.metric("Kâğıt üstü eşleşme", len(rows))
        for row in rows:
            with st.container(border=True):
                st.markdown(f'**{row["event"]}** · {row["sport"]} · {row["tournament"]}')
                st.caption(f'{row["market"]} ({row["period"]}) · Başlangıç: {row["start"]}')
                st.write(f'{row["a_name"]}: **{row["a_price"]:.3f}** — {row["a_book"]} · bookmaker güncellemesi: {row["a_time"]}')
                st.write(f'{row["b_name"]}: **{row["b_price"]:.3f}** — {row["b_book"]} · bookmaker güncellemesi: {row["b_time"]}')
                st.write(f'Teorik getiri: **%{row["return"]:.2f}** · fiyat zaman farkı: {row["gap"]:.1f} sn')
                st.warning("Yalnızca kâğıt üstü analiz. Zaman damgaları aynı anda fiyat kabul edildiğini kanıtlamaz; bahis için kullanmayın.")
    
with st.expander("Kapsam ve güvenlik"):
    st.write("Sporlar OddsPapi /v4/sports kataloğundan otomatik alınır. Yalnızca iki sonuçlu, maç sonucu (moneyline/winner) piyasaları taranır; beraberlik içeren üç sonuçlu 1X2 piyasaları ve oyuncu bahisleri dışarıda bırakılır.")
    st.write("Operatörler sadece operator_allowlist.json dosyasındaki üç listenin kesişimindeyse değerlendirilir. Feed'de görünmek Hollanda'da veya fiziksel bulunduğun başka bir ülkede lisans/hesap uygunluğu anlamına gelmez.")
    st.write("OddsPapi v4 istekleri kota tüketir. Veriler önbelleğe alınır; tarama başına oranı istenecek maç sayısı sınırlandırılır. Canlı/gerçek zamanlı akış v4'te yoktur; v4 polling API'sidir.")

st.caption("Veri kaynağı: OddsPapi v4. Fiyatın bookmakerChangedAt zamanı ve API'nin changedAt gözlem zamanı ayrı tutulur.")
