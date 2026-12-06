import time
import gc
from datetime import datetime, timedelta
import pytz
import pandas as pd
import numpy as np
import requests
import yfinance as yf

# ==========================================
# 1. DHAN BROKER API सेटिंग्स (केवल लाइव डेटा के लिए)
# ==========================================
DHAN_CLIENT_ID = "यहाँ_अपनी_DHAN_CLIENT_ID_डालें"
DHAN_ACCESS_TOKEN = "यहाँ_अपना_DHAN_ACCESS_TOKEN_डालें"

# Nifty 50 Index की Dhan Security ID = "13"
NIFTY_SECURITY_ID = "13"
NIFTY_EXCHANGE_SEG = "IDX_I"
NIFTY_INSTRUMENT = "INDEX"

# ==========================================
# 2. पेपर ट्रेडिंग और रिस्क सेटिंग्स (असली पैसा नहीं लगेगा)
# ==========================================
CAPITAL = 20000.0           # ₹20,000 वर्चुअल पेपर कैपिटल (1x - बिना लेवरेज)
HARD_STOP_LOSS = -1000.0    # -₹1,000 हार्ड स्टॉप-लॉस (नुकसान में SL नहीं हिलेगा)
TRAIL_START_PROFIT = 500.0  # +₹500 मुनाफ़े के बाद ट्रेलिंग SL चालू होगा
TRAIL_STEP = 250.0          # मुनाफ़ा बढ़ने पर ₹250 के अंतर से SL ऊपर खिसकेगा

IST = pytz.timezone('Asia/Kolkata')
LOG_FILE = "nifty_hisab.txt"

current_capital = CAPITAL
last_reset_date = None
last_heartbeat_minute = -1

pos = {
    "in_trade": False,
    "side": None,
    "entry": 0.0,
    "qty": 0.0,
    "sl_pnl": HARD_STOP_LOSS,
    "peak_pnl": 0.0,
    "last_candle": None
}

# ==========================================
# 3. हिसाब लिखने और डेली रीसेट फ़ंक्शन
# ==========================================
def log_message(msg):
    now_str = datetime.now(IST).strftime('%Y-%m-%d %H:%M:%S')
    line = f"[{now_str}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception as e:
        print(f"Log write warning: {e}", flush=True)

def check_daily_reset():
    global current_capital, last_reset_date
    now = datetime.now(IST)
    today_str = now.strftime('%Y-%m-%d')
    if now.hour == 16 and 0 <= now.minute <= 2 and last_reset_date != today_str:
        current_capital = CAPITAL
        last_reset_date = today_str
        try:
            with open(LOG_FILE, "w", encoding="utf-8") as f:
                f.write(f"=== नया Nifty 50 पेपर सेशन ({today_str} 4:00 PM) | कैपिटल: ₹{CAPITAL} ===\n")
        except Exception:
            pass
        log_message("🔄 Nifty 50 डेली पेपर रीसेट पूरा हुआ।")

# ==========================================
# 4. भारतीय मार्केट न्यूज़ फ़िल्टर
# ==========================================
def is_nifty_news_time():
    now = datetime.now(IST)
    if now.hour == 9 and 15 <= now.minute <= 25:
        return True
    if now.hour == 10 and 0 <= now.minute <= 15:
        return True
    return False

