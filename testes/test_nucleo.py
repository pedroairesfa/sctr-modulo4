"""Testes do núcleo: tradução dos pacotes, tabela, condições e relatório.

Os pacotes de exemplo são os do GUIA_INTEGRACAO.md do Módulo 1 e o formato de
utils/source/packets.c do Módulo 2 (branch feature).
"""
import json
import os
import socket
import tempfile
import time
import unittest

from modulo4.condicoes import COR_PADRAO, SEM_MU, GerenciadorCondicoes, texto_do_aviso
from modulo4.estado import TabelaValores
from modulo4.recepcao import ThreadRecepcao, normalizar
from modulo4.relatorio import ThreadRelatorio

PERIODICA = json.loads(
    '{"versao":1,"tipo":"MED_PERIODICA","idMU":"MU-01","sequencia":1042,"timestampMonotonicUs":123456789,'
    '"estado":"NORMAL","janelaRms":64,"rmsA":2.310,"rmsB":2.280,"rmsC":2.350,"iref":{"A":2.305,"B":2.279,"C":2.351},'
    '"saturado":[],"versaoConfig":8,"pacotesDescartados":0,"causaErro":null,"causaReinicio":null}')
EVENTO = json.loads(
    '{"versao":1,"tipo":"MED_EVENTO","idMU":"MU-01","sequencia":1044,"timestampMonotonicUs":123457570,'
    '"estado":"EVENTO","fasesDisparadas":["A"],"fasesAtivas":["A"],"rmsRapido":{"A":5.870,"B":2.290,"C":2.340},'
    '"janelaRms":64,"rmsJanela":{"A":4.120,"B":2.285,"C":2.348},"iref":{"A":2.305,"B":2.279,"C":2.351},'
    '"limiar":{"A":0.576,"B":0.570,"C":0.588},"periodoNominalUs":781,"indicePrimeiraAmostra":31203,'
    '"amostras":{"A":[7.912,8.105,8.214],"B":[-3.101,-3.012,-2.915],"C":[-0.402,-0.611,-0.815]},'
    '"saturado":[],"versaoConfig":8,"pacotesDescartados":0}')
TRIP = json.loads(
    '{"tipo":"protection_event","mcu_id":1,"ts":1733300000123,"function":50,"event":"start","trip":true,'
    '"result50":1,"result51":0,"current":812.5,"seq":0}')
# Formato recebido do Módulo 6 no ensaio de 07/12/2026.
CHAVE = json.loads('{"tipo":"EST_CHAVE","idChave":"CH-01","estado":"FECHADA","bloqueadaTrip":false,'
                   '"idRequisicao":7,"timestampMs":1192760}')
# Campos que modulo3/recepcao.py exige no RELATORIO_M4.
OBRIGATORIOS_M3 = ["sequencia", "timestampMs", "qtdCondicoes", "condicoesAtendidas"]


class Relogio:
    def __init__(self):
        self.agora = 100.0

    def __call__(self):
        return self.agora


def periodica(id_mu, a, b, c, sequencia=1):
    return dict(PERIODICA, idMU=id_mu, rmsA=a, rmsB=b, rmsC=c, sequencia=sequencia)


