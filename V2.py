# app3.py
# -----------------------------------------
# Live Option Chain — Seller Zones & BE
# Version: 1.6 (UI refresh, safer logic, better charts, styling)
# -----------------------------------------
import os
import math
from datetime import datetime, timedelta

import pandas as pd
import streamlit as st
from nsepython import nse_optionchain_scrapper
from streamlit_autorefresh import st_autorefresh
import plotly.graph_objects as go
from plotly.subplots import make_subplots

# =========================
# Page & Global Styling
# =========================
st.set_page_config(
    page_title="Live Option Chain — Seller Zones & BE (v1.6)",
    layout="wide",
    page_icon="📊"
)

# Modern dark UI + small polish
st.markdown("""
<style>
:root {
  --bg: #0b1220;
  --bg-2: #0f172a;
  --panel: #0f172a;
  --text: #e6edf3;
  --text-dim: #b8c1ce;
  --accent: #7c3aed; /* violet */
  --success: #22c55e;
  --warn: #f59e0b;
  --danger: #ef4444;
  --muted: #1f2937;
  --chip-bg: #0e1220;
  --chip-br: #1e293b;
}

html, body, .stApp { background-color: var(--bg); color: var(--text); }
section[data-testid="stSidebar"] { background: var(--bg-2); border-right: 1px solid #1f2937; }

.block-container { padding-top: 1.5rem; }

h1, h2, h3, h4 { color: var(--text); }
hr { border: none; border-top: 1px solid #1f2937; margin: .75rem 0 1rem; }

.small { font-size: .9rem; color: var(--text-dim); }
.kpi {
  background: linear-gradient(180deg, rgba(124,58,237,.15), rgba(124,58,237,.05));
  border: 1px solid rgba(124,58,237,.3);
  padding: 14px 16px;
  border-radius: 16px;
}
.kpi .label { color: var(--text-dim); font-size: .85rem; }
.kpi .value { font-size: 1.35rem; font-weight: 700; margin-top: 2px; }

.card {
  background: var(--panel);
  border: 1px solid #1f2937;
  border-radius: 16px;
  padding: 16px;
}

.badge {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 999px;
  border: 1px solid var(--chip-br);
  background: var(--chip-bg);
  color: var(--text-dim);
  font-size: .8rem;
}

.status-active   { color: var(--accent); }
.status-tp1      { color: var(--success); }
.status-tp2      { color: var(--success); font-weight: 700; }
.status-sl       { color: var(--danger); }

.dataframe td, .dataframe th { color: #dbe5f0 !important; }
.stDataFrame { background: var(--panel) !important; }

.stMetric { background: var(--panel); border: 1px solid #1f2937; border-radius: 16px; padding: 10px; }
.stMetric label { color: var(--text-dim) !important; }
</style>
""", unsafe_allow_html=True)

# =========================
# Utilities
# =========================
def safe_mid(opt: dict) -> float:
    """Prefer mid of bid/ask; fall back to LTP."""
    if not opt:
        return 0.0
    bid = opt.get("bidprice") or opt.get("bidPrice")
    ask = opt.get("askprice") or opt.get("askPrice")
    ltp = opt.get("lastPrice", 0.0)
    try:
        if bid is not None and ask is not None and float(bid) > 0 and float(ask) > 0:
            return (float(bid) + float(ask)) / 2.0
        return float(ltp or 0.0)
    except Exception:
        return float(ltp or 0.0)


def best_price(row: pd.Series, prefix: str) -> float:
    """Read best available option price safely: prefer LTP > mid."""
    ltp_col = f"{prefix}_LTP"
    mid_col = f"{prefix}_mid"
    try:
        v = row.get(ltp_col)
        if pd.notna(v) and float(v) > 0:
            return float(v)
    except Exception:
        pass
    try:
        v = row.get(mid_col)
        if pd.notna(v):
            return float(v or 0.0)
    except Exception:
        pass
    return 0.0


def extract_records(symbol: str):
    """Fetch option chain from NSE and extract spot, expiries, and rows."""
    data = nse_optionchain_scrapper(symbol.upper())
    rec = data.get("records", {}) if isinstance(data, dict) else {}
    spot = rec.get("underlyingValue", None)
    expiries = rec.get("expiryDates", []) or []
    rows = rec.get("data", []) or []
    if spot is None or not rows:
        raise RuntimeError("NSE response missing spot or rows.")
    return float(spot), expiries, rows


