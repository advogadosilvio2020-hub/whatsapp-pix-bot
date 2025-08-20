#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
whatsapp_bot.py — FastAPI webhook para WhatsApp Cloud API + Pagar.me (v5)
Fluxo:
- Usuário envia "pix <valor>" no WhatsApp
- Criamos o pedido PIX na Pagar.me
- Respondemos com: pedido criado, valor, dados do pagador e STATUS (PENDENTE)
- Enviamos o CÓDIGO COPIA-E-COLA (sem título) e o QR CODE como imagem
- Quando a Pagar.me avisar via webhook que PAGOU, enviamos nova mensagem "PAGO ✅"

Variáveis de ambiente:
  SECRET_KEY              -> chave Pagar.me (sk_xxx)
  WHATSAPP_TOKEN          -> token Bearer da WhatsApp Cloud API
  WHATSAPP_PHONE_ID       -> phone_number_id
  WHATSAPP_VERIFY_TOKEN   -> token de verificação do webhook (definido por você)
  PAGARME_WEBHOOK_SECRET  -> (opcional) segredo para verificar assinatura do webhook
  DATABASE_PATH           -> caminho do SQLite, padrão: ./data.db

Execução (produção):
  uvicorn whatsapp_bot:app --host 0.0.0.0 --port 8000
