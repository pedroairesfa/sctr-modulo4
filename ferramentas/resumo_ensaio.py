"""Resume um registro de ensaio (python -m modulo4 --registrar) em Markdown, para o relatório.

    python ferramentas/resumo_ensaio.py registros/ensaio_20261205_163000.jsonl
    python ferramentas/resumo_ensaio.py registros/ensaio_...jsonl --saida resumo.md

Mostra: o que chegou de cada IP e de cada tipo, perdas por MU (saltos de
sequência), intervalos entre relatórios enviados, a linha do tempo dos avisos e
o tempo entre cada trip recebido e o aviso correspondente.
"""
import argparse
import collections
import json
import statistics
import time

TIPOS_EXEMPLO = 1       # quantos pacotes de exemplo guardar por (IP, tipo)


def hora(t):
    return time.strftime("%H:%M:%S", time.localtime(t)) + (",%03d" % int((t % 1) * 1000))


def ler(caminho):
    with open(caminho, encoding="utf-8") as arquivo:
        for numero, linha in enumerate(arquivo, 1):
            linha = linha.strip()
            if linha:
                try:
                    yield json.loads(linha)
                except ValueError:
                    print("linha %d ignorada (incompleta)" % numero)


def estatistica_ms(intervalos):
    if not intervalos:
        return "—"
    ms = [x * 1000 for x in intervalos]
    return "mín %.0f / média %.0f / máx %.0f ms (%d intervalos)" % (min(ms), statistics.mean(ms), max(ms), len(ms))


