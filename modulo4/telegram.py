"""Aviso pelo Telegram quando uma condição marcada com "Telegram" passa a ser atendida.

REQUISITO 4 (optativo): o professor sugeriu WhatsApp; usamos o Telegram, que tem
API de bots gratuita e não precisa de conta comercial.

Usa a API de bots do Telegram (https://core.telegram.org/bots/api), só com a
biblioteca padrão. Configuração, uma vez:

  1. No Telegram, falar com @BotFather, mandar /newbot e guardar o token do bot.
  2. Mandar qualquer mensagem para o bot novo (ou adicioná-lo a um grupo).
  3. Descobrir o chat_id:  python -m modulo4.telegram --chat-id <token>
  4. Criar o arquivo telegram.json ao lado do config.json (ele fica fora do git):
         {"token": "123456:ABC...", "chat_id": "987654321"}
     ou definir as variáveis de ambiente TELEGRAM_BOT_TOKEN e TELEGRAM_CHAT_ID.
  5. Testar:  python -m modulo4 --testar-telegram

O envio roda numa thread própria: uma chamada lenta à internet nunca atrasa a
avaliação das condições.
"""
import http.client
import json
import os
import queue
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.telegram.org/bot%s/%s"
TEMPO_LIMITE_S = 10


def _conectar_ipv4_primeiro(endereco, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None):
    """Como socket.create_connection, mas tentando antes um endereço IPv4.

    Em algumas redes (como o Wi-Fi usado nos ensaios) o IPv6 do Telegram aceita a
    conexão TCP mas trava no TLS. O Python tenta o IPv6 primeiro e, como o TCP conectou,
    não passa para o IPv4: o envio ficava parado até o tempo-limite e a mensagem não saía.
    """
    host, porta = endereco
    try:
        ipv4 = socket.getaddrinfo(host, porta, socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        ipv4 = []
    for *_, (ip, _) in ipv4:
        try:
            return socket.create_connection((ip, porta), timeout, source_address)
        except OSError:
            continue
    return socket.create_connection(endereco, timeout, source_address)


class _ConexaoIPv4Primeiro(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _conectar_ipv4_primeiro   # o TLS continua usando o nome do host


class _HTTPSIPv4Primeiro(urllib.request.HTTPSHandler):
    def https_open(self, pedido):
        return self.do_open(_ConexaoIPv4Primeiro, pedido, context=self._context)


_abrir = urllib.request.build_opener(_HTTPSIPv4Primeiro()).open


def carregar_credenciais(caminho, ambiente=None):
    """(token, chat_id) do ambiente ou do arquivo; (None, motivo) se faltar algo."""
    ambiente = os.environ if ambiente is None else ambiente
    token, chat_id = ambiente.get("TELEGRAM_BOT_TOKEN"), ambiente.get("TELEGRAM_CHAT_ID")
    if not (token and chat_id) and caminho and os.path.exists(caminho):
        try:
            # utf-8-sig: aceita o arquivo criado pelo Out-File do PowerShell 5.1, que grava BOM.
            with open(caminho, encoding="utf-8-sig") as arquivo:
                texto = arquivo.read()
            # Se o comando do README for colado num terminal que não é o PowerShell, o arquivo
            # fica com sobras em volta do JSON (aspas, o resto do comando): vale o trecho entre
            # a primeira "{" e a última "}".
            inicio, fim = texto.find("{"), texto.rfind("}")
            dados = json.loads(texto[inicio:fim + 1] if 0 <= inicio < fim else texto)
        except (OSError, ValueError) as erro:
            return None, "não foi possível ler %s: %s" % (caminho, erro)
        token = token or dados.get("token")
        chat_id = chat_id or dados.get("chat_id")
    if not token or not chat_id:
        return None, "sem %s" % (caminho or "telegram.json")
    return (str(token).strip(), str(chat_id).strip()), None


def chamar_api(token, metodo, parametros=None):
    """POST na API do bot; devolve o "result" ou levanta OSError com a descrição do erro."""
    corpo = urllib.parse.urlencode(parametros or {}).encode()
    pedido = urllib.request.Request(API % (token, metodo), data=corpo, method="POST")
    try:
        with _abrir(pedido, timeout=TEMPO_LIMITE_S) as resposta:
            dados = json.loads(resposta.read())
    except urllib.error.HTTPError as erro:
        try:
            descricao = json.loads(erro.read()).get("description")
        except ValueError:
            descricao = None
        raise OSError("Telegram respondeu %d: %s" % (erro.code, descricao or erro.reason)) from None
    except (urllib.error.URLError, OSError, ValueError) as erro:
        raise OSError("sem conexão com o Telegram: %s" % getattr(erro, "reason", erro)) from None
    if not dados.get("ok"):
        raise OSError("Telegram recusou: %s" % dados.get("description"))
    return dados.get("result")


def texto_da_mensagem(etiqueta, expressao, mu, hora):
    """Mensagem enviada quando a condição passa a ser atendida."""
    titulo = etiqueta or expressao
    onde = "" if mu in (None, "", "-") else " (%s)" % mu
    linhas = ["Módulo 4: %s%s" % (titulo, onde), "Condição atendida às %s" % time.strftime("%H:%M:%S", time.localtime(hora))]
    if etiqueta:
        linhas.append("Regra: %s" % expressao)
    return "\n".join(linhas)


class NotificadorTelegram(threading.Thread):
    """Fila de avisos e envio em segundo plano, com intervalo mínimo por condição."""

    def __init__(self, token, chat_id, intervalo_min_s=30.0, enviar=None):
        super().__init__(name="T_TELEGRAM", daemon=True)
        self.token = token
        self.chat_id = chat_id
        self.intervalo_min_s = intervalo_min_s    # evita encher o celular quando a condição oscila
        self._enviar = enviar or self._enviar_api
        self._fila = queue.Queue(maxsize=100)
        self._ultimo = {}                         # id da condição -> instante do último envio
        self.enviados = 0
        self.ignorados = 0                        # dentro do intervalo mínimo ou fila cheia
        self.ultimo_erro = None

    def avisar(self, id_, etiqueta, expressao, mu, hora=None):
        """Chamado na mudança de estado; nunca bloqueia quem chama."""
        try:
            self._fila.put_nowait((id_, etiqueta, expressao, mu, hora or time.time()))
        except queue.Full:
            self.ignorados += 1

    def parar(self):
        self._fila.put(None)

    def run(self):
        while True:
            item = self._fila.get()
            if item is None:
                return
            self.processar(item)

    def processar(self, item):
        id_, etiqueta, expressao, mu, hora = item
        agora = time.monotonic()
        if agora - self._ultimo.get(id_, -1e9) < self.intervalo_min_s:
            self.ignorados += 1
            return
        self._ultimo[id_] = agora
        try:
            self._enviar(texto_da_mensagem(etiqueta, expressao, mu, hora))
            self.enviados += 1
            self.ultimo_erro = None
        except OSError as erro:
            self.ultimo_erro = str(erro)

    def _enviar_api(self, texto):
        chamar_api(self.token, "sendMessage", {"chat_id": self.chat_id, "text": texto})

    def estado(self):
        """Texto curto para a barra de estado."""
        if self.ultimo_erro:
            return "telegram: ERRO (%s)" % self.ultimo_erro
        return "telegram: ok, %d enviada%s" % (self.enviados, "" if self.enviados == 1 else "s")


def listar_chats(token):
    """Chats que mandaram mensagem ao bot recentemente: [(chat_id, nome)]."""
    vistos = {}
    for atualizacao in chamar_api(token, "getUpdates") or []:
        mensagem = atualizacao.get("message") or atualizacao.get("channel_post") or {}
        chat = mensagem.get("chat") or {}
        if "id" in chat:
            nome = chat.get("title") or " ".join(filter(None, (chat.get("first_name"), chat.get("last_name"))))
            vistos[chat["id"]] = nome or chat.get("username") or "?"
    return sorted(vistos.items())


def main(argumentos=None):
    argumentos = sys.argv[1:] if argumentos is None else argumentos
    if len(argumentos) != 2 or argumentos[0] != "--chat-id":
        print("uso: python -m modulo4.telegram --chat-id <token do bot>", file=sys.stderr)
        return 2
    try:
        chats = listar_chats(argumentos[1])
    except OSError as erro:
        print(erro, file=sys.stderr)
        return 1
    if not chats:
        print("Nenhuma mensagem encontrada. Mande uma mensagem para o bot no Telegram e rode de novo.")
        return 1
    for chat_id, nome in chats:
        print("chat_id %s  (%s)" % (chat_id, nome))
    return 0


if __name__ == "__main__":
    sys.exit(main())
