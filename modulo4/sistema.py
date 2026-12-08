"""O sistema montado: configuração, tabela, recepção, condições e relatório.

A interface gráfica e o modo terminal só consultam um objeto Sistema.
"""
import json
import os
import time

from .condicoes import GerenciadorCondicoes
from .estado import TabelaValores
from .recepcao import ThreadRecepcao, enderecos_locais
from .relatorio import ThreadRelatorio
from .telegram import NotificadorTelegram, carregar_credenciais

PADRAO = {
    "porta_m1": 5004,                   # telemetria do Módulo 1 (pedir para incluir em "destinos" da ponte)
    "porta_barramento": 8080,           # protection_event do Módulo 2 (broadcast)
    "portas_extras": [],                # ex.: [5006] para ver os comandos do Módulo 3
    "destinos_relatorio": ["255.255.255.255:8080"],
    "periodo_relatorio_s": 0.5,
    "timeout_mu_s": 1.0,                # MU sem telemetria por esse tempo: campos desconhecidos
    "timeout_chave_s": 3.0,             # chave do Módulo 6 sem EST_CHAVE por esse tempo: idem
    "janela_agregados_s": 1.0,          # janela de _min, _max e _med
    "intervalo_min_avaliacao_ms": 5,
    "formato_id_mu": "MU-{:02d}",       # mcu_id 1 do Módulo 2 -> "MU-01"
    "mapa_mcu_id": {},                  # exceções: {"7": "MU-ALIMENTADOR"}
    "arquivo_condicoes": "condicoes.json",
    "arquivo_telegram": "telegram.json",      # token e chat_id do bot; fica fora do git
    "intervalo_telegram_s": 30,               # no máximo uma mensagem por condição nesse intervalo
}


def carregar_config(caminho):
    config = json.loads(json.dumps(PADRAO))     # cópia profunda
    if caminho and os.path.exists(caminho):
        with open(caminho, encoding="utf-8") as arquivo:
            lido = json.load(arquivo)
        desconhecidas = set(lido) - set(PADRAO)
        if desconhecidas:
            raise ValueError("chaves desconhecidas em %s: %s" % (caminho, ", ".join(sorted(desconhecidas))))
        config.update(lido)
    return config


class Sistema:
    """Junta tabela, recepção, condições e relatório; a interface só consulta."""

    def __init__(self, config):
        self.config = config
        self.avisos_partida = []
        self.tabela = TabelaValores(config["janela_agregados_s"], config["timeout_mu_s"],
                                    timeout_chave_s=config["timeout_chave_s"])
        barramento = [config["porta_barramento"]] + list(config["portas_extras"])
        self.recepcao = ThreadRecepcao(
            self.tabela, [config["porta_m1"]] + barramento, portas_compartilhadas=barramento,
            mapa_mcu_id=config["mapa_mcu_id"], formato_id_mu=config["formato_id_mu"])
        self.condicoes = GerenciadorCondicoes(
            self.tabela, config["arquivo_condicoes"], config["intervalo_min_avaliacao_ms"] / 1000.0)
        self.relatorio = ThreadRelatorio(
            self.condicoes, config["destinos_relatorio"], config["periodo_relatorio_s"])
        self.telegram = None
        credenciais, self.telegram_motivo = carregar_credenciais(config["arquivo_telegram"])
        if credenciais:
            self.telegram = NotificadorTelegram(*credenciais, intervalo_min_s=config["intervalo_telegram_s"])
            self.condicoes.notificador = self.telegram

    def estado_telegram(self):
        """Texto curto para a barra de estado."""
        if self.telegram is None:
            return "telegram: desligado (%s)" % self.telegram_motivo
        return self.telegram.estado()


    def iniciar(self):
        # Threads do módulo: T_RX (recepção), T_TELEGRAM (se configurado), uma
        # T_COND_<ID> por condição (criadas ao carregar condicoes.json) e T_REL (relatório).
        # A janela roda na thread principal.
        self.recepcao.start()
        if self.telegram is not None:
            self.telegram.start()
        self.avisos_partida.extend(self.condicoes.carregar())
        self.relatorio.start()

    def parar(self):
        self.relatorio.parar()
        self.condicoes.parar()
        self.recepcao.parar()
        self.relatorio.join(timeout=2.0)
        if self.telegram is not None:
            self.telegram.parar()
        self.recepcao.join(timeout=2.0)


def resumo_rede(sistema):
    """Linhas de texto com o que chegou de cada IP; usado no terminal e na interface."""
    recepcao = sistema.recepcao
    agora = time.monotonic()
    linhas = []
    for ip, origem in sorted(recepcao.origens.items()):
        tipos = ", ".join("%s %d" % par for par in sorted(origem["tipos"].items())) or "—"
        if origem["invalidos"]:
            tipos += ", inválidos %d" % origem["invalidos"]
        linhas.append((ip, tipos, origem["pacotes"], agora - origem["visto"]))
    return linhas


def cabecalho(sistema):
    config = sistema.config
    return ["este PC: %s" % (", ".join(enderecos_locais()) or "sem IPv4"),
            "escuta UDP: %d (Módulo 1) e %d (barramento)" % (config["porta_m1"], config["porta_barramento"]),
            "relatório para: %s" % ", ".join(config["destinos_relatorio"])]
