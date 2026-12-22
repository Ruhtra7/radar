# Radar

1. No Telegram, fale com @BotFather, envie /newbot e guarde o token.
2. Copie `.env.example` para `.env` e cole o token. Não compartilhe esse arquivo.
3. Mande "oi" para o seu bot e rode `python3 radar.py --chat-id`. Coloque o número no `.env`.
4. `python3 radar.py --teste` (ver na tela) e depois `python3 radar.py` (ligar).

Requer Python 3.8+. No Windows, use `py` no lugar de `python3`.

Limites: atraso depende da fonte + até 60 s; o filtro é por palavras-chave (erra às vezes);
os dados do Yahoo são de um endpoint não oficial e podem atrasar ou parar.
O computador precisa ficar ligado (ou use uma VM gratuita).
Alertas não são recomendação de investimento.

Tradução: fontes estrangeiras passam por um endpoint não oficial e gratuito do Google Tradutor.
Se ele falhar, o alerta chega no idioma original.
