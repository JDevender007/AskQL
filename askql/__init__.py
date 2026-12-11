from .engine import AskQLEngine, Result
from .errors import AskQLError

# Pre-rename aliases (Ask2DB, NL2Query): kept so external code does not break.
Ask2DBEngine = AskQLEngine
Ask2DBError = AskQLError
NL2QueryEngine = AskQLEngine
NL2QueryError = AskQLError

__all__ = [
    "AskQLEngine", "AskQLError", "Result",
    "Ask2DBEngine", "Ask2DBError", "NL2QueryEngine", "NL2QueryError",
]
__version__ = "1.0.0"
