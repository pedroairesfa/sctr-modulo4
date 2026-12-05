# SCTR – Módulo 4: filtragem de parâmetros e eventos em tempo real

Trabalho da disciplina Sistemas Computacionais em Tempo Real (FEELT/UFU).

O usuário cadastra condições parecidas com uma query, cada uma com um ID. O módulo lê os pacotes
dos Módulos 1 e 2 na rede, avalia cada condição em uma thread própria e, quando ela passa a valer,
mostra `<ID> condição atendida!` na interface. A cada 0,5 s ele envia um relatório ao Módulo 3.

Só usa a biblioteca padrão do Python (3.8 ou mais novo; testado no 3.12 em Windows 11).

## Como rodar

```
python -m modulo4                 interface gráfica
python -m modulo4 --sem-gui       só terminal (os avisos saem no stdout)
python -m modulo4 --diagnostico   só terminal, mostrando a cada 2 s o que chegou de cada IP
python -m unittest                testes automáticos
```

Exemplo de condição: `Ia > 15 A && Ic,min > 3 A && trip`

## Requisitos do professor e onde estão no código

| Requisito | Onde |
|---|---|
| Interface para inserir uma condição tipo query, com ID | `modulo4/interface.py`, quadro "Nova condição" |
| Campos dos JSONs dos Módulos 1, 2 e 3 | `modulo4/recepcao.py` (`normalizar`): todo campo do JSON vira um campo consultável |
| Mostrar "ID condição atendida!" | lista "Avisos" e linha destacada na tabela de condições |
| Cada condição é uma thread independente | `modulo4/condicoes.py`, classe `Condicao(threading.Thread)` |
| Optativo: aviso por WhatsApp (Twilio) | não implementado (decisão do grupo) |
| Contar eventos no total e por IED (descrição do trabalho) | `GerenciadorCondicoes.contadores()`, coluna "Eventos" |
| Relatório JSON ao Módulo 3 a cada 0,5 s (descrição do trabalho) | `modulo4/relatorio.py` |

## Rede

| Sentido | Porta | Pacote | Origem do formato |
|---|---|---|---|
| Módulo 1 → 4 | UDP 5004 (`porta_m1`), unicast | `MED_PERIODICA`, `MED_EVENTO` | README do Módulo 1, §3 |
| Módulo 2 → 4 | UDP 8080 (`porta_barramento`), broadcast | `protection_event` | `utils/source/packets.c`, branch `feature` |
| Módulo 4 → 3 | UDP 8080 (`destinos_relatorio`) | `RELATORIO_M4` | `modulo3/recepcao.py` |

O Módulo 4 aceita qualquer um desses pacotes em qualquer uma das duas portas.

### Por que o Módulo 1 precisa do IP do Módulo 4

A MU não tem rede: ela fala por USB com um notebook, e é a `ponte.py` desse notebook que envia a
telemetria. A ponte manda uma cópia de cada pacote para cada `IP:porta` da lista `destinos` do
`ponte.json`, sempre em unicast (o socket dela não pede permissão de broadcast). Quem não está na
lista não recebe nada. A lista não tem limite de tamanho; cada receptor escolhe a própria porta:

```json
{"serial": "/dev/ttyACM0",
 "destinos": ["192.168.10.2:5000", "192.168.10.3:8080", "192.168.10.4:5004"],
 "porta_tcp": 5000, "porta_bancada": 5002}
```

| Destino | Quem é | Por que essa porta |
|---|---|---|
| `192.168.10.2:5000` | Módulo 2 | `LISTEN_PORT` do código dele é 5000 (o README do Módulo 1 supõe 5001) |
| `192.168.10.3:8080` | Módulo 3 | ele só escuta a 8080, inclusive para `MED_PERIODICA` |
| `192.168.10.4:5004` | Módulo 4 | `porta_m1` do `config.json` |

Os IPs seguem a tabela do README do Módulo 1 (ponte .1, Módulo 2 .2, Módulo 3 .3, Módulo 6 .6); o
.4 para o Módulo 4 é sugestão. O Módulo 4 só lê: não usa o TCP 5000 de comandos da ponte.

### Outros pontos a combinar

- **Módulo 2:** hoje ele identifica a MU por um inteiro (`mcu_id`), que aqui vira `MU-01`
  (`formato_id_mu`; exceções em `mapa_mcu_id`). Quando ele passar a ler os pacotes do Módulo 1, o
  Módulo 4 já aceita o `idMU` em texto, no campo `idMU` ou no próprio `mcu_id`.