class TestNormalizar(unittest.TestCase):
    def test_med_periodica(self):
        escopo, tipo, campos, telemetria = normalizar(PERIODICA)
        self.assertEqual((escopo, tipo, telemetria), ("MU-01", "mu", True))
        self.assertEqual((campos["Ia"], campos["Ib"], campos["Ic"]), (2.310, 2.280, 2.350))
        self.assertEqual(campos["iref_A"], 2.305)
        self.assertEqual((campos["evento"], campos["erro"], campos["estado"]), (0, 0, "NORMAL"))

    def test_med_evento_usa_rms_rapido(self):
        _, _, campos, _ = normalizar(EVENTO)
        self.assertEqual((campos["Ia"], campos["Ib"], campos["Ic"]), (5.870, 2.290, 2.340))
        self.assertEqual(campos["evento"], 1)
        self.assertEqual(campos["fasesDisparadas_qtd"], 1)

    def test_estado_erro_tem_rms_nulo(self):
        pacote = dict(PERIODICA, estado="ERRO", rmsA=None, rmsB=None, rmsC=None)
        _, _, campos, _ = normalizar(pacote)
        self.assertIsNone(campos["Ia"])
        self.assertEqual(campos["erro"], 1)

    def test_protection_event_vai_para_a_mu(self):
        escopo, tipo, campos, telemetria = normalizar(TRIP)
        self.assertEqual((escopo, tipo, telemetria), ("MU-01", "mu", False))
        self.assertIs(campos["trip"], True)
        self.assertEqual((campos["trip50"], campos["trip51"]), (1, 0))
        self.assertNotIn("tipo", campos)
        self.assertEqual(normalizar(TRIP, {"1": "MU-ALIM"})[0], "MU-ALIM")
        self.assertEqual(normalizar(dict(TRIP, mcu_id=12))[0], "MU-12")

    def test_outros_modulos_e_lixo(self):
        chave = {"tipo": "EST_CHAVE", "idChave": "CH-03", "estado": "ABERTA", "idRequisicao": 0, "timestampMs": 1}
        escopo, tipo, campos, _ = normalizar(chave)
        self.assertEqual((escopo, tipo, campos["estado"]), ("CH-03", "chave", "ABERTA"))
        self.assertEqual(normalizar({"tipo": "ALARME_CEP", "idAlarme": 7})[0], "ALARME_CEP")
        self.assertIsNone(normalizar({"tipo": "RELATORIO_M4", "sequencia": 1}))
        self.assertIsNone(normalizar({"id": 1, "current": 3}))
        self.assertIsNone(normalizar(dict(PERIODICA, idMU=None)))
        self.assertIsNone(normalizar(dict(TRIP, mcu_id=None)))

    def test_protection_event_com_o_id_do_modulo_1(self):
        # Formas que o Módulo 2 pode adotar ao passar a ler os pacotes do Módulo 1.
        self.assertEqual(normalizar(dict(TRIP, mcu_id="MU-01"))[0], "MU-01")
        self.assertEqual(normalizar(dict(TRIP, mcu_id="1"))[0], "MU-01")
        sem_mcu = {chave: valor for chave, valor in TRIP.items() if chave != "mcu_id"}
        escopo, _, campos, _ = normalizar(dict(sem_mcu, idMU="MU-07"))
        self.assertEqual(escopo, "MU-07")
        self.assertNotIn("idMU", campos)


class TestRecepcao(unittest.TestCase):
    def test_lixo_nao_derruba_e_perdas_sao_contadas(self):
        tabela = TabelaValores()
        rx = ThreadRecepcao(tabela, [])
        for dados in (b"Result: 53", b"\xff\xfe", b"[1,2]", b'{"tipo":5}', b'{"tipo":"MED_PERIODICA"}', b""):
            rx.tratar(dados)
        self.assertEqual(tabela.escopos(), [])
        self.assertEqual((rx.invalidos, rx.ignorados), (5, 1))
        self.assertEqual(rx.ultimo_invalido, ("-", b""))
        for sequencia in (1, 2, 5, 6, 0, 1):        # faltaram 3 e 4; depois a MU reiniciou
            rx.tratar(json.dumps(periodica("MU-01", 1, 1, 1, sequencia)).encode())
        self.assertEqual(rx.por_mu["MU-01"]["recebidos"], 6)
        self.assertEqual(rx.por_mu["MU-01"]["perdidos"], 2)
        rx.tratar(json.dumps(TRIP).encode(), "192.168.10.2")
        self.assertEqual(rx.origens["192.168.10.2"]["tipos"], {"protection_event": 1})
        self.assertEqual(rx.origens["-"]["pacotes"], 12)


