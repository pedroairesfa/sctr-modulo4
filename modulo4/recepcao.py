"""Thread de recepção: lê os pacotes UDP e alimenta a tabela de valores.

Há uma única thread para todos os sockets (um por porta). Ela só recebe,
decodifica e grava na tabela; quem decide algo são as threads de condição.

Formatos reconhecidos:
  - Módulo 1: MED_PERIODICA e MED_EVENTO (GUIA_INTEGRACAO.md do Módulo 1);
  - Módulo 2: protection_event (branch feature, utils/source/packets.c);
  - qualquer outro JSON com "tipo" (Módulos 3, 5 e 6): os campos ficam
    disponíveis com o escopo do próprio pacote (idChave, idMU ou o tipo).
"""
import json
import selectors
import socket
import threading
import time

TAM_BUFFER_SO = 4 * 1024 * 1024     # recomendado pelo Módulo 1: aguenta rajadas de MED_EVENTO
ESPERA_REABRIR_S = 2.0


def achatar(objeto, prefixo=""):
    """{"iref": {"A": 1}} -> {"iref_A": 1}. Listas viram <nome>_qtd (tamanho)."""
    saida = {}
    for chave, valor in objeto.items():
        nome = prefixo + chave
        if isinstance(valor, dict):
            saida.update(achatar(valor, nome + "_"))
        elif isinstance(valor, list):
            saida[nome + "_qtd"] = len(valor)
        else:
            saida[nome] = valor
    return saida


def id_mu_de(mcu_id, mapa, formato):
    """idMU correspondente ao mcu_id inteiro do Módulo 2."""
    return mapa.get(str(mcu_id)) or formato.format(mcu_id)


def normalizar(pacote, mapa_mcu_id=None, formato_id_mu="MU-{:02d}"):
    """Traduz um pacote em (escopo, tipo_do_escopo, campos, e_telemetria).

    REQUISITO 1 (campos dos JSONs dos outros módulos): cada chave do JSON recebido
    vira um campo que as condições podem usar, sob o escopo de quem mandou
    (MU-01.Ia, MU-01.trip, CH-01.estado...).

    Devolve None para o que deve ser ignorado (inclusive o próprio RELATORIO_M4,
    que volta pelo broadcast).
    """
    tipo = pacote.get("tipo")
    if not isinstance(tipo, str) or tipo == "RELATORIO_M4":
        return None

    if tipo in ("MED_PERIODICA", "MED_EVENTO"):
        # Módulo 1 (MUs): correntes das três fases. Ia/Ib/Ic são atalhos para as
        # condições; os campos originais do JSON (rmsA, rmsRapido_A...) também valem.
        id_mu = pacote.get("idMU")
        if not isinstance(id_mu, str) or not id_mu:
            return None
        campos = achatar(pacote)
        del campos["idMU"]
        if tipo == "MED_PERIODICA":
            fases = (pacote.get("rmsA"), pacote.get("rmsB"), pacote.get("rmsC"))
        else:
            # No evento não há rmsA/B/C: usa-se o RMS rápido (32 amostras).
            rapido = pacote.get("rmsRapido") or {}
            fases = (rapido.get("A"), rapido.get("B"), rapido.get("C"))
        campos["Ia"], campos["Ib"], campos["Ic"] = fases
        campos["evento"] = 1 if tipo == "MED_EVENTO" else 0
        campos["erro"] = 1 if pacote.get("estado") == "ERRO" else 0
        return id_mu, "mu", campos, True

    campos = achatar(pacote)
    del campos["tipo"]                 # não sobrescreve o "tipo" da telemetria

    if tipo == "protection_event":
        # Módulo 2 (proteção 50/51): o trip vira o campo "trip" da MU correspondente.
        # Hoje o Módulo 2 manda "mcu_id" inteiro; se passar a mandar o idMU do
        # Módulo 1 (em "idMU" ou no próprio "mcu_id"), ele é usado como está.
        mcu_id = campos.pop("mcu_id", None)
        id_mu = campos.pop("idMU", None)
        if isinstance(mcu_id, str) and mcu_id.isdigit():
            mcu_id = int(mcu_id)
        if isinstance(id_mu, str) and id_mu:
            escopo = id_mu
        elif isinstance(mcu_id, str) and mcu_id:
            escopo = mcu_id
        elif isinstance(mcu_id, int) and not isinstance(mcu_id, bool):
            escopo = id_mu_de(mcu_id, mapa_mcu_id or {}, formato_id_mu)
        else:
            return None
        campos["trip50"] = campos.get("result50")
        campos["trip51"] = campos.get("result51")
        return escopo, "mu", campos, False

    if tipo == "EST_CHAVE":
        # Estado da chave do Módulo 6, enviado a cada 1 s: conta como periódico, para
        # a chave ficar desconhecida se o Módulo 6 parar de enviar.
        escopo = campos.pop("idChave", None)
        if isinstance(escopo, str) and escopo:
            return escopo, "chave", campos, True
        return None
    for chave, tipo_escopo in (("idMU", "mu"), ("idChave", "outro")):
        escopo = campos.pop(chave, None)
        if isinstance(escopo, str) and escopo:
            return escopo, tipo_escopo, campos, False
    return tipo, "outro", campos, False


