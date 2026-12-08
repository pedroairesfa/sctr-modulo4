"""Condições do usuário: cada uma é uma thread independente (requisito do professor).

A thread dorme até a tabela de valores avisar que chegou dado novo, avalia a
expressão para cada MU alvo e compara com o estado anterior. Só a mudança de
estado gera aviso ("<ID> condição atendida!") e conta como evento.

Requisitos do professor neste arquivo (procure por "REQUISITO"):
  1. condição tipo query com ID       -> GerenciadorCondicoes.adicionar (ID automático)
  2. mostrar "ID condição atendida!"  -> texto_do_aviso e GerenciadorCondicoes._mudou
  3. cada condição é uma thread       -> classe Condicao
  4. aviso por mensagem (optativo)    -> GerenciadorCondicoes._mudou (Telegram)
"""
import json
import os
import queue
import threading
import time

from .expressao import SUFIXOS, analisar, avaliar

TODAS = "*"                 # alvo "cada MU, avaliada separadamente"
SEM_MU = "-"                # rótulo quando a condição só usa campos com escopo
ESPERA_SEM_DADOS_S = 0.25   # reavalia mesmo sem pacote novo (pega MU que calou)


TAM_MAX_ETIQUETA = 60


def texto_do_aviso(aviso):
    """Aviso (hora, id, mu, ativa, expressão, etiqueta) em uma linha para a tela.

    REQUISITO 2: é aqui que nasce o texto "<ID> condição atendida!", por exemplo
    "21:46:03  16 Curto A: condição atendida! (MU-01)".
    """
    hora, id_, mu, ativa, _, etiqueta = aviso
    onde = "" if mu == SEM_MU else " (%s)" % mu
    nome = " %s:" % etiqueta if etiqueta else ""
    relogio = time.strftime("%H:%M:%S", time.localtime(hora))
    if ativa:
        return "%s  %s%s condição atendida!%s" % (relogio, id_, nome, onde)
    return "%s  %s%s deixou de ser atendida%s" % (relogio, id_, nome, onde)


COR_PADRAO = "#f6c7c7"   # rosa claro: destaque de condição atendida quando nenhuma cor é escolhida


def limpar_cor(cor):
    """Cor do destaque: "" (usa a padrão) ou "#rrggbb"."""
    cor = str(cor or "").strip().lower()
    if not cor:
        return ""
    if len(cor) == 7 and cor[0] == "#" and all(c in "0123456789abcdef" for c in cor[1:]):
        return cor
    raise ValueError("a cor deve estar no formato #rrggbb (ex.: #ff0000), não %r" % cor)


def limpar_etiqueta(etiqueta):
    """Etiqueta é opcional: texto curto, numa linha só."""
    etiqueta = " ".join(str(etiqueta or "").split())
    if len(etiqueta) > TAM_MAX_ETIQUETA:
        raise ValueError("a etiqueta deve ter no máximo %d caracteres (tem %d)" % (TAM_MAX_ETIQUETA, len(etiqueta)))
    return etiqueta


