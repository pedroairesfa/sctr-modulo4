"""Aviso pelo Telegram, sem falar com o Telegram de verdade.

Um servidor HTTP local faz o papel da API de bots, para testar também o envio.
"""
import json
import os
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

from modulo4 import telegram
from modulo4.condicoes import GerenciadorCondicoes
from modulo4.estado import TabelaValores
from modulo4.telegram import NotificadorTelegram, carregar_credenciais, chamar_api, texto_da_mensagem


class ApiFalsa(BaseHTTPRequestHandler):
    recebidos = []
    token_valido = "123:abc"

    def do_POST(self):
        corpo = self.rfile.read(int(self.headers["Content-Length"])).decode()
        _, token, metodo = self.path.split("/", 2)
        ApiFalsa.recebidos.append((token, metodo, dict(urllib.parse.parse_qsl(corpo))))
        if token != "bot" + ApiFalsa.token_valido:
            resposta, codigo = {"ok": False, "description": "Unauthorized"}, 401
        elif metodo == "getUpdates":
            resposta, codigo = {"ok": True, "result": [
                {"message": {"chat": {"id": 42, "first_name": "Pedro"}}},
                {"message": {"chat": {"id": -7, "title": "Grupo SCTR"}}}]}, 200
        else:
            resposta, codigo = {"ok": True, "result": {"message_id": 1}}, 200
        dados = json.dumps(resposta).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(dados)))
        self.end_headers()
        self.wfile.write(dados)

    def log_message(self, *argumentos):
        pass


class TestApi(unittest.TestCase):
    def setUp(self):
        ApiFalsa.recebidos = []
        self.servidor = HTTPServer(("127.0.0.1", 0), ApiFalsa)
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()
        self.addCleanup(self.servidor.shutdown)
        antiga = telegram.API
        telegram.API = "http://127.0.0.1:%d/bot%%s/%%s" % self.servidor.server_port
        self.addCleanup(setattr, telegram, "API", antiga)

    def test_envio_e_erros(self):
        chamar_api("123:abc", "sendMessage", {"chat_id": "42", "text": "olá"})
        self.assertEqual(ApiFalsa.recebidos[-1], ("bot123:abc", "sendMessage", {"chat_id": "42", "text": "olá"}))
        with self.assertRaisesRegex(OSError, "401: Unauthorized"):
            chamar_api("errado", "sendMessage", {"chat_id": "42", "text": "x"})
        telegram.API = "http://127.0.0.1:1/bot%s/%s"     # porta fechada
        with self.assertRaisesRegex(OSError, "sem conexão"):
            chamar_api("123:abc", "sendMessage")

    def test_descobrir_chat_id(self):
        self.assertEqual(telegram.listar_chats("123:abc"), [(-7, "Grupo SCTR"), (42, "Pedro")])

    def test_notificador_envia_pela_api(self):
        notificador = NotificadorTelegram("123:abc", "42", intervalo_min_s=0)
        notificador.processar(("3", "Curto no MU 1", "Ia > 50 A", "MU-01", 0))
        self.assertEqual(notificador.enviados, 1)
        self.assertIn("Curto no MU 1 (MU-01)", ApiFalsa.recebidos[-1][2]["text"])
        notificador.token = "errado"
        notificador.processar(("4", "", "Ib > 1", "MU-01", 0))
        self.assertIn("401", notificador.ultimo_erro)
        self.assertIn("ERRO", notificador.estado())


class TestNotificador(unittest.TestCase):
    def test_intervalo_minimo_por_condicao(self):
        enviados = []
        notificador = NotificadorTelegram("t", "c", intervalo_min_s=30, enviar=enviados.append)
        for id_ in ("1", "1", "2", "1"):
            notificador.processar((id_, "", "Ia > 1", "MU-01", 0))
        self.assertEqual((len(enviados), notificador.ignorados), (2, 2))

    def test_texto_da_mensagem(self):
        texto = texto_da_mensagem("Curto no MU 1", "Ia > 50 A", "MU-01", 0)
        self.assertTrue(texto.startswith("Módulo 4: Curto no MU 1 (MU-01)\nCondição atendida às "))
        self.assertTrue(texto.endswith("Regra: Ia > 50 A"))
        self.assertEqual(texto_da_mensagem("", 'CH-01.estado == "ABERTA"', "-", 0).splitlines()[0],
                         'Módulo 4: CH-01.estado == "ABERTA"')

    def test_credenciais_do_arquivo_e_do_ambiente(self):
        with tempfile.TemporaryDirectory() as pasta:
            arquivo = os.path.join(pasta, "telegram.json")
            self.assertEqual(carregar_credenciais(arquivo, {})[0], None)
            with open(arquivo, "w", encoding="utf-8") as saida:
                json.dump({"token": "123:abc", "chat_id": 42}, saida)
            self.assertEqual(carregar_credenciais(arquivo, {}), (("123:abc", "42"), None))
            with open(arquivo, "w", encoding="utf-8-sig") as saida:      # como o PowerShell grava
                json.dump({"token": "123:abc", "chat_id": "42"}, saida)
            self.assertEqual(carregar_credenciais(arquivo, {}), (("123:abc", "42"), None))
            with open(arquivo, "w", encoding="utf-8") as saida:          # sobra do comando colado
                saida.write('\'{"token": "123:abc", "chat_id": "42"}\' | Out-File -Encoding utf8 telegram.json\n')
            self.assertEqual(carregar_credenciais(arquivo, {}), (("123:abc", "42"), None))
            ambiente = {"TELEGRAM_BOT_TOKEN": "9:z", "TELEGRAM_CHAT_ID": "7"}
            self.assertEqual(carregar_credenciais(arquivo, ambiente), (("9:z", "7"), None))
            with open(arquivo, "w", encoding="utf-8") as saida:
                saida.write("{quebrado")
            credenciais, motivo = carregar_credenciais(arquivo, {})
            self.assertIsNone(credenciais)
            self.assertIn("não foi possível ler", motivo)


