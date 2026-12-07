"""Shared speech failures; independent of any recognizer implementation."""


class SpeechProviderError(RuntimeError):
    pass


class SpeechUnavailable(RuntimeError):
    def __init__(self, message, *, code='ASR_UNAVAILABLE'):
        super().__init__(message)
        self.code = code
