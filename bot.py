import os
import io
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
import ccxt
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import telebot
from telebot import types

# 1. СЕРВЕР ДЛЯ RENDER И CRON-JOB.ORG
class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")
    def log_message(self, format, *args):
        pass

threading.Thread(
    target=lambda: HTTPServer(('0.0.0.0', int(os.environ.get('PORT', 10000))), HealthHandler).serve_forever(),
    daemon=True
).start()

# 2. НАСТРОЙКИ TELEGRAM И ФЬЮЧЕРСОВ OKX
TG_TOKEN = os.environ['TG_TOKEN'].strip()
bot = telebot.TeleBot(TG_TOKEN)
exchange = ccxt.okx({'options': {'defaultType': 'swap'}})

def fmt_price(p):
    p = float(p)
    if p >= 1000:
        return f"{p:,.1f}".replace(",", " ")
    elif p >= 10:
        return f"{p:.3f}".rstrip('0').rstrip('.')
    elif p >= 0.1:
        return f"{p:.4f}".rstrip('0').rstrip('.')
    else:
        return f"{p:.6f}".rstrip('0').rstrip('.')

def fmt_usd(val):
    if val >= 1_000_000:
        return f"${val/1_000_000:.2f}M"
    elif val >= 1_000:
        return f"${val/1_000:.0f}K"
    return f"${val:.0f}"
# 3. ЯДРО РЕНТГЕНА СТАКАНА И ЛЕНТЫ СДЕЛОК
def build_orderbook_xray(raw_ticker):
    symbol = f"{raw_ticker}/USDT:USDT"
    ob = exchange.fetch_order_book(symbol, limit=200)
    ticker = exchange.fetch_ticker(symbol)
    curr_price = float(ticker['last'])

    bids = pd.DataFrame(ob['bids'], columns=['price', 'amount'])
    asks = pd.DataFrame(ob['asks'], columns=['price', 'amount'])
    bids['usd'] = bids['price'] * bids['amount']
    asks['usd'] = asks['price'] * asks['amount']

    bids_near = bids[bids['price'] >= curr_price * 0.97].copy()
    asks_near = asks[asks['price'] <= curr_price * 1.03].copy()

    total_bid_usd = bids_near['usd'].sum()
    total_ask_usd = asks_near['usd'].sum()
    total_vol = total_bid_usd + total_ask_usd
    bid_pct = (total_bid_usd / total_vol * 100) if total_vol > 0 else 50.0
    ask_pct = 100.0 - bid_pct

    top_bids = bids_near.nlargest(3, 'usd')
    top_asks = asks_near.nlargest(3, 'usd')

    trades = exchange.fetch_trades(symbol, limit=100)
    buy_market_usd = sum(float(t['cost']) for t in trades if t['side'] == 'buy')
    sell_market_usd = sum(float(t['cost']) for t in trades if t['side'] == 'sell')
    delta_usd = buy_market_usd - sell_market_usd

    fig, ax = plt.subplots(figsize=(11, 6), facecolor='#131722')
    ax.set_facecolor('#131722')

    b_sorted = bids_near.sort_values('price', ascending=False)
    b_sorted['cum_usd'] = b_sorted['usd'].cumsum() / 1000.0
    a_sorted = asks_near.sort_values('price', ascending=True)
    a_sorted['cum_usd'] = a_sorted['usd'].cumsum() / 1000.0

    ax.fill_between(b_sorted['price'], b_sorted['cum_usd'], color='#089981', alpha=0.25)
    ax.plot(b_sorted['price'], b_sorted['cum_usd'], color='#00e676', linewidth=2, label='Спрос (Bids)')

    ax.fill_between(a_sorted['price'], a_sorted['cum_usd'], color='#f23645', alpha=0.25)
    ax.plot(a_sorted['price'], a_sorted['cum_usd'], color='#ff5252', linewidth=2, label='Предложение (Asks)')

    if not top_bids.empty:
        best_bid = top_bids.iloc[0]
        ax.axvline(best_bid['price'], color='#00e676', linestyle='--', linewidth=1.3)
        ax.text(best_bid['price'], ax.get_ylim()[1]*0.85, f" 🛡 Стена {fmt_usd(best_bid['usd'])}", color='#00e676', fontsize=9, fontweight='bold')

    if not top_asks.empty:
        best_ask = top_asks.iloc[0]
        ax.axvline(best_ask['price'], color='#ff5252', linestyle='--', linewidth=1.3)
        ax.text(best_ask['price'], ax.get_ylim()[1]*0.75, f" 🧱 Стена {fmt_usd(best_ask['usd'])}", color='#ff5252', fontsize=9, fontweight='bold')

    ax.axvline(curr_price, color='#ffd600', linestyle=':', linewidth=1.5, label=f'Цена {fmt_price(curr_price)}')
    ax.set_title(f"{raw_ticker}/USDT (OKX Futures) | Рентген стакана ±3% (@malinsco)", color='white', fontsize=12, pad=12)
    ax.set_ylabel("Объём в стакане (тыс. $)", color='#b2b5be')
    ax.tick_params(colors='#b2b5be')
    ax.grid(color='#202530', linestyle='-', linewidth=0.6)
    ax.legend(facecolor='#1e222d', edgecolor='#2a2e39', labelcolor='white')

    buf = io.BytesIO()
    fig.savefig(buf, format='png', bbox_inches='tight', dpi=150)
    plt.close(fig)
    buf.seek(0)
    if bid_pct >= 60 and delta_usd > 0:
        verdict = "🟢 <b>Сильный бычий перекос:</b> в стакане доминируют лимитные покупатели, и по рынку активно выкупают. Хорошая поддержка снизу."
    elif ask_pct >= 60 and delta_usd < 0:
        verdict = "🔴 <b>Медвежье давление:</b> сверху стоят плотные лимитные плиты продавцов, плюс идут рыночные продажи."
    elif bid_pct >= 60 and delta_usd < 0:
        verdict = "⚖️ <b>Поглощение (Абсорбция):</b> продавцы льют по рынку, но снизу их встречают крупные лимитные стенки покупателей."
    else:
        verdict = "⚪️ <b>Баланс в стакане:</b> явного перекоса китов нет, рынок ждёт импульс или новость."

    lines = [
        f"🩻 <b>РЕНТГЕН СТАКАНА | {raw_ticker}/USDT (OKX Perp)</b>",
        f"💵 <b>Текущая цена:</b> <code>{fmt_price(curr_price)}$</code>\n",
        f"⚖️ <b>Дисбаланс стакана (±3%):</b>",
        f"🟢 Покупатели: <b>{bid_pct:.1f}%</b> ({fmt_usd(total_bid_usd)})",
        f"🔴 Продавцы: <b>{ask_pct:.1f}%</b> ({fmt_usd(total_ask_usd)})\n",
        f"🧱 <b>Крупнейшие стенки продавцов (Сопротивление):</b>"
    ]
    for _, r in top_asks.iterrows():
        dist = (r['price'] - curr_price) / curr_price * 100
        lines.append(f"• <code>{fmt_price(r['price'])}</code> (+{dist:.2f}%) — <b>{fmt_usd(r['usd'])}</b>")

    lines.append(f"\n🛡 <b>Крупнейшие стенки покупателей (Поддержка):</b>")
    for _, r in top_bids.iterrows():
        dist = (curr_price - r['price']) / curr_price * 100
        lines.append(f"• <code>{fmt_price(r['price'])}</code> (-{dist:.2f}%) — <b>{fmt_usd(r['usd'])}</b>")

    delta_icon = "🟢" if delta_usd >= 0 else "🔴"
    lines.append(f"\n⚡ <b>Лента (100 сделок):</b> {delta_icon} Дельта <code>{'+' if delta_usd>=0 else ''}{fmt_usd(abs(delta_usd))}</code>")
    lines.append(f"🤖 <b>Вердикт ИИ:</b> <i>{verdict}</i>")

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔄 Обновить рентген", callback_data=f"xray:{raw_ticker}"))
    return buf, "\n".join(lines), kb

