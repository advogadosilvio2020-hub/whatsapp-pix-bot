# WhatsApp PIX Bot — FastAPI + Pagar.me (com webhook de pagamento)

## O que faz
- Comando: `pix <valor>` (ex.: `pix 24,44` ou `pix 2444` em centavos)
- Cria pedido PIX, responde com **pedido + valor + pagador + STATUS (PENDENTE)**
- Envia **copia-e-cola** (sem título) e **QR Code (imagem)**
- Quando a Pagar.me notifica pagamento (webhook), envia mensagem **PAGO ✅** para o cliente

## Variáveis (.env)
```
SECRET_KEY=sk_xxx
WHATSAPP_TOKEN=EAA...
WHATSAPP_PHONE_ID=123456789012345
WHATSAPP_VERIFY_TOKEN=meu_token_verificacao
PAGARME_WEBHOOK_SECRET=  # opcional
```

## Deploy (Render — Web Service)
1. Crie **New → Web Service** com este repo.
2. **Instance Type**: Free (teste) / Starter (produção).
3. **Environment**: adicione as variáveis do `.env.example`.
4. Deploy e anote a URL, por ex.: `https://seuapp.onrender.com`.

## Webhook WhatsApp
- Callback URL: `https://SEU_DOMINIO/webhook`
- Verify Token: igual a `WHATSAPP_VERIFY_TOKEN`
- Ative o campo `messages`.

## Webhook Pagar.me
- Endpoint: `https://SEU_DOMINIO/pagarme-webhook`
- Eventos: `charge.paid` e/ou `order.paid`
- (Opcional) Assinatura: defina segredo no painel e preencha `PAGARME_WEBHOOK_SECRET`.

## Teste
No WhatsApp: `pix 24,44` → você recebe resumo + status **PENDENTE**, o **copia-e-cola** e o **QR**. Ao pagar, chega a confirmação **PAGO ✅**.
