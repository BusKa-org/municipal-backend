import os

from buska_core.config import ConfigurationError, Settings as CoreSettings

__all__ = ["ConfigurationError", "Settings"]


class Settings(CoreSettings):
    """Settings do buska-core com as regras do município. Monte com Settings.load()."""

    def __init__(self) -> None:
        super().__init__()

        # Links dos e-mails de consentimento e de recuperação de senha. Em produção é
        # obrigatório: o padrão do buska-core (localhost) mandaria links quebrados.
        self.FRONTEND_URL = os.getenv("FRONTEND_URL", "")
        if not self.FRONTEND_URL:
            if self.DEBUG:
                self.FRONTEND_URL = "http://localhost:8081"
            else:
                self._errors.append("FRONTEND_URL is required")
