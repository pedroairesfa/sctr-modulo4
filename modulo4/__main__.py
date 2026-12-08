"""Partida do Módulo 4 (E1 do TR: configura, sobe as threads e abre a interface).

    python -m modulo4                       interface gráfica
    python -m modulo4 --sem-gui             só terminal (avisos no stdout)
    python -m modulo4 --diagnostico         só terminal, com o resumo da rede a cada 2 s
    python -m modulo4 --condicao "Ia > 3 && trip" --som
"""
import argparse
import queue
import sys
import time

from .condicoes import TODAS, texto_do_aviso
from .expressao import ErroExpressao
from .sistema import Sistema, cabecalho, carregar_config, resumo_rede
from .som import tocar as tocar_som


def rodar_sem_gui(sistema, segundos, periodo_resumo_s=None):
    fim = None if segundos is None else time.monotonic() + segundos
    proximo_resumo = time.monotonic() + (periodo_resumo_s or 0)
    for linha in cabecalho(sistema):
        print(linha, flush=True)
    try:
        while fim is None or time.monotonic() < fim:
            if periodo_resumo_s and time.monotonic() >= proximo_resumo:
                proximo_resumo += periodo_resumo_s
                recepcao = sistema.recepcao
                print("--- portas abertas %s | falha: %s | relatório nº %d | falha no envio: %s" % (
                    recepcao.portas_reais, recepcao.erro_rede or "nenhuma",
                    sistema.relatorio.sequencia, sistema.relatorio.erro_rede or "nenhuma"), flush=True)
                for ip, tipos, pacotes, idade in resumo_rede(sistema):
                    print("    de %-15s %6d pacotes, último há %4.1f s: %s" % (ip, pacotes, idade, tipos), flush=True)
                if recepcao.ultimo_invalido:
                    print("    último inválido, de %s: %r" % recepcao.ultimo_invalido, flush=True)
            try:
                aviso = sistema.condicoes.avisos.get(timeout=0.2)
            except queue.Empty:
                continue
            print(texto_do_aviso(aviso), flush=True)
            if aviso[3] and sistema.condicoes.som_de(aviso[1]):
                tocar_som()
    except KeyboardInterrupt:
        pass


def testar_telegram(caminho_config):
    """Manda uma mensagem pelo bot configurado e diz se deu certo."""
    from .telegram import chamar_api, carregar_credenciais
    config = carregar_config(caminho_config)
    credenciais, motivo = carregar_credenciais(config["arquivo_telegram"])
    if not credenciais:
        print("Telegram não configurado: %s" % motivo, file=sys.stderr)
        return 1
    token, chat_id = credenciais
    try:
        chamar_api(token, "sendMessage", {"chat_id": chat_id, "text": "Módulo 4: mensagem de teste. O aviso pelo Telegram está funcionando."})
    except OSError as erro:
        print("Falhou: %s" % erro, file=sys.stderr)
        return 1
    print("Mensagem de teste enviada para o chat %s." % chat_id)
    return 0


def main(argumentos=None):
    analisador = argparse.ArgumentParser(prog="python -m modulo4", description="Módulo 4 do SCTR")
    analisador.add_argument("--config", default="config.json", help="arquivo de configuração (padrão: config.json)")
    analisador.add_argument("--sem-gui", action="store_true", help="não abre a janela; avisos no terminal")
    analisador.add_argument("--diagnostico", action="store_true",
                            help="como --sem-gui, mostrando a cada 2 s o que chegou de cada IP")
    analisador.add_argument("--testar-telegram", action="store_true",
                            help="manda uma mensagem de teste pelo bot configurado em telegram.json e sai")
    analisador.add_argument("--segundos", type=float, help="com --sem-gui: encerra depois desse tempo")
    analisador.add_argument("--condicao", action="append", default=[], metavar="EXPRESSAO",
                            help="cria uma condição na partida (pode repetir); o ID é automático")
    analisador.add_argument("--som", action="store_true", help="as condições de --condicao tocam som ao ser atendidas")
    analisador.add_argument("--porta-m1", type=int, help="sobrepõe porta_m1 do config")
    analisador.add_argument("--destino", action="append", metavar="IP:PORTA",
                            help="sobrepõe destinos_relatorio (pode repetir)")
    opcoes = analisador.parse_args(argumentos)
    for saida in (sys.stdout, sys.stderr):      # terminal sem UTF-8 não pode derrubar um aviso
        if hasattr(saida, "reconfigure"):
            saida.reconfigure(errors="replace")

    if opcoes.testar_telegram:
        return testar_telegram(opcoes.config)

    try:
        config = carregar_config(opcoes.config)
        if opcoes.porta_m1:
            config["porta_m1"] = opcoes.porta_m1
        if opcoes.destino:
            config["destinos_relatorio"] = opcoes.destino
        sistema = Sistema(config)
    except (OSError, ValueError) as erro:
        print("erro na configuração: %s" % erro, file=sys.stderr)
        return 2

    sistema.iniciar()
    for item in opcoes.condicao:
        try:
            sistema.condicoes.adicionar(item, TODAS, salvar=False, som=opcoes.som)
        except (ErroExpressao, ValueError) as erro:
            sistema.avisos_partida.append("condição %r ignorada: %s" % (item, erro))
    for aviso in sistema.avisos_partida:
        print("aviso: %s" % aviso, file=sys.stderr)

    try:
        if opcoes.sem_gui or opcoes.diagnostico:
            rodar_sem_gui(sistema, opcoes.segundos, 2.0 if opcoes.diagnostico else None)
        else:
            from .interface import abrir
            abrir(sistema)
    finally:
        sistema.parar()
    return 0


if __name__ == "__main__":
    sys.exit(main())
