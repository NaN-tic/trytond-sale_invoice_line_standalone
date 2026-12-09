import datetime
import unittest
from decimal import Decimal
from unittest.mock import patch

from proteus import Model
from trytond.modules.account.tests.tools import (
    create_chart, create_fiscalyear, create_tax, get_accounts)
from trytond.modules.account_invoice.tests.tools import (
    create_payment_term, set_fiscalyear_invoice_sequences)
from trytond.modules.company.tests.tools import create_company, get_company
from trytond.modules.stock.move import Move as StockMoveModel
from trytond.tests.test_tryton import drop_db
from trytond.tests.tools import activate_modules


class Test(unittest.TestCase):

    def setUp(self):
        drop_db()
        super().setUp()

    def tearDown(self):
        drop_db()
        super().tearDown()

    def test(self):
        _ = patch.object(
            StockMoveModel, 'on_change_with_assignation_required',
            return_value=False).start()

        today = datetime.date.today()

        # Install sale_invoice_line_standalone Module
        config = activate_modules('sale_invoice_line_standalone')

        # Create company
        _ = create_company()
        company = get_company()

        # Create sale user
        User = Model.get('res.user')
        Group = Model.get('res.group')
        sale_user = User()
        sale_user.name = 'Sale'
        sale_user.login = 'sale'
        sale_group, = Group.find([('name', '=', 'Sales')])
        sale_user.groups.append(sale_group)
        sale_user.save()

        # Create stock user
        stock_user = User()
        stock_user.name = 'Stock'
        stock_user.login = 'stock'
        stock_group, = Group.find([('name', '=', 'Stock')])
        stock_user.groups.append(stock_group)
        stock_user.save()

        # Create an accountant user
        accountant = User()
        accountant.name = 'Accountant'
        accountant.login = 'accountant'
        account_group, = Group.find([('name', '=', 'Accounting')])
        accountant.groups.append(account_group)
        accountant.save()

        # Create fiscal year
        fiscalyear = set_fiscalyear_invoice_sequences(
            create_fiscalyear(company))
        fiscalyear.click('create_period')

        # Create chart of accounts
        _ = create_chart(company)
        accounts = get_accounts(company)
        revenue = accounts['revenue']
        expense = accounts['expense']

        # Create parties
        Party = Model.get('party.party')
        customer = Party(name='Customer')
        customer.sale_invoice_grouping_method = 'standalone'
        customer.save()
        regular_customer = Party(name='Regular customer')
        regular_customer.save()

        # Get stock locations
        Location = Model.get('stock.location')
        warehouse_loc, = Location.find([('code', '=', 'WH')])
        supplier_loc, = Location.find([('code', '=', 'SUP')])
        customer_loc, = Location.find([('code', '=', 'CUS')])
        output_loc, = Location.find([('code', '=', 'OUT')])
        storage_loc, = Location.find([('code', '=', 'STO')])

        # Create category
        ProductCategory = Model.get('product.category')
        account_category = ProductCategory(name='Category')
        account_category.accounting = True
        account_category.account_expense = expense
        account_category.account_revenue = revenue
        tax = create_tax(Decimal('.1'))
        tax.save()
        account_category.customer_taxes.append(tax)
        account_category.save()

        # Create product
        ProductUom = Model.get('product.uom')
        unit, = ProductUom.find([('name', '=', 'Unit')])
        ProductTemplate = Model.get('product.template')
        template = ProductTemplate()
        template.name = 'product'
        template.account_category = account_category
        template.default_uom = unit
        template.type = 'goods'
        template.salable = True
        template.list_price = Decimal('10')
        template.cost_price_method = 'fixed'
        product, = template.products
        product.cost_price = Decimal('5')
        template.save()
        product, = template.products

        # Create payment term
        payment_term = create_payment_term()
        payment_term.save()

        # Sale 3 products
        config.user = sale_user.id
        Sale = Model.get('sale.sale')
        SaleLine = Model.get('sale.line')
        # Processing a sale must not request a lock on the invoice it creates.
        InvoiceModel = config.pool.get('account.invoice')
        regular_sale = Sale(party=regular_customer, invoice_method='order')
        line = regular_sale.lines.new()
        line.product = product
        line.quantity = 2
        regular_sale.click('quote')
        with patch.object(InvoiceModel, 'lock') as lock:
            regular_sale.click('confirm')
            lock.assert_not_called()
        regular_invoice, = regular_sale.invoices
        self.assertEqual(regular_invoice.tax_amount, Decimal('2'))
        self.assertEqual(regular_invoice.total_amount, Decimal('22'))

        sale = Sale()
        sale.party = customer
        sale.payment_term = payment_term
        sale.invoice_method = 'order'
        sale_line = SaleLine()
        sale.lines.append(sale_line)
        sale_line.product = product
        sale_line.quantity = 2.0
        sale_line = SaleLine()
        sale.lines.append(sale_line)
        sale_line.type = 'comment'
        sale_line.description = 'Comment'
        sale_line = SaleLine()
        sale.lines.append(sale_line)
        sale_line.product = product
        sale_line.quantity = 3.0
        sale_line = SaleLine()
        sale.lines.append(sale_line)
        sale_line.product = product
        sale_line.quantity = 4.0
        sale_line = SaleLine()
        sale.lines.append(sale_line)
        sale_line.type = 'subtotal'
        sale_line.description = 'Subtotal'
        sale.save()
        sale.click('quote')
        sale.click('confirm')
        self.assertEqual(sale.state, 'processing')
        sale.reload()
        self.assertEqual(len(sale.moves), 3)
        self.assertEqual(len(sale.shipment_returns), 0)
        self.assertEqual(len(sale.invoices), 0)
        self.assertEqual(len(sale.invoice_lines), 3)
        self.assertEqual(len(sale.shipments), 1)

        # Done shipment
        config.user = stock_user.id
        StockMove = Model.get('stock.move')
        incoming_move = StockMove()
        incoming_move.product = product
        incoming_move.unit = unit
        incoming_move.quantity = 10.0
        incoming_move.from_location = supplier_loc
        incoming_move.to_location = storage_loc
        incoming_move.planned_date = today
        incoming_move.effective_date = today
        incoming_move.company = company
        incoming_move.unit_price = Decimal('1')
        incoming_move.currency = company.currency
        incoming_move.click('do')
        shipment = sale.shipments[0]
        shipment.click('assign_try')
        shipment.click('pick')
        shipment.click('pack')
        shipment.click('do')
        self.assertEqual(shipment.state, 'done')
        config.user = sale_user.id
        sale.reload()
        self.assertEqual(sale.state, 'processing')

        # Create a customer invoice
        config.user = accountant.id
        Invoice = Model.get('account.invoice')
        invoice = Invoice()
        invoice.type = 'out'
        invoice.party = customer
        self.assertEqual(len(invoice.lines.find()), 3)
        line1 = invoice.lines.find()[0]
        invoice.lines.append(line1)
        with patch.object(InvoiceModel, 'lock') as lock:
            invoice.save()
            lock.assert_not_called()
        config.user = sale_user.id
        sale.reload()
        self.assertEqual(len(sale.invoices), 1)

        # Create a customer invoice with an accountant
        config.user = accountant.id
        invoice = Invoice()
        invoice.type = 'out'
        invoice.party = customer
        self.assertEqual(len(invoice.lines.find()), 2)
        _ = [invoice.lines.append(l) for l in invoice.lines.find()]
        invoice.save()
        detached = invoice.lines.pop()
        invoice.save()
        remaining, = invoice.lines
        self.assertEqual(invoice.tax_amount, remaining.amount / 10)

        # Moving the last line directly must update both invoices.
        InvoiceLine = Model.get('account.invoice.line')
        line1.reload()
        first_invoice = line1.invoice
        InvoiceLine._proxy.write([remaining.id], {'invoice': first_invoice.id},
            config.context)
        invoice.reload()
        self.assertFalse(invoice.lines)
        self.assertFalse(invoice.taxes)
        first_invoice.reload()
        self.assertEqual(first_invoice.tax_amount,
            (line1.amount + remaining.amount) / 10)
        InvoiceLine._proxy.write([remaining.id], {'invoice': None},
            config.context)
        first_invoice.reload()
        self.assertEqual(first_invoice.tax_amount, line1.amount / 10)
        # Replacing the sole line in one save keeps the invoice.
        first_invoice.lines.pop()
        first_invoice.lines.append(InvoiceLine(detached.id))
        first_invoice.save()
        self.assertEqual(first_invoice.tax_amount, detached.amount / 10)
        # A new invoice can also take the last line from an existing one.
        replacement = Invoice(type='out', party=customer)
        replacement.lines.append(InvoiceLine(detached.id))
        replacement.save()
        first_invoice.reload()
        self.assertFalse(first_invoice.lines)
        self.assertFalse(first_invoice.taxes)
        self.assertEqual(replacement.tax_amount, detached.amount / 10)
        replacement.lines.pop()
        replacement.lines.new(type='comment', description='Replacement')
        replacement.save()
        comment, = replacement.lines
        self.assertFalse(replacement.taxes)
        comment.delete()
        replacement.reload()
        self.assertFalse(replacement.lines)
        self.assertFalse(replacement.taxes)

        # create sale and manual invoice
        config.user = sale_user.id
        sale = Sale()
        sale.party = customer
        sale.payment_term = payment_term
        sale.invoice_method = 'manual'
        sale_line = SaleLine()
        sale.lines.append(sale_line)
        sale_line.product = product
        sale_line.quantity = 2.0
        sale.save()
        sale.click('quote')
        sale.click('confirm')
        self.assertEqual(sale.state, 'processing')
        sale.reload()
        self.assertEqual(len(sale.moves), 1)
        self.assertEqual(len(sale.shipment_returns), 0)
        self.assertEqual(len(sale.invoices), 0)
        self.assertEqual(len(sale.invoice_lines), 0)
        self.assertEqual(len(sale.shipments), 1)

        # Done shipment
        config.user = stock_user.id
        shipment = sale.shipments[0]
        shipment.click('assign_try')
        shipment.click('pick')
        shipment.click('pack')
        shipment.click('do')
        self.assertEqual(shipment.state, 'done')

        config.user = sale_user.id
        sale.reload()
        self.assertEqual(sale.state, 'processing')
        self.assertEqual(len(sale.invoice_lines), 0)
        # create manual invoices (invoice lines)
        sale.click('manual_invoice')
        self.assertEqual(len(sale.invoices), 0)
        self.assertEqual(len(sale.invoice_lines), 1)
