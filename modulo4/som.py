"""Aviso sonoro das condições marcadas com "tocar som".

No Windows usa o som de alerta do sistema (winsound, sem bloquear). Em outros
sistemas, ou se o som falhar, usa o sino do terminal ou o da janela.
"""
import sys
import time

INTERVALO_MIN_S = 0.5       # várias condições ao mesmo tempo tocam uma vez só
_ultimo = 0.0


def tocar(sino=None):
    """Toca o alerta. `sino` é uma alternativa (ex.: Tk.bell) quando não há winsound."""
    global _ultimo
    agora = time.monotonic()
    if agora - _ultimo < INTERVALO_MIN_S:
        return
    _ultimo = agora
    if sys.platform == "win32":
        try:
            import winsound
            winsound.PlaySound("SystemExclamation", winsound.SND_ALIAS | winsound.SND_ASYNC)
            return
        except (ImportError, RuntimeError):
            pass
    if sino is not None:
        sino()
    else:
        sys.stdout.write("\a")
        sys.stdout.flush()
