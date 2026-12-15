from typing import Any, Protocol

from starlette_context.ctx import _Context, context


class TypedContextProtocol(Protocol):
    def exists(self) -> bool: ...
    def get(self, key: Any, default: Any = None) -> Any: ...


class TypedContext(_Context):
    def __getattr__(self, name: str) -> Any:
        return context.get(name)

    def __setattr__(self, name: str, value: Any) -> None:
        context[name] = value


ctx: TypedContextProtocol = TypedContext()