class TestCondicaoComTelegram(unittest.TestCase):
    def test_so_condicoes_marcadas_e_so_na_ativacao(self):
        tabela = TabelaValores()
        gerenciador = GerenciadorCondicoes(tabela)
        self.addCleanup(gerenciador.parar)
        avisados = []

        class Falso:
            def avisar(self, *dados):
                avisados.append(dados)
        gerenciador.notificador = Falso()
        marcada = gerenciador.adicionar("Ia > 50 A", etiqueta="Curto no MU 1", telegram=True)
        outra = gerenciador.adicionar("Ib > 50 A")
        for condicao in (marcada, outra):
            condicao.parar()
            condicao.join(2.0)
        tabela.atualizar("MU-01", {"Ia": 80, "Ib": 80}, telemetria=True)
        marcada.avaliar_agora()
        outra.avaliar_agora()
        tabela.atualizar("MU-01", {"Ia": 1, "Ib": 1}, telemetria=True)
        marcada.avaliar_agora()                       # desativação: não avisa
        self.assertEqual([d[:4] for d in avisados], [(marcada.id, "Curto no MU 1", "Ia > 50 A", "MU-01")])
        self.assertEqual([r["telegram"] for r in gerenciador.resumo()], [True, False])

    def test_opcao_salva_e_editada(self):
        with tempfile.TemporaryDirectory() as pasta:
            arquivo = os.path.join(pasta, "condicoes.json")
            gerenciador = GerenciadorCondicoes(TabelaValores(), arquivo)
            self.addCleanup(gerenciador.parar)
            gerenciador.adicionar("Ia > 1", telegram=True)
            gerenciador.adicionar("Ib > 1")
            gerenciador.editar("2", "Ib > 2", telegram=True)
            outro = GerenciadorCondicoes(TabelaValores(), arquivo)
            self.addCleanup(outro.parar)
            outro.carregar()
            self.assertEqual([r["telegram"] for r in outro.resumo()], [True, True])


class TestConexao(unittest.TestCase):
    def test_tenta_o_ipv4_antes_do_ipv6(self):
        # Na rede dos ensaios o IPv6 do Telegram travava no TLS; o envio deve ir pelo IPv4.
        import socket
        from unittest import mock
        tentativas = []

        def getaddrinfo(host, porta, familia=0, tipo=0, *resto):
            self.assertEqual(familia, socket.AF_INET)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("149.154.166.110", porta))]

        def create_connection(endereco, *resto):
            tentativas.append(endereco)
            return "socket"

        with mock.patch("socket.getaddrinfo", getaddrinfo),                 mock.patch("socket.create_connection", create_connection):
            self.assertEqual(telegram._conectar_ipv4_primeiro(("api.telegram.org", 443), 5), "socket")
        self.assertEqual(tentativas, [("149.154.166.110", 443)])

    def test_sem_ipv4_usa_o_endereco_normal(self):
        import socket
        from unittest import mock
        tentativas = []

        def sem_ipv4(*args):
            raise socket.gaierror("sem IPv4")

        def create_connection(endereco, *resto):
            tentativas.append(endereco)
            return "socket"

        with mock.patch("socket.getaddrinfo", sem_ipv4),                 mock.patch("socket.create_connection", create_connection):
            telegram._conectar_ipv4_primeiro(("api.telegram.org", 443), 5)
        self.assertEqual(tentativas, [("api.telegram.org", 443)])


if __name__ == "__main__":
    unittest.main()