# ==========================================
# 5. सीधा DHAN BROKER से रियल-टाइम 5-मिनट कैंडल डेटा
# ==========================================
def get_dhan_nifty_data():
    try:
        headers = {
            "access-token": DHAN_ACCESS_TOKEN,
            "client-id": DHAN_CLIENT_ID,
            "Content-Type": "application/json"
        }
        now = datetime.now(IST)
        from_date = (now - timedelta(days=5)).strftime('%Y-%m-%d 09:15:00')
        to_date = now.strftime('%Y-%m-%d %H:%M:%S')

        payload = {
            "securityId": NIFTY_SECURITY_ID,
            "exchangeSegment": NIFTY_EXCHANGE_SEG,
            "instrument": NIFTY_INSTRUMENT,
            "interval": "5",
            "oi": False,
            "fromDate": from_date,
            "toDate": to_date
        }

        res = requests.post("https://api.dhan.co/v2/charts/intraday", json=payload, headers=headers, timeout=8)
        if res.status_code == 200:
            data = res.json()
            if "close" in data and len(data["close"]) >= 205:
                df = pd.DataFrame({
                    "Open": data["open"],
                    "High": data["high"],
                    "Low": data["low"],
                    "Close": data["close"],
                    "Timestamp": data["timestamp"]
                })
                df["Datetime"] = pd.to_datetime(df["Timestamp"], unit="s").dt.tz_localize("UTC").dt.tz_convert(IST)
                df = df.set_index("Datetime")[["Open", "High", "Low", "Close"]].astype(float).dropna()
                return df
    except Exception:
        pass

    # बैकअप सुरक्षा: यदि Dhan टोकन एक्सपायर हो जाए तो बॉट रुके नहीं
    try:
        ticker = yf.Ticker("^NSEI")
        df = ticker.history(period="5d", interval="5m", timeout=8)
        if df is not None and not df.empty:
            df = df[["Open", "High", "Low", "Close"]].astype(float).dropna()
            if len(df) >= 205:
                return df
    except Exception as e:
        log_message(f"⚠️ डेटा री-कनेक्ट प्रयास: {e}")
    return None

# ==========================================
# 6. इंडिकेटर्स और साइडवेज मार्केट फ़िल्टर
# ==========================================
def calculate_indicators(df):
    df = df.copy()
    df['SMA_18'] = df['Close'].rolling(window=18).mean()
    df['EMA_20'] = df['Close'].ewm(span=20, adjust=False).mean()
    df['EMA_200'] = df['Close'].ewm(span=200, adjust=False).mean()
    bb_mid = df['Close'].rolling(window=20).mean()
    bb_std = df['Close'].rolling(window=20).std()
    df['BB_UPPER'] = bb_mid + (2 * bb_std)
    df['BB_LOWER'] = bb_mid - (2 * bb_std)
    return df

def is_market_sideways(c3):
    if c3['Close'] <= 0:
        return True
    bb_width_pct = ((c3['BB_UPPER'] - c3['BB_LOWER']) / c3['Close']) * 100
    ma_gap_pct = (abs(c3['EMA_20'] - c3['SMA_18']) / c3['Close']) * 100

    if bb_width_pct < 0.35 or ma_gap_pct < 0.04:
        return True
    return False

# ==========================================
# 7. पूर्ण SMC (BOS + Order Block + FVG + Liquidity Sweep)
# ==========================================
def check_full_smc_setup(df):
    c1 = df.iloc[-4]
    c2 = df.iloc[-3]
    c3 = df.iloc[-2] # पूरी तरह बंद हो चुकी कैंडल

    if pd.isna(c3['SMA_18']) or pd.isna(c3['EMA_200']) or pd.isna(c3['BB_UPPER']):
        return None

    if is_market_sideways(c3):
        return None

    prev_swing_high = df['High'].iloc[-15:-3].max()
    prev_swing_low = df['Low'].iloc[-15:-3].min()

    bull_bos = c3['Close'] > prev_swing_high
    bear_bos = c3['Close'] < prev_swing_low

    bull_sweep = (c1['Low'] < prev_swing_low) or (c2['Low'] < prev_swing_low)
    bear_sweep = (c1['High'] > prev_swing_high) or (c2['High'] > prev_swing_high)

    bull_fvg = c3['Low'] > c1['High']
    bear_fvg = c3['High'] < c1['Low']

    bull_ob = (c1['Close'] < c1['Open']) and (c2['Close'] > c2['Open']) and (c3['Close'] > c1['High'])
    bear_ob = (c1['Close'] > c1['Open']) and (c2['Close'] < c2['Open']) and (c3['Close'] < c1['Low'])

    buy_cond = (
        c3['Close'] > c3['EMA_200'] and
        c3['EMA_20'] > c3['SMA_18'] and
        c3['Close'] > c3['SMA_18'] and
        c3['Close'] < c3['BB_UPPER'] and
        (bull_bos or bull_sweep) and
        bull_ob and
        bull_fvg
    )

    sell_cond = (
        c3['Close'] < c3['EMA_200'] and
        c3['EMA_20'] < c3['SMA_18'] and
        c3['Close'] < c3['SMA_18'] and
        c3['Close'] > c3['BB_LOWER'] and
        (bear_bos or bear_sweep) and
        bear_ob and
        bear_fvg
    )

    if buy_cond:
        return "BUY"
    elif sell_cond:
        return "SELL"
    return None