def resumir(caminho):
    inicio = fim = None
    config = {}
    enderecos = []
    condicoes = []
    rx = collections.Counter()                  # (ip, porta, tipo) -> quantidade
    primeiro_rx, ultimo_rx = {}, {}             # (ip, tipo) -> instante
    exemplos = {}
    invalidos = []
    sequencias = collections.defaultdict(list)  # idMU -> [sequencia...]
    trips = []                                  # (t, mcu/idMU, event, function, current)
    tx = []                                     # (t, destino, relatorio)
    avisos = []
    capturas = []
    extras = []
    fim_info = {}

    for item in ler(caminho):
        t = item.get("t")
        if t is not None:
            inicio = t if inicio is None else min(inicio, t)
            fim = t if fim is None else max(fim, t)
        direcao = item.get("dir")
        if direcao == "inicio":
            config, enderecos = item.get("config", {}), item.get("enderecos", [])
        elif direcao == "condicoes":
            condicoes = item.get("lista", [])
        elif direcao in ("condicao_criada", "condicao_removida", "captura_falhou", "captura_indisponivel"):
            extras.append(item)
        elif direcao == "fim":
            fim_info = item
        elif direcao == "captura":
            capturas.append(item)
        elif direcao == "aviso":
            avisos.append(item)
        elif direcao == "tx":
            try:
                tx.append((t, item["destino"], json.loads(item["dados"])))
            except (KeyError, ValueError):
                pass
        elif direcao == "rx":
            ip, porta, texto = item.get("ip"), item.get("porta"), item.get("dados", "")
            try:
                pacote = json.loads(texto)
                tipo = pacote.get("tipo") if isinstance(pacote, dict) else None
            except ValueError:
                pacote, tipo = None, None
            if not isinstance(tipo, str):
                invalidos.append((t, ip, porta, texto[:160]))
                tipo = "(inválido)"
            rx[(ip, porta, tipo)] += 1
            chave = (ip, tipo)
            primeiro_rx.setdefault(chave, t)
            ultimo_rx[chave] = t
            if chave not in exemplos and tipo != "(inválido)":
                exemplos[chave] = texto
            if tipo in ("MED_PERIODICA", "MED_EVENTO") and isinstance(pacote.get("sequencia"), int):
                sequencias[pacote.get("idMU")].append(pacote["sequencia"])
            if tipo == "protection_event":
                trips.append((t, pacote.get("idMU", pacote.get("mcu_id")), pacote.get("event"),
                              pacote.get("function"), pacote.get("current")))

    linhas = ["# Ensaio do Módulo 4", ""]
    if inicio is None:
        return "\n".join(linhas + ["Registro vazio."])
    linhas += [
        "- **Arquivo:** `%s`" % caminho,
        "- **Início:** %s   **Fim:** %s   **Duração:** %.1f s" % (
            time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(inicio)), hora(fim), fim - inicio),
        "- **IPs deste PC:** %s" % (", ".join(enderecos) or "—"),
        "- **Escuta UDP:** %s (Módulo 1) e %s (barramento); relatório para %s" % (
            config.get("porta_m1"), config.get("porta_barramento"), ", ".join(config.get("destinos_relatorio", []))),
        "",
        "## Condições ativas no início",
        "",
        "| ID | Etiqueta | Condição | MU alvo |",
        "|---|---|---|---|",
    ]
    linhas += ["| %s | %s | `%s` | %s |" % (c["id"], c.get("etiqueta") or "—", c["expressao"], c["alvo"])
               for c in condicoes] or ["| — | — | — | — |"]
    for item in extras:
        if item["dir"] == "condicao_criada":
            linhas.append("\nCriada às %s: %s `%s` (alvo %s)" % (hora(item["t"]), item["id"], item["expressao"], item["alvo"]))
        elif item["dir"] == "condicao_removida":
            linhas.append("\nRemovida às %s: %s" % (hora(item["t"]), item["id"]))

    linhas += ["", "## Pacotes recebidos", "", "| IP de origem | Porta | Tipo | Quantidade | Taxa média | Primeiro | Último |",
               "|---|---|---|---|---|---|---|"]
    for (ip, porta, tipo), quantidade in sorted(rx.items()):
        t0, t1 = primeiro_rx[(ip, tipo)], ultimo_rx[(ip, tipo)]
        taxa = "%.1f/s" % (quantidade / (t1 - t0)) if t1 > t0 else "—"
        linhas.append("| %s | %s | %s | %d | %s | %s | %s |" % (ip, porta, tipo, quantidade, taxa, hora(t0), hora(t1)))
    if not rx:
        linhas.append("| — | — | nada recebido | 0 | — | — | — |")

    if sequencias:
        linhas += ["", "## Perdas por MU (saltos no campo `sequencia`)", "",
                   "| MU | Recebidos | Perdidos | Perda |", "|---|---|---|---|"]
        for mu, lista in sorted(sequencias.items(), key=lambda par: str(par[0])):
            perdidos = sum(b - a - 1 for a, b in zip(lista, lista[1:]) if b > a + 1)
            total = len(lista) + perdidos
            linhas.append("| %s | %d | %d | %.2f %% |" % (mu, len(lista), perdidos, 100.0 * perdidos / total if total else 0))

    linhas += ["", "## Relatórios enviados ao Módulo 3", ""]
    if tx:
        por_destino = collections.defaultdict(list)
        for t, destino, _ in tx:
            por_destino[destino].append(t)
        for destino, instantes in por_destino.items():
            intervalos = [b - a for a, b in zip(instantes, instantes[1:])]
            linhas.append("- **%s:** %d relatórios; intervalo %s" % (destino, len(instantes), estatistica_ms(intervalos)))
        com_atendida = [r for _, _, r in tx if r.get("condicoesAtendidas")]
        linhas.append("- Relatórios com alguma condição atendida: %d de %d" % (len(com_atendida), len(tx)))
        if com_atendida:
            linhas += ["", "Exemplo enviado:", "", "```json", json.dumps(com_atendida[0], ensure_ascii=False), "```"]
    else:
        linhas.append("Nenhum relatório enviado.")

    linhas += ["", "## Avisos (mudanças de estado das condições)", ""]
    if avisos:
        linhas += ["| Hora | ID | Etiqueta | MU | Estado | Condição |", "|---|---|---|---|---|---|"]
        for a in avisos:
            linhas.append("| %s | %s | %s | %s | %s | `%s` |" % (
                hora(a["t"]), a["id"], a.get("etiqueta") or "—", a["mu"],
                "atendida" if a["ativa"] else "deixou de ser atendida", a["expressao"]))
        contagem = collections.Counter((a["id"], a["mu"]) for a in avisos if a["ativa"])
        linhas += ["", "Eventos (ativações) por condição e MU: " +
                   ", ".join("%s/%s: %d" % (i, m, n) for (i, m), n in sorted(contagem.items()))]
    else:
        linhas.append("Nenhuma condição mudou de estado.")

    linhas += ["", "## Trips recebidos do Módulo 2", ""]
    if trips:
        linhas += ["| Hora | MU | Evento | Função | Corrente (A) | Aviso de `trip` depois de |", "|---|---|---|---|---|---|"]
        for t, mu, evento, funcao, corrente in trips:
            ativa = evento == "start"
            seguintes = [a["t"] for a in avisos if a["t"] >= t and a["ativa"] == ativa and "trip" in a["expressao"]]
            atraso = "%.1f ms" % ((seguintes[0] - t) * 1000) if seguintes and seguintes[0] - t < 2 else "—"
            linhas.append("| %s | %s | %s | %s | %s | %s |" % (hora(t), mu, evento, funcao, corrente, atraso))
    else:
        linhas.append("Nenhum `protection_event` recebido.")

    if exemplos:
        linhas += ["", "## Um pacote recebido de cada tipo", ""]
        for (ip, tipo), texto in sorted(exemplos.items()):
            linhas += ["**%s de %s**" % (tipo, ip), "", "```json", texto, "```", ""]
    if invalidos:
        linhas += ["", "## Pacotes recusados (não são JSON com `tipo`)", "",
                   "Total: %d. Primeiros:" % len(invalidos), ""]
        linhas += ["- %s de %s:%s: `%s`" % (hora(t), ip, porta, texto) for t, ip, porta, texto in invalidos[:5]]
    if capturas:
        linhas += ["", "## Capturas da interface", ""]
        linhas += ["- %s `%s` (%s)" % (hora(c["t"]), c["arquivo"], c["motivo"]) for c in capturas]
    if fim_info:
        linhas += ["", "## Contadores no encerramento", "",
                   "- Datagramas recebidos: %s; inválidos: %s; relatórios: %s; eventos: %s; perdas por MU: %s" % (
                       fim_info.get("recebidos"), fim_info.get("invalidos"), fim_info.get("relatorios"),
                       fim_info.get("eventos"), fim_info.get("perdas_por_mu"))]
    return "\n".join(linhas) + "\n"


def main():
    argumentos = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    argumentos.add_argument("registro")
    argumentos.add_argument("--saida", help="arquivo Markdown (padrão: ao lado do registro, .md)")
    opcoes = argumentos.parse_args()
    texto = resumir(opcoes.registro)
    saida = opcoes.saida or opcoes.registro.rsplit(".", 1)[0] + ".md"
    with open(saida, "w", encoding="utf-8") as arquivo:
        arquivo.write(texto)
    print("resumo gravado em %s" % saida)


if __name__ == "__main__":
    main()