@bot.message_handler(commands=['start'])
def start_cmd(message):
    bot.send_message(
        message.chat.id,
        "🩻 Привет! Я <b>Рентген Биржевого Стакана</b> канала @malinsco.\n\n"
        "Напиши тикер любой фьючерсной монеты на OKX (например: <code>BTC</code>, <code>SOL</code>, <code>ETH</code>, <code>SUI</code>), и я покажу:\n"
        "• Где стоят <b>китовые стенки</b> на покупку и продажу\n"
        "• Перекос стакана в процентах\n"
        "• Кто прямо сейчас давит по рынку (дельта сделок)",
        parse_mode="HTML"
    )

@bot.callback_query_handler(func=lambda call: call.data.startswith("xray:"))
def refresh_xray(call):
    raw_ticker = call.data.split(":")[1]
    bot.answer_callback_query(call.id, f"Сканирую стакан {raw_ticker}...")
    try:
        photo, text, kb = build_orderbook_xray(raw_ticker)
        bot.delete_message(call.message.chat.id, call.message.message_id)
        bot.send_photo(call.message.chat.id, photo, caption=text, parse_mode="HTML", reply_markup=kb)
    except Exception:
        bot.send_message(call.message.chat.id, f"❌ Не удалось обновить стакан для {raw_ticker}.")

@bot.message_handler(func=lambda m: True)
def handle_ticker(message):
    raw = message.text.strip().upper().replace("/USDT", "").replace("USDT", "")
    if not raw.isalnum() or len(raw) > 10:
        bot.send_message(message.chat.id, "Напиши короткий тикер монеты, например: <code>BTC</code> или <code>SOL</code>", parse_mode="HTML")
        return
    wait = bot.send_message(message.chat.id, f"🩻 Сканирую фьючерсный стакан OKX для <b>{raw}/USDT</b>...", parse_mode="HTML")
    try:
        photo, text, kb = build_orderbook_xray(raw)
        bot.delete_message(message.chat.id, wait.message_id)
        bot.send_photo(message.chat.id, photo, caption=text, parse_mode="HTML", reply_markup=kb)
    except Exception:
        bot.edit_message_text(
            f"❌ Не нашел фьючерс <b>{raw}/USDT</b> на OKX. Попробуй популярную монету (например, <code>BTC</code>, <code>ETH</code>, <code>SOL</code>).",
            message.chat.id, wait.message_id, parse_mode="HTML"
        )

bot.infinity_polling(timeout=15, long_polling_timeout=15)