class TestTabela(unittest.TestCase):
    def setUp(self):
        self.relogio = Relogio()
        self.tabela = TabelaValores(janela_s=1.0, timeout_mu_s=1.0, relogio=self.relogio)

    def test_trip_vale_zero_ate_o_modulo_2_falar(self):
        self.tabela.atualizar("MU-01", {"Ia": 2.0}, telemetria=True)
        self.assertEqual(self.tabela.valor("MU-01", "trip"), 0)
        self.tabela.atualizar("MU-01", {"trip": True})
        self.assertIs(self.tabela.valor("MU-01", "trip"), True)

    def test_mu_calada_fica_desconhecida(self):
        self.tabela.atualizar("MU-01", {"Ia": 2.0}, telemetria=True)
        self.assertIs(self.tabela.online("MU-01"), True)
        self.relogio.agora += 1.5
        self.assertIs(self.tabela.online("MU-01"), False)
        self.assertIsNone(self.tabela.valor("MU-01", "Ia"))
        self.tabela.atualizar("MU-01", {"Ia": 3.0}, telemetria=True)
        self.assertEqual(self.tabela.valor("MU-01", "Ia"), 3.0)

    def test_agregados_na_janela(self):
        self.tabela.registrar_agregado("Ia")
        for valor in (1.0, 5.0, 3.0):
            self.tabela.atualizar("MU-01", {"Ia": valor}, telemetria=True)
            self.relogio.agora += 0.4
        self.assertEqual(self.tabela.valor("MU-01", "Ia_max"), 5.0)
        self.assertEqual(self.tabela.valor("MU-01", "Ia_min"), 3.0)   # o 1,0 já saiu da janela de 1 s
        self.assertEqual(self.tabela.valor("MU-01", "Ia_med"), 4.0)
        self.assertIsNone(self.tabela.valor("MU-01", "Ib_max"))


