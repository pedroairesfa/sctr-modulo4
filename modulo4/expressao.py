"""Linguagem das condições do Módulo 4.

REQUISITO 1 (condição tipo query sobre os campos dos JSONs): este arquivo
transforma o texto digitado na interface numa árvore que as threads avaliam.

Uma condição é um texto parecido com uma query, por exemplo:

    Ia > 15 A && Ic,min > 3 A && trip
    MU-01.Ia >= 2 || estado == "ERRO"

Só há comparação e lógica, sem aritmética. Gramática:

    ou      := e ( ("||" | "OR") e )*
    e       := nao ( ("&&" | "AND") nao )*
    nao     := ("!" | "NOT") nao | termo
    termo   := "(" ou ")" | operando [ comparador operando ]
    operando:= número [unidade] | "texto" | campo
    campo   := [escopo "."] nome [ "," ("min" | "max" | "med") ]

O texto é analisado uma vez (analisar) e vira uma árvore; a avaliação (avaliar)
percorre a árvore sem usar eval(). A lógica tem três valores: verdadeiro, falso
e desconhecido (None), este último quando falta algum campo.
"""
import re

COMPARADORES = (">=", "<=", "==", "!=", ">", "<", "=")
SUFIXOS = ("min", "max", "med")
_UNIDADES = {"a": 1.0, "ma": 1e-3, "ka": 1e3}
# Formas aceitas para as correntes de fase: Ia, IA, I_a...
_APELIDOS = {"ia": "Ia", "i_a": "Ia", "ib": "Ib", "i_b": "Ib", "ic": "Ic", "i_c": "Ic"}
_PALAVRAS = {"and": "&&", "or": "||", "not": "!"}

_TOKEN = re.compile(r"""
    \s*(?:
        (?P<num>-?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?)(?:\s*(?P<uni>[mk]?A)\b)?
      | (?P<txt>"[^"]*"|'[^']*')
      | (?P<op>&&|\|\||>=|<=|==|!=|>|<|=|!|\(|\))
      | (?P<nome>[A-Za-z_]\w*(?:-\w+)*(?:\.[A-Za-z_]\w*)?(?:\s*,\s*(?:min|max|med)\b)?)
    )""", re.VERBOSE)


class ErroExpressao(ValueError):
    """Texto de condição inválido; a mensagem diz onde e por quê."""


class Expressao:
    """Condição já analisada: texto original, árvore e campos usados."""

    def __init__(self, texto, arvore, campos):
        self.texto = texto
        self.arvore = arvore
        self.campos = campos          # lista de (escopo ou None, nome)

    @property
    def tem_campo_livre(self):
        """Verdadeiro se algum campo não tem escopo (vale para "a MU avaliada")."""
        return any(escopo is None for escopo, _ in self.campos)


def _normalizar_campo(bruto):
    escopo = None
    sufixo = None
    if "," in bruto:
        bruto, sufixo = (parte.strip() for parte in bruto.split(","))
    if "." in bruto:
        escopo, bruto = bruto.split(".", 1)
    base = bruto
    if sufixo is None and "_" in bruto and bruto.rsplit("_", 1)[1] in SUFIXOS:
        base, sufixo = bruto.rsplit("_", 1)
    base = _APELIDOS.get(base.lower(), base)
    return escopo, base if sufixo is None else "%s_%s" % (base, sufixo)


def _tokens(texto):
    posicao = 0
    saida = []
    while posicao < len(texto):
        if texto[posicao:].strip() == "":
            break
        achado = _TOKEN.match(texto, posicao)
        if achado is None or achado.end() == posicao:
            raise ErroExpressao("símbolo inesperado na posição %d: %r" % (posicao + 1, texto[posicao:posicao + 10].strip()))
        inicio = achado.end() - len(achado.group(0).lstrip())
        if achado.group("num") is not None:
            valor = float(achado.group("num").replace(",", "."))
            if achado.group("uni"):
                valor *= _UNIDADES[achado.group("uni").lower()]
            saida.append(("num", valor, inicio))
        elif achado.group("txt") is not None:
            saida.append(("txt", achado.group("txt")[1:-1], inicio))
        elif achado.group("op") is not None:
            saida.append(("op", achado.group("op"), inicio))
        else:
            nome = achado.group("nome")
            if nome.lower() in _PALAVRAS:
                saida.append(("op", _PALAVRAS[nome.lower()], inicio))
            else:
                saida.append(("campo", _normalizar_campo(nome), inicio))
        posicao = achado.end()
    return saida


