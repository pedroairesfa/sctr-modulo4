"""Interface gráfica (tkinter, biblioteca padrão).

A janela nunca é tocada pelas outras threads: a cada 100 ms ela mesma consulta
o estado (condições, MUs, contadores) e esvazia a fila de avisos.
"""
import os
import queue
import time
import tkinter as tk
from tkinter import colorchooser, ttk

from .condicoes import COR_PADRAO, SEM_MU, TODAS, texto_do_aviso
from .expressao import ErroExpressao
from .sistema import cabecalho, resumo_rede
from .som import tocar as tocar_som

PERIODO_TELA_MS = 100
PERIODO_CAPTURA_S = 15       # com --registrar: uma captura periódica da janela
MAX_AVISOS = 500
ROTULO_TODAS = "* (cada MU)"
AJUDA = ("Exemplo: Ia > 15 A && Ic,min > 3 A && trip        Operadores: > < >= <= = !=  &&  ||  !  ( )\n"
         "Campos: Ia Ib Ic trip trip50 trip51 evento erro, ou qualquer campo do JSON (rmsRapido_A, estado...)\n"
         "Sufixos: ,min ,max ,med (janela de 1 s)        Outra MU ou chave: MU-02.Ia, CH-01.estado == \"ABERTA\"\n"
         "Atraso: a condição só conta como atendida se ficar verdadeira sem parar por esse tempo")


def _onde(mus):
    return "" if mus == [SEM_MU] else " (%s)" % ", ".join(mus)


def texto_estado(estados, aguardando=()):
    """Resume o estado por MU de uma condição em (texto, atendida?)."""
    ativas = sorted(mu for mu, valor in estados.items() if valor is True)
    if ativas:
        return "ATENDIDA" + _onde(ativas), True
    if aguardando:
        return "aguardando atraso" + _onde(list(aguardando)), False
    if any(valor is False for valor in estados.values()):
        return "não atendida", False
    return "sem dados", False


def cor_do_texto(fundo):
    """Preto ou branco, o que for legível sobre a cor de fundo "#rrggbb"."""
    r, g, b = (int(fundo[i:i + 2], 16) for i in (1, 3, 5))
    return "#000000" if 0.299 * r + 0.587 * g + 0.114 * b > 140 else "#ffffff"


def numero(valor):
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return "—"
    return ("%.3f" % valor).replace(".", ",")