def filter_by_expiry(rows, expiry: str):
    return [r for r in rows if r.get("expiryDate") == expiry]


def to_df(rows) -> pd.DataFrame:
    out = []
    for r in rows:
        K = r.get("strikePrice")
        CE = r.get("CE", {}) or {}
        PE = r.get("PE", {}) or {}
        out.append({
            "Strike": K,
            "CE_OI": CE.get("openInterest"),
            "CE_OI_chg": CE.get("changeinOpenInterest"),
            "CE_LTP": CE.get("lastPrice"),
            "CE_mid": safe_mid(CE),
            "PE_mid": safe_mid(PE),
            "PE_LTP": PE.get("lastPrice"),
            "PE_OI": PE.get("openInterest"),
            "PE_OI_chg": PE.get("changeinOpenInterest"),
        })
    df = pd.DataFrame(out)
    if not df.empty:
        df = df.sort_values("Strike").reset_index(drop=True)
    return df


def pick_atm_strike(df: pd.DataFrame, spot: float) -> float:
    if df.empty:
        return float(spot)
    return float(min(df["Strike"], key=lambda k: abs(k - spot)))


def slice_around_atm(df: pd.DataFrame, atm: float, count: int = 10) -> pd.DataFrame:
    if df.empty:
        return df
    strikes = df["Strike"].tolist()
    if atm not in strikes:
        atm = min(strikes, key=lambda k: abs(k - atm))
    idx = strikes.index(atm)
    lo = max(0, idx - count)
    hi = min(len(strikes) - 1, idx + count)
    return df.iloc[lo:hi + 1].reset_index(drop=True)


def straddle_be(atm_strike: float, ce_mid: float, pe_mid: float):
    credit = (ce_mid or 0.0) + (pe_mid or 0.0)
    lower = atm_strike - credit
    upper = atm_strike + credit
    return lower, upper, credit


def style_df(df: pd.DataFrame, atm: float):
    styled = df.style.background_gradient(cmap="Greens", subset=["CE_OI", "PE_OI"]) \
        .background_gradient(cmap="Oranges", subset=["CE_OI_chg", "PE_OI_chg"])
    def atm_highlight(row):
        return ["background-color: #ffd54f; font-weight: bold; color: black;" if row["Strike"] == atm else "" for _ in row]
    styled = styled.apply(atm_highlight, axis=1)
    return styled


