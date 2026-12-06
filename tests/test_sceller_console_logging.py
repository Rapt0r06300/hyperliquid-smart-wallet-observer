from __future__ import annotations

import errno
import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "src", ROOT / "tools"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import sceller_coffre_local as sceller  # noqa: E402


@pytest.mark.parametrize("code", [errno.EBADF, errno.EINVAL, errno.EPIPE])
def test_console_fermee_ne_coupe_pas_un_scellage_si_le_journal_est_durable(monkeypatch, code):
    journal = io.StringIO()

    def console_invalide(*args, **kwargs):
        raise OSError(code, "console indisponible")

    monkeypatch.setattr(sceller, "print", console_invalide, raising=False)

    sceller._log(journal, "ligne de scellement")

    contenu = journal.getvalue()
    assert "ligne de scellement\n" in contenu
    assert f"errno={code}" in contenu


def test_erreur_console_sans_journal_de_secours_remonte(monkeypatch):
    def console_invalide(*args, **kwargs):
        raise OSError(errno.EINVAL, "console indisponible")

    monkeypatch.setattr(sceller, "print", console_invalide, raising=False)

    with pytest.raises(OSError) as exc_info:
        sceller._log(None, "ligne de scellement")

    assert exc_info.value.errno == errno.EINVAL


def test_erreur_non_console_n_est_pas_masquee(monkeypatch):
    journal = io.StringIO()

    def erreur_inattendue(*args, **kwargs):
        raise OSError(errno.ENOSPC, "erreur inattendue")

    monkeypatch.setattr(sceller, "print", erreur_inattendue, raising=False)

    with pytest.raises(OSError) as exc_info:
        sceller._log(journal, "ligne de scellement")

    assert exc_info.value.errno == errno.ENOSPC
    assert journal.getvalue() == "ligne de scellement\n"
