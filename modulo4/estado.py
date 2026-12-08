"""Tabela de últimos valores: o que cada MU (ou outro emissor) informou por último.

É a hash table do TR-04: a chave é o escopo (idMU, idChave...) e o valor é um
dicionário campo -> último valor. A thread de recepção escreve; as threads de
condição leem. Tudo passa pela mesma trava.
"""
import threading
import time
from collections import deque

from .expressao import SUFIXOS

# Campos do Módulo 2 valem 0 até chegar o primeiro protection_event: ele só
# envia nas bordas, então "nunca recebi nada" significa "não há trip".
PADRAO_MU = {"trip": 0, "trip50": 0, "trip51": 0, "result50": 0, "result51": 0}


class TabelaValores:
    def __init__(self, janela_s=1.0, timeout_mu_s=1.0, relogio=time.monotonic, timeout_chave_s=3.0):
        self.trava = threading.RLock()
        self.janela_s = janela_s
        self.timeout_mu_s = timeout_mu_s
        self.timeout_chave_s = timeout_chave_s     # o Módulo 6 manda o estado a cada 1 s
        self._relogio = relogio
        self._campos = {}       # escopo -> {campo: valor}
        self._tipo = {}         # escopo -> "mu", "chave" ou "outro"
        self._visto = {}        # escopo -> instante do último pacote periódico (MU ou chave)
        self._historico = {}    # (escopo, campo) -> deque de (instante, valor)
        self._agregados = set() # campos que guardam histórico (para _min/_max/_med)
        self._ouvintes = set()  # threading.Event de quem quer saber de dado novo

    # ---- escrita (thread de recepção) ----------------------------------------

    def atualizar(self, escopo, campos, tipo="mu", telemetria=False):
        """Junta `campos` ao que já se sabe de `escopo` e acorda os ouvintes.

        Os ouvintes são os Events das threads de condição: cada pacote novo acorda
        todas, e cada uma decide sozinha se a sua condição mudou.
        """
        agora = self._relogio()
        with self.trava:
            atual = self._campos.get(escopo)
            if atual is None:
                atual = self._campos[escopo] = dict(PADRAO_MU) if tipo == "mu" else {}
                self._tipo[escopo] = tipo
            atual.update(campos)
            if telemetria:
                self._visto[escopo] = agora
            for nome in self._agregados.intersection(campos):
                valor = campos[nome]
                if isinstance(valor, (int, float)) and not isinstance(valor, bool):
                    fila = self._historico.setdefault((escopo, nome), deque())
                    fila.append((agora, valor))
                    self._podar(fila, agora)
            ouvintes = list(self._ouvintes)
        for evento in ouvintes:
            evento.set()

    def registrar_agregado(self, campo):
        """Passa a guardar o histórico de `campo` (base de _min, _max e _med)."""
        with self.trava:
            self._agregados.add(campo)

    def registrar_ouvinte(self, evento):
        with self.trava:
            self._ouvintes.add(evento)

    def remover_ouvinte(self, evento):
        with self.trava:
            self._ouvintes.discard(evento)

    # ---- leitura (threads de condição e interface) ---------------------------

    def mus(self):
        """Escopos que são MUs, em ordem alfabética."""
        with self.trava:
            return sorted(e for e, t in self._tipo.items() if t == "mu")

    def chaves(self):
        """Escopos que são chaves do Módulo 6, em ordem alfabética."""
        with self.trava:
            return sorted(e for e, t in self._tipo.items() if t == "chave")

    def escopos(self):
        with self.trava:
            return sorted(self._campos)

    def online(self, escopo):
        """True/False para quem manda telemetria; None para quem nunca mandou."""
        with self.trava:
            visto = self._visto.get(escopo)
            if visto is None:
                return None
            limite = self.timeout_chave_s if self._tipo.get(escopo) == "chave" else self.timeout_mu_s
            return self._relogio() - visto <= limite

    def valor(self, escopo, nome):
        """Último valor de `nome` em `escopo`, ou None se não há (ou está velho).

        Uma MU ou chave que parou de mandar pacotes tem todos os campos desconhecidos:
        o último valor recebido já não diz nada sobre o presente.
        """
        with self.trava:
            campos = self._campos.get(escopo)
            if campos is None or self.online(escopo) is False:
                return None
            if nome in campos:
                return campos[nome]
            base, _, sufixo = nome.rpartition("_")
            if base and sufixo in SUFIXOS:
                return self._agregado(escopo, base, sufixo)
            return None

    def instantaneo(self, escopo):
        """Cópia dos campos de um escopo, para a interface."""
        with self.trava:
            return dict(self._campos.get(escopo, {}))

    # ---- interno -------------------------------------------------------------

    def _podar(self, fila, agora):
        limite = agora - self.janela_s
        while fila and fila[0][0] < limite:
            fila.popleft()

    def _agregado(self, escopo, base, sufixo):
        fila = self._historico.get((escopo, base))
        if not fila:
            return None
        self._podar(fila, self._relogio())
        if not fila:
            return None
        valores = [v for _, v in fila]
        if sufixo == "min":
            return min(valores)
        if sufixo == "max":
            return max(valores)
        return sum(valores) / len(valores)
