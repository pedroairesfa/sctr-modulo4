"""Registro do ensaio: grava em arquivo tudo o que o Módulo 4 recebeu, enviou e avisou.

Uma linha JSON por ocorrência (formato JSON Lines):
    {"t": 1796496341.123, "dir": "rx", "ip": "10.10.85.8", "porta": 8080, "dados": "..."}
    {"t": ..., "dir": "tx", "destino": "10.10.94.176:8080", "dados": "..."}
    {"t": ..., "dir": "aviso", "id": "3", "mu": "MU-01", "ativa": true, "expressao": "Ia > 50 A",
     "etiqueta": "Curto no MU 1"}
    {"t": ..., "dir": "captura", "arquivo": "captura_0001.png", "motivo": "aviso"}

A escrita é feita por uma thread própria: quem registra só põe na fila e segue,
então o registro não atrasa a recepção nem as condições.
"""
import json
import os
import queue
import threading
import time

TAM_FILA = 200000


class Registro(threading.Thread):
    def __init__(self, caminho):
        super().__init__(name="T_LOG", daemon=True)
        self.caminho = caminho
        pasta = os.path.dirname(caminho)
        if pasta:
            os.makedirs(pasta, exist_ok=True)
        self._fila = queue.Queue(maxsize=TAM_FILA)
        self._arquivo = open(caminho, "a", encoding="utf-8")
        self.gravados = 0
        self.descartados = 0        # fila cheia: o disco não acompanhou
        self.start()

    def _por(self, item):
        item["t"] = time.time()
        try:
            self._fila.put_nowait(item)
        except queue.Full:
            self.descartados += 1

    def recebido(self, ip, porta, dados):
        self._por({"dir": "rx", "ip": ip, "porta": porta, "dados": dados.decode("utf-8", "replace")})

    def enviado(self, destino, dados):
        self._por({"dir": "tx", "destino": destino, "dados": dados.decode("utf-8", "replace")})

    def aviso(self, id_, mu, ativa, expressao, etiqueta=""):
        self._por({"dir": "aviso", "id": id_, "mu": mu, "ativa": ativa, "expressao": expressao,
                   "etiqueta": etiqueta})

    def evento(self, tipo, **campos):
        campos["dir"] = tipo
        self._por(campos)

    def run(self):
        while True:
            item = self._fila.get()
            if item is None:
                break
            self._arquivo.write(json.dumps(item, ensure_ascii=False) + "\n")
            self.gravados += 1
            if self._fila.empty():
                self._arquivo.flush()
        self._arquivo.flush()
        self._arquivo.close()

    def fechar(self):
        self._fila.put(None)
        self.join(timeout=5.0)