class Condicao(threading.Thread):
    """REQUISITO 3: uma condição = uma thread (nome T_COND_<ID>).

    Cada thread tem a sua expressão, o seu estado por MU e os seus contadores.
    Uma condição lenta ou com erro não atrasa nem derruba as outras.
    """

    def __init__(self, id_, texto, alvo, tabela, ao_mudar, intervalo_min_s=0.005, atraso_ms=0,
                 relogio=time.monotonic, etiqueta="", cor="", telegram=False):
        super().__init__(name="T_COND_%s" % id_, daemon=True)
        self.id = id_
        self.expressao = analisar(texto)
        self.alvo = alvo
        self.etiqueta = limpar_etiqueta(etiqueta)    # nome dado pelo usuário, ex.: "Curto no MU 1"
        self.cor = limpar_cor(cor)                   # destaque na tela quando atendida ("" = padrão)
        self.telegram = bool(telegram)               # avisar pelo Telegram quando passa a ser atendida
        atraso_ms = int(atraso_ms or 0)
        if atraso_ms < 0 or atraso_ms > 600000:
            raise ValueError("o atraso deve estar entre 0 e 600000 ms, não %d" % atraso_ms)
        # Atraso (confirmação): a expressão precisa ficar verdadeira sem interrupção por
        # esse tempo antes de a condição contar como atendida. Ex.: falha de abertura.
        self.atraso_ms = atraso_ms
        self._relogio = relogio
        self._verdadeira_desde = {} # MU -> instante em que a expressão ficou verdadeira
        self.tabela = tabela
        self.ao_mudar = ao_mudar                # chamado fora das travas
        self.intervalo_min_s = intervalo_min_s
        self._acordar = threading.Event()
        self._parar = threading.Event()
        self._trava = threading.Lock()
        self._estados = {}          # MU -> True / False / None (sem dados)
        self._no_periodo = set()    # MUs que atenderam desde o último relatório
        self._eventos = 0
        self._eventos_por_mu = {}
        self._ultima_mudanca = None # hora (epoch) da última ativação/desativação
        self.avaliacoes = 0
        self.erro = None            # última exceção inesperada, para diagnóstico

    def parar(self):
        self._parar.set()
        self._acordar.set()

    def run(self):
        # Laço da thread: dorme no Event até a recepção gravar um pacote novo na tabela
        # (sem espera ocupada), avalia e volta a dormir. Também acorda a cada 0,25 s
        # sozinha, para perceber uma MU que parou de mandar dados.
        self.tabela.registrar_ouvinte(self._acordar)
        try:
            while not self._parar.is_set():
                # Com atraso pendente, acorda na hora exata de confirmar, mesmo sem pacote novo.
                self._acordar.wait(self._espera())
                if self._parar.is_set():
                    break
                self._acordar.clear()
                inicio = time.monotonic()
                try:
                    self.avaliar_agora()
                    self.erro = None
                except Exception as erro:   # a thread da condição não pode morrer
                    self.erro = repr(erro)
                # Limita a taxa: num evento chegam 1280 pacotes/s por MU.
                resto = self.intervalo_min_s - (time.monotonic() - inicio)
                if resto > 0:
                    self._parar.wait(resto)
        finally:
            self.tabela.remover_ouvinte(self._acordar)

    def _espera(self):
        """Segundos até a próxima avaliação sem dado novo."""
        with self._trava:
            if not self.atraso_ms or not self._verdadeira_desde:
                return ESPERA_SEM_DADOS_S
            agora = self._relogio()
            prazo = min(desde + self.atraso_ms / 1000.0 for desde in self._verdadeira_desde.values())
        return min(ESPERA_SEM_DADOS_S, max(0.0, prazo - agora) + 0.001)

    def _alvos(self):
        if self.alvo != TODAS:
            return [self.alvo]
        return self.tabela.mus() if self.expressao.tem_campo_livre else [SEM_MU]

    def avaliar_agora(self):
        """Uma passada de avaliação. Pública para os testes chamarem sem thread."""
        # 1) Avalia a expressão para cada MU alvo (ou uma vez só, se todos os campos
        #    têm escopo, como em CH-01.estado). Resultado: True, False ou None (sem dados).
        with self.tabela.trava:     # leitura coerente: nenhum pacote entra no meio
            resultados = {}
            for mu in self._alvos():
                resultados[mu] = avaliar(
                    self.expressao.arvore,
                    lambda escopo, nome, mu=mu: self.tabela.valor(escopo or mu, nome))
        mudancas = []
        agora = self._relogio()
        with self._trava:
            self.avaliacoes += 1
            for mu in set(self._verdadeira_desde) - set(resultados):
                del self._verdadeira_desde[mu]     # MU que sumiu da lista de alvos
            for mu, resultado in resultados.items():
                if resultado is True:
                    desde = self._verdadeira_desde.setdefault(mu, agora)
                    if agora - desde < self.atraso_ms / 1000.0:
                        resultado = False           # verdadeira, mas ainda não confirmada
                else:
                    self._verdadeira_desde.pop(mu, None)
                # 2) Só a MUDANÇA de estado interessa (detecção de borda): uma condição
                #    que continua verdadeira a cada pacote não gera aviso repetido.
                antes = self._estados.get(mu)
                self._estados[mu] = resultado
                ativa = resultado is True
                if ativa == (antes is True):
                    continue
                # 3) Passou a ser atendida: conta um evento (total e por MU).
                self._ultima_mudanca = time.time()
                if ativa:
                    self._eventos += 1
                    self._eventos_por_mu[mu] = self._eventos_por_mu.get(mu, 0) + 1
                    self._no_periodo.add(mu)
                mudancas.append((mu, ativa))
        for mu, ativa in mudancas:
            self.ao_mudar(self, mu, ativa)

    def resumo(self):
        with self._trava:
            return {
                "id": self.id,
                "expressao": self.expressao.texto,
                "alvo": self.alvo,
                "etiqueta": self.etiqueta,
                "cor": self.cor,
                "telegram": self.telegram,
                "atraso_ms": self.atraso_ms,
                "aguardando": sorted(mu for mu in self._verdadeira_desde if self._estados.get(mu) is not True),
                "estados": dict(self._estados),
                "eventos": self._eventos,
                "eventos_por_mu": dict(self._eventos_por_mu),
                "ultima_mudanca": self._ultima_mudanca,
            }

    def atendidas_no_periodo(self):
        """MUs que atendem agora ou atenderam desde a última chamada."""
        with self._trava:
            mus = {mu for mu, estado in self._estados.items() if estado is True}
            mus |= self._no_periodo
            self._no_periodo = set()
        return sorted(mus)