def is_confirmed_trend(
    symbol: str,
    threshold: float,
    direction: str = "down",
    confirm_count: int = 3,
    max_age_minutes: int = 10,
    minute_tolerance_ratio: float = 0.35,
    eps: float = 0.5,
    require_all_steps: bool = True,
    debug: bool = False,
) -> bool:
    """
    Cadence-aware trend confirmation:
    - Detect median sampling interval from stored CSV (not hard-coded to 1 minute).
    - Use tolerant monotonic check (eps).
    """
    stored_fname = f"{symbol}_option_data.csv"
    if not os.path.exists(stored_fname):
        if debug: st.write("trend: file missing")
        return False

    try:
        hist = pd.read_csv(stored_fname)
        if "Spot" not in hist.columns or "Time" not in hist.columns:
            if debug: st.write("trend: required columns missing")
            return False

        hist["Time"] = pd.to_datetime(hist["Time"], errors="coerce")
        hist = hist.dropna(subset=["Time", "Spot"]).sort_values("Time").reset_index(drop=True)
        if hist.empty:
            if debug: st.write("trend: no valid rows")
            return False

        # Detect cadence
        diffs = hist["Time"].diff().dt.total_seconds().dropna()
        median_interval = float(diffs.median()) if len(diffs) else 60.0
        median_interval = max(30.0, min(median_interval, 900.0))
        rule = f"{int(round(median_interval))}s" if median_interval > 90 else "1min"

        try:
            minute_samples = (
                hist.set_index("Time")["Spot"].resample(rule).last().dropna().reset_index()
            )
        except Exception:
            minute_samples = pd.DataFrame(columns=["Time", "Spot"])

        if debug:
            st.write("---- Trend Debug ----")
            st.write("cadence (median_interval s):", median_interval)
            st.write("resample rule:", rule)
            st.write("minute_samples tail:", minute_samples.tail(6))

        candidate = None
        if len(minute_samples) >= confirm_count:
            recent = minute_samples.tail(confirm_count).reset_index(drop=True)
            expected_span = (confirm_count - 1) * median_interval
            actual_span = (recent["Time"].iloc[-1] - recent["Time"].iloc[0]).total_seconds()
            if abs(actual_span - expected_span) <= expected_span * minute_tolerance_ratio:
                candidate = recent

        if candidate is None and len(hist) >= confirm_count:
            candidate = hist.tail(confirm_count)[["Time", "Spot"]].reset_index(drop=True)

        if candidate is None or len(candidate) < confirm_count:
            if debug: st.write("trend: no candidate sequence found")
            return False

        last_time = pd.to_datetime(candidate["Time"].iloc[-1])
        if (datetime.now() - last_time) > timedelta(minutes=max_age_minutes):
            if debug: st.write("trend: last sample too old", str(last_time))
            return False

        spots = candidate["Spot"].astype(float).tolist()

        # Threshold check (allow equality)
        thr = float(threshold)
        if direction == "down":
            if spots[-1] > thr:
                if debug: st.write("trend: last not <= threshold", spots[-1], thr)
                return False
        else:
            if spots[-1] < thr:
                if debug: st.write("trend: last not >= threshold", spots[-1], thr)
                return False

        # Tolerant monotonic check
        def step_ok(a, b, dir_):
            if dir_ == "down":
                return (b - a) <= eps
            else:
                return (b - a) >= -eps

        oks = [step_ok(spots[i], spots[i + 1], direction) for i in range(len(spots) - 1)]
        trend_ok = all(oks) if require_all_steps else (sum(oks) >= (len(oks) // 2 + 1))
        if debug:
            st.write("spots:", spots)
            st.write("step oks:", oks, "trend_ok:", trend_ok)
        return bool(trend_ok)

    except Exception as e:
        if debug: st.write("trend: exception", str(e))
        return False


# =========================
# Sidebar Controls
# =========================
with st.sidebar:
    st.markdown("### ⚙️ Controls")
    symbol = st.selectbox(
        "Symbol",
        ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"],
        index=0
    )
    refresh_sec = st.slider("Auto-refresh (seconds)", 10, 120, 30, step=5)
    do_refresh = st.toggle("Enable Auto-Refresh", value=True)
    if do_refresh:
        st_autorefresh(interval=refresh_sec * 1000, key="refresh")

    st.markdown("---")
    st.markdown("#### 💾 Storage")
    lot_size = st.number_input("Lot Size (for P&L)", min_value=1, value=75, step=1)
    st.caption("CSV files are created alongside the app: `*_trade_entries.csv` & `*_option_data.csv`.")

st.title("📊 Live Option Chain — Seller Zones & Break-Even")

# =========================
# Data Fetch
# =========================
try:
    spot, expiries, rows_all = extract_records(symbol)
except Exception as e:
    st.error(f"Data fetch error: {e}")
    st.stop()

if not expiries:
    st.error("No expiries returned by NSE API.")
    st.stop()

# Keep earliest expiry by default (index=0); user can change
expiry = st.selectbox("Expiry", expiries, index=0, help="Select the expiry to analyze.")
rows = filter_by_expiry(rows_all, expiry)
df = to_df(rows)

if df.empty:
    st.warning("No strikes found for selected expiry.")
    st.stop()

# Core calculations
atm = pick_atm_strike(df, spot)
df_10 = slice_around_atm(df, atm, count=5).copy()

# Seller loss levels
df_10["CE_SellerLossStarts@"] = df_10["Strike"] + df_10["CE_mid"].fillna(0.0)
df_10["PE_SellerLossStarts@"] = df_10["Strike"] - df_10["PE_mid"].fillna(0.0)
df_10["PCR"] = (df_10["PE_OI"] / df_10["CE_OI"]).replace([pd.NA, float("inf")], pd.NA)

pcr = (df_10["PE_OI"].sum() / df_10["CE_OI"].sum()) if df_10["CE_OI"].sum() else float("nan")

atm_row = df_10[df_10["Strike"] == atm]
ce_mid_atm = float(atm_row["CE_mid"].iloc[0]) if not atm_row.empty else 0.0
pe_mid_atm = float(atm_row["PE_mid"].iloc[0]) if not atm_row.empty else 0.0
lower_be, upper_be, net_credit = straddle_be(atm, ce_mid_atm, pe_mid_atm)

# =========================
# KPIs
# =========================
k1, k2, k3, k4 = st.columns(4)
with k1:
    st.metric("Expiry", expiry)
with k2:
    st.metric("Spot", f"{spot:.2f}")
with k3:
    st.metric("ATM", f"{atm:.0f}")
with k4:
    st.metric("ATM Straddle Net Credit (mid)", f"{net_credit:.2f}")

st.markdown(
    f'<div class="kpi" style="margin:8px 0 14px;"><div class="label">ATM Straddle BE (live)</div>'
    f'<div class="value">Lower {lower_be:.2f}  ·  Upper {upper_be:.2f}</div></div>',
    unsafe_allow_html=True
)

# =========================
# Trader's Dashboard
# =========================
st.header("🧭 Trader’s Dashboard")

c1, c2, c3 = st.columns([1.1, 1.3, 1.0])

# ---------- Buyer Guide ----------
with c1:
    st.markdown("#### 📌 Buyer Guide")
    with st.container(border=True):
        user_strike = st.number_input("Your Strike", value=float(atm), step=50.0, format="%.0f")
        buy_price = st.number_input("Buy Price", value=10.0, step=1.0)

        row_match = df_10[df_10["Strike"] == user_strike]
        if not row_match.empty:
            ce_loss_sel = float(row_match["CE_SellerLossStarts@"].iloc[0])
            pe_loss_sel = float(row_match["PE_SellerLossStarts@"].iloc[0])

            st.info(
                f"**Strike {int(user_strike)}**  \n"
                f"- CE seller loss starts **> {ce_loss_sel:.2f}**  \n"
                f"- PE seller loss starts **< {pe_loss_sel:.2f}**"
            )
            st.markdown(
                f"- Entry: Buy at or below **{buy_price:.2f}**  \n"
                f"- Target idea: move towards BE range **[{lower_be:.2f}, {upper_be:.2f}]**  \n"
                f"- Risk: watch for spot crossing opposite seller zone."
            )
        else:
            st.warning("Selected strike not available in focus window (ATM ±5).")

# ---------- Auto-Guide ----------
with c2:
    st.markdown("#### 🔥 Auto-Guide (Highest OI)")

    ce_max_row = None
    pe_max_row = None
    try:
        if not df_10["CE_OI"].isnull().all():
            ce_max_row = df_10.loc[df_10["CE_OI"].idxmax()]
        if not df_10["PE_OI"].isnull().all():
            pe_max_row = df_10.loc[df_10["PE_OI"].idxmax()]
    except Exception:
        pass

    if ce_max_row is not None:
        st.markdown(
            f"**CE OI Max** — Strike: **{int(ce_max_row['Strike'])}**"
            f" · Seller loss starts **> {float(ce_max_row['CE_SellerLossStarts@']):.2f}**"
        )
    if pe_max_row is not None:
        st.markdown(
            f"**PE OI Max** — Strike: **{int(pe_max_row['Strike'])}**"
            f" · Seller loss starts **< {float(pe_max_row['PE_SellerLossStarts@']):.2f}**"
        )

    st.markdown(f'<span class="badge">PCR: <b>{pcr:.2f}</b></span>', unsafe_allow_html=True)

    st.markdown("##### 🎯 Trade Suggestion (Auto)")
    csv_file = f"{symbol}_trade_entries.csv"
    if not os.path.exists(csv_file):
        pd.DataFrame(columns=["Time", "Type", "Strike", "Entry", "TP1", "TP2", "SL", "Status"]).to_csv(csv_file, index=False)

    # Read trades
    try:
        df_trades = pd.read_csv(csv_file)
    except Exception:
        df_trades = pd.DataFrame(columns=["Time", "Type", "Strike", "Entry", "TP1", "TP2", "SL", "Status"])

    # Allowed strikes window
    strikes_all = sorted(df["Strike"].unique()) if "df" in locals() else sorted(df_10["Strike"].unique())
    strike_step = int(abs(strikes_all[1] - strikes_all[0])) if len(strikes_all) > 1 else 50

    N_ITM = 5
    try:
        atm_val = float(atm)
        atm_idx = min(range(len(strikes_all)), key=lambda i: abs(float(strikes_all[i]) - atm_val))
    except Exception:
        atm_idx = len(strikes_all) // 2

    lo_idx = max(0, atm_idx - N_ITM)
    hi_idx = min(len(strikes_all) - 1, atm_idx + N_ITM)
    allowed_strikes = strikes_all[lo_idx:hi_idx + 1]

    def nearest_strike(val):
        choices = allowed_strikes or strikes_all
        return int(min(choices, key=lambda k: abs(k - val)))

    def strike_blocked(strike, option_type):
        if df_trades.empty:
            return False
        try:
            strike_f = float(strike)
        except Exception:
            return False
        active_trades = df_trades[
            (df_trades["Strike"].astype(float) == strike_f) &
            (df_trades["Type"] == option_type)
        ] if not df_trades.empty else pd.DataFrame()
        if active_trades.empty:
            return False
        for _, r in active_trades.iterrows():
            if r.get("Status", "✅ Active") not in ["🎯 Target 1 Hit", "🎯 Target 2 Hit", "❌ SL Hit"]:
                return True
        return False

    # Seller-loss thresholds (safe numeric)
    if not df_10.empty and "CE_SellerLossStarts@" in df_10.columns:
        ce_loss = float(pd.to_numeric(df_10["CE_SellerLossStarts@"], errors="coerce").min())
    else:
        ce_loss = float("nan")
    if not df_10.empty and "PE_SellerLossStarts@" in df_10.columns:
        pe_loss = float(pd.to_numeric(df_10["PE_SellerLossStarts@"], errors="coerce").max())
    else:
        pe_loss = float("nan")

    # Confirm trend alignment vs thresholds
    ce_max_strike = float(ce_max_row["Strike"]) if (ce_max_row is not None and "Strike" in ce_max_row) else float("-inf")
    pe_max_strike = float(pe_max_row["Strike"]) if (pe_max_row is not None and "Strike" in pe_max_row) else float("inf")

    condce_trigger = (pd.notna(pcr) and pcr > 1) and (
        (spot > ce_max_strike) or (math.isfinite(ce_loss) and spot > ce_loss)
    )
    condpe_trigger = (pd.notna(pcr) and pcr < 1) and (
        (spot < pe_max_strike) or (math.isfinite(pe_loss) and spot < pe_loss)
    )

    confirmed_ce_rise = math.isfinite(ce_loss) and is_confirmed_trend(
        symbol, ce_loss, direction="up", confirm_count=3, max_age_minutes=10, minute_tolerance_ratio=0.35
    )
    confirmed_pe_fall = math.isfinite(pe_loss) and is_confirmed_trend(
        symbol, pe_loss, direction="down", confirm_count=3, max_age_minutes=10, minute_tolerance_ratio=0.35
    )

    condce = bool(condce_trigger and confirmed_ce_rise)
    condpe = bool(condpe_trigger and confirmed_pe_fall)

    suggestion = "⚠️ No clear trade setup right now."
    new_entry = None

    # BUY CALL
    if condce:
        strike = nearest_strike(atm)
        if strike_blocked(strike, "CALL"):
            strike = nearest_strike(atm - strike_step)  # one step ITM
        row_lkp = df_10[df_10["Strike"] == strike]
        if not row_lkp.empty:
            entry = float(row_lkp["CE_LTP"].iloc[0] or row_lkp["CE_mid"].iloc[0] or 0.0)
            tp1 = round(entry * 1.5, 2)
            tp2 = round(entry * 2.0, 2)
            sl = round(entry * 0.7, 2)
            suggestion = f"📌 CALL BUY {strike} CE | Entry {entry:.2f} | TP1 {tp1} | TP2 {tp2} | SL {sl}"
            active_check = df_trades[
                (df_trades["Strike"].astype(float) == float(strike)) &
                (df_trades["Type"] == "CALL") &
                (df_trades["Status"] == "✅ Active")
            ]
            if active_check.empty:
                new_entry = pd.DataFrame([{
                    "Time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "Type": "CALL",
                    "Strike": strike,
                    "Entry": entry,
                    "TP1": tp1,
                    "TP2": tp2,
                    "SL": sl,
                    "Status": "✅ Active"
                }])
                new_entry.to_csv(csv_file, mode="a", header=False, index=False)

    # BUY PUT
    elif condpe:
        strike = nearest_strike(atm)
        if strike_blocked(strike, "PUT"):
            strike = nearest_strike(atm + strike_step)  # one step ITM
        row_lkp = df_10[df_10["Strike"] == strike]
        if not row_lkp.empty:
            entry = float(row_lkp["PE_LTP"].iloc[0] or row_lkp["PE_mid"].iloc[0] or 0.0)
            tp1 = round(entry * 1.5, 2)
            tp2 = round(entry * 2.0, 2)
            sl = round(entry * 0.7, 2)
            suggestion = f"📌 PUT BUY {strike} PE | Entry {entry:.2f} | TP1 {tp1} | TP2 {tp2} | SL {sl}"
            active_check = df_trades[
                (df_trades["Strike"].astype(float) == float(strike)) &
                (df_trades["Type"] == "PUT") &
                (df_trades["Status"] == "✅ Active")
            ]
            if active_check.empty:
                new_entry = pd.DataFrame([{
                    "Time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "Type": "PUT",
                    "Strike": strike,
                    "Entry": entry,
                    "TP1": tp1,
                    "TP2": tp2,
                    "SL": sl,
                    "Status": "✅ Active"
                }])
                new_entry.to_csv(csv_file, mode="a", header=False, index=False)

    st.success(suggestion)

    # ---------- Update trade statuses & P&L ----------
    try:
        df_trades = pd.read_csv(csv_file)
    except Exception:
        df_trades = pd.DataFrame(columns=["Time", "Type", "Strike", "Entry", "TP1", "TP2", "SL", "Status"])

    pnl_list = []
    for i, r in df_trades.iterrows():
        try:
            strike_val = int(float(r["Strike"]))
        except Exception:
            strike_val = int(atm)
        typ = r["Type"]
        status = r.get("Status", "✅ Active")

        row_full = df_10[df_10["Strike"] == strike_val]
        if row_full.empty and "df" in locals():
            row_full = df[df["Strike"] == strike_val]

        if not row_full.empty:
            ltp = best_price(row_full.iloc[0], "CE" if typ == "CALL" else "PE")
        else:
            try:
                ltp = float(r["Entry"])
            except Exception:
                ltp = 0.0

        # progress status forward only
        if status not in ["🎯 Target 1 Hit", "🎯 Target 2 Hit", "❌ SL Hit"]:
            if ltp >= float(r["TP2"]):
                status = "🎯 Target 2 Hit"
            elif ltp >= float(r["TP1"]):
                status = "🎯 Target 1 Hit"
            elif ltp <= float(r["SL"]):
                status = "❌ SL Hit"
            else:
                status = "✅ Active"
            df_trades.at[i, "Status"] = status

        if status == "🎯 Target 1 Hit":
            exit_price = float(r["TP1"])
        elif status == "🎯 Target 2 Hit":
            exit_price = float(r["TP2"])
        elif status == "❌ SL Hit":
            exit_price = float(r["SL"])
        else:
            exit_price = ltp

        pnl = (exit_price - float(r["Entry"])) * lot_size
        pnl_list.append(pnl)

    if not df_trades.empty:
        df_trades["P&L"] = pnl_list
        df_trades["Cumulative P&L"] = df_trades["P&L"].cumsum()
        df_trades["Strike"] = df_trades["Strike"].astype(float)
        df_trades.to_csv(csv_file, index=False)

    st.dataframe(df_trades.tail(10), use_container_width=True)

# ---------- ATM Delta Projection ----------
with c3:
    st.markdown("#### ⚖️ ATM Delta Projection")
    with st.container(border=True):
        ce_ltp_atm = float(atm_row["CE_LTP"].iloc[0]) if not atm_row.empty else 0.0
        pe_ltp_atm = float(atm_row["PE_LTP"].iloc[0]) if not atm_row.empty else 0.0
        delta = st.slider("Delta factor (projection)", min_value=0.0, max_value=1.0, value=0.5, step=0.1)
        call_target = atm + (ce_ltp_atm * delta)
        put_target = atm - (pe_ltp_atm * delta)
        st.info(f"ATM = {int(atm)}\n\nCall move ≈ **{call_target:.2f}**\n\nPut move ≈ **{put_target:.2f}**")

# Focus window table
st.markdown("### 🔎 Focus Window (ATM ±5)")
st.dataframe(style_df(df_10[[
    "Strike","CE_OI","CE_OI_chg","CE_LTP","CE_mid","PE_mid","PE_LTP","PE_OI","PE_OI_chg","CE_SellerLossStarts@","PE_SellerLossStarts@","PCR"
]], atm), use_container_width=True)

# =========================
# Stored Data Section
# =========================
filename = f"{symbol}_option_data.csv"
row = {
    "Time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    "ATM_Straddle_NetCredit": net_credit,
    "Spot": spot,
    "CE_OI": float(atm_row["CE_OI"].iloc[0]) if not atm_row.empty else None,
    "PE_OI": float(atm_row["PE_OI"].iloc[0]) if not atm_row.empty else None,
    "CE_ChangeOI": float(atm_row["CE_OI_chg"].iloc[0]) if not atm_row.empty else None,
    "PE_ChangeOI": float(atm_row["PE_OI_chg"].iloc[0]) if not atm_row.empty else None,
    "CE_SellerLossStarts": float(atm_row["CE_SellerLossStarts@"].iloc[0]) if not atm_row.empty else None,
    "PE_SellerLossStarts": float(atm_row["PE_SellerLossStarts@"].iloc[0]) if not atm_row.empty else None
}

if os.path.exists(filename):
    try:
        df_stored = pd.read_csv(filename)
    except Exception:
        df_stored = pd.DataFrame()
    if df_stored.empty:
        pd.DataFrame([row]).to_csv(filename, index=False)
    else:
        # Append only if values changed and >= 5 minutes since last row
        try:
            last_time = datetime.strptime(str(df_stored.iloc[-1]["Time"]), "%Y-%m-%d %H:%M:%S")
        except Exception:
            last_time = datetime.now() - timedelta(hours=1)
        now = datetime.now()
        last_row = df_stored.iloc[-1].drop(labels=["Time"], errors="ignore")
        new_row = pd.Series(row).drop(labels=["Time"], errors="ignore")
        if not last_row.equals(new_row) and now - last_time >= timedelta(minutes=5):
            df_stored = pd.concat([df_stored, pd.DataFrame([row])], ignore_index=True)
            df_stored.to_csv(filename, index=False)
else:
    pd.DataFrame([row]).to_csv(filename, index=False)

# =========================
# Tabs
# =========================
tab1, tab2 = st.tabs(["📊 Live Analysis", "📂 Stored Data"])
with tab1:
    st.write("### 🔴 Live Market Analysis")
    st.write("Use **Auto-Guide** for quick trade ideas. Always validate prices & size before placing orders.")
    st.caption("Tip: Keep auto-refresh around 20–45s for responsive yet stable updates.")

with tab2:
    st.write("### 📂 Stored Data (CSV)")
    if os.path.exists(filename):
        stored_df = pd.read_csv(filename)
        st.dataframe(stored_df, use_container_width=True)

        # Prepare time axis
        if "Time" in stored_df.columns:
            try:
                stored_df["Time"] = pd.to_datetime(stored_df["Time"])
            except Exception:
                pass

        # Net Credit line chart
        st.write("#### 📉 ATM Straddle Net Credit")
        if "ATM_Straddle_NetCredit" in stored_df.columns:
            netc = stored_df[["Time", "ATM_Straddle_NetCredit"]].dropna()
            netc = netc.set_index("Time")
            st.line_chart(netc)

        # Spot Price with Seller Loss Zones
        st.write("#### 📈 Spot Price with Seller Loss Zones")
        fig = go.Figure()
        if {"Time", "Spot"}.issubset(stored_df.columns):
            fig.add_trace(go.Scatter(x=stored_df["Time"], y=stored_df["Spot"], mode="lines+markers",
                                     name="Spot Price", line=dict(color="cyan", width=2)))
        if "CE_SellerLossStarts" in stored_df.columns:
            fig.add_trace(go.Scatter(x=stored_df["Time"], y=stored_df["CE_SellerLossStarts"], mode="lines",
                                     name="CE Seller Loss", line=dict(color="red", dash="dash")))
        if "PE_SellerLossStarts" in stored_df.columns:
            fig.add_trace(go.Scatter(x=stored_df["Time"], y=stored_df["PE_SellerLossStarts"], mode="lines",
                                     name="PE Seller Loss", line=dict(color="green", dash="dash")))
        fig.update_layout(title="📊 Spot vs Seller Loss Zones", xaxis_title="Time", yaxis_title="Price",
                          template="plotly_dark", height=520, legend=dict(bgcolor="rgba(0,0,0,0)"),
                          yaxis=dict(tickformat="d"))
        st.plotly_chart(fig, use_container_width=True)

        # Graph 1: CE OI vs PE OI + Spot
        st.write("#### 🟠 CE OI & 🟣 PE OI with Spot")
        fig1 = make_subplots(specs=[[{"secondary_y": True}]])
        if "CE_OI" in stored_df.columns:
            fig1.add_trace(
                go.Scatter(x=stored_df["Time"], y=stored_df["CE_OI"], mode="lines", name="CE OI",
                           line=dict(color="orange", width=2), line_shape="spline"),
                secondary_y=False,
            )
        if "PE_OI" in stored_df.columns:
            fig1.add_trace(
                go.Scatter(x=stored_df["Time"], y=stored_df["PE_OI"], mode="lines", name="PE OI",
                           line=dict(color="purple", width=2), line_shape="spline"),
                secondary_y=False,
            )
        fig1.add_trace(
            go.Scatter(x=stored_df["Time"], y=stored_df["Spot"], mode="lines", name="Spot Price",
                       line=dict(color="cyan", width=2, dash="dot"), line_shape="spline"),
            secondary_y=True,
        )
        fig1.update_layout(title="CE OI & PE OI (with Spot)", xaxis_title="Time",
                           template="plotly_dark", height=520)
        fig1.update_yaxes(title_text="Open Interest", secondary_y=False)
        fig1.update_yaxes(title_text="Spot Price", secondary_y=True)
        st.plotly_chart(fig1, use_container_width=True)

        # Graph 2: Change OI + Spot
        st.write("#### 🔺 CE ΔOI & 🔻 PE ΔOI with Spot")
        fig2 = make_subplots(specs=[[{"secondary_y": True}]])
        if "CE_ChangeOI" in stored_df.columns:
            fig2.add_trace(
                go.Scatter(x=stored_df["Time"], y=stored_df["CE_ChangeOI"], mode="lines", name="CE Change OI",
                           line=dict(color="orange", width=2), line_shape="spline"),
                secondary_y=False,
            )
        if "PE_ChangeOI" in stored_df.columns:
            fig2.add_trace(
                go.Scatter(x=stored_df["Time"], y=stored_df["PE_ChangeOI"], mode="lines", name="PE Change OI",
                           line=dict(color="purple", width=2), line_shape="spline"),
                secondary_y=False,
            )
        fig2.add_trace(
            go.Scatter(x=stored_df["Time"], y=stored_df["Spot"], mode="lines", name="Spot Price",
                       line=dict(color="cyan", width=2, dash="dot"), line_shape="spline"),
            secondary_y=True,
        )
        fig2.update_layout(
            title="Change in OI with Spot",
            xaxis_title="Time", template="plotly_dark", height=520,
            legend=dict(bgcolor="rgba(0,0,0,0)")
        )
        fig2.update_yaxes(title_text="Change in OI", tickformat="d", secondary_y=False)
        fig2.update_yaxes(title_text="Spot Price", secondary_y=True)
        st.plotly_chart(fig2, use_container_width=True)

        # Graph 3: Seller Zones with Spot (clean)
        st.write("#### 🧱 Seller Zones (Overlay)")
        fig3 = go.Figure()
        if "CE_SellerLossStarts" in stored_df.columns:
            fig3.add_trace(
                go.Scatter(x=stored_df["Time"], y=stored_df["CE_SellerLossStarts"], mode="lines",
                           name="CE Seller Loss", line=dict(color="red"))
            )
        if "PE_SellerLossStarts" in stored_df.columns:
            fig3.add_trace(
                go.Scatter(x=stored_df["Time"], y=stored_df["PE_SellerLossStarts"], mode="lines",
                           name="PE Seller Loss", line=dict(color="green"))
            )
        fig3.add_trace(
            go.Scatter(x=stored_df["Time"], y=stored_df["Spot"], mode="lines",
                       name="Spot Price", line=dict(color="cyan", width=2))
        )
        fig3.update_layout(
            title="Spot vs Seller Loss Zones",
            xaxis_title="Time", yaxis_title="Price",
            template="plotly_dark", height=520,
            legend=dict(bgcolor="rgba(0,0,0,0)"),
            yaxis=dict(tickformat="d"),
        )
        st.plotly_chart(fig3, use_container_width=True)

        # Download helper
        st.download_button(
            label="⬇️ Download Stored Data CSV",
            data=stored_df.to_csv(index=False).encode("utf-8"),
            file_name=filename,
            mime="text/csv",
        )
    else:
        st.warning("No stored data found yet. It will populate automatically while the app runs.")
