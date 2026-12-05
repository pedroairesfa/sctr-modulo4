import unittest

from modulo4.expressao import ErroExpressao, analisar, avaliar


def calcular(texto, campos):
    """Avalia `texto` com os campos de um dicionário {nome ou "escopo.nome": valor}."""
    expressao = analisar(texto)

    def resolver(escopo, nome):
        return campos.get(nome if escopo is None else "%s.%s" % (escopo, nome))
    return avaliar(expressao.arvore, resolver)


class TestAnalise(unittest.TestCase):
    def test_exemplo_do_professor(self):
        expressao = analisar("I_a > 15 A && I_c,min > 3 A && PCT_med > trip")
        self.assertEqual(expressao.campos, [(None, "Ia"), (None, "Ic_min"), (None, "PCT_med"), (None, "trip")])

    def test_apelidos_das_fases(self):
        for texto in ("IA > 300", "ia > 300", "I_a > 300", "Ia>300"):
            self.assertEqual(analisar(texto).campos, [(None, "Ia")], texto)

    def test_escopo_e_sufixo(self):
        self.assertEqual(analisar("MU-02.Ic,max >= 1").campos, [("MU-02", "Ic_max")])
        self.assertEqual(analisar("MU-02.Ic_max >= 1").campos, [("MU-02", "Ic_max")])
        self.assertFalse(analisar("MU-02.Ia > 1").tem_campo_livre)
        self.assertTrue(analisar("MU-02.Ia > 1 && Ib > 1").tem_campo_livre)

    def test_textos_invalidos(self):
        for texto in ("", "   ", "Ia >", "> 3", "Ia > 3 &&", "(Ia > 3", "Ia > 3)", "Ia 3", "3 > 2 5",
                      "Ia > 3 $", "5", 'estado > "ERRO"', "Ia > 3 && PCT_med > trip)"):
            with self.assertRaises(ErroExpressao, msg=texto):
                analisar(texto)


class TestAvaliacao(unittest.TestCase):
    def test_comparadores(self):
        campos = {"Ia": 5.0}
        for texto, esperado in (("Ia > 4", True), ("Ia > 5", False), ("Ia >= 5", True), ("Ia < 6", True),
                                ("Ia <= 4", False), ("Ia = 5", True), ("Ia == 5", True), ("Ia != 5", False),
                                ("Ia > -1", True), ("Ia > 4,5", True), ("Ia < 4.5", False)):
            self.assertIs(calcular(texto, campos), esperado, texto)

    def test_unidades(self):
        self.assertIs(calcular("Ia > 15 A", {"Ia": 16}), True)
        self.assertIs(calcular("Ia > 500 mA", {"Ia": 0.6}), True)
        self.assertIs(calcular("Ia > 1 kA", {"Ia": 999}), False)
        self.assertIs(calcular("Ia > 15 AND Ib > 1", {"Ia": 16, "Ib": 2}), True)

    def test_logica(self):
        campos = {"Ia": 5, "Ib": 1, "trip": True}
        self.assertIs(calcular("Ia > 4 && Ib > 4", campos), False)
        self.assertIs(calcular("Ia > 4 || Ib > 4", campos), True)
        self.assertIs(calcular("!(Ia > 4)", campos), False)
        self.assertIs(calcular("Ia > 4 && trip", campos), True)
        self.assertIs(calcular("Ia > 4 && !trip", campos), False)
        self.assertIs(calcular("Ia > 9 || Ib > 9 && trip", campos), False)
        self.assertIs(calcular("(Ia > 4 || Ib > 9) && trip", campos), True)
        self.assertIs(calcular("NOT trip OR Ia > 4", campos), True)

    def test_campo_contra_campo_e_texto(self):
        self.assertIs(calcular("Ia > Ib", {"Ia": 2, "Ib": 1}), True)
        self.assertIs(calcular('estado == "ERRO"', {"estado": "ERRO"}), True)
        self.assertIs(calcular("estado != 'ERRO'", {"estado": "NORMAL"}), True)
        self.assertIs(calcular("MU-01.Ia > MU-02.Ia", {"MU-01.Ia": 3, "MU-02.Ia": 2}), True)
        self.assertIs(calcular("trip == 1", {"trip": True}), True)

    def test_campo_ausente_e_desconhecido(self):
        self.assertIsNone(calcular("Ia > 4", {}))
        self.assertIsNone(calcular("Ia > 4", {"Ia": None}))
        self.assertIsNone(calcular("!(Ia > 4)", {}))
        # Um lado conhecido decide o resultado mesmo com o outro desconhecido.
        self.assertIs(calcular("Ia > 4 && Ib > 4", {"Ib": 1}), False)
        self.assertIs(calcular("Ia > 4 || Ib > 4", {"Ib": 9}), True)
        self.assertIsNone(calcular("Ia > 4 && Ib > 4", {"Ib": 9}))
        self.assertIsNone(calcular("Ia > 4 || Ib > 4", {"Ib": 1}))


if __name__ == "__main__":
    unittest.main()