class GerenciadorCondicoes:
    """Cria, remove, persiste e resume as condições."""

    def __init__(self, tabela, arquivo=None, intervalo_min_s=0.005):
        self.tabela = tabela
        self.arquivo = arquivo
        self.intervalo_min_s = intervalo_min_s
        self._trava = threading.Lock()
        self._condicoes = {}                # id -> Condicao (ordem de criação)
        self._eventos_total = 0
        self._eventos_por_mu = {}
        self.avisos = queue.Queue()         # (hora, id, mu, ativa, expressão) para a interface
        self.mudou = threading.Event()      # acorda a thread de relatório
        self._proximo_id = 1                # IDs são automáticos e nunca reaproveitados na mesma execução
        self.relogio = time.monotonic       # trocado nos testes
        self.notificador = None             # NotificadorTelegram, quando configurado

    def adicionar(self, texto, alvo=TODAS, salvar=True, id_=None, atraso_ms=0, etiqueta="", cor="",
                  telegram=False):
        """Cria a condição e devolve-a. O ID é o próximo inteiro livre.

        REQUISITO 1: a condição recebe um ID inteiro automático (1, 2, 3...), que não
        é reaproveitado depois de uma remoção. A expressão é validada aqui (analisar):
        texto inválido levanta erro e nenhuma thread é criada.

        id_ só é passado ao recarregar condições salvas, para que mantenham o ID.
        """
        alvo = (alvo or TODAS).strip() or TODAS
        if id_ is not None:
            texto_id = str(id_).strip()
            if not (texto_id.isascii() and texto_id.isdigit()):
                raise ValueError("o ID deve ser um número inteiro (ex.: 1, 2, 3), não %r" % texto_id)
            id_ = str(int(texto_id))       # "01" e "1" são o mesmo ID
        with self._trava:
            if id_ is None:
                id_ = str(self._proximo_id)
            elif id_ in self._condicoes:
                raise ValueError("já existe uma condição com o ID %s" % id_)
            condicao = Condicao(id_, texto, alvo, self.tabela, self._mudou, self.intervalo_min_s,
                                atraso_ms, self.relogio, etiqueta, cor, telegram)
            self._proximo_id = max(self._proximo_id, int(id_) + 1)
            for _, nome in condicao.expressao.campos:
                base, _, sufixo = nome.rpartition("_")
                if base and sufixo in SUFIXOS:
                    self.tabela.registrar_agregado(base)
            self._condicoes[id_] = condicao
        condicao.start()
        self.mudou.set()
        if salvar:
            self.salvar()
        return condicao

    def remover(self, id_, salvar=True):
        with self._trava:
            condicao = self._condicoes.pop(id_, None)
        if condicao is None:
            return False
        condicao.parar()
        condicao.join(timeout=2.0)
        self.mudou.set()
        if salvar:
            self.salvar()
        return True

    def editar(self, id_, texto, alvo=TODAS, atraso_ms=0, salvar=True, etiqueta="", cor="",
               telegram=False):
        """Troca a condição `id_` por uma nova com os valores dados, mantendo ID e posição.

        A nova condição é montada antes da troca: se a expressão ou o atraso forem
        inválidos, levanta ValueError e a condição antiga continua rodando. A contagem
        de eventos da condição recomeça do zero, porque passa a ser outra regra.
        """
        id_ = str(id_)
        alvo = (alvo or TODAS).strip() or TODAS
        nova = Condicao(id_, texto, alvo, self.tabela, self._mudou, self.intervalo_min_s,
                        atraso_ms, self.relogio, etiqueta, cor, telegram)
        with self._trava:
            antiga = self._condicoes.get(id_)
            if antiga is None:
                raise ValueError("não existe condição com o ID %s" % id_)
            for _, nome in nova.expressao.campos:
                base, _, sufixo = nome.rpartition("_")
                if base and sufixo in SUFIXOS:
                    self.tabela.registrar_agregado(base)
            self._condicoes[id_] = nova     # mesma chave: a posição na lista não muda
        antiga.parar()
        antiga.join(timeout=2.0)
        nova.start()
        self.mudou.set()
        if salvar:
            self.salvar()
        return nova

    def parar(self):
        with self._trava:
            condicoes = list(self._condicoes.values())
        for condicao in condicoes:
            condicao.parar()
        for condicao in condicoes:
            condicao.join(timeout=2.0)

    def _mudou(self, condicao, mu, ativa):
        """Chamado pela thread da condição quando o estado dela muda numa MU.

        REQUISITO 2: põe o aviso na fila que a interface esvazia ("<ID> condição atendida!").
        REQUISITO 4: se a condição está marcada com Telegram, manda a mensagem
        (em outra thread, para não atrasar a avaliação).
        Também acorda a thread de relatório, que manda um RELATORIO_M4 na hora.
        """
        with self._trava:
            if self._condicoes.get(condicao.id) is not condicao:
                return                      # condição removida ou trocada por uma edição
        if ativa:
            with self._trava:
                self._eventos_total += 1
                self._eventos_por_mu[mu] = self._eventos_por_mu.get(mu, 0) + 1
        hora = time.time()
        self.avisos.put((hora, condicao.id, mu, ativa, condicao.expressao.texto, condicao.etiqueta))
        if ativa and condicao.telegram and self.notificador is not None:
            self.notificador.avisar(condicao.id, condicao.etiqueta, condicao.expressao.texto, mu, hora)
        self.mudou.set()

    # ---- consultas -----------------------------------------------------------

    def cor_de(self, id_):
        """Cor de destaque da condição `id_` (a padrão se não tiver ou se já foi removida)."""
        with self._trava:
            condicao = self._condicoes.get(id_)
        return (condicao and condicao.cor) or COR_PADRAO

    def quantidade(self):
        with self._trava:
            return len(self._condicoes)

    def resumo(self):
        with self._trava:
            condicoes = list(self._condicoes.values())
        return [c.resumo() for c in condicoes]

    def contadores(self):
        """(eventos no total, eventos por MU) desde a partida."""
        with self._trava:
            return self._eventos_total, dict(self._eventos_por_mu)

    def atendidas_no_periodo(self):
        """Lista de (id, expressão, MUs, etiqueta, cor) para o relatório; zera o período."""
        with self._trava:
            condicoes = list(self._condicoes.values())
        saida = []
        for condicao in condicoes:
            mus = condicao.atendidas_no_periodo()
            if mus:
                saida.append((condicao.id, condicao.expressao.texto, mus, condicao.etiqueta, condicao.cor))
        return saida

    # ---- persistência --------------------------------------------------------

    def salvar(self):
        if not self.arquivo:
            return
        with self._trava:
            dados = [{"id": c.id, "etiqueta": c.etiqueta, "cor": c.cor, "telegram": c.telegram,
                      "expressao": c.expressao.texto, "alvo": c.alvo,
                      "atraso_ms": c.atraso_ms}
                     for c in self._condicoes.values()]
        temporario = self.arquivo + ".tmp"
        with open(temporario, "w", encoding="utf-8") as arquivo:
            json.dump(dados, arquivo, ensure_ascii=False, indent=2)
        os.replace(temporario, self.arquivo)

    def carregar(self):
        """Recria as condições salvas. Devolve a lista de erros (texto)."""
        if not self.arquivo or not os.path.exists(self.arquivo):
            return []
        erros = []
        try:
            with open(self.arquivo, encoding="utf-8") as arquivo:
                dados = json.load(arquivo)
        except (OSError, ValueError) as erro:
            return ["não foi possível ler %s: %s" % (self.arquivo, erro)]
        for item in dados if isinstance(dados, list) else []:
            try:
                self.adicionar(item["expressao"], item.get("alvo", TODAS), salvar=False,
                               id_=item["id"], atraso_ms=item.get("atraso_ms", 0), etiqueta=item.get("etiqueta", ""),
                               cor=item.get("cor", ""), telegram=bool(item.get("telegram", False)))
            except (KeyError, TypeError, ValueError) as erro:
                erros.append("condição ignorada (%s): %s" % (item, erro))
        return erros
