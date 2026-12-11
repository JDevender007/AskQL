class AskQLError(Exception):
    """Base error."""

    code = "error"


class ConfigError(AskQLError):
    code = "config"


class UnsafeQueryError(AskQLError):
    """The generated query is not a safe read-only query."""

    code = "unsafe"


class PolicyViolationError(AskQLError):
    """The query touches tables/columns this role may not access."""

    code = "policy"


class QueryExecutionError(AskQLError):
    """The database rejected the query (syntax error, unknown column, ...)."""

    code = "execution"


class QueryTimeoutError(AskQLError):
    """The query exceeded the time limit and was cancelled."""

    code = "timeout"


class LLMError(AskQLError):
    """The language-model provider failed or is not configured."""

    code = "llm"


class CannotAnswerError(AskQLError):
    """The model decided the question cannot be answered from the schema."""

    code = "cannot_answer"


# Pre-rename (NL2Query) name, kept so external code does not break.
Ask2DBError = AskQLError
NL2QueryError = AskQLError