- **Bordas:** o Módulo 2 só envia `start` e `end`. Se o `end` se perder, `trip` fica em 1.
- **Escala:** o fundo de escala do Módulo 1 é 10 A RMS e os pickups padrão do Módulo 2 são 50 A
  (função 50) e 10 A (função 51). Com a MU de verdade, só há trip se os pickups forem reduzidos.
- **Broadcast do relatório:** o Windows manda `255.255.255.255` por uma interface só, que pode ser um
  adaptador virtual. Por isso o Módulo 4 envia o broadcast por todas as interfaces do PC. Um programa
  no mesmo PC recebe uma cópia por interface; outro PC recebe uma só. Para evitar as cópias, ponha o
  IP do Módulo 3 em `destinos_relatorio`.
- **Módulos 3 e 4 no mesmo PC:** no Windows, os dois só dividem a 8080 se ambos pedirem
  `SO_REUSEADDR`. O Módulo 4 pede; o Módulo 3 hoje não. Quem abrir depois fica sem a porta (o
  Módulo 4 continua ouvindo a 5004 e tenta a 8080 de novo a cada 2 s).

## Ensaio dos Módulos 2, 3 e 4 em três computadores

1. **Mesma rede.** Os três PCs na mesma sub-rede (switch, roteador ou hotspot de celular). Confira
   com `ping` nos dois sentidos antes de tudo. Wi-Fi institucional costuma isolar os clientes: se o
   `ping` falhar, troque de rede.
2. **Firewall do PC do Módulo 4.** Liberar a entrada de UDP 5004 e 8080 para o Python. No Windows,
   em um terminal de administrador:
   `netsh advfirewall firewall add rule name="SCTR modulo 4" dir=in action=allow protocol=UDP localport=5004,8080`
3. **Subir o Módulo 4:** `python -m modulo4 --destino IP_DO_MODULO_3:8080`. A aba "Rede" mostra os
   IPs deste PC (para passar aos colegas), as portas abertas e, por IP de origem, quantos pacotes de
   cada tipo chegaram. O último pacote recusado aparece em vermelho, com o início do conteúdo.
4. **Medições.** O Módulo 2 precisa de corrente para gerar trip. Sem a placa, rode o simulador do
   Módulo 1 em qualquer PC, com um destino por módulo:
   `python simulador_mu.py --destino IP_M2:5000 --destino IP_M3:8080 --destino IP_M4:5004`
   No terminal dele, `corrente 60` passa do pickup de 50 A; `corrente 2.3` volta ao normal.
5. **Condições para o ensaio:** `trip` (só depende do Módulo 2), `Ia > 50 A` (só do Módulo 1) e
   `Ia > 50 A && trip` (os dois).

| O que se vê | Significa |
|---|---|
| Aba "Rede": linha com o IP do Módulo 2 e `protection_event` | o broadcast do Módulo 2 chegou |
| Aba "MUs conhecidas": `Trip` = SIM | o `mcu_id` foi casado com a MU |
| Módulo 3: contagem de `RELATORIO_M4` subindo | o relatório chegou e foi aceito |
| Aba "Rede": inválidos subindo | chegou algo que não é JSON com `tipo`; veja o texto em vermelho |
| Nenhuma linha nova na aba "Rede" | o pacote nem chegou: confira IP, porta, sub-rede e firewall |
| Barra de estado: `rede: FALHA (porta 8080...)` | outro programa do PC está com a porta |

### Relatório enviado

```json
{"tipo":"RELATORIO_M4","sequencia":15,"timestampMs":1796496341000,"qtdCondicoes":3,
 "condicoesAtendidas":[{"idCondicao":"C1","descricao":"Ia > 3 A","mus":["MU-01"]}],
 "eventosTotal":3,"eventosPorMU":{"MU-01":3}}
```

`condicoesAtendidas` traz as condições atendidas agora e as que foram atendidas em algum momento desde
o relatório anterior. Além do envio periódico, sai um relatório extra assim que uma condição muda de
estado. `mus`, `eventosTotal` e `eventosPorMU` são campos extras, que o Módulo 3 ignora.

## Condições