class TestCondicoes(unittest.TestCase):
    """Usa avaliar_agora() direto, sem depender do tempo das threads."""

    def setUp(self):
        self.relogio = Relogio()
        self.tabela = TabelaValores(relogio=self.relogio)
        self.rx = ThreadRecepcao(self.tabela, [])
        self.gerenciador = GerenciadorCondicoes(self.tabela)
        self.gerenciador.relogio = self.relogio
        self.addCleanup(self.gerenciador.parar)

    def enviar(self, pacote):
        self.rx.tratar(json.dumps(pacote).encode())

    def nova(self, id_, texto, alvo="*", atraso_ms=0):
        """Cria a condição com o ID pedido (os testes conferem os avisos por ID)."""
        condicao = self.gerenciador.adicionar(texto, alvo, id_=id_, atraso_ms=atraso_ms)
        condicao.parar()            # a thread sai; o teste avalia passo a passo
        condicao.join(2.0)
        return condicao

    def avisos(self):
        saida = []
        while not self.gerenciador.avisos.empty():
            _, id_, mu, ativa, _, _ = self.gerenciador.avisos.get()
            saida.append((id_, mu, ativa))
        return saida

    def test_muda_de_estado_uma_vez_por_borda(self):
        condicao = self.nova("1", "Ia > 15 A")
        self.enviar(periodica("MU-01", 10, 1, 1))
        condicao.avaliar_agora()
        self.assertEqual(self.avisos(), [])
        self.enviar(periodica("MU-01", 20, 1, 1))
        condicao.avaliar_agora()
        condicao.avaliar_agora()                    # continua atendida: não repete o aviso
        self.assertEqual(self.avisos(), [("1", "MU-01", True)])
        self.enviar(periodica("MU-01", 10, 1, 1))
        condicao.avaliar_agora()
        self.assertEqual(self.avisos(), [("1", "MU-01", False)])
        self.assertEqual(condicao.resumo()["eventos"], 1)

    def test_cada_mu_e_avaliada_separadamente(self):
        condicao = self.nova("1", "Ia > 15")
        self.enviar(periodica("MU-01", 20, 1, 1))
        self.enviar(periodica("MU-02", 5, 1, 1))
        condicao.avaliar_agora()
        self.assertEqual(condicao.resumo()["estados"], {"MU-01": True, "MU-02": False})
        self.enviar(periodica("MU-02", 30, 1, 1))
        condicao.avaliar_agora()
        self.assertEqual(self.gerenciador.contadores(), (2, {"MU-01": 1, "MU-02": 1}))

    def test_alvo_fixo_e_campo_de_outra_mu(self):
        fixa = self.nova("1", "Ia > 15", alvo="MU-02")
        cruzada = self.nova("2", "MU-01.Ia > MU-02.Ia")
        self.enviar(periodica("MU-01", 20, 1, 1))
        self.enviar(periodica("MU-02", 5, 1, 1))
        fixa.avaliar_agora()
        cruzada.avaliar_agora()
        self.assertEqual(fixa.resumo()["estados"], {"MU-02": False})
        self.assertEqual(cruzada.resumo()["estados"], {SEM_MU: True})

    def test_corrente_do_modulo_1_com_trip_do_modulo_2(self):
        condicao = self.nova("1", "Ia > 15 A && trip")
        self.enviar(periodica("MU-01", 20, 1, 1))
        condicao.avaliar_agora()
        self.assertEqual(condicao.resumo()["estados"], {"MU-01": False})
        self.enviar(TRIP)
        condicao.avaliar_agora()
        self.assertEqual(condicao.resumo()["estados"], {"MU-01": True})
        self.enviar(dict(TRIP, event="end", trip=False, result50=0))
        condicao.avaliar_agora()
        self.assertEqual(self.avisos(), [("1", "MU-01", True), ("1", "MU-01", False)])

    def test_evento_do_modulo_1_e_mu_calada(self):
        condicao = self.nova("1", "Ia > 5 && evento")
        self.enviar(EVENTO)
        condicao.avaliar_agora()
        self.assertEqual(condicao.resumo()["estados"], {"MU-01": True})
        self.relogio.agora += 2.0                   # a MU parou de enviar
        condicao.avaliar_agora()
        self.assertEqual(condicao.resumo()["estados"], {"MU-01": None})
        self.assertEqual(self.avisos(), [("1", "MU-01", True), ("1", "MU-01", False)])

    def test_id_repetido_vazio_e_expressao_invalida(self):
        self.nova("1", "Ia > 1")
        for id_, texto in (("1", "Ia > 2"), ("01", "Ia > 2"), ("", "Ia > 2"), ("C9", "Ia > 2"),
                           ("-1", "Ia > 2"), ("1.5", "Ia > 2"), ("²", "Ia > 2"), ("9", "Ia >")):
            with self.assertRaises(ValueError):
                self.gerenciador.adicionar(texto, id_=id_)
        self.assertEqual(self.gerenciador.quantidade(), 1)
        self.assertTrue(self.gerenciador.remover("1"))
        self.assertFalse(self.gerenciador.remover("1"))

    def test_id_automatico_e_incremental(self):
        ids = []
        for texto in ("Ia > 1", "Ib > 1", "Ic > 1"):
            condicao = self.gerenciador.adicionar(texto)
            ids.append(condicao.id)
        self.assertEqual(ids, ["1", "2", "3"])
        self.gerenciador.remover("3")       # um ID removido não volta na mesma execução
        self.assertEqual(self.gerenciador.adicionar("Ia > 2").id, "4")
        self.gerenciador.adicionar("Ib > 2", id_="10")      # condição recarregada mantém o ID
        self.assertEqual(self.gerenciador.adicionar("Ic > 2").id, "11")
        with self.assertRaises(ValueError):
            self.gerenciador.adicionar("Ia >")              # expressão inválida não gasta ID
        self.assertEqual(self.gerenciador.adicionar("Ia > 3").id, "12")

    def test_atraso_exige_condicao_verdadeira_sem_parar(self):
        condicao = self.nova("1", "Ia > 50 A", atraso_ms=200)
        self.enviar(periodica("MU-01", 80, 1, 1))
        condicao.avaliar_agora()
        self.assertEqual(condicao.resumo()["estados"], {"MU-01": False})
        self.assertEqual(condicao.resumo()["aguardando"], ["MU-01"])
        self.relogio.agora += 0.15
        self.enviar(periodica("MU-01", 1, 1, 1, 2))      # caiu antes dos 200 ms: zera a contagem
        condicao.avaliar_agora()
        self.assertEqual(condicao.resumo()["aguardando"], [])
        self.enviar(periodica("MU-01", 80, 1, 1, 3))
        condicao.avaliar_agora()
        self.relogio.agora += 0.19
        self.enviar(periodica("MU-01", 80, 1, 1, 4))
        condicao.avaliar_agora()
        self.assertEqual(self.avisos(), [])
        self.relogio.agora += 0.02                     # 210 ms verdadeira sem parar
        self.enviar(periodica("MU-01", 80, 1, 1, 5))
        condicao.avaliar_agora()
        self.assertEqual(self.avisos(), [("1", "MU-01", True)])
        self.enviar(periodica("MU-01", 1, 1, 1, 6))      # a desativação não espera
        condicao.avaliar_agora()
        self.assertEqual(self.avisos(), [("1", "MU-01", False)])
        with self.assertRaises(ValueError):
            self.gerenciador.adicionar("Ia > 1", atraso_ms=-5)

    def test_atraso_confirma_sem_pacote_novo(self):
        """A thread acorda sozinha no fim do atraso (a chave pode ficar calada entre pacotes)."""
        condicao = self.gerenciador.adicionar("Ia > 50 A", atraso_ms=100)
        self.gerenciador.relogio = time.monotonic
        condicao._relogio = time.monotonic
        self.tabela._relogio = time.monotonic
        self.enviar(periodica("MU-01", 80, 1, 1))     # um pacote só
        aviso = self.gerenciador.avisos.get(timeout=2.0)
        self.assertEqual(aviso[1:4], (condicao.id, "MU-01", True))

    def test_condicoes_de_chave_do_modulo_6(self):
        aberta = self.nova("1", 'CH-01.estado == "ABERTA"')
        falha = self.nova("2", 'MU-01.trip && CH-01.estado == "FECHADA"', atraso_ms=200)
        sem_trip = self.nova("3", 'CH-01.estado == "ABERTA" && !MU-01.trip')
        todas = (aberta, falha, sem_trip)

        def passo(segundos=0.0):
            self.relogio.agora += segundos
            self.enviar(periodica("MU-01", 2.3, 2.3, 2.3))
            for condicao in todas:
                condicao.avaliar_agora()

        self.enviar(CHAVE)
        passo()
        self.assertEqual(self.avisos(), [])
        # Trip normal: a chave abre em 80 ms, antes do atraso; não há falha de abertura.
        self.enviar(TRIP)
        passo(0.05)
        self.enviar(dict(CHAVE, estado="ABERTA", bloqueadaTrip=True))
        passo(0.08)
        self.assertEqual(self.avisos(), [("1", "-", True)])
        # Fim do trip com a chave ainda aberta: abertura sem trip.
        self.enviar(dict(TRIP, event="end", trip=False, result50=0))
        passo(0.5)
        self.assertEqual(self.avisos(), [("3", "-", True)])
        # Chave fechada de novo e novo trip que ela não obedece: falha de abertura após 200 ms.
        self.enviar(dict(CHAVE, bloqueadaTrip=False))
        passo()
        self.assertEqual(self.avisos(), [("1", "-", False), ("3", "-", False)])
        self.enviar(TRIP)
        passo(0.1)                                   # trip chegou; a chave segue FECHADA
        self.enviar(CHAVE)
        passo(0.15)                                  # 150 ms: ainda dentro do atraso
        self.assertEqual(self.avisos(), [])
        self.enviar(CHAVE)
        passo(0.1)                                   # 250 ms sem abrir: falha de abertura
        self.assertEqual(self.avisos(), [("2", "-", True)])

    def test_chave_calada_fica_desconhecida(self):
        aberta = self.nova("1", 'CH-01.estado == "ABERTA"')
        self.enviar(dict(CHAVE, estado="ABERTA"))
        aberta.avaliar_agora()
        self.assertEqual(self.tabela.chaves(), ["CH-01"])
        self.assertEqual(self.tabela.mus(), [])
        self.relogio.agora += 2.5                     # menos de 3 s: ainda vale
        aberta.avaliar_agora()
        self.assertEqual(aberta.resumo()["estados"], {"-": True})
        self.relogio.agora += 1.0                     # 3,5 s sem EST_CHAVE
        aberta.avaliar_agora()
        self.assertEqual(aberta.resumo()["estados"], {"-": None})
        self.assertIs(self.tabela.online("CH-01"), False)

    def test_edicao_mantem_id_e_posicao_e_zera_eventos(self):
        primeira = self.nova("1", "Ia > 50 A")
        self.nova("2", "Ib > 50 A")
        self.enviar(periodica("MU-01", 80, 1, 1))
        primeira.avaliar_agora()
        self.assertEqual(primeira.resumo()["eventos"], 1)
        self.avisos()
        nova = self.gerenciador.editar("1", "Ia > 100 A", "MU-01", som=True, atraso_ms=300)
        nova.parar()
        nova.join(2.0)
        self.assertFalse(primeira.is_alive())        # a thread antiga parou
        self.assertEqual([r["id"] for r in self.gerenciador.resumo()], ["1", "2"])
        resumo = self.gerenciador.resumo()[0]
        self.assertEqual((resumo["expressao"], resumo["alvo"], resumo["som"], resumo["atraso_ms"], resumo["eventos"]),
                         ("Ia > 100 A", "MU-01", True, 300, 0))
        primeira.avaliar_agora()                     # a antiga não avisa mais nada
        nova.avaliar_agora()
        self.assertEqual(self.avisos(), [])
        self.assertEqual(self.gerenciador.adicionar("Ic > 1").id, "3")   # editar não gasta ID

    def test_edicao_invalida_mantem_a_condicao_antiga(self):
        antiga = self.gerenciador.adicionar("Ia > 50 A")
        for texto, atraso, id_ in (("Ia >", 0, antiga.id), ("Ia > 1", -1, antiga.id), ("Ia > 1", 0, "99")):
            with self.assertRaises(ValueError):
                self.gerenciador.editar(id_, texto, atraso_ms=atraso)
        self.assertTrue(antiga.is_alive())
        self.assertEqual([r["expressao"] for r in self.gerenciador.resumo()], ["Ia > 50 A"])

    def test_edicao_e_salva_no_arquivo(self):
        with tempfile.TemporaryDirectory() as pasta:
            arquivo = os.path.join(pasta, "condicoes.json")
            primeiro = GerenciadorCondicoes(self.tabela, arquivo)
            primeiro.adicionar("Ia > 50 A")
            primeiro.adicionar("Ib > 50 A")
            primeiro.editar("1", 'MU-01.trip && CH-01.estado == "FECHADA"', atraso_ms=200)
            primeiro.parar()
            segundo = GerenciadorCondicoes(self.tabela, arquivo)
            self.addCleanup(segundo.parar)
            self.assertEqual(segundo.carregar(), [])
            self.assertEqual([(r["id"], r["expressao"], r["atraso_ms"]) for r in segundo.resumo()],
                             [("1", 'MU-01.trip && CH-01.estado == "FECHADA"', 200), ("2", "Ib > 50 A", 0)])

    def test_etiqueta_aparece_no_aviso_no_relatorio_e_no_arquivo(self):
        with tempfile.TemporaryDirectory() as pasta:
            arquivo = os.path.join(pasta, "condicoes.json")
            gerenciador = GerenciadorCondicoes(self.tabela, arquivo)
            self.addCleanup(gerenciador.parar)
            curto = gerenciador.adicionar("Ia > 50 A", etiqueta="  Curto   no MU 1 ")
            sem = gerenciador.adicionar("Ib > 50 A")
            self.assertEqual((curto.etiqueta, sem.etiqueta), ("Curto no MU 1", ""))
            with self.assertRaises(ValueError):
                gerenciador.adicionar("Ic > 1", etiqueta="x" * 61)
            self.enviar(periodica("MU-01", 80, 80, 1))
            curto.avaliar_agora()
            sem.avaliar_agora()
            avisos = [gerenciador.avisos.get(timeout=1.0) for _ in range(2)]
            textos = sorted(texto_do_aviso(a)[10:] for a in avisos)
            self.assertEqual(textos, ["Curto no MU 1: condição atendida! (MU-01)", "Ib > 50 A: condição atendida! (MU-01)"])
            relatorio = ThreadRelatorio(gerenciador, ["127.0.0.1:9"]).montar()
            self.assertEqual([(c["descricao"], c["etiqueta"], c["expressao"]) for c in relatorio["condicoesAtendidas"]],
                             [("Curto no MU 1", "Curto no MU 1", "Ia > 50 A"), ("Ib > 50 A", "", "Ib > 50 A")])
            gerenciador.editar(sem.id, "Ib > 60 A", etiqueta="Sobrecarga fase B")
            outro = GerenciadorCondicoes(self.tabela, arquivo)
            self.addCleanup(outro.parar)
            outro.carregar()
            self.assertEqual([(r["id"], r["etiqueta"]) for r in outro.resumo()],
                             [("1", "Curto no MU 1"), ("2", "Sobrecarga fase B")])

    def test_cor_validada_salva_editada_e_no_relatorio(self):
        with tempfile.TemporaryDirectory() as pasta:
            arquivo = os.path.join(pasta, "condicoes.json")
            gerenciador = GerenciadorCondicoes(self.tabela, arquivo)
            self.addCleanup(gerenciador.parar)
            vermelha = gerenciador.adicionar("Ia > 50 A", cor=" #FF0000 ")
            padrao = gerenciador.adicionar("Ib > 50 A")
            self.assertEqual((vermelha.cor, padrao.cor), ("#ff0000", ""))
            self.assertEqual((gerenciador.cor_de(vermelha.id), gerenciador.cor_de(padrao.id), gerenciador.cor_de("99")),
                             ("#ff0000", COR_PADRAO, COR_PADRAO))
            for invalida in ("vermelho", "#ff00", "#gg0000", "ff0000"):
                with self.assertRaises(ValueError):
                    gerenciador.adicionar("Ic > 1", cor=invalida)
            self.enviar(periodica("MU-01", 80, 1, 1))
            vermelha.avaliar_agora()
            relatorio = ThreadRelatorio(gerenciador, ["127.0.0.1:9"]).montar()
            self.assertEqual(relatorio["condicoesAtendidas"][0]["cor"], "#ff0000")
            gerenciador.editar(padrao.id, "Ib > 50 A", cor="#00aa00")
            outro = GerenciadorCondicoes(self.tabela, arquivo)
            self.addCleanup(outro.parar)
            outro.carregar()
            self.assertEqual([(r["id"], r["cor"]) for r in outro.resumo()], [("1", "#ff0000"), ("2", "#00aa00")])

    def test_som_marcado_por_condicao(self):
        com = self.gerenciador.adicionar("Ia > 1", som=True)
        sem = self.gerenciador.adicionar("Ib > 1")
        self.assertTrue(self.gerenciador.som_de(com.id))
        self.assertFalse(self.gerenciador.som_de(sem.id))
        self.assertFalse(self.gerenciador.som_de("99"))
        self.assertEqual([r["som"] for r in self.gerenciador.resumo()], [True, False])

    def test_condicoes_voltam_do_arquivo(self):
        with tempfile.TemporaryDirectory() as pasta:
            arquivo = os.path.join(pasta, "condicoes.json")
            primeiro = GerenciadorCondicoes(self.tabela, arquivo)
            primeiro.adicionar("Ia > 15 A && trip", som=True)
            primeiro.adicionar("Ic,max > 4", alvo="MU-02", atraso_ms=250)
            primeiro.adicionar("Ib > 1")
            primeiro.remover("3")
            primeiro.parar()
            segundo = GerenciadorCondicoes(self.tabela, arquivo)
            self.addCleanup(segundo.parar)
            self.assertEqual(segundo.carregar(), [])
            self.assertEqual([(r["id"], r["expressao"], r["alvo"], r["som"], r["atraso_ms"]) for r in segundo.resumo()],
                             [("1", "Ia > 15 A && trip", "*", True, 0), ("2", "Ic,max > 4", "MU-02", False, 250)])
            self.assertEqual(segundo.adicionar("Ia > 9", salvar=False).id, "3")
            with open(arquivo, "w", encoding="utf-8") as estragado:
                estragado.write('[{"id": "1", "expressao": "Ia >"}, {"id": "2"}]')
            terceiro = GerenciadorCondicoes(self.tabela, arquivo)
            self.addCleanup(terceiro.parar)
            self.assertEqual(len(terceiro.carregar()), 2)
            self.assertEqual(terceiro.quantidade(), 0)

    def test_relatorio_tem_os_campos_do_modulo_3(self):
        condicao = self.nova("07", "Ia > 15")
        self.nova("2", "Ib > 99")
        relatorio = ThreadRelatorio(self.gerenciador, ["127.0.0.1:9"])
        self.enviar(periodica("MU-01", 20, 1, 1))
        condicao.avaliar_agora()
        self.enviar(periodica("MU-01", 1, 1, 1))
        condicao.avaliar_agora()                    # atendeu e deixou de atender dentro do período
        primeiro = relatorio.montar()
        segundo = relatorio.montar()
        for campo in OBRIGATORIOS_M3:
            self.assertIn(campo, primeiro)
        self.assertEqual(primeiro["tipo"], "RELATORIO_M4")
        self.assertEqual(primeiro["qtdCondicoes"], 2)
        self.assertEqual(primeiro["condicoesAtendidas"],
                         [{"idCondicao": 7, "descricao": "Ia > 15", "mus": ["MU-01"],
                           "expressao": "Ia > 15", "etiqueta": "", "cor": None}])
        self.assertEqual(segundo["condicoesAtendidas"], [])
        self.assertEqual((primeiro["sequencia"], segundo["sequencia"]), (1, 2))
        self.assertEqual(primeiro["eventosPorMU"], {"MU-01": 1})
        json.dumps(primeiro)


