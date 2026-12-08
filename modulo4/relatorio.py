"""Thread de relatório: envia o RELATORIO_M4 (URI 104/1) ao Módulo 3.

Sai um relatório a cada 0,5 s, com ou sem condição atendida: é por ele que o
Módulo 3 sabe que o Módulo 4 está vivo (ele espera no máximo 1,5 s). Quando uma
condição muda de estado sai um relatório extra na hora, sem esperar o período.

Formato (tabela 3.4.9 do TR-03 e modulo3/recepcao.py):
    tipo, sequencia, timestampMs, qtdCondicoes,
    condicoesAtendidas: [{idCondicao (inteiro), descricao, mus, expressao, etiqueta, cor}]
`descricao` é a etiqueta da condição quando ela tem uma, e a expressão quando não tem:
é o texto que o Módulo 3 mostra na lista de alarmes.
Os campos eventosTotal e eventosPorMU são extras; o Módulo 3 os ignora.
"""
import json
import socket
import threading
import time

from .recepcao import enderecos_locais

BROADCAST = "255.255.255.255"
REVER_INTERFACES_S = 5.0


def destino_de(texto):
    """"192.168.10.3:8080" -> ("192.168.10.3", 8080)."""
    ip, _, porta = texto.rpartition(":")
    socket.inet_aton(ip)            # só IP numérico, para não consultar DNS
    return ip, int(porta)


class ThreadRelatorio(threading.Thread):
    def __init__(self, gerenciador, destinos, periodo_s=0.5, intervalo_min_s=0.05):
        super().__init__(name="T_REL", daemon=True)
        self.gerenciador = gerenciador
        self.destinos = [destino_de(d) for d in destinos]
        self.periodo_s = periodo_s
        self.intervalo_min_s = intervalo_min_s      # entre relatórios extras
        self._parar = threading.Event()
        self._sock = None
        self._por_interface = {}    # IPv4 local -> socket preso a essa interface
        self._interfaces_vistas = -REVER_INTERFACES_S
        self._ultimo_envio = 0.0
        self.sequencia = 0
        self.erro_rede = None
        self.registro = None        # Registro opcional (ensaio)

    def parar(self):
        self._parar.set()
        self.gerenciador.mudou.set()

    def montar(self):
        """Monta o próximo relatório (e zera o "período" das condições)."""
        total, por_mu = self.gerenciador.contadores()
        self.sequencia += 1
        return {
            "tipo": "RELATORIO_M4",
            "sequencia": self.sequencia,
            "timestampMs": int(time.time() * 1000),
            "qtdCondicoes": self.gerenciador.quantidade(),
            "condicoesAtendidas": [
                {"idCondicao": int(id_), "descricao": etiqueta or texto, "mus": mus,
                 "expressao": texto, "etiqueta": etiqueta, "cor": cor or None}
                for id_, texto, mus, etiqueta, cor in self.gerenciador.atendidas_no_periodo()
            ],
            "eventosTotal": total,
            "eventosPorMU": por_mu,
        }

    def _sockets_de_broadcast(self):
        """Um socket por interface de rede deste PC.

        O Windows manda 255.255.255.255 por uma interface só (a de menor métrica,
        que pode ser um adaptador virtual). Enviando por cada interface, o
        relatório chega ao switch qualquer que seja a ordem dos adaptadores.
        """
        agora = time.monotonic()
        if agora - self._interfaces_vistas >= REVER_INTERFACES_S:
            self._interfaces_vistas = agora
            atuais = set(enderecos_locais())
            for ip in set(self._por_interface) - atuais:
                self._por_interface.pop(ip).close()
            for ip in atuais - set(self._por_interface):
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    sock.bind((ip, 0))
                except OSError:
                    sock.close()
                    continue
                self._por_interface[ip] = sock
        return list(self._por_interface.items())

    def enviar(self):
        dados = json.dumps(self.montar(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        falhas = []
        try:
            if self._sock is None:
                self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            for destino in self.destinos:
                por_interface = self._sockets_de_broadcast() if destino[0] == BROADCAST else []
                if not por_interface:
                    self._sock.sendto(dados, destino)
                    continue
                entregues = 0
                for ip, sock in por_interface:
                    try:
                        sock.sendto(dados, destino)
                        entregues += 1
                    except OSError as erro:     # interface caiu: sai da lista e é revista depois
                        falhas.append("%s: %s" % (ip, erro.strerror or erro))
                        self._por_interface.pop(ip).close()
                if not entregues:
                    raise OSError("broadcast falhou em todas as interfaces (%s)" % "; ".join(falhas))
            self.erro_rede = None
            if self.registro is not None:
                for destino in self.destinos:
                    self.registro.enviado("%s:%d" % destino, dados)
        except OSError as erro:
            # Rede fora: registra e tenta de novo no próximo período.
            self.erro_rede = erro.strerror or str(erro)
            if self._sock is not None:
                self._sock.close()
                self._sock = None
        self._ultimo_envio = time.monotonic()

    def run(self):
        proximo = time.monotonic()
        mudou = self.gerenciador.mudou
        while not self._parar.is_set():
            espera = proximo - time.monotonic()
            if espera <= 0:
                self.enviar()
                proximo += self.periodo_s
                if proximo < time.monotonic():      # atrasou mais de um período: não acumula
                    proximo = time.monotonic() + self.periodo_s
                continue
            if not mudou.wait(espera) or self._parar.is_set():
                continue
            # Mudança de estado: relatório extra, respeitando o intervalo mínimo.
            falta = self.intervalo_min_s - (time.monotonic() - self._ultimo_envio)
            if falta > 0 and self._parar.wait(falta):
                break
            mudou.clear()
            self.enviar()
        if self._sock is not None:
            self._sock.close()
        for sock in self._por_interface.values():
            sock.close()
