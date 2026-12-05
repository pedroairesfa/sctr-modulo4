"""Faz o papel do Módulo 2: envia protection_event (trip) por UDP.

O formato é o de utils/source/packets.c da branch feature do Módulo 2.

    python ferramentas/emissor_protecao.py --mcu-id 1 --segundos 2
        envia "start" da função 50, espera 2 s e envia "end"
    python ferramentas/emissor_protecao.py --mcu-id 1 --evento start --destino 192.168.10.255:8080

O destino padrão é o broadcast 255.255.255.255:8080, como no Módulo 2.
"""
import argparse
import json
import socket
import time


def pacote(mcu_id, funcao, evento, corrente, seq):
    ativo = evento == "start"
    return {
        "tipo": "protection_event", "mcu_id": mcu_id, "ts": int(time.time() * 1000),
        "function": funcao, "event": evento, "trip": ativo,
        "result50": int(ativo and funcao == 50), "result51": int(ativo and funcao == 51),
        "current": corrente, "seq": seq,
    }


def main():
    argumentos = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    argumentos.add_argument("--mcu-id", type=int, default=1, help="inteiro; 1 corresponde à MU-01")
    argumentos.add_argument("--funcao", type=int, choices=(50, 51), default=50)
    argumentos.add_argument("--evento", choices=("start", "end", "ambos"), default="ambos")
    argumentos.add_argument("--segundos", type=float, default=2.0, help="com 'ambos': tempo entre start e end")
    argumentos.add_argument("--corrente", type=float, default=812.5)
    argumentos.add_argument("--destino", default="255.255.255.255:8080", metavar="IP:PORTA",
                            help="padrão: broadcast, como o Módulo 2 de verdade")
    opcoes = argumentos.parse_args()

    ip, _, porta = opcoes.destino.rpartition(":")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    eventos = ("start", "end") if opcoes.evento == "ambos" else (opcoes.evento,)
    for seq, evento in enumerate(eventos):
        if seq:
            time.sleep(opcoes.segundos)
        dados = json.dumps(pacote(opcoes.mcu_id, opcoes.funcao, evento, opcoes.corrente, seq)).encode()
        sock.sendto(dados, (ip, int(porta)))
        print("enviado para %s: %s" % (opcoes.destino, dados.decode()))


if __name__ == "__main__":
    main()
