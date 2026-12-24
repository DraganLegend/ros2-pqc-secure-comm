from abc import ABC, abstractmethod


def scoped_topic_name(scope: str, topic_name: str) -> str:
    """Name covered by the signature. ``scope`` tells robots with the same topic apart.

    The root scope leaves the name unchanged, as in deployments without a namespace.
    """
    scope = scope.strip('/')
    return f'/{scope}/{topic_name.lstrip("/")}' if scope else topic_name


class CommandAdapter(ABC):
    @property
    @abstractmethod
    def payload_schema(self) -> str:
        ...

    @property
    @abstractmethod
    def payload_version(self) -> int:
        ...

    @abstractmethod
    def build_canonical_bytes(
        self,
        command_msg,
        *,
        topic_name: str,
        source_id: str,
        key_id: str,
        source_stamp_ns: int,
        sequence: int,
        ttl_ms: int,
    ) -> bytes:
        ...