# ==========================================
# 8. मुख्य पेपर ट्रेडिंग लूप (Dhan Direct Data)
# ==========================================
def run_nifty_bot():
    global current_capital, pos, last_heartbeat_minute
    log_message("🟢 100% READY: Dhan Direct Data Paper Trading Bot (पूर्ण SMC + OB + FVG) शुरू!")

    loop_count = 0

    while True:
        try:
            check_daily_reset()
            now = datetime.now(IST)

            if now.minute in [0, 30] and last_heartbeat_minute != now.minute:
                last_heartbeat_minute = now.minute
                log_message(f"💓 बॉट सक्रिय है | पेपर कैपिटल: ₹{current_capital:.2f} | ओपन ट्रेड: {pos['in_trade']}")

            if is_nifty_news_time():
                time.sleep(10)
                continue

            df = get_dhan_nifty_data()
            if df is None:
                time.sleep(5)
                continue

            df = calculate_indicators(df)
            ltp = float(df['Close'].iloc[-1])
            closed_candle_time = str(df.index[-2])

            if pos["in_trade"]:
                pnl = (ltp - pos["entry"]) * pos["qty"] if pos["side"] == "BUY" else (pos["entry"] - ltp) * pos["qty"]

                if pnl >= TRAIL_START_PROFIT and pnl > pos["peak_pnl"]:
                    pos["peak_pnl"] = pnl
                    new_sl = pnl - TRAIL_STEP
                    if new_sl > pos["sl_pnl"]:
                        pos["sl_pnl"] = new_sl
                        log_message(f"[NIFTY PAPER] 📈 Trailing SL अपडेट: ₹{pos['sl_pnl']:.2f} (P&L: ₹{pnl:.2f})")

                if pnl <= pos["sl_pnl"]:
                    current_capital += pnl
                    log_message(f"[NIFTY PAPER] 🛑 ट्रेड बंद ({pos['side']}) | Exit: {ltp:.2f} | P&L: ₹{pnl:.2f} | कुल कैपिटल: ₹{current_capital:.2f}")
                    pos = {
                        "in_trade": False,
                        "side": None,
                        "entry": 0.0,
                        "qty": 0.0,
                        "sl_pnl": HARD_STOP_LOSS,
                        "peak_pnl": 0.0,
                        "last_candle": closed_candle_time
                    }

            else:
                if pos["last_candle"] != closed_candle_time:
                    if current_capital <= 1000:
                        log_message("⚠️ पेपर कैपिटल ₹1000 से कम बचा है, ट्रेड रोका गया।")
                        time.sleep(60)
                        continue

                    signal = check_full_smc_setup(df)
                    if signal in ["BUY", "SELL"]:
                        qty = current_capital / ltp
                        pos = {
                            "in_trade": True,
                            "side": signal,
                            "entry": ltp,
                            "qty": qty,
                            "sl_pnl": HARD_STOP_LOSS,
                            "peak_pnl": 0.0,
                            "last_candle": closed_candle_time
                        }
                        log_message(f"[NIFTY PAPER] ✅ नया {signal} ट्रेड (SMC+OB+FVG) | Entry: {ltp:.2f} | कैपिटल: ₹{current_capital:.2f} | Hard SL: ₹{HARD_STOP_LOSS}")
                    else:
                        pos["last_candle"] = closed_candle_time

            del df
            loop_count += 1
            if loop_count >= 50:
                gc.collect()
                loop_count = 0

            time.sleep(3 if pos["in_trade"] else 6)

        except Exception as e:
            log_message(f"⚠️ सुरक्षित रिकवरी (त्रुटि): {e}")
            time.sleep(5)

if __name__ == "__main__":
    run_nifty_bot()