```
ou      := e ( ("||" | "OR") e )*
e       := nao ( ("&&" | "AND") nao )*
nao     := ("!" | "NOT") nao | termo
termo   := "(" ou ")" | operando [ (> | < | >= | <= | = | == | !=) operando ]
operando:= número [A | mA | kA] | "texto" | campo
campo   := [escopo "."] nome [ "," (min | max | med) ]
```

| Campo | Significado | Origem |
|---|---|---|
| `Ia`, `Ib`, `Ic` | corrente RMS por fase, em A | `rmsA/B/C` da `MED_PERIODICA`; `rmsRapido` da `MED_EVENTO` |
| `evento`, `erro` | 1 se a MU está em evento / em erro | `tipo` e `estado` do Módulo 1 |
| `trip`, `trip50`, `trip51` | 1 enquanto a proteção está atuada | `trip`, `result50`, `result51` do Módulo 2 |
| qualquer nome do JSON | ex.: `estado`, `janelaRms`, `rmsRapido_A`, `iref_B`, `current` | objetos aninhados viram `pai_filho`; listas viram `nome_qtd` |
| `nome,min` `nome,max` `nome,med` | mínimo, máximo e média na última janela (1 s) | calculado aqui |
| `MU-02.Ia`, `CH-03.estado` | campo de um emissor específico | o escopo é o `idMU`, o `idChave` ou o `tipo` do pacote |

- **MU alvo `*`:** a condição é avaliada separadamente para cada MU; o aviso diz qual MU atendeu.
- **Campo desconhecido:** se falta um campo, a comparação é "desconhecida" e a condição não é atendida,
  a menos que o resto da expressão decida sozinho (`a || b` com `b` verdadeiro).
- **MU calada:** sem telemetria por `timeout_mu_s` (1 s), todos os campos da MU ficam desconhecidos.
- **Módulo 2 em silêncio:** `trip`, `trip50` e `trip51` valem 0 até chegar o primeiro `protection_event`.

As condições ficam salvas em `condicoes.json` e voltam na próxima partida.

## Threads

```
 UDP 5004, 8080 ──▶ T_RX (recepcao.py) ──▶ tabela de últimos valores (estado.py)
                                               │ acorda
                         ┌─────────────────────┼─────────────────────┐
                    T_COND_C1             T_COND_C2       ...   (condicoes.py)
                         └────────── mudança de estado ──────────────┘
                              │                         │
                    fila de avisos ──▶ interface    T_REL (relatorio.py) ──▶ UDP 8080
                    (thread principal, 100 ms)      a cada 0,5 s + na mudança
```

Uma thread de condição dorme até chegar dado novo e avalia no máximo uma vez a cada
`intervalo_min_avaliacao_ms` (5 ms), para não disparar 1280 vezes por segundo durante um evento.

## Testar sem os outros módulos

Em terminais separados:

```
python -m modulo4
python simulador_mu.py --destino 127.0.0.1:5004           (simulador do Módulo 1; digite "degrau")
python ferramentas/emissor_protecao.py --mcu-id 1         (trip falso do Módulo 2)
python ferramentas/escuta_relatorio.py --so-mudancas      (faz o papel do Módulo 3)
```

No mesmo PC, o `escuta_relatorio.py` divide a 8080 com o Módulo 4 (os dois pedem `SO_REUSEADDR`).

## Medições (05/12/2026, notebook Windows 11, Python 3.12, tudo em 127.0.0.1)

| Item | Resultado |
|---|---|
| Simulador do Módulo 1 em evento (1280 `MED_EVENTO`/s), 10 condições | 0 pacote perdido em 8337; 28 % de um núcleo |
| Avaliações por condição nessa carga | 76 por segundo (cerca de 13 ms entre avaliações) |
| Do pacote ao aviso, sistema em repouso (50 medidas) | até 1 ms (resolução do relógio usado: 1 ms) |
| Maior intervalo entre relatórios (12 s, com evento) | 531 ms |
| Relatórios passados pelo `validar()` do Módulo 3 | 31 aceitos, 0 recusado |

## O que não foi testado

- Módulo 1 de verdade (placa e ponte), Módulo 2 compilado e a tela do Módulo 3: os testes usaram o
  simulador do Módulo 1, um emissor com o formato do Módulo 2 e só a função `validar()` do Módulo 3.
- Comunicação entre computadores diferentes e Linux: tudo rodou em um só PC com Windows.
- Latência de detecção sob carga (só em repouso).
