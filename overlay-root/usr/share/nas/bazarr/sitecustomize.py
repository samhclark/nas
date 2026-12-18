"""Redirect certifi lookups to the runtime-filtered CA bundle."""

from __future__ import annotations

import os
import sys

_BUNDLE = os.environ.get("NAS_FILTERED_CERTIFI_BUNDLE")
_TARGETS = frozenset({"certifi.core", "pip._vendor.certifi.core"})


class _FilteredCertifiLoader:
    def __init__(self, wrapped: object, fullname: str) -> None:
        self._wrapped = wrapped
        self._fullname = fullname

    def create_module(self, spec: object) -> object:
        method = getattr(self._wrapped, "create_module", None)
        if method is None:
            return None
        return method(spec)

    def exec_module(self, module: object) -> None:
        method = getattr(self._wrapped, "exec_module", None)
        if method is None:
            raise ImportError(f"unsupported loader for {self._fullname}")
        method(module)
        bundle = _BUNDLE
        assert bundle is not None

        def where() -> str:
            return bundle

        def contents() -> str:
            with open(bundle, encoding="ascii") as stream:
                return stream.read()

        setattr(module, "where", where)
        setattr(module, "contents", contents)


class _FilteredCertifiFinder:
    def find_spec(
        self,
        fullname: str,
        path: object = None,
        target: object = None,
    ) -> object:
        if fullname not in _TARGETS:
            return None
        for finder in sys.meta_path:
            if finder is self:
                continue
            method = getattr(finder, "find_spec", None)
            if method is None:
                continue
            spec = method(fullname, path, target)
            if spec is not None and spec.loader is not None:
                spec.loader = _FilteredCertifiLoader(spec.loader, fullname)
                return spec
        return None


if _BUNDLE:
    sys.meta_path.insert(0, _FilteredCertifiFinder())
