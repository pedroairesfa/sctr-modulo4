# SCTR – Módulo 4: filtragem de parâmetros e eventos em tempo real

Projeto da disciplina Sistemas Computacionais em Tempo Real (FEELT/UFU), parte de um sistema
supervisório de subestação dividido em seis módulos.

O usuário cadastra condições parecidas com uma query sobre os dados que
circulam na rede. Quando uma condição passa a valer, a interface mostra `<ID> <etiqueta>: condição atendida!`
(e avisa pelo Telegram, se marcado no cadastro), e
um relatório é enviado ao Módulo 3 (IHM).

```
Módulo 1 (MU)       ── medições RMS ──▶ ┐
Módulo 2 (proteção) ── trip 50/51 ────▶ ├─▶ Módulo 4 ── RELATORIO_M4 ──▶ Módulo 3 (IHM)
Módulo 6 (chaves)   ── EST_CHAVE ─────▶ ┘
```

## Os seis módulos

| Módulo | Função | Repositório |
|---|---|---|
| 1 – MU | medição trifásica de corrente e envio dos valores RMS | [Lucas-Lofrano/SCTR](https://github.com/Lucas-Lofrano/SCTR) |
| 2 – Proteção | detecção de curto pelas funções ANSI 50 e 51 e envio do trip | [felipeft2/sctr](https://github.com/felipeft2/sctr) |
| 3 – IHM | gráficos das MUs, unifilar, mapa, alarmes e comando das chaves | [gabrielgomes16/projeto-scrtr-modulo3](https://github.com/gabrielgomes16/projeto-scrtr-modulo3) |
| 4 – Filtragem | condições do usuário sobre os pacotes da rede (este repositório) | [pedroairesfa/sctr-modulo4](https://github.com/pedroairesfa/sctr-modulo4) |
| 5 – CEP | gerador de eventos da cidade e regras de processamento de eventos complexos | [luisaqm98/SCTR_modulo5](https://github.com/luisaqm98/SCTR_modulo5) |
| 6 – Atuador | relé que abre e fecha a chave e informa o estado dela | [luisf-eb/sctr](https://github.com/luisf-eb/sctr) |

## Requisitos atendidos

- Interface para criar, editar e remover condições, com ID automático e campos dos JSONs dos Módulos 1, 2 e 6.
- Uma thread independente por condição.
- Aviso "ID condição atendida!" na mudança de estado, com contagem de eventos no total e por MU.
- Relatório JSON ao Módulo 3 a cada 0,5 s e a cada mudança de estado.

O aviso por WhatsApp (optativo) foi trocado por um aviso pelo Telegram, de configuração mais simples.

Relatório de requisitos (TR-01) em [`docs/`](docs/): a [versão 2.0](docs/requisitos_modulo4_v2.0.pdf),
entregue em outubro, e a [versão 3.0](docs/requisitos_modulo4_v3.0.pdf), revisada após a entrega final,
com a situação de cada requisito, os ensaios e o que mudou desde a 2.0.

## Como rodar

Requer Python 3.8 ou mais novo; não há dependências além da biblioteca padrão.

```
git clone https://github.com/pedroairesfa/sctr-modulo4.git
cd sctr-modulo4
python -m modulo4                                  # interface gráfica
python -m modulo4 --destino IP_DO_MODULO_3:8080    # relatório direto para o Módulo 3
python -m modulo4 --diagnostico                    # só terminal, com o resumo da rede a cada 2 s
python -m unittest                                 # testes
```

Cada condição pode ter uma **etiqueta** (até 60 caracteres, ex.: "Curto no MU 1"), que aparece na tabela,
nos avisos e no relatório: o Módulo 3 recebe a etiqueta em `descricao` (ou a expressão, se não houver).
O botão **Cor** escolhe a cor com que a linha da condição e o seu aviso ficam destacados quando ela é
atendida (sem escolha, rosa claro); a cor também segue no relatório, no campo `cor`.
Cada condição recebe um ID numérico na criação (1, 2, 3...), mostrado na tabela e nos avisos; ele também
identifica a condição no `condicoes.json` e no relatório ao Módulo 3 (`idCondicao`) e não é reaproveitado
depois de uma remoção.
"Editar selecionada" (ou dois cliques na linha) carrega a condição no formulário; ao salvar, ela mantém
o ID e a posição, e a contagem de eventos recomeça. Uma alteração inválida é recusada e a antiga continua.
As condições ficam salvas em `condicoes.json`, com ID e opções, e voltam na próxima execução.

## Condições

Exemplo: `MU-01.Ia > 50 A && MU-01.Ic,min > 3 A && MU-01.trip`

| Elemento | Opções |
|---|---|
| Comparadores | `>` `<` `>=` `<=` `=` `!=` |
| Lógica | `&&` `\|\|` `!` e parênteses (ou `AND` `OR` `NOT`) |
| Correntes | `Ia`, `Ib`, `Ic` em A (aceita `mA` e `kA`) |
| Proteção | `trip`, `trip50`, `trip51` |
| Estado da MU | `evento`, `erro` |
| Agregados em 1 s | `Ia,min`, `Ia,max`, `Ia,med` |
| MU específica | `MU-01.Ia`, `MU-02.trip` |
| Chave do Módulo 6 | `CH-01.estado == "ABERTA"`, `CH-01.bloqueadaTrip` |
| Qualquer campo do JSON | `estado`, `rmsRapido_A`, `iref_B`... (objetos aninhados viram `pai_filho`) |

Cada campo leva o nome da MU na frente (`MU-01.Ia`). Sem o prefixo (`Ia > 50 A`), a condição é
avaliada separadamente para cada MU, e o aviso diz qual atendeu. Se faltar um dado (MU sem
telemetria há mais de 1 s ou chave sem `EST_CHAVE` há mais de 3 s, por exemplo), a condição não é
atendida.

Com **atraso**, a condição só conta como atendida se a expressão ficar verdadeira sem interrupção por
aquele tempo; a desativação é imediata. Exemplos com as chaves do Módulo 6:

| Condição | Atraso | O que detecta |
|---|---|---|
| `MU-01.trip && CH-01.estado == "FECHADA"` | 200 ms | falha de abertura: trip sem a chave abrir (ideia da função ANSI 50BF) |
| `CH-01.estado == "ABERTA" && !MU-01.trip` | — | abertura sem trip (manobra manual ou inesperada) |
| `CH-01.estado == "ABERTA" && MU-01.Ia > 1 A` | — | corrente com a chave aberta |
| `CH-01.estado == "FECHADA" && MU-01.Ia < 0,1 A` | — | chave fechada sem corrente |

## Aviso pelo Telegram

Marcando **Telegram** no cadastro, a condição manda uma mensagem por um bot do Telegram quando passa
a ser atendida (no máximo uma por condição a cada 30 s, ajustável em `intervalo_telegram_s`).

1. No Telegram, falar com **@BotFather**, mandar `/newbot` e guardar o token do bot.
2. Mandar qualquer mensagem para o bot novo (ou adicioná-lo a um grupo e escrever lá).
3. Descobrir o `chat_id`: `python -m modulo4.telegram --chat-id <token>`
4. Criar o arquivo `telegram.json` ao lado do `config.json`. Ele fica fora do git:
   ```json
   {"token": "123456:ABC...", "chat_id": "987654321"}
   ```
   Também valem as variáveis de ambiente `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID`.
5. Testar: `python -m modulo4 --testar-telegram`

A barra de estado da janela mostra se o Telegram está desligado, quantas mensagens foram enviadas e o
último erro de envio.

## Rede

| Sentido | Porta UDP | Pacote |
|---|---|---|
| Módulo 1 → 4 | 5004 | `MED_PERIODICA`, `MED_EVENTO` |
| Módulo 2 → 4 | 8080 (broadcast) | `protection_event` |
| Módulo 4 → 3 | 8080 | `RELATORIO_M4` |

- **Módulo 1:** a ponte dele só envia para os IPs listados em `destinos` do `ponte.json`. É preciso
  incluir `IP_DO_MODULO_4:5004`.
- **Módulo 2:** o `mcu_id` inteiro dele é casado com o `idMU` do Módulo 1 (1 → `MU-01`).
- **Firewall (Windows):** liberar UDP 5004 e 8080 para o Python. Em um terminal de administrador:
  `netsh advfirewall firewall add rule name="SCTR modulo 4" dir=in action=allow protocol=UDP localport=5004,8080`
- **Mesmo PC que o Módulo 3:** no Windows, os dois só dividem a 8080 se ambos usarem `SO_REUSEADDR`.

Portas, destinos e tempos ficam em `config.json`.

Relatório enviado:

```json
{"tipo":"RELATORIO_M4","sequencia":15,"timestampMs":1796496341000,"qtdCondicoes":3,
 "condicoesAtendidas":[{"idCondicao":1,"descricao":"Curto no MU 1","mus":["MU-01"],
                        "expressao":"Ia > 50 A","etiqueta":"Curto no MU 1"}],
 "eventosTotal":3,"eventosPorMU":{"MU-01":3}}
```

## Testar tudo no mesmo computador

O que usar de cada módulo neste teste (repositórios em [Os seis módulos](#os-seis-módulos)):

| Módulo | Repositório | O que usar |
|---|---|---|
| 1 – MU | [Lucas-Lofrano/SCTR](https://github.com/Lucas-Lofrano/SCTR) | `firmware/modulo1/ferramentas/simulador_mu.py` |
| 2 – proteção | [felipeft2/sctr](https://github.com/felipeft2/sctr) | formato do `protection_event` |
| 3 – IHM | [gabrielgomes16/projeto-scrtr-modulo3](https://github.com/gabrielgomes16/projeto-scrtr-modulo3) | `python -m modulo3` |

Sem os Módulos 2 e 3 rodando, as ferramentas deste repositório fazem o papel deles. Em terminais
separados:

```
python -m modulo4
python SCTR/firmware/modulo1/ferramentas/simulador_mu.py --destino 127.0.0.1:5004   # Módulo 1
python ferramentas/emissor_protecao.py --mcu-id 1      # trip no formato do Módulo 2
python ferramentas/escuta_relatorio.py --so-mudancas   # faz o papel do Módulo 3
```

O simulador do Módulo 1 só usa a biblioteca padrão do Python. No terminal dele, `degrau` gera um
evento de corrente e `corrente 60` passa do pickup de 50 A da função 50 do Módulo 2.

## Estrutura

| Arquivo | Função |
|---|---|
| `modulo4/recepcao.py` | thread que lê os pacotes UDP e alimenta a tabela de valores |
| `modulo4/estado.py` | últimos valores por MU, com janela para os agregados |
| `modulo4/expressao.py` | analisador e avaliador das condições |
| `modulo4/condicoes.py` | uma thread por condição e detecção de mudança de estado |
| `modulo4/relatorio.py` | thread que envia o `RELATORIO_M4` |
| `modulo4/interface.py` | interface gráfica (tkinter) |
| `modulo4/telegram.py` | aviso pelo Telegram, em uma thread própria |
| `ferramentas/` | emissor de trip e receptor de relatório para testes |
| `docs/` | relatório de requisitos TR-01 (versões 2.0 e 3.0; fonte da 3.0 em `docs/fonte/`) |
