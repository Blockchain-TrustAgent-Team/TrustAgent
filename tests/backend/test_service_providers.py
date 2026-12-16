from inspect import signature
from typing import get_type_hints

from backend.app.core import wiring


def test_services_expose_zero_argument_providers(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "x" * 32)
    for factory in (
        wiring.get_auth,
        wiring.get_organizations,
        wiring.get_catalog,
        wiring.get_tasks,
        wiring.get_plans,
        wiring.get_orders,
        wiring.get_results,
    ):
        public = signature(factory)
        assert not public.parameters
        assert get_type_hints(factory) == {"return": public.return_annotation}
        first, second = factory(), factory()
        assert isinstance(first, public.return_annotation)
        assert first is not second
        assert first.uow is second.uow is wiring.transaction
