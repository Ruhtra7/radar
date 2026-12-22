#!/usr/bin/env python3
"""Radar: alertas de geopolítica, preços e cripto no Telegram (só biblioteca padrão).

Uso:
  python3 radar.py --chat-id   mostra o ID do seu chat (mande "oi" ao bot antes)
  python3 radar.py --teste     imprime os alertas na tela, sem enviar nem gravar
  python3 radar.py             roda continuamente
"""
import functools, hashlib, html, json, os, re, sqlite3, sys, time, unicodedata
import urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

# ===================== CONFIGURAÇÃO =====================
INTERVALO = 60        # segundos entre ciclos
NOTA_MINIMA = 3       # suba se chegar alerta demais
MAX_POR_CICLO = 8
IDADE_MAXIMA_H = 6    # ignora notícia mais velha que isso

FEEDS = {
    "BBC World": "https://feeds.bbci.co.uk/news/world/rss.xml",
    "Al Jazeera": "https://www.aljazeera.com/xml/rss/all.xml",
    "France 24": "https://www.france24.com/en/rss",
    "CNBC": "https://www.cnbc.com/id/100727362/device/rss/rss.html",
    "CoinDesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "Cointelegraph": "https://cointelegraph.com/rss",
    "BBC Brasil": "https://feeds.bbci.co.uk/portuguese/rss.xml",
    "G1 Mundo": "https://g1.globo.com/rss/g1/mundo/",
    "G1 Economia": "https://g1.globo.com/rss/g1/economia/",
    "InfoMoney": "https://www.infomoney.com.br/feed/",
    "Cointelegraph Brasil": "https://br.cointelegraph.com/rss",
    "Portal do Bitcoin": "https://portaldobitcoin.uol.com.br/feed/",
}

# termo -> peso (acentos são ignorados). "*" no fim = prefixo.
PALAVRAS = {
    # geopolítica
    "declara guerra": 5, "guerra": 2, "nuclear*": 3, "invasao": 4, "invade*": 4,
    "missil": 2, "misseis": 2, "bombardei*": 2, "ataque aereo": 2, "ataques aereos": 2,
    "sancao": 3, "sancoes": 3, "tarifaco": 3, "tarifas de importacao": 3,
    "golpe de estado": 4, "lei marcial": 4, "cessar-fogo": 3, "estreito de ormuz": 4,
    "taiwan": 2, "opep": 2, "assassinad*": 2, "estado de emergencia": 3,
    # cripto
    "hack*": 3, "invasao hacker": 2, "exploit*": 3, "perde paridade": 5, "depeg*": 5,
    "insolven*": 4, "falencia": 3, "suspende saques": 5, "bloqueia saques": 5,
    "sec": 1, "etf*": 2, "proibe": 2, "proibicao": 2, "uniswap": 2, "okx": 3, "stablecoin*": 1,
    # inglês (termos iguais aos de cima não se repetem)
    "declares war": 5, "invasion": 4, "missile*": 2, "airstrike*": 2, "sanction*": 3,
    "tariff*": 2, "coup": 4, "martial law": 4, "ceasefire": 3, "strait of hormuz": 4,
    "opec": 2, "assassinat*": 4, "state of emergency": 3, "insolvency": 4, "bankruptcy": 3,
    "halts withdrawals": 5, "ban": 2, "bans": 2,
    # intensificador
    "urgente": 2, "breaking": 2,
}

# nome: (fonte, código, variação % em ~1h que dispara)
ATIVOS = {
    "BTC": ("okx", "BTC-USDT", 2.0),
    "ETH": ("okx", "ETH-USDT", 3.0),
    "Dólar (R$)": ("yahoo", "BRL=X", 0.8),
    "Ibovespa": ("yahoo", "^BVSP", 1.2),
    "S&P 500": ("yahoo", "^GSPC", 1.0),
    "Petróleo Brent": ("yahoo", "BZ=F", 2.0),
}
# ========================================================

BANCO = Path(__file__).with_name("radar.db")


