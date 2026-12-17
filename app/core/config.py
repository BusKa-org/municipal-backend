import os

from buska_core.config import ConfigurationError, Settings as CoreSettings

__all__ = ["ConfigurationError", "Settings"]


class Settings(CoreSettings):
    """buska-core Settings plus the municipal rules. Build with Settings.load()."""

    def __init__(self) -> None:
        super().__init__()

        # Links in the consent and password reset e-mails. Required in production: the
        # buska-core default (localhost) would send broken links.
        self.FRONTEND_URL = os.getenv("FRONTEND_URL", "")
        if not self.FRONTEND_URL:
            if self.DEBUG:
                self.FRONTEND_URL = "http://localhost:8081"
            else:
                self._errors.append("FRONTEND_URL is required")

        # Trip length when the route has no estimate: decides when the driver and bus are
        # free for another trip.
        self.VIAGEM_DURACAO_PADRAO_MINUTOS = self._get_int(
            "VIAGEM_DURACAO_PADRAO_MINUTOS", default=60, min_val=1, max_val=1440
        )
