import logging
from functools import wraps
from inspect import signature

from pyjamaz.pvm.exceptions import PanicError
from pyjamaz.pvm.constants import ExitCondition, ExitReason
from pyjamaz.pvm.invocation import InvocationMutationOutput


def hostcall(cost_method):
    """Charge a fixed or argument-dependent gas cost before a host call.

    A fixed charge such as ``@hostcall(48)`` always deducts the same amount.
    A callable such as ``fetch_cost`` receives the bound arguments by name.
    ``gas_cost_by_size(600, (248, 11))`` builds a charge of
    ``600 + ceil(248 × r11 / 1024)``.

    GP-0.8.1-eq:B.14-B.15 | Consume all remaining gas when the call cannot
    cover the charge. The wrapped function then does not execute.
    """
    if not callable(cost_method) and cost_method < 0:
        raise ValueError("hostcall cost must be non-negative")

    def hostcall_inner(func):
        parameters = signature(func)

        @wraps(func)
        def hc_wrapped(*args, **kwargs):

            invocation_output = kwargs.get("invocation_output")
            if invocation_output is None:
                for value in args:
                    if isinstance(value, InvocationMutationOutput):
                        invocation_output = value
                        break
            if invocation_output is None:
                for value in kwargs.values():
                    if isinstance(value, InvocationMutationOutput):
                        invocation_output = value
                        break

            if invocation_output is None:
                raise PanicError("hostcall could not locate invocation_output")

            # Note: for dynamic argument handling, we use .bind(...) to map positional and keyword arguments to names,
            # this way cost functions can consistently access values such as args['registers'] and args['memory'].
            gas_cost = cost_method(parameters.bind(*args, **kwargs).arguments) if callable(cost_method) else cost_method
            gas_remaining = int(invocation_output.gas_limit) - gas_cost
            invocation_output.gas_limit = max(0, gas_remaining)
            if gas_remaining < 0:
                logging.debug(f"hostcall {func} gas_limit reached")
                invocation_output.exit_condition = ExitCondition(reason=ExitReason.out_of_gas)
                return None

            return func(*args, **kwargs)

        return hc_wrapped

    return hostcall_inner