class TestPontaAPonta(unittest.TestCase):
    """Sockets de verdade em 127.0.0.1, com as threads rodando."""

    def test_pacote_udp_vira_relatorio_udp(self):
        ouvinte = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        ouvinte.bind(("127.0.0.1", 0))
        ouvinte.settimeout(0.1)
        self.addCleanup(ouvinte.close)
        tabela = TabelaValores()
        rx = ThreadRecepcao(tabela, [0, 0], ip="127.0.0.1")
        gerenciador = GerenciadorCondicoes(tabela)
        relatorio = ThreadRelatorio(gerenciador, ["127.0.0.1:%d" % ouvinte.getsockname()[1]], periodo_s=0.1)
        rx.start()
        self.assertTrue(rx.pronta.wait(3.0))
        porta_m1, porta_barramento = rx.portas_reais
        gerenciador.adicionar("Ia > 15 A && trip", id_="1")
        relatorio.start()
        self.addCleanup(lambda: (relatorio.parar(), gerenciador.parar(), rx.parar(),
                                 relatorio.join(2.0), rx.join(2.0)))

        emissor = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(emissor.close)
        emissor.sendto(json.dumps(TRIP).encode(), ("127.0.0.1", porta_barramento))
        fim = time.monotonic() + 3.0
        sequencia = 0
        relatorios = []
        while time.monotonic() < fim:
            sequencia += 1
            emissor.sendto(json.dumps(periodica("MU-01", 20, 1, 1, sequencia)).encode(), ("127.0.0.1", porta_m1))
            try:
                relatorios.append(json.loads(ouvinte.recvfrom(65535)[0]))
            except socket.timeout:
                continue
            if relatorios[-1]["condicoesAtendidas"]:
                break
        self.assertTrue(relatorios, "nenhum relatório chegou")
        self.assertEqual(relatorios[-1]["condicoesAtendidas"],
                         [{"idCondicao": 1, "descricao": "Ia > 15 A && trip", "mus": ["MU-01"],
                           "expressao": "Ia > 15 A && trip", "etiqueta": "", "cor": None}])
        aviso = gerenciador.avisos.get(timeout=1.0)
        self.assertEqual(aviso[1:4], ("1", "MU-01", True))


if __name__ == "__main__":
    unittest.main()
