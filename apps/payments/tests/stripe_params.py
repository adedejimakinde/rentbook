"""Check the parameters of a Stripe call against the ones the installed library lists."""

import sys
import typing

from stripe import RequestOptions, StripeContext
from typing_extensions import is_typeddict

# Names the request options' annotations use. Every params class inherits them, but
# its own module does not import them (StripeContext is imported for type checkers only).
OPTION_NAMES = {**vars(sys.modules[RequestOptions.__module__]), "StripeContext": StripeContext}


def check_params(params_class, params):
    """Fail when params holds a name the library's params class does not list.

    Stripe refuses a request with an unknown parameter, nested ones included.
    Request options such as api_key and idempotency_key are part of every
    params class. The error is an AssertionError, not a Stripe one, so that no
    code under test can handle it.
    """
    unknown = list(_unknown_names(params_class, params))
    if unknown:
        raise AssertionError(f"{params_class.__name__} does not list: {', '.join(unknown)}")


def _unknown_names(annotation, value, path=""):
    """The path of every name in value that annotation does not list, at any depth."""
    if is_typeddict(annotation):
        if not isinstance(value, dict):
            return
        listed = typing.get_type_hints(annotation, localns=OPTION_NAMES)
        for name, inner in value.items():
            inner_path = f"{path}[{name}]" if path else name
            if name in listed:
                yield from _unknown_names(listed[name], inner, inner_path)
            else:
                yield inner_path
    elif typing.get_origin(annotation) is list:
        if isinstance(value, list):
            [item_annotation] = typing.get_args(annotation)
            for index, item in enumerate(value):
                yield from _unknown_names(item_annotation, item, f"{path}[{index}]")
    # Anything else, such as metadata, has no fixed names to check.