class _Analisador:
    def __init__(self, texto):
        self.texto = texto
        self.tokens = _tokens(texto)
        self.i = 0
        self.campos = []

    def _olhar(self):
        return self.tokens[self.i] if self.i < len(self.tokens) else (None, None, len(self.texto))

    def _e_op(self, *valores):
        tipo, valor, _ = self._olhar()
        return tipo == "op" and valor in valores

    def _erro(self, mensagem):
        _, valor, posicao = self._olhar()
        onde = "no fim" if valor is None else "na posição %d" % (posicao + 1)
        raise ErroExpressao("%s %s" % (mensagem, onde))

    def analisar(self):
        if not self.tokens:
            raise ErroExpressao("a condição está vazia")
        arvore = self._ou()
        if self.i < len(self.tokens):
            self._erro("sobrou texto depois da condição")
        return Expressao(self.texto.strip(), arvore, self.campos)

    def _ou(self):
        no = self._e()
        while self._e_op("||"):
            self.i += 1
            no = ("ou", no, self._e())
        return no

    def _e(self):
        no = self._nao()
        while self._e_op("&&"):
            self.i += 1
            no = ("e", no, self._nao())
        return no

    def _nao(self):
        if self._e_op("!"):
            self.i += 1
            return ("nao", self._nao())
        return self._termo()

    def _termo(self):
        if self._e_op("("):
            self.i += 1
            no = self._ou()
            if not self._e_op(")"):
                self._erro("faltou fechar o parêntese")
            self.i += 1
            return no
        esquerda = self._operando()
        if self._e_op(*COMPARADORES):
            comparador = self._olhar()[1]
            self.i += 1
            direita = self._operando()
            if "txt" in (esquerda[0], direita[0]) and comparador not in ("=", "==", "!="):
                self._erro("texto entre aspas só aceita = ou !=; comparador inválido antes de")
            return ("cmp", "==" if comparador == "=" else comparador, esquerda, direita)
        if esquerda[0] != "campo":
            self._erro("faltou um comparador (>, <, =, ...)")
        return esquerda               # campo sozinho: vale como verdadeiro/falso

    def _operando(self):
        tipo, valor, _ = self._olhar()
        if tipo == "num":
            self.i += 1
            return ("num", valor)
        if tipo == "txt":
            self.i += 1
            return ("txt", valor)
        if tipo == "campo":
            self.i += 1
            self.campos.append(valor)
            return ("campo", valor[0], valor[1])
        self._erro("esperava um campo ou um número")


def analisar(texto):
    """Transforma o texto em Expressao; levanta ErroExpressao se for inválido."""
    return _Analisador(texto).analisar()


def _numero(valor):
    if isinstance(valor, bool):
        return 1.0 if valor else 0.0
    if isinstance(valor, (int, float)):
        return float(valor)
    return None


def _comparar(comparador, a, b):
    na, nb = _numero(a), _numero(b)
    if na is not None and nb is not None:
        a, b = na, nb
    elif not (isinstance(a, str) and isinstance(b, str)):
        # tipos diferentes (número com texto): só a igualdade faz sentido
        return {"==": False, "!=": True}.get(comparador)
    if comparador == "==":
        return a == b
    if comparador == "!=":
        return a != b
    if comparador == ">":
        return a > b
    if comparador == "<":
        return a < b
    if comparador == ">=":
        return a >= b
    return a <= b


def avaliar(arvore, resolver):
    """Avalia a árvore. resolver(escopo, nome) devolve o valor do campo ou None.

    Retorna True, False ou None (desconhecido: faltou algum campo necessário).

    Lógica de três valores: "falso && desconhecido" é falso e "verdadeiro || desconhecido"
    é verdadeiro, mas uma comparação com campo desconhecido não é nem verdadeira nem
    falsa. Assim uma MU que parou de mandar dados não dispara a condição por engano.
    """
    tipo = arvore[0]
    if tipo == "e":
        a, b = avaliar(arvore[1], resolver), avaliar(arvore[2], resolver)
        if a is False or b is False:
            return False
        return None if a is None or b is None else True
    if tipo == "ou":
        a, b = avaliar(arvore[1], resolver), avaliar(arvore[2], resolver)
        if a is True or b is True:
            return True
        return None if a is None or b is None else False
    if tipo == "nao":
        a = avaliar(arvore[1], resolver)
        return None if a is None else not a
    if tipo == "cmp":
        a, b = _valor(arvore[2], resolver), _valor(arvore[3], resolver)
        if a is None or b is None:
            return None
        return _comparar(arvore[1], a, b)
    valor = _valor(arvore, resolver)  # campo sozinho
    if valor is None:
        return None
    numero = _numero(valor)
    return bool(valor) if numero is None else numero != 0.0


def _valor(no, resolver):
    if no[0] == "campo":
        return resolver(no[1], no[2])
    return no[1]
