"""Server-side trust for OCA's ``bypass_risk`` context key.

OCA credit-control skips its credit checks whenever ``bypass_risk`` is truthy in the context
(``sale_financial_risk/models/sale_order.py``, ``stock_financial_risk/models/stock.py``).
Odoo 20 applies whatever context an RPC client sends (``odoo/service/model.py:call_kw``), and
OCA's own server code sets the same plain ``True``, so the value cannot tell a trusted bypass
from a forged one.

This module keeps the trust decision out of the context. Server code that is allowed to bypass
the hold opens a *grant* for specific sales orders in a ``ContextVar``. A ``ContextVar`` lives
in the Python call stack only: no RPC argument, context key or stored value can set it, and it
is reset when the ``with`` block ends. The addon's overrides honour ``bypass_risk`` only when:

* the current user is a Financial Risk Manager (OCA's "Continue" is meant for them), or
* an open grant covers every sales order the bypass would actually unblock.

Otherwise they reset ``bypass_risk`` to ``False`` before OCA's check runs.
"""

import contextvars
from contextlib import contextmanager

RISK_MANAGER_GROUP = "account_financial_risk.group_account_financial_risk_manager"

# Granting every order is reserved for server-only flows that cannot be reached by RPC
# (private methods). Prefer granting explicit order ids.
ANY_ORDER = "any"

_GRANT = contextvars.ContextVar(
    "bhinder_sale_credit_approval_grant",
    default=frozenset(),
)


@contextmanager
def credit_bypass_grant(order_ids):
    """Allow ``bypass_risk`` for the given sales order ids (or ``ANY_ORDER``) while open."""
    current = _GRANT.get()
    if order_ids == ANY_ORDER or current == ANY_ORDER:
        granted = ANY_ORDER
    else:
        granted = current | frozenset(order_ids)
    token = _GRANT.set(granted)
    try:
        yield
    finally:
        _GRANT.reset(token)


def is_granted(order_ids):
    """True when an open grant covers every id in ``order_ids``.

    ``None`` in ``order_ids`` stands for a record without a single sales order: only
    ``ANY_ORDER`` covers it. An empty set is covered (there is nothing to unblock).
    """
    granted = _GRANT.get()
    if granted == ANY_ORDER:
        return True
    return None not in order_ids and set(order_ids) <= granted


def is_risk_manager(env):
    return env.user.has_group(RISK_MANAGER_GROUP)
