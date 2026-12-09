# This file is part of the sale_invoice_line_standalone module for Tryton.
# The COPYRIGHT file at the top level of this repository contains the full
# copyright notices and license terms.
from contextlib import contextmanager
from contextvars import ContextVar

from trytond.transaction import Transaction
from trytond.pool import Pool, PoolMeta
from trytond.i18n import gettext
from trytond.exceptions import UserError


_pending_invoices = ContextVar('pending_invoices', default=(None, None))


@contextmanager
def _collect_line_changes():
    # The invoice save already updates its own taxes.
    changed = set()
    token = _pending_invoices.set((Transaction(), changed))
    try:
        yield changed
    finally:
        _pending_invoices.reset(token)


class Invoice(metaclass=PoolMeta):
    __name__ = 'account.invoice'

    @classmethod
    def create(cls, vlist):
        with _collect_line_changes() as changed:
            invoices = super().create(vlist)
        # Tryton has already calculated the new invoices' taxes.
        cls._update_taxes_from_lines(changed.difference(invoices))
        return invoices

    @classmethod
    def write(cls, *args):
        with _collect_line_changes() as changed:
            super().write(*args)
        if changed:
            saved = {i for records in args[::2] for i in records}
            cls._update_taxes_from_lines(changed - saved)

    @classmethod
    def _update_taxes_from_lines(cls, invoices):
        transaction = Transaction()
        owner, pending = _pending_invoices.get()
        if owner is transaction:
            pending.update(invoices)
            return
        ids = set(map(int, invoices)) - transaction.delete_records[cls.__name__]
        if ids:
            cls.lock(ids)
            cls.update_taxes(cls.browse(ids))


class InvoiceLine(metaclass=PoolMeta):
    __name__ = 'account.invoice.line'

    @classmethod
    def on_modification(cls, mode, lines, field_names=None):
        super().on_modification(mode, lines, field_names=field_names)
        if mode == 'delete':
            SaleLine = Pool().get('sale.line')
            if (not Transaction().context.get('allow_remove_sale_invoice_lines')
                    and any(l.type == 'line' and isinstance(l.origin, SaleLine)
                        for l in lines)):
                raise UserError(gettext(
                    'sale_invoice_line_standalone.delete_sale_invoice_line'))
        elif mode == 'create' or (mode == 'write'
                and (field_names is None or 'invoice' in field_names)):
            Invoice = Pool().get('account.invoice')
            Invoice._update_taxes_from_lines({l.invoice for l in lines if l.invoice})

    @classmethod
    def write(cls, *args):
        # on_modification sees the new invoice only.
        Invoice = Pool().get('account.invoice')
        actions = iter(args)
        previous = {l.invoice for lines, values in zip(actions, actions)
            if 'invoice' in values for l in lines
            if l.invoice and l.invoice.id != values['invoice']}
        super().write(*args)
        if previous:
            Invoice._update_taxes_from_lines(previous)

    @classmethod
    def delete(cls, lines):
        # on_modification('delete') runs while the lines are still present.
        Invoice = Pool().get('account.invoice')
        previous = {l.invoice for l in lines if l.invoice}
        super().delete(lines)
        if previous:
            Invoice._update_taxes_from_lines(previous)