"""
import os, io, re, base64, hmac, hashlib, json, sqlite3, datetime
from typing import Optional

import requests
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import PlainTextResponse, JSONResponse
from dotenv import load_dotenv
import qrcode

load_dotenv()

# ===== Config =====
PAGARME_BASE = "https://api.pagar.me/core/v5"
SECRET_KEY = os.getenv("SECRET_KEY", "").strip()

WABA_TOKEN = os.getenv("WHATSAPP_TOKEN", "").strip()
WABA_PHONE_ID = os.getenv("WHATSAPP_PHONE_ID", "").strip()
WABA_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "").strip()
PAGARME_WEBHOOK_SECRET = os.getenv("PAGARME_WEBHOOK_SECRET", "").strip()
DB_PATH = os.getenv("DATABASE_PATH", "./data.db")

WABA_GRAPH = f"https://graph.facebook.com/v20.0/{WABA_PHONE_ID}"
WABA_HEADERS = {"Authorization": f"Bearer {WABA_TOKEN}"}

# ===== DB =====
def db_init():
    con = sqlite3.connect(DB_PATH)
    con.execute("""CREATE TABLE IF NOT EXISTS orders (
        order_id TEXT PRIMARY KEY,
        wa_to TEXT NOT NULL,
        payer_name TEXT,
        payer_document TEXT,
        amount_cents INTEGER,
        created_at TEXT
    )""")
    con.commit()
    con.close()

def db_upsert_order(order_id: str, wa_to: str, amount_cents: int, payer_name: str, payer_document: str):
    con = sqlite3.connect(DB_PATH)
    con.execute("""INSERT OR REPLACE INTO orders(order_id, wa_to, payer_name, payer_document, amount_cents, created_at)
                   VALUES(?,?,?,?,?,?)""",
                (order_id, wa_to, payer_name, payer_document, amount_cents, datetime.datetime.utcnow().isoformat()))
    con.commit()
    con.close()

def db_get_order(order_id: str):
    con = sqlite3.connect(DB_PATH)
    cur = con.execute("SELECT order_id, wa_to, payer_name, payer_document, amount_cents FROM orders WHERE order_id=?", (order_id,))
    row = cur.fetchone(); con.close()
    return row

db_init()

# ===== Utils =====
def pagarme_auth() -> str:
    tok = base64.b64encode((SECRET_KEY + ":").encode()).decode()
    return f"Basic {tok}"

def parse_amount_to_cents(s: str) -> int:
    s = s.strip()
    if s.replace(" ", "").isdigit():
        c = int(s)
        if c > 0: return c
        raise ValueError("Valor em centavos deve ser > 0")
    s2 = s.upper().replace("R$", "").replace(" ", "").replace(",", ".")
    brl = float(s2)
    c = int(round(brl * 100))
    if c <= 0: raise ValueError("Valor deve ser maior que zero")
    return c

def build_random_customer():
    import random, unicodedata
    first = ["Renato","Renata","Mariana","Felipe","Lucas","Ana","Bruno","Juliana","Thiago","Carla","Fernanda","Diego","Paula","Gustavo","Amanda","Matheus","Camila","Rafael","Leticia","João","Maria","Beatriz","Rodrigo","Patricia","Eduarda","Vinicius","Sofia"]
    last = ["Oliveira","Silva","Santos","Souza","Pereira","Costa","Rodrigues","Almeida","Nascimento","Lima","Araujo","Fernandes","Carvalho","Gomes","Martins","Rocha","Barbosa","Barros","Ribeiro","Cardoso","Teixeira","Correia","Moreira","Freitas","Medeiros","Moura","Cavalcante"]
    def remove_accents(s: str) -> str:
        return ''.join(c for c in unicodedata.normalize('NFKD', s) if not unicodedata.combining(c))
    def random_cpf() -> str:
        nums = [random.randint(0,9) for _ in range(9)]
        s = sum((10 - i) * n for i, n in enumerate(nums)); dv1 = 11 - (s % 11); dv1 = 0 if dv1 >= 10 else dv1
        nums2 = nums + [dv1]
        s2 = sum((11 - i) * n for i, n in enumerate(nums2)); dv2 = 11 - (s2 % 11); dv2 = 0 if dv2 >= 10 else dv2
        cpf = "".join(str(n) for n in nums + [dv1, dv2])
        if len(set(cpf)) == 1: return random_cpf()
        return cpf
    def random_phone():
        VALID_DDD = ["11","12","13","14","15","16","17","18","19","21","22","24","27","28","31","32","33","34","35","37","38","41","42","43","44","45","46","47","48","49","51","53","54","55","61","62","64","63","65","66","67","68","69","71","73","74","75","77","79","81","82","83","84","85","86","87","88","89","91","92","93","94","95","96","97","98","99"]
        ddd = random.choice(VALID_DDD)
        number = "9" + "".join(str(random.randint(0,9)) for _ in range(8))
        return {"country_code": "55", "area_code": ddd, "number": number}
    name = random.choice(first) + " " + random.choice(last)
    email = remove_accents(name).lower().replace(" ", ".") + f".{random.randint(100,9999)}@gmail.com"
    return name, email, random_cpf(), random_phone()

def criar_cobranca_pix(amount_cents: int):
    name, email, cpf, phone = build_random_customer()
    body = {
      "customer": {
          "name": name, "email": email, "document": cpf, "type": "individual",
          "phones": {"mobile_phone": phone}
      },
      "items": [{"amount": amount_cents, "description": "PIX BOT", "quantity": 1}],
      "payments": [{"payment_method": "pix", "pix": {"expires_in": 3600}}],
      "closed": True
    }
    r = requests.post(f"{PAGARME_BASE}/orders", headers={"Authorization": pagarme_auth(), "Content-Type": "application/json"}, json=body, timeout=30)
    r.raise_for_status()
    data = r.json()
    qr = None; qr_url = None
    order_id = data.get("id") or data.get("code")
    charges = data.get("charges") or []
    if charges:
        lt = charges[0].get("last_transaction") or {}
        qr = lt.get("qr_code"); qr_url = lt.get("qr_code_url")
    status = (charges and charges[0].get("status")) or data.get("status") or "pending"
    return {"order_id": order_id,"status": status,"amount_cents": amount_cents,"payer": {"name": name, "document": cpf},"qr_code": qr, "qr_code_url": qr_url}

def status_human(s: str) -> str:
    if not s: return "PENDENTE"
    s = s.lower()
    if s in {"pending", "waiting_payment", "processing"}: return "PENDENTE"
    if s in {"paid", "succeeded", "approved", "completed"}: return "PAGO"
    if s in {"canceled", "canceled_by_merchant", "failed", "refused"}: return "CANCELADO"
    return s.upper()

# ===== WhatsApp helpers =====
def waba_send_text(to: str, text: str):
    url = f"{WABA_GRAPH}/messages"
    body = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"preview_url": False, "body": text}}
    r = requests.post(url, headers=WABA_HEADERS, json=body, timeout=30); r.raise_for_status()

def waba_upload_image_and_send(to: str, image_bytes: bytes, caption: Optional[str] = None):
    up_url = "https://graph.facebook.com/v20.0/media"
    files = {"file": ("qrcode.png", image_bytes, "image/png")}
    data = {"messaging_product": "whatsapp", "type": "image", "phone_number_id": WABA_PHONE_ID}
    r = requests.post(up_url, headers={"Authorization": f"Bearer {WABA_TOKEN}"}, files=files, data=data, timeout=30)
    r.raise_for_status()
    media_id = r.json()["id"]
    msg_url = f"{WABA_GRAPH}/messages"
    body = {"messaging_product": "whatsapp", "to": to, "type": "image", "image": {"id": media_id}}
    if caption: body["image"]["caption"] = caption
    r2 = requests.post(msg_url, headers=WABA_HEADERS, json=body, timeout=30); r2.raise_for_status()

# ===== FastAPI app =====
app = FastAPI()

@app.get("/")
async def health():
    return {"status": "up"}

@app.get("/webhook")
async def verify(mode: str = "", challenge: str = "", hub_verify_token: str = "", hub_mode: str = "", hub_challenge: str = ""):
    token = hub_verify_token or hub_mode or mode
    ch = hub_challenge or challenge
    if (token == WABA_VERIFY_TOKEN) and ch:
        return PlainTextResponse(ch)
    return PlainTextResponse("erro", status_code=403)

@app.post("/webhook")
async def receive(req: Request):
    data = await req.json()
    try:
        for entry in data.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for msg in value.get("messages", []) or []:
                    from_ = msg.get("from")
                    text = (msg.get("text") or {}).get("body", "").strip()
                    if not from_ or not text: continue
                    m = re.search(r"(?:/)?pix\\s+(.+)", text, flags=re.I)
                    if not m:
                        waba_send_text(from_, "Envie: pix <valor>. Ex: pix 12,34 ou pix 1234 (centavos)")
                        continue
                    try:
                        cents = parse_amount_to_cents(m.group(1))
                        info = criar_cobranca_pix(cents)
                        order_id = info["order_id"]; st = status_human(info["status"])
                        # salvar vínculo para futura notificação
                        db_upsert_order(order_id, from_, cents, info["payer"]["name"], info["payer"]["document"])
                        resumo = (f"🧾 Pedido criado!\n"
                                  f"• Valor: R$ {cents/100:.2f}\n"
                                  f"• Pagador: {info['payer']['name']} | CPF {info['payer']['document']}\n"
                                  f"• Pedido ID: {order_id}\n"
                                  f"• Status: {st}")
                        waba_send_text(from_, resumo)
                        if info["qr_code"]:
                            waba_send_text(from_, info["qr_code"])
                            img = qrcode.make(info["qr_code"]); buf = io.BytesIO(); img.save(buf, format="PNG"); buf.seek(0)
                            waba_upload_image_and_send(from_, buf.read(), caption=f"PIX R$ {cents/100:.2f}")
                        else:
                            waba_send_text(from_, "⚠️ Não foi possível gerar o QR Code no momento.")
                    except Exception as ex:
                        waba_send_text(from_, f"Erro: {ex}")
        return JSONResponse({"status": "ok"})
    except Exception as e:
        return JSONResponse({"status": "error", "detail": str(e)}, status_code=500)

@app.post("/pagarme-webhook")
async def pagarme_hook(req: Request):
    raw = await req.body()
    if PAGARME_WEBHOOK_SECRET:
        sig = req.headers.get("x-hub-signature") or ""
        try:
            digest = "sha1=" + hmac.new(PAGARME_WEBHOOK_SECRET.encode(), raw, hashlib.sha1).hexdigest()
            if not hmac.compare_digest(digest, sig):
                raise HTTPException(status_code=403, detail="assinatura inválida")
        except Exception:
            raise HTTPException(status_code=403, detail="assinatura inválida")

    data = json.loads(raw.decode("utf-8") or "{}")
    order_id = (data.get("data") or {}).get("id") or (data.get("data") or {}).get("order", {}).get("id") or data.get("order_id")
    status = (data.get("data") or {}).get("status") or data.get("status")
    st = status_human(status)

    if not order_id:
        return JSONResponse({"ok": True, "skipped": "sem order_id"})

    row = db_get_order(order_id)
    if not row:
        return JSONResponse({"ok": True, "skipped": "order não encontrada no cache"})

    _, wa_to, payer_name, payer_document, amount_cents = row
    if st in {"PAGO", "CANCELADO"}:
        text = (f"{'✅ Pagamento confirmado!' if st=='PAGO' else '❌ Pagamento cancelado'}\n"
                f"• Valor: R$ {amount_cents/100:.2f}\n"
                f"• Pagador: {payer_name} | CPF {payer_document}\n"
                f"• Pedido ID: {order_id}\n"
                f"• Status: {st}")
        try:
            waba_send_text(wa_to, text)
        except Exception:
            try: waba_send_text(wa_to, text)
            except Exception: pass

    return JSONResponse({"ok": True})