def carregar_env():
    arq = Path(__file__).with_name(".env")
    if arq.exists():
        for linha in arq.read_text(encoding="utf-8").splitlines():
            if "=" in linha and not linha.lstrip().startswith("#"):
                k, v = linha.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def baixar(url, dados=None):
    req = urllib.request.Request(url, data=dados, headers={"User-Agent": "Mozilla/5.0 radar"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read(5_000_000)


def normalizar(t):
    return unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower()


def pontuar(texto):
    t, nota, achados = normalizar(texto), 0, []
    for termo, peso in PALAVRAS.items():
        base = normalizar(termo.rstrip("*"))
        fim = r"\w*" if termo.endswith("*") else r"\b"
        if re.search(r"\b" + re.escape(base) + fim, t):
            nota += peso
            achados.append(termo.rstrip("*"))
    return nota, achados


FONTES_PT = {"BBC Brasil", "G1 Mundo", "G1 Economia", "InfoMoney",
             "Cointelegraph Brasil", "Portal do Bitcoin"}


@functools.lru_cache(maxsize=500)
def _traduzir(texto):
    q = urllib.parse.urlencode({"client": "gtx", "sl": "auto", "tl": "pt", "dt": "t", "q": texto})
    d = json.loads(baixar("https://translate.googleapis.com/translate_a/single?" + q))
    return "".join(parte[0] for parte in d[0] if parte[0])


def traduzir(texto):
    """Se a tradução falhar, devolve o original: o alerta não pode se perder."""
    try:
        return _traduzir(texto) or texto
    except Exception as e:
        print(f"[aviso] tradução: {e}", file=sys.stderr)
        return texto


def ler_feed(xml):
    for item in ET.fromstring(xml).iter("item"):
        titulo = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        try:
            data = parsedate_to_datetime(item.findtext("pubDate"))
            if data.tzinfo is None:
                data = data.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            data = None
        if titulo and link:
            yield titulo, link, data


def precos(fonte, codigo):
    """Lista [(timestamp_s, preço)] em ordem crescente, velas de 5 min."""
    if fonte == "okx":
        d = json.loads(baixar(f"https://www.okx.com/api/v5/market/candles?instId={codigo}&bar=5m&limit=20"))
        return sorted((int(v[0]) // 1000, float(v[4])) for v in d["data"])
    cod = urllib.parse.quote(codigo)
    d = json.loads(baixar(f"https://query1.finance.yahoo.com/v8/finance/chart/{cod}?interval=5m&range=1d"))
    r = d["chart"]["result"][0]
    fech = r["indicators"]["quote"][0]["close"]
    return [(t, p) for t, p in zip(r.get("timestamp", []), fech) if p is not None]


def variacao_1h(serie, agora):
    """None se o mercado estiver parado ou sem histórico suficiente."""
    if not serie or agora - serie[-1][0] > 1800:
        return None
    ultimo_t, ultimo = serie[-1]
    janela = [p for t, p in serie if ultimo_t - 3600 <= t < ultimo_t]
    if not janela:
        return None
    return (ultimo / janela[0] - 1) * 100, ultimo


def abrir_banco(caminho):
    db = sqlite3.connect(caminho)
    db.execute("CREATE TABLE IF NOT EXISTS visto(chave TEXT PRIMARY KEY, quando REAL)")
    return db


def ja_visto(db, chave, validade=None):
    r = db.execute("SELECT quando FROM visto WHERE chave=?", (chave,)).fetchone()
    return bool(r) and (validade is None or time.time() - r[0] < validade)


def marcar(db, chave):
    db.execute("INSERT OR REPLACE INTO visto VALUES(?,?)", (chave, time.time()))
    db.commit()


def alertas_noticias(db, agora):
    saida, neste_ciclo = [], set()
    for fonte, url in FEEDS.items():
        try:
            itens = list(ler_feed(baixar(url)))
        except Exception as e:
            print(f"[aviso] {fonte}: {e}", file=sys.stderr)
            continue
        for titulo, link, data in itens:
            chave = hashlib.sha1(normalizar(titulo).encode()).hexdigest()
            if chave in neste_ciclo or ja_visto(db, chave):
                continue
            if data and agora - data.timestamp() > IDADE_MAXIMA_H * 3600:
                continue
            neste_ciclo.add(chave)
            nota, achados = pontuar(titulo)
            if nota >= NOTA_MINIMA:
                icone = "🔴" if nota >= 5 else "🟡"
                saida.append((nota, chave, icone, titulo, fonte, link))
    prontos = []  # traduz só o que vai ser enviado
    for _, chave, icone, titulo, fonte, link in sorted(saida, reverse=True)[:MAX_POR_CICLO]:
        if fonte not in FONTES_PT:
            titulo = traduzir(titulo)
        prontos.append((chave, f"{icone} <b>{html.escape(titulo)}</b>\n{fonte}\n{html.escape(link)}"))
    return prontos


def alertas_precos(db, agora):
    saida = []
    for nome, (fonte, codigo, limite) in ATIVOS.items():
        try:
            res = variacao_1h(precos(fonte, codigo), agora)
        except Exception as e:
            print(f"[aviso] {nome}: {e}", file=sys.stderr)
            continue
        if res is None or abs(res[0]) < limite:
            continue
        var, preco = res
        chave = f"preco:{nome}:{'alta' if var > 0 else 'queda'}"
        if not ja_visto(db, chave, validade=3600):
            icone = "📈" if var > 0 else "📉"
            saida.append((chave, f"{icone} <b>{html.escape(nome)} {var:+.2f}% em 1h</b>\nAgora: {preco:,.2f}"))
    return saida


def telegram(metodo, **params):
    token = os.environ["TELEGRAM_TOKEN"]
    dados = urllib.parse.urlencode(params).encode() if params else None
    try:
        return json.loads(baixar(f"https://api.telegram.org/bot{token}/{metodo}", dados))
    except Exception as e:  # nunca imprimir a URL: ela contém o token
        raise RuntimeError(f"Telegram {metodo} falhou: {type(e).__name__} {getattr(e, 'code', '')}") from None


def informar_chat_id():
    """Primeira configuração: manda ao dono o ID do chat, sem expô-lo no log público."""
    bot = telegram("getMe")["result"]["username"]
    updates = telegram("getUpdates")["result"]
    chats = {u["message"]["chat"]["id"] for u in updates
             if u.get("message", {}).get("chat", {}).get("type") == "private"}
    print(f"Bot do token: @{bot} | atualizações: {len(updates)} | conversas privadas: {len(chats)}")
    if len(chats) != 1:
        sys.exit("Mande 'oi' ao seu bot no Telegram (só você) e rode de novo.")
    chat = chats.pop()
    telegram("sendMessage", chat_id=chat,
             text=f"Seu ID é {chat}\nCrie o secret TELEGRAM_CHAT_ID no GitHub com esse número.")


def ciclo(db, enviar):
    agora = datetime.now(timezone.utc).timestamp()
    fila = alertas_precos(db, agora) + alertas_noticias(db, agora)
    for chave, msg in fila[:MAX_POR_CICLO]:
        try:
            enviar(msg)
            marcar(db, chave)
        except Exception as e:  # fica na fila para o próximo ciclo
            print(f"[erro] {e}", file=sys.stderr)


def main():
    carregar_env()
    if "--chat-id" in sys.argv:
        for u in telegram("getUpdates")["result"]:
            if "message" in u:
                print(u["message"]["chat"]["id"])
        return
    if "--teste" in sys.argv:
        ciclo(abrir_banco(":memory:"), lambda m: print(m, "\n"))
        return
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not chat and os.environ.get("GITHUB_ACTIONS"):
        if os.environ.get("GITHUB_EVENT_NAME") in ("workflow_dispatch", "push"):
            informar_chat_id()
        return  # agendamento antes da configuração terminar: não faz nada
    chat = os.environ["TELEGRAM_CHAT_ID"]
    os.environ["TELEGRAM_TOKEN"]
    db = abrir_banco(BANCO)
    enviar = lambda m: telegram("sendMessage", chat_id=chat, text=m, parse_mode="HTML")
    if "--uma-vez" in sys.argv:  # modo GitHub Actions
        if os.environ.get("GITHUB_EVENT_NAME") in ("workflow_dispatch", "push"):
            enviar("✅ Radar ligado.")
        ciclo(db, enviar)
        return
    enviar("✅ Radar ligado.")
    while True:
        ciclo(db, enviar)
        time.sleep(INTERVALO)


if __name__ == "__main__":
    main()