class Janela:
    def __init__(self, raiz, sistema):
        self.raiz = raiz
        self.sistema = sistema
        self._recebidos_antes = 0
        self._instante_antes = time.monotonic()
        self._taxa = 0.0
        raiz.title("Módulo 4 – Filtragem de parâmetros e eventos em tempo real")
        raiz.geometry("1000x640")
        raiz.minsize(820, 520)
        self._montar()
        for aviso in sistema.avisos_partida:
            self._incluir_aviso("aviso: " + aviso, False)
        self._preparar_capturas()
        self.tique()

    # ---- montagem ------------------------------------------------------------

    def _montar(self):
        raiz = self.raiz
        raiz.columnconfigure(0, weight=1)
        raiz.rowconfigure(1, weight=3)
        raiz.rowconfigure(2, weight=2)

        nova = ttk.LabelFrame(raiz, text="Nova condição")
        nova.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 4))
        nova.columnconfigure(5, weight=1)
        ttk.Label(nova, text="Etiqueta").grid(row=0, column=0, padx=(8, 2), pady=6)
        self.campo_etiqueta = ttk.Entry(nova, width=22)
        self.campo_etiqueta.grid(row=0, column=1, padx=2)
        self.campo_etiqueta.bind("<Return>", lambda _evento: self.adicionar())
        ttk.Label(nova, text="MU alvo").grid(row=0, column=2, padx=(10, 2))
        self.campo_alvo = ttk.Combobox(nova, width=12, values=[ROTULO_TODAS])
        self.campo_alvo.set(ROTULO_TODAS)
        self.campo_alvo.grid(row=0, column=3, padx=2)
        ttk.Label(nova, text="Condição").grid(row=0, column=4, padx=(10, 2))
        self.campo_expressao = ttk.Entry(nova)
        self.campo_expressao.grid(row=0, column=5, sticky="ew", padx=2)
        self.campo_expressao.bind("<Return>", lambda _evento: self.adicionar())
        ttk.Label(nova, text="Atraso (ms)").grid(row=0, column=6, padx=(10, 2))
        self.campo_atraso = ttk.Spinbox(nova, from_=0, to=600000, increment=100, width=7)
        self.campo_atraso.set("0")
        self.campo_atraso.grid(row=0, column=7, padx=2)
        self.marcar_som = tk.BooleanVar(value=False)
        ttk.Checkbutton(nova, text="Tocar som", variable=self.marcar_som).grid(row=0, column=8, padx=(10, 2))
        self._cor = ""                      # "" = cor padrão de destaque
        self.botao_cor = tk.Button(nova, text="Cor", width=5, relief="groove", command=self.escolher_cor)
        self.botao_cor.grid(row=0, column=9, padx=(10, 2))
        self._mostrar_cor()
        self._editando = None               # ID da condição em edição, ou None ao criar
        self.quadro_nova = nova
        self.botao_salvar = ttk.Button(nova, text="Adicionar", command=self.adicionar)
        self.botao_salvar.grid(row=0, column=10, padx=(8, 2))
        self.botao_cancelar = ttk.Button(nova, text="Cancelar", command=self.cancelar_edicao)
        self.botao_cancelar.grid(row=0, column=11, padx=(2, 8))
        self.botao_cancelar.grid_remove()   # só aparece durante a edição
        ttk.Label(nova, text=AJUDA, foreground="#555555", justify="left").grid(
            row=1, column=0, columnspan=12, sticky="w", padx=8)
        self.rotulo_erro = ttk.Label(nova, text="", foreground="#b00020")
        self.rotulo_erro.grid(row=2, column=0, columnspan=12, sticky="w", padx=8, pady=(0, 4))

        quadro = ttk.LabelFrame(raiz, text="Condições (uma thread cada)")
        quadro.grid(row=1, column=0, sticky="nsew", padx=8, pady=4)
        quadro.columnconfigure(0, weight=1)
        quadro.rowconfigure(0, weight=1)
        colunas = (("id", "ID", 35), ("etiqueta", "Etiqueta", 140), ("alvo", "MU alvo", 80),
                   ("expressao", "Condição", 240), ("atraso", "Atraso", 55), ("som", "Som", 40),
                   ("estado", "Estado", 170), ("eventos", "Eventos", 60), ("mudanca", "Última mudança", 105))
        self.arvore = ttk.Treeview(quadro, columns=[c[0] for c in colunas], show="headings", height=8)
        for nome, titulo, largura in colunas:
            self.arvore.heading(nome, text=titulo)
            self.arvore.column(nome, width=largura, anchor="w", stretch=(nome in ("expressao", "etiqueta")))
        self._tags_de_cor = set()          # uma tag por cor de destaque já usada na tabela
        self.arvore.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        barra = ttk.Scrollbar(quadro, orient="vertical", command=self.arvore.yview)
        barra.grid(row=0, column=1, sticky="ns", pady=6)
        self.arvore.configure(yscrollcommand=barra.set)
        botoes = ttk.Frame(quadro)
        botoes.grid(row=1, column=0, sticky="w", padx=6, pady=(0, 6))
        ttk.Button(botoes, text="Editar selecionada", command=self.editar).pack(side="left", padx=(0, 6))
        ttk.Button(botoes, text="Remover selecionada", command=self.remover).pack(side="left")
        self.arvore.bind("<Double-1>", lambda _evento: self.editar())

        baixo = ttk.Frame(raiz)
        baixo.grid(row=2, column=0, sticky="nsew", padx=8, pady=4)
        baixo.columnconfigure(0, weight=3)
        baixo.columnconfigure(1, weight=2)
        baixo.rowconfigure(0, weight=1)

        avisos = ttk.LabelFrame(baixo, text="Avisos")
        avisos.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        avisos.columnconfigure(0, weight=1)
        avisos.rowconfigure(0, weight=1)
        self.lista = tk.Listbox(avisos, activestyle="none")
        self.lista.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        barra = ttk.Scrollbar(avisos, orient="vertical", command=self.lista.yview)
        barra.grid(row=0, column=1, sticky="ns", pady=6)
        self.lista.configure(yscrollcommand=barra.set)

        abas = ttk.Notebook(baixo)
        abas.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        mus = ttk.Frame(abas)
        abas.add(mus, text="MUs conhecidas")
        mus.columnconfigure(0, weight=1)
        mus.rowconfigure(0, weight=1)
        colunas = (("mu", "MU", 70), ("estado", "Estado", 90), ("ia", "Ia (A)", 60), ("ib", "Ib (A)", 60),
                   ("ic", "Ic (A)", 60), ("trip", "Trip", 40), ("eventos", "Eventos", 60), ("perdidos", "Perdidos", 65))
        self.arvore_mus = ttk.Treeview(mus, columns=[c[0] for c in colunas], show="headings", height=6)
        for nome, titulo, largura in colunas:
            self.arvore_mus.heading(nome, text=titulo)
            self.arvore_mus.column(nome, width=largura, anchor="w")
        self.arvore_mus.tag_configure("calada", foreground="#888888")
        self.arvore_mus.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)

        chaves = ttk.Frame(abas)
        abas.add(chaves, text="Chaves")
        chaves.columnconfigure(0, weight=1)
        chaves.rowconfigure(0, weight=1)
        colunas = (("chave", "Chave", 80), ("estado", "Estado", 110), ("bloqueio", "Bloqueada por trip", 130),
                   ("comunicacao", "Comunicação", 110))
        self.arvore_chaves = ttk.Treeview(chaves, columns=[c[0] for c in colunas], show="headings", height=6)
        for nome, titulo, largura in colunas:
            self.arvore_chaves.heading(nome, text=titulo)
            self.arvore_chaves.column(nome, width=largura, anchor="w")
        self.arvore_chaves.tag_configure("calada", foreground="#888888")
        self.arvore_chaves.tag_configure("aberta", background="#f6e3c7")
        self.arvore_chaves.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)

        # Aba para a integração: de quais IPs está chegando o quê.
        rede = ttk.Frame(abas)
        abas.add(rede, text="Rede")
        rede.columnconfigure(0, weight=1)
        rede.rowconfigure(1, weight=1)
        self.rotulo_rede = ttk.Label(rede, text="\n".join(cabecalho(self.sistema)), justify="left")
        self.rotulo_rede.grid(row=0, column=0, sticky="w", padx=6, pady=(6, 0))
        colunas = (("ip", "IP de origem", 110), ("pacotes", "Pacotes", 70), ("idade", "Último (s)", 70),
                   ("tipos", "Tipos recebidos", 300))
        self.arvore_rede = ttk.Treeview(rede, columns=[c[0] for c in colunas], show="headings", height=4)
        for nome, titulo, largura in colunas:
            self.arvore_rede.heading(nome, text=titulo)
            self.arvore_rede.column(nome, width=largura, anchor="w", stretch=(nome == "tipos"))
        self.arvore_rede.tag_configure("calada", foreground="#888888")
        self.arvore_rede.grid(row=1, column=0, sticky="nsew", padx=6, pady=6)
        self.rotulo_invalido = ttk.Label(rede, text="", foreground="#b00020", justify="left")
        self.rotulo_invalido.grid(row=2, column=0, sticky="w", padx=6, pady=(0, 6))

        self.barra_estado = ttk.Label(raiz, text="", anchor="w", relief="sunken")
        self.barra_estado.grid(row=3, column=0, sticky="ew")

    # ---- ações do usuário ----------------------------------------------------

    def adicionar(self):
        """Cria a condição do formulário ou, em edição, salva a alteração."""
        alvo = self.campo_alvo.get().strip()
        if not alvo or alvo.startswith("*"):
            alvo = TODAS
        condicoes = self.sistema.condicoes
        try:
            texto_atraso = self.campo_atraso.get().strip() or "0"
            if not texto_atraso.isdigit():
                raise ValueError("o atraso deve ser um número inteiro de milissegundos, não %r" % texto_atraso)
            opcoes = dict(som=self.marcar_som.get(), atraso_ms=int(texto_atraso),
                          etiqueta=self.campo_etiqueta.get(), cor=self._cor)
            if self._editando is None:
                condicao = condicoes.adicionar(self.campo_expressao.get(), alvo, **opcoes)
                mensagem = "Condição %s%s criada%s." % (condicao.id, " (%s)" % condicao.etiqueta if condicao.etiqueta else "",
                                                       ", com som" if condicao.som else "")
            else:
                condicao = condicoes.editar(self._editando, self.campo_expressao.get(), alvo, **opcoes)
                mensagem = "Condição %s alterada; a contagem de eventos recomeçou." % condicao.id
        except (ErroExpressao, ValueError, OSError) as erro:
            acao = "Condição recusada" if self._editando is None else "Alteração recusada (a condição antiga continua)"
            self.rotulo_erro.configure(text="%s: %s" % (acao, erro), foreground="#b00020")
            return
        self._limpar_formulario()
        self.rotulo_erro.configure(text=mensagem, foreground="#2f6f3e")
        self.atualizar_condicoes()

    def editar(self):
        """Carrega a condição selecionada no formulário."""
        selecao = self.arvore.selection()
        if not selecao:
            self.rotulo_erro.configure(text="Selecione uma condição na tabela para editar.", foreground="#b00020")
            return
        resumo = next((r for r in self.sistema.condicoes.resumo() if r["id"] == selecao[0]), None)
        if resumo is None:
            return
        self._editando = resumo["id"]
        self.campo_alvo.set(ROTULO_TODAS if resumo["alvo"] == TODAS else resumo["alvo"])
        self.campo_expressao.delete(0, "end")
        self.campo_expressao.insert(0, resumo["expressao"])
        self.campo_etiqueta.delete(0, "end")
        self.campo_etiqueta.insert(0, resumo["etiqueta"])
        self._cor = resumo["cor"]
        self._mostrar_cor()
        self.campo_atraso.set(str(resumo["atraso_ms"]))
        self.marcar_som.set(resumo["som"])
        self.quadro_nova.configure(text="Editando a condição %s" % resumo["id"])
        self.botao_salvar.configure(text="Salvar alteração")
        self.botao_cancelar.grid()
        self.rotulo_erro.configure(text="")
        self.campo_etiqueta.focus_set()

    def cancelar_edicao(self):
        self._limpar_formulario()
        self.rotulo_erro.configure(text="")

    def escolher_cor(self):
        """Abre o seletor de cores do sistema; Cancelar no seletor volta à cor padrão."""
        _, escolhida = colorchooser.askcolor(color=self._cor or COR_PADRAO, parent=self.raiz,
                                             title="Cor da condição quando atendida")
        self._cor = escolhida.lower() if escolhida else ""
        self._mostrar_cor()

    def _mostrar_cor(self):
        fundo = self._cor or COR_PADRAO
        self.botao_cor.configure(background=fundo, activebackground=fundo, foreground=cor_do_texto(fundo),
                                 activeforeground=cor_do_texto(fundo), text="Cor" if self._cor else "Cor*")

    def _tag_cor(self, cor):
        """Tag da tabela para a cor de destaque `cor`, criada na primeira vez."""
        tag = "cor" + cor[1:]
        if tag not in self._tags_de_cor:
            self.arvore.tag_configure(tag, background=cor, foreground=cor_do_texto(cor))
            self._tags_de_cor.add(tag)
        return tag

    def _limpar_formulario(self):
        if self._editando is not None:      # tira a seleção, para a cor da linha voltar a aparecer
            self.arvore.selection_remove(*self.arvore.selection())
        self._editando = None
        self._cor = ""
        self._mostrar_cor()
        self.campo_etiqueta.delete(0, "end")
        self.campo_alvo.set(ROTULO_TODAS)
        self.campo_expressao.delete(0, "end")
        self.marcar_som.set(False)
        self.campo_atraso.set("0")
        self.quadro_nova.configure(text="Nova condição")
        self.botao_salvar.configure(text="Adicionar")
        self.botao_cancelar.grid_remove()

    def remover(self):
        for id_ in self.arvore.selection():
            self.sistema.condicoes.remover(id_)
            if id_ == self._editando:
                self.cancelar_edicao()
        self.atualizar_condicoes()

    # ---- atualização periódica -----------------------------------------------

    def tique(self):
        self.esvaziar_avisos()
        self.atualizar_condicoes()
        self.atualizar_mus()
        self.atualizar_chaves()
        self.atualizar_rede()
        self.atualizar_barra()
        self.raiz.after(PERIODO_TELA_MS, self.tique)

    def _incluir_aviso(self, texto, destaque, cor=None):
        self.lista.insert(0, texto)
        if destaque and cor:
            self.lista.itemconfigure(0, background=cor, foreground=cor_do_texto(cor))
        elif destaque:
            self.lista.itemconfigure(0, foreground="#b00020")
        if self.lista.size() > MAX_AVISOS:
            self.lista.delete(MAX_AVISOS, "end")

    def esvaziar_avisos(self):
        condicoes = self.sistema.condicoes
        while True:
            try:
                aviso = condicoes.avisos.get_nowait()
            except queue.Empty:
                return
            self._incluir_aviso(texto_do_aviso(aviso), aviso[3], condicoes.cor_de(aviso[1]) if aviso[3] else None)
            if aviso[3] and condicoes.som_de(aviso[1]):
                tocar_som(self.raiz.bell)
            self._capturar_logo("aviso %s %s %s" % (aviso[1], aviso[2], "ativa" if aviso[3] else "inativa"))

    # ---- capturas da janela (só com --registrar) -----------------------------

    def _preparar_capturas(self):
        self._pasta_capturas = None
        self._capturas = 0
        self._captura_pendente = None
        registro = self.sistema.registro
        if registro is None:
            return
        try:
            from PIL import ImageGrab
        except ImportError:
            registro.evento("captura_indisponivel", motivo="Pillow não instalado (pip install pillow)")
            return
        self._grab = ImageGrab.grab
        self._pasta_capturas = registro.caminho.rsplit(".", 1)[0] + "_capturas"
        os.makedirs(self._pasta_capturas, exist_ok=True)
        self.raiz.bind("<F12>", lambda _evento: self._capturar_logo("F12"))
        self.raiz.after(2000, self._capturar_periodico)

    def _capturar_periodico(self):
        self._capturar_logo("periódica")
        self.raiz.after(PERIODO_CAPTURA_S * 1000, self._capturar_periodico)

    def _capturar_logo(self, motivo):
        """Agenda a captura para depois do próximo desenho (a tela já mostra o aviso)."""
        if self._pasta_capturas is None or self._captura_pendente is not None:
            return
        self._captura_pendente = self.raiz.after(PERIODO_TELA_MS + 50, self._capturar, motivo)

    def _capturar(self, motivo):
        self._captura_pendente = None
        raiz = self.raiz
        raiz.update_idletasks()
        x, y, largura, altura = raiz.winfo_rootx(), raiz.winfo_rooty(), raiz.winfo_width(), raiz.winfo_height()
        self._capturas += 1
        nome = "captura_%04d.png" % self._capturas
        try:
            # Com a escala do Windows acima de 100 %, o tkinter fala em pixels lógicos e a
            # captura em pixels físicos: a tela inteira dá o fator entre os dois.
            tela = self._grab()
            fator = tela.width / float(raiz.winfo_screenwidth())
            caixa = tuple(int(round(v * fator)) for v in (x, y, x + largura, y + altura))
            tela.crop(caixa).save(os.path.join(self._pasta_capturas, nome))
        except Exception as erro:   # minimizada, tela bloqueada etc.: segue sem a captura
            self.sistema.registro.evento("captura_falhou", motivo=motivo, erro=repr(erro))
            return
        self.sistema.registro.evento("captura", arquivo=nome, motivo=motivo)

    @staticmethod
    def _sincronizar(arvore, linhas):
        """linhas: {iid: (valores, tags)}. Atualiza sem recriar (mantém a seleção)."""
        for iid in arvore.get_children():
            if iid not in linhas:
                arvore.delete(iid)
        for iid, (valores, tags) in linhas.items():
            if arvore.exists(iid):
                arvore.item(iid, values=valores, tags=tags)
            else:
                arvore.insert("", "end", iid=iid, values=valores, tags=tags)

    def atualizar_condicoes(self):
        linhas = {}
        for resumo in self.sistema.condicoes.resumo():
            estado, atendida = texto_estado(resumo["estados"], resumo["aguardando"])
            mudanca = resumo["ultima_mudanca"]
            hora = time.strftime("%H:%M:%S", time.localtime(mudanca)) if mudanca else "—"
            alvo = ROTULO_TODAS if resumo["alvo"] == TODAS else resumo["alvo"]
            som = "sim" if resumo["som"] else "—"
            atraso = "%d ms" % resumo["atraso_ms"] if resumo["atraso_ms"] else "—"
            linhas[resumo["id"]] = ((resumo["id"], resumo["etiqueta"] or "—", alvo, resumo["expressao"], atraso, som, estado,
                                     resumo["eventos"], hora),
                                    (self._tag_cor(resumo["cor"] or COR_PADRAO),) if atendida else ())
        self._sincronizar(self.arvore, linhas)

    def atualizar_mus(self):
        tabela = self.sistema.tabela
        _, eventos_por_mu = self.sistema.condicoes.contadores()
        linhas = {}
        for mu in tabela.mus():
            campos = tabela.instantaneo(mu)
            online = tabela.online(mu)
            estado = {True: "ativa", False: "SEM COM.", None: "sem telemetria"}[online]
            if online and campos.get("estado") in ("EVENTO", "ERRO"):
                estado = campos["estado"]
            perdidos = self.sistema.recepcao.por_mu.get(mu, {}).get("perdidos", 0)
            medidas = [numero(campos.get(f)) if online else "—" for f in ("Ia", "Ib", "Ic")]
            linhas[mu] = ((mu, estado, *medidas, "SIM" if campos.get("trip") else "não",
                           eventos_por_mu.get(mu, 0), perdidos),
                          ("calada",) if online is False else ())
        self._sincronizar(self.arvore_mus, linhas)
        self.campo_alvo.configure(values=[ROTULO_TODAS] + list(linhas))

    def atualizar_chaves(self):
        tabela = self.sistema.tabela
        linhas = {}
        for chave in tabela.chaves():
            campos = tabela.instantaneo(chave)
            online = tabela.online(chave)
            estado = campos.get("estado", "—") if online else "?"
            bloqueio = campos.get("bloqueadaTrip")
            bloqueio = "—" if bloqueio is None or not online else ("SIM" if bloqueio else "não")
            tags = ("calada",) if online is False else (("aberta",) if estado == "ABERTA" else ())
            linhas[chave] = ((chave, estado, bloqueio, "ok" if online else "SEM COM."), tags)
        self._sincronizar(self.arvore_chaves, linhas)

    def atualizar_rede(self):
        linhas = {}
        for ip, tipos, pacotes, idade in resumo_rede(self.sistema):
            linhas[ip] = ((ip, pacotes, "%.1f" % idade, tipos), ("calada",) if idade > 2.0 else ())
        self._sincronizar(self.arvore_rede, linhas)
        invalido = self.sistema.recepcao.ultimo_invalido
        if invalido:
            self.rotulo_invalido.configure(text="Último pacote recusado, de %s: %r" % invalido)

    def atualizar_barra(self):
        sistema = self.sistema
        agora = time.monotonic()
        if agora - self._instante_antes >= 1.0:
            recebidos = sistema.recepcao.recebidos
            self._taxa = (recebidos - self._recebidos_antes) / (agora - self._instante_antes)
            self._recebidos_antes, self._instante_antes = recebidos, agora
        total, _ = sistema.condicoes.contadores()
        rede = sistema.recepcao.erro_rede or sistema.relatorio.erro_rede
        partes = [
            "rede: " + ("FALHA (%s), tentando de novo" % rede if rede else "ok"),
            "pacotes: %d (%.0f/s)" % (sistema.recepcao.recebidos, self._taxa),
            "inválidos: %d" % sistema.recepcao.invalidos,
            "eventos: %d" % total,
            "relatório nº %d → %s" % (sistema.relatorio.sequencia, ", ".join(sistema.config["destinos_relatorio"])),
            "escuta UDP: %s" % ", ".join(str(p) for p in sistema.recepcao.portas),
        ]
        self.barra_estado.configure(text="   │   ".join(partes))


def abrir(sistema, duracao_s=None):
    """Abre a janela e só volta quando ela fecha (ou depois de duracao_s)."""
    raiz = tk.Tk()
    janela = Janela(raiz, sistema)
    if duracao_s is not None:
        raiz.after(int(duracao_s * 1000), raiz.destroy)
    raiz.mainloop()
    return janela