class ThreadRecepcao(threading.Thread):
    """Escuta as portas configuradas e grava cada pacote válido na tabela."""

    def __init__(self, tabela, portas, portas_compartilhadas=(), mapa_mcu_id=None,
                 formato_id_mu="MU-{:02d}", ip="0.0.0.0"):
        super().__init__(name="T_RX", daemon=True)
        self.tabela = tabela
        self.portas = list(portas)
        self.portas_compartilhadas = set(portas_compartilhadas)
        self.mapa_mcu_id = mapa_mcu_id or {}
        self.formato_id_mu = formato_id_mu
        self.ip = ip
        self._parar = threading.Event()
        self._abertos = {}          # posição em `portas` -> socket
        self._seletor = None
        self.portas_reais = []      # portas de fato abertas (difere de `portas` se alguma for 0)
        # Contadores lidos pela interface. São inteiros escritos só por esta
        # thread; a leitura sem trava pode ver um valor ligeiramente atrasado.
        self.recebidos = 0
        self.invalidos = 0
        self.ignorados = 0
        self.por_tipo = {}
        self.por_mu = {}            # idMU -> {"recebidos", "perdidos", "sequencia"}
        self.erro_rede = None       # texto da última falha de porta, ou None
        self.origens = {}           # IP de origem -> {"pacotes", "invalidos", "tipos", "visto"}
        self.ultimo_invalido = None # (IP de origem, início do datagrama recusado)
        self.pronta = threading.Event()     # a primeira tentativa de abrir já foi feita

    def parar(self):
        self._parar.set()

    def run(self):
        self._seletor = selectors.DefaultSelector()
        proxima_tentativa = 0.0
        try:
            while not self._parar.is_set():
                if len(self._abertos) < len(self.portas) and time.monotonic() >= proxima_tentativa:
                    # E2 do TR: porta que falhou é tentada de novo em polling,
                    # sem parar a recepção das portas que estão funcionando.
                    self._abrir_pendentes()
                    proxima_tentativa = time.monotonic() + ESPERA_REABRIR_S
                    self.pronta.set()
                if not self._abertos:
                    self._parar.wait(0.2)
                    continue
                for chave, _ in self._seletor.select(timeout=0.2):
                    self._esvaziar(chave.data, chave.fileobj)
        finally:
            for posicao in list(self._abertos):
                self._fechar(posicao)
            self._seletor.close()

    def _abrir_pendentes(self):
        falhas = []
        for posicao, porta in enumerate(self.portas):
            if posicao in self._abertos:
                continue
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                if porta in self.portas_compartilhadas:
                    # Permite dividir a porta do barramento com outro programa no
                    # mesmo PC (ele também precisa pedir SO_REUSEADDR).
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, TAM_BUFFER_SO)
                except OSError:
                    pass            # o sistema limita o tamanho; segue com o que der
                sock.bind((self.ip, porta))
                sock.setblocking(False)
                self._seletor.register(sock, selectors.EVENT_READ, posicao)
            except OSError as erro:
                sock.close()
                falhas.append("porta %d: %s" % (porta, erro.strerror or erro))
                continue
            self._abertos[posicao] = sock
        self.portas_reais = [self._abertos[p].getsockname()[1] for p in sorted(self._abertos)]
        self.erro_rede = "; ".join(falhas) or None

    def _fechar(self, posicao):
        sock = self._abertos.pop(posicao)
        try:
            self._seletor.unregister(sock)
        except (KeyError, ValueError):
            pass
        sock.close()

    def _esvaziar(self, posicao, sock):
        for _ in range(256):        # limite por volta, para não prender uma porta só
            try:
                dados, origem = sock.recvfrom(65535)
            except (BlockingIOError, ConnectionResetError):
                return
            except OSError as erro:
                # O socket morreu (ex.: interface de rede caiu): fecha e reabre depois.
                self.erro_rede = "porta %d: %s" % (self.portas[posicao], erro.strerror or erro)
                self._fechar(posicao)
                return
            self.tratar(dados, origem[0])

    def tratar(self, dados, ip_origem="-"):
        """Decodifica um datagrama e atualiza a tabela. Nunca levanta exceção."""
        self.recebidos += 1
        origem = self.origens.get(ip_origem)
        if origem is None:
            origem = self.origens[ip_origem] = {"pacotes": 0, "invalidos": 0, "tipos": {}, "visto": 0.0}
        origem["pacotes"] += 1
        origem["visto"] = time.monotonic()
        tipo, resultado = None, None
        try:
            pacote = json.loads(dados)
            tipo = pacote["tipo"]
            resultado = normalizar(pacote, self.mapa_mcu_id, self.formato_id_mu)
        except (AttributeError, KeyError, TypeError, ValueError):
            tipo = None
        if not isinstance(tipo, str):
            # Não é JSON, não é objeto ou não tem "tipo": guarda para diagnóstico.
            self.invalidos += 1
            origem["invalidos"] += 1
            self.ultimo_invalido = (ip_origem, bytes(dados[:120]))
            return
        origem["tipos"][tipo] = origem["tipos"].get(tipo, 0) + 1
        self.por_tipo[tipo] = self.por_tipo.get(tipo, 0) + 1
        if resultado is None:
            self.ignorados += 1     # tipo conhecido sem identificação, ou o nosso próprio relatório
            return
        escopo, tipo_escopo, campos, telemetria = resultado
        if telemetria and tipo_escopo == "mu":
            self._contar_perdas(escopo, pacote.get("sequencia"))
        self.tabela.atualizar(escopo, campos, tipo_escopo, telemetria)

    def _contar_perdas(self, id_mu, sequencia):
        conta = self.por_mu.setdefault(id_mu, {"recebidos": 0, "perdidos": 0, "sequencia": None})
        conta["recebidos"] += 1
        if isinstance(sequencia, int) and not isinstance(sequencia, bool):
            anterior = conta["sequencia"]
            if anterior is not None and sequencia > anterior + 1:
                conta["perdidos"] += sequencia - anterior - 1
            # sequencia <= anterior: a MU reiniciou; não é perda.
            conta["sequencia"] = sequencia


def enderecos_locais():
    """IPv4 deste PC (sem 127.x), para os colegas saberem para onde enviar."""
    try:
        achados = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return []
    return sorted({item[4][0] for item in achados if not item[4][0].startswith("127.")})
