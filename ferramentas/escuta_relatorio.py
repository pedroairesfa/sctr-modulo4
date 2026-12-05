"""Faz o papel do Módulo 3: escuta o barramento e mostra os RELATORIO_M4.

Confere os mesmos campos obrigatórios de modulo3/recepcao.py e o intervalo
entre relatórios (o Módulo 3 considera o Módulo 4 fora do ar após 1,5 s).

    python ferramentas/escuta_relatorio.py                  porta 8080, até Ctrl+C
    python ferramentas/escuta_relatorio.py --segundos 10 --so-mudancas
"""
import argparse
import json
import socket
import time

OBRIGATORIOS = ("sequencia", "timestampMs", "qtdCondicoes", "condicoesAtendidas")


def main():
    argumentos = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    argumentos.add_argument("--porta", type=int, default=8080)
    argumentos.add_argument("--segundos", type=float, help="encerra depois desse tempo")
    argumentos.add_argument("--so-mudancas", action="store_true", help="só imprime quando a lista de atendidas muda")
    opcoes = argumentos.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("0.0.0.0", opcoes.porta))
    sock.settimeout(0.2)
    fim = None if opcoes.segundos is None else time.monotonic() + opcoes.segundos
    total = invalidos = perdidos = 0
    maior_intervalo = 0.0
    anterior = ultima_sequencia = ultima_lista = None
    try:
        while fim is None or time.monotonic() < fim:
            try:
                dados, _ = sock.recvfrom(65535)
            except socket.timeout:
                continue
            agora = time.monotonic()
            try:
                relatorio = json.loads(dados)
            except ValueError:
                continue
            if not isinstance(relatorio, dict) or relatorio.get("tipo") != "RELATORIO_M4":
                continue
            total += 1
            if any(campo not in relatorio for campo in OBRIGATORIOS):
                invalidos += 1
                print("INVÁLIDO (falta campo obrigatório): %s" % dados[:200])
                continue
            if anterior is not None:
                maior_intervalo = max(maior_intervalo, agora - anterior)
            anterior = agora
            if ultima_sequencia is not None and relatorio["sequencia"] > ultima_sequencia + 1:
                perdidos += relatorio["sequencia"] - ultima_sequencia - 1
            ultima_sequencia = relatorio["sequencia"]
            lista = [(c["idCondicao"], tuple(c.get("mus", ()))) for c in relatorio["condicoesAtendidas"]]
            if not opcoes.so_mudancas or lista != ultima_lista:
                print("seq %d  condições %d  atendidas %s  eventos %s" % (
                    relatorio["sequencia"], relatorio["qtdCondicoes"],
                    lista or "nenhuma", relatorio.get("eventosTotal", "?")))
            ultima_lista = lista
    except KeyboardInterrupt:
        pass
    print("relatórios: %d   inválidos: %d   perdidos: %d   maior intervalo: %.0f ms" % (
        total, invalidos, perdidos, maior_intervalo * 1000))


if __name__ == "__main__":
    main()
