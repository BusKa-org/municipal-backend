from contextlib import contextmanager
from typing import Any

from sqlalchemy.exc import IntegrityError

from app.core.exceptions import ConflictError, NotFoundError
from app.models.base import db

# Restrição do banco -> o que dizer e em que campo do formulário. Vale também quando duas pessoas
# gravam no mesmo instante e as duas passaram pela checagem do service.
REPETIDOS = {
    "uq_rota_prefeitura_nome": ("Já existe uma rota com este nome. Informe outro nome.", "nome"),
    "onibus_placa_key": ("Já existe um ônibus com esta placa.", "placa"),
    "usuario_email_key": ("Já existe uma conta com este e-mail.", "email"),
    "usuario_cpf_key": ("Já existe uma conta com este CPF.", "cpf"),
    "uq_convite_gestor_aberto": ("Já existe um convite em aberto para este e-mail.", "email"),
    "motorista_cnh_key": ("Já existe um motorista com esta CNH.", "cnh"),
}


@contextmanager
def transactional():
    try:
        yield
        db.session.commit()
    except IntegrityError as e:
        db.session.rollback()
        restricao = getattr(getattr(e.orig, "diag", None), "constraint_name", None)
        mensagem, campo = REPETIDOS.get(restricao or "", ("Violação de integridade", None))
        raise ConflictError(mensagem, field=campo) from e
    except Exception:
        db.session.rollback()
        raise


def travar_para_edicao(modelo: Any, registro_id: Any, versao: int | None = None) -> Any:
    """Trava a linha até o fim da transação e conta mais uma versão. Use dentro de `transactional`.

    `versao` é a que a tela leu. Se outra pessoa gravou depois disso, a edição é recusada em vez de
    apagar a mudança dela. Sem `versao` (app antigo) só evita gravações ao mesmo tempo.
    """
    registro = db.session.get(modelo, registro_id, with_for_update=True, populate_existing=True)
    if registro is None:
        raise NotFoundError("Este cadastro foi excluído por outra pessoa")
    if versao is not None and versao != registro.versao:
        raise ConflictError(
            "Outra pessoa alterou este cadastro depois que você o abriu.", field="versao"
        )
    registro.versao += 1
    return registro
